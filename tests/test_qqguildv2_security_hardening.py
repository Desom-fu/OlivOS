# -*- encoding: utf-8 -*-
import ast
import json
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import OlivOS
from OlivOS.adapter.qqGuild import (
    qqGuildv2SDK as SDK,
    qqGuildv2SDKCommon as common,
    qqGuildv2SDKGroupSync as group_sync,
    qqGuildv2SDKMarkdown as markdown_mod,
    qqGuildv2SDKResource as resource_mod,
    qqGuildv2SDKSend as send_mod,
    qqGuildv2Store as store,
    qqGuildv2WebhookServerAPI as webhook_api,
)


def _make_bot(app_id=10001, secret='fixture-secret'):
    bot = OlivOS.API.bot_info_T(
        id=app_id,
        platform_sdk='qqGuildv2_link',
        platform_platform='qqGuild',
        platform_model='public',
    )
    bot.post_info = SimpleNamespace(access_token=secret, model='webhook', port=0)
    return bot


def _make_webhook_server(bot):
    tx_queue = queue.Queue()
    server = webhook_api.server(
        Proc_name='sec-probe',
        Flask_namespace='sec_probe',
        Flask_server_methods=['POST'],
        Flask_host='127.0.0.1',
        Flask_port=0,
        bot_info_dict={bot.hash: bot},
        tx_queue=tx_queue,
    )
    server.log = Mock()
    server.app()
    server.set_config()
    return server, tx_queue


# --- P0-01: Webhook op=13 validation oracle hardening + rate limiting ---


@pytest.mark.parametrize('bad_d', [
    {'plain_token': '{"op":0,"t":"GROUP_AT_MESSAGE_CREATE"}', 'event_ts': '1700000000'},
    {'plain_token': 'abc\ndef', 'event_ts': '1700000000'},
    {'plain_token': 'a' * 129, 'event_ts': '1700000000'},
    {'plain_token': 'valid_token', 'event_ts': 'not-a-timestamp'},
    {'plain_token': 'valid_token', 'event_ts': '1700000000{"op":0}'},
    {'plain_token': 'valid_token', 'event_ts': '1' * 17},
])
def test_webhook_op13_rejects_oracle_payloads(bad_d):
    bot = _make_bot()
    server, _ = _make_webhook_server(bot)
    try:
        client = server.Proc_config['Flask_app'].test_client()
        resp = client.post(
            '/OlivOSQQGuildv2Webhook/10001',
            data=json.dumps({'op': 13, 'd': bad_d}),
            content_type='application/json',
        )
        assert resp.status_code == 400
    finally:
        server.on_terminate()


def test_webhook_op13_rate_limit_enforced(monkeypatch):
    bot = _make_bot()
    server, _ = _make_webhook_server(bot)
    monkeypatch.setattr(webhook_api, 'WEBHOOK_VALIDATION_RATE_LIMIT', 3)
    try:
        client = server.Proc_config['Flask_app'].test_client()
        payload = json.dumps({'op': 13, 'd': {'plain_token': 'tok_123', 'event_ts': '1700000000'}})
        for _ in range(3):
            resp = client.post('/OlivOSQQGuildv2Webhook/10001', data=payload, content_type='application/json')
            assert resp.status_code == 200
        blocked = client.post('/OlivOSQQGuildv2Webhook/10001', data=payload, content_type='application/json')
        assert blocked.status_code == 429
    finally:
        server.on_terminate()


# --- P1-13 & P1-14: Timestamp replay window, replay cache, body size cap ---


def test_webhook_signature_rejects_expired_timestamp():
    secret = 'fixture-secret'
    old_ts = str(int(time.time()) - 600)
    body = b'{"op":0,"t":"GROUP_MESSAGE_CREATE","d":{}}'
    sig = common.sign_qqGuildv2_webhook_validation(secret, old_ts, body.decode('utf-8'))
    assert common.verify_qqGuildv2_webhook_signature(secret, old_ts, body, sig) is True
    assert common.verify_qqGuildv2_webhook_signature(secret, old_ts, body, sig, 300) is False


def test_webhook_replay_dedupes_identical_signed_request():
    bot = _make_bot()
    server, _ = _make_webhook_server(bot)
    try:
        now_ts = str(int(time.time()))
        raw = json.dumps({'op': 0, 's': 1, 'id': 'EVT-REPLAY', 't': 'UNKNOWN_EVENT', 'd': {}}).encode('utf-8')
        sig = common.sign_qqGuildv2_webhook_validation('fixture-secret', now_ts, raw.decode('utf-8'))
        assert server._is_replayed_signature(bot.id, now_ts, sig, raw) is False
        assert server._is_replayed_signature(bot.id, now_ts, sig, raw) is True
    finally:
        server.on_terminate()


