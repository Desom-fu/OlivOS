# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/diagnoseAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

import ctypes
import datetime
import json
import os
import platform
import queue
import re
import sys
import tempfile
import threading
import time
import traceback
import weakref
from pathlib import Path

import OlivOS
from OlivOS.core.core import API

modelName = 'diagnoseAPI'

logfile_dir = './logfile'
logfile_file = 'OlivOS_logfile_%s.log'
logfile_file_unity = 'OlivOS_logfile_unity.log'
logfile_max_bytes = 20 * 1024 * 1024
logfile_backup_count = 5
logfile_retention_days = 30
logfile_max_buffer_bytes = 4 * 1024 * 1024
log_display_file = 'conf/log_display.json'
log_display_modes = ('op', 'cq')
log_code_pattern = re.compile(r'\[(?:OP|CQ):([^\]\r\n]*)\]')
_SECRET_HINTS = ('token', 'secret', 'bearer', 'authorization', 'password', 'passwd', 'api_key', 'app_secret')
_SECRET_REDACT_RE = re.compile(
    r'(\b(?:Authorization\s*:\s*)?(?:Bearer|QQBot|Bot|Token)\s+)([^\s"\',}&;]+)|'
    r'(\b(?:access_token|client_secret|clientSecret|app_secret|api_key|password|passwd|authorization)\b'
    r'\s*[:=]\s*["\']?)([^\s"\',}&;]+)',
    re.I,
)
_LOGGER_STOP_LOCK = threading.Lock()
_LOGGER_STOP_EVENTS = weakref.WeakKeyDictionary()
_LOGGER_FILE_LOCKS = weakref.WeakKeyDictionary()
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def redact_sensitive_text(text):
    if not isinstance(text, str) or not text:
        return text
    lower = text.lower()
    if not any(hint in lower for hint in _SECRET_HINTS):
        return text

    def _mask(match):
        if match.group(1) is not None:
            return match.group(1) + '***'
        return match.group(3) + '***'

    return _SECRET_REDACT_RE.sub(_mask, text)


def load_log_display_mode(root='.'):
    try:
        data = json.loads((Path(root) / log_display_file).read_text(encoding='utf-8'))
        if isinstance(data, dict) and data.get('format') in log_display_modes:
            return data['format']
    except (OSError, ValueError, TypeError):
        pass
    return 'op'


def save_log_display_mode(mode, root='.'):
    if mode not in log_display_modes:
        raise ValueError(OlivOS.L10NAPI.t('Unsupported log display mode'))
    path = Path(root) / log_display_file
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent,
                                         prefix='.log-display-', delete=False) as output:
            temporary = Path(output.name)
            json.dump({'format': mode}, output)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def format_log_message(message, mode):
    if mode not in log_display_modes or not isinstance(message, str):
        return message

    def convert(match):
        body = match.group(1)
        if body.startswith(('at,', 'poke,')):
            if mode == 'cq':
                body = re.sub(r'(?<!\\),id=', ',qq=', body)
            else:
                body = re.sub(r'(?<!\\),qq=', ',id=', body)
        return '[' + mode.upper() + ':' + body + ']'

    return log_code_pattern.sub(convert, message)


level_dict = {
    -1: 'TRACE',
    0: 'DEBUG',
    1: 'NOTE',
    2: 'INFO',
    3: 'WARN',
    4: 'ERROR',
    5: 'FATAL'
}

level_color_dict = {
    'TRACE': '#666666',
    'DEBUG': 'green',
    'NOTE': 'black',
    'INFO': 'black',
    'WARN': '#E6992C',  # 原版'yellow'亮瞎狗眼，换一个
    'ERROR': 'red',
    'FATAL': 'red'
}

dict_ctype = {
    'STD_HANDLE': {
        'STD_INPUT_HANDLE': -10,
        'STD_OUTPUT_HANDLE': -11,
        'STD_ERROR_HANDLE': -12
    }
}


def releaseDir(dir_path):
    os.makedirs(dir_path, exist_ok=True)


def safe_text(value):
    """将孤立 Unicode 代理字符转义，避免日志输出破坏日志线程。"""
    try:
        return str(value).encode('utf-8', errors='backslashreplace').decode('utf-8')
    except Exception:
        try:
            return repr(value)
        except Exception:
            return '<unprintable>'


