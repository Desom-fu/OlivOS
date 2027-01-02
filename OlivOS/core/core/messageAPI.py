# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/messageAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

import time
import json
import re

import traceback

_CQ_TEXT_ENTITY_RE = re.compile(r'&(amp;|#91;|#93;)')
_CQ_PARAM_ENTITY_RE = re.compile(r'&(amp;|#91;|#93;|#44;)')
_KAIHEILA_MET_RE = re.compile(r'\(met\)(\d+)\(met\)')
_KAIHEILA_ESC_RE = re.compile(r'\\(.)')
_DISCORD_AT_RE = re.compile(r'<@(\d+)>')
_XIAOHEIHE_AT_RE = re.compile(r'@\{id:(\d+)\}')


def escape_code_text(text: str, code_key: str) -> str:
    value = str(text)
    value = _CQ_TEXT_ENTITY_RE.sub(r'&amp;\1', value)
    prefix = '[' + code_key + ':'
    if prefix in value:
        value = value.replace(prefix, '&#91;' + code_key + ':')
    return value


def unescape_code_text(text: str) -> str:
    value = str(text)
    if '&' not in value:
        return value
    return value.replace('&#91;', '[').replace('&#93;', ']').replace('&amp;', '&')


def escape_code_param(value: str) -> str:
    text = str(value)
    text = _CQ_PARAM_ENTITY_RE.sub(r'&amp;\1', text)
    return text.replace('[', '&#91;').replace(']', '&#93;').replace(',', '&#44;')


def unescape_code_param(value: str) -> str:
    text = str(value)
    if '&' not in text:
        return text
    return (
        text.replace('&#44;', ',')
        .replace('&#91;', '[')
        .replace('&#93;', ']')
        .replace('&amp;', '&')
    )


# platform sdk model
dictMessageType = {
    'wechat': {
        'onebot': {
            'onebotV12': 'obv12_para',
            'ComWeChatBotClient': 'obv12_para'
        }
    },
    'qq': {
        'onebot': {
            'default': 'old_string',
            'onebotV12': 'obv12_para',
            'red': 'olivos_para',
            'gocqhttp': 'old_string',
            'gocqhttp_hide': 'old_string',
            'gocqhttp_show': 'old_string',
            'gocqhttp_show_Android_Phone': 'old_string',
            'gocqhttp_show_Android_Pad': 'old_string',
            'gocqhttp_show_Android_Watch': 'old_string',
            'gocqhttp_show_iPad': 'old_string',
            'gocqhttp_show_iMac': 'old_string',
            'gocqhttp_show_old': 'old_string',
            'walleq': 'obv12_para',
            'walleq_hide': 'obv12_para',
            'walleq_show': 'obv12_para',
            'walleq_show_Android_Phone': 'obv12_para',
            'walleq_show_Android_Pad': 'obv12_para',
            'walleq_show_Android_Watch': 'obv12_para',
            'walleq_show_iPad': 'obv12_para',
            'walleq_show_iMac': 'obv12_para',
            'walleq_show_old': 'obv12_para',
            'opqbot_default': 'olivos_string',
            'opqbot_auto': 'old_string',
            'opqbot_port': 'old_string',
            'opqbot_port_old': 'old_string',
            'napcat': 'old_string',
            'napcat_hide': 'old_string',
            'napcat_show': 'old_string',
            'napcat_show_new': 'old_string',
            'napcat_show_new_9_9_19': 'old_string',
            'napcat_show_old': 'old_string',
            'napcat_default': 'old_string',
            'llonebot_default': 'old_string',
            'lagrange_default': 'old_string',
            'milky_default': 'milky_para_tx',
            'llonebot_milky': 'milky_para_tx',
            'lagrange_milky': 'milky_para_tx',
            'yogurt_milky': 'milky_para_tx'
        },
        'milky': {
            'default': 'milky_para_tx',
            'milky_default': 'milky_para_tx',
            'llonebot_milky': 'milky_para_tx',
            'lagrange_milky': 'milky_para_tx',
            'yogurt_milky': 'milky_para_tx',
            'yogurt_default': 'milky_para_tx',
            'llonebot_default': 'milky_para_tx',
            'lagrange_default': 'milky_para_tx'
        }
    },
    'qqGuild': {
        'qqGuild_link': {
            'default': 'olivos_para',
            'private': 'olivos_para',
            'public': 'olivos_para'
        },
        'qqGuildv2_link': {
            'default': 'olivos_para',
            'sandbox': 'olivos_para',
            'sandbox_intents': 'olivos_para',
            'private': 'olivos_para',
            'private_intents': 'olivos_para',
            'public': 'olivos_para',
            'public_guild_only': 'olivos_para',
            'public_intents': 'olivos_para'
        }
    },
    'telegram': {
        'telegram_poll': {
            'default': 'olivos_para'
        }
    },
    'fanbook': {
        'fanbook_poll': {
            'default': 'olivos_para',
            'private': 'olivos_para'
        }
    },
    'kaiheila': {
        'kaiheila_link': {
            'default': 'olivos_para',
            'card': 'olivos_para',
            'text': 'olivos_para'
        }
    },
    'xiaoheihe': {
        'xiaoheihe_link': {
            'default': 'old_string'
        }
    },
    'mhyVila': {
        'mhyVila_link': {
            'default': 'olivos_string',
            'public': 'olivos_string',
            'private': 'olivos_string',
            'sandbox': 'olivos_string'
        }
    },
    'discord': {
        'discord_link': {
            'default': 'olivos_para'
        }
    },
    'dodo': {
        'dodo_link': {
            'default': 'olivos_para',
            'v1': 'olivos_para',
            'v2': 'olivos_para'
        },
        'dodo_poll': {
            'default': 'olivos_para'
        },
        'dodobot_ea': {
            'default': 'olivos_para'
        }
    },
    'dingtalk': {
        'dingtalk_link': {
            'default': 'olivos_para'
        }
    },
    'fake': {
        'fake': {
            'default': 'olivos_para'
        }
    },
    'terminal': {
        'terminal_link': {
            'default': 'olivos_string',
            'postapi': 'olivos_string',
            'ff14': 'olivos_string'
        }
    },
    'hackChat': {
        'hackChat_link': {
            'default': 'olivos_string',
            'private': 'olivos_string'
        }
    },
    'biliLive': {
        'biliLive_link': {
            'default': 'olivos_string',
            'login': 'olivos_string'
        }
    }
}


