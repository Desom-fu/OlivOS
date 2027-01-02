# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/xiaoheiheLinkServerAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

import threading
import json
import websocket
import uuid
import traceback

import OlivOS


class server(OlivOS.API.Proc_templet):
    def __init__(self, Proc_name, scan_interval=0.001, dead_interval=1, rx_queue=None, tx_queue=None, logger_proc=None,
                 debug_mode=False, bot_info_dict=None):
        OlivOS.API.Proc_templet.__init__(
            self,
            Proc_name=Proc_name,
            Proc_type='xiaoheihe_link',
            scan_interval=scan_interval,
            dead_interval=dead_interval,
            rx_queue=rx_queue,
            tx_queue=tx_queue,
            logger_proc=logger_proc
        )
        self.Proc_config['debug_mode'] = debug_mode
        self.Proc_data['bot_info_dict'] = bot_info_dict
        self.Proc_data['extend_data'] = {
            'websocket_url': None,
            'pulse_interval': 30,
            'ws_obj': None,
            'ws_item': None
        }
        self.Proc_data['platform_bot_info_dict'] = None
        self._stop_event = threading.Event()

    def __getstate__(self):
        state = self.__dict__.copy()
        state['_stop_event'] = None
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._stop_event = threading.Event()

    def on_terminate(self):
        if self._stop_event is not None:
            self._stop_event.set()
        self.Proc_data['extend_data']['pulse_interval'] = None
        ws_obj = self.Proc_data['extend_data'].get('ws_obj')
        if ws_obj is not None:
            try:
                ws_obj.close()
            except Exception:
                pass

    def run(self):
        self.log(2, OlivOS.L10NAPI.t('OlivOS {0} link server [{1}] is running', 'xiaoheihe', self.Proc_name))
        backoff = 2.0
        while not self._stop_event.is_set():
            wss_url = OlivOS.xiaoheiheSDK.get_websocket_url(self.Proc_data['bot_info_dict'])
            self.Proc_data['extend_data']['websocket_url'] = wss_url
            if self.Proc_data['extend_data']['websocket_url'] is not None:
                backoff = 2.0
                self.run_websocket_rx_connect_start()
            if self._stop_event.wait(backoff):
                break
            backoff = min(backoff * 2.0, 30.0)

    def on_message(self, ws, message):
        try:
            tmp_data_rx_obj = OlivOS.xiaoheiheSDK.PAYLOAD.rxPacket(
                data=json.loads(message)
            )
            # print(json.dumps(json.loads(message), indent=4, ensure_ascii=False))
            sdk_event = OlivOS.xiaoheiheSDK.event(tmp_data_rx_obj, self.Proc_data['bot_info_dict'])
            tx_packet_data = OlivOS.pluginAPI.shallow.rx_packet(sdk_event)
            self.Proc_info.tx_queue.put(tx_packet_data, block=False)
        except Exception:
            pass

    def on_error(self, ws, error):
        self.log(0, OlivOS.L10NAPI.t('OlivOS {0} link server [{1}] websocket link error', 'xiaoheihe', self.Proc_name))

    def on_close(self, ws, close_status_code, close_msg):
        self.log(0, OlivOS.L10NAPI.t('OlivOS {0} link server [{1}] websocket link close', 'xiaoheihe', self.Proc_name))

    def on_open(self, ws):
        self.log(2, OlivOS.L10NAPI.t('OlivOS {0} link server [{1}] websocket link start', 'xiaoheihe', self.Proc_name))

    def run_pulse(self):
        tmp_ws_item = self.Proc_data['extend_data']['ws_item']
        while (
            not self._stop_event.is_set()
            and self.Proc_data['extend_data']['pulse_interval'] is not None
        ):
            tmp_pulse_interval = self.Proc_data['extend_data']['pulse_interval']
            if tmp_pulse_interval > 1:
                tmp_pulse_interval -= 1
            if self._stop_event.wait(tmp_pulse_interval):
                return
            tmp_data = OlivOS.xiaoheiheSDK.PAYLOAD.sendPing().dump()
            if (
                tmp_ws_item != self.Proc_data['extend_data']['ws_item']
                or self.Proc_data['extend_data']['ws_item'] is None
            ):
                self.log(0, OlivOS.L10NAPI.t(
                    'OlivOS {0} link server [{1}] websocket pulse giveup', 'xiaoheihe', self.Proc_name))
                return
            ws_obj = self.Proc_data['extend_data']['ws_obj']
            if ws_obj is not None:
                try:
                    ws_obj.send(tmp_data)
                    self.log(0, OlivOS.L10NAPI.t(
                        'OlivOS {0} link server [{1}] websocket pulse send', 'xiaoheihe', self.Proc_name))
                except Exception:
                    break
            else:
                break
        self.log(0, OlivOS.L10NAPI.t(
            'OlivOS {0} link server [{1}] websocket pulse lost', 'xiaoheihe', self.Proc_name))
        return

    def run_websocket_rx_connect_start(self):
        websocket.enableTrace(False)
        ws = websocket.WebSocketApp(
            self.Proc_data['extend_data']['websocket_url'],
            on_open=self.on_open,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close
        )
        # 每次重连重置心跳间隔，避免前一次断线清为 None 后心跳线程永不再发
        self.Proc_data['extend_data']['pulse_interval'] = 30
        self.Proc_data['extend_data']['ws_obj'] = ws
        self.Proc_data['extend_data']['ws_item'] = uuid.uuid4()
        threading.Thread(
            target=self.run_pulse,
            args=(),
            daemon=True
        ).start()
        ws.run_forever()
        self.Proc_data['extend_data']['pulse_interval'] = None
        self.Proc_data['extend_data']['ws_obj'] = None
        self.Proc_data['extend_data']['ws_item'] = None
        self.log(2, OlivOS.L10NAPI.t('OlivOS {0} link server [{1}] websocket link lost', 'xiaoheihe', self.Proc_name))


