"""在后台线程读写串口，界面定时批量取数，避免每帧都触发 Qt 事件。"""
from collections import deque
from threading import Event, Lock, Thread
from time import monotonic_ns

from .. import ProtocolError
from ..gen4 import HighSpeedBoard
from ..px6d import USB


class Reader(Thread):
    def __init__(self, kind, port):
        super().__init__(name=f"monitor:{kind}")
        self.port = port
        self.stop = Event()
        self.zero_requested = Event()
        self.device = (USB if kind == "px6d" else HighSpeedBoard)(port, queue_size=512)
        self.firmware = ""
        self.mode = None
        self.error = ""
        self._lock = Lock()
        self._batch = deque(maxlen=2048 if kind == "px6d" else 1)

    def take(self):
        with self._lock:
            batch = [] if self.zero_requested.is_set() else list(self._batch)
            self._batch.clear()
        return batch, self.device.get_status()

    def run(self):
        restarting = False
        try:
            with self.device as dev:
                self.firmware = dev.get_version()
                if self.stop.is_set():
                    return
                if isinstance(dev, HighSpeedBoard):
                    self.mode = dev.get_mode()
                    active = dev.discover()
                    errors = dev.get_errors()
                    faults = [f"槽位 {m.slot} 错误 0x{errors[m.slot]:04X}"
                              for m in active if m.slot in errors]
                    if faults:
                        raise ProtocolError("，".join(faults))
                if self.stop.is_set():
                    return
                while not self.stop.is_set():
                    with dev.streaming():
                        last = monotonic_ns()
                        while not self.stop.is_set() and not self.zero_requested.is_set():
                            try:
                                frame = dev.read(timeout=.1)
                            except TimeoutError:
                                if dev.get_status().last_error or monotonic_ns() - last > 1_200_000_000:
                                    raise
                                continue
                            last = frame.timestamp_ns
                            restarting = False
                            with self._lock:
                                self._batch.append(frame)
                    if self.stop.is_set() or not self.zero_requested.is_set():
                        return
                    # 退出 streaming() 后再由同一线程发硬件调零命令，避免回传数据与应答混在一起。
                    # 未收到应答时设备可能已经调零，因此不自动重试。
                    if dev.get_status().last_error:
                        raise ProtocolError("数据流异常，已取消硬件调零")
                    dev.zero(confirm=True)
                    restarting = True
                    with self._lock:
                        self._batch.clear()
                        self.zero_requested.clear()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            if self.zero_requested.is_set():
                self.error = "硬件调零未确认，请检查设备后重连。 " + self.error
            elif restarting:
                self.error = "硬件调零已确认，恢复采集失败。 " + self.error