def test_webhook_rejects_oversized_body_with_413(monkeypatch):
    bot = _make_bot()
    server, _ = _make_webhook_server(bot)
    monkeypatch.setattr(webhook_api, 'MAX_WEBHOOK_BODY_BYTES', 64)
    try:
        client = server.Proc_config['Flask_app'].test_client()
        resp = client.post(
            '/OlivOSQQGuildv2Webhook/10001',
            data=b'{' + b'a' * 100 + b'}',
            content_type='application/json',
        )
        assert resp.status_code == 413
    finally:
        server.on_terminate()


# --- P1-15 & P0-04: SSRF (CGNAT/6to4/Teredo/IDNA) + UNC path rejection + size cap ---


@pytest.mark.parametrize('addr', [
    '100.64.0.1',
    '100.127.255.254',
    '::ffff:127.0.0.1',
    '2002:7f00:0001::1',
    '2002:0a00:0001::1',
    '2001:0000:4136:e378:8000:63bf:3fff:fdd2',
    '169.254.169.254',
])
def test_ssrf_blocks_cgnat_6to4_teredo_and_private_ips(addr):
    ip_obj = common.ipaddress.ip_address(addr)
    assert markdown_mod._is_non_public_ip(ip_obj) is True


@pytest.mark.parametrize('bad_path', [
    'file://attacker.invalid/share/secret.png',
    r'\\attacker.invalid\share\secret.png',
    '//attacker.invalid/share/secret.png',
])
def test_unc_paths_rejected_in_markdown_and_resource(bad_path):
    target = SimpleNamespace(log_func=None, getBotIDStr=lambda: 'bot')
    data, _, err = markdown_mod.event_action_common._read_markdown_image(target, bad_path)
    assert data is None and err
    with pytest.raises(ValueError):
        resource_mod.event_action_common._get_local_resource_data(bad_path)


def test_local_resource_rejects_oversized_file(tmp_path):
    big_file = tmp_path / 'big.bin'
    big_file.write_bytes(b'x' * 200)
    with pytest.raises(ValueError):
        resource_mod.event_action_common._get_local_resource_data(str(big_file), max_size=100)
    assert resource_mod.event_action_common._get_local_resource_data(str(big_file), max_size=256) == b'x' * 200


# --- P1-16 & P2-07: Zero wildcard imports + mute timedelta fix ---


def test_no_wildcard_imports_in_qqguild_package():
    pkg_dir = Path(SDK.__file__).resolve().parent
    offenders = []
    for py_file in pkg_dir.glob('*.py'):
        tree = ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(alias.name == '*' for alias in node.names):
                offenders.append(py_file.name)
    assert offenders == []


def test_set_qq_group_member_mute_has_no_nameerror(monkeypatch):
    bot = _make_bot()
    captured = []

    def fake_request(method, url, **kwargs):
        captured.append((method, url, json.loads(kwargs['data']) if kwargs.get('data') else None))
        return SimpleNamespace(text='{}', status_code=200)

    monkeypatch.setattr(common.req, 'request', fake_request)
    monkeypatch.setattr(common, 'getTokenNow', lambda _: 'tok')
    target = SimpleNamespace(bot_info=bot, log_func=None, getBotIDStr=lambda: 'bot')
    res = SDK.event_action.set_qq_group_member_mute(target, 'group1', 'member1', 60)
    assert res['active'] is True
    assert any(body and 'mute_expire_at' in json.dumps(body) for _, _, body in captured)


# --- P1-17: Token lock + monotonic TTL + short-circuit on None ---


def test_token_refresh_serializes_concurrent_calls_and_do_api_short_circuits(monkeypatch):
    monkeypatch.setattr(common, 'sdkTokenInfo', {})
    calls = []
    gate = threading.Event()

    def slow_token_request(*args, **kwargs):
        calls.append(1)
        gate.wait(timeout=1)
        return SimpleNamespace(text='{"access_token":"tok-once","expires_in":120}', status_code=200)

    monkeypatch.setattr(common.req, 'request', slow_token_request)
    bot = common.bot_info_T(id=99001, access_token='secret-once')
    results = []
    t1 = threading.Thread(target=lambda: results.append(common.getTokenNow(bot)))
    t2 = threading.Thread(target=lambda: results.append(common.getTokenNow(bot)))
    t1.start()
    t2.start()
    time.sleep(0.05)
    gate.set()
    t1.join(3)
    t2.join(3)
    assert results == ['tok-once', 'tok-once']
    assert len(calls) == 1

    # Short-circuit when getTokenNow returns None (never send QQBot None)
    net_mock = Mock()
    monkeypatch.setattr(common.req, 'request', net_mock)
    monkeypatch.setattr(common, 'getTokenNow', lambda _: None)
    api_obj = common.API_common.getMe(bot)
    assert api_obj.do_api() is None
    net_mock.assert_not_called()


