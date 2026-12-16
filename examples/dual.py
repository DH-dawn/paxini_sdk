"""两个驱动并发运行，显示最近样本和主机时间差。没有硬件同步。"""
import argparse
import time
from pathlib import Path

from paxini_sdk.px6d import USB
from paxini_sdk.gen4 import HighSpeedBoard


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("px6d_port")
    parser.add_argument("gen4_port")
    args = parser.parse_args()
    if Path(args.px6d_port).resolve() == Path(args.gen4_port).resolve():
        parser.error("两台设备应使用不同串口")
    with USB(args.px6d_port, queue_size=1) as ft, HighSpeedBoard(args.gen4_port, queue_size=1) as board:
        print(ft.get_version(), board.get_version(), board.discover())
        with ft.streaming(), board.streaming():
            ft.read()
            board.read()
            for _ in range(100):
                a = ft.get_latest(max_age=.2)
                b = board.get_latest(max_age=.2)
                if a and b:
                    print("PX6D Fz/N", a.fz, "GEN4 raw", {m.slot:m.force_raw for m in b.modules},
                          "Δt/ms", (a.timestamp_ns-b.timestamp_ns)/1e6)
                else:
                    print("等待新样本")
                time.sleep(.1)


if __name__ == "__main__":
    main()
