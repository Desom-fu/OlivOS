import json
import os
import pickle
import re
import tempfile
import threading
import time
import uuid
from typing import Callable, Optional, Union

from .. import API

r'''
                        _               _  __    _
        /\             | |             | |/ /   | |
       /  \   _ __ ___ | |__   ___ _ __| ' / ___| |_ ___ _ __
      / /\ \ | '_ ` _ \| '_ \ / _ \ '__|  < / _ \ __/ _ \ '__|
     / ____ \| | | | | | |_) |  __/ |  | . \  __/ ||  __/ |
    /_/    \_\_| |_| |_|_.__/ \___|_|  |_|\_\___|\__\___|_|
    IO流包 by Dr.Amber
    问题反馈请加QQ：1761089294
    Email：amberketer@outlook.com
'''

_SAFE_SEGMENT_RE = re.compile(r'^[A-Za-z0-9_.-]+$')
_IO_LOCK = threading.RLock()


def _allow_legacy_pickle() -> bool:
    return os.environ.get('OLIVOS_ALLOW_LEGACY_PICKLE') == '1'


def _validate_safe_name(name: str, field: str) -> str:
    value = str(name)
    if (
        not value
        or value in ('.', '..')
        or '/' in value
        or '\\' in value
        or '\x00' in value
        or not _SAFE_SEGMENT_RE.match(value)
    ):
        raise ValueError('Invalid %s: %r' % (field, name))
    return value


def _ensure_within(base_dir: str, target_path: str) -> str:
    base_real = os.path.realpath(base_dir)
    target_real = os.path.realpath(target_path)
    try:
        inside = os.path.commonpath([base_real, target_real]) == base_real
    except ValueError:
        inside = False
    if not inside or target_real == base_real:
        raise ValueError('Path escapes input directory: %r' % (target_path,))
    return target_real