class Message_templet(object):
    def __init__(self, mode_rx, data_raw):
        self.active = True
        self.mode_rx = mode_rx
        self.data = []
        self.data_raw = data_raw
        try:
            self.init_data()
        except Exception:
            self.active = False
            self.data = []

    def __str__(self):
        tmp_res = self.__dict__.copy()
        tmp_res_data = []
        for data_this in tmp_res['data']:
            tmp_res_data.append(data_this.__dict__)
        tmp_res['data'] = tmp_res_data
        return str(tmp_res)

    def append(self, para_append):
        self.data.append(para_append)

    def match_str(self, src_str, match_str_src):
        if len(src_str) >= len(match_str_src):
            if src_str[:len(match_str_src)] == match_str_src:
                return True
        return False

    def get_from_dict(self, src_dict, key_list, default_val=None):
        tmp_src_dict = src_dict
        for key_list_this in key_list:
            if not isinstance(tmp_src_dict, dict) or key_list_this not in tmp_src_dict:
                return default_val
            tmp_src_dict = tmp_src_dict[key_list_this]
        return tmp_src_dict

    def get(self, get_type):
        res = None
        if not self.active:
            res = str(self)
        elif get_type == 'olivos_para':
            res = self
        elif get_type == 'olivos_string':
            res = self._join_code_segments('OP')
        elif get_type == 'obv12_para':
            res = []
            for data_this in self.data:
                res.append(data_this.OBV12())
        elif get_type == 'old_string':
            res = self._join_code_segments('CQ')
        elif get_type == 'fanbook_string':
            res = ''.join(data_this.fanbook() for data_this in self.data)
        elif get_type == 'dodo_string':
            res = ''.join(data_this.dodo() for data_this in self.data)
        elif get_type in ['qqGuild_string', 'qqGuildv2_string']:
            res = self._join_code_segments('OP')
        elif get_type == 'kaiheila_string':
            res = ''.join(data_this.kaiheila() for data_this in self.data)
        elif get_type == 'xiaoheihe_string':
            res = ''.join(data_this.xiaoheihe() for data_this in self.data)
        elif get_type == 'milky_para_rx':
            res = []
            for data_this in self.data:
                res.append(data_this.MILKY_RX())
        elif get_type == 'milky_para_tx':
            res = []
            for data_this in self.data:
                res.append(data_this.MILKY_TX())
        else:
            res = str(self)
        return res

    def _join_code_segments(self, code_key):
        parts = []
        prefix = '[' + code_key + ':'
        for data_this in self.data:
            piece = data_this.OP() if code_key == 'OP' else data_this.CQ()
            # 防止相邻两个 PARA.text 拼接边界凑出未转义的 "[CQ:" 或 "[OP:" 注入代码段
            if (
                parts
                and type(data_this) is PARA.text
                and parts[-1][1] is True
            ):
                tail = parts[-1][0][-3:]
                if prefix in (tail + piece[:4]):
                    prev_text = parts[-1][0]
                    bracket_pos = prev_text.rfind('[')
                    if bracket_pos >= 0:
                        parts[-1] = (prev_text[:bracket_pos] + '&#91;' + prev_text[bracket_pos + 1:], True)
            parts.append((piece, type(data_this) is PARA.text))
        return ''.join(piece for piece, _ in parts)

    def init_data(self):
        if self.mode_rx == 'olivos_para':
            self.init_from_olivos_para()
        elif self.mode_rx == 'olivos_string':
            self.init_from_code_string('OP')
        elif self.mode_rx == 'obv12_para':
            self.init_from_obv12_para()
        elif self.mode_rx == 'old_string':
            self.init_from_code_string('CQ')
        elif self.mode_rx == 'fanbook_string':
            self.init_from_fanbook_code_string()
        elif self.mode_rx == 'dodo_string':
            self.init_from_angle_code_string()
        elif self.mode_rx == 'qqGuild_string':
            self.init_from_qq_guild_code_string()
        elif self.mode_rx == 'qqGuildv2_string':
            self.init_from_qq_guild_v2_code_string()
        elif self.mode_rx == 'kaiheila_string':
            self.init_from_kaiheila_code_string()
        elif self.mode_rx == 'discord_string':
            self.init_from_discord_code_string()
        elif self.mode_rx == 'xiaoheihe_string':
            self.init_from_xiaoheihe_string()
        elif self.mode_rx == 'milky_para_rx':
            self.init_from_milky_para_rx()
        elif self.mode_rx == 'milky_para_tx':
            self.init_from_milky_para_tx()

    def init_from_olivos_para(self):
        tmp_data = []
        if type(self.data_raw) is list:
            for data_raw_this in self.data_raw:
                if data_raw_this.__class__.__base__ == PARA_templet:
                    tmp_data.append(data_raw_this)
            self.data = tmp_data
        else:
            self.active = False

    def init_from_obv12_para(self):
        tmp_data = []
        if type(self.data_raw) is list:
            for data_raw_this in self.data_raw:
                if (
                    type(data_raw_this) is dict
                    and 'type' in data_raw_this
                    and 'data' in data_raw_this
                    and type(data_raw_this['data']) is dict
                ):
                    if (
                        'text' == data_raw_this['type']
                        and 'text' in data_raw_this['data']
                    ):
                        tmp_data.append(
                            PARA.text(data_raw_this['data']['text'])
                        )
                    elif (
                        'mention' == data_raw_this['type']
                        and 'user_id' in data_raw_this['data']
                    ):
                        tmp_data.append(
                            PARA.at(str(data_raw_this['data']['user_id']))
                        )
                    elif 'mention_all' == data_raw_this['type']:
                        tmp_data.append(
                            PARA.at('all')
                        )
                    elif (
                        'image' == data_raw_this['type']
                        and 'file_id' in data_raw_this['data']
                    ):
                        tmp_this = PARA.image(data_raw_this['data']['file_id'])
                        if 'url' in data_raw_this['data']:
                            tmp_this.data['url'] = data_raw_this['data']['url']
                        if (
                            'flush' in data_raw_this['data']
                            and True is data_raw_this['data']['flush']
                        ):
                            tmp_this.data['type'] = 'flush'
                        tmp_data.append(tmp_this)
                    elif (
                        'voice' == data_raw_this['type']
                        and 'file_id' in data_raw_this['data']
                    ):
                        tmp_this = PARA.record(data_raw_this['data']['file_id'])
                        tmp_data.append(tmp_this)
                    elif (
                        'audio' == data_raw_this['type']
                        and 'file_id' in data_raw_this['data']
                    ):
                        tmp_this = PARA.record(data_raw_this['data']['file_id'])
                        tmp_data.append(tmp_this)
                    elif (
                        'video' == data_raw_this['type']
                        and 'file_id' in data_raw_this['data']
                    ):
                        tmp_this = PARA.video(data_raw_this['data']['file_id'])
                        tmp_data.append(tmp_this)
                    elif (
                        'location' == data_raw_this['type']
                        and 'latitude' in data_raw_this['data']
                        and 'longitude' in data_raw_this['data']
                        and 'title' in data_raw_this['data']
                        and 'content' in data_raw_this['data']
                    ):
                        tmp_this = PARA.location(
                            lat=data_raw_this['data']['latitude'],
                            lon=data_raw_this['data']['longitude'],
                            title=data_raw_this['data']['title'],
                            content=data_raw_this['data']['content']
                        )
                        tmp_data.append(tmp_this)
                    elif (
                        'face' == data_raw_this['type']
                        and 'id' in data_raw_this['data']
                    ):
                        tmp_data.append(PARA.face(data_raw_this['data']['id']))
                    elif 'dice' == data_raw_this['type']:
                        tmp_data.append(PARA.dice())
                    elif 'rps' == data_raw_this['type']:
                        tmp_data.append(PARA.rps())
                    elif (
                        'reply' == data_raw_this['type']
                        and 'message_id' in data_raw_this['data']
                    ):
                        tmp_data.append(PARA.reply(str(data_raw_this['data']['message_id'])))
                    elif (
                        'json' == data_raw_this['type']
                        and 'data' in data_raw_this['data']
                    ):
                        tmp_data.append(PARA.json(data_raw_this['data']['data']))
                    elif (
                        'xml' == data_raw_this['type']
                        and 'data' in data_raw_this['data']
                    ):
                        tmp_data.append(PARA.xml(data_raw_this['data']['data']))
            self.data = tmp_data
        else:
            self.active = False

    def init_from_milky_para_rx(self):
        tmp_data = []
        if isinstance(self.data_raw, list):
            for data_raw_this in self.data_raw:
                if not (
                    isinstance(data_raw_this, dict)
                    and 'type' in data_raw_this
                    and isinstance(data_raw_this.get('data'), dict)
                ):
                    continue
                paraType = data_raw_this.get('type')
                paraData = data_raw_this.get('data') or {}
                try:
                    if paraType == 'text' and 'text' in paraData:
                        tmp_data.append(PARA.text(paraData.get('text', '')))
                    elif paraType == 'mention' and 'user_id' in paraData:
                        tmp_data.append(PARA.at(id=str(paraData.get('user_id')), name=paraData.get('name')))
                    elif paraType == 'mention_all':
                        tmp_data.append(PARA.at(id='all'))
                    elif paraType == 'face' and 'face_id' in paraData:
                        tmp_data.append(PARA.face(id=paraData.get('face_id')))
                    elif paraType == 'reply' and 'message_seq' in paraData:
                        tmp_data.append(PARA.reply(id=paraData.get('message_seq')))
                    elif paraType == 'image':
                        resource_id = paraData.get('resource_id')
                        temp_url = paraData.get('temp_url')
                        if resource_id is not None or temp_url is not None:
                            tmp_data.append(PARA.image(file=resource_id, url=temp_url))
                    elif paraType == 'record':
                        resource_id = paraData.get('resource_id')
                        temp_url = paraData.get('temp_url')
                        if resource_id is not None or temp_url is not None:
                            tmp_data.append(PARA.record(file=resource_id, url=temp_url))
                    elif paraType == 'video':
                        resource_id = paraData.get('resource_id')
                        temp_url = paraData.get('temp_url')
                        if resource_id is not None or temp_url is not None:
                            tmp_data.append(PARA.video(file=resource_id, url=temp_url))
                    elif paraType == 'file' and 'file_id' in paraData:
                        tmp_data.append(PARA.file(
                            file=paraData.get('file_id'),
                            name=paraData.get('file_name'),
                            size=paraData.get('file_size'),
                        ))
                    elif paraType == 'forward' and 'forward_id' in paraData:
                        tmp_data.append(PARA.forward(id=paraData.get('forward_id')))
                    elif paraType == 'light_app' and 'json_payload' in paraData:
                        tmp_data.append(PARA.json(
                            data=paraData.get('json_payload'),
                            resid=paraData.get('app_name'),
                        ))
                    elif paraType == 'xml' and 'xml_payload' in paraData:
                        tmp_data.append(PARA.xml(
                            data=paraData.get('xml_payload'),
                            resid=paraData.get('service_id'),
                        ))
                except Exception:
                    continue
            self.data = tmp_data
        else:
            self.active = False

    def init_from_milky_para_tx(self):
        tmp_data = []
        if isinstance(self.data_raw, list):
            for data_raw_this in self.data_raw:
                if not (
                    isinstance(data_raw_this, dict)
                    and 'type' in data_raw_this
                    and isinstance(data_raw_this.get('data'), dict)
                ):
                    continue
                paraType = data_raw_this.get('type')
                paraData = data_raw_this.get('data') or {}
                try:
                    if paraType == 'text' and 'text' in paraData:
                        tmp_data.append(PARA.text(paraData.get('text', '')))
                    elif paraType == 'mention' and 'user_id' in paraData:
                        tmp_data.append(PARA.at(id=str(paraData.get('user_id'))))
                    elif paraType == 'mention_all':
                        tmp_data.append(PARA.at(id='all'))
                    elif paraType == 'face' and 'face_id' in paraData:
                        tmp_data.append(PARA.face(id=paraData.get('face_id')))
                    elif paraType == 'reply' and 'message_seq' in paraData:
                        tmp_data.append(PARA.reply(id=paraData.get('message_seq')))
                    elif paraType == 'image' and 'uri' in paraData:
                        uri = paraData.get('uri')
                        sub_type = paraData.get('sub_type')
                        tmp_data.append(PARA.image(file=uri, url=uri, type=sub_type))
                    elif paraType == 'record' and 'uri' in paraData:
                        uri = paraData.get('uri')
                        tmp_data.append(PARA.record(file=uri, url=uri))
                    elif paraType == 'video' and 'uri' in paraData:
                        uri = paraData.get('uri')
                        tmp_data.append(PARA.video(file=uri, url=uri))
                    elif paraType == 'forward':
                        pass
                    elif paraType == 'light_app' and 'json_payload' in paraData:
                        tmp_data.append(PARA.json(
                            data=paraData.get('json_payload'),
                            resid=paraData.get('app_name'),
                        ))
                except Exception:
                    continue
            self.data = tmp_data
        else:
            self.active = False

    def init_from_code_string(self, code_key):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        prefix = '[' + code_key + ':'
        prefix_len = len(prefix)
        pos = 0
        raw_len = len(tmp_data_raw)
        while pos < raw_len:
            start = tmp_data_raw.find(prefix, pos)
            if start == -1:
                tmp_data.append(PARA.text(unescape_code_text(tmp_data_raw[pos:])))
                break
            if start > pos:
                tmp_data.append(PARA.text(unescape_code_text(tmp_data_raw[pos:start])))
            end = tmp_data_raw.find(']', start + prefix_len)
            if end == -1:
                tmp_data.append(PARA.text(unescape_code_text(tmp_data_raw[start:])))
                break
            tmp_data_raw_this_bak = tmp_data_raw[start:end + 1]
            inner = tmp_data_raw[start + prefix_len:end]
            parts = inner.split(',')
            tmp_data_type_key = parts[0]
            tmp_code_data_dict = {}
            for item in parts[1:]:
                if '=' in item:
                    k, v = item.split('=', 1)
                    tmp_code_data_dict[k] = unescape_code_param(v)
                else:
                    tmp_code_data_dict[item] = ''
            if tmp_data_type_key == 'face':
                tmp_para_this = PARA.face(
                    id=str(self.get_from_dict(tmp_code_data_dict, ['id']))
                )
            elif tmp_data_type_key == 'mface':
                tmp_para_this = PARA.mface(
                    emoji_package_id=self.get_from_dict(
                        tmp_code_data_dict, ['emoji_package_id'], None
                    ),
                    emoji_id=self.get_from_dict(
                        tmp_code_data_dict, ['emoji_id'], None
                    ),
                    key=self.get_from_dict(tmp_code_data_dict, ['key'], None),
                    summary=self.get_from_dict(
                        tmp_code_data_dict, ['summary'], None
                    ),
                    url=self.get_from_dict(tmp_code_data_dict, ['url'], None),
                    face_type=self.get_from_dict(
                        tmp_code_data_dict, ['face_type'], None
                    ),
                    face_id=self.get_from_dict(
                        tmp_code_data_dict, ['face_id'], None
                    ),
                    ext=self.get_from_dict(tmp_code_data_dict, ['ext'], None)
                )
            elif tmp_data_type_key == 'at':
                if code_key == 'CQ':
                    tmp_code_data_dict['id'] = str(self.get_from_dict(tmp_code_data_dict, ['qq'], -1))
                tmp_para_this = PARA.at(
                    id=str(self.get_from_dict(tmp_code_data_dict, ['id'], -1)),
                    name=self.get_from_dict(tmp_code_data_dict, ['name'], None)
                )
            elif tmp_data_type_key == 'reply':
                tmp_para_this = PARA.reply(
                    id=str(self.get_from_dict(tmp_code_data_dict, ['id'], 0))
                )
            elif tmp_data_type_key == 'image':
                tmp_para_this = PARA.image(
                    file=str(self.get_from_dict(tmp_code_data_dict, ['file'])),
                    type=self.get_from_dict(tmp_code_data_dict, ['type'], None),
                    url=self.get_from_dict(tmp_code_data_dict, ['url'], None),
                    width=self.get_from_dict(tmp_code_data_dict, ['width'], None),
                    height=self.get_from_dict(tmp_code_data_dict, ['height'], None)
                )
            elif tmp_data_type_key == 'record':
                tmp_para_this = PARA.record(
                    file=str(self.get_from_dict(tmp_code_data_dict, ['file'])),
                    url=str(self.get_from_dict(tmp_code_data_dict, ['url'], None))
                )
            elif tmp_data_type_key == 'video':
                tmp_para_this = PARA.video(
                    file=str(self.get_from_dict(tmp_code_data_dict, ['file'])),
                    url=str(self.get_from_dict(tmp_code_data_dict, ['url'], None))
                )
            elif tmp_data_type_key == 'file':
                tmp_para_this = PARA.file(
                    file=str(self.get_from_dict(tmp_code_data_dict, ['file'])),
                    path=self.get_from_dict(tmp_code_data_dict, ['path'], None),
                    url=str(self.get_from_dict(tmp_code_data_dict, ['url'], None)),
                    name=self.get_from_dict(tmp_code_data_dict, ['name'], None),
                    size=self.get_from_dict(tmp_code_data_dict, ['size'], None)
                )
            elif tmp_data_type_key == 'rps':
                tmp_para_this = PARA.rps()
            elif tmp_data_type_key == 'dice':
                tmp_para_this = PARA.dice()
            elif tmp_data_type_key == 'shake':
                tmp_para_this = PARA.shake()
            elif tmp_data_type_key == 'poke':
                tmp_para_this = PARA.poke(
                    id=str(self.get_from_dict(tmp_code_data_dict, ['id'], -1))
                )
            elif tmp_data_type_key == 'anonymous':
                tmp_para_this = PARA.anonymous()
            elif tmp_data_type_key == 'share':
                tmp_para_this = PARA.share(
                    url=str(self.get_from_dict(tmp_code_data_dict, ['url'], '')),
                    title=str(self.get_from_dict(tmp_code_data_dict, ['title'], '')),
                    content=str(self.get_from_dict(tmp_code_data_dict, ['content'], '')),
                    image=str(self.get_from_dict(tmp_code_data_dict, ['image'], ''))
                )
            elif tmp_data_type_key == 'location':
                tmp_para_this = PARA.location(
                    lat=str(self.get_from_dict(tmp_code_data_dict, ['lat'], '')),
                    lon=str(self.get_from_dict(tmp_code_data_dict, ['lon'], '')),
                    title=str(self.get_from_dict(tmp_code_data_dict, ['title'], '')),
                    content=str(self.get_from_dict(tmp_code_data_dict, ['content'], ''))
                )
            elif tmp_data_type_key == 'music':
                tmp_para_this = PARA.music(
                    type=self.get_from_dict(tmp_code_data_dict, ['type'], ''),
                    id=self.get_from_dict(tmp_code_data_dict, ['id'], None),
                    url=self.get_from_dict(tmp_code_data_dict, ['url'], None),
                    audio=self.get_from_dict(tmp_code_data_dict, ['audio'], None),
                    title=self.get_from_dict(tmp_code_data_dict, ['title'], None),
                    content=self.get_from_dict(tmp_code_data_dict, ['content'], None),
                    image=self.get_from_dict(tmp_code_data_dict, ['image'], None)
                )
            elif tmp_data_type_key == 'forward':
                tmp_para_this = PARA.forward(
                    id=str(self.get_from_dict(tmp_code_data_dict, ['id'], 'NULLHASH'))
                )
            elif tmp_data_type_key == 'xml':
                tmp_para_this = PARA.xml(
                    data=str(self.get_from_dict(tmp_code_data_dict, ['data'], ''))
                )
            elif tmp_data_type_key == 'json':
                tmp_para_this = PARA.json(
                    data=str(self.get_from_dict(tmp_code_data_dict, ['data'], ''))
                )
            else:
                tmp_para_this = PARA.text(unescape_code_text(tmp_data_raw_this_bak))
            tmp_data.append(tmp_para_this)
            pos = end + 1
        self.data = tmp_data

    def init_from_fanbook_code_string(self):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        pos = 0
        raw_len = len(tmp_data_raw)
        while pos < raw_len:
            start = tmp_data_raw.find('${', pos)
            if start == -1:
                tmp_data.append(PARA.text(tmp_data_raw[pos:]))
                break
            if start > pos:
                tmp_data.append(PARA.text(tmp_data_raw[pos:start]))
            end = tmp_data_raw.find('}', start + 2)
            if end == -1:
                tmp_data.append(PARA.text(tmp_data_raw[start:]))
                break
            token = tmp_data_raw[start:end + 1]
            inner = tmp_data_raw[start + 2:end]
            parts_bang = inner.split('!')
            parts_amp = inner.split('&')
            if parts_bang[0] == '@' and len(parts_bang) > 1:
                tmp_data.append(PARA.at(id=str(parts_bang[1])))
            elif parts_amp[0] == '@' and len(parts_amp) > 1:
                tmp_data.append(PARA.at(id='all'))
            else:
                tmp_data.append(PARA.text(token))
            pos = end + 1
        self.data = tmp_data

    def init_from_angle_code_string(self):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        pos = 0
        raw_len = len(tmp_data_raw)
        while pos < raw_len:
            start = tmp_data_raw.find('<', pos)
            if start == -1:
                tmp_data.append(PARA.text(tmp_data_raw[pos:]))
                break
            if start > pos:
                tmp_data.append(PARA.text(tmp_data_raw[pos:start]))
            end = tmp_data_raw.find('>', start + 1)
            if end == -1:
                tmp_data.append(PARA.text(tmp_data_raw[start:]))
                break
            token = tmp_data_raw[start:end + 1]
            inner = tmp_data_raw[start + 1:end]
            parts_bang = inner.split('!')
            parts_amp = inner.split('&')
            if parts_bang[0] == '@' and len(parts_bang) > 1:
                tmp_data.append(PARA.at(id=str(parts_bang[1])))
            elif parts_amp[0] == '@' and len(parts_amp) > 1:
                tmp_data.append(PARA.at(id='all'))
            else:
                tmp_data.append(PARA.text(token))
            pos = end + 1
        self.data = tmp_data

    def init_from_qq_guild_code_string(self):
        self.init_from_qq_code_string()

    def init_from_qq_guild_v2_code_string(self):
        # QQ 群/C2C:文档口径为 <qqbot-at-user id="..." /> 与 <qqbot-at-everyone />,
        # 纯文本 @everyone 是频道旧协议,群聊里按普通文本保留。
        self.init_from_qq_code_string(flag_qq_chat=True)

    def init_from_qq_code_string(self, flag_qq_chat=False):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        last_index = 0
        # id 属性兼容有/无引号、有/无自闭合斜杠;引号内允许为空(平台降级时会下发空 id)。
        at_tag_pattern = re.compile(
            r'<qqbot-at-user\s+id=(?:(?P<quote>["\'])(?P<qq_user>[^"\']*)(?P=quote)'
            r'|(?P<qq_user_bare>[^\s"\'<>/]+))\s*/?>'
            r'|<qqbot-at-everyone\s*/?>'
            r'|<@!?(?P<guild_user>[^<>&]+)>|@everyone(?!\w)'
        )
        for match in at_tag_pattern.finditer(tmp_data_raw):
            if match.start() > last_index:
                tmp_data.append(PARA.text(tmp_data_raw[last_index:match.start()]))
            matched_text = match.group(0)
            user_id = match.group('qq_user')
            if user_id is None:
                user_id = match.group('qq_user_bare')
            if user_id is None:
                user_id = match.group('guild_user')
            if user_id is not None and str(user_id) != '':
                tmp_data.append(PARA.at(id=str(user_id)))
            elif matched_text.startswith('<qqbot-at-user'):
                # id 为空的降级 at:先占位,由适配层用事件 mentions 回填真实 openid,
                # 回填不了时会被适配层清理,避免误当作 at 全体。
                tmp_data.append(PARA.at(id=''))
            elif flag_qq_chat and matched_text.startswith('@everyone'):
                # QQ 群/C2C 无 @全体成员语义,纯文本 @everyone 原样保留为文本。
                tmp_data.append(PARA.text(matched_text))
            else:
                tmp_data.append(PARA.at(id='all'))
            last_index = match.end()
        if last_index < len(tmp_data_raw):
            tmp_data.append(PARA.text(tmp_data_raw[last_index:]))
        self.data = tmp_data

    def init_from_kaiheila_code_string(self):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        last = 0
        for match in _KAIHEILA_MET_RE.finditer(tmp_data_raw):
            if match.start() > last:
                tmp_data.append(PARA.text(_KAIHEILA_ESC_RE.sub(r'\1', tmp_data_raw[last:match.start()])))
            tmp_data.append(PARA.at(id=str(match.group(1))))
            last = match.end()
        if last < len(tmp_data_raw):
            tmp_data.append(PARA.text(_KAIHEILA_ESC_RE.sub(r'\1', tmp_data_raw[last:])))
        self.data = tmp_data

    def init_from_discord_code_string(self):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        last = 0
        for match in _DISCORD_AT_RE.finditer(tmp_data_raw):
            if match.start() > last:
                tmp_data.append(PARA.text(tmp_data_raw[last:match.start()]))
            tmp_data.append(PARA.at(id=str(match.group(1))))
            last = match.end()
        if last < len(tmp_data_raw):
            tmp_data.append(PARA.text(tmp_data_raw[last:]))
        self.data = tmp_data

    def init_from_xiaoheihe_string(self):
        tmp_data_raw = str(self.data_raw)
        tmp_data = []
        last = 0
        for match in _XIAOHEIHE_AT_RE.finditer(tmp_data_raw):
            if match.start() > last:
                tmp_data.append(PARA.text(tmp_data_raw[last:match.start()]))
            tmp_data.append(PARA.at(id=str(match.group(1))))
            last = match.end()
        if last < len(tmp_data_raw):
            tmp_data.append(PARA.text(tmp_data_raw[last:]))
        self.data = tmp_data


