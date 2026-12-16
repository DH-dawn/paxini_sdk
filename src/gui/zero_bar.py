"""每个设备面板独立管理调零操作，只有用户明确确认后才向采集线程发送硬件调零请求。"""
from time import monotonic_ns

from PySide6.QtCore import QPointF, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from .calibration import offsets


class Selector(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isEnabled():
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(QColor("#607492"), 1.6))
            x, y = self.width()-15, self.height()/2
            p.drawPolyline(QPolygonF([QPointF(x-4, y-2), QPointF(x, y+2), QPointF(x+4, y-2)]))


class ZeroBar(QWidget):
    changed = Signal()

    def __init__(self, kind, demo):
        super().__init__()
        self.px = kind == "px6d"
        self.demo = demo
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        self.scope = Selector(self)
        self.scope.setVisible(not self.px)
        self.scope.setToolTip("软件调零和撤销的范围。硬件调零只支持整板。")
        self.indicator = QLabel(self)
        self.indicator.setVisible(self.px)
        self.indicator.setObjectName("muted")
        row.addWidget(self.indicator if self.px else self.scope, 1)
        self.soft = QPushButton("软件调零")
        self.soft.setToolTip("保持空载静止，取约 0.6 秒均值。只影响本次界面显示。")
        self.undo = QPushButton("撤销软件调零")
        self.undo.setToolTip("清除所选范围的软件偏置，恢复设备输出。无法撤销硬件调零。")
        self.hard = QPushButton("硬件调零" if self.px else "整板调零")
        self.hard.setToolTip("将修改设备零点，需要确认空载。GEN4 影响全部模组。")
        for button in (self.soft, self.undo, self.hard):
            row.addWidget(button)
        self.soft.clicked.connect(self.begin)
        self.undo.clicked.connect(self.restore)
        self.hard.clicked.connect(self.confirm)
        self.scope.currentIndexChanged.connect(self.update_buttons)
        self.reset()

    def reset(self):
        self.ready = self.waiting = self.hardware = False
        self.samples = None
        self.baseline = {}
        self.message = ""
        self.slots = ()
        self.scope.clear()
        self.scope.addItem("全部槽位", None)
        self.update_buttons()

    def update_buttons(self):
        idle = self.ready and self.samples is None and not self.waiting
        slot = self.scope.currentData()
        self.scope.setEnabled(idle)
        self.soft.setEnabled(idle)
        self.undo.setEnabled(idle and (bool(self.baseline) if slot is None else slot in self.baseline))
        self.hard.setEnabled(idle and not self.demo and slot is None)
        self.indicator.setText("软件已调零" if self.baseline else "无软件偏置")

    def set_ready(self, ready):
        if self.ready == ready:
            return
        self.ready = ready
        if not ready and self.samples is not None:
            self.cancel("采样中断，未调零")
        self.update_buttons()

    def restore(self):
        slot = self.scope.currentData()
        if slot is None:
            self.baseline.clear()
        else:
            self.baseline.pop(slot, None)
        self.message = "已撤销所选范围的软件调零"
        self.changed.emit()
        self.update_buttons()

    def confirm(self):
        if not self.hard.isEnabled():
            return
        target = "PX6D 六轴" if self.px else "GEN4 整板（所有槽位）"
        warning = QMessageBox(self)
        warning.setWindowTitle("确认硬件调零")
        warning.setIcon(QMessageBox.Icon.Warning)
        warning.setText(f"确认 {target} 已空载、静止且无接触？")
        warning.setInformativeText("将短暂停止采集，修改设备零点并清除软件偏置。"
                                   "界面无法撤销硬件调零。稳定性检测无法识别静止的负载。")
        accept = warning.addButton("确认空载并调零", QMessageBox.ButtonRole.AcceptRole)
        cancel = warning.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        warning.setDefaultButton(cancel)
        warning.setEscapeButton(cancel)
        warning.exec()
        if warning.clickedButton() == accept and self.hard.isEnabled():
            self.begin(hardware=True)
        warning.deleteLater()

    def begin(self, *, hardware=False):
        if not self.soft.isEnabled():
            return
        self.hardware = hardware
        self.samples = []
        self.started = monotonic_ns()
        self.message = "正在采样，请保持空载静止…" if not self.demo else "正在采集模拟零点…"
        self.update_buttons()

    def cancel(self, message):
        self.message = message
        self.samples = None
        self.update_buttons()

    def resumed(self):
        # 采集线程会丢弃调零前的缓存帧，收到成功应答后才恢复向界面提供数据。
        self.waiting = False
        self.message = "设备已确认硬件调零，采集已恢复"
        self.update_buttons()

    def observe(self, frame, reader):
        """每次刷新界面时，取最新一帧未经校正的数据检查调零条件。"""
        if not self.px:
            slots = tuple(m.slot for m in frame.modules)
            if slots != self.slots:
                self.reset()
                self.slots = slots
                for slot in slots:
                    self.scope.addItem(f"槽位 {slot:02d}", slot)
        if self.samples is None:
            return
        t = frame.timestamp_ns
        if not self.demo and t < self.started:
            return
        if self.samples and t - self.samples[-1].timestamp_ns > 200_000_000:
            self.cancel("采样不连续，未调零")
            return
        self.samples.append(frame)
        if t - self.samples[0].timestamp_ns < 600_000_000:
            return
        if len(self.samples) < 10:
            self.cancel("有效样本不足，未调零")
            return
        try:
            values = offsets(self.samples, self.scope.currentData(), check=not self.demo)
        except (ValueError, KeyError) as exc:
            self.cancel(f"未调零 · {exc}")
            return
        self.samples = None
        if self.hardware:
            if not reader or reader.stop.is_set() or not reader.is_alive() or not self.ready:
                self.cancel("设备不可用，未调零")
                return
            self.baseline.clear()
            self.waiting = True
            self.message = "正在执行硬件调零，等待设备确认并恢复采集…"
            reader.zero_requested.set()
        else:
            self.baseline.update(values)
            self.message = "软件调零已生效 · 只影响本次显示"
        self.changed.emit()
        self.update_buttons()
