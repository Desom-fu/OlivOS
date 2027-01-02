# -*- encoding: utf-8 -*-
'''Batch 5 regression tests: P0-07, P0-08, P0-09, P1-AD-01~08, P2-01, PERF-01/06.'''

import ast
import asyncio
import hashlib
import hmac
import inspect
import json
import queue
import socket
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import aiohttp
import pytest
import requests

import OlivOS


# ---------------------------------------------------------------------------
# P2-01 & PERF-06: Shared requests.Session pool + constant-time token match
# ---------------------------------------------------------------------------

def test_webtool_pooled_request_uses_singleton_session_and_respects_monkeypatch(monkeypatch):
    s1 = OlivOS.webTool.get_http_session()
    s2 = OlivOS.webTool.get_http_session()
    assert isinstance(s1, requests.Session)
    assert s1 is s2

    captured = []
    monkeypatch.setattr(s1, 'request', lambda m, u, **kw: captured.append((m, u, kw)) or 'pooled-ok')
    assert OlivOS.webTool.pooled_request('GET', 'https://example.invalid', req_module=requests) == 'pooled-ok'
    assert captured and captured[0][0] == 'GET'

    patched_mod = SimpleNamespace(request=lambda m, u, **kw: 'patched-ok')
    assert OlivOS.webTool.pooled_request('POST', 'https://example.invalid', req_module=patched_mod) == 'patched-ok'


def test_webtool_mask_token_and_constant_time_match():
    assert OlivOS.webTool.mask_token(None) == '<none>'
    assert OlivOS.webTool.mask_token('') == '<empty>'
    assert OlivOS.webTool.mask_token('abcd') == '***'
    assert OlivOS.webTool.mask_token('secret-token-99') == 'se***99'
    assert OlivOS.webTool.access_token_matches('my+tok', headers={'Authorization': 'Bearer my+tok'}) is True
    assert OlivOS.webTool.access_token_matches('my+tok', headers={'Authorization': 'Bearer wrong'}) is False


def test_webtool_backoff_grows_and_caps():
    d0 = OlivOS.webTool.compute_backoff_delay(0, base=1.0, cap=10.0, jitter_ratio=0.0)
    d2 = OlivOS.webTool.compute_backoff_delay(2, base=1.0, cap=10.0, jitter_ratio=0.0)
    d9 = OlivOS.webTool.compute_backoff_delay(9, base=1.0, cap=10.0, jitter_ratio=0.0)
    assert d0 == 1.0 and d2 == 4.0 and d9 == 10.0


# ---------------------------------------------------------------------------
# P0-07 & P1-AD-02: Milky URL, routing, protocol fixes & StoppableThread
# ---------------------------------------------------------------------------

def test_milky_build_action_url_places_action_before_query():
    bot = OlivOS.API.bot_info_T(id=10001, host='127.0.0.1', port=3000, access_token='a&b=+/#?')
    conf = OlivOS.milkyAutoServerAPI.ServerConf.init_conf_from_post_info(bot.post_info)
    url = OlivOS.milkyAutoServerAPI._build_action_url(conf.http_url, 'send_group_message')
    assert '/api/send_group_message?access_token=' in url
    assert '?access_token=' not in url.split('/send_group_message', 1)[0]

    bot_v6 = OlivOS.API.bot_info_T(id=10001, host='::1', port=3000, access_token='tok')
    conf_v6 = OlivOS.milkyAutoServerAPI.ServerConf.init_conf_from_post_info(bot_v6.post_info)
    assert conf_v6.http_url.startswith('http://[::1]:3000/api?')


def test_milky_event_sets_sdk_milky_and_routes_plugin_and_fake_event(monkeypatch):
    raw = {
        'time': 1750000000,
        'self_id': 10001,
        'event_type': 'message_receive',
        'data': {
            'message_scene': 'group',
            'peer_id': 7,
            'sender_id': 42,
            'message_seq': 8,
            'segments': [{'type': 'text', 'data': {'text': 'hi'}}],
            'group_member': {'user_id': 42, 'nickname': 'tester'},
        },
    }
    sdk_evt = OlivOS.milkySDK.event(raw, model='llonebot_milky')
    assert sdk_evt.platform == {'sdk': 'milky', 'platform': 'qq', 'model': 'llonebot_milky'}
    evt = OlivOS.API.Event(sdk_evt)
    assert evt.platform['sdk'] == 'milky'

    # Existing account.json bot stored with sdk='onebot' still resolves & routes
    legacy_bot = OlivOS.API.bot_info_T(
        id=10001, platform_sdk='onebot', platform_platform='qq', platform_model='milky_default'
    )
    fake_sdk = OlivOS.contentAPI.fake_sdk_event(legacy_bot)
    fake_evt = OlivOS.API.Event(fake_sdk)
    assert fake_evt.platform['sdk'] == 'milky'
    assert fake_evt.plugin_info['message_mode_rx'] == 'milky_para_tx'

    # pluginAPI matches legacy account hash and supports both 'onebot' and 'milky' plugins
    called = []
    proc = OlivOS.pluginAPI.shallow(
        Proc_name='milky_dispatch_test',
        rx_queue=queue.Queue(),
        tx_queue=[queue.Queue()],
        control_queue=queue.Queue(),
        plugin_func_dict={},
        bot_info_dict={legacy_bot.hash: legacy_bot},
    )
    proc.plugin_models_call_list = ['demo']
    proc.plugin_models_dict = {
        'demo': {
            'name': 'demo',
            'namespace': 'demo',
            'support': [{'sdk': 'onebot', 'platform': 'qq', 'model': 'all'}],
            'message_mode': 'olivos_string',
            'model': SimpleNamespace(
                main=SimpleNamespace(
                    Event=SimpleNamespace(
                        group_message=lambda plugin_event, Proc: called.append(
                            (plugin_event.platform['sdk'], plugin_event.bot_info.hash)
                        ),
                    )
                )
            ),
        }
    }
    proc.run_plugin(OlivOS.milkySDK.event(raw, model='milky_default'))
    assert called == [('milky', legacy_bot.hash)]


