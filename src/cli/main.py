"""paxini 命令与 python -m paxini_sdk 共用的入口。"""
import argparse
import sys
import time
from pathlib import Path

import serial

from .. import ProtocolError, ports
from ..px6d.protocols import require_supported
from . import gen4, px6d
from .record import FORMATS, default_path, record, timed_samples

DRIVERS = {"px6d": px6d, "gen4": gen4}
ACTIONS = ("probe", "once", "stream", "record")


def _parser(prog):
    cli = argparse.ArgumentParser(prog=prog, description="PX6D USB 和 GEN4 高速板采集工具")
    commands = cli.add_subparsers(required=True, dest="kind")
    commands.add_parser("list", help="列出串口和候选设备，不打开串口")
    gui = commands.add_parser("gui", help="打开 Qt 实时监视器")
    gui.add_argument("--demo", action="store_true", help="使用模拟数据，不访问串口")
    gui.add_argument("--coordinates", type=Path, help="同型号 GEN4 模组的测点坐标表 (.xlsx)")
    for kind, driver in DRIVERS.items():
        p = commands.add_parser(kind, help="六维力传感器" if kind == "px6d" else "多路触觉高速板",
                                usage=f"{prog} {kind} [PORT] [{'|'.join(ACTIONS)}] [选项]")
        p.add_argument("target", nargs="?", default="probe", metavar="ACTION",
                       help="probe 查询设备（默认），once 单帧，stream 连续显示，record 记录")
        p.add_argument("legacy_action", nargs="?", choices=ACTIONS, help=argparse.SUPPRESS)
        p.add_argument("-p", "--port", help="指定端口，如 /dev/ttyACM0。省略时要求唯一匹配")
        p.add_argument("--seconds", type=float, help="stream 默认 5 秒，record 默认 10 秒")
        p.add_argument("-o", "--output", type=Path, help=f"record 的 {FORMATS[kind].upper()} 文件，默认按时间命名")
        driver.add_arguments(p)
    return cli


def _normalize(args):
    # 兼容 SDK 0.1 至 0.3 版本通过位置参数指定串口的用法。
    if args.target in ACTIONS:
        if args.legacy_action:
            raise ValueError("只能指定一个操作")
        args.action = args.target
    else:
        if args.port is not None:
            raise ValueError("不能重复指定串口")
        if not args.legacy_action and "/" not in args.target and not args.target.upper().startswith("COM"):
            raise ValueError(f"未知操作 {args.target!r}，可选 {', '.join(ACTIONS)}")
        args.port = args.target
        args.action = args.legacy_action or "probe"
    args.smoother = None
    if args.kind == "px6d":
        require_supported(args.protocol)
        args.smoother = px6d.make_filter(args)
    elif args.palm_base not in (0x58, 0x66):
        raise ValueError("--palm-base 支持 0x66 或 0x58")
    if args.output is not None and args.action != "record":
        raise ValueError("--output 仅用于 record")
    if args.action == "record":
        args.output = args.output or default_path(args.kind)
        if args.output.exists():
            raise FileExistsError(f"文件已存在，请换用其他路径 {args.output}")
        default, limit = 10, 86400
    else:
        default, limit = 5, 3600
    if args.seconds is None:
        args.seconds = default
    if not .1 <= args.seconds <= limit:
        raise ValueError(f"--seconds 必须在 0.1 到 {limit} 秒之间")


def _list_ports():
    found = ports()
    if not found:
        print("未发现串口")
    links = {link.resolve(): link for link in sorted(Path("/dev/serial/by-id").glob("*"))}
    for port in found:
        kind = next((key for key, driver in DRIVERS.items() if driver.matches(port)), None)
        print(port.device, f"[{kind} 候选]" if kind else "", port.description, port.hwid)
        link = links.get(Path(port.device).resolve())
        if link:
            print(" ", link)


def _select_port(kind, explicit):
    if explicit:
        return explicit
    matches = [port.device for port in ports() if DRIVERS[kind].matches(port)]
    if len(matches) == 1:
        return matches[0]
    reason = f"找到多个 {kind} 候选设备 {', '.join(matches)}" if matches else f"未识别到 {kind} 设备"
    raise ValueError(f"{reason}。请运行 paxini list 并用 --port 指定串口")


def _display(samples, show, smoother=None):
    next_print = 0
    for sample in samples:
        # 每帧都更新滤波器，下面的 0.25 秒间隔只限制终端打印频率。
        filtered = smoother.update(sample) if smoother else None
        now = time.monotonic()
        if now >= next_print:
            if filtered is not None:
                print("原始", end="  ")
            show(sample)
            if filtered is not None:
                print("滤波", end="  ")
                show(filtered)
            next_print = now + .25


def _run(args):
    driver = DRIVERS[args.kind]
    port = _select_port(args.kind, args.port)
    print(f"{args.kind}  {port}", flush=True)
    with driver.device(port, args) as dev:
        # 收到有效的设备应答后才开始连续采集。
        driver.probe(dev)
        if args.action == "probe":
            return
        if args.action == "once":
            driver.show(dev.read_once())
            return
        with dev.streaming():
            _capture(dev, args, driver.show)


def _capture(dev, args, show):
    samples = timed_samples(dev, args.seconds)
    if args.smoother:
        if args.filter == "mean":
            print(f"均值滤波  {args.smoother.window} 点")
        else:
            print(f"一阶低通  {args.smoother.cutoff_hz:g} Hz  采样率 {args.smoother.sample_rate_hz:g} Hz")
    try:
        if args.output is None:
            _display(samples, show, args.smoother)
        else:
            record(samples, args.output, args.smoother)
    finally:
        status = dev.get_status()
        print(f"接收 {status.received} 帧，{status.frequency_hz:.2f} Hz，"
              f"队列溢出 {status.dropped} 帧，校验或格式错误 {status.invalid} 次")


def main(argv=None, *, prog="paxini"):
    cli = _parser(prog)
    args = cli.parse_args(argv)
    try:
        if args.kind == "list":
            _list_ports()
        elif args.kind == "gui":
            from ..gui import run
            return run(demo=args.demo, coordinates=args.coordinates)
        else:
            _normalize(args)
            _run(args)
        return 0
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130
    except (ValueError, NotImplementedError) as exc:
        cli.error(str(exc))
    except (serial.SerialException, ProtocolError, OSError) as exc:
        print(f"采集失败：{exc}", file=sys.stderr)
        return 1
