"""按指定时长采集数据，并写入 CSV 或 JSONL 文件。"""
import csv
import json
import time
from datetime import datetime
from itertools import chain
from pathlib import Path

from ..gen4 import TouchFrame
from ..px6d import LowPass, MovingAverage, Wrench

FORMATS = {"px6d": "csv", "gen4": "jsonl"}


def default_path(kind: str) -> Path:
    return Path(f"{kind}_{datetime.now():%Y%m%d_%H%M%S_%f}.{FORMATS[kind]}")


def _json_line(sample: TouchFrame) -> str:
    modules = [dict(slot=m.slot, force_raw=m.force_raw, taxels_raw=m.taxels_raw,
                    force_N_per_count=m.force_scale, taxel_N_per_count=m.taxel_scale)
               for m in sample.modules]
    return json.dumps(dict(timestamp_ns=sample.timestamp_ns, modules=modules),
                      separators=(",", ":")) + "\n"


def timed_samples(dev, seconds: float):
    """按单调时钟限定采集时段，读取该时段内的样本，包括已进入队列的帧。"""
    end = time.monotonic_ns() + int(seconds * 1e9)
    received = False
    while True:
        remaining = max(0., (end - time.monotonic_ns()) / 1e9)
        try:
            sample = dev.read(timeout=min(dev.timeout + .1, remaining))
        except TimeoutError:
            if dev.get_status().last_error or time.monotonic_ns() < end:
                raise
            break
        if sample.timestamp_ns > end:
            break
        received = True
        yield sample
    if not received:
        raise TimeoutError("指定时间内没有收到有效数据")


def record(samples, output: Path, smoother: MovingAverage | LowPass | None = None):
    """收到第一帧有效数据后才创建记录文件。"""
    first = next(samples)
    count = 0
    with output.open("x", newline="", encoding="utf8") as out:
        print("记录文件", output.absolute(), flush=True)
        writer = csv.writer(out) if isinstance(first, Wrench) else None
        if writer:
            axes = ["fx_N", "fy_N", "fz_N", "mx_Nm", "my_Nm", "mz_Nm"]
            columns = ["timestamp_ns", *axes]
            if smoother:
                columns.extend("filtered_" + name for name in axes)
                columns.extend(["filter", "window_samples", "cutoff_hz", "sample_rate_hz"])
                settings = (("mean", smoother.window, "", 1000) if isinstance(smoother, MovingAverage)
                            else ("lowpass", "", smoother.cutoff_hz, smoother.sample_rate_hz))
            writer.writerow(columns)
        try:
            for sample in chain((first,), samples):
                if writer:
                    row = (sample.timestamp_ns, *sample.values)
                    if smoother:
                        row += (*smoother.update(sample).values, *settings)
                    writer.writerow(row)
                else:
                    out.write(_json_line(sample))
                count += 1
        finally:
            print(f"写入 {count} 帧")