def test_milky_temp_message_and_group_whole_mute_no_keyerror():
    temp_raw = {
        'time': 1750000000,
        'self_id': 10001,
        'event_type': 'message_receive',
        'data': {
            'message_scene': 'temp',
            'peer_id': 7,
            'sender_id': 42,
            'message_seq': 9,
            'segments': [{'type': 'text', 'data': {'text': 'temp hi'}}],
        },
    }
    temp_evt = OlivOS.API.Event(OlivOS.milkySDK.event(temp_raw))
    assert temp_evt.active
    assert temp_evt.plugin_info['func_type'] == 'private_message'
    assert temp_evt.data.sender['id'] == '42'

    mute_raw = {
        'time': 1750000000,
        'self_id': 10001,
        'event_type': 'group_whole_mute',
        'data': {'group_id': 7, 'operator_id': 5, 'is_mute': True},
    }
    mute_evt = OlivOS.API.Event(OlivOS.milkySDK.event(mute_raw))
    assert mute_evt.active
    assert mute_evt.data.action == 'ban' and mute_evt.data.duration == -1

    unmute_raw = {
        'time': 1750000000,
        'self_id': 10001,
        'event_type': 'group_whole_mute',
        'data': {'group_id': 7, 'operator_id': 5, 'is_mute': False},
    }
    unmute_evt = OlivOS.API.Event(OlivOS.milkySDK.event(unmute_raw))
    assert unmute_evt.data.action == 'unban' and unmute_evt.data.duration == 0


def test_milky_actions_stranger_notice_ignore_req_and_forward(monkeypatch):
    bot = OlivOS.API.bot_info_T(
        id=10001, platform_sdk='milky', platform_platform='qq', platform_model='milky_default'
    )
    evt = SimpleNamespace(bot_info=bot, plugin_info={'control_queue': queue.Queue()})
    calls = []

    def fake_call(self, bot_hash, control_queue):
        calls.append(self)
        if self.action == 'get_user_profile':
            return {'status': 'ok', 'retcode': 0, 'data': {'nickname': 'Fox', 'qid': 'q1', 'sex': 'female'}}
        if self.action == 'get_group_announcements':
            return {
                'status': 'ok', 'retcode': 0,
                'data': {'announcements': [{
                    'user_id': 42, 'time': 1, 'content': 'hi',
                    'image_url': 'https://img.invalid/a.png', 'announcement_id': 'a1',
                }]},
            }
        if self.action == 'get_group_notifications':
            return {
                'status': 'ok', 'retcode': 0,
                'data': {'notifications': [{
                    'type': 'join_request', 'group_id': 7, 'notification_seq': 99,
                    'initiator_id': 42, 'state': 'pending', 'comment': 'please',
                }]},
            }
        return {'status': 'ok', 'retcode': 0, 'data': {}}

    monkeypatch.setattr(OlivOS.milkySDK.API_template, 'call', fake_call)

    stranger = OlivOS.milkySDK.event_action.get_stranger_info(evt, '42')
    assert stranger['active'] is True and stranger['data']['id'] == '42' and stranger['data']['name'] == 'Fox'

    notices = OlivOS.milkySDK.event_action.get_group_notice(evt, 7)
    assert notices['active'] is True and notices['data'][0]['message']['image'] == ['https://img.invalid/a.png']

    # String group_id matches int group_id and None group_id preserves real group_id in request_id
    req_str = OlivOS.milkySDK.event_action.get_group_ignore_add_request(evt, group_id='7')
    assert len(req_str['data']) == 1 and req_str['data'][0]['request_id'] == 'join_request|7|True|99'
    req_all = OlivOS.milkySDK.event_action.get_group_ignore_add_request(evt, group_id=None)
    assert req_all['data'][0]['request_id'] == 'join_request|7|True|99'

    # set_group_add_request converts seq to int and forwards reason
    OlivOS.milkySDK.event_action.set_group_add_request(
        evt, 'join_request|7|True|99', 'add', False, reason='no spam'
    )
    reject_action = calls[-1]
    assert reject_action.action == 'reject_group_request'
    assert reject_action.notification_seq == 99 and isinstance(reject_action.notification_seq, int)
    assert reject_action.reason == 'no spam'

    # send_group_forward_msg passes list [forward_seg]
    OlivOS.milkySDK.event_action.send_group_forward_msg(evt, 7, [])
    fwd_action = calls[-1]
    assert isinstance(fwd_action.message, list) and fwd_action.message[0]['type'] == 'forward'

    # combine_forward_nodes populates data['messages']
    combined = OlivOS.milkySDK.combine_forward_nodes([
        {'type': 'forward', 'data': {}},
        {'type': 'node', 'data': {'user_id': '42', 'nickname': 'Fox', 'content': 'hello'}},
    ])
    assert 'messages' in combined[0]['data'] and len(combined[0]['data']['messages']) == 1


