# -*- encoding: utf-8 -*-
r'''
_______________________    ________________
__  __ \__  /____  _/_ |  / /_  __ \_  ___/
_  / / /_  /  __  / __ | / /_  / / /____ \
/ /_/ /_  /____/ /  __ |/ / / /_/ /____/ /
\____/ /_____/___/  _____/  \____/ /____/

@File      :   OlivOS/onebotV11HostServerAPI.py
@Author    :   RemiliaCat
@Contact   :   RemiliaNero@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   OneBot11 WebSocket-Reverse Server Implementation
'''

import ipaddress
import json
import multiprocessing
import queue
import socket
import asyncio
import threading
import traceback
import websockets
from websockets import Response, Headers
from urllib.parse import urlparse
from dataclasses import dataclass
import http

import OlivOS

modelName = 'onebotV11HostServerAPI'

gCheckList = [
    'default',
    'napcat_default',
    'llonebot_default',
    'lagrange_default',
    'shamrock_default',
]

DEFAULT_SCAN_INTERVAL = 0.001
DEFAULT_DEAD_INTERVAL = 1
QUEUE_TIMEOUT = 0.5


@dataclass
class ServerConf:
    """服务器配置类

    Attributes:
        host (str): 连接HOST
        port (int): 连接PORT
        token (str): 连接TOKEN
        route (str): 连接路由
    """
    host: str
    port: int
    token: str
    route: str

    @classmethod
    def init_conf_from_post_info(cls, post_info: OlivOS.API.bot_info_T.post_info_T):
        """从bot_info.post_info中提取配置信息

        Args:
            post_info (OlivOS.API.bot_info_T.post_info_T): 通信相关的信息结构体
        """
        host = "127.0.0.1"
        parsed = urlparse(post_info.host)
        if parsed.hostname is not None:
            host = parsed.hostname
        port = post_info.port
        token = OlivOS.webTool.normalize_access_token(post_info.access_token)
        route = None
        return cls(host=host, port=port, token=token, route=route)


