# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/telegramPollServerAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

import json
import queue
import threading

import OlivOS

TELEGRAM_LONG_POLL_TIMEOUT = 30


class server(OlivOS.API.Proc_templet):
    def __init__(self, Proc_name, scan_interval=0.001, dead_interval=1, rx_queue=None, tx_queue=None, logger_proc=None,
                 debug_mode=False, bot_info_dict=None):
        OlivOS.API.Proc_templet.__init__(
            self,
            Proc_name=Proc_name,
            Proc_type='Telegram_poll',
            scan_interval=scan_interval,
            dead_interval=dead_interval,
            rx_queue=None,
            tx_queue=tx_queue,
            logger_proc=logger_proc
        )
        self.Proc_config['debug_mode'] = debug_mode
        self.Proc_data['bot_info_dict'] = bot_info_dict
        self.Proc_data['bot_info_update_id'] = {}
        self.activity = OlivOS.API.accountActivity({
            bot_hash: bot for bot_hash, bot in (bot_info_dict or {}).items()
            if isinstance(bot, OlivOS.API.bot_info_T) and bot.platform['sdk'] == 'telegram_poll'
        })
        self._stop_event = threading.Event()
        self._error_backoff = 1.0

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

    def account_activity(self):
        return self.activity.snapshot()

    def run(self):
        self.log(2, OlivOS.L10NAPI.t('OlivOS {0} server [{1}] is running', 'telegram poll', self.Proc_name))
        while not self._stop_event.is_set():
            had_error = self.run_poll_list()
            if had_error:
                wait_sec = self._error_backoff
                self._error_backoff = min(self._error_backoff * 2.0, 30.0)
            else:
                self._error_backoff = 1.0
                wait_sec = max(float(self.Proc_info.scan_interval or 0.0), 0.1)
            if self._stop_event.wait(wait_sec):
                break

    def run_poll_list(self):
        had_error = False
        for bot_info_this in self.Proc_data['bot_info_dict']:
            flag_not_attach = False
            bot_info_this_obj = self.Proc_data['bot_info_dict'][bot_info_this]
            if bot_info_this_obj.platform['sdk'] == 'telegram_poll':
                flag_first_update = False
                if bot_info_this in self.Proc_data['bot_info_update_id']:
                    flag_first_update = False
                else:
                    self.Proc_data['bot_info_update_id'][bot_info_this] = -1
                    flag_first_update = True
                sdk_bot_info_this = OlivOS.telegramSDK.get_SDK_bot_info_from_Plugin_bot_info(bot_info_this_obj)
                sdk_api_tmp = OlivOS.telegramSDK.API.getUpdates(sdk_bot_info_this)
                sdk_api_tmp.data.offset = self.Proc_data['bot_info_update_id'][bot_info_this]
                sdk_api_tmp.data.timeout = TELEGRAM_LONG_POLL_TIMEOUT
                try:
                    sdk_api_tmp.do_api()
                except Exception:
                    flag_not_attach = True
                    had_error = True
                else:
                    self.activity.mark(bot_info_this)
                if not flag_not_attach:
                    try:
                        res_obj = json.loads(sdk_api_tmp.res.text)
                        if type(res_obj['result']) is list and res_obj['result'] != []:
                            self.Proc_data['bot_info_update_id'][bot_info_this] = res_obj['result'][-1]['update_id'] + 1
                            if not flag_first_update:
                                for result_this in res_obj['result']:
                                    sdk_event = OlivOS.telegramSDK.event(result_this, 'poll', bot_info_this_obj)
                                    tx_packet_data = OlivOS.pluginAPI.shallow.rx_packet(sdk_event)
                                    try:
                                        self.Proc_info.tx_queue.put(tx_packet_data, block=False)
                                    except queue.Full:
                                        pass
                    except Exception:
                        had_error = True
        return had_error