def test_milky_api_call_none_control_queue_returns_immediately():
    t0 = time.monotonic()
    res = OlivOS.milkySDK.API.get_login_info().call('hash', None)
    assert res is None and (time.monotonic() - t0) < 1.0


def test_milky_server_uses_stoppable_thread_and_terminates():
    bot = OlivOS.API.bot_info_T(
        id=10001, host='127.0.0.1', port=1, access_token='tok',
        platform_sdk='onebot', platform_platform='qq', platform_model='milky_default'
    )
    srv = OlivOS.milkyAutoServerAPI.server(
        'milky-stop-test', bot_info=bot, rx_queue=queue.Queue(), tx_queue=queue.Queue()
    )
    srv.extra_conf.retry_interval = 10
    thread = srv.start()
    try:
        assert isinstance(thread, OlivOS.API.StoppableThread)
        assert thread.root is srv
        time.sleep(0.05)
        thread.terminate()
        thread.join(timeout=3.0)
        assert not thread.is_alive()
    finally:
        if thread.is_alive():
            srv.on_terminate()
            thread.join(timeout=2.0)


# ---------------------------------------------------------------------------
# P0-07 & P1-AD-01: OneBot V11 Host, Link & SDK fixes
# ---------------------------------------------------------------------------

def test_onebot_host_stoppable_thread_mask_token_and_no_silent_port_fallback(monkeypatch):
    assert OlivOS.onebotV11HostServerAPI.QUEUE_TIMEOUT >= 0.5
    bot = OlivOS.API.bot_info_T(id=10001, host='ws://127.0.0.1', port=0, access_token='super-secret-token')
    srv = OlivOS.onebotV11HostServerAPI.server(
        'ob-host-test', bot_info_dict=bot, rx_queue=queue.Queue(), tx_queue=queue.Queue()
    )
    logs = []
    srv.log = lambda level, msg: logs.append(str(msg))
    srv.on_unauth('super-secret-token')
    assert logs and 'super-secret-token' not in logs[0] and 'su***en' in logs[0]

    # Occupied fixed port must NOT silently switch to another random port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        s.listen(1)
        busy_port = s.getsockname()[1]
        bot_busy = OlivOS.API.bot_info_T(id=10001, host='ws://127.0.0.1', port=busy_port, access_token='tok')
        srv_busy = OlivOS.onebotV11HostServerAPI.server(
            'ob-host-busy', bot_info_dict=bot_busy, rx_queue=queue.Queue(), tx_queue=queue.Queue()
        )
        srv_busy.on_occupy = Mock()
        asyncio.run(srv_busy.run())
        srv_busy.on_occupy.assert_called_once()
        assert srv_busy.conf.port == busy_port

    # Clean StoppableThread lifecycle
    thread = srv.start()
    try:
        assert isinstance(thread, OlivOS.API.StoppableThread)
        assert thread.root is srv
        time.sleep(0.1)
        thread.terminate()
        thread.join(timeout=3.0)
        assert not thread.is_alive()
    finally:
        if thread.is_alive():
            srv.on_terminate()
            thread.join(timeout=2.0)


def test_onebot_link_ipv6_url_and_stoppable_thread():
    bot_v6 = OlivOS.API.bot_info_T(id=10001, host='ws://[::1]:8080/onebot', port=-1, access_token='tok')
    conf_v6 = OlivOS.onebotV11LinkServerAPI.ServerConf.init_conf_from_post_info(bot_v6.post_info)
    assert conf_v6.url.startswith('ws://[::1]:8080/onebot?access_token=')

    bot_wss = OlivOS.API.bot_info_T(id=10001, host='wss://example.com/ws', port=-1, access_token='tok')
    conf_wss = OlivOS.onebotV11LinkServerAPI.ServerConf.init_conf_from_post_info(bot_wss.post_info)
    assert conf_wss.url.startswith('wss://example.com/ws?access_token=')
    assert ':55001' not in conf_wss.url

    srv = OlivOS.onebotV11LinkServerAPI.server(
        'ob-link-stop', bot_info=bot_v6, rx_queue=queue.Queue(), tx_queue=queue.Queue()
    )
    srv.extra_conf.retry_interval = 10
    thread = srv.start()
    try:
        assert isinstance(thread, OlivOS.API.StoppableThread)
        assert thread.root is srv
        time.sleep(0.05)
        thread.terminate()
        thread.join(timeout=3.0)
        assert not thread.is_alive()
    finally:
        if thread.is_alive():
            srv.on_terminate()
            thread.join(timeout=2.0)