class PARA_templet(object):
    def __init__(self, type=None, data=None):
        self.type = type
        self.data = data

    def CQ(self):
        return self.get_string_by_key('CQ')

    def OP(self):
        return self.get_string_by_key('OP')

    def OBV12(self):
        paraType = None
        paraData = {}
        try:
            if type(self) is PARA.text:
                paraType = 'text'
                paraData['text'] = str(self.data['text'])
            elif (
                type(self) is PARA.at
                and self.data['id'] == 'all'
            ):
                paraType = 'mention_all'
            elif type(self) is PARA.at:
                paraType = 'mention'
                paraData['user_id'] = str(self.data['id'])
            elif type(self) is PARA.image:
                paraType = 'image'
                paraData['file_id'] = self.data['file']
                paraData['url'] = self.data['url']
                paraData['flush'] = True if self.data['type'] == 'flush' else False
            elif type(self) is PARA.record:
                paraType = 'voice'
                paraData['file_id'] = self.data['file']
            elif type(self) is PARA.video:
                paraType = 'video'
                paraData['file_id'] = self.data['file']
            elif type(self) is PARA.location:
                paraType = 'location'
                paraData['latitude'] = self.data['lat']
                paraData['longitude'] = self.data['lon']
                paraData['title'] = self.data['title']
                paraData['content'] = self.data['content']
            elif type(self) is PARA.face:
                paraType = 'face'
                paraData['id'] = self.data['id']
            elif type(self) is PARA.dice:
                paraType = 'dice'
            elif type(self) is PARA.rps:
                paraType = 'rps'
            elif type(self) is PARA.reply:
                paraType = 'reply'
                paraData['message_id'] = self.data['id']
            elif type(self) is PARA.json:
                paraType = 'json'
                paraData['data'] = self.data['data']
            elif type(self) is PARA.xml:
                paraType = 'xml'
                paraData['data'] = self.data['data']
        except Exception:
            traceback.print_exc()
            paraType = None
        if paraType is None:
            paraType = 'text'
            paraData = {'text': ''}
        res = {
            'type': paraType,
            'data': paraData
        }
        return res

    def MILKY_RX(self):
        paraType: str = None
        paraData: dict = {}
        try:
            if type(self) is PARA.text:
                paraType = 'text'
                paraData['text'] = str(self.data['text'])
            elif type(self) is PARA.at:
                if self.data['id'] == 'all':
                    paraType = 'mention_all'
                else:
                    paraType = 'mention'
                    paraData['user_id'] = int(self.data['id'])
                    paraData['name'] = str(self.data['name'])
            elif type(self) is PARA.face:
                paraType = 'face'
                paraData['face_id'] = self.data['id']
                paraData['is_large'] = False
            elif type(self) is PARA.reply:
                paraType = 'reply'
                reply_parts = str(self.data['id']).split('|')
                if len(reply_parts) == 3:
                    paraData['message_seq'] = int(reply_parts[2])
                    paraData['sender_id'] = int(reply_parts[1])
                    paraData['time'] = int(time.time())
                else:
                    paraData['message_seq'] = int(reply_parts[0])
            elif type(self) is PARA.image:
                paraType = 'image'
                paraData['resource_id'] = self.data['file']
                paraData['temp_url'] = self.data['url']
                paraData['sub_type'] = 'normal'
            elif type(self) is PARA.record:
                paraType = 'record'
                paraData['resource_id'] = self.data['file']
                paraData['temp_url'] = self.data['url']
            elif type(self) is PARA.video:
                paraType = 'video'
                paraData['resource_id'] = self.data['file']
                paraData['temp_url'] = self.data['url']
            elif type(self) is PARA.forward:
                paraType = 'forward'
                paraData['forward_id'] = str(self.data['id'])
            elif type(self) is PARA.json:
                paraType = 'light_app'
                paraData['app_name'] = self.data['resid']
                paraData['json_payload'] = self.data['data']
            elif type(self) is PARA.xml:
                paraType = 'xml'
                paraData['service_id'] = int(self.data['resid'])
                paraData['xml_payload'] = self.data['data']
        except Exception:
            traceback.print_exc()
            paraType = None
        if paraType is None:
            paraType = 'text'
            paraData = {'text': ''}
        res = {
            'type': paraType,
            'data': paraData
        }
        return res

    def MILKY_TX(self):
        paraType: str = None
        paraData: dict = {}
        try:
            if type(self) is PARA.text:
                paraType = 'text'
                paraData['text'] = str(self.data['text'])
            elif type(self) is PARA.at:
                if self.data['id'] == 'all':
                    paraType = 'mention_all'
                else:
                    paraType = 'mention'
                    paraData['user_id'] = int(self.data['id'])
            elif type(self) is PARA.face:
                paraType = 'face'
                paraData['face_id'] = str(self.data['id'])
                paraData['is_large'] = False
            elif type(self) is PARA.reply:
                paraType = 'reply'
                reply_parts = str(self.data['id']).split('|')
                paraData['message_seq'] = int(reply_parts[2] if len(reply_parts) == 3 else reply_parts[0])
            elif type(self) is PARA.image:
                paraType = 'image'
                paraData['uri'] = self.data['file']
                if self.data['url'] is not None:
                    paraData['uri'] = self.data['url']
                paraData['sub_type'] = 'normal'
            elif type(self) is PARA.record:
                paraType = 'record'
                paraData['uri'] = self.data['file']
                if self.data['url'] is not None:
                    if self.data['url'] != 'None':
                        paraData['uri'] = self.data['url']
            elif type(self) is PARA.video:
                paraType = 'video'
                paraData['uri'] = self.data['file']
                if self.data['url'] is not None:
                    if self.data['url'] != 'None':
                        paraData['uri'] = self.data['url']
            elif type(self) is PARA.forward:
                paraType = 'forward'
                paraData['messages'] = []
            elif type(self) is PARA.json:
                paraType = 'light_app'
                paraData['json_payload'] = self.data['data']
        except Exception:
            traceback.print_exc()
            paraType = None
        if paraType is None:
            paraType = 'text'
            paraData = {'text': ''}
        res = {
            'type': paraType,
            'data': paraData
        }
        return res

    def kaiheila(self):
        if type(self) is PARA.at:
            if isinstance(self.data, dict) and self.data.get('id') is not None:
                return '${@#%s}' % str(self.data['id'])
            return ''
        elif type(self) is PARA.text:
            if isinstance(self.data, dict) and self.data.get('text') is not None:
                return str(self.data['text'])
            return ''
        return ''

    def fanbook(self):
        if type(self) is PARA.at:
            if isinstance(self.data, dict) and self.data.get('id') is not None:
                return '${@!%s}' % str(self.data['id'])
            return ''
        elif type(self) is PARA.text:
            if isinstance(self.data, dict) and self.data.get('text') is not None:
                return str(self.data['text'])
            return ''
        return ''

    def dodo(self):
        if type(self) is PARA.at:
            if isinstance(self.data, dict) and self.data.get('id') is not None:
                return '<@!%s>' % str(self.data['id'])
            return ''
        elif type(self) is PARA.text:
            if isinstance(self.data, dict) and self.data.get('text') is not None:
                return str(self.data['text'])
            return ''
        return ''

    def xiaoheihe(self):
        if type(self) is PARA.at:
            if isinstance(self.data, dict) and self.data.get('id') is not None:
                return f"@{{id:{self.data['id']}}}"
            return ''
        elif type(self) is PARA.text:
            if isinstance(self.data, dict) and self.data.get('text') is not None:
                return str(self.data['text'])
            return ''
        return ''

    def get_string_by_key(self, code_key):
        code_tmp = '[' + code_key + ':' + self.type
        if self.data is not None:
            for key_this in self.data:
                if self.data[key_this] is not None:
                    code_tmp += ',' + key_this + '=' + escape_code_param(self.data[key_this])
        code_tmp += ']'
        return code_tmp

    def PARA(self):
        PARA_tmp = self.cut()
        if self.data is None:
            PARA_tmp.data = dict()
        return json.dumps(obj=PARA_tmp.__dict__)

    def copy(self):
        tmp_data = self.data.copy() if self.data is not None else None
        copy_tmp = self.__class__.__new__(self.__class__)
        copy_tmp.type = self.type
        copy_tmp.data = tmp_data
        return copy_tmp

    def cut(self):
        copy_tmp = self.copy()
        if copy_tmp.data is not None:
            for key_this in self.data:
                if copy_tmp.data[key_this] is None:
                    del copy_tmp.data[key_this]
                else:
                    copy_tmp.data[key_this] = str(copy_tmp.data[key_this])
        return copy_tmp

    def __str__(self):
        return str(self.__dict__)