class server(OlivOS.API.Proc_templet):
    """OneBot11 反向WebSocket 服务器

    Attributes:
        Proc_name (str): 服务器进程名称
        scan_interval (float): 扫描间隔
        dead_interval (float): 枪毙间隔
        rx_queue (multiprocessing.Queue): 接收队列
        tx_queue (multiprocessing.Queue): 发送队列
        logger_proc (OlivOS.API.Proc_templet): 日志记录器
        debug_mode (bool): 是否开启调试模式
        bot_info (OlivOS.API.bot_info_T): 机器人信息
        conf (ServerConf): 服务器配置
        running_event (threading.Event): 兼容性服务器开关
    """

    def __init__(
        self,
        Proc_name: str,
        scan_interval: float = 0.001,
        dead_interval: float = 1,
        rx_queue=None,
        tx_queue=None,
        control_queue=None,
        logger_proc=None,
        debug_mode=False,
        bot_info_dict=None,
    ) -> None:
        """构造函数

        Args:
            Proc_name (str): 服务器进程名称
            scan_interval (float): 扫描间隔
            dead_interval (float): 枪毙间隔
            rx_queue (multiprocessing.Queue): 接收队列
            tx_queue (multiprocessing.Queue): 发送队列
            logger_proc (OlivOS.API.Proc_templet): 日志记录器
            debug_mode (bool): 是否开启调试模式
            bot_info_dict (OlivOS.API.bot_info_T): 机器人信息
        """
        OlivOS.API.Proc_templet.__init__(
            self,
            Proc_name=Proc_name,
            Proc_type='onebotV11_host',
            scan_interval=scan_interval,
            dead_interval=dead_interval,
            rx_queue=rx_queue,
            tx_queue=tx_queue,
            control_queue=control_queue,
            logger_proc=logger_proc
        )
        self.debug_mode = debug_mode
        self.bot_info = bot_info_dict
        self.conf = ServerConf.init_conf_from_post_info(self.bot_info.post_info)
        self.extra_info = {'id': self.bot_info.id, 'token': self.conf.token, 'type': 'websocket_host'}
        # 供 WebUI 状态查询读取；多进程模式下也能反映真实连接数。
        self._active_links = multiprocessing.Value('i', 0)
        self.running_event = threading.Event()
        self.running_event.set()
        self._loop = None
        self._stop_async_event = None
        self._main_task = None
        self._client_queues = {}
        self._dispatcher_active = False

    @property
    def active_links(self):
        """当前保持的 WebSocket 连接数。"""
        return self._active_links.value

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
            self._stop_async_event = None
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
        """优雅停止反向 WebSocket 服务并释放监听端口。"""
        self.running_event.clear()
        loop = self._loop
        if loop is not None and not loop.is_closed():
            def _stop():
                if self._stop_async_event is not None:
                    self._stop_async_event.set()
                if self._main_task is not None and not self._main_task.done():
                    self._main_task.cancel()
            try:
                loop.call_soon_threadsafe(_stop)
            except RuntimeError:
                pass

    def start(self) -> OlivOS.API.StoppableThread:
        """启动入口

        重写自基类的start方法,强制使用线程来运行事件循环

        Returns:
            OlivOS.API.StoppableThread: 运行事件循环的线程对象
        """
        proc_this = OlivOS.API.StoppableThread(
            target=self._run_loop,
            name=self.Proc_name,
            daemon=self.deamon  # 依旧仑质神秘小巧思
        )
        proc_this.root = self
        proc_this.start()
        return proc_this

    def start_unity(self, mode: str = 'threading') -> OlivOS.API.StoppableThread:
        """Unity启动入口

        重写自基类的start_unity方法,强制使用线程来运行事件循环
        OlivOS是基于多线程/多进程设计的,事件循环必须在独立线程中运行,因此不支持其他模式

        Args:
            mode: 启动模式,默认为'threading',目前仅支持线程,且无法根据传入值切换

        Returns:
            OlivOS.API.StoppableThread: 运行事件循环的线程对象
        """
        return self.start()

    async def _dispatch_rx_queue(self) -> None:
        """单一出站分发协程：避免多个客户端同时竞争读取共享 rx_queue。"""
        self._dispatcher_active = True
        try:
            while self.running_event.is_set():
                rx_queue = getattr(self.Proc_info, 'rx_queue', None)
                if rx_queue is None:
                    await asyncio.sleep(QUEUE_TIMEOUT)
                    continue
                try:
                    rx_packet_data = await asyncio.to_thread(
                        rx_queue.get,
                        timeout=QUEUE_TIMEOUT
                    )
                except queue.Empty:
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.on_error(e)
                    await asyncio.sleep(0.1)
                    continue
                if rx_packet_data is None:
                    continue
                if not self._client_queues:
                    continue
                # 路由到最新建立的活跃连接，消除多连接竞争乱序
                target_ws = next(reversed(self._client_queues))
                target_q = self._client_queues.get(target_ws)
                if target_q is not None:
                    try:
                        target_q.put_nowait(rx_packet_data)
                    except asyncio.QueueFull:
                        pass
        finally:
            self._dispatcher_active = False

    async def run(self) -> None:
        """运行WebSocket服务器的主运行循环"""
        if self.conf.port not in (0, None) and not is_free_port(self.conf.host, self.conf.port):
            self.on_occupy()
            return

        stop_event = asyncio.Event()
        self._stop_async_event = stop_event
        while self.running_event.is_set():
            dispatcher_task = None
            try:
                async with websockets.serve(
                    self.session,
                    self.conf.host,
                    self.conf.port,
                    process_request=self.auther
                ):
                    self.on_run()
                    dispatcher_task = asyncio.create_task(self._dispatch_rx_queue())
                    while self.running_event.is_set() and not stop_event.is_set():
                        try:
                            await asyncio.wait_for(stop_event.wait(), timeout=1.0)
                        except asyncio.TimeoutError:
                            pass
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.on_error(e)
            finally:
                if dispatcher_task is not None:
                    dispatcher_task.cancel()
                    await asyncio.gather(dispatcher_task, return_exceptions=True)
            if self.running_event.is_set() and not stop_event.is_set():
                await asyncio.sleep(1.0)
        self.on_lost()

    async def rx(self, ws_conn: websockets.ServerConnection) -> None:
        """接收器，即接收逻辑的实现

        Args:
            ws_conn: WebSocket连接对象, 用于接收消息
        """
        while True:
            try:
                raw = await ws_conn.recv()
                sdk_event = OlivOS.onebotSDK.event(raw, self.extra_info)
                if not sdk_event.active:
                    continue
                tx_packet_data = OlivOS.pluginAPI.shallow.rx_packet(sdk_event)
                try:
                    self.Proc_info.tx_queue.put_nowait(tx_packet_data)
                except queue.Full:
                    # 消费效率跟不上时直接丢弃
                    pass
            except asyncio.CancelledError:
                # 主动关闭
                raise
            except websockets.ConnectionClosedOK:
                # 被动关闭
                break
            except websockets.ConnectionClosedError:
                # 非预期关闭
                self.on_lost()  # 仅rx打印lost即可
                break
            except Exception as e:
                self.on_error(e)
                break

    async def tx(self, ws_conn: websockets.ServerConnection) -> None:
        """发送器，即发送逻辑的实现

        Args:
            ws_conn: WebSocket连接对象, 用于发送消息
        """
        while True:
            try:
                client_q = self._client_queues.get(ws_conn) if self._dispatcher_active else None
                if client_q is not None:
                    rx_packet_data = await client_q.get()
                else:
                    rx_packet_data = await asyncio.to_thread(
                        self.Proc_info.rx_queue.get,
                        timeout=QUEUE_TIMEOUT
                    )
                if rx_packet_data is None or not isinstance(getattr(rx_packet_data, 'key', None), dict):
                    continue
                data_part = rx_packet_data.key.get('data', {})
                if isinstance(data_part, dict) and data_part.get('action') == 'send':
                    payload = data_part.get('data')
                    if payload is None:
                        continue
                    if isinstance(payload, (dict, list)):
                        payload = json.dumps(payload)
                    await ws_conn.send(payload)
            except queue.Empty:
                continue
            except asyncio.CancelledError:
                # 主动关闭
                raise
            except websockets.ConnectionClosedOK:
                # 被动关闭
                break
            except websockets.ConnectionClosedError:
                # 非预期关闭
                break
            except Exception as e:
                self.on_error(e)
                break

    def auther(
        self,
        connection: websockets.ServerConnection,
        request: websockets.Request
    ) -> Response | None:
        """验证器，即鉴权逻辑的实现

        WebSocket服务器的process_request回调函数

        Args:
            connection: WebSocket连接对象,未使用
            request: WebSocket请求对象

        Returns:
            Response | None: None表示成功,否则返回Response对象
        """
        token = self.conf.token
        if not token:
            return None
        headers = getattr(request, 'headers', None)
        path = getattr(request, 'path', None) or getattr(request, 'url', '') or ''
        if OlivOS.webTool.access_token_matches(token, headers=headers, url=path):
            return None
        auth_header = None
        if headers is not None:
            getter = getattr(headers, 'get', None)
            auth_header = getter('Authorization') if getter is not None else None
        client_token = auth_header.replace('Bearer ', '') if auth_header else (
            OlivOS.webTool.access_token_from_url(path) or 'None'
        )
        self.on_unauth(client_token)
        return Response(
            http.HTTPStatus.UNAUTHORIZED,
            reason_phrase='Unauthorized',
            headers=Headers(),
            body=b'Unauthorized'
        )

    async def session(self, ws_conn: websockets.ServerConnection) -> None:
        """会话管理器

        Args:
            ws_conn: WebSocket连接对象, 用于传给rx和tx接收和发送消息
        """
        with self._active_links.get_lock():
            self._active_links.value += 1
        self._client_queues[ws_conn] = asyncio.Queue(maxsize=1024)
        self.on_open()
        rx_task = asyncio.create_task(self.rx(ws_conn))
        tx_task = asyncio.create_task(self.tx(ws_conn))
        pending = [rx_task, tx_task]
        try:
            await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            raise
        finally:
            self._client_queues.pop(ws_conn, None)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            with self._active_links.get_lock():
                self._active_links.value = max(0, self._active_links.value - 1)
            self.on_close()

    def on_run(self) -> None:
        """服务器启动时的处理"""
        self.log(
            2,
            OlivOS.L10NAPI.t(
                'OlivOS onebotV11 host server [{0}] is running on [{1}]',
                self.Proc_name,
                f"ws://{self.conf.host}:{self.conf.port}",
                prefix=modelName)
        )

    def on_open(self) -> None:
        """连接建立时的处理"""
        self.log(
            2,
            OlivOS.L10NAPI.t(
                'OlivOS onebotV11 host server [{0}] websocket link start',
                self.Proc_name,
                prefix=modelName)
        )

    def on_close(self) -> None:
        """连接关闭时的处理"""
        self.log(
            2,
            OlivOS.L10NAPI.t(
                'OlivOS onebotV11 host server [{0}] websocket link close',
                self.Proc_name,
                prefix=modelName)
        )

    def on_lost(self) -> None:
        """连接丢失时的处理"""
        self.log(
            3,
            OlivOS.L10NAPI.t('OlivOS onebotV11 host server [{0}] websocket link lost', self.Proc_name, prefix=modelName)
        )

    def on_error(self, error: Exception) -> None:
        """发生错误时的处理"""
        self.log(
            4,
            OlivOS.L10NAPI.t(
                'OlivOS onebotV11 host server [{0}] websocket link error: \n{1}',
                self.Proc_name,
                traceback.format_exc(),
                prefix=modelName)
        )

    def on_occupy(self) -> None:
        self.log(
            3,
            OlivOS.L10NAPI.t(
                'OlivOS onebotV11 host server [{0}] websocket link port [{1}] is in use',
                self.Proc_name,
                self.conf.port,
                prefix=modelName)
        )

    def on_unauth(self, token: str) -> None:
        """未验证通过的处理（脱敏记录 Token，防止明文凭据写入日志）。"""
        self.log(
            3,
            OlivOS.L10NAPI.t(
                'OlivOS onebotV11 host server [{0}] websocket link unauthorized token: [{1}]',
                self.Proc_name,
                OlivOS.webTool.mask_token(token),
                prefix=modelName)
        )


def _socket_family_for_host(host: str) -> int:
    try:
        ip_obj = ipaddress.ip_address(str(host).strip('[]'))
        if ip_obj.version == 6:
            return socket.AF_INET6
    except ValueError:
        pass
    return socket.AF_INET


def is_free_port(host, port: int) -> bool:
    """检查端口是否可用"""
    family = _socket_family_for_host(host)
    bind_host = str(host).strip('[]')
    with socket.socket(family, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((bind_host, port))
            return True
        except (socket.error, OSError):
            return False


def get_free_port(host: str) -> int:
    """获取一个可用的端口号"""
    family = _socket_family_for_host(host)
    bind_host = str(host).strip('[]')
    with socket.socket(family, socket.SOCK_STREAM) as s:
        s.bind((bind_host, 0))
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return s.getsockname()[1]
