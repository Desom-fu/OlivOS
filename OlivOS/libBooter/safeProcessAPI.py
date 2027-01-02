# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/libBooter/safeProcessAPI.py
@Author    :   OlivOS-Team
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   Safe subprocess launch, Windows Job Object lifecycle, and bounded ZIP extraction
'''

import ctypes
import os
import stat
import subprocess
import threading
import unicodedata
import weakref
import zipfile

DEFAULT_MAX_ZIP_ENTRIES = 20000
DEFAULT_MAX_ZIP_TOTAL_SIZE = 2 * 1024 * 1024 * 1024  # 2 GiB (NapCat / Electron runtimes)
DEFAULT_MAX_ZIP_RATIO = 200
_RATIO_MIN_SIZE = 1024 * 1024
_WINDOWS_DEVICES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} | {
    prefix + digit for prefix in ('COM', 'LPT') for digit in '123456789¹²³'
}
_CMD_FORBIDDEN_CHARS = set('&|<>^%"!\x00\r\n')

_job_lock = threading.Lock()
_owner_jobs = weakref.WeakKeyDictionary()


def _is_windows_device(name: str) -> bool:
    return name.split('.', 1)[0].rstrip(' ').upper() in _WINDOWS_DEVICES


def support_gbk_once(zip_file: zipfile.ZipFile) -> zipfile.ZipFile:
    """Idempotently restore legacy cp437-encoded GBK filenames in a ZipFile."""
    if getattr(zip_file, '_olivos_gbk_fixed', False):
        return zip_file
    name_to_info = zip_file.NameToInfo
    for name, info in name_to_info.copy().items():
        try:
            real_name = name.encode('cp437').decode('gbk')
        except Exception:
            real_name = name
        if real_name != name:
            info.filename = real_name
            del name_to_info[name]
            name_to_info[real_name] = info
    setattr(zip_file, '_olivos_gbk_fixed', True)
    return zip_file


def _validate_zip_member(info: zipfile.ZipInfo):
    raw_name = info.filename
    if '\x00' in raw_name or '\x00' in getattr(info, 'orig_filename', ''):
        raise ValueError(f'Unsafe ZIP member name: {raw_name!r}')
    normalized = raw_name.replace('\\', '/')
    if (
        normalized.startswith('/')
        or (len(normalized) >= 2 and normalized[1] == ':')
        or any(char in ':*?"<>|' or unicodedata.category(char) == 'Cc' for char in normalized)
    ):
        raise ValueError(f'Unsafe ZIP path: {raw_name!r}')
    parts = [part for part in normalized.split('/') if part]
    if any(part in ('.', '..') or part.endswith((' ', '.')) or _is_windows_device(part) for part in parts):
        raise ValueError(f'Unsafe ZIP path component: {raw_name!r}')
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise ValueError(f'ZIP archive must not contain symlinks: {raw_name!r}')
    is_dir = normalized.endswith('/') or stat.S_ISDIR(mode) or bool(info.external_attr & 0x10)
    if is_dir and info.file_size:
        raise ValueError(f'ZIP directory entry contains data: {raw_name!r}')
    if not parts and not is_dir:
        raise ValueError(f'Unsafe empty ZIP path: {raw_name!r}')
    return parts, is_dir


def safe_extract_zip(
    zip_file_path,
    target_dir,
    *,
    decode_gbk: bool = False,
    max_entries: int = DEFAULT_MAX_ZIP_ENTRIES,
    max_total_size: int = DEFAULT_MAX_ZIP_TOTAL_SIZE,
    max_ratio: int = DEFAULT_MAX_ZIP_RATIO,
):
    """Safely extract a ZIP archive with path-traversal, symlink, and zip-bomb checks."""
    dest_root = os.path.realpath(os.fspath(target_dir))
    os.makedirs(dest_root, exist_ok=True)
    with zipfile.ZipFile(zip_file_path, 'r') as zf:
        if decode_gbk:
            support_gbk_once(zf)
        entries = zf.infolist()
        if len(entries) > max_entries:
            raise ValueError(f'ZIP archive exceeds maximum entry count ({max_entries})')
        declared_total = sum(max(0, info.file_size) for info in entries)
        if declared_total > max_total_size:
            raise ValueError(f'ZIP archive exceeds maximum total size ({max_total_size} bytes)')
        validated = []
        for info in entries:
            parts, is_dir = _validate_zip_member(info)
            if info.file_size >= _RATIO_MIN_SIZE and info.file_size > max_ratio * max(info.compress_size, 1):
                raise ValueError(f'ZIP member compression ratio exceeds {max_ratio}: {info.filename!r}')
            if not parts:
                continue
            member_dest = os.path.realpath(os.path.join(dest_root, *parts))
            if os.path.commonpath([dest_root, member_dest]) != dest_root:
                raise ValueError(f'ZIP path escapes target directory: {info.filename!r}')
            validated.append((info, member_dest, is_dir))

        total_written = 0
        for info, member_dest, is_dir in validated:
            if is_dir:
                os.makedirs(member_dest, exist_ok=True)
                continue
            parent_dir = os.path.dirname(member_dest)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            if os.path.islink(member_dest):
                raise ValueError(f'Refusing to overwrite symlink: {member_dest}')
            written = 0
            remaining_budget = max_total_size - total_written
            limit = min(info.file_size, remaining_budget)
            try:
                with zf.open(info, 'r') as src, open(member_dest, 'wb') as dst:
                    while True:
                        chunk = src.read(64 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limit:
                            raise ValueError(
                                f'Expanded ZIP member exceeds allowed size: {info.filename!r}'
                            )
                        dst.write(chunk)
                if written != info.file_size:
                    raise ValueError(f'Expanded ZIP member size mismatch: {info.filename!r}')
            except BaseException:
                try:
                    if os.path.exists(member_dest):
                        os.unlink(member_dest)
                except OSError:
                    pass
                raise
            total_written += written


def validate_port(port) -> int:
    try:
        port_num = int(str(port).strip())
    except (TypeError, ValueError):
        raise ValueError(f'Invalid port value: {port!r}') from None
    if port_num < 1 or port_num > 65535:
        raise ValueError(f'Port out of range (1..65535): {port_num}')
    return port_num


def validate_cli_arg(value, name: str = 'arg', *, allow_empty: bool = False, allow_shell_meta: bool = False) -> str:
    text = '' if value is None else str(value)
    if not allow_empty and text == '':
        raise ValueError(f'Missing required CLI argument: {name}')
    forbidden = {'\x00', '\r', '\n'} if allow_shell_meta else _CMD_FORBIDDEN_CHARS
    if any(ch in forbidden for ch in text):
        raise ValueError(f'Unsafe character in CLI argument {name}')
    return text


if os.name == 'nt':
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ('ReadOperationCount', ctypes.c_uint64),
            ('WriteOperationCount', ctypes.c_uint64),
            ('OtherOperationCount', ctypes.c_uint64),
            ('ReadTransferCount', ctypes.c_uint64),
            ('WriteTransferCount', ctypes.c_uint64),
            ('OtherTransferCount', ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('PerProcessUserTimeLimit', ctypes.c_int64),
            ('PerJobUserTimeLimit', ctypes.c_int64),
            ('LimitFlags', wintypes.DWORD),
            ('MinimumWorkingSetSize', ctypes.c_size_t),
            ('MaximumWorkingSetSize', ctypes.c_size_t),
            ('ActiveProcessLimit', wintypes.DWORD),
            ('Affinity', ctypes.c_size_t),
            ('PriorityClass', wintypes.DWORD),
            ('SchedulingClass', wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ('BasicLimitInformation', _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ('IoInfo', _IO_COUNTERS),
            ('ProcessMemoryLimit', ctypes.c_size_t),
            ('JobMemoryLimit', ctypes.c_size_t),
            ('PeakProcessMemoryUsed', ctypes.c_size_t),
            ('PeakJobMemoryUsed', ctypes.c_size_t),
        ]

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9


def _create_kill_on_close_job():
    if os.name != 'nt':
        return None
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        return None
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        handle,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        kernel32.CloseHandle(handle)
        return None
    return handle


def assign_process_to_job(owner, proc: subprocess.Popen) -> bool:
    """Attach a Windows child process to a per-owner kill-on-close Job Object."""
    if os.name != 'nt' or owner is None or proc is None:
        return False
    proc_handle = getattr(proc, '_handle', None)
    if not proc_handle:
        return False
    try:
        with _job_lock:
            job_handle = _owner_jobs.get(owner)
            if not job_handle:
                job_handle = _create_kill_on_close_job()
                if not job_handle:
                    return False
                _owner_jobs[owner] = job_handle
        kernel32 = ctypes.windll.kernel32
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        return bool(kernel32.AssignProcessToJobObject(job_handle, int(proc_handle)))
    except Exception:
        return False


def close_owner_job(owner) -> None:
    """Close and release any Windows Job Object owned by `owner`, killing child processes."""
    if os.name != 'nt' or owner is None:
        return
    with _job_lock:
        job_handle = _owner_jobs.pop(owner, None)
    if job_handle:
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            kernel32.CloseHandle(job_handle)
        except Exception:
            pass


def safe_popen(
    argv,
    *,
    cwd=None,
    env=None,
    owner=None,
    new_console: bool = True,
    capture_output: bool = True,
) -> subprocess.Popen:
    """Launch a subprocess with shell=False, merged stderr, and optional Windows Job Object."""
    if not isinstance(argv, (list, tuple)) or not argv:
        raise ValueError('argv must be a non-empty list of strings')
    kwargs = {
        'cwd': cwd,
        'shell': False,
        'env': env,
    }
    if capture_output:
        kwargs['stdin'] = subprocess.PIPE
        kwargs['stdout'] = subprocess.PIPE
        kwargs['stderr'] = subprocess.STDOUT
    if new_console and os.name == 'nt' and hasattr(subprocess, 'CREATE_NEW_CONSOLE'):
        kwargs['creationflags'] = subprocess.CREATE_NEW_CONSOLE
    proc = subprocess.Popen(list(argv), **kwargs)
    assign_process_to_job(owner, proc)
    return proc
