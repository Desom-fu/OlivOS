# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/virtualTerminalLinkServerAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

from flask import Flask
from flask import current_app
from flask import request

import hmac
import ipaddress
import queue
import secrets
import threading
import time
import json
import traceback
import uuid
from urllib.parse import urlparse

import OlivOS

MAX_BODY_BYTES = 4 * 1024 * 1024


class server(OlivOS.API.Proc_templet):
    def __init__(self, Proc_name, scan_interval=0.001, dead_interval=1, rx_queue=None, tx_queue=None,
                 control_queue=None, logger_proc=None, debug_mode=False, bot_info_dict=None):
        OlivOS.API.Proc_templet.__init__(
            self,
            Proc_name=Proc_name,
            Proc_type='terminal_link',
            scan_interval=scan_interval,
            dead_interval=dead_interval,
            rx_queue=rx_queue,
            tx_queue=tx_queue,
            logger_proc=logger_proc,
            control_queue=control_queue
        )
        self.Proc_config['debug_mode'] = debug_mode
        self.Proc_config['Flask_app'] = None
        self.Proc_data['bot_info_dict'] = bot_info_dict
        self.Proc_data['platform_bot_info_dict'] = None
        self.Proc_data['reply_event_pool'] = {}
        # 记录账号最近活动时间，供 WebUI 判断 http 上报模式是否在线。
        self.activity = OlivOS.API.accountActivity(bot_info_dict)
        self._wsgi_mutex = threading.Lock()
        self._wsgi_server = None
        self._wsgi_stopped = False
        self._reply_wait_stop = None
        self.auth_token = self._resolve_auth_token(bot_info_dict)

    @staticmethod
    def _resolve_auth_token(bot_info):
        """解析虚拟终端 HTTP 鉴权 Token；若未显式配置则生成进程内随机 Bearer Token。"""
        if bot_info is not None:
            extends = getattr(bot_info, 'extends', None)
            if isinstance(extends, dict):
                for key in ('http_token', 'access_token', 'token'):
                    val = OlivOS.webTool.normalize_access_token(extends.get(key))
                    if val and val != 'NONEED':
                        return val
            platform_obj = getattr(bot_info, 'platform', None)
            model = platform_obj.get('model') if isinstance(platform_obj, dict) else None
            # ff14 模式的 access_token 复用作本地回调端口，仅 postapi 等模式直接作鉴权令牌
            if model != 'ff14':
                post_info = getattr(bot_info, 'post_info', None)
                val = OlivOS.webTool.normalize_access_token(getattr(post_info, 'access_token', None))
                if val and val != 'NONEED':
                    return val
        return secrets.token_urlsafe(24)

    @staticmethod
    def _resolve_bind_host(bot_info):
        """默认仅监听 127.0.0.1，仅在账号显式配置 host 时按配置绑定。"""
        raw_host = ''
        if bot_info is not None and getattr(bot_info, 'post_info', None) is not None:
            raw_host = str(getattr(bot_info.post_info, 'host', '') or '').strip()
        if not raw_host:
            return '127.0.0.1'
        if '://' in raw_host:
            parsed = urlparse(raw_host)
            if parsed.hostname:
                return parsed.hostname
        return raw_host

    @staticmethod
    def _is_loopback_host(host):
        text = str(host or '').strip().strip('[]').lower()
        if text in ('localhost', '127.0.0.1', '::1'):
            return True
        try:
            return ipaddress.ip_address(text).is_loopback
        except ValueError:
            return False

    def _is_authorized_request(self, headers):
        expected = self.auth_token
        if not expected:
            return False
        candidates = []
        auth_header = headers.get('Authorization')
        if auth_header:
            text = str(auth_header).strip()
            candidates.append(text)
            if text.lower().startswith('bearer '):
                candidates.append(text[7:].strip())
        x_token = headers.get('X-OlivOS-Token')
        if x_token:
            candidates.append(str(x_token).strip())
        matched = False
        for candidate in candidates:
            if hmac.compare_digest(expected, candidate):
                matched = True
        return matched

    def __getstate__(self):
        state = self.__dict__.copy()
        state['_wsgi_mutex'] = None
        state['_wsgi_server'] = None
        state['_wsgi_stopped'] = False
        state['_reply_wait_stop'] = None
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._wsgi_mutex = threading.Lock()

    def account_activity(self):
        return self.activity.snapshot()

    def on_terminate(self):
        with self._wsgi_mutex:
            self._wsgi_stopped = True
            tmp_server = self._wsgi_server
            self._wsgi_server = None
            tmp_wait_stop = self._reply_wait_stop
        if tmp_wait_stop is not None:
            tmp_wait_stop.set()
        if tmp_server is not None:
            try:
                tmp_server.stop()
            except Exception:
                traceback.print_exc()

    def run(self):
        time.sleep(2)
        self.log(2, OlivOS.L10NAPI.t('OlivOS {0} link server [{1}] is running', 'virtual terminal', self.Proc_name))
        if self.Proc_data['bot_info_dict'].platform['model'] in ['postapi', 'ff14']:
            threading.Thread(
                target=self.set_flask,
                args=(),
                daemon=True
            ).start()
            while not self._wsgi_stopped:
                try:
                    rx_packet_data = self.Proc_info.rx_queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                except Exception:
                    rx_packet_data = None
                if rx_packet_data is None or not isinstance(getattr(rx_packet_data, 'key', None), dict):
                    continue
                ctrl_data = rx_packet_data.key.get('data')
                if isinstance(ctrl_data, dict) and 'reply' == ctrl_data.get('action'):
                    if 'data' in ctrl_data and 'event_id' in ctrl_data:
                        self.Proc_data['reply_event_pool'][str(ctrl_data['event_id'])] = (
                            ctrl_data['data']
                        )
        elif self.Proc_data['bot_info_dict'].platform['model'] == 'default':
            self.send_init_event()
            while not self._wsgi_stopped:
                try:
                    rx_packet_data = self.Proc_info.rx_queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                except Exception:
                    rx_packet_data = None
                if rx_packet_data is None or not isinstance(getattr(rx_packet_data, 'key', None), dict):
                    continue
                ctrl_data = rx_packet_data.key.get('data')
                if isinstance(ctrl_data, dict) and 'input' == ctrl_data.get('action'):
                    if 'data' in ctrl_data:
                        # 增加 user_conf 配置字段
                        user_conf = None
                        user_name = "仑质"
                        if "user_conf" in ctrl_data and isinstance(ctrl_data['user_conf'], dict):
                            user_conf = ctrl_data['user_conf']
                            if "user_name" in user_conf:
                                user_name = user_conf['user_name']
                        sdk_event = OlivOS.virtualTerminalSDK.event(
                            rx_packet_data,
                            self.Proc_data['bot_info_dict']
                        )
                        tx_packet_data = OlivOS.pluginAPI.shallow.rx_packet(sdk_event)
                        try:
                            self.Proc_info.tx_queue.put(tx_packet_data, block=False)
                        except queue.Full:
                            pass
                        self.send_log_event(
                            ctrl_data['data'],
                            name=user_name,
                            user_conf=user_conf
                        )

    def set_flask(self):
        self.Proc_config['Flask_app'] = Flask('__main__')
        self.Proc_config['Flask_app'].config['MAX_CONTENT_LENGTH'] = MAX_BODY_BYTES
        self._reply_wait_stop = threading.Event()
        with self.Proc_config['Flask_app'].app_context():
            @current_app.route('/', methods=['POST'])
            def Flask_server_func():
                res = '{}'
                status = 200
                header = {
                    'Content-Type': 'application/json',
                    'Cache-Control': 'no-store'
                }
                if not self._is_authorized_request(request.headers):
                    return json.dumps({'error': 'Unauthorized'}), 401, header
                if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
                    return json.dumps({'error': 'Payload Too Large'}), 413, header
                raw_bytes = request.get_data(cache=False, as_text=False)
                if len(raw_bytes) > MAX_BODY_BYTES:
                    return json.dumps({'error': 'Payload Too Large'}), 413, header
                flag_active = False
                try:
                    rx_packet_data_raw = raw_bytes.decode('utf-8')
                except UnicodeDecodeError:
                    return json.dumps({'error': 'Bad Request'}), 400, header
                self.activity.mark(self.Proc_data['bot_info_dict'].hash)
                try:
                    event_id = str(uuid.uuid4())
                    rx_packet_data = json.loads(rx_packet_data_raw)
                    sdk_event = OlivOS.virtualTerminalSDK.event(
                        rx_packet_data,
                        self.Proc_data['bot_info_dict'],
                        model=self.Proc_data['bot_info_dict'].platform['model'],
                        event_id=event_id
                    )
                    tx_packet_data = OlivOS.pluginAPI.shallow.rx_packet(sdk_event)
                    self.Proc_info.tx_queue.put(tx_packet_data, block=False)
                    flag_active = True
                except Exception:
                    flag_active = False
                if self.Proc_data['bot_info_dict'].platform['model'] == 'ff14':
                    flag_active = False
                if flag_active:
                    for count_i in range(30 * 4):
                        if event_id in self.Proc_data['reply_event_pool']:
                            res = json.dumps(self.Proc_data['reply_event_pool'][event_id])
                            self.Proc_data['reply_event_pool'].pop(event_id)
                            break
                        if self._reply_wait_stop.wait(0.25):
                            break
                return res, status, header
        bind_host = self._resolve_bind_host(self.Proc_data['bot_info_dict'])
        if not self._is_loopback_host(bind_host):
            self.log(
                3,
                f'[{self.Proc_name}] virtualTerminal HTTP server listening on non-loopback host [{bind_host}] '
                'with token authentication enabled'
            )
        server = OlivOS.wsgiBridgeAPI.WSGIServer(
            (bind_host, self.Proc_data['bot_info_dict'].post_info.port),
            self.Proc_config['Flask_app'],
            log=None
        )
        try:
            with self._wsgi_mutex:
                if self._wsgi_stopped:
                    return
                server.start()
                self._wsgi_server = server
        except Exception:
            with self._wsgi_mutex:
                if self._wsgi_server is server:
                    self._wsgi_server = None
            traceback.print_exc()
            return
        try:
            server.serve_forever()
        finally:
            with self._wsgi_mutex:
                if self._wsgi_server is server:
                    self._wsgi_server = None

    def send_init_event(self):
        self.activity.mark(self.Proc_data['bot_info_dict'].hash)
        self.sendControlEventSend('send', {
            'target': {
                'type': 'nativeWinUI'
            },
            'data': {
                'action': 'virtual_terminal',
                'event': 'init',
                'hash': self.Proc_data['bot_info_dict'].hash
            }
        }
                                  )

    def sendControlEventSend(self, action, data):
        if action == 'send' and data.get('target', {}).get('type') == 'nativeWinUI':
            data['data']['account_platform'] = self.Proc_data['bot_info_dict'].platform.copy()
        if self.Proc_info.control_queue is not None:
            self.Proc_info.control_queue.put(
                OlivOS.API.Control.packet(
                    action,
                    data
                ),
                block=False
            )

    def send_log_event(self, data, name, user_conf=None):
        self.activity.mark(self.Proc_data['bot_info_dict'].hash)
        self.sendControlEventSend('send', {
            'target': {
                'type': 'nativeWinUI'
            },
            'data': {
                'action': 'virtual_terminal',
                'event': 'log',
                'hash': self.Proc_data['bot_info_dict'].hash,
                'data': data,
                'name': name,
                'user_conf': user_conf
            }
        }
                                  )
