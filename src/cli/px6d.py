"""选择 PX6D USB 设备并在终端显示六轴数据。"""
from ..px6d import LowPass, MovingAverage, USB, Wrench


def matches(port):
    # 不同型号可能使用相同的 USB 桥接芯片，仅靠串口信息无法确定设备型号。
    # 发送单帧测量或连续采集指令前，先检查设备的协议应答。
    return ((port.vid, port.pid) == (0x28e9, 0x018a)
            and port.manufacturer == "GigaDevice" and port.product == "GD32-CDC_ACM")


def add_arguments(parser):
    parser.add_argument("--protocol", default="usb",
                        help="默认 usb，rs485 / can / canfd 仅预留名称")
    group = parser.add_argument_group("PX6D 软件滤波（stream / record）")
    group.add_argument("--filter", choices=("off", "mean", "lowpass"), default="off",
                       help="默认关闭，mean 滑动均值，lowpass 一阶低通。记录时保留原始列")
    group.add_argument("--window", type=int, help="均值窗口点数，默认 5")
    group.add_argument("--cutoff", "--cutoff-hz", type=float, help="低通截止频率 Hz，默认 20，范围 0 < Hz < 500")


def make_filter(args):
    if args.filter != "off" and args.action not in ("stream", "record"):
        raise ValueError("滤波仅用于 stream 或 record，单帧无法反映滤波效果")
    if args.window is not None and args.filter != "mean":
        raise ValueError("--window 需要 --filter mean")
    if args.cutoff is not None and args.filter != "lowpass":
        raise ValueError("--cutoff 需要 --filter lowpass")
    if args.filter == "mean":
        return MovingAverage() if args.window is None else MovingAverage(args.window)
    if args.filter == "lowpass":
        return LowPass() if args.cutoff is None else LowPass(args.cutoff)
    return None


def device(port, args):
    return USB(port, protocol=args.protocol, queue_size=512)


def probe(dev):
    print("固件版本", dev.get_version())


def show(sample: Wrench):
    print(f"{sample.timestamp_ns}  F/N ({sample.fx:.4f}, {sample.fy:.4f}, {sample.fz:.4f}) "
          f"M/Nm ({sample.mx:.5f}, {sample.my:.5f}, {sample.mz:.5f})")
