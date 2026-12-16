"""用设备原始帧估算软件零点，偏置只在当前连接的界面显示中生效。"""
from statistics import fmean

from ..gen4 import Tactile, TouchFrame
from ..px6d import Wrench


def axes(frame):
    return frame.fx, frame.fy, frame.fz, frame.mx, frame.my, frame.mz


def subtract(values, offset):
    return tuple(v - b for v, b in zip(values, offset, strict=True))


def average(rows, limits, name, check):
    result = []
    for values, limit in zip(zip(*rows, strict=True), limits, strict=True):
        span = max(values) - min(values)
        if check and span > limit:
            raise ValueError(f"{name}波动过大，请保持空载静止后重试")
        result.append(fmean(values))
    return tuple(result)


def counts(rows, scale, limit, name, check):
    mean = average(rows, (limit/scale,)*3, name, check)
    return tuple(round(v) for v in mean)


def offsets(samples, slot=None, *, check=True):
    """根据峰峰值判断采样是否稳定。阈值为界面采用的经验值，与厂商精度指标无关。"""
    if isinstance(samples[0], Wrench):
        return {None: average(map(axes, samples), (.5,)*3 + (.03,)*3, "六维力读数", check)}
    result = {}
    for module in samples[0].modules:
        if slot is not None and module.slot != slot:
            continue
        key = module.slot
        name = f"槽位 {key} "
        group = [sample[key] for sample in samples]
        force = None
        if module.force_raw is not None:
            force = counts((m.force_raw for m in group), module.force_scale, 1., name+"合力", check)
        points = tuple(counts(rows, module.taxel_scale, .5, name+"测点", check)
                       for rows in zip(*(m.taxels_raw for m in group), strict=True))
        result[key] = (force, points)
    return result


def corrected(frame, baseline):
    if not baseline:
        return frame
    if isinstance(frame, Wrench):
        # 软件调零只减去各轴的基准值。例如 Fx 为负表示当前读数低于调零时的均值。
        return Wrench(frame.timestamp_ns, *subtract(axes(frame), baseline[None]))
    modules = []
    for m in frame.modules:
        if m.slot not in baseline:
            modules.append(m)
            continue
        force, points = baseline[m.slot]
        delta = tuple(subtract(p, ref) for p, ref in zip(m.taxels_raw, points, strict=True))
        modules.append(Tactile(m.slot, subtract(m.force_raw, force) if force else None,
                               delta, m.force_scale, m.taxel_scale))
    return TouchFrame(frame.timestamp_ns, tuple(modules))
