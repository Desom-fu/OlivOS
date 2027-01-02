"""Batch 6 回归测试：WebUI 前后端安全、锁粒度、SSRF/DNS-Pinning、主题与性能修复验证。"""

import asyncio
import base64
import gzip
import importlib
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from OlivOS.core.web import wsgiBridgeAPI
from OlivOS.webUI import authAPI, pageAPI, pluginMarketAPI, themeBundleAPI
from webui_test_support import make_host


ROOT = Path(__file__).resolve().parents[1]
WEBUI_DIR = ROOT / 'OlivOS' / 'webUI'
STATIC_DIR = WEBUI_DIR / 'static'


# ---------------------------------------------------------------------------
# P1-01: scrypt 登录验证在 host.lock 之外执行
# ---------------------------------------------------------------------------

def test_p1_01_authenticate_runs_scrypt_outside_host_lock(tmp_path, monkeypatch):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        lock_free_inside_verify = []
        original_verify = authAPI.verify

        def spy_verify(secret, credentials):
            acquired = host.lock.acquire(blocking=False)
            lock_free_inside_verify.append(acquired)
            if acquired:
                host.lock.release()
            return original_verify(secret, credentials)

        monkeypatch.setattr(authAPI, 'verify', spy_verify)
        status, rev = host.authenticate_with_revision(
            '', '127.0.0.1', password=host.test_password,
        )
        assert status == 200
        assert rev == host.credentials['revision']
        assert lock_free_inside_verify == [True]
    finally:
        host.on_terminate()


# ---------------------------------------------------------------------------
# P1-02: serverAPI 未鉴权请求体前置拒绝 & wsgiBridgeAPI 默认最大请求体
# ---------------------------------------------------------------------------

def test_p1_02_server_api_rejects_unauth_before_reading_body(tmp_path):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        body_read_called = []

        class _FakeContent:
            async def iter_chunked(self, _size):
                body_read_called.append(True)
                yield b'x' * 1024

        class _FakeRequest:
            path = '/api/accounts'
            method = 'POST'
            headers = {'Host': '127.0.0.1:2048'}
            content_length = 50 * 1024 * 1024
            content = _FakeContent()
            remote = '127.0.0.1'
            query_string = ''
            raw_path = '/api/accounts'
            scheme = 'http'

        async def _run():
            return await host.http(_FakeRequest())

        resp = asyncio.run(_run())
        assert resp.status == 401
        assert body_read_called == []
    finally:
        host.on_terminate()


def test_p1_02_wsgi_bridge_enforces_default_and_custom_max_body():
    assert wsgiBridgeAPI.DEFAULT_CLIENT_MAX_SIZE == 16 * 1024 * 1024

    def _app(_environ, start_response):
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'ok']

    bridge = wsgiBridgeAPI.WSGIServer(('127.0.0.1', 0), _app, client_max_size=16)

    class _FakeContent:
        async def iter_chunked(self, _size):
            yield b'a' * 32

    class _FakeReq:
        method = 'POST'
        path = '/upload'
        host = '127.0.0.1:8080'
        query_string = ''
        headers = {'Host': '127.0.0.1:8080'}
        content_length = None
        content = _FakeContent()
        remote = '127.0.0.1'
        scheme = 'http'

    resp = asyncio.run(bridge._handle(_FakeReq()))
    assert resp.status == 413


