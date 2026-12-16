"""PX6D 主机端实时滤波。每路连续数据流需单独创建一个滤波器实例。"""
from collections import deque
from math import isfinite, pi, sin, sqrt

from .usb import Wrench


class MovingAverage:
    """滑动均值滤波。窗口未满时只对已收到的样本取平均值。"""

    def __init__(self, window: int = 5):
        if type(window) is not int or window < 1:
            raise ValueError("均值窗口必须是正整数")
        self._window = window
        self._samples: deque[tuple[float, ...]] = deque()
        self.reset()

    @property
    def window(self) -> int:
        return self._window

    def reset(self) -> None:
        self._samples.clear()
        self._total = [0.] * 6

    def update(self, sample: Wrench) -> Wrench:
        # 六轴分别维护窗口总和。窗口未满时按实际帧数求均值，避免补零拉低起始读数。
        if len(self._samples) == self.window:
            for i, old in enumerate(self._samples.popleft()):
                self._total[i] -= old
        values = sample.values
        self._samples.append(values)
        for i, value in enumerate(values):
            self._total[i] += value
        n = len(self._samples)
        return Wrench(sample.timestamp_ns, *(x / n for x in self._total))


class LowPass:
    """一阶低通滤波器，输入须等间隔采样，截止频率对应幅频响应的 −3 dB 点。"""

    def __init__(self, cutoff_hz: float = 20., *, sample_rate_hz: float = 1000.):
        if (type(sample_rate_hz) not in (int, float) or not isfinite(sample_rate_hz)
                or sample_rate_hz <= 0):
            raise ValueError("采样频率必须为有限正数")
        if type(cutoff_hz) not in (int, float) or not 0 < cutoff_hz < sample_rate_hz / 2:
            raise ValueError("低通截止频率必须大于 0 且小于采样频率的一半")
        self._cutoff_hz = float(cutoff_hz)
        self._sample_rate_hz = float(sample_rate_hz)
        # 由截止频率处的半功率条件 |H|² = 1/2 求平滑系数，采样率取输入帧率。
        s = sin(pi * (self.cutoff_hz / self.sample_rate_hz))
        self._alpha = 2*s / (sqrt(1 + s*s) + s)
        self._previous: Wrench | None = None

    @property
    def cutoff_hz(self) -> float:
        return self._cutoff_hz

    @property
    def sample_rate_hz(self) -> float:
        return self._sample_rate_hz

    def reset(self) -> None:
        self._previous = None

    def update(self, sample: Wrench) -> Wrench:
        if self._previous is None:
            # 用首帧初始化，避免启动或重置后输出从零缓慢爬升。
            self._previous = sample
        else:
            values = (y + self._alpha * (x - y)
                      for x, y in zip(sample.values, self._previous.values))
            self._previous = Wrench(sample.timestamp_ns, *values)
        return self._previous