class PARA(object):
    class text(PARA_templet):
        def __init__(self, text=''):
            PARA_templet.__init__(self, 'text', self.data_T(text))

        class data_T(dict):
            def __init__(self, text=''):
                self['text'] = text

        def get_string_by_key(self, code_key):
            if self.data is not None:
                raw_text = self.data['text'] if type(self.data['text']) is str else str(self.data['text'])
                if code_key in ('CQ', 'OP'):
                    return escape_code_text(raw_text, code_key)
                return raw_text
            else:
                return ''

    class face(PARA_templet):
        def __init__(self, id):
            PARA_templet.__init__(self, 'face', self.data_T(id))

        class data_T(dict):
            def __init__(self, id):
                self['id'] = id

    class mface(PARA_templet):
        def __init__(
            self,
            emoji_package_id=None,
            emoji_id=None,
            key=None,
            summary=None,
            url=None,
            face_type=None,
            face_id=None,
            ext=None
        ):
            PARA_templet.__init__(
                self,
                'mface',
                self.data_T(
                    emoji_package_id,
                    emoji_id,
                    key,
                    summary,
                    url,
                    face_type,
                    face_id,
                    ext
                )
            )

        class data_T(dict):
            def __init__(
                self,
                emoji_package_id,
                emoji_id,
                key,
                summary,
                url,
                face_type,
                face_id,
                ext
            ):
                self['emoji_package_id'] = emoji_package_id
                self['emoji_id'] = emoji_id
                self['key'] = key
                self['summary'] = summary
                self['url'] = url
                self['face_type'] = face_type
                self['face_id'] = face_id
                self['ext'] = ext

    class image(PARA_templet):
        def __init__(self, file, type=None, url=None, cache=None, proxy=None, timeout=None, width=None, height=None):
            PARA_templet.__init__(self, 'image', self.data_T(file, type, url, cache, proxy, timeout, width, height))

        class data_T(dict):
            def __init__(self, file, type, url, cache, proxy, timeout, width=None, height=None):
                self['file'] = file
                self['type'] = type
                self['url'] = url
                self['cache'] = cache
                self['proxy'] = proxy
                self['timeout'] = timeout
                self['width'] = width
                self['height'] = height

        def get_string_by_key(self, code_key):
            code_tmp = '[' + code_key + ':' + self.type
            if self.data is not None:
                for key_this in self.data:
                    if self.data[key_this] is not None:
                        if code_key == 'CQ' and key_this == 'file':
                            code_tmp += ',' + key_this + '='
                            if self.data['url'] is not None:
                                code_tmp += escape_code_param(self.data['url'])
                            else:
                                code_tmp += escape_code_param(self.data[key_this])
                        elif code_key == 'CQ' and key_this == 'url':
                            pass
                        else:
                            code_tmp += ',' + key_this + '=' + escape_code_param(self.data[key_this])
            code_tmp += ']'
            return code_tmp

    class record(PARA_templet):
        def __init__(self, file, magic=None, url=None, cache=None, proxy=None, timeout=None):
            PARA_templet.__init__(self, 'record', self.data_T(file, magic, url, cache, proxy, timeout))

        class data_T(dict):
            def __init__(self, file, magic, url, cache, proxy, timeout):
                self['file'] = file
                self['magic'] = magic
                self['url'] = url
                self['cache'] = cache
                self['proxy'] = proxy
                self['timeout'] = timeout

    class video(PARA_templet):
        def __init__(self, file, url=None, cache=None, proxy=None, timeout=None):
            PARA_templet.__init__(self, 'video', self.data_T(file, url, cache, proxy, timeout))

        class data_T(dict):
            def __init__(self, file, url, cache, proxy, timeout):
                self['file'] = file
                self['url'] = url
                self['cache'] = cache
                self['proxy'] = proxy
                self['timeout'] = timeout

    class file(PARA_templet):
        def __init__(self, file, path=None, url=None, name=None, size=None):
            PARA_templet.__init__(self, 'file', self.data_T(file, path, url, name, size))

        class data_T(dict):
            def __init__(self, file, path=None, url=None, name=None, size=None):
                self['file'] = file
                self['path'] = path
                self['url'] = url
                self['name'] = name
                self['size'] = size

    class at(PARA_templet):
        def __init__(self, id, name=None):
            PARA_templet.__init__(self, 'at', self.data_T(id, name))

        class data_T(dict):
            def __init__(self, id, name=None):
                self['id'] = id
                self['name'] = name if (name is not None and name != '') else None

        def get_string_by_key(self, code_key):
            code_tmp = '[' + code_key + ':' + self.type
            if self.data is not None:
                for key_this in self.data:
                    if self.data[key_this] is not None:
                        if code_key == 'CQ' and key_this == 'id':
                            code_tmp += ',qq=' + escape_code_param(self.data[key_this])
                        elif code_key == 'CQ' and key_this == 'name':
                            code_tmp += ',name=' + escape_code_param(self.data[key_this])
                        else:
                            code_tmp += ',' + key_this + '=' + escape_code_param(self.data[key_this])
            code_tmp += ']'
            return code_tmp

    class rps(PARA_templet):
        def __init__(self):
            PARA_templet.__init__(self, 'rps', None)

    class dice(PARA_templet):
        def __init__(self):
            PARA_templet.__init__(self, 'dice', None)

    class shake(PARA_templet):
        def __init__(self):
            PARA_templet.__init__(self, 'shake', None)

    class poke(PARA_templet):
        def __init__(self, id, type=None, name=None):
            PARA_templet.__init__(self, 'poke', self.data_T(type, id, name))

        class data_T(dict):
            def __init__(self, type, id, name):
                self['type'] = type
                self['id'] = id
                self['name'] = name

    class anonymous(PARA_templet):
        def __init__(self):
            PARA_templet.__init__(self, 'anonymous', None)

    class share(PARA_templet):
        def __init__(self, url, title, content=None, image=None):
            PARA_templet.__init__(self, 'share', self.data_T(url, title, content, image))

        class data_T(dict):
            def __init__(self, url, title, content, image):
                self['url'] = url
                self['title'] = title
                self['content'] = content
                self['image'] = image

    class contact(PARA_templet):
        def __init__(self, type, id):
            PARA_templet.__init__(self, 'contact', self.data_T(type, id))

        class data_T(dict):
            def __init__(self, type, id):
                self['type'] = type
                self['id'] = id

    class location(PARA_templet):
        def __init__(self, lat, lon, title=None, content=None):
            PARA_templet.__init__(self, 'location', self.data_T(lat, lon, title, content))

        class data_T(dict):
            def __init__(self, lat, lon, title, content):
                self['lat'] = lat
                self['lon'] = lon
                self['title'] = title
                self['content'] = content

    class music(PARA_templet):
        def __init__(self, type, id=None, url=None, audio=None, title=None, content=None, image=None):
            PARA_templet.__init__(self, 'music', self.data_T(type, id, url, audio, title, content, image))

        class data_T(dict):
            def __init__(self, type, id, url, audio, title, content, image):
                self['type'] = type
                self['id'] = id
                self['url'] = url
                self['audio'] = audio
                self['title'] = title
                self['content'] = content
                self['image'] = image

    class reply(PARA_templet):
        def __init__(self, id):
            PARA_templet.__init__(self, 'reply', self.data_T(id))

        class data_T(dict):
            def __init__(self, id):
                self['id'] = id

    class forward(PARA_templet):
        def __init__(self, id):
            PARA_templet.__init__(self, 'forward', self.data_T(id))

        class data_T(dict):
            def __init__(self, id):
                self['id'] = id

    class node(PARA_templet):
        def __init__(self, id=None, user_id=None, nickname=None, content=None):
            PARA_templet.__init__(self, 'node', self.data_T(id, user_id, nickname, content))

        class data_T(dict):
            def __init__(self, id, user_id, nickname, content):
                self['id'] = id
                self['user_id'] = user_id
                self['nickname'] = nickname
                self['content'] = content

    class xml(PARA_templet):
        def __init__(self, data, resid=None):
            PARA_templet.__init__(self, 'xml', self.data_T(data, resid))

        class data_T(dict):
            def __init__(self, data, resid):
                self['data'] = data
                self['resid'] = resid

    class json(PARA_templet):
        def __init__(self, data, resid=None):
            PARA_templet.__init__(self, 'json', self.data_T(data, resid))

        class data_T(dict):
            def __init__(self, data, resid):
                self['data'] = data
                self['resid'] = resid
