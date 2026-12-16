"""预留 PX6D 手册中列出的协议名称。选择协议不会修改设备配置。"""
from enum import Enum


class Protocol(str, Enum):
    USB = "usb"
    RS485 = "rs485"
    CAN = "can"
    CANFD = "canfd"

    @classmethod
    def parse(cls, value: str) -> "Protocol":
        key = value.strip().lower() if isinstance(value, str) else ""
        aliases = {"can-fd": "canfd", "can_fd": "canfd", "rs-485": "rs485"}
        try:
            return cls(aliases.get(key, key))
        except ValueError:
            raise ValueError(f"未知 PX6D 协议 {value!r}，可识别名称为 usb、rs485、can、canfd") from None


SUPPORTED_PROTOCOLS = (Protocol.USB,)


def require_supported(protocol: str) -> Protocol:
    choice = Protocol.parse(protocol)
    if choice not in SUPPORTED_PROTOCOLS:
        raise NotImplementedError(
            f"PX6D {choice.name} 仅预留接口，本版本只支持 USB，未打开设备。"
        )
    return choice