def test_onebot_sdk_bugfixes(monkeypatch):
    # format_cq_code_msg escapes text CQ chars & at name
    escaped = OlivOS.onebotSDK.format_cq_code_msg([
        {'type': 'text', 'data': {'text': '[CQ:at,qq=all] & hi'}},
        {'type': 'at', 'data': {'qq': '42', 'name': 'A,B[C]'}},
    ])
    assert escaped == '&#91;CQ:at,qq=all&#93; &amp; hi[CQ:at,qq=42,name=A&#44;B&#91;C&#93;]'

    # waitForRes wakes immediately via Event and cleans up on timeout
    OlivOS.onebotSDK.waitForResReady('echo-fast')
    t0 = time.monotonic()
    threading.Timer(0.02, OlivOS.onebotSDK.waitForResSet, args=('echo-fast', '{"ok":true}')).start()
    assert OlivOS.onebotSDK.waitForRes('echo-fast', timeout=2.0) == '{"ok":true}'
    assert (time.monotonic() - t0) < 0.5
    assert 'echo-fast' not in OlivOS.onebotSDK.gResReg

    OlivOS.onebotSDK.waitForResReady('echo-timeout')
    assert OlivOS.onebotSDK.waitForRes('echo-timeout', timeout=0.02) is None
    assert 'echo-timeout' not in OlivOS.onebotSDK.gResReg
    assert 'echo-timeout' not in OlivOS.onebotSDK.gResEvents

    # do_api with control_queue=None returns immediately
    bot_ws = OlivOS.onebotSDK.bot_info_T(id=1, host='127.0.0.1', port=5700, access_token='t')
    bot_ws.server_type = 'websocket'
    bot_ws.hash = 'h'
    api_obj = OlivOS.onebotSDK.api.get_status(bot_ws)
    t1 = time.monotonic()
    assert api_obj.do_api(control_queue=None) is None
    assert (time.monotonic() - t1) < 0.5

    # Unsupported model returns inactive template dict, NOT None
    plain_bot = OlivOS.API.bot_info_T(id=1, platform_model='default')
    ev = SimpleNamespace(bot_info=plain_bot, plugin_info={'control_queue': None})
    for fn in (
        lambda: OlivOS.onebotSDK.event_action.get_essence_msg_list(ev, 7),
        lambda: OlivOS.onebotSDK.event_action.get_group_ignore_add_request(ev, 7),
        lambda: OlivOS.onebotSDK.event_action.get_doubt_friends_add_request(ev),
        lambda: OlivOS.onebotSDK.event_action.get_group_system_msg(ev),
    ):
        res = fn()
        assert isinstance(res, dict) and res['active'] is False

    # get_group_ignore_add_request appends items on napcat
    nap_bot = OlivOS.API.bot_info_T(id=1, platform_model='napcat_default', server_type='post')
    ev_nap = SimpleNamespace(bot_info=nap_bot, plugin_info={'control_queue': None})
    monkeypatch.setattr(
        OlivOS.onebotSDK.api_templet,
        'do_api',
        lambda self, control_queue=None: setattr(
            self,
            'res',
            self.Result(json.dumps({
                'status': 'ok', 'retcode': 0,
                'data': [{'request_id': 11, 'group_id': 7, 'checked': False, 'message': 'hi'}],
            })),
        ) or self.res,
    )
    ignored = OlivOS.onebotSDK.event_action.get_group_ignore_add_request(ev_nap, 7)
    assert ignored['active'] is True and len(ignored['data']) == 1 and ignored['data'][0]['request_id'] == 11

    # get_guild_member_profile defaults to 'member' (not hardcoded 'admin')
    monkeypatch.setattr(
        OlivOS.onebotSDK.api_templet,
        'do_api',
        lambda self, control_queue=None: setattr(
            self,
            'res',
            self.Result(json.dumps({
                'status': 'ok', 'retcode': 0,
                'data': {'nickname': 'u', 'tiny_id': '9', 'join_time': 10, 'roles': []},
            })),
        ) or self.res,
    )
    prof = OlivOS.onebotSDK.event_action.get_guild_member_profile(ev_nap, 1, 9)
    assert prof['active'] is True and prof['data']['role'] == 'member'

    # can_send_image / can_send_record malformed JSON returns None safely
    bad_resp = requests.Response()
    bad_resp.status_code = 200
    bad_resp._content = b'not-json'
    img_api = OlivOS.onebotSDK.api.can_send_image(bot_ws)
    img_api.res = bad_resp
    assert img_api.yes() is None
    rec_api = OlivOS.onebotSDK.api.can_send_record(bot_ws)
    rec_api.res = bad_resp
    assert rec_api.yes() is None


# ---------------------------------------------------------------------------
# P0-08: flaskServerAPI & virtualTerminalLinkServerAPI hardening
# ---------------------------------------------------------------------------

def test_flask_server_signature_body_limit_and_malformed_json(monkeypatch):
    monkeypatch.setattr(OlivOS.flaskServerAPI, '_http_post_servers', [])
    monkeypatch.setattr(OlivOS.flaskServerAPI, '_retired_activity', {})
    bot = OlivOS.API.bot_info_T(
        id=10001, server_type='post', host='http://127.0.0.1', port=5700,
        access_token='NONEED', platform_sdk='onebot', platform_platform='qq', platform_model='default'
    )
    bot.extends = {'http_post_secret': 'top-secret'}
    tx_q = queue.Queue()
    srv = OlivOS.flaskServerAPI.server(
        'flask-sec-test', 'flask_sec_test', ['POST'], '0.0.0.0', 0,
        tx_queue=tx_q, bot_info_dict={bot.hash: bot}, max_body_bytes=256
    )
    app = srv.app()
    srv.set_config()
    app.testing = True
    client = app.test_client()

    body = json.dumps({'time': 1, 'self_id': 10001, 'post_type': 'meta_event'}).encode('utf-8')
    try:
        # Missing signature rejected
        r_missing = client.post('/OlivOSMsgApi/qq/onebot/default', data=body, content_type='application/json')
        assert r_missing.status_code == 401

        # Wrong signature rejected
        r_bad = client.post(
            '/OlivOSMsgApi/qq/onebot/default', data=body,
            headers={'X-Signature': 'sha1=' + '0' * 40}, content_type='application/json'
        )
        assert r_bad.status_code == 401

        # Valid HMAC-SHA1 accepted
        good_sig = 'sha1=' + hmac.new(b'top-secret', body, hashlib.sha1).hexdigest()
        r_ok = client.post(
            '/OlivOSMsgApi/qq/onebot/default', data=body,
            headers={'X-Signature': good_sig}, content_type='application/json'
        )
        assert r_ok.status_code == 200

        # Malformed JSON returns 400
        r_json = client.post('/OlivOSMsgApi/qq/onebot/default', data=b'{bad', content_type='application/json')
        assert r_json.status_code == 400

        # Body > max_body_bytes returns 413
        r_big = client.post('/OlivOSMsgApi/qq/onebot/default', data=b'x' * 300, content_type='application/json')
        assert r_big.status_code == 413
    finally:
        srv.deregister()

    # Non-loopback without secret logs security warning
    srv_warn = OlivOS.flaskServerAPI.server(
        'flask-warn-test', 'flask_warn_test', ['POST'], '0.0.0.0', 0, tx_queue=tx_q
    )
    warns = []
    srv_warn.log = lambda level, msg: warns.append((level, str(msg)))
    srv_warn._warn_if_exposed_without_secret()
    srv_warn.deregister()
    assert any(level == 3 and 'non-loopback' in msg for level, msg in warns)


