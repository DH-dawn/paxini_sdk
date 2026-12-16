"""通过高速通信板采集 PX6AX GEN4 数据。槽位编号对应位图中的第 0 至 27 位。"""
from __future__ import annotations

import math
import struct
import time
from dataclasses import dataclass

from .._base import Device, ProtocolError


def lrc(data: bytes) -> int:
    return -sum(data) & 255


def request(func: int, addr: int, length: int, data: bytes = b'') -> bytes:
    if func == 3:
        if data or not 1 <= length <= 512:
            raise ValueError("read length must be 1..512")
    elif func not in (0x10, 0x17) or not 1 <= length == len(data) <= 10:
        raise ValueError("invalid board write")
    body = b'\x55\xaa\x00' + struct.pack('<BHH', func, addr, length) + data
    return body + bytes([lrc(body)])


@dataclass(frozen=True, slots=True)
class Module:
    slot: int
    count: int


@dataclass(frozen=True, slots=True)
class Tactile:
    slot: int
    force_raw: tuple[int, int, int] | None
    taxels_raw: tuple[tuple[int, int, int], ...]
    force_scale: float
    taxel_scale: float

    @property
    def force_n(self) -> tuple[float, float, float] | None:
        if self.force_raw is None:
            return None
        x, y, z = self.force_raw
        return x * self.force_scale, y * self.force_scale, z * self.force_scale

    @property
    def taxels_n(self) -> tuple[tuple[float, float, float], ...]:
        k = self.taxel_scale
        return tuple((x*k, y*k, z*k) for x, y, z in self.taxels_raw)


@dataclass(frozen=True, slots=True)
class TouchFrame:
    timestamp_ns: int
    modules: tuple[Tactile, ...]

    def __getitem__(self, slot: int) -> Tactile:
        for module in self.modules:
            if module.slot == slot:
                return module
        raise KeyError(slot)


def _payload_size(layout, mode):
    return sum((6 if mode & 1 else 0) + (3*m.count if mode & 2 else 0)
               for m in layout)