def accountFix(bot_info_dict, logger_proc):
    res = {}
    for bot_info_dict_this in bot_info_dict:
        bot_hash = bot_info_dict_this
        bot_obj = bot_info_dict[bot_hash]
        if bot_obj.platform['sdk'] == 'xiaoheihe_link':
            get_me_cls = getattr(OlivOS.xiaoheiheSDK.API, 'getMe', None)
            if get_me_cls is None:
                res[bot_obj.hash] = bot_obj
                continue
            try:
                this_msg = get_me_cls(
                    OlivOS.xiaoheiheSDK.get_SDK_bot_info_from_Plugin_bot_info(bot_obj))
                # 刷新至真实bot_id
                this_msg_res = this_msg.do_api('GET')
                this_msg_res_obj = json.loads(this_msg_res)
                if this_msg_res_obj.get('code') == 0:
                    bot_id_val = this_msg_res_obj.get('data', {}).get('id')
                    if isinstance(bot_id_val, str) and bot_id_val.isdigit():
                        logger_proc.log(2, OlivOS.L10NAPI.t(
                            '[{0}] account [{1}] will be updated as [{2}]',
                            'xiaoheihe', bot_obj.id, bot_id_val))
                        bot_obj.id = int(bot_id_val)
                        bot_obj.getHash()
                    else:
                        logger_proc.log(2, OlivOS.L10NAPI.t(
                            '[{0}] account [{1}] not hit', 'xiaoheihe', bot_obj.id))
                else:
                    logger_proc.log(2, OlivOS.L10NAPI.t(
                        '[{0}] account [{1}] not hit', 'xiaoheihe', bot_obj.id))
                res[bot_obj.hash] = bot_obj
            except Exception:
                logger_proc.log(3, OlivOS.L10NAPI.t(
                    '[{0}] account [{1}] not hit:\n{2}',
                    'xiaoheihe', bot_obj.id, traceback.format_exc()))
                res[bot_obj.hash] = bot_obj
        else:
            res[bot_info_dict_this] = bot_obj
    return res