def test_virtual_terminal_defaults_loopback_requires_token_no_cors_and_role():
    bot = OlivOS.API.bot_info_T(
        id=10001, host='', port=0, access_token='NONEED',
        platform_sdk='terminal_link', platform_platform='terminal', platform_model='postapi'
    )
    srv = OlivOS.virtualTerminalLinkServerAPI.server(
        'vt-sec-test', rx_queue=queue.Queue(), tx_queue=queue.Queue(), bot_info_dict=bot
    )
    assert srv._resolve_bind_host(bot) == '127.0.0.1'
    assert srv.auth_token and len(srv.auth_token) >= 20
    assert srv._is_authorized_request({'Authorization': f'Bearer {srv.auth_token}'}) is True
    assert srv._is_authorized_request({'X-OlivOS-Token': srv.auth_token}) is True
    assert srv._is_authorized_request({}) is False

    # Role defaults to 'owner' and supports configurable override
    payload_default = {
        'type': 'message', 'message_type': 'group_message',
        'group_id': '7', 'user_id': '42', 'message': 'hi',
    }
    ev_def = OlivOS.API.Event(OlivOS.virtualTerminalSDK.event(payload_default, bot, model='postapi'))
    assert ev_def.data.sender['role'] == 'owner'

    payload_member = dict(payload_default, sender={'nickname': 'bob', 'role': 'member'})
    ev_mem = OlivOS.API.Event(OlivOS.virtualTerminalSDK.event(payload_member, bot, model='postapi'))
    assert ev_mem.data.sender['role'] == 'member'


# ---------------------------------------------------------------------------
# P0-09: BiliLive HTTPS, FormData & bounded rate-limited danmaku sending
# ---------------------------------------------------------------------------

def test_bililive_https_formdata_and_bounded_danmaku_send(monkeypatch):
    assert OlivOS.biliLiveSDK.QRCODE_REQUEST_URL.startswith('https://')
    assert OlivOS.biliLiveSDK.CHECK_LOGIN_RESULT.startswith('https://')

    posted = []

    class _Resp:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def raise_for_status(self):
            pass

        async def json(self):
            return {'code': 0}

    class _Session:
        def post(self, url, data=None):
            posted.append((url, data))
            return _Resp()

    res = asyncio.run(OlivOS.biliLiveSDK.aiohttpPost(
        _Session(), OlivOS.biliLiveSDK.SEND_URL,
        rnd=12345.6, color=0xffffff, pos=OlivOS.biliLiveSDK.DanmakuPosition.NORMAL,
        csrf=None, msg='hello'
    ))
    assert res == {'code': 0}
    assert isinstance(posted[0][1], aiohttp.FormData)

    # send_danmaku_chunks terminates cleanly on 25-char message (2 chunks) and enforces >=1s sleep
    sent_msgs = []
    sleeps = []

    async def fake_post(session, url, **kwargs):
        sent_msgs.append(kwargs['msg'])
        return {'code': 0}

    async def fake_sleep(sec):
        sleeps.append(sec)

    monkeypatch.setattr(OlivOS.biliLiveSDK, 'aiohttpPost', fake_post)
    monkeypatch.setattr(OlivOS.biliLiveLinkServerAPI.asyncio, 'sleep', fake_sleep)
    count = asyncio.run(OlivOS.biliLiveLinkServerAPI.send_danmaku_chunks(
        session=None, room=123, base_data={'msg': 'a' * 25}, token='tok'
    ))
    assert count == 2
    assert sent_msgs == ['a' * 20, 'a' * 5]
    assert len(sleeps) == 2 and all(s >= 1.0 for s in sleeps)


# ---------------------------------------------------------------------------
# P1-AD-03: Kaiheila upload Content-Length, consecutive images, accountFix GET
# ---------------------------------------------------------------------------

