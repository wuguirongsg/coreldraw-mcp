import os
import sys
import queue
import threading
import time
from typing import Optional, Callable, Any
from dataclasses import dataclass

if sys.platform == "win32":
    import win32com.client
    import pythoncom


@dataclass
class ConnectionConfig:
    max_retries: int = 3
    retry_delay: float = 1.0
    app_name: str = os.environ.get("COREL_CORELDRAW_APP_NAME", "CorelDRAW.Application")
    visible: bool = True
    reconnect_on_failure: bool = False


@dataclass
class ConnectionStatus:
    connected: bool = False
    app_running: bool = False
    version: Optional[str] = None
    last_error: Optional[str] = None


class _COMTask:
    __slots__ = ("func", "args", "kwargs", "result", "error", "_done")

    def __init__(self, func: Callable, args: tuple, kwargs: dict):
        self.func = func
        self.args = args
        self.kwargs = kwargs
        self.result: Any = None
        self.error: Optional[Exception] = None
        self._done = threading.Event()

    def wait(self, timeout: float) -> Any:
        if not self._done.wait(timeout=timeout):
            raise TimeoutError(f"COM call timed out after {timeout}s")
        if self.error is not None:
            raise self.error
        return self.result


class _COMThread(threading.Thread):
    """Dedicated STA thread that owns all CorelDRAW COM objects.

    FastMCP HTTP mode dispatches sync tool functions via run_in_executor to a
    thread pool. COM STA objects cannot be called across thread boundaries
    (RPC_E_WRONG_THREAD). This thread serialises every COM operation so the
    calling thread's apartment never matters.
    """

    def __init__(self):
        super().__init__(daemon=True, name="COM-STA-Thread")
        self._queue: "queue.Queue[Optional[_COMTask]]" = queue.Queue()
        self._ready = threading.Event()
        self._running = True
        # 正在跑任务的（也就是拥有 COM STA 的）线程 id，用于识别嵌套调用
        self._worker_ident: Optional[int] = None

    def run(self) -> None:
        if sys.platform == "win32":
            pythoncom.CoInitialize()
        self._worker_ident = threading.get_ident()
        self._ready.set()
        try:
            while True:
                task = self._queue.get()
                if task is None:
                    break
                try:
                    task.result = task.func(*task.args, **task.kwargs)
                except Exception as exc:
                    task.error = exc
                finally:
                    task._done.set()
        finally:
            if sys.platform == "win32":
                try:
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def call(self, func: Callable, *args, timeout: float = 60.0, **kwargs) -> Any:
        # 已经在 COM STA 线程里（例如 batch_apply 在事务内调用其它工具函数）：
        # 直接执行。否则会往自己的队列投任务再等结果，必然自锁到 timeout。
        if self._worker_ident is not None and threading.get_ident() == self._worker_ident:
            # 嵌套调用沿用外层超时（外层超时由调用方给，见 safe_call 的 _timeout）
            return func(*args, **kwargs)
        if not self._running:
            raise RuntimeError("COM thread has been shut down")
        task = _COMTask(func, args, kwargs)
        self._queue.put(task)
        return task.wait(timeout)

    def shutdown(self) -> None:
        self._running = False
        self._queue.put(None)


class CorelDrawConnection:
    def __init__(self, config: Optional[ConnectionConfig] = None):
        self.config = config or ConnectionConfig()
        self._app = None
        self._status = ConnectionStatus()
        self._com_thread = _COMThread()
        self._com_thread.start()
        self._com_thread._ready.wait()

    @property
    def app(self):
        return self._app

    @property
    def status(self) -> ConnectionStatus:
        return self._status

    def connect(self) -> bool:
        if sys.platform != "win32":
            self._status.last_error = "Platform not supported"
            return False
        # MCP stdio 客户端的默认环境白名单不含 WINDIR；缺失时 CorelDRAW X6 的 COM
        # 新启动会在 CorelDrw.dll 访问违例崩溃（0xc0000005 @ 0x29e505）。用 SYSTEMROOT 兜底。
        if "WINDIR" not in os.environ:
            os.environ["WINDIR"] = os.environ.get("SYSTEMROOT") or r"C:\Windows"

        def _do_connect():
            try:
                return win32com.client.GetActiveObject(self.config.app_name)
            except Exception:
                app = win32com.client.Dispatch(self.config.app_name)
                app.Visible = self.config.visible
                return app

        try:
            self._app = self._com_thread.call(_do_connect)
            version = self._com_thread.call(lambda: self._app.Version)
            self._status = ConnectionStatus(connected=True, app_running=True, version=version)
            return True
        except Exception as e:
            self._status = ConnectionStatus(connected=False, app_running=False, last_error=str(e))
            return False

    def disconnect(self) -> None:
        # Release COM reference without calling Quit() — user owns CorelDRAW lifecycle.
        self._app = None
        self._status = ConnectionStatus()
        self._com_thread.shutdown()

    def reconnect(self) -> bool:
        self._app = None
        self._status = ConnectionStatus()
        # Replace the COM thread so the new connection gets a fresh STA.
        self._com_thread.shutdown()
        self._com_thread = _COMThread()
        self._com_thread.start()
        self._com_thread._ready.wait()
        time.sleep(self.config.retry_delay)
        return self.connect()

    def is_alive(self) -> bool:
        if not self._app or not self._status.connected:
            return False
        try:
            self._com_thread.call(lambda: self._app.ActiveDocument, timeout=5.0)
            return True
        except Exception:
            return False

    def safe_call(self, func, *args, _timeout: float = 60.0, **kwargs):
        last_error = None
        for attempt in range(self.config.max_retries):
            try:
                result = self._com_thread.call(func, *args, timeout=_timeout, **kwargs)
                return {"success": True, "result": result}
            except Exception as e:
                last_error = str(e)
                if attempt < self.config.max_retries - 1 and self.config.reconnect_on_failure:
                    if not self.reconnect():
                        break
        return {"success": False, "result": None, "error": last_error or "Unknown error"}


_connection: Optional[CorelDrawConnection] = None


def get_connection() -> CorelDrawConnection:
    global _connection
    if _connection is None:
        _connection = CorelDrawConnection()
    return _connection


def init_connection(config: Optional[ConnectionConfig] = None) -> bool:
    global _connection
    _connection = CorelDrawConnection(config)
    return _connection.connect()


def close_connection() -> None:
    global _connection
    if _connection:
        _connection.disconnect()
        _connection = None
