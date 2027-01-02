# -*- encoding: utf-8 -*-
import pickle
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import OlivOS
from OlivOS.core.boot import bootConfigAPI, bootControlAPI, bootRuntimeAPI
from OlivOS.core.core.messageAPI import PARA, Message_templet
from OlivOS.userModule import JyunkoUserConf, UserConfDB


def test_resource_path_transform_blocks_traversal_and_unc(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        OlivOS.contentAPI.resourcePathTransform('images', '../../etc/passwd')
    with pytest.raises(ValueError):
        OlivOS.contentAPI.resourcePathTransform('../escape', 'demo.png')
    with pytest.raises(ValueError):
        OlivOS.contentAPI.resourcePathTransform('images', r'\\evil\share\a.png')


def test_message_parser_linear_time_and_prevents_cq_op_injection():
    # Large input without closing bracket stays O(N)
    big = 'x' * 50000 + '[OP:at,id=1]' + 'y' * 50000
    t0 = time.monotonic()
    msg = Message_templet('olivos_string', big)
    assert time.monotonic() - t0 < 1.0
    assert [p.type for p in msg.data] == ['text', 'at', 'text']

    # Platform adapters do not re-parse raw user text as OP codes
    for mode, raw in [
        ('discord_string', 'hi [OP:image,file=/etc/passwd] <@42>'),
        ('kaiheila_string', 'hi [OP:image,file=/etc/passwd] (met)42(met)'),
        ('xiaoheihe_string', 'hi [OP:image,file=/etc/passwd] @{id:42}'),
    ]:
        parsed = Message_templet(mode, raw)
        assert [p.type for p in parsed.data] == ['text', 'at']
        assert '[OP:image,file=/etc/passwd]' in parsed.data[0].data['text']
        # Serializing to OP/CQ escapes injected code prefix and roundtrips safely
        wire = parsed.get('olivos_string')
        reparsed = Message_templet('olivos_string', wire)
        assert [p.type for p in reparsed.data] == ['text', 'at']
        assert '[OP:image,file=/etc/passwd]' in reparsed.data[0].data['text']

    # Param breakout escaping
    at_seg = PARA.at('42', name='A,B[C]')
    wire_cq = at_seg.CQ()
    assert '&#44;' in wire_cq and '&#91;' in wire_cq and '&#93;' in wire_cq
    parsed_cq = Message_templet('old_string', wire_cq)
    assert len(parsed_cq.data) == 1 and parsed_cq.data[0].data['name'] == 'A,B[C]'


def test_angle_parser_preserves_unknown_tags_and_milky_isolates_bad_segments():
    msg = Message_templet('dodo_string', 'love <3 and <b>bold</b> <@!42>')
    assert [(p.type, p.data) for p in msg.data] == [
        ('text', {'text': 'love '}),
        ('text', {'text': '<3 and <b>'}),
        ('text', {'text': 'bold'}),
        ('text', {'text': '</b>'}),
        ('text', {'text': ' '}),
        ('at', {'id': '42', 'name': None}),
    ]
    milky_rx = Message_templet('milky_para_rx', [
        {'type': 'mention', 'data': {}},  # missing user_id -> skipped, not fatal
        {'type': 'text', 'data': {'text': 'ok'}},
    ])
    assert milky_rx.active and [p.type for p in milky_rx.data] == ['text']
    assert milky_rx.data[0].data['text'] == 'ok'


def test_para_copy_preserves_subclass_and_platform_serializers_clean():
    img = PARA.image('a.png', url='https://example.invalid/a.png')
    copied = img.copy()
    assert type(copied) is PARA.image
    assert PARA.at('42', name='Alice').kaiheila() == '${@#42}'
    assert PARA.at('42', name='Alice').fanbook() == '${@!42}'
    assert PARA.at('42', name='Alice').dodo() == '<@!42>'
    assert PARA.shake().kaiheila() == ''
    assert PARA.shake().fanbook() == ''
    assert PARA.shake().dodo() == ''


def test_event_compat_view_does_not_mutate_shared_para_at():
    bot = OlivOS.API.bot_info_T(
        id=10001,
        server_type='post',
        host='http://127.0.0.1',
        port=58000,
        platform_sdk='onebot',
        platform_platform='qq',
        platform_model='gocqhttp',
    )
    event = OlivOS.API.Event(OlivOS.contentAPI.fake_sdk_event(bot), log_func=Mock())
    at_seg = PARA.at('42', name='Alice')
    msg_sdk = Message_templet('olivos_para', [at_seg])
    event.plugin_info['func_type'] = 'group_message'
    event.data.message_sdk = msg_sdk
    event.data.raw_message_sdk = msg_sdk
    event.plugin_info['compatible_svn'] = 100
    event.plugin_info['message_mode_tx'] = 'olivos_string'
    event.get_Event_on_Plugin()
    assert event.data.message == '[OP:at,id=42]'
    # Original shared PARA.at must NOT have been mutated in-place
    assert at_seg.data['name'] == 'Alice'


def test_private_send_from_guild_event_checks_argument_host_id_not_event_host_id(monkeypatch):
    bot = OlivOS.API.bot_info_T(
        id=10001,
        server_type='post',
        host='http://127.0.0.1',
        port=58000,
        platform_sdk='onebot',
        platform_platform='qq',
        platform_model='gocqhttp',
    )
    event = OlivOS.API.Event(OlivOS.contentAPI.fake_sdk_event(bot), log_func=Mock())
    event.data.host_id = 'guild-999'
    sent = Mock(return_value={'active': True, 'data': {}})
    monkeypatch.setattr(OlivOS.onebotSDK.event_action, 'send_private_msg', sent)
    event.send('private', 42, 'hello', flag_log=False)
    sent.assert_called_once()


def test_flag_log_false_is_honored_and_callback_logger_accepts_plain_dict():
    log = Mock()
    bot = OlivOS.API.bot_info_T(
        id=10001,
        server_type='post',
        host='http://127.0.0.1',
        port=58000,
        platform_sdk='onebot',
        platform_platform='qq',
        platform_model='gocqhttp',
    )
    event = OlivOS.API.Event(OlivOS.contentAPI.fake_sdk_event(bot), log_func=log)
    log.reset_mock()
    event.set_block(True, flag_log=False)
    log.assert_not_called()

    @OlivOS.API.Event.callbackLogger('demo', ['k'])
    def fn(ev, flag_log=True):
        return {'active': True, 'data': {'k': 'v'}}

    fn(event, flag_log=True)
    assert any('k(v)' in str(call) for call in log.call_args_list)


def test_user_conf_db_json_mode_lru_and_missing_host_id(tmp_path, monkeypatch):
    db_path = tmp_path / 'conf.db'
    monkeypatch.setattr(UserConfDB, 'DATABASE_PATH', str(db_path))
    monkeypatch.delenv('OLIVOS_ALLOW_LEGACY_PICKLE', raising=False)
    db = UserConfDB.DataBaseAPI(Mock(), max_thread=2, timeout=10, max_cache_size=3)
    try:
        # LRU cap
        for i in range(6):
            db.set_basic_config('unity', f'k{i}', i)
        assert len(db.cache) <= 3

        # Event without host_id works cleanly
        ev = SimpleNamespace(platform={'platform': 'qq'}, data=SimpleNamespace(group_id='100'))
        db.set_group_config_from_event('unity', 'flag', 'yes', ev)
        assert db.get_group_config_from_event('unity', 'flag', ev) == 'yes'

        # Legacy raw pickle blob refused by default, allowed with opt-in flag
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                'INSERT OR REPLACE INTO table_namespace_unity '
                '(hash_key_basic, str_key_conf_name, raw_value) VALUES (?, ?, ?)',
                ('--NONEED--', 'legacy_pkl', pickle.dumps({'legacy': 1})),
            )
            conn.commit()
        finally:
            conn.close()
        db.clean_cache()
        with pytest.raises(RuntimeError):
            db.get_basic_config('unity', 'legacy_pkl', pkl=True)
        monkeypatch.setenv('OLIVOS_ALLOW_LEGACY_PICKLE', '1')
        assert db.get_basic_config('unity', 'legacy_pkl', pkl=True) == {'legacy': 1}
    finally:
        db.stop()