# ---------------------------------------------------------------------------
# P1-03: 全敏感路由复核 webui_auth_revision / safe_url password / confirm_non_loopback / theme_asset_cache 锁
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('method,path,body', [
    ('POST', '/api/accounts', {'accounts': [], 'revision': 'rev1'}),
    ('PUT', '/api/plugins/priority', {'plugins': {'demo': 1}, 'revision': 'rev1'}),
    ('PUT', '/api/plugins/accounts', {'plugins': {'demo': {'disabled_accounts': []}}, 'revision': 'rev1'}),
    ('POST', '/api/plugins/reload', {}),
    ('POST', '/api/plugin_event', {'namespace': 'demo', 'event': 'ping'}),
    ('DELETE', '/api/themes/demo-theme', None),
    ('PUT', '/api/update/settings', {'channel': 'latest'}),
    ('POST', '/api/update/install', {'candidate_id': 'c1'}),
    ('POST', '/api/update/cancel', {'request_id': 'req1', 'started_at': 1.0}),
    ('POST', '/api/restart', {}),
    ('POST', '/api/exit', {}),
])
def test_p1_03_stale_auth_revision_rejected_on_sensitive_routes(tmp_path, monkeypatch, method, path, body):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        orig_auth = host.authenticate_with_revision

        def _stale_auth(token, remote, password=None, ticket=None):
            status, _rev = orig_auth(token, remote, password=password, ticket=ticket)
            return status, 'stale-revision-id'

        monkeypatch.setattr(host, 'authenticate_with_revision', _stale_auth)
        client = host.app.test_client()
        client.environ_base['HTTP_X_AUTH_TOKEN'] = host.test_token
        resp = client.open(path, method=method, json=body)
        assert resp.status_code == 401
    finally:
        host.on_terminate()


def test_p1_03_safe_url_rejects_password():
    assert pageAPI.safe_url('https://example.com/docs') is True
    assert pageAPI.safe_url('https://user@example.com/docs') is False
    assert pageAPI.safe_url('https://:secret@example.com/docs') is False
    assert pageAPI.safe_url('https://user:pass@example.com/docs') is False
    assert pageAPI.safe_url('javascript:alert(1)') is False


def test_p1_03_settings_raw_requires_confirm_non_loopback(tmp_path):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        conf_path = tmp_path / 'conf' / 'basic.json'
        conf_path.parent.mkdir(parents=True, exist_ok=True)
        client = host.app.test_client()
        client.environ_base['HTTP_X_AUTH_TOKEN'] = host.test_token
        raw_get = client.get('/api/settings/raw')
        assert raw_get.status_code == 200
        payload = raw_get.json
        data = __import__('json').loads(payload['text'])
        data.setdefault('models', {}).setdefault('OlivOS_webUI', {}).setdefault('server', {})['host'] = '0.0.0.0'
        new_text = __import__('json').dumps(data, ensure_ascii=False, indent=4)
        resp = client.put('/api/settings/raw', json={
            'text': new_text,
            'revision': payload['revision'],
            'confirm_dangerous': True,
        })
        assert resp.status_code == 400
        assert resp.json.get('code') == 'confirm_non_loopback_required'
    finally:
        host.on_terminate()


def test_p1_03_theme_asset_cache_concurrent_access(tmp_path):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        def _fetch(_i):
            c = host.app.test_client()
            r = c.get('/static/themeData.js')
            assert r.status_code == 200
            return len(r.data)

        with ThreadPoolExecutor(max_workers=6) as pool:
            sizes = list(pool.map(_fetch, range(12)))
        assert len(set(sizes)) == 1 and sizes[0] > 0
    finally:
        host.on_terminate()


# ---------------------------------------------------------------------------
# P1-04: 插件市场 SSRF (CGNAT / 6to4 / Teredo) + DNS-Pinning + 原子取消不跨线程 close
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('addr', [
    '100.64.0.1',
    '100.127.255.254',
    '2002:7f00:0001::1',
    '2001:0000:4136:e378:8000:63bf:3fff:fdd2',
    '127.0.0.1',
    '169.254.169.254',
    '::1',
])
def test_p1_04_market_blocks_cgnat_6to4_teredo_non_public_ips(addr):
    assert pluginMarketAPI.is_non_public_ip(addr) is True


def test_p1_04_market_verify_and_resolve_pins_public_ip():
    url, ips = pluginMarketAPI._verify_and_resolve_url_target(
        'https://example.org/catalog.json',
        allow_private_network=False,
        resolver=lambda _host, _port: ['93.184.216.34'],
    )
    assert url == 'https://example.org/catalog.json'
    assert ips == ['93.184.216.34']

    with pytest.raises(pluginMarketAPI.MarketSecurityError):
        pluginMarketAPI._verify_and_resolve_url_target(
            'https://rebind.example/catalog.json',
            allow_private_network=False,
            resolver=lambda _host, _port: ['100.64.1.2'],
        )


