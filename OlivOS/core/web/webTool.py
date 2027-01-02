# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/webTool.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

import hmac
import queue
import random
import threading
import urllib
from urllib.parse import quote, unquote, urlparse, urlunparse
import platform
import requests
from requests.adapters import HTTPAdapter
if platform.system() == 'Windows':
    import winreg

# 出站 HTTP 请求的默认超时,格式为 (connect, read) 秒。
# requests 的 timeout 默认是 None,即「一直等」:连上之后对端不响应、或响应体
# 传到一半卡住,都会永久阻塞。OlivOS 的 link 进程与 HTTP 上报/webhook 服务都在
# 常驻线程中运行,一次挂起会占住服务处理能力(webhook 侧还会连带拖过开放平台
# 3 秒 ACK 期限),因此所有出站调用都必须显式带上超时。
OlivOS_http_timeout = (5.0, 20.0)
# 上传/下载等涉及较大响应体的请求,给更宽的读超时
OlivOS_http_timeout_transfer = (5.0, 60.0)

_DEFAULT_REQ_REQUEST = requests.request
_HTTP_SESSION_LOCK = threading.Lock()
_HTTP_SESSION = None


def get_http_session():
    """返回线程安全的进程共享 requests.Session 连接池（keep-alive 复用连接）。"""
    global _HTTP_SESSION
    if _HTTP_SESSION is None:
        with _HTTP_SESSION_LOCK:
            if _HTTP_SESSION is None:
                session = requests.Session()
                adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64)
                session.mount('http://', adapter)
                session.mount('https://', adapter)
                _HTTP_SESSION = session
    return _HTTP_SESSION


def pooled_request(method, url, *, req_module=None, **kwargs):
    """通过共享 Session 连接池发起 HTTP 请求；若调用方模块已 monkeypatch req.request 则尊重补丁。"""
    if req_module is not None:
        mod_request = getattr(req_module, 'request', None)
        if mod_request is not None and mod_request is not _DEFAULT_REQ_REQUEST:
            return mod_request(method, url, **kwargs)
    return get_http_session().request(method, url, **kwargs)


def mask_token(token):
    """用于日志输出的 Token 脱敏，避免明文凭据落盘。"""
    if token is None:
        return '<none>'
    text = str(token)
    if not text:
        return '<empty>'
    if len(text) <= 4:
        return '***'
    return '%s***%s' % (text[:2], text[-2:])


def compute_backoff_delay(attempt, base=1.0, cap=30.0, jitter_ratio=0.2):
    """指数退避 + 抖动计算，避免断连后形成零间隔重连风暴。"""
    step = max(0, int(attempt))
    delay = min(float(base) * (2 ** min(step, 10)), float(cap))
    jitter = delay * float(jitter_ratio) * random.random()
    return min(delay + jitter, float(cap))


class WSLinkRouterMixin(object):
    """为基于 websocket-client 的适配器提供优雅停止、指数退避与无 TOCTOU 的出站路由。"""

    def _init_ws_lifecycle(self):
        self._stop_event = threading.Event()
        self._reconnect_attempt = 0

    def __getstate__(self):
        state = self.__dict__.copy()
        state['_stop_event'] = None
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._stop_event = threading.Event()

    def _reset_reconnect_backoff(self):
        self._reconnect_attempt = 0

    def _wait_reconnect_backoff(self, base=1.0, cap=30.0):
        delay = compute_backoff_delay(self._reconnect_attempt, base=base, cap=cap)
        self._reconnect_attempt += 1
        return self._stop_event.wait(delay)

    def on_terminate(self):
        if getattr(self, '_stop_event', None) is not None:
            self._stop_event.set()
        extend = self.Proc_data.get('extend_data') if isinstance(getattr(self, 'Proc_data', None), dict) else None
        if isinstance(extend, dict):
            ws_obj = extend.get('ws_obj')
            extend['ws_obj'] = None
            if ws_obj is not None:
                try:
                    ws_obj.close()
                except Exception:
                    pass

    def _start_daemon_router(self):
        router_thread = threading.Thread(
            target=self.message_router,
            args=(),
            daemon=True
        )
        router_thread.start()
        return router_thread

    def _run_ws_message_router(self, timeout=0.5):
        stop_event = getattr(self, '_stop_event', None)
        while stop_event is None or not stop_event.is_set():
            rx_queue = getattr(self.Proc_info, 'rx_queue', None)
            if rx_queue is None:
                if stop_event is not None and stop_event.wait(timeout):
                    break
                continue
            try:
                rx_packet_data = rx_queue.get(timeout=timeout)
            except queue.Empty:
                continue
            except Exception:
                continue
            if rx_packet_data is None or not isinstance(getattr(rx_packet_data, 'key', None), dict):
                continue
            ctrl_data = rx_packet_data.key.get('data')
            if not isinstance(ctrl_data, dict) or ctrl_data.get('action') != 'send':
                continue
            if 'data' not in ctrl_data:
                continue
            ws_obj = self.Proc_data.get('extend_data', {}).get('ws_obj')
            if ws_obj is None:
                continue
            try:
                ws_obj.send(ctrl_data['data'])
            except Exception:
                continue