def _atomic_write_json(path: str, payload) -> None:
    parent_dir = os.path.dirname(os.path.abspath(path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix='.io-', suffix='.tmp', dir=parent_dir)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _load_state_file(json_path: str, legacy_pickle_path: str):
    if os.path.exists(json_path):
        with open(json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        return {}
    if os.path.exists(legacy_pickle_path):
        if not _allow_legacy_pickle():
            raise RuntimeError(
                'Legacy pickle IOStream state [%s] is disabled by default; '
                'set OLIVOS_ALLOW_LEGACY_PICKLE=1 to enable read-only migration.'
                % legacy_pickle_path
            )
        with open(legacy_pickle_path, 'rb') as f:
            data = pickle.load(f)
        if isinstance(data, dict):
            return data
        return {}
    init_data = {}
    _atomic_write_json(json_path, init_data)
    return init_data


def _remove_if_exists(path: Optional[str]) -> None:
    if path is not None and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


# 此处以下定义IO流方法
def IO_construct(
    self: API.Event,
    input_list: Union[list, tuple],
    plugin_name,
    mode: int = 2,
    default_max_time: int = 30,
    default_func: Optional[Callable] = None
):
    safe_plugin_name = _validate_safe_name(plugin_name, 'plugin_name')
    string: str = self.data.message
    user_id: str = str(self.data.user_id)
    platform = self.platform['platform']
    group = None
    if 'host_id' in self.data.__dict__:
        group = str(self.data.host_id)
    if 'group_id' in self.data.__dict__:
        group = str(self.data.group_id)

    base_dir = os.path.join('plugin', 'tmp', 'Input')
    cache_dir = os.path.join(base_dir, 'input_data')
    os.makedirs(cache_dir, exist_ok=True)
    data_path = _ensure_within(base_dir, os.path.join(base_dir, '{}_input_log.json'.format(safe_plugin_name)))
    legacy_data_path = _ensure_within(
        base_dir, os.path.join(base_dir, '{}_input_log.pickle'.format(safe_plugin_name))
    )

    with _IO_LOCK:
        input_log: dict = _load_state_file(data_path, legacy_data_path)
        if input_log.get(platform, None) is None:  # 检查文件结构
            input_log[platform] = {}
        if input_log[platform].get('group', None) is None:
            input_log[platform]['group'] = {}
        if input_log[platform].get('private', None) is None:
            input_log[platform]['private'] = {}
        if input_log[platform]['private'].get(user_id, None) is None:
            input_log[platform]['private'][user_id] = {}
        if input_log[platform]['group'].get(group, None) is None:
            input_log[platform]['group'][group] = {}
        if input_log[platform]['group'][group].get(user_id, None) is None:
            input_log[platform]['group'][group][user_id] = {}
        if input_log[platform]['group'][group].get('all', None) is None:
            input_log[platform]['group'][group]['all'] = {}

        input_log_data = input_log.get(platform, {})
        # 获取输入流缓存数据
        if mode == 1 and group:         # 群，接收群内所有人的信息
            input_log_data = input_log_data.get('group', {}).get(group, {}).get('all', {})
        elif mode == 2:                 # User，接收指定用户的信息，可理解为全局接收
            if group:
                input_log_data = input_log_data.get('group', {}).get(group, {})
            else:
                input_log_data = input_log_data.get('private', {})
            input_log_data = input_log_data.get(user_id, None)
        elif mode == 3 and group:       # 群内User，接收群内指定用户信息，可理解为群聊接收
            input_log_data = input_log_data.get('group', {}).get(group, {}).get(user_id, {})
        else:
            return

        if input_log_data == {}:        # 如果不存在缓存记录，则执行首条输入流指令
            input_index = 0
        else:                           # 如果存在，则执行相应索引对应的输入流指令
            input_index = input_log_data.get('index', 0)

        cache_path = None
        legacy_cache_path = None
        # 执行输入流语句
        if input_index < len(input_list):
            input_order: dict = input_list[input_index]
            re_construct = input_order.get('re', '')
            if re_construct != '':   # 如果可作为正则表达式，则对传入数据进行匹配，否则，直接进入函数
                re_match = re.compile(re_construct).match(string)
                if re_match and re_match.end() == len(string):
                    re_string = re_match.groups()
                else:
                    return
            else:
                re_string = None
            input_func = input_order.get('function', default_func)
            max_time = input_order.get('max_time', default_max_time)
            last_time = input_log_data.get('time', time.time())
            dealt_time = time.time() - last_time
            cache_file_name = _validate_safe_name(
                input_log_data.get('cache_file_name', str(uuid.uuid4())),
                'cache_file_name',
            )
            cache_path = _ensure_within(cache_dir, os.path.join(cache_dir, '{}.json'.format(cache_file_name)))
            legacy_cache_path = _ensure_within(
                cache_dir, os.path.join(cache_dir, '{}.pickle'.format(cache_file_name))
            )
            if dealt_time > max_time:    # 检验是否超时
                return
            input_cache_data: dict = _load_state_file(cache_path, legacy_cache_path)
            if input_cache_data.get('input_history_data', None) is None:
                input_cache_data['input_history_data'] = []
            # 将数据传入回调函数运算
            cache_data, new_index = input_func(
                plugin_event=self,
                string=string,
                re_string=re_string,
                cache_data=input_cache_data
            )
            this_input_data = {         # 构建此次输入流数据
                'id': user_id,
                'group': group,
                'platform': platform,
                'string': string,
                're_string': list(re_string) if isinstance(re_string, tuple) else re_string,
                'time': time.time()
            }                           # 加入历史输入流数据序列
            cache_data['input_history_data'].append(this_input_data)
            if type(new_index) is not int:
                new_index = input_index + 1
            if 0 <= new_index < len(input_list):    # 新序列合法，不结束输入流，缓存数据
                input_log_data['time'] = time.time()
                input_log_data['index'] = new_index
                input_log_data['cache_file_name'] = cache_file_name
                _atomic_write_json(cache_path, cache_data)
                _atomic_write_json(data_path, input_log)
                return

        # 新序列不合法或游标越界，结束输入流，删除缓存数据
        if mode == 1 and group:         # 群，接收群内所有人的信息
            input_log[platform]['group'][group]['all'] = {}
        elif mode == 2:                 # User，接收指定用户的信息，可理解为全局接收
            if group:
                input_log[platform]['group'][group][user_id] = {}
            else:
                input_log[platform]['private'][user_id] = {}
        elif mode == 3 and group:       # 群内User，接收群内指定用户信息，可理解为群聊接收
            input_log[platform]['group'][group][user_id] = {}
        _atomic_write_json(data_path, input_log)
        _remove_if_exists(cache_path)
        _remove_if_exists(legacy_cache_path)
        return