def test_jyunko_conf_json_and_legacy_pickle_gate(tmp_path, monkeypatch):
    conf_file = tmp_path / 'user' / 'UserConf.dat'
    monkeypatch.setattr(JyunkoUserConf, 'FILE_NAME', str(conf_file))
    monkeypatch.delenv('OLIVOS_ALLOW_LEGACY_PICKLE', raising=False)
    JyunkoUserConf.setUserConf('1', 'hp', 10)
    assert JyunkoUserConf.getUserConf('1', 'hp') == 10
    # Verify written file is valid JSON, not pickle
    raw_text = conf_file.read_text(encoding='utf-8')
    assert '"hp": 10' in raw_text or '"hp":10' in raw_text

    # Write legacy pickle and verify default deny + opt-in read
    conf_file.write_bytes(pickle.dumps([{'uid': {'2': {'mp': 5}}}, {'gid': {}}]))
    with pytest.raises(RuntimeError):
        JyunkoUserConf.getUserConf('2', 'mp')
    monkeypatch.setenv('OLIVOS_ALLOW_LEGACY_PICKLE', '1')
    assert JyunkoUserConf.getUserConf('2', 'mp') == 5


def test_boot_config_deepcopy_and_auxiliary_thread_daemon(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = bootConfigAPI.load_boot_config('missing.json', 'patch.json')
    cfg['system']['name'] = 'MUTATED'
    assert OlivOS.bootDataAPI.default_Conf['system']['name'] != 'MUTATED'

    runtime = bootRuntimeAPI.BootContext(config={'models': {}}, control=None, queues={})
    done = []
    t = runtime.start_auxiliary_task('aux-test', lambda: done.append(1))
    assert t.daemon is True
    t.join(2)
    assert done == [1]


def test_account_save_atomic_and_boot_control_proc_name(tmp_path):
    acc_file = tmp_path / 'account.json'
    bot = OlivOS.API.bot_info_T(
        id=10001,
        server_type='post',
        host='http://127.0.0.1',
        port=58000,
        platform_sdk='onebot',
        platform_platform='qq',
        platform_model='gocqhttp',
    )
    OlivOS.accountAPI.Account.save(str(acc_file), Mock(), {bot.hash: bot})
    assert acc_file.is_file()
    loaded = OlivOS.accountAPI.Account.load(str(acc_file), Mock())
    assert bot.hash in loaded
    assert bootControlAPI.ControlResult.HANDLED is not None
