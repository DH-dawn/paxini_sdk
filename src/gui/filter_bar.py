"""PX6D 面板的滤波控件，仅影响界面读数和曲线。"""
from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from ..px6d import LowPass, MovingAverage
from .zero_bar import Selector


class FilterBar(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.toggle = QPushButton()
        self.toggle.setCheckable(True)
        self.toggle.setToolTip("只平滑六轴读数和曲线。采集频率、传感器输出和调零采样保持不变。")
        self.mode = Selector()
        self.mode.addItems(["均值滤波", "低通滤波"])
        self.value = Selector()
        self.overlay = QPushButton("叠加原始")
        self.overlay.setCheckable(True)
        self.overlay.setToolTip("浅色线显示滤波前的同一组数据，两条曲线共用软件零点。")
        for item, stretch in ((self.toggle, 0), (self.mode, 1), (self.value, 1), (self.overlay, 0)):
            layout.addWidget(item, stretch)
        self.toggle.toggled.connect(self.configure)
        self.mode.currentIndexChanged.connect(self.choose_mode)
        self.value.currentIndexChanged.connect(self.configure)
        self.choose_mode()

    def choose_mode(self):
        mean = self.mode.currentIndex() == 0
        options = (5, 10, 20, 50, 100) if mean else (5, 10, 20, 50, 100, 200)
        with QSignalBlocker(self.value):
            self.value.clear()
            for n in options:
                self.value.addItem(f"{n} 点" if mean else f"{n} Hz", n)
            self.value.setCurrentIndex(0 if mean else 2)
        self.value.setToolTip("连续采样点数" if mean else "一阶低通截止频率，按 1000 Hz 采样计算")
        self.configure()

    def configure(self):
        enabled = self.toggle.isChecked()
        self.toggle.setText("滤波  开" if enabled else "滤波  关")
        for widget in (self.mode, self.value, self.overlay):
            widget.setEnabled(enabled)
        self.smoother = None
        if not enabled:
            self.overlay.setChecked(False)
        if enabled:
            factory = MovingAverage if self.mode.currentIndex() == 0 else LowPass
            self.smoother = factory(self.value.currentData())
        self.changed.emit()
