"""使用 Qt 绘制实时曲线和触觉阵列，无需额外的绘图库。"""
from collections import deque
from functools import lru_cache
from math import ceil, log10, sqrt

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QToolTip, QWidget

AXES = ("#2563eb", "#089881", "#eb742d")
INK, MUTED = "#192b45", "#64758e"
CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
WINDOW = 6


def text(p, x, y, w, h, value, size=13, color=MUTED, align=LEFT, bold=False):
    font = QFont(p.font())
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QRectF(x, y, w, h), align, value)


class Trace(QWidget):
    """每 10 毫秒保留一组极值，捕捉 1 kHz 采样中的短时峰值。"""
    def __init__(self, torque=False):
        super().__init__()
        self.torque = torque
        self.bins = deque(maxlen=WINDOW*100 + 1)
        self.raw_bins = deque(maxlen=self.bins.maxlen)
        self.overlay = False
        self.setMinimumHeight(124)
        self.latest = None

    def clear(self):
        self.latest = None
        self.bins.clear()
        self.raw_bins.clear()
        self.update()

    def set_overlay(self, enabled):
        self.overlay = enabled
        self.update()

    def feed(self, batch, raw=None):
        if raw:
            self._bin(raw, self.raw_bins)
        if batch:
            self.latest = self._bin(batch, self.bins)
            self.update()

    def _bin(self, batch, bins):
        for f in batch:
            v = (f.mx, f.my, f.mz) if self.torque else (f.fx, f.fy, f.fz)
            # 每 10 ms 保留各轴的最小值和最大值，避免刷新率较低时漏画短时尖峰。
            tick = f.timestamp_ns // 10_000_000
            if not bins or tick != bins[-1][0]:
                bins.append((tick, list(v), list(v)))
            else:
                _, low, high = bins[-1]
                for i in range(3):
                    low[i] = min(low[i], v[i])
                    high[i] = max(high[i], v[i])
        return v

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        label, unit, prefix = ("力矩", "N·m", "M") if self.torque else ("力", "N", "F")
        text(p, 0, 0, 115, 30, f"{label}   {unit}", 15, INK, bold=True)
        span = (w-96)/3
        for i, color in enumerate(AXES):
            at = 96+i*span
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(at+4, 15), 4, 4)
            text(p, at+14, 0, 28, 30, prefix+"xyz"[i], 14, color, bold=True)
            val = "—" if self.latest is None else f"{self.latest[i]:.{3 if self.torque else 2}f}"
            text(p, at+40, 0, span-42, 30, val, 17, INK, bold=True)
        left, right, top, bottom = 50, w-17, 48, h-26
        end = self.bins[-1][0] if self.bins else 0
        layers = (self.raw_bins, self.bins) if self.overlay and self.raw_bins else (self.bins,)
        peak = max((max(max(high), -min(low)) for bins in layers for _, low, high in bins), default=0)
        peak = max(peak*1.08, .01 if self.torque else 1)
        step = 10**(int(ceil(log10(peak)))-1)
        limit = ceil(peak/step)*step
        mid, scale = (top+bottom)/2, (bottom-top)/(2*limit)
        for i in range(WINDOW+1):
            x = left + i*(right-left)/WINDOW
            p.setPen(QPen(QColor("#edf1f6"), 1))
            p.drawLine(QPointF(x, top), QPointF(x, bottom))
            text(p, x-23, bottom+5, 46, 21, f"{i-WINDOW} s" if i < WINDOW else "0 s", 11, align=CENTER)
        for i in range(-2,3):
            y = mid - i*(bottom-top)/4
            p.setPen(QPen(QColor("#cbd6e5" if i == 0 else "#e6ecf4"), 1))
            p.drawLine(QPointF(left, y), QPointF(right, y))
            text(p, 0, y-10, left-9, 20, f"{i*limit/2:.4g}", 11, align=RIGHT)
        if not self.bins:
            text(p, left, mid-37, right-left, 28, "等待传感器数据", 13, align=CENTER)
            return
        for bins in layers:
            self._draw_layer(p, bins, end, right, left, mid, scale)

    def _draw_layer(self, p, bins, end, right, left, mid, scale):
        raw = bins is self.raw_bins
        for i, color in enumerate(AXES):
            ink = QColor(color)
            if raw:
                ink.setAlpha(84)
            pen = QPen(ink, 1.1 if raw else 1.8)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            line = QPolygonF()
            prev = None
            for tick, low, high in bins:
                if end-tick > WINDOW*100:
                    continue
                if prev is not None and tick-prev > 25:
                    p.drawPolyline(line)
                    line.clear()
                x = right - (end-tick)*(right-left)/(WINDOW*100)
                # Qt 屏幕纵坐标向下递增，减号让正值画在零线上方，不改变传感器读数。
                line.append(QPointF(x, mid-low[i]*scale))
                if high[i] != low[i]:
                    line.append(QPointF(x, mid-high[i]*scale))
                prev = tick
            p.drawPolyline(line)
            if raw:
                continue
            p.setBrush(QColor(color))
            p.setPen(QPen(QColor("white"), 1.3))
            p.drawEllipse(QPointF(right, mid-self.latest[i]*scale), 3.8, 3.8)


