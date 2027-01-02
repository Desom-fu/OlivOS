# -*- encoding: utf-8 -*-
import queue
import time
from types import SimpleNamespace
from unittest.mock import Mock

from OlivOS.core.L10N import L10NAPI
from OlivOS.core.core import API, diagnoseAPI, pluginAPI, statisticsAPI


def test_l10n_o1_index_and_shallow_format():
    L10NAPI.set_language('zh-CN')
    t0 = time.monotonic()
    for _ in range(500):
        res = L10NAPI.t('Welcome to OlivOS {0}', '1.0')
    elapsed = time.monotonic() - t0
    assert res == '欢迎使用 青果核心交互栈 OlivOS 1.0'
    assert elapsed < 0.5
    # Non-deepcopyable object works in formatSTR thanks to shallow list(spec)

    class NoDeepCopy:
        def __deepcopy__(self, memo):
            raise RuntimeError('should not deepcopy')

        def __str__(self):
            return 'shallow-ok'

    assert L10NAPI.formatSTR('v={0}', [NoDeepCopy()]) == 'v=shallow-ok'


def test_diagnose_redacts_secrets_rotates_and_preserves_buffer_on_write_error(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnoseAPI, 'logfile_dir', str(tmp_path))
    assert diagnoseAPI.redact_sensitive_text('Authorization: Bearer supersecret123') == 'Authorization: Bearer ***'
    assert diagnoseAPI.redact_sensitive_text('access_token=abc123&x=1') == 'access_token=***&x=1'
    assert diagnoseAPI.redact_sensitive_text('normal chat message') == 'normal chat message'

    # Buffer preserved when write fails
    logger = diagnoseAPI.logger(logger_queue=queue.Queue(), logger_mode=['logfile'])
    logger.Proc_data['data_tmp']['logfile_lines'].append('keep-me\n')
    monkeypatch.setattr('builtins.open', Mock(side_effect=OSError('disk full')))
    logger.save_logfile()
    assert logger.Proc_data['data_tmp']['logfile_lines'] == ['keep-me\n']

    # Rotation works when size exceeded
    monkeypatch.undo()
    monkeypatch.setattr(diagnoseAPI, 'logfile_dir', str(tmp_path))
    logger.Proc_config['logfile_max_bytes'] = 10
    logger.Proc_config['logfile_backup_count'] = 2
    unity = tmp_path / diagnoseAPI.logfile_file_unity
    unity.write_text('0123456789ab', encoding='utf-8')
    logger.Proc_data['data_tmp']['logfile_lines'] = ['new-entry\n']
    logger.save_logfile()
    assert (tmp_path / (diagnoseAPI.logfile_file_unity + '.1')).is_file()
    assert 'new-entry' in unity.read_text(encoding='utf-8')


def test_diagnose_report_sink_error_throttled(monkeypatch):
    writes = []
    monkeypatch.setattr(diagnoseAPI.sys.stderr, 'write', lambda s: writes.append(s))
    logger = diagnoseAPI.logger(logger_queue=queue.Queue())
    now = {'t': 100.0}
    monkeypatch.setattr(diagnoseAPI.time, 'monotonic', lambda: now['t'])
    logger.report_sink_error()
    logger.report_sink_error()
    assert len(writes) == 1
    now['t'] = 165.0
    logger.report_sink_error()
    assert len(writes) == 2


def test_plugin_api_on_control_rx_type_check_and_full_queue_safe():
    full_q = queue.Queue(maxsize=1)
    full_q.put('occupied')
    loader = pluginAPI.shallow(rx_queue=full_q, control_queue=full_q)
    # Non-dict data must NOT crash on_control_rx (was `type(packet.key['data'])`)
    loader.on_control_rx(API.Control.packet('send', {'data': 'not-a-dict'}))
    # Full queue must NOT raise queue.Full
    loader.sendControlEvent('send', {'x': 1})
    loader.set_restart()
    loader.set_check_update()


def test_plugin_api_gates_debug_log_and_handles_menu_without_bot_info(monkeypatch):
    logs = []
    loader = pluginAPI.shallow(debug_mode=False)
    loader.log = lambda level, msg, seg=None: logs.append((level, msg))
    called = []
    fake_mod = SimpleNamespace(main=SimpleNamespace(Event=SimpleNamespace(
        menu=lambda plugin_event, Proc: called.append(plugin_event.data.event)
    )))
    loader.plugin_models_dict = {
        'demo': {
            'namespace': 'demo', 'name': 'demo', 'model': fake_mod,
            'support': [{'sdk': 'all', 'platform': 'all', 'model': 'all'}],
        }
    }
    loader.plugin_models_call_list = ['demo']
    pkt = API.Control.packet('send', {'data': {'action': 'plugin_menu', 'namespace': 'demo', 'event': 'open'}})
    loader.run_plugin(pkt)
    assert called == ['open']
    # No hot-path level=0 debug log when debug_mode=False
    assert not any(level == 0 for level, _ in logs)


def test_statistics_masks_key_equals_and_clamps_scan_interval():
    masked = statisticsAPI._masked_cmdline(['app.exe', '--key=secret123', '--api-key=tok456', '--token', 'abc'])
    assert 'secret123' not in masked
    assert 'tok456' not in masked
    assert 'abc' not in masked
    assert '--key=********' in masked
    assert '--api-key=********' in masked

    monitor = statisticsAPI.server(scan_interval=0.01)
    assert monitor.scan_interval >= statisticsAPI.MIN_SCAN_INTERVAL_SECONDS
    assert monitor.Proc_info.scan_interval == monitor.scan_interval


def test_statistics_tiered_disk_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(statisticsAPI.psutil, 'disk_partitions', lambda all=False: calls.append(1) or [])
    monkeypatch.setattr(statisticsAPI.psutil, 'disk_usage', lambda p: SimpleNamespace(total=100, used=50, percent=50.0))
    clock = {'t': 100.0}
    monkeypatch.setattr(statisticsAPI.time, 'monotonic', lambda: clock['t'])
    monitor = statisticsAPI.server(scan_interval=1.0)
    monitor._memory_io.disabled = True
    monitor._sample_performance()
    clock['t'] = 105.0
    monitor._sample_performance()
    assert len(calls) == 1  # cached within 30s window
    clock['t'] = 135.0
    monitor._sample_performance()
    assert len(calls) == 2