class HighSpeedBoard(Device[TouchFrame]):
    """高速 USB 通信板。合力和测点力分别设置换算系数，单位为牛顿每计数。"""
    _stop_command = request(0x10, 0x17, 1, b'\x00')

    def __init__(self, port: str, *, force_scale: float = .05, taxel_scale: float = .1,
                 palm_base: int = 0x66, **options):
        super().__init__(port, **options)
        if not all(math.isfinite(v) and v > 0 for v in (force_scale, taxel_scale)):
            raise ValueError("invalid N/LSB")
        if palm_base not in (0x66, 0x58):
            raise ValueError("palm_base must be 0x66 or 0x58")
        self.force_scale = force_scale
        self.taxel_scale = taxel_scale
        self.palm_base = palm_base

    def _frame(self, *, push_size=None):
        """区分常规应答和自动回传帧，一次收到多帧时保留尚未解析的字节。"""
        buf = self._buf
        while len(buf) >= 3:
            if buf[:3] == b'\xaa\x55\x00':
                if len(buf) < 8:
                    return None
                size = int.from_bytes(buf[6:8], 'little') + 9
                valid = size <= 521
            elif buf[:3] == b'\xaa\x56\x00' and push_size is not None:
                if len(buf) < 5:
                    return None
                size = int.from_bytes(buf[3:5], 'little') + 6
                valid = size == push_size + 7 or size == 7
            else:
                del buf[0]
                continue
            if not valid:
                self._invalid += 1
                del buf[0]
                continue
            if len(buf) < size:
                return None
            if lrc(buf[:size]):
                self._invalid += 1
                del buf[0]
                continue
            frame = bytes(buf[:size])
            del buf[:size]
            return frame
        return None

    def _exchange(self, func, addr, length, data=b''):
        self._request(request(func, addr, length, data))
        deadline = time.monotonic() + self.timeout
        while True:
            frame = self._packet(self._frame, deadline)
            code, register, size = struct.unpack_from('<BHH', frame, 3)
            if code & 0x80:
                raise ProtocolError(f"GEN4 error function 0x{code:02x} at 0x{register:04x}")
            if (code, register) != (func, addr):
                continue  # 跳过与当前请求不匹配的应答，例如延迟到达的停流应答。
            if func == 3:
                if length != size:
                    raise ProtocolError(f"register 0x{addr:04x}: expected {length}, got {size}")
            elif frame[8:-1] != b'\0':
                raise ProtocolError(f"board rejected write to 0x{addr:04x}: {frame.hex()}")
            return frame[8:-1]

    def read_register(self, addr: int, length: int) -> bytes:
        with self._lock:
            return self._exchange(3, addr, length)

    def get_version(self) -> str:
        return self.read_register(0, 15).split(b'\0')[0].decode('ascii').strip()

    def discover(self) -> tuple[Module, ...]:
        """读取已启用的槽位及各槽位的测点数，不修改通信板配置。"""
        with self._lock:
            mask = int.from_bytes(self.read_register(0x10, 4), 'little')
            if mask >> 28:
                raise ProtocolError(f"unexpected GEN4 mask 0x{mask:08x}")
            modules = []
            for slot in range(28):
                if mask & (1 << slot):
                    addr = 0x30 + 2*slot if slot < 20 else self.palm_base + 2*(slot-20)
                    count = int.from_bytes(self.read_register(addr, 2), 'little')
                    if not 0 < count <= 512:
                        raise ProtocolError(f"slot {slot}: invalid point count {count}, check module/firmware")
                    modules.append(Module(slot, count))
            return tuple(modules)

    def get_errors(self) -> dict[int, int]:
        """仅返回有错误的槽位。第 0、1、2 位分别表示断连、合力异常、测点异常。"""
        codes = struct.unpack('<28H', self.read_register(0x700, 56))
        return {slot: code for slot, code in enumerate(codes) if code}

    def get_mode(self) -> int:
        mode = self.read_register(0x16, 1)[0]
        if mode not in (1, 2, 3):
            raise ProtocolError(f"unsupported GEN4 push mode {mode}")
        return mode

    def set_mode(self, mode: int):
        """设置自动回传模式。1 仅回传合力，2 仅回传分布力，3 同时回传两者。"""
        if mode not in (1, 2, 3):
            raise ValueError("mode must be 1, 2 or 3")
        with self._lock:
            self._exchange(0x10, 0x16, 1, bytes([mode]))
            if self.get_mode() != mode:
                raise ProtocolError("mode readback mismatch")

    def zero(self, *, confirm: bool = False):
        """按厂商 Hand_UI 例程对整板执行调零，调用时须明确确认。"""
        if confirm is not True:
            raise ValueError("unload all modules and pass confirm=True")
        with self._lock:
            self._exchange(0x17, 2, 1, b'\x01')

    def _decode(self, payload, layout, mode):
        timestamp = time.monotonic_ns()
        if len(payload) != _payload_size(layout, mode):
            raise ProtocolError("inconsistent point counts or data mode")
        modules = []
        offset = 0
        for module in layout:
            force, points = None, ()
            if mode & 1:
                force = struct.unpack_from('<hhH', payload, offset)
                offset += 6
            if mode & 2:
                end = offset + 3*module.count
                points = tuple(struct.iter_unpack('<bbB', payload[offset:end]))
                offset = end
            modules.append(Tactile(module.slot, force, points, self.force_scale, self.taxel_scale))
        return TouchFrame(timestamp, tuple(modules))

    def read_once(self, slot: int | None = None, *, mode: int = 3) -> TouchFrame:
        """按顺序读取各寄存器，各路采样时刻可能不同。大规模阵列建议使用连续采集。"""
        if mode not in (1, 2, 3):
            raise ValueError("mode must be 1, 2 or 3")
        with self._lock:
            layout = tuple(m for m in self.discover() if slot is None or m.slot == slot)
            if not layout:
                raise ProtocolError("no matching active GEN4 module")
            data = bytearray()
            for m in layout:
                i = m.slot
                if mode & 1:
                    data += self.read_register(0x500 + 6*i, 6)
                if mode & 2:
                    if m.count * 3 > (512 if i < 20 else 256):
                        raise ProtocolError(f"slot {i} exceeds base register window, use streaming()")
                    addr = 0x1000 + 512*i if i < 20 else 0x3800 + 256*(i-20)
                    data += self.read_register(addr, 3*m.count)
                err = int.from_bytes(self.read_register(0x700 + 2*i, 2), 'little')
                if err & (1 | (mode << 1)):
                    raise ProtocolError(f"slot {i} error 0x{err:04x}")
            return self._decode(data, layout, mode)

    def stop_stream(self):
        """先读取停流应答，再允许发起下一次寄存器请求。"""
        with self._lock:
            if self._worker is None:
                return
            super().stop_stream()
            # 固件 FW02.32 可能先发完当前数据帧，再处理下一条命令。
            # 部分旧版通信板不会回复停流命令，因此这里限制等待时间。
            deadline = time.monotonic() + min(self.timeout, .1)
            while time.monotonic() < deadline:
                try:
                    frame = self._packet(self._frame, deadline)
                except TimeoutError:
                    return
                if frame[4:6] != b'\x17\x00' or frame[3] not in (0x10, 0x90):
                    continue
                if frame[3] == 0x90 or frame[8:-1] != b'\0':
                    raise ProtocolError(f"GEN4 stop rejected: {frame.hex()}")
                return

    def start_stream(self):
        """沿用通信板已有的模组掩码和回传模式，不重新配置设备。"""
        with self._lock:
            layout = self.discover()
            if not layout:
                raise ProtocolError("no enabled GEN4 modules")
            mode = self.get_mode()
            size = _payload_size(layout, mode)

            def read_frame():
                deadline = time.monotonic() + self.timeout
                while True:
                    frame = self._packet(lambda: self._frame(push_size=size), deadline)
                    if frame[1] == 0x55:
                        # 部分通信板会先应答启用回传的写入命令，再发送首帧数据。
                        if frame[3] & 0x80 or (frame[3:6] == b'\x10\x17\x00' and
                                               frame[8:-1] != b'\0'):
                            raise ProtocolError(f"GEN4 push rejected: {frame.hex()}")
                        continue
                    if frame[5]:
                        raise ProtocolError(f"GEN4 total error {frame[5]}, stop and check get_errors()")
                    if len(frame) > 7:
                        return self._decode(frame[6:-1], layout, mode)

            self._start(request(0x10, 0x17, 1, b'\x01'), read_frame)


# 保留 SDK 0.2 的直接导入方式。
GEN4 = HighSpeedBoard
