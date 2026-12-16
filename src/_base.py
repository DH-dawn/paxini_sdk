"""使用有界队列缓存采样数据，由单个读线程独占串口读取操作。"""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generic, TypeVar

import serial
from serial.tools import list_ports


class ProtocolError(Exception):
    """通信帧格式有效，但设备报告错误或测量值无效。"""


def ports():
    """枚举串口，不打开或探测设备。"""
    return sorted(list_ports.comports())


@dataclass(frozen=True, slots=True)
class Status:
    connected: bool
    streaming: bool
    received: int
    queued: int
    dropped: int
    invalid: int
    frequency_hz: float
    last_error: str | None


T = TypeVar("T")


class Device(Generic[T]):
    """具体通信协议由子类实现。连续采集期间，只有采集线程读取串口。"""

    def __init__(self, port: str, *, baudrate: int = 921600, timeout: float = 1.0,
                 queue_size: int = 256):
        if not port or not math.isfinite(timeout) or timeout <= 0 or baudrate <= 0:
            raise ValueError("provide a port, positive baudrate and timeout")
        if not isinstance(queue_size, int) or queue_size < 1:
            raise ValueError("queue_size must be a positive integer")
        self.port, self.baudrate, self.timeout = port, baudrate, timeout
        self._io = None
        self._lock = threading.RLock()
        self._cv = threading.Condition()
        self._stop = threading.Event()
        self._worker = None
        self._stop_error = None
        self._buf = bytearray()
        self._queue = deque(maxlen=queue_size)
        self._times = deque(maxlen=4096)
        self._reset_stats()

    def _reset_stats(self):
        with self._cv:
            self._queue.clear()
            self._times.clear()
            self._latest = None
            self._failure = None
            self._invalid = self._received = self._dropped = 0

    def connect(self):
        with self._lock:
            if self._io is None:
                self._io = serial.Serial(
                    self.port, self.baudrate, timeout=min(.015, self.timeout),
                    write_timeout=self.timeout, exclusive=True if os.name == "posix" else None)
                self._buf.clear()
                self._reset_stats()
        return self

    def disconnect(self):
        with self._lock:
            try:
                self.stop_stream()
            finally:
                if self._io is not None:
                    self._io.close()
                    self._io = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.disconnect()

    def _idle(self):
        if self._io is None:
            raise RuntimeError("connect() first")
        if self._worker is not None:
            raise RuntimeError("call stop_stream() before issuing commands")

    def _write(self, command: bytes):
        if self._io.write(command) != len(command):
            raise serial.SerialTimeoutException("incomplete serial write")

    def _request(self, command: bytes):
        self._idle()
        self._buf.clear()
        self._io.reset_input_buffer()
        self._write(command)

    def _packet(self, extract, deadline):
        """提取函数会跳过损坏的帧，只有需要更多字节时才返回 None。"""
        while time.monotonic() < deadline:
            if self._worker is not None and self._stop.is_set():
                raise InterruptedError("stream stopped")
            packet = extract()
            if packet is not None:
                return packet
            self._buf.extend(self._io.read(min(8192, self._io.in_waiting or 1)))
        raise TimeoutError(f"{self.port}: no matching frame within {self.timeout}s "
                           f"(invalid frames: {self._invalid})")

    def _start(self, command, read_frame):
        self._idle()
        self._reset_stats()
        self._stop.clear()
        self._stop_error = None
        self._request(command)
        self._worker = threading.Thread(target=self._acquire, args=(read_frame,),
                                        name=f"paxini:{self.port}", daemon=True)
        try:
            self._worker.start()
        except BaseException:
            self._worker = None
            self._write(self._stop_command)
            raise

    def _acquire(self, read_frame):
        try:
            while not self._stop.is_set():
                sample = read_frame()
                with self._cv:
                    self._latest = sample
                    self._received += 1
                    self._times.append(sample.timestamp_ns)
                    if len(self._queue) == self._queue.maxlen:
                        self._dropped += 1
                    self._queue.append(sample)
                    self._cv.notify_all()
        except Exception as exc:
            with self._cv:
                if not self._stop.is_set():
                    self._failure = exc
                self._cv.notify_all()
        finally:
            # 发生超时或设备报错时也要立即停止回传，避免设备在异常退出后继续发送数据。
            # stop_stream() 会等待采集线程退出，然后才允许复用串口。
            try:
                self._write(self._stop_command)
            except Exception as exc:
                self._stop_error = exc

    def stop_stream(self):
        with self._lock:
            if self._worker is None:
                return
            self._stop.set()
            self._worker.join()
            with self._cv:
                self._worker = None
                self._cv.notify_all()
            self._buf.clear()
            if self._stop_error is not None and self._failure is None:
                raise self._stop_error

    @contextmanager
    def streaming(self, **options):
        self.start_stream(**options)
        try:
            yield self
        finally:
            self.stop_stream()

    def read(self, timeout: float | None = None) -> T:
        """取出队列中的下一帧。队列溢出时丢弃最早的未读帧。"""
        with self._cv:
            if self._worker is None:
                raise RuntimeError("start_stream() first")
            ready = self._cv.wait_for(
                lambda: self._queue or self._failure or self._worker is None,
                self.timeout if timeout is None else timeout)
            if not ready:
                raise TimeoutError("no new sample")
            if self._queue:
                return self._queue.popleft()
            if self._failure:
                raise self._failure
            raise RuntimeError("stream stopped")

    def get_latest(self, max_age: float | None = None) -> T | None:
        """查看最新一帧，不从队列中移除。可指定数据的最长有效时间（秒）。"""
        with self._cv:
            if self._failure:
                raise self._failure
            item = self._latest
            if item is not None and max_age is not None:
                if time.monotonic_ns() - item.timestamp_ns > max_age * 1e9:
                    return None
            return item

    def get_status(self) -> Status:
        with self._cv:
            active = self._worker is not None and self._worker.is_alive() and not self._stop.is_set()
            hz = 0.0
            if active and len(self._times) > 1:
                span = self._times[-1] - self._times[0]
                if span:
                    hz = (len(self._times) - 1) * 1e9 / span
            return Status(self._io is not None, active, self._received, len(self._queue),
                          self._dropped, self._invalid, hz, repr(self._failure) if self._failure else None)

    def get_frequency(self) -> float:
        return self.get_status().frequency_hz