def test_p1_04_cancel_task_does_not_close_response_cross_thread(tmp_path):
    from types import SimpleNamespace
    mgr = pluginMarketAPI.MarketManager(SimpleNamespace(root=tmp_path))
    fake_resp = MagicMock()
    cancel_event = threading.Event()
    with mgr.lock:
        mgr.tasks['t1'] = {
            'task_id': 't1',
            'source_id': 'official',
            'source_name': 'Official',
            'namespace': 'demo',
            'name': 'Demo',
            'tag': 'v1',
            'version': '1.0',
            'svn': 1,
            'target_dir': 'app',
            'status': 'downloading',
            'downloaded': 0,
            'total': 100,
            'percent': 0,
            'speed_bps': 0,
            'mirror_id': 'direct',
            'resumed_from': 0,
            'upload_id': None,
            'stage_summary': None,
            'error': None,
            'cancelled': False,
            'attempts': [],
            'created_at': 0,
            'updated_at': 0,
            'cancel_event': cancel_event,
            'response': fake_resp,
        }
    result = mgr.cancel_task('t1')
    assert result['cancelled'] is True
    assert cancel_event.is_set()
    fake_resp.close.assert_not_called()
    mgr.shutdown()
    fake_resp.close.assert_not_called()


# ---------------------------------------------------------------------------
# P1-19: SW 内容哈希与主题预缓存 / ETag + 304 + gzip / theme token 校验
# ---------------------------------------------------------------------------

def test_p1_19_service_worker_content_hash_and_theme_precache(tmp_path):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        client = host.app.test_client()
        resp = client.get('/service-worker.js')
        assert resp.status_code == 200
        assert resp.headers['Cache-Control'] == 'no-store'
        script = resp.get_data(as_text=True)
        match = re.search(r"const CACHE_NAME = 'olivos-webui-([0-9a-f]{12})';", script)
        assert match is not None, 'Service Worker CACHE_NAME must carry a 12-hex content hash'
        assert 'files.theme' in script
    finally:
        host.on_terminate()


def test_p1_19_static_cache_etag_304_and_gzip(tmp_path):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        client = host.app.test_client()
        r1 = client.get('/static/app.js', headers={'Accept-Encoding': 'gzip'})
        assert r1.status_code == 200
        assert r1.headers['Cache-Control'] == 'public, max-age=3600'
        assert r1.headers.get('Content-Encoding') == 'gzip'
        assert 'Accept-Encoding' in r1.headers.get('Vary', '')
        etag = r1.headers.get('ETag')
        assert etag
        raw_js = gzip.decompress(r1.data).decode('utf-8')
        assert 'openPluginPage' in raw_js

        r2 = client.get('/static/app.js', headers={'If-None-Match': etag})
        assert r2.status_code == 304
        assert r2.data == b''

        r3 = client.get('/static/app.js?v=20270102')
        assert r3.status_code == 200
        assert r3.headers['Cache-Control'] == 'public, max-age=31536000, immutable'

        rt = client.get('/static/themeData.js')
        assert rt.status_code == 200
        assert rt.headers['Cache-Control'] == 'public, max-age=0, must-revalidate'
        assert rt.headers.get('ETag')
        rt_304 = client.get('/static/themeData.js', headers={'If-None-Match': rt.headers['ETag']})
        assert rt_304.status_code == 304

        rsf = client.get('/static/static-files.json')
        assert rsf.headers['Cache-Control'] == 'no-store'
    finally:
        host.on_terminate()


@pytest.mark.parametrize('bad_value', [
    'red; background: url(https://evil.example)',
    'red} body { display: none',
    '1px\ncolor: red',
    '</style><script>alert(1)</script>',
    'javascript:alert(1)',
    'data:text/css,body{}',
    'expression(alert(1))',
    'behavior: url(x.htc)',
    '-moz-binding: url(x.xml)',
    'a' * 1025,
])
def test_p1_19_theme_token_validation_blocks_css_injection(bad_value):
    with pytest.raises(ValueError):
        themeBundleAPI._validate_tokens({'--accent': bad_value}, 'tokens.shared')


# ---------------------------------------------------------------------------
# P2-08 & PERF-01: authAPI POSIX lstat / WS 事件驱动唤醒 / 前端契约回归
# ---------------------------------------------------------------------------

