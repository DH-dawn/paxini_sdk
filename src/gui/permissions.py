"""管理 Linux 下的 USB 串口权限，仅以管理员身份运行系统的 setfacl 命令。"""
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SerialNode:
    path: str
    inode: int
    device: int

    def accessible(self):
        return os.access(self.path, os.R_OK | os.W_OK)


def serial_node(port: str) -> SerialNode:
    """校验串口路径，禁止将输入框中的任意文本直接传给 pkexec。"""
    if re.fullmatch(r"/dev/serial/by-(?:id|path)/[^/]+", port):
        port = str(Path(port).resolve(strict=True))
    match = re.fullmatch(r"/dev/tty(ACM|USB)[0-9]+", port)
    if not match:
        raise ValueError("仅支持为 /dev/ttyACM* 和 /dev/ttyUSB* 串口授权")
    info = os.lstat(port)
    major = 166 if match[1] == "ACM" else 188
    if not stat.S_ISCHR(info.st_mode) or info.st_uid != 0 or os.major(info.st_rdev) != major:
        raise ValueError("所选路径不是有效的 USB 串口设备")
    return SerialNode(port, info.st_ino, info.st_rdev)


def grant_command(node: SerialNode):
    pkexec, setfacl = "/usr/bin/pkexec", "/usr/bin/setfacl"
    for tool in (pkexec, setfacl):
        if not os.access(tool, os.X_OK):
            raise RuntimeError(f"无法运行 {tool}，请检查系统的 polkit 和 acl 工具")
    return pkexec, ["--disable-internal-agent", setfacl, "-m",
                    f"u:{os.getuid()}:rw", "--", node.path]