def _normalize_proxy_url(proxy_url, scheme):
    """规范化代理 URL：保留已有协议方案，仅为缺少协议的 HTTP(S)/all 代理补齐 `http://`。"""
    if not isinstance(proxy_url, str):
        return proxy_url
    value = proxy_url.strip()
    if not value or '://' in value:
        return value
    if isinstance(scheme, str) and scheme.lower() in ('http', 'https', 'all'):
        if value.startswith('//'):
            return 'http:%s' % value
        return 'http://%s' % value
    return value


def get_system_proxy():
    res = None
    if False and platform.system() == 'Windows':
        __path = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings'
        __INTERNET_SETTINGS = winreg.OpenKeyEx(
            winreg.HKEY_CURRENT_USER,
            __path,
            0,
            winreg.KEY_ALL_ACCESS
        )
        res_data = winreg.QueryValueEx(__INTERNET_SETTINGS, "ProxyServer")
        if len(res_data) > 0 and res_data[0] != '':
            res = {
                'http': res_data[0],
                'https': res_data[0]
            }
    else:
        raw_proxies = urllib.request.getproxies()
        res = {}
        for res_this in raw_proxies:
            res[res_this] = _normalize_proxy_url(raw_proxies[res_this], res_this)
    return res


def normalize_access_token(token):
    """把账号 TOKEN 收成非空字符串；空值表示未配置鉴权。"""
    if token is None:
        return None
    token = str(token)
    return token if token else None


def access_token_headers(token):
    """OneBot / Milky 的 Authorization: Bearer 头，TOKEN 按原文写入。"""
    token = normalize_access_token(token)
    if not token:
        return {}
    return {'Authorization': 'Bearer %s' % token}


def access_token_from_query(query):
    """从 query 取出 access_token。用 unquote，避免把 TOKEN 里的 + 当成空格。"""
    if not query:
        return None
    for item in query.split('&'):
        if not item or '=' not in item:
            continue
        key, value = item.split('=', 1)
        if unquote(key) == 'access_token':
            token = unquote(value)
            return token if token else None
    return None


def access_token_from_url(url):
    if not url:
        return None
    return access_token_from_query(urlparse(str(url)).query)


def append_access_token_query(url, token):
    """把 TOKEN 以百分号编码写入 access_token 查询参数，已有同名参数则覆盖。"""
    token = normalize_access_token(token)
    if not token or not url:
        return url
    parsed = urlparse(url)
    parts = []
    found = False
    if parsed.query:
        for item in parsed.query.split('&'):
            if not item:
                continue
            key = unquote(item.split('=', 1)[0])
            if key == 'access_token':
                if found:
                    continue
                parts.append('access_token=%s' % quote(token, safe=''))
                found = True
            else:
                parts.append(item)
    if not found:
        parts.append('access_token=%s' % quote(token, safe=''))
    return urlunparse(parsed._replace(query='&'.join(parts)))


def _header_value(headers, name):
    if headers is None:
        return None
    getter = getattr(headers, 'get', None)
    if getter is not None:
        value = getter(name)
        if value:
            return value
        value = getter(name.lower())
        if value:
            return value
    items = getattr(headers, 'items', None)
    if items is None:
        return None
    target = name.lower()
    for key, value in items():
        if str(key).lower() == target:
            return value
    return None


def access_token_matches(expected, headers=None, url=''):
    """校验请求头或 query 中的 TOKEN，兼容 Bearer、原文和百分号编码（恒定时间比对）。"""
    expected = normalize_access_token(expected)
    if not expected:
        return True
    provided = []
    auth = _header_value(headers, 'Authorization')
    if auth:
        auth = str(auth).strip()
        provided.append(auth)
        if auth.lower().startswith('bearer '):
            provided.append(auth[7:].strip())
    from_url = access_token_from_url(url)
    if from_url:
        provided.append(from_url)
    decoded = []
    for item in provided:
        value = unquote(item)
        if value != item:
            decoded.append(value)
    matched = False
    for candidate in provided + decoded:
        if hmac.compare_digest(expected, str(candidate)):
            matched = True
    return matched


def get_system_proxy_tuple(proxy_type='http'):
    res = (None, None, None)
    if not proxy_type:
        return res
    res_data = get_system_proxy()
    if res_data is not None and proxy_type in res_data:
        raw_addr = res_data[proxy_type]
        if isinstance(raw_addr, str):
            raw_addr = raw_addr.strip()
            if raw_addr:
                try:
                    if '://' in raw_addr:
                        parsed = urlparse(raw_addr)
                        if parsed.scheme.lower() != str(proxy_type).lower():
                            return res
                    elif raw_addr.startswith('//'):
                        parsed = urlparse('%s:%s' % (proxy_type, raw_addr))
                    else:
                        parsed = urlparse('%s://%s' % (proxy_type, raw_addr))
                    port = parsed.port
                except ValueError:
                    return res
                if parsed.username is not None or parsed.password is not None:
                    return res
                if parsed.hostname and port is not None:
                    res = (parsed.hostname, str(port), proxy_type)
    return res
