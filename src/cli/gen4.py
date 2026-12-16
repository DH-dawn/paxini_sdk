"""选择 GEN4 高速通信板，查询模组及故障信息。"""
import re

from ..gen4 import HighSpeedBoard, TouchFrame


def matches(port):
    maker = (port.manufacturer or "").lower()
    product = re.sub(r"[ _-]+", "", (port.product or "").lower())
    return (product == "pxsrstdot04b" or
            (maker == "paxiniadapte3" and product == "paxiniadapter"))


def add_arguments(parser):
    parser.add_argument("--palm-base", type=lambda s: int(s, 0), default=0x66,
                        help="掌心测点数起始寄存器，默认 0x66，可选 0x58")


def device(port, args):
    return HighSpeedBoard(port, palm_base=args.palm_base, queue_size=512)


def probe(dev):
    print("固件版本", dev.get_version())
    modules = dev.discover()
    print("当前数据模式", dev.get_mode(), "启用模块", modules)
    errors = dev.get_errors()
    print("启用槽位错误", {m.slot: errors[m.slot] for m in modules if m.slot in errors})


def show(sample: TouchFrame):
    print(sample.timestamp_ns, " | ".join(
        f"slot={m.slot} force_raw={m.force_raw} force_N={m.force_n} "
        f"points={len(m.taxels_raw)} first_raw={m.taxels_raw[:1]}"
        for m in sample.modules))
