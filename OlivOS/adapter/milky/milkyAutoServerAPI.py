r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/milkyAutoServerAPI.py
@Author    :   RemiliaCat
@Contact   :   RemiliaNero@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
'''

import OlivOS

import queue
import asyncio
import aiohttp
import ipaddress
import threading
import traceback
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit


modelName = 'milkyAutoServerAPI'

gCheckList = [
    'milky_default',
    'llonebot_milky',
    'lagrange_milky',
    'yogurt_milky'
]


def _format_host_for_url(host: str) -> str:
    host_str = str(host or '').strip()
    if host_str and not (host_str.startswith('[') and host_str.endswith(']')):
        try:
            ip_obj = ipaddress.ip_address(host_str)
            if ip_obj.version == 6:
                return f"[{host_str}]"
        except ValueError:
            pass
    return host_str


def _build_action_url(http_url: str, action: str) -> str:
    """将 /{action} 正确拼接在 URL path 末尾，保持 query 参数（如 access_token）位于末尾。"""
    parsed = urlsplit(str(http_url))
    base_path = parsed.path.rstrip('/')
    action_part = str(action).lstrip('/')
    new_path = f"{base_path}/{action_part}"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, parsed.fragment))


@dataclass
class ServerConf:
    """服务器配置类

    Attributes:
        ws_url (str): WS连接URL
        post_url (str): POST上报地址
        host (str): 主机
        port (int): 端口
        token (str): TOKEN
    """
    ws_url: str
    http_url: str
    host: str
    port: int
    token: str

    @classmethod
    def init_conf_from_post_info(cls, post_info: OlivOS.API.bot_info_T.post_info_T):
        """从bot_info.post_info中提取配置信息

        Args:
            post_info (OlivOS.API.bot_info_T.post_info_T): 通信相关的信息结构体
        """
        host = post_info.host
        url_host = _format_host_for_url(host)
        port = post_info.port
        if port is None:
            ws_url = f"ws://{url_host}:55001/event"
            http_url = f"http://{url_host}:55001/api"
        else:
            ws_url = f"ws://{url_host}:{port}/event"
            http_url = f"http://{url_host}:{port}/api"
        token = OlivOS.webTool.normalize_access_token(post_info.access_token)
        ws_url = OlivOS.webTool.append_access_token_query(ws_url, token)
        http_url = OlivOS.webTool.append_access_token_query(http_url, token)
        return cls(ws_url=ws_url, http_url=http_url, host=host, port=port, token=token)


@dataclass
class ExtraConf:
    """额外配置项

    Attributes:
        retry_interval (float): 重试间隔
        queue_timeout (float): 队列超时时长
        max_tx_worker (int): 最多tx并发协程数
    """
    retry_interval: float = 4
    queue_timeout: float = 0.5
    max_http_worker: int = 16

    @classmethod
    def init_extra_conf_from_extends(cls, extends: dict):
        """从bot_info.extends中提取配置信息

        Args:
            extends (dict): 额外配置项，来自OlivOS.API.bot_info_T.extends
        """
        return cls(
            retry_interval=extends.get('retry_interval', 4),
            queue_timeout=extends.get('queue_timeout', 0.5),
            max_http_worker=extends.get('max_http_worker', 16)
        )


class server(OlivOS.API.Proc_templet):
    """Milky 自动连接 服务器

    实现 Milky 协议中的 POST请求上报 + WS事件推送 混合通信

    Attributes:
        Proc_name (str): 服务器线程名称
        Proc_name_short (str): 将标识Hash进行简化的服务器线程名称
        scan_interval (float): 抓奸间隔
        dead_interval (float): 枪毙间隔
        rx_queue (multiprocessing.Queue): 接收队列，从插件托盘接收控制请求
        tx_queue (multiprocessing.Queue): 发送队列，向OlivOS发送SDK事件包
        logger_proc (OlivOS.API.Proc_templet): 日志记录器
        debug_mode (bool): 是否开启调试模式
        bot_info (OlivOS.API.bot_info_T): 机器人信息
        session (aiohttp.ClientSession): 单次会话对象
        running_event (threading.Event): 事件锁
        conf (ServerConf): 服务器配置
        extra_conf (ExtraConf): 额外配置
    """

    def __init__(
        self,
        Proc_name: str,
        scan_interval: float = 0.001,
        dead_interval: float = 1,
        rx_queue=None,
        tx_queue=None,
        logger_proc: OlivOS.API.Proc_templet = None,
        bot_info: OlivOS.API.bot_info_T = None,
        debug_mode: bool = False,
    ) -> None:
        OlivOS.API.Proc_templet.__init__(
            self,
            Proc_name=Proc_name,
            Proc_type='milky_auto',
            scan_interval=scan_interval,
            dead_interval=dead_interval,
            rx_queue=rx_queue,
            tx_queue=tx_queue,
            logger_proc=logger_proc
        )
        self.bot_info: OlivOS.API.bot_info_T = bot_info
        self.conf: ServerConf = ServerConf.init_conf_from_post_info(self.bot_info.post_info)
        self.extra_conf: ExtraConf = ExtraConf.init_extra_conf_from_extends(self.bot_info.extends)
        self.session: aiohttp.ClientSession = None
        self.running_event = threading.Event()
        self.running_event.set()
        self._loop = None
        self._main_task = None
        self.debug_mode = debug_mode
        self.Proc_name_short = f"OlivOS_milky_auto={self.bot_info.hash[:6]}"
        # 供 WebUI 判断事件推送连接是否在线。
        self.Proc_data['extend_data'] = {'ws_obj': None}

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            self._main_task = loop.create_task(self.run())
            loop.run_until_complete(self._main_task)
        except asyncio.CancelledError:
            pass
        finally:
            self._main_task = None
            self._loop = None
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            loop.close()

    def on_terminate(self) -> None:
        """优雅停止事件循环与活跃 WS/HTTP 会话。"""
        self.running_event.clear()
        loop = self._loop
        if loop is not None and not loop.is_closed():
            def _cancel():
                ws_obj = self.Proc_data.get('extend_data', {}).get('ws_obj')
                if ws_obj is not None:
                    asyncio.ensure_future(ws_obj.close())
                if self._main_task is not None and not self._main_task.done():
                    self._main_task.cancel()
            try:
                loop.call_soon_threadsafe(_cancel)
            except RuntimeError:
                pass

    def start(self) -> OlivOS.API.StoppableThread:
        proc_this = OlivOS.API.StoppableThread(
            target=self._run_loop,
            name=self.Proc_name
        )
        proc_this.root = self
        proc_this.daemon = self.deamon
        proc_this.start()
        return proc_this

    def start_unity(self, mode='threading') -> OlivOS.API.StoppableThread:
        """由于协程设计机制，强制以线程方式运行事件循环"""
        return self.start()

    async def run(self) -> None:
        """主运行循环"""
        timeout = aiohttp.ClientTimeout(total=30)
        headers = {'Content-Type': 'application/json'}
        headers.update(OlivOS.webTool.access_token_headers(self.conf.token))
        while self.running_event.is_set():
            try:
                async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
                    self.session = session
                    await self.__session_lifecycle()
            except asyncio.CancelledError:
                raise
            except aiohttp.ClientError:
                self.on_retry()
                if self.running_event.is_set():
                    await asyncio.sleep(self.extra_conf.retry_interval)
            except Exception as e:
                self.on_error(e)
                if self.running_event.is_set():
                    await asyncio.sleep(self.extra_conf.retry_interval)
            finally:
                self.session = None

    async def rx(self) -> None:
        """WS接收逻辑"""
        while self.running_event.is_set():
            is_open = False
            should_retry = True
            try:
                async with self.session.ws_connect(
                    self.conf.ws_url,
                    heartbeat=self.extra_conf.retry_interval
                ) as ws_conn:
                    self.on_open()
                    is_open = True
                    self.Proc_data['extend_data']['ws_obj'] = ws_conn
                    async for msg in ws_conn:
                        if not self.running_event.is_set():
                            break
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        try:
                            raw = msg.json()
                        except Exception:
                            continue
                        self.__tx_send(raw)
            except asyncio.CancelledError:
                should_retry = False
                if is_open:
                    self.on_close()
                raise
            except aiohttp.ClientConnectionError:
                if is_open:
                    self.on_lost()
                    self.on_close()
            except Exception:
                if is_open:
                    self.on_lost()
                    self.on_close()
                self.on_error(Exception(traceback.format_exc()))
            finally:
                self.Proc_data['extend_data']['ws_obj'] = None
                if should_retry and self.running_event.is_set():
                    await asyncio.sleep(self.extra_conf.retry_interval)

    async def _post_action(self, api_data: dict, sem: asyncio.Semaphore) -> None:
        tmp_url = _build_action_url(self.conf.http_url, api_data['action'])
        payload = api_data['params']
        post_id = api_data['post_id']
        async with sem:
            try:
                async with self.session.post(tmp_url, json=payload) as response:
                    raw = await response.json()
                    raw['post_id'] = post_id
            except asyncio.CancelledError:
                raise
            except Exception as e:
                raw = fake_response('failed', -1, str(e))
                raw['post_id'] = post_id
                if not isinstance(e, aiohttp.ClientError):
                    self.on_error(e)
            self.__tx_send(raw)

    async def tx(self) -> None:
        """单读取协程 + 异步并发 POST 调度，避免多个空闲线程轮询 rx_queue。"""
        max_workers = max(1, int(self.extra_conf.max_http_worker or 16))
        sem = asyncio.Semaphore(max_workers)
        inflight = set()
        try:
            while self.running_event.is_set():
                rx_queue = getattr(self.Proc_info, 'rx_queue', None)
                if rx_queue is None:
                    await asyncio.sleep(self.extra_conf.queue_timeout)
                    continue
                try:
                    rx_packet_data: OlivOS.API.Control.packet = await asyncio.to_thread(
                        rx_queue.get,
                        timeout=self.extra_conf.queue_timeout
                    )
                    if rx_packet_data is None or not isinstance(getattr(rx_packet_data, 'key', None), dict):
                        continue
                    ctrl_data = rx_packet_data.key.get('data', {})
                    if not isinstance(ctrl_data, dict) or ctrl_data.get('action') != 'send':
                        continue
                    api_data = ctrl_data.get('data')
                    if not isinstance(api_data, dict):
                        continue
                except queue.Empty:
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.on_error(e)
                    await asyncio.sleep(0.1)
                    continue

                task = asyncio.create_task(self._post_action(api_data, sem))
                inflight.add(task)
                task.add_done_callback(inflight.discard)
        finally:
            for task in list(inflight):
                task.cancel()
            if inflight:
                await asyncio.gather(*inflight, return_exceptions=True)

    async def __session_lifecycle(self) -> None:
        """单次会话生命周期"""
        rx_task = asyncio.create_task(self.rx())
        tx_task = asyncio.create_task(self.tx())
        pending = [rx_task, tx_task]
        try:
            done, _pending_tasks = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.cancelled():
                    continue
                exc = task.exception()
                if exc is not None:
                    raise exc
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    def __tx_send(self, raw):
        model = 'milky_default'
        if self.bot_info is not None and isinstance(getattr(self.bot_info, 'platform', None), dict):
            model = self.bot_info.platform.get('model') or 'milky_default'
        sdk_event = OlivOS.milkySDK.event(raw, model=model)
        if not sdk_event.active:
            return
        tx_packet_data = OlivOS.pluginAPI.shallow.rx_packet(sdk_event)
        try:
            self.Proc_info.tx_queue.put_nowait(tx_packet_data)
        except queue.Full:
            self.log(3, f'[{self.Proc_name_short}] tx_queue full, dropping milky event')

    def on_open(self) -> None:
        """连接建立时的处理"""
        self.log(
            2,
            OlivOS.L10NAPI.t(
                'OlivOS milky auto server [{0}] websocket link start',
                self.Proc_name_short,
                prefix=modelName)
        )

    def on_close(self) -> None:
        """连接关闭时的处理"""
        self.log(
            2,
            OlivOS.L10NAPI.t(
                'OlivOS milky auto server [{0}] websocket link close',
                self.Proc_name_short,
                prefix=modelName)
        )

    def on_retry(self) -> None:
        """连接重试时的处理"""
        self.log(
            3,
            OlivOS.L10NAPI.t(
                'OlivOS milky auto server [{0}] websocket link will retry in {1}s',
                self.Proc_name_short,
                self.extra_conf.retry_interval,
                prefix=modelName)
        )

    def on_lost(self) -> None:
        """连接丢失时的处理"""
        self.log(
            3,
            OlivOS.L10NAPI.t(
                'OlivOS milky auto server [{0}] websocket link lost',
                self.Proc_name_short,
                prefix=modelName)
        )

    def on_error(self, error: Exception) -> None:
        """发生错误时的处理"""
        self.log(
            4,
            OlivOS.L10NAPI.t(
                'OlivOS milky auto server [{0}] websocket link error: \n{1}',
                self.Proc_name_short,
                traceback.format_exc(),
                prefix=modelName)
        )


def fake_response(status: str, retcode: int, message: str, data: dict = None) -> dict:
    res = {
        'status': status,
        'retcode': retcode,
        'message': message
    }
    if data is not None:
        res['data'] = data
    return res