def test_p2_08_auth_api_posix_symlink_rejected(tmp_path, monkeypatch):
    target = tmp_path / 'secret.json'
    target.write_text('{}', encoding='utf-8')
    fake_lstat = MagicMock(return_value=MagicMock(st_mode=0o120777))
    monkeypatch.setattr(authAPI.os, 'lstat', fake_lstat)
    with pytest.raises(OSError):
        authAPI._reject_posix_symlink(target)


def test_p2_08_perf_01_ws_publish_wakes_waiter_immediately(tmp_path):
    host = make_host(root_path=tmp_path, rx_queue=queue.Queue(), control_queue=queue.Queue())
    try:
        async def _check_wakeup():
            loop = asyncio.get_running_loop()
            ev = asyncio.Event()
            with host.lock:
                host._ws_waiters.add((loop, ev))
            start = time.monotonic()

            def _pub():
                time.sleep(0.03)
                host.publish('events', {'type': 'ping'})

            t = threading.Thread(target=_pub, daemon=True)
            t.start()
            await asyncio.wait_for(ev.wait(), timeout=0.5)
            elapsed = time.monotonic() - start
            t.join(timeout=1.0)
            with host.lock:
                host._ws_waiters.discard((loop, ev))
            return elapsed

        elapsed = asyncio.run(_check_wakeup())
        assert elapsed < 0.35
    finally:
        host.on_terminate()


def test_p0_06_p1_19_p2_08_frontend_security_and_a11y_contracts():
    app_js = (STATIC_DIR / 'app.js').read_text(encoding='utf-8')
    theme_js = (STATIC_DIR / 'theme.js').read_text(encoding='utf-8')
    tt_js = (WEBUI_DIR / 'themes' / 'tactical-terminal' / 'theme.js').read_text(encoding='utf-8')
    style_css = (STATIC_DIR / 'style.css').read_text(encoding='utf-8')
    index_html = (STATIC_DIR / 'index.html').read_text(encoding='utf-8')

    # P0-06: plugin iframe MessageChannel + taint on unexpected load + Origin.from + same-origin strip
    assert 'new MessageChannel()' in app_js
    assert 'entry.tainted = true' in app_js
    assert 'globalThis.Origin?.from' in app_js
    assert 'sameOrigin ? pluginSandbox : externalSandbox' in app_js
    assert 'olivos:auth-changed' in app_js and 'olivos:auth-changed' in theme_js

    # P0-06: tactical-terminal login polling guard
    assert 'function canPollLogs' in tt_js
    assert 'error?.status === 429' in tt_js
    assert 'function isAuthenticated()' in theme_js

    # P1-19: theme lazy previews + deferred behaviors + strict safeMarketHttpsUrl + status dedupe + pagehide cleanup
    assert 'ensurePreviews' in theme_js and 'ensurePreviews' in app_js
    assert '<script src="/static/themeBehaviors.js" defer></script>' in index_html
    assert 'parsed.username || parsed.password' in app_js
    assert 'pendingStatusRequest' in app_js
    assert 'overlayScrollbarAPI?.dispose?.()' in app_js

    # P2-08: Raw JSON no Tab trap + mobile sidebar inert/dialog ARIA + iOS anti-zoom 16px + scrollbar AbortController
    assert "event.key !== ']'" in app_js
    assert 'sidebar.inert = collapsed' in app_js
    assert "sidebar.setAttribute('role', 'dialog')" in app_js
    assert 'new AbortController()' in app_js
    assert 'font-size: max(16px, 1rem);' in style_css


def test_qa_01_embedded_static_data_has_hashed_service_worker():
    static_data_py = WEBUI_DIR / 'staticData.py'
    if not static_data_py.is_file():
        pytest.skip('staticData.py not generated yet')
    mod = importlib.import_module('OlivOS.webUI.staticData')
    importlib.reload(mod)
    sw = base64.b64decode(''.join(mod.FILES['service-worker.js'])).decode('utf-8')
    assert re.search(r"const CACHE_NAME = 'olivos-webui-[0-9a-f]{12}';", sw)
    assert 'files.theme' in sw