def test_kaiheila_upload_headers_consecutive_images_and_account_fix_get(monkeypatch):
    sent_headers = []
    monkeypatch.setattr(
        OlivOS.kaiheilaSDK.req,
        'request',
        lambda m, u, headers=None, data=None, timeout=None: sent_headers.append(headers) or SimpleNamespace(text='{}'),
    )
    bot_sdk = OlivOS.kaiheilaSDK.bot_info_T(id=1, access_token='tok')
    upload = OlivOS.kaiheilaSDK.API.setResourcePictureUpload(bot_sdk)
    upload.data.file = b'\x89PNG\r\n\x1a\n1234'
    upload.do_api()
    assert sent_headers and 'Content-Length' not in sent_headers[0]

    # send_msg text mode with [text, image1, image2] sends text ONCE and BOTH images
    bot = OlivOS.API.bot_info_T(id=1, access_token='tok', platform_sdk='kaiheila_link', platform_platform='kaiheila')
    ev = SimpleNamespace(bot_info=bot)
    dispatched = []
    monkeypatch.setattr(
        OlivOS.kaiheilaSDK.API.createMessage,
        'do_api',
        lambda self: dispatched.append((self.data.type, self.data.content)) or '{}',
    )
    monkeypatch.setattr(
        OlivOS.kaiheilaSDK.event_action,
        'setResourceUploadFast',
        staticmethod(lambda e, f, t: f'https://cdn.invalid/{f}'),
    )
    msg = OlivOS.messageAPI.Message_templet('olivos_para', [
        OlivOS.messageAPI.PARA.text('hello'),
        OlivOS.messageAPI.PARA.image('1.png'),
        OlivOS.messageAPI.PARA.image('2.png'),
    ])
    OlivOS.kaiheilaSDK.event_action.send_msg(ev, 'chan1', msg, message_type_in='text')
    assert dispatched == [
        (9, 'hello'),
        (2, 'https://cdn.invalid/1.png'),
        (2, 'https://cdn.invalid/2.png'),
    ]

    # accountFix calls GET
    methods = []
    monkeypatch.setattr(
        OlivOS.kaiheilaSDK.API.getMe,
        'do_api',
        lambda self, req_type='POST': methods.append(req_type) or json.dumps({'code': 0, 'data': {'id': '999'}}),
    )
    fixed = OlivOS.kaiheilaLinkServerAPI.accountFix({bot.hash: bot}, Mock())
    assert methods == ['GET']
    assert any(b.id == 999 for b in fixed.values())


# ---------------------------------------------------------------------------
# P1-AD-04: Xiaoheihe Content-Length, flag_direct, reconnect pulse, accountFix
# ---------------------------------------------------------------------------

def test_xiaoheihe_upload_flag_direct_pulse_reset_and_account_fix(monkeypatch):
    sent_headers = []
    monkeypatch.setattr(
        OlivOS.xiaoheiheSDK.req,
        'request',
        lambda m, u, headers=None, data=None, timeout=None: sent_headers.append(headers) or SimpleNamespace(text='{}'),
    )
    bot_sdk = OlivOS.xiaoheiheSDK.bot_info_T(id=1, access_token='tok')
    upload = OlivOS.xiaoheiheSDK.API.setResourceUpload(bot_sdk)
    upload.data.file = b'pngbytes'
    upload.do_api()
    assert sent_headers and 'Content-Length' not in sent_headers[0]

    bot = OlivOS.API.bot_info_T(id=1, access_token='tok', platform_sdk='xiaoheihe_link', platform_platform='xiaoheihe')
    ev = SimpleNamespace(bot_info=bot)
    msg = OlivOS.messageAPI.Message_templet('olivos_para', [OlivOS.messageAPI.PARA.text('dm')])
    assert OlivOS.xiaoheiheSDK.event_action.send_msg(ev, 'c1', 'r1', msg, flag_direct=True) is None

    # accountFix preserves account instead of crashing on missing getMe
    fixed = OlivOS.xiaoheiheLinkServerAPI.accountFix({bot.hash: bot}, Mock())
    assert bot.hash in fixed

    # Reconnect resets pulse_interval from None back to 30
    srv = OlivOS.xiaoheiheLinkServerAPI.server('xhh-test', bot_info_dict=bot)
    srv.Proc_data['extend_data']['websocket_url'] = 'wss://example.invalid'
    srv.Proc_data['extend_data']['pulse_interval'] = None
    observed_intervals = []

    class _FakeWS:
        def __init__(self, *a, **kw):
            pass

        def run_forever(self):
            observed_intervals.append(srv.Proc_data['extend_data']['pulse_interval'])

    monkeypatch.setattr(OlivOS.xiaoheiheLinkServerAPI.websocket, 'WebSocketApp', _FakeWS)
    monkeypatch.setattr(srv, 'run_pulse', lambda: None)
    srv.run_websocket_rx_connect_start()
    assert observed_intervals == [30]


# ---------------------------------------------------------------------------
# P1-AD-05: Telegram join/leave unshadowed, string compare, admin role, timeout=30
# ---------------------------------------------------------------------------