class logger(API.Proc_templet):
    def __init__(
            self,
            Proc_name='native_logger',
            scan_interval=0.001,
            dead_interval=1,
            logger_queue=None,
            logger_mode='console',
            logger_vis_level=None,
            control_queue=None
    ):
        API.Proc_templet.__init__(
            self,
            Proc_name=Proc_name,
            Proc_type='logger',
            scan_interval=scan_interval,
            dead_interval=dead_interval,
            rx_queue=logger_queue,
            tx_queue=None,
            control_queue=control_queue,
            logger_proc=self
        )
        if logger_vis_level is None:
            logger_vis_level = [2, 3, 4, 5]
        self.Proc_config['logger_queue'] = logger_queue
        self.Proc_config['logger_mode'] = logger_mode
        self.Proc_config['level_dict'] = level_dict
        self.Proc_config['color_dict'] = {
            'color': {
                'BLACK': 0,
                'RED': 1,
                'GREEN': 2,
                'YELLOW': 3,
                'BLUE': 4,
                'MAGENTA': 5,
                'CYAN': 6,
                'WHITE': 7
            },
            'type': {
                'front': 3,
                'background': 4
            },
            'shader': {
                'default': 0,
                'highlight': 1,
                '-highlight': 22,
                'underline': 4,
                '-underline': 24,
                'blink': 5,
                '-blink': 25,
                'reverse': 7,
                '-reverse': 27,
                'invisiable': 8,
                '-invisiable': 28
            },
            'color_win': {
                'BLACK': 0,                         # None
                'BLUE': 1 << 0,                     # B
                'GREEN': 1 << 1,                    # G
                'RED': 1 << 2,                      # R
                'YELLOW': 1 << 1 | 1 << 2,          # G + R
                'MAGENTA': 1 << 0 | 1 << 2,         # B + R
                'CYAN': 1 << 0 | 1 << 1,            # B + G
                'WHITE': 1 << 0 | 1 << 1 | 1 << 2   # G + B + R
            },
            'type_win': {
                'front': 0,
                'background': 4
            },
            'shader_win': {
                'default': 0,
                'highlight': 1 << 3,
                '-highlight': 0,
                'underline': 0,
                '-underline': 0,
                'blink': 0,
                '-blink': 0,
                'reverse': 1 << 3,
                '-reverse': 0,
                'invisiable': 0,
                '-invisiable': 0
            },
            'mapping': {
                'need': [-1, 0, 3, 4, 5],
                'front': {
                    -1: 'BLUE',
                    0: 'GREEN',
                    3: 'YELLOW',
                    4: 'RED',
                    5: 'RED',
                },
                'background': {},
                'shader': {
                    5: 'reverse'
                }
            }
        }
        self.Proc_data['extend_data'] = {
            'std_out_handle': None,
            'vt_enabled': False,
        }
        self.Proc_config['logger_vis_level'] = logger_vis_level
        self.Proc_config['logger_ui_vis_level'] = None
        self.Proc_config['segment_type'] = {
            'default': ['[', ']'],
            'callback': ['<', '>']
        }
        self.Proc_config['logfile_count'] = 10
        self.Proc_data['logfile_count'] = self.Proc_config['logfile_count']
        self.Proc_config['logfile_count_out'] = 5000
        self.Proc_data['logfile_count_out'] = self.Proc_config['logfile_count_out']
        self.Proc_config['logfile_flush_interval'] = 2.0
        self.Proc_config['logfile_max_bytes'] = logfile_max_bytes
        self.Proc_config['logfile_backup_count'] = logfile_backup_count
        self.Proc_config['logfile_retention_days'] = logfile_retention_days
        self.Proc_data['data_tmp'] = {
            'logfile': '',
            'logfile_lines': [],
            'logfile_bytes': 0,
        }
        self.Proc_data['last_prune_day'] = None
        self.Proc_data['sink_error_last_at'] = 0.0

    class log_packet(dict):
        def __init__(self, log_level, log_message, log_time, log_segment=None):
            if log_segment is None:
                log_segment = []
            self['log_level'] = log_level
            self['log_message'] = log_message
            self['log_time'] = log_time
            self['log_segment'] = log_segment

    def run(self):
        stop_event = threading.Event()
        with _LOGGER_STOP_LOCK:
            _LOGGER_STOP_EVENTS[self] = stop_event
        releaseDir(logfile_dir)
        self.log_output_shader_init()
        self.log(2, OlivOS.L10NAPI.t('Welcome to OlivOS {0}', OlivOS.infoAPI.OlivOS_Version_Short, prefix=modelName))
        with open('%s/%s' % (logfile_dir, logfile_file_unity), 'w', encoding='utf-8'):
            pass
        self.log(2, OlivOS.L10NAPI.t('OlivOS diagnose logger [{0}] is running', self.Proc_name, prefix=modelName))
        flush_interval = max(0.2, float(self.Proc_config.get('logfile_flush_interval', 2.0)))
        last_flush = time.monotonic()
        try:
            while not stop_event.is_set():
                now = time.monotonic()
                remaining = max(0.05, min(0.5, flush_interval - (now - last_flush)))
                try:
                    packet_this = self.Proc_info.rx_queue.get(timeout=remaining)
                except queue.Empty:
                    if time.monotonic() - last_flush >= flush_interval:
                        self.save_logfile()
                        last_flush = time.monotonic()
                    continue
                except (EOFError, OSError, ValueError):
                    break
                except Exception:
                    self.report_sink_error()
                    continue
                flag_need_refresh = (time.monotonic() - last_flush >= flush_interval)
                try:
                    self.log_output(packet_this, flag_need_refresh)
                except Exception:
                    # 单条日志出错不能终结日志线程：否则此后所有日志静默消失，只剩「控制台停在某一行」。
                    self.report_sink_error()
                if flag_need_refresh:
                    self.save_logfile()
                    last_flush = time.monotonic()
        finally:
            try:
                self.save_logfile()
            except Exception:
                self.report_sink_error()
            with _LOGGER_STOP_LOCK:
                _LOGGER_STOP_EVENTS.pop(self, None)

    def on_terminate(self):
        with _LOGGER_STOP_LOCK:
            stop_event = _LOGGER_STOP_EVENTS.get(self)
        if stop_event is not None:
            stop_event.set()
        try:
            self.save_logfile()
        except Exception:
            pass

    def report_sink_error(self):
        '''日志通道自身出错时的兜底（带 60s 退避节流，避免刷屏也避免永久静音）。'''
        now = time.monotonic()
        last_at = float(self.Proc_data.get('sink_error_last_at', 0.0) or 0.0)
        if last_at > 0.0 and now - last_at < 60.0:
            return
        self.Proc_data['sink_error_last_at'] = now
        try:
            sys.stderr.write(traceback.format_exc())
        except Exception:
            pass

    def log(self, log_level, log_message, log_segment=None):
        if log_segment is None:
            log_segment = []
        try:
            log_segment_safe = []
            for segment_this in log_segment:
                try:
                    segment_mark, segment_type = segment_this
                    log_segment_safe.append((safe_text(segment_mark), segment_type))
                except Exception:
                    log_segment_safe.append(segment_this)
            self.Proc_config['logger_queue'].put(
                self.log_packet(log_level, safe_text(log_message), time.time(), log_segment_safe),
                block=False
            )
        except queue.Full:
            # 队列写满时丢日志是预期行为，不能阻塞生产者
            pass
        except Exception:
            # 其余异常说明队列本身有问题，留一次痕迹，别让日志静默消失
            self.report_sink_error()

    def _rotate_if_needed(self, target_path, pending_len):
        max_bytes = int(self.Proc_config.get('logfile_max_bytes', logfile_max_bytes) or 0)
        backup_count = int(self.Proc_config.get('logfile_backup_count', logfile_backup_count) or 0)
        if max_bytes <= 0 or backup_count <= 0:
            return
        try:
            if not os.path.exists(target_path):
                return
            if os.path.getsize(target_path) + pending_len <= max_bytes:
                return
            for idx in range(backup_count, 0, -1):
                src = target_path if idx == 1 else '%s.%d' % (target_path, idx - 1)
                dst = '%s.%d' % (target_path, idx)
                if os.path.exists(src):
                    os.replace(src, dst)
        except OSError:
            pass

    def _prune_old_daily_logs(self, today_str):
        if self.Proc_data.get('last_prune_day') == today_str:
            return
        self.Proc_data['last_prune_day'] = today_str
        retention_days = int(self.Proc_config.get('logfile_retention_days', logfile_retention_days) or 0)
        if retention_days <= 0:
            return
        cutoff = time.time() - retention_days * 86400
        try:
            for name in os.listdir(logfile_dir):
                if not name.startswith('OlivOS_logfile_') or name == logfile_file_unity:
                    continue
                if not (name.endswith('.log') or '.log.' in name):
                    continue
                full_path = os.path.join(logfile_dir, name)
                try:
                    if os.path.isfile(full_path) and os.path.getmtime(full_path) < cutoff:
                        os.unlink(full_path)
                except OSError:
                    pass
        except OSError:
            pass

    def _get_logfile_lock(self):
        with _LOGGER_STOP_LOCK:
            lock = _LOGGER_FILE_LOCKS.get(self)
            if lock is None:
                lock = threading.RLock()
                _LOGGER_FILE_LOCKS[self] = lock
            return lock

    def save_logfile(self):
        with self._get_logfile_lock():
            lines = self.Proc_data['data_tmp'].get('logfile_lines')
            legacy_text = self.Proc_data['data_tmp'].get('logfile', '')
            if not lines and not legacy_text:
                return
            payload = (legacy_text + ''.join(lines)) if lines else legacy_text
            if not payload:
                return
            today_str = str(time.strftime('%Y-%m-%d', time.localtime()))
            file_name = logfile_file % today_str
            payload_bytes = len(payload.encode('utf-8', errors='replace'))
            any_succeeded = False
            for file_name_this in (file_name, logfile_file_unity):
                target_path = os.path.join(logfile_dir, file_name_this)
                try:
                    releaseDir(logfile_dir)
                    self._rotate_if_needed(target_path, payload_bytes)
                    with open(target_path, 'a+', encoding='utf-8') as logfile_f:
                        logfile_f.write(payload)
                    any_succeeded = True
                except (OSError, ValueError):
                    # 磁盘满、文件被占用时不能让日志线程跟着退出
                    self.report_sink_error()
            if any_succeeded:
                self.Proc_data['data_tmp']['logfile'] = ''
                self.Proc_data['data_tmp']['logfile_lines'] = []
                self.Proc_data['data_tmp']['logfile_bytes'] = 0
                self._prune_old_daily_logs(today_str)
            elif payload_bytes > logfile_max_buffer_bytes:
                # 磁盘持续不可写时截断最旧缓冲防止 OOM
                trimmed = payload[-logfile_max_buffer_bytes // 2:]
                self.Proc_data['data_tmp']['logfile'] = trimmed
                self.Proc_data['data_tmp']['logfile_lines'] = []
                self.Proc_data['data_tmp']['logfile_bytes'] = len(trimmed.encode('utf-8', errors='replace'))

    def log_output_shader_key(self, key=None):
        keylist = key
        keylist_str = None
        keylist_new = []
        keylist_new_this = None
        if keylist is None:
            keylist = [self.Proc_config['color_dict']['shader']['default']]
        for keylist_this in keylist:
            keylist_new_this = None
            if type(keylist_this) is list:
                keylist_new_this = ''
                for keylist_this_this in keylist_this:
                    keylist_new_this += str(keylist_this_this)
            elif type(keylist_this) is int:
                keylist_new_this = str(keylist_this)
            elif type(keylist_this) is str:
                keylist_new_this = keylist_this
            if keylist_new_this == '':
                keylist_new_this = None
            if keylist_new_this is not None:
                if type(keylist_new_this) is str:
                    keylist_new.append(keylist_new_this)
        keylist_str = '\033[%sm' % (';'.join(keylist_new),)
        return keylist_str

    def log_output_shader_init(self):
        tmp_logger_mode_list = []
        if type(self.Proc_config['logger_mode']) is str:
            tmp_logger_mode_list = [self.Proc_config['logger_mode']]
        elif type(self.Proc_config['logger_mode']) is list:
            tmp_logger_mode_list = self.Proc_config['logger_mode']
        if 'console_color' in tmp_logger_mode_list and platform.system() == 'Windows':
            try:
                kernel32 = ctypes.windll.kernel32
                kernel32.GetStdHandle.argtypes = [ctypes.c_long]
                kernel32.GetStdHandle.restype = ctypes.c_void_p
                kernel32.SetConsoleTextAttribute.argtypes = [ctypes.c_void_p, ctypes.c_ushort]
                kernel32.SetConsoleTextAttribute.restype = ctypes.c_int
                handle = kernel32.GetStdHandle(dict_ctype['STD_HANDLE']['STD_OUTPUT_HANDLE'])
                invalid_handle = ctypes.c_void_p(-1).value
                if handle and handle != invalid_handle:
                    self.Proc_data['extend_data']['std_out_handle'] = handle
                    # 优先尝试开启 Win10+ VT100 模式，用单次 ANSI 输出替代每行两次 SetConsoleTextAttribute 系统调用
                    vt_enabled = False
                    try:
                        mode = ctypes.c_ulong()
                        kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
                        kernel32.GetConsoleMode.restype = ctypes.c_int
                        kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                        kernel32.SetConsoleMode.restype = ctypes.c_int
                        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                            if mode.value & _ENABLE_VIRTUAL_TERMINAL_PROCESSING:
                                vt_enabled = True
                            elif kernel32.SetConsoleMode(handle, mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                                vt_enabled = True
                    except Exception:
                        vt_enabled = False
                    self.Proc_data['extend_data']['vt_enabled'] = vt_enabled
                    if not vt_enabled:
                        kernel32.SetConsoleTextAttribute(
                            handle,
                            self.Proc_config['color_dict']['shader_win']['default']
                            | self.Proc_config['color_dict']['color_win']['WHITE']
                            << self.Proc_config['color_dict']['type_win']['front']
                        )
            except Exception:
                self.Proc_data['extend_data']['std_out_handle'] = None
                self.Proc_data['extend_data']['vt_enabled'] = False

    def log_output_shader(self, log_output_str, log_packet_this):
        tmp_color = 'WHITE'
        tmp_color_bak = 'BLACK'
        tmp_shader = 'default'
        flag_have_color = False
        if log_packet_this['log_level'] in self.Proc_config['color_dict']['mapping']['need']:
            flag_have_color = True
            if log_packet_this['log_level'] in self.Proc_config['color_dict']['mapping']['front']:
                tmp_color = self.Proc_config['color_dict']['mapping']['front'][log_packet_this['log_level']]
            if log_packet_this['log_level'] in self.Proc_config['color_dict']['mapping']['background']:
                tmp_color_bak = (  # noqa: F841
                    self.Proc_config['color_dict']['mapping']['background'][log_packet_this['log_level']]
                )
            if log_packet_this['log_level'] in self.Proc_config['color_dict']['mapping']['shader']:
                tmp_shader = self.Proc_config['color_dict']['mapping']['shader'][log_packet_this['log_level']]
        use_win_api = (
            platform.system() == 'Windows'
            and not self.Proc_data['extend_data'].get('vt_enabled', False)
        )
        if use_win_api:
            handle = self.Proc_data['extend_data'].get('std_out_handle')
            if flag_have_color and handle:
                ctypes.windll.kernel32.SetConsoleTextAttribute(
                    handle,
                    (
                        self.Proc_config['color_dict']['shader_win'][tmp_shader]
                        | self.Proc_config['color_dict']['color_win'][tmp_color]
                        << self.Proc_config['color_dict']['type_win']['front']
                    )
                )
            try:
                self.log_output_print(log_output_str)
            finally:
                if flag_have_color and handle:
                    ctypes.windll.kernel32.SetConsoleTextAttribute(
                        handle,
                        self.Proc_config['color_dict']['shader_win']['default']
                        | self.Proc_config['color_dict']['color_win']['WHITE']
                        << self.Proc_config['color_dict']['type_win']['front']
                    )
        elif flag_have_color:
            log_output_str = '%s%s%s' % (
                self.log_output_shader_key([
                    self.Proc_config['color_dict']['shader'][tmp_shader],
                    [
                        self.Proc_config['color_dict']['type']['front'],
                        self.Proc_config['color_dict']['color'][tmp_color]
                    ]
                ]),
                log_output_str,
                self.log_output_shader_key([
                    self.Proc_config['color_dict']['shader']['default']
                ])
            )
            self.log_output_print(log_output_str)
        else:
            self.log_output_print(log_output_str)

    def log_output_print(self, log_output_str):
        try:
            print(log_output_str)
        except UnicodeEncodeError:
            try:
                stdout_encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
                fallback_str = str(log_output_str).encode(
                    stdout_encoding,
                    errors='backslashreplace'
                ).decode(stdout_encoding)
                print(fallback_str)
            except Exception:
                pass

    def log_output(self, log_packet_this, flag_need_refresh_out=False):
        tmp_logger_mode_list = []
        if type(self.Proc_config['logger_mode']) is str:
            tmp_logger_mode_list = [self.Proc_config['logger_mode']]
        elif type(self.Proc_config['logger_mode']) is list:
            tmp_logger_mode_list = self.Proc_config['logger_mode']
        flag_need_refresh = False
        try:
            log_packet_this['log_message'] = redact_sensitive_text(safe_text(log_packet_this['log_message']))
            log_packet_this['log_segment'] = [
                (safe_text(segment_mark), segment_type)
                for segment_mark, segment_type in log_packet_this['log_segment']
            ]
        except Exception:
            pass
        formatted_body = None
        if log_packet_this['log_level'] in self.Proc_config['logger_vis_level']:
            self.Proc_data['logfile_count'] -= 1
            if self.Proc_data['logfile_count'] <= 0 or flag_need_refresh_out:
                self.Proc_data['logfile_count'] = self.Proc_config['logfile_count']
                flag_need_refresh = True
            formatted_body = self.__get_log_message(log_packet_this)
            log_output_str = self.__format_log_output(log_packet_this, formatted_body)
            # 文件通道优先落盘：控制台被 QuickEdit 选区阻塞（conhost 会挂住写入）时，
            # 日志文件不能跟着一起停写——这正是「日志莫名断流」的成因之一。
            if 'logfile' in tmp_logger_mode_list:
                line_with_nl = '%s\n' % log_output_str
                with self._get_logfile_lock():
                    self.Proc_data['data_tmp'].setdefault('logfile_lines', []).append(line_with_nl)
                    self.Proc_data['data_tmp']['logfile_bytes'] = (
                        self.Proc_data['data_tmp'].get('logfile_bytes', 0) + len(line_with_nl)
                    )
                    should_flush = flag_need_refresh or self.Proc_data['data_tmp']['logfile_bytes'] >= 65536
                if should_flush:
                    self.save_logfile()
            for tmp_logger_mode_list_this in tmp_logger_mode_list:
                if tmp_logger_mode_list_this not in ['console', 'console_color']:
                    continue
                try:
                    if tmp_logger_mode_list_this == 'console_color':
                        self.log_output_shader(log_output_str, log_packet_this)
                    else:
                        self.log_output_print(log_output_str)
                except Exception:
                    # 控制台通道异常（句柄失效、编码问题）不能影响 logfile 与 GUI 通道
                    self.report_sink_error()
        ui_vis_level = self.Proc_config.get('logger_ui_vis_level')
        if ui_vis_level is not None and log_packet_this['log_level'] not in ui_vis_level:
            return
        for mode, target in [('native', 'nativeWinUI'), ('web', 'webUI')]:
            if mode not in tmp_logger_mode_list:
                continue
            if formatted_body is None:
                formatted_body = self.__get_log_message(log_packet_this)
            self.__sendControlEventSend(
                'send', {
                    'target': {
                        'type': target
                    },
                    'data': {
                        'action': 'logger',
                        'event': 'log',
                        'data': {
                            'data': log_packet_this,
                            'str': formatted_body
                        }
                    }
                }
            )

    def __format_log_output(self, log_packet_this, formatted_body=None):
        body = self.__get_log_message(log_packet_this) if formatted_body is None else formatted_body
        level_label = self.Proc_config['level_dict'].get(
            log_packet_this['log_level'], str(log_packet_this['log_level'])
        )
        return '[%s] - [%s] - %s' % (
            datetime.datetime.fromtimestamp(int(log_packet_this['log_time'])),
            level_label,
            body,
        )

    def __get_log_message(self, log_packet_this):
        parts = []
        segment_type_config = self.Proc_config['segment_type']
        default_brackets = segment_type_config['default']
        for segment_this in log_packet_this['log_segment']:
            (segment_this_mark, segment_this_type) = segment_this
            # 未注册的段类型（如插件自造的 'fallback'）不能打断日志线程：
            # 回退到 default 的括号样式，同时保留原始标记便于排查。
            segment_prefix, segment_suffix = segment_type_config.get(
                segment_this_type,
                default_brackets
            )
            parts.append(segment_prefix)
            parts.append(safe_text(segment_this_mark))
            parts.append(segment_suffix)
            parts.append(' - ')
        parts.append(safe_text(log_packet_this['log_message']))
        return ''.join(parts)

    def __sendControlEventSend(self, action, data):
        if self.Proc_info.control_queue is not None:
            try:
                self.Proc_info.control_queue.put(
                    API.Control.packet(
                        action,
                        data
                    ),
                    block=False
                )
            except queue.Full:
                pass
