# -*- encoding: utf-8 -*-
r'''
     ██╗██╗   ██╗██╗   ██╗███╗   ██╗██╗  ██╗ ██████╗
     ██║╚██╗ ██╔╝██║   ██║████╗  ██║██║ ██╔╝██╔═══██╗
     ██║ ╚████╔╝ ██║   ██║██╔██╗ ██║█████╔╝ ██║   ██║
██   ██║  ╚██╔╝  ██║   ██║██║╚██╗██║██╔═██╗ ██║   ██║
╚█████╔╝   ██║   ╚██████╔╝██║ ╚████║██║  ██╗╚██████╔╝
 ╚════╝    ╚═╝    ╚═════╝ ╚═╝  ╚═══╝╚═╝  ╚═╝ ╚═════╝

    Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at
    https://www.apache.org/licenses/LICENSE-2.0
    Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
'''
import json
import os
import pickle
import tempfile
import threading
from typing import Any

FILE_NAME = '.' + os.sep + 'user' + os.sep + 'UserConf.dat'
_CONF_LOCK = threading.RLock()


def _allow_legacy_pickle() -> bool:
    return os.environ.get('OLIVOS_ALLOW_LEGACY_PICKLE') == '1'


def writeInto(_file: str, _obj: Any, _mode='w'):
    """以 UTF-8 JSON 原子写入配置文件。"""
    parent_dir = os.path.dirname(os.path.abspath(_file)) or 'user'
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix='.jyunko-', suffix='.tmp', dir=parent_dir)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(_obj, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, _file)
        tmp_path = None
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def readOut(_file: str, _mode='rb'):
    """读取配置文件；默认仅接受 JSON，仅在 OLIVOS_ALLOW_LEGACY_PICKLE=1 时只读迁移旧 pickle。"""
    parent_dir = os.path.dirname(os.path.abspath(_file)) or 'user'
    os.makedirs(parent_dir, exist_ok=True)
    with open(_file, 'rb') as f:
        raw = f.read()
    try:
        return json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        if not _allow_legacy_pickle():
            raise RuntimeError(
                'Legacy pickle file [%s] is disabled by default; '
                'set OLIVOS_ALLOW_LEGACY_PICKLE=1 to enable read-only migration.'
                % _file
            ) from None
        return pickle.loads(raw)


def _ensure_conf_loaded():
    if not os.path.exists(FILE_NAME):
        originalConf = [{'uid': {}}, {'gid': {}}]
        writeInto(FILE_NAME, originalConf)
        return originalConf
    return readOut(FILE_NAME)


def setUserConf(user_id: 'int|str', keyConf: str, val: Any):
    """写入用户配置

    @user_id : int|str
        待传入的用户ID.
    @keyConf : str
        配置项.
    @val : any
        配置项对应值.

    >>> setUserConf(plugin_event.data.user_id,"jrrp",0)
    """
    with _CONF_LOCK:
        tmpConf = _ensure_conf_loaded()
        try:
            tmpLst = tmpConf[0]['uid'][str(user_id)]
        except KeyError:
            tmpLst = tmpConf[0]['uid'][str(user_id)] = {}
        tmpLst[keyConf] = val
        writeInto(FILE_NAME, tmpConf)


def getUserConf(user_id: 'int|str', keyConf: str, perhapsVal=None) -> Any:
    """获取用户配置

    @user_id : int|str
        待传入的用户ID.
    @keyConf : str
        配置项.
    @[opt=perhapsVal] : any
        配置项取None时的备选参数.

    >>> setUserConf(plugin_event.data.user_id,"jrrp",100)
    >>> print(getUserConf(plugin_event.data.user_id,"jrrp",0))
    100
    """
    with _CONF_LOCK:
        tmpConf = _ensure_conf_loaded()
        try:
            return tmpConf[0]['uid'][str(user_id)][keyConf]
        except KeyError:
            return perhapsVal


def setGroupConf(group_id: 'int|str', keyConf: str, val: Any):
    """写入群配置

    @group_id : int|str
        待传入的群组ID.
    @keyConf : str
        配置项.
    @val : any
        配置项对应值.

    >>> setUserConf(plugin_event.data.user_id,"jrrp",0)
    """
    with _CONF_LOCK:
        tmpConf = _ensure_conf_loaded()
        try:
            tmpLst = tmpConf[1]['gid'][str(group_id)]
        except KeyError:
            tmpLst = tmpConf[1]['gid'][str(group_id)] = {}
        tmpLst[keyConf] = val
        writeInto(FILE_NAME, tmpConf)


def getGroupConf(group_id: 'int|str', keyConf: str, perhapsVal=None) -> Any:
    """获取群组配置

    @group_id : int|str
        待传入的群组ID.
    @keyConf : str
        配置项.
    @[opt=perhapsVal] : any
        配置项取None时的备选参数.

    >>> setGroupConf(plugin_event.data.group_id,"许可",True)
    >>> print(getGroupConf(plugin_event.data.group_id,"许可",0))
    True
    """
    with _CONF_LOCK:
        tmpConf = _ensure_conf_loaded()
        try:
            return tmpConf[1]['gid'][str(group_id)][keyConf]
        except KeyError:
            return perhapsVal