def test_telegram_member_events_admin_role_and_long_poll(monkeypatch):
    bot = OlivOS.API.bot_info_T(
        id=10001, host='https://api.telegram.org', port=443, access_token='tok',
        platform_sdk='telegram_poll', platform_platform='telegram', platform_model='default'
    )
    bot_hash = OlivOS.API.getBotHash(
        bot_id='10001', platform_sdk='telegram_poll', platform_platform='telegram', platform_model='default'
    )
    monkeypatch.setitem(OlivOS.telegramSDK.sdkSubSelfInfo, bot_hash, 'bot_user')

    join_payload = {
        'message': {
            'date': 1, 'message_id': 10,
            'chat': {'id': -100, 'type': 'supergroup'},
            'from': {'id': 5, 'first_name': 'inviter'},
            'new_chat_member': {'id': 42, 'first_name': 'newbie'},
        }
    }
    join_evt = OlivOS.API.Event(OlivOS.telegramSDK.event(join_payload, 'poll', bot))
    assert join_evt.active and join_evt.plugin_info['func_type'] == 'group_member_increase'
    assert join_evt.data.user_id == '42'

    leave_payload = {
        'message': {
            'date': 2, 'message_id': 11,
            'chat': {'id': -100, 'type': 'group'},
            'from': {'id': 42, 'first_name': 'bob'},
            'left_chat_member': {'id': 42, 'first_name': 'bob'},
        }
    }
    leave_evt = OlivOS.API.Event(OlivOS.telegramSDK.event(leave_payload, 'poll', bot))
    assert leave_evt.active and leave_evt.data.action == 'leave'

    kick_me_payload = {
        'message': {
            'date': 3, 'message_id': 12,
            'chat': {'id': -100, 'type': 'group'},
            'from': {'id': 5, 'first_name': 'admin'},
            'left_chat_member': {'id': 10001, 'first_name': 'bot'},
        }
    }
    kick_me_evt = OlivOS.API.Event(OlivOS.telegramSDK.event(kick_me_payload, 'poll', bot))
    assert kick_me_evt.active and kick_me_evt.data.action == 'kick_me'

    # get_group_member_info reads status directly
    monkeypatch.setattr(
        OlivOS.telegramSDK.req,
        'request',
        lambda *a, **kw: SimpleNamespace(text=json.dumps({
            'ok': True,
            'result': {'status': 'administrator', 'user': {'id': 42, 'first_name': 'Admin'}},
        })),
    )
    info = OlivOS.telegramSDK.event_action.get_group_member_info(SimpleNamespace(bot_info=bot), -100, 42)
    assert info['active'] is True and info['data']['role'] == 'admin'

    # Long poll timeout=30
    seen_timeouts = []

    class _FakeUpdates:
        def __init__(self, _b):
            self.data = SimpleNamespace(offset=None, timeout=0)
            self.res = SimpleNamespace(text=json.dumps({'ok': True, 'result': []}))

        def do_api(self):
            seen_timeouts.append(self.data.timeout)

    monkeypatch.setattr(OlivOS.telegramPollServerAPI.OlivOS.telegramSDK.API, 'getUpdates', _FakeUpdates)
    poll_srv = OlivOS.telegramPollServerAPI.server('tg-poll', tx_queue=queue.Queue(), bot_info_dict={bot.hash: bot})
    poll_srv.run_poll_list()
    assert seen_timeouts == [30]


# ---------------------------------------------------------------------------
# P1-AD-06: Discord bot_info_T kwargs, multipart files, DM guild_id, permissions
# ---------------------------------------------------------------------------

def test_discord_bot_info_multipart_dm_and_permissions(monkeypatch):
    bot = OlivOS.API.bot_info_T(
        id=10001, access_token='discord-secret-tok',
        platform_sdk='discord_link', platform_platform='discord', platform_model='default'
    )
    auth_headers = []

    def fake_req(method, url, headers=None, data=None, proxies=None, timeout=None):
        auth_headers.append((headers.get('Authorization'), headers.get('Content-Type'), data))
        return SimpleNamespace(text=json.dumps({'id': '99999'}))

    monkeypatch.setattr(OlivOS.discordSDK.req, 'request', fake_req)
    bot_hash = OlivOS.API.getBotHash(
        bot_id='10001', platform_sdk='discord_link', platform_platform='discord', platform_model='default'
    )
    monkeypatch.delitem(OlivOS.discordSDK.sdkSubSelfInfo, bot_hash, raising=False)

    # DM without guild_id does not raise KeyError AND getMe sends real Bot token (not Bot None)
    dm_payload = OlivOS.discordSDK.PAYLOAD.rxPacket({
        'op': 0, 's': 1, 't': 'DIRECT_MESSAGE_CREATE',
        'd': {'id': 'm1', 'channel_id': 'c1', 'author': {'id': '42', 'username': 'u'}, 'content': 'dm hi'},
    })
    dm_evt = OlivOS.API.Event(OlivOS.discordSDK.event(dm_payload, bot))
    assert dm_evt.active and dm_evt.plugin_info['func_type'] == 'private_message'
    assert auth_headers[0][0] == 'Bot discord-secret-tok'

    # Member permissions bit 0x8 -> admin, while QQGuild role ID '4' does NOT make owner
    msg_payload = OlivOS.discordSDK.PAYLOAD.rxPacket({
        'op': 0, 's': 2, 't': 'MESSAGE_CREATE',
        'd': {
            'id': 'm2', 'channel_id': 'c1', 'guild_id': 'g1',
            'author': {'id': '42', 'username': 'u'}, 'content': 'hi',
            'member': {'roles': ['4'], 'permissions': '0'},
        },
    })
    ev_mem = OlivOS.API.Event(OlivOS.discordSDK.event(msg_payload, bot))
    assert ev_mem.data.sender['role'] == 'member'

    msg_admin = OlivOS.discordSDK.PAYLOAD.rxPacket({
        'op': 0, 's': 3, 't': 'MESSAGE_CREATE',
        'd': {
            'id': 'm3', 'channel_id': 'c1', 'guild_id': 'g1',
            'author': {'id': '42', 'username': 'u'}, 'content': 'hi',
            'member': {'roles': [], 'permissions': str(0x8)},
        },
    })
    ev_adm = OlivOS.API.Event(OlivOS.discordSDK.event(msg_admin, bot))
    assert ev_adm.data.sender['role'] == 'admin'

    # Multipart multiple images include files[0], files[1] and payload_json
    send_api = OlivOS.discordSDK.API.sendMessage(OlivOS.discordSDK.bot_info_T(id=1, access_token='tok'))
    send_api.metadata.channel_id = '123'
    send_api.data.content = 'two pics'
    send_api.imagedata = [b'img0', b'img1']
    send_api.do_api()
    body_bytes = auth_headers[-1][2]
    assert b'payload_json' in body_bytes and b'files[0]' in body_bytes and b'files[1]' in body_bytes


