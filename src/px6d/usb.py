"""按 PX6D 使用手册第 5.2 节实现 USB 通信。"""
import math
import struct
import time
from dataclasses import dataclass

from .._base import Device, ProtocolError
from .protocols import Protocol, require_supported


def _crc_byte(value):
    for _ in range(8):
        value = ((value << 1) ^ (0x07 if value & 0x80 else 0)) & 0xff
    return value


_CRC = tuple(map(_crc_byte, range(256)))


def crc8(data: bytes) -> int:
    """按 CRC-8/SMBUS 算法校验，计算范围包括帧头，不包括末尾的校验字节。"""
    value = 0
    for byte in data:
        value = _CRC[value ^ byte]
    return value


def command(device_id: int, cmd: int, arg: int) -> bytes:
    body = bytes((0xaa, 0x55, device_id, cmd, arg))
    return body + bytes([crc8(body)])


@dataclass(frozen=True, slots=True)
class Wrench:
    timestamp_ns: int
    fx: float
    fy: float
    fz: float
    mx: float
    my: float
    mz: float

    @property
    def values(self) -> tuple[float, float, float, float, float, float]:
        """依次返回三轴力（N）和三轴力矩（N·m），每组按 X、Y、Z 排列。"""
        return self.fx, self.fy, self.fz, self.mx, self.my, self.mz


class USB(Device[Wrench]):
    """USB 六维力传感器。力的单位为牛顿，力矩的单位为牛顿米。"""

    def __init__(self, port: str, *, protocol: str = "usb",
                 device_id: int = 0x7f, **options):
        self._protocol = require_supported(protocol)
        super().__init__(port, **options)
        self._id = device_id
        self._stop_command = command(device_id, 4, 0)
        self._expect_ack = False

    @property
    def protocol(self) -> Protocol:
        return self._protocol

    def _frame(self, cmd: int, size: int) -> bytes:
        header = bytes((0xaa, 0x55, self._id, cmd))
        buf = self._buf

        def extract():
            while True:
                start = buf.find(header)
                if start == -1:
                    # 4 字节帧头可能跨两次串口读取，保留末尾 3 字节供下次拼接。
                    del buf[:-3]
                    return None
                del buf[:start]
                if len(buf) < size:
                    return None
                # 部分固件先发同命令码的 13 字节应答。校验应答和下一帧帧头，避免误删零值数据。
                if (cmd == 3 and self._expect_ack and buf[4:12] == bytes(8)
                        and crc8(buf[:12]) == buf[12] and buf[13:17] == header):
                    del buf[:13]
                    self._expect_ack = False
                    continue
                if crc8(buf[:size-1]) != buf[size-1]:
                    self._invalid += 1
                    del buf[0]
                    continue
                frame = bytes(buf[:size])
                del buf[:size]
                return frame

        return self._packet(extract, time.monotonic() + self.timeout)

    def get_version(self) -> str:
        with self._lock:
            self._request(command(self._id, 7, 1))
            return self._frame(7, 13)[4:-1].strip(b'\0').decode('ascii')

    def _measurement(self) -> Wrench:
        frame = self._frame(3, 29)
        self._expect_ack = False
        # 跳过帧头、设备 ID 和命令码，按小端 float32 依次读取 Fx、Fy、Fz（N）和 Mx、My、Mz（N·m）。
        # 保留传感器坐标系中的正负号。转换到夹爪或机器人坐标系时，需另行考虑安装方向。
        values = struct.unpack_from('<6f', frame, 4)
        if not all(map(math.isfinite, values)) or values == (998.0,) * 6:
            self._invalid += 1
            raise ProtocolError(f"implausible PX6D measurement: {values}")
        return Wrench(time.monotonic_ns(), *values)

    def read_once(self) -> Wrench:
        with self._lock:
            self._idle()
            self._expect_ack = False
            self._request(command(self._id, 5, 1))
            return self._measurement()

    def set_report_frequency(self, hz: int):
        """空闲时发送手册第 5.2.2 节的 0x02 指令。执行 0x03 指令后，回传频率可能改变。"""
        if type(hz) is not int or not 4 <= hz <= 1000 or hz % 4:
            raise ValueError("frequency must be a multiple of 4 Hz in 4..1000")
        with self._lock:
            request = command(self._id, 2, hz // 4)
            self._request(request)
            if self._frame(2, 6) != request:
                raise ProtocolError("unexpected PX6D frequency response")

    def start_stream(self, freq: int = 1000):
        """按手册启动 1 kHz 的 USB 自动回传，手册未说明其他启动参数。"""
        if freq != 1000:
            raise ValueError("only the documented 1000 Hz automatic mode is supported")
        with self._lock:
            self._idle()
            self._expect_ack = True
            self._start(command(self._id, 3, 4), self._measurement)

    def zero(self, *, confirm: bool = False):
        """确保传感器空载后再调用，只有显式确认才会执行硬件调零。"""
        if confirm is not True:
            raise ValueError("hardware zero requires confirm=True")
        with self._lock:
            self._request(command(self._id, 0x10, 1))
            if self._frame(0x10, 13)[4:-1] != bytes(8):
                raise ProtocolError("unexpected PX6D zero response")


# 保留 SDK 0.2 的直接导入方式。
PX6D = USB