# --- P1-18: Active send retry after passive fallback ---


def test_finish_qq_active_result_retries_when_retryable(monkeypatch):
    bot = _make_bot()
    target = SimpleNamespace(bot_info=bot, log_func=None, getBotIDStr=lambda: 'bot')
    api_obj = SimpleNamespace()
    initial_result = {
        'active': False,
        'data': {
            'http_status': 503,
            'passive_fallback': {'attempted': True, 'failed': True},
        },
    }
    retried_ok = {'active': True, 'data': {'message_id': 'retried-1'}}
    retry_calls = []

    def fake_retry(*args, **kwargs):
        retry_calls.append(kwargs)
        return retried_ok

    monkeypatch.setattr(common.event_action, '_retry_qq_send', fake_retry)
    monkeypatch.setattr(common.event_action, '_check_qq_group_send_result_suspect', lambda *a, **k: None)
    out = send_mod._finish_qq_active_result(
        target,
        api_obj,
        'qq_group',
        'group-1',
        initial_result,
        allow_length_fallback=False,
    )
    assert out['active'] is True
    assert out['data']['message_id'] == 'retried-1'
    assert out['data']['passive_fallback'] == {'attempted': True, 'failed': True}
    assert len(retry_calls) == 1
    assert retry_calls[0].get('allow_after_passive_fallback') is True


# --- P2-07: Store clear_fields, close_db, pagination cycle guard, URL quote ---


def test_store_clear_fields_and_indexed_pending(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store.close_db()
    try:
        store.upsert_member('bot-1', 'grp-1', 'usr-1', username='Alice', role='admin')
        row = store.get_member('bot-1', 'grp-1', 'usr-1')
        assert row['username'] == 'Alice'
        # Empty string preserves by default
        store.upsert_member('bot-1', 'grp-1', 'usr-1', username='')
        assert store.get_member('bot-1', 'grp-1', 'usr-1')['username'] == 'Alice'
        # Explicit clear_fields allows clearing
        store.upsert_member('bot-1', 'grp-1', 'usr-1', username='', clear_fields=('username',))
        assert store.get_member('bot-1', 'grp-1', 'usr-1')['username'] in ('', None)
    finally:
        store.close_db()


def test_group_member_pagination_stops_on_repeated_cursor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store.close_db()
    bot = _make_bot()
    seen_calls = []

    def fake_do_req(bot_info, api_obj, method, op, wait=True):
        seen_calls.append(api_obj.query)
        return {
            'active': True,
            'http_status': 200,
            'response': {
                'members': [{'member_openid': 'u1'}],
                'next_cursor': 'cursor-loop',
            },
        }

    monkeypatch.setattr(common, '_do_qq_group_api_request', fake_do_req)
    try:
        res = group_sync._qq_group_fetch_member_pages(
            bot, 'group1', bot_hash=bot.hash, max_pages=10
        )
        assert len(seen_calls) == 2  # initial None, then 'cursor-loop', then breaks on repeated 'cursor-loop'
        assert res['pages'] == 2
    finally:
        store.close_db()


def test_quote_route_params_prevents_path_traversal():
    quoted = common._quote_route_params({'group_openid': '../admin?x=1', 'n': 123})
    assert quoted['group_openid'] == '..%2Fadmin%3Fx%3D1'
    assert quoted['n'] == 123


def test_hydrate_pool_permission_not_dropped_by_eviction_floor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store.close_db()
    monkeypatch.setattr(common, '_qq_pool_permissions', common.OrderedDict())
    monkeypatch.setattr(common, '_qq_pool_permission_floor', 2000000000)
    try:
        store.upsert_group(
            'bot-h', 'grp-h', allow_proactive_msg=True, proactive_msg_updated_at=1700000000
        )
        send_mod._hydrate_qq_pool_permission('bot-h', 'qq_group', 'grp-h')
        assert common._qq_pool_permissions[('bot-h', 'qq_group', 'grp-h')] == (1700000000, True)
    finally:
        store.close_db()