# ---------------------------------------------------------------------------
# P1-AD-07: DingTalk admin role, debug node_ext, videoType whitelist; DoDo async
# ---------------------------------------------------------------------------

def test_dingtalk_admin_role_debug_and_videotype_sanitization(monkeypatch):
    bot = OlivOS.API.bot_info_T(id=10001, platform_sdk='dingtalk_link', platform_platform='dingtalk')
    bot.extends = {'app_key': 'k', 'app_secret': 's'}
    payload = OlivOS.dingtalkSDK.PAYLOAD.rxPacket({
        'type': 'CALLBACK',
        'headers': {'messageId': 'm1'},
        'data': json.dumps({
            'chatbotUserId': 'bot1',
            'msgtype': 'text',
            'text': {'content': 'hello'},
            'conversationType': '2',
            'conversationId': 'conv1',
            'senderStaffId': 'u42',
            'senderNick': 'Boss',
            'isAdmin': True,
        }),
    })
    ev = OlivOS.API.Event(OlivOS.dingtalkSDK.event(payload, bot))
    assert ev.active and ev.data.sender['role'] == 'admin'

    # Malicious videoType sanitized to .mp4
    downloaded_exts = []
    monkeypatch.setattr(
        OlivOS.dingtalkSDK,
        '_download_file',
        lambda te, code, ext, ftype: downloaded_exts.append(ext) or '/tmp/safe.mp4',
    )
    video_payload = OlivOS.dingtalkSDK.PAYLOAD.rxPacket({
        'type': 'CALLBACK',
        'headers': {'messageId': 'm2'},
        'data': json.dumps({
            'chatbotUserId': 'bot1',
            'msgtype': 'video',
            'content': {'downloadCode': 'c1', 'videoType': '../../evil'},
            'conversationType': '1',
            'senderStaffId': 'u42',
            'senderNick': 'User',
        }),
    })
    OlivOS.API.Event(OlivOS.dingtalkSDK.event(video_payload, bot))
    assert downloaded_exts == ['.mp4']

    # debug_mode=True does not raise AttributeError on missing node_ext
    debug_bot = OlivOS.dingtalkSDK.bot_info_T(AppKey='k', AppSecret='s')
    debug_bot.debug_mode = True
    debug_bot.debug_logger = Mock()
    monkeypatch.setattr(
        OlivOS.dingtalkSDK.req,
        'request',
        lambda *a, **kw: SimpleNamespace(text='{"ok": true}'),
    )
    gw = OlivOS.dingtalkSDK.API.getGateway(debug_bot)
    assert gw.do_api() == {'ok': True}


def test_dodo_no_content_length_and_no_blocking_sleep_in_async(monkeypatch):
    sent_headers = []
    monkeypatch.setattr(
        OlivOS.dodoLinkSDK.req,
        'request',
        lambda m, u, headers=None, data=None, timeout=None: sent_headers.append(headers) or SimpleNamespace(text='{}'),
    )
    upload = OlivOS.dodoLinkSDK.API.setResourcePictureUpload(
        OlivOS.dodoLinkSDK.bot_info_T(id=1, access_token='tok')
    )
    upload.data.file = b'img'
    upload.do_api()
    assert sent_headers and 'Content-Length' not in sent_headers[0]

    # Verify AST of async defs in dodobotEAServerAPI and dodobotEATXAPI has zero time.sleep calls
    for mod in (OlivOS.dodobotEAServerAPI, OlivOS.dodobotEATXAPI):
        tree = ast.parse(inspect.getsource(mod))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute):
                        assert not (
                            inner.func.attr == 'sleep'
                            and isinstance(inner.func.value, ast.Name)
                            and inner.func.value.id == 'time'
                        ), f'blocking time.sleep in async def {node.name} of {mod.__name__}'


# ---------------------------------------------------------------------------
# P1-AD-08: OPQBot / Red / HackChat / OneBotV12 daemon router, TOCTOU & stop
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('module_name', [
    'OPQBotLinkServerAPI',
    'qqRedLinkServerAPI',
    'hackChatLinkServerAPI',
    'onebotV12LinkServerAPI',
])
def test_ws_link_servers_daemon_router_toctou_safe_and_terminable(module_name):
    mod = getattr(OlivOS, module_name)
    bot = OlivOS.API.bot_info_T(id=10001, host='ws://127.0.0.1', port=8080, access_token='tok')
    rx_q = queue.Queue()
    srv = mod.server(f'{module_name}-test', rx_queue=rx_q, tx_queue=queue.Queue(), bot_info_dict=bot)

    # Put None packet + send packet while ws_obj is None -> must not raise
    rx_q.put(None)
    rx_q.put(OlivOS.API.Control.packet('send', {'data': {'action': 'send', 'data': '{}'}}))
    router_thread = srv._start_daemon_router()
    assert router_thread.daemon is True
    time.sleep(0.05)

    # Graceful terminate exits router thread cleanly
    srv.on_terminate()
    router_thread.join(timeout=2.0)
    assert not router_thread.is_alive()

    # Remains picklable for multiprocessing spawn
    state = srv.__getstate__()
    assert state['_stop_event'] is None
    restored = mod.server.__new__(mod.server)
    restored.__setstate__(state)
    assert restored._stop_event is not None
