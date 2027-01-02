"""Batch 4 regression tests: libBooter hardening, updateAPI, StoppableThread, NativeGUI & PERF-03."""

import hashlib
import os
import queue
import stat
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import OlivOS
from OlivOS.libBooter import safeProcessAPI


def test_no_shell_true_in_libbooter_sources():
    libbooter_dir = Path(OlivOS.__file__).resolve().parent / 'libBooter'
    for py_file in sorted(libbooter_dir.glob('*.py')):
        text = py_file.read_text(encoding='utf-8')
        assert 'shell=True' not in text, f'shell=True still found in {py_file.name}'


def test_safe_extract_zip_blocks_traversal_symlink_and_bomb(tmp_path):
    # 1. Zip Slip path traversal
    traversal_zip = tmp_path / 'traversal.zip'
    with zipfile.ZipFile(traversal_zip, 'w') as zf:
        zf.writestr('../escape.txt', 'pwn')
    with pytest.raises(ValueError):
        safeProcessAPI.safe_extract_zip(traversal_zip, tmp_path / 'out1')
    assert not (tmp_path / 'escape.txt').exists()

    # 2. Symlink entry
    symlink_zip = tmp_path / 'symlink.zip'
    with zipfile.ZipFile(symlink_zip, 'w') as zf:
        info = zipfile.ZipInfo('link.txt')
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, '/etc/passwd')
    with pytest.raises(ValueError):
        safeProcessAPI.safe_extract_zip(symlink_zip, tmp_path / 'out2')

    # 3. Decompression bomb (ratio > max_ratio)
    bomb_zip = tmp_path / 'bomb.zip'
    with zipfile.ZipFile(bomb_zip, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('zeros.bin', b'\x00' * (2 * 1024 * 1024))
    with pytest.raises(ValueError):
        safeProcessAPI.safe_extract_zip(bomb_zip, tmp_path / 'out3', max_ratio=50)

    # 4. updateAPI.unZipFile also blocks traversal
    with pytest.raises(ValueError):
        OlivOS.updateAPI.unZipFile(traversal_zip, tmp_path / 'out4')


def test_support_gbk_once_is_idempotent(tmp_path):
    # 1. Genuine legacy GBK ZIP (UTF-8 flag bit 0x800 unset; raw GBK bytes in headers)
    archive = tmp_path / 'gbk.zip'
    gbk_bytes = '中文配置.txt'.encode('gbk')
    placeholder = (b'a' * (len(gbk_bytes) - 4)) + b'.txt'
    with zipfile.ZipFile(archive, 'w') as zf:
        zf.writestr(placeholder.decode('ascii'), 'ok')
    raw_zip = archive.read_bytes()
    assert raw_zip.count(placeholder) == 2
    archive.write_bytes(raw_zip.replace(placeholder, gbk_bytes))

    with zipfile.ZipFile(archive, 'r') as zf:
        assert (zf.infolist()[0].flag_bits & 0x800) == 0
        safeProcessAPI.support_gbk_once(zf)
        safeProcessAPI.support_gbk_once(zf)
        assert zf.namelist() == ['中文配置.txt']

    # 2. UTF-8 Chinese ZIP stays intact without corruption
    utf8_archive = tmp_path / 'utf8.zip'
    with zipfile.ZipFile(utf8_archive, 'w') as zf:
        zf.writestr('中文配置.txt', 'ok')
    with zipfile.ZipFile(utf8_archive, 'r') as zf:
        assert (zf.infolist()[0].flag_bits & 0x800) != 0
        safeProcessAPI.support_gbk_once(zf)
        assert zf.namelist() == ['中文配置.txt']


def test_validate_port_and_cli_arg_reject_injection():
    assert safeProcessAPI.validate_port(8080) == 8080
    assert safeProcessAPI.validate_port('5700') == 5700
    for bad_port in (0, -1, 65536, '8080 & calc', None):
        with pytest.raises(ValueError):
            safeProcessAPI.validate_port(bad_port)

    assert safeProcessAPI.validate_cli_arg('10001', name='id') == '10001'
    for bad_arg in ('10001 & calc.exe', 'abc|whoami', 'a\nb', 'a"b', '%COMSPEC%'):
        with pytest.raises(ValueError):
            safeProcessAPI.validate_cli_arg(bad_arg, name='id', allow_shell_meta=False)


def test_update_api_get_http_file_enforces_https_and_status_200(tmp_path, monkeypatch):
    monkeypatch.setattr(OlivOS.webTool, 'get_system_proxy', lambda: {})
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append(url)
        if 'status300' in url:
            return SimpleNamespace(status_code=300, content=b'redirect', url=url)
        return SimpleNamespace(status_code=200, content=b'payload', url=url)

    monkeypatch.setattr(OlivOS.updateAPI.req, 'request', fake_request)

    # Remote cleartext HTTP rejected without making request
    target = tmp_path / 'pkg.bin'
    assert OlivOS.updateAPI.GETHttpFile('http://mirror.example.com/pkg.bin', target) is False
    assert calls == []
    assert not target.exists()

    # HTTP 300 is NOT treated as success and leaves no target file
    assert OlivOS.updateAPI.GETHttpFile('https://mirror.example.com/status300', target) is False
    assert not target.exists()

    # HTTPS 200 writes atomically
    assert OlivOS.updateAPI.GETHttpFile('https://mirror.example.com/ok', target) is True
    assert target.read_bytes() == b'payload'


def test_update_api_check_resource_supports_sha256_and_arm64(tmp_path, monkeypatch):
    payload = b'arm64-binary'
    sha = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(OlivOS.updateAPI.time, 'sleep', lambda _s: None)
    monkeypatch.setattr(OlivOS.updateAPI.platform, 'machine', lambda: 'ARM64')
    monkeypatch.setattr(
        OlivOS.updateAPI,
        'GETHttpJson2Dict',
        lambda _url: {
            'version': {
                'demo': {
                    'arm64': {'sha256': sha, 'path': 'https://example.invalid/demo.bin'},
                }
            }
        },
    )

    def fake_download(url, dst):
        assert url == 'https://example.invalid/demo.bin'
        Path(dst).write_bytes(payload)
        return True

    monkeypatch.setattr(OlivOS.updateAPI, 'GETHttpFile', fake_download)
    target = tmp_path / 'demo.bin'
    tmp_dl = tmp_path / 'demo.bin.tmp'
    OlivOS.updateAPI.checkResouceFile(
        logger_proc=None,
        resouce_name='demo',
        resouce_api='https://example.invalid/manifest.json',
        filePath=str(target),
        filePathUpdate=str(tmp_dl),
        filePathFORCESKIP=str(tmp_path / 'FORCESKIP'),
    )
    assert target.read_bytes() == payload
    assert not tmp_dl.exists()


@pytest.mark.skipif(os.name != 'nt', reason='Windows libBooter')
def test_cwcb_batch_has_no_vbs_or_pause_and_astral_has_on_terminate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from OlivOS.libBooter import libAstralQsignEXEModelAPI, libCWCBEXEModelAPI

    libCWCBEXEModelAPI.cwcbInstallCommand()
    text = (tmp_path / 'lib/install_cwcb.bat').read_text(encoding='utf-8')
    assert 'getadmin.vbs' not in text
    assert 'pause' not in text.lower()
    assert 'CWeChatRobot.exe /regserver' in text

    control_queue = queue.Queue()
    srv = libAstralQsignEXEModelAPI.server(
        Proc_name='astral',
        control_queue=control_queue,
        bot_info_dict={'k': SimpleNamespace(hash='h1')},
    )
    srv.send_log_event('hello')
    pkt = control_queue.get_nowait()
    assert pkt.key['data']['hash'] == 'astral'
    srv.on_terminate()
    assert srv.flag_run is False


def test_stoppable_thread_join_waits_for_exit():
    finished = threading.Event()

    def work():
        time.sleep(0.05)
        finished.set()

    thread = OlivOS.API.StoppableThread(target=work, daemon=True)
    thread.start()
    thread.join(timeout=2.0)
    assert finished.is_set()
    assert not thread.is_alive()


@pytest.mark.skipif(os.name != 'nt', reason='Windows NativeGUI')
def test_native_gui_on_terminate_and_batch_log_drain(monkeypatch):
    from OlivOS.nativeGUI import nativeWinUIAPI

    # 1. Zero nested Toplevel.mainloop() in nativeWinUIAPI
    source = Path(nativeWinUIAPI.__file__).read_text(encoding='utf-8')
    mainloop_lines = [line.strip() for line in source.splitlines() if '.mainloop()' in line]
    assert mainloop_lines == ["self.UIObject['main_tk'].mainloop()"]

    # 2. on_terminate stops pystray icon and schedules main_tk.quit
    dock = nativeWinUIAPI.dock(rx_queue=queue.Queue(), control_queue=queue.Queue(), bot_info_dict={})
    fake_icon = Mock()
    dock.UIObject['root_shallow'] = SimpleNamespace(UIObject={'shallow_root': fake_icon})
    scheduled = []
    fake_tk = SimpleNamespace(
        after=lambda delay, cb: scheduled.append((delay, cb)) or 'after-1',
        after_cancel=Mock(),
        quit=Mock(),
    )
    dock.UIObject['main_tk'] = fake_tk
    dock.on_terminate()
    fake_icon.stop.assert_called_once()
    assert scheduled and scheduled[0][0] == 0
    scheduled[0][1]()
    fake_tk.quit.assert_called_once()

    # 3. process_msg drains multiple log packets in a single frame and flushes once
    dock2 = nativeWinUIAPI.dock(rx_queue=queue.Queue(), control_queue=queue.Queue(), bot_info_dict={})
    dock2.UIObject['main_tk'] = SimpleNamespace(after=lambda delay, cb: 'after-2')
    added = []
    flushed = []
    fake_term = SimpleNamespace(
        tree_add_line=lambda data, defer_scroll=False: added.append((data, defer_scroll)),
        flush_tree_view=lambda: flushed.append(True),
    )
    dock2.UIObject['root_OlivOS_terminal'] = fake_term
    for i in range(10):
        dock2.Proc_info.rx_queue.put(
            OlivOS.API.Control.packet('send', {'data': {'action': 'logger', 'data': {'str': f'msg-{i}'}}})
        )
    dock2.process_msg()
    assert len(added) == 10
    assert all(defer is True for _, defer in added)
    assert len(flushed) == 1


@pytest.mark.skipif(os.name != 'nt', reason='Windows NativeGUI')
def test_send_open_forum_marshals_off_thread_error(monkeypatch):
    from OlivOS.nativeGUI import nativeWinUIAPI

    rx_queue = queue.Queue()
    dock = nativeWinUIAPI.dock(rx_queue=rx_queue, control_queue=queue.Queue(), bot_info_dict={})
    dock.UIObject['main_tk'] = object()
    dock._tk_thread_id = -1  # Simulate calling from pystray background thread
    monkeypatch.setattr(nativeWinUIAPI.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(nativeWinUIAPI.webbrowser, 'open', lambda url: False)
    direct_errors = []
    monkeypatch.setattr(nativeWinUIAPI.tkinter.messagebox, 'showerror', lambda *a, **kw: direct_errors.append(a))

    dock.sendOpenForum()
    assert direct_errors == []
    pkt = rx_queue.get_nowait()
    assert pkt.key['data']['action'] == 'ui_error'
    assert pkt.key['data']['title'] == 'webbrowser.Error'


@pytest.mark.native_gui
@pytest.mark.skipif(os.name != 'nt', reason='Windows NativeGUI')
def test_password_dialog_clears_global_list_on_destroy():
    import tkinter
    from OlivOS.nativeGUI import nativeWinUIAPI

    try:
        root = tkinter.Tk()
    except tkinter.TclError as error:
        pytest.skip(f'tkinter unavailable: {error}')
    root.withdraw()
    try:
        before = len(nativeWinUIAPI.gPasswordDialogWindows)
        assert nativeWinUIAPI.show_password_dialog(root, 'ephemeral-secret-pw') is True
        assert len(nativeWinUIAPI.gPasswordDialogWindows) == before + 1
        win = nativeWinUIAPI.gPasswordDialogWindows[-1]
        win.destroy()
        root.update()
        assert win not in nativeWinUIAPI.gPasswordDialogWindows
    finally:
        root.destroy()


@pytest.mark.native_gui
@pytest.mark.skipif(os.name != 'nt', reason='Windows NativeGUI')
def test_tree_edit_ui_en_us_type_id_widget_cleanup_and_create_qsign():
    import tkinter
    from OlivOS.nativeGUI import multiLoginUIAPI

    try:
        root = tkinter.Tk()
    except tkinter.TclError as error:
        pytest.skip(f'tkinter unavailable: {error}')
    root.withdraw()
    token = OlivOS.L10NAPI.use_request_language('en-US')
    try:
        form = multiLoginUIAPI.TreeEditUI('create', {}, edit_commit_callback=lambda _: None, parent=root)
        form.start()
        edit_root = form.UIObject['edit_root']
        edit_root.withdraw()
        # Verify canonical type id stays canonical under en-US
        qsign_type_id = next(iter(form.UIData['edit_root_Combobox_dict']['type_qsign_array_note_list']))
        qsign_mapping = form.UIData['edit_root_Combobox_dict']['type_mapping_list'][qsign_type_id]
        type_id = form.get_type_id(
            str(qsign_mapping[0]),
            str(qsign_mapping[1]),
            str(qsign_mapping[2]),
            str(qsign_mapping[3]),
            str(qsign_mapping[4]),
        )
        assert type_id == qsign_type_id
        assert type_id in form.UIData['edit_root_Combobox_dict']['type_qsign_array_note_list']
        # Switching account types destroys previous dynamic widgets instead of leaking them
        before_count = len(edit_root.winfo_children())
        for _ in range(4):
            form.UIObject['edit_root_Combobox_Account_type'].set(
                form.UIData['edit_root_Combobox_dict']['type_display_list'][0]
            )
            form.tree_edit_UI_Combobox_ComboboxSelected(None, form.action, 'edit_root_Combobox_Account_type')
        after_count = len(edit_root.winfo_children())
        assert after_count == before_count
        # Create mode preserves user selection in qsign_protocal
        qsign_label = form.UIData['edit_root_Combobox_dict']['type_label_list'].get(qsign_type_id, qsign_type_id)
        form.UIObject['edit_root_Combobox_Account_type'].set(qsign_label)
        form.tree_edit_UI_Combobox_ComboboxSelected(None, form.action, 'edit_root_Combobox_Account_type')
        form.UIData['edit_root_Combobox_qsign_protocal_StringVar'].set('9.0.95')
        form.tree_edit_UI_Combobox_ComboboxSelected(None, form.action, 'edit_root_Combobox_qsign_protocal')
        assert form.UIData['edit_root_Combobox_qsign_protocal_StringVar'].get() == '9.0.95'
        edit_root.destroy()
    finally:
        OlivOS.L10NAPI.reset_request_language(token)
        root.destroy()