RAMP = ("#e2ebf6", "#92cafa", "#39a5ee", "#12b9bb", "#93d990", "#ffd166", "#fb774b", "#df3951")


@lru_cache(maxsize=256)
def heat(index):
    v = index/255*(len(RAMP)-1)
    a, b = QColor(RAMP[int(v)]), QColor(RAMP[ceil(v)])
    return QColor(*(round(lo+(hi-lo)*(v-int(v))) for lo, hi in zip(a.getRgb(), b.getRgb())))


@lru_cache(maxsize=16)
def positions(count, coords, width, height):
    if coords is None:
        cols = ceil(sqrt(count*1.6))
        rows = ceil(count/cols)
        step = min(width/cols, height/rows)
        return [(width/2 + (i%cols-(cols-1)/2)*step,
                 height/2 + (i//cols-(rows-1)/2)*step) for i in range(count)], step*.4
    xs, ys, _ = zip(*coords)
    cx, cy = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
    scale = min(width/(max(xs)-min(xs) or 1), height/(max(ys)-min(ys) or 1))*.91
    radius = max(2, min(width, height)*.37/sqrt(count))
    return [(width/2+(x-cx)*scale, height/2-(y-cy)*scale) for x,y,_ in coords], radius


class TaxelMap(QWidget):
    """默认按测点编号排列，提供匹配的坐标表后显示阵列俯视图。"""
    def __init__(self):
        super().__init__()
        self.setMinimumSize(180, 120)
        self.setMouseTracking(True)
        self.module = self.coords = None
        self.points = []
        self.radius = 0

    def set_frame(self, module, coords, ceiling, original=None):
        self.module, self.coords, self.ceiling = module, coords, ceiling
        self.original = original
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#f6f9fd"))
        p.drawRoundedRect(self.rect(), 9, 9)
        if not self.module or not self.module.taxels_raw:
            self.points = []
            text(p, 0, 0, self.width(), self.height(), "无分布力数据", align=CENTER)
            return
        raw = self.module.taxels_raw
        self.points, self.radius = positions(len(raw), self.coords, self.width()-14, self.height()-14)
        factor = 255*self.module.taxel_scale/self.ceiling
        for (x, y), (_, _, z) in zip(self.points, raw):
            p.setBrush(heat(min(255, round(abs(z)*factor))))
            p.drawEllipse(QPointF(x+7, y+7), self.radius, self.radius)

    def mouseMoveEvent(self, event):
        pos = event.position()
        for i, (x,y) in enumerate(self.points):
            if (pos.x()-x-7)**2 + (pos.y()-y-7)**2 < (self.radius+1)**2:
                if i >= len(self.module.taxels_raw):
                    break
                raw = self.module.taxels_raw[i]
                values = ", ".join(f"{a*self.module.taxel_scale:.2f}" for a in raw)
                original = self.original.taxels_raw[i] if self.original else raw
                title = "软件调零后" if self.original else "当前值"
                QToolTip.showText(event.globalPosition().toPoint(),
                                  f"测点 {i+1}  ·  Fx, Fy, Fz\n{title} ({values}) N\n原始值 {original}", self)
                return
        QToolTip.hideText()
