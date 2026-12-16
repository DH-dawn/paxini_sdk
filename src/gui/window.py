"""分别显示 USB 六维力传感器和触觉传感器的独立监视面板。"""
import sys
from pathlib import Path
from time import monotonic, monotonic_ns
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from PySide6.QtCore import QPointF, QProcess, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import ports
from ..cli import gen4, px6d
from ..gen4 import load_coordinates
from .acquisition import Reader
from .calibration import corrected
from .filter_bar import FilterBar
from .permissions import grant_command, serial_node
from .plots import AXES, RAMP, TaxelMap, Trace, WINDOW
from .zero_bar import Selector, ZeroBar

STYLE = """
QWidget { font-family: "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
          font-size: 13px; color: #192b45; }
QWidget#root { background: #f1f5fa; }
QFrame#header { background: white; border-bottom: 1px solid #dee5ef; }
QFrame#panel { background: white; border: 1px solid #dce4ef; border-radius: 15px; }
QFrame#metrics { background: #f5f8fc; border-radius: 10px; }
QFrame#rule { background: #e6ebf2; }
QLabel { background: transparent; }
QLabel#brand { font: bold 22px "DejaVu Sans"; letter-spacing: -1px; }
QLabel#title { font-size: 17px; font-weight: 600; }
QLabel#model { font: bold 21px "DejaVu Sans"; }
QLabel#number { font: bold 18px "DejaVu Sans"; }
QLabel#muted { color: #657891; font-size: 12px; }
QLabel#chip { border-radius: 11px; padding: 3px 11px; font-weight: 600; font-size: 12px; }
QComboBox, QPushButton { border: 1px solid #d5dfec; background: white;
                        border-radius: 7px; padding: 5px 13px; min-height: 22px; }
QComboBox { padding: 5px 9px; }
QComboBox::drop-down { border: none; width: 28px; }
QComboBox QLineEdit { background: transparent; color: #324660; border: 0; }
QComboBox QAbstractItemView { background: white; color: #23354b; selection-background-color: #dbeafe;
                              selection-color: #193a82; }
QPushButton { font-weight: 600; }
QPushButton:hover, QComboBox:hover { background: #f5f9ff; border-color: #91afe1; }
QPushButton:pressed { background: #e2ebfd; }
QPushButton#primary { background: #2264e5; color: white; border-color: #2264e5; }
QPushButton#primary:hover { background: #154fc6; }
QPushButton:checked { background: #fff5de; border-color: #f2d998; color: #965900; }
QWidget#filters QPushButton:checked { background: #e9f1ff; border-color: #95b8ff; color: #164fb7; }
QPushButton:disabled, QComboBox:disabled { color: #8190a6; background: #f6f8fb; border-color: #e4eaf2; }
QScrollArea, QWidget#slots { border: none; background: white; }
QScrollBar:vertical { width: 9px; background: #f5f8fc; }
QScrollBar::handle:vertical { background: #cdd9ea; min-height: 32px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { color: white; background: #192b45; padding: 6px; }
"""


def label(value, name=""):
    item = QLabel(value)
    if name == "chip":
        item.setFixedHeight(26)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(name)
    return item


def box(layout, margin=0, gap=10):
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return layout


def frame(name):
    f = QFrame()
    f.setObjectName(name)
    return f


def rule(vertical=False):
    bar = frame("rule")
    if vertical:
        bar.setFixedWidth(1)
    else:
        bar.setFixedHeight(1)
    return bar


def chip(widget, title, state):
    colors = {"idle": ("#eef2f7", "#61738b"), "live": ("#def7ed", "#067256"),
              "warning": ("#fff1d3", "#995404"), "error": ("#fee8e8", "#be3434"),
              "demo": ("#eae9ff", "#5741bd")}
    bg, fg = colors[state]
    widget.setText("●  " + title)
    widget.setStyleSheet(f"background:{bg}; color:{fg};")


def symbol(kind):
    pix = QPixmap(76, 76)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor({"logo": "#2264e5", "px6d": "#eaf1ff", "gen4": "#dff6f2"}[kind]))
    p.drawRoundedRect(0, 0, 76, 76, 19, 19)
    if kind == "gen4":
        p.setBrush(QColor("#009581"))
        for i in range(9):
            p.drawEllipse(QPointF(22+16*(i%3), 22+16*(i//3)), 5, 5)
    else:
        pen = QPen(QColor("white" if kind == "logo" else "#2264e5"), 5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        if kind == "logo":
            pts = [(11,40), (23,40), (32,17), (43,58), (52,34), (65,34)]
        else:
            pts = [(17,51), (38,39), (59,51)]
            p.drawLine(38, 39, 38, 15)
            for x,y in (pts[0], pts[2], (38,15)):
                p.drawEllipse(QPointF(x,y), 3, 3)
        p.drawPolyline(QPolygonF([QPointF(*xy) for xy in pts]))
    p.end()
    pix.setDevicePixelRatio(2)
    return pix


class Slot(QWidget):
    def __init__(self, slot):
        super().__init__()
        self.setMinimumHeight(140)
        row = box(QHBoxLayout(self), gap=16)
        self.array = TaxelMap()
        row.addWidget(self.array, 6)
        details = box(QVBoxLayout(), gap=4)
        row.addLayout(details, 5)
        title = box(QHBoxLayout())
        title.addWidget(label(f"槽位 {slot:02d}", "title"))
        self.count = label("", "muted")
        title.addStretch()
        title.addWidget(self.count)
        details.addLayout(title)
        self.values = []
        for axis, color in zip("xyz", AXES):
            line = box(QHBoxLayout())
            key = label(f"●   合力 F{axis}")
            key.setStyleSheet(f"color: {color}; font-weight: 600;")
            line.addWidget(key)
            line.addStretch()
            value = label("—", "number")
            line.addWidget(value)
            line.addWidget(label("N", "muted"))
            self.values.append(value)
            details.addLayout(line)
        details.addWidget(rule())
        self.peak = label("", "muted")
        self.peak.setToolTip("峰值取当前帧内最大的测点 |Fz|。非零点为任一轴计数非零的测点。")
        details.addWidget(self.peak)

    def feed(self, module, coords, ceiling, original=None):
        self.array.set_frame(module, coords, ceiling, original)
        raw = module.taxels_raw
        mode = f"{len(raw)} 点 · {'坐标' if coords else '序号'}" if raw else "仅合力"
        self.count.setText(mode + (" · 已调零" if original else ""))
        for widget, value in zip(self.values, module.force_n or (None,)*3):
            widget.setText("—" if value is None else f"{value:.2f}")
        if raw:
            peak = max(abs(p[2]) for p in raw)*module.taxel_scale
            self.peak.setText(f"测点峰值 {peak:.2f} N    非零点 {sum(any(p) for p in raw)}")
        else:
            self.peak.setText("当前模式未回传测点")


class TactileView(QWidget):
    def __init__(self, path=None):
        super().__init__()
        self.path = path
        self.cache = {}
        self.slots = {}
        self.latest = None
        layout = box(QVBoxLayout(self), gap=8)
        legend = box(QHBoxLayout(), gap=7)
        legend.addWidget(label("测点 |Fz|"))
        legend.addWidget(label("0", "muted"))
        ramp = frame("gradient")
        ramp.setFixedHeight(8)
        stops = ", ".join(f"stop:{i/(len(RAMP)-1):.3f} {color}" for i,color in enumerate(RAMP))
        ramp.setStyleSheet(f"background:qlineargradient(x1:0,y1:0,x2:1,y2:0,{stops}); border-radius:4px;")
        legend.addWidget(ramp, 1)
        self.ceiling = label("— N", "muted")
        legend.addWidget(self.ceiling)
        self.open = QPushButton("载入坐标")
        self.open.clicked.connect(self.pick_coordinates)
        legend.addSpacing(8)
        legend.addWidget(self.open)
        layout.addLayout(legend)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        container.setObjectName("slots")
        self.rows = box(QVBoxLayout(container), gap=8)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        self.empty = label("等待高速板连接\n连接后将按启用槽位显示触觉阵列", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet("background: #f6f9fd; border-radius: 9px;")
        self.rows.addWidget(self.empty)
        self.note = label("", "muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.clear()

    def pick_coordinates(self):
        filename, _ = QFileDialog.getOpenFileName(self, "选择同型号模组的坐标表", "", "坐标表 (*.xlsx)")
        if filename:
            self.path = Path(filename)
            self.cache.clear()
            self.update_note()
            if self.latest:
                self.feed(self.latest, self.original)

    def update_note(self):
        if self.path is None:
            msg = "按测点序号排列  ·  悬停查看三轴力"
        elif None in self.cache.values():
            msg = "坐标表无法匹配的槽位已按序号排列，请核对型号和点数"
        else:
            msg = f"XY 投影  ·  {self.path.name}" if self.cache else f"待核对坐标  ·  {self.path.name}"
        self.note.setText(msg)
        self.open.setToolTip("同一张表将用于所有点数相符的槽位，请确认模组型号一致。")

    def coordinates(self, count):
        if not count or self.path is None:
            return None
        if count not in self.cache:
            try:
                self.cache[count] = load_coordinates(self.path, expected_count=count)
            except (OSError, ValueError, KeyError, ParseError, BadZipFile, RuntimeError):
                self.cache[count] = None
            self.update_note()
        return self.cache[count]

    def clear(self):
        self.latest = None
        self.original = None
        while self.rows.count() > 1:
            self.rows.takeAt(1).widget().deleteLater()
        self.slots.clear()
        self.cache.clear()
        self.empty.show()
        self.ceiling.setText("— N")
        self.update_note()

    def feed(self, sample, original=None):
        if tuple(self.slots) != tuple(m.slot for m in sample.modules):
            self.clear()
            self.empty.hide()
            for m in sample.modules:
                if self.slots:
                    self.rows.addWidget(rule())
                self.slots[m.slot] = Slot(m.slot)
                self.rows.addWidget(self.slots[m.slot], 1)
        self.latest = sample
        self.original = original
        peak = max((max((abs(p[2]) for p in m.taxels_raw), default=0)*m.taxel_scale
                    for m in sample.modules), default=0)
        ceiling = next(x for x in (1, 2, 5, 10, 20, 30, max(30,peak)) if x >= peak)
        self.ceiling.setText(f"{ceiling:g} N")
        for m in sample.modules:
            raw = original[m.slot] if original else m
            self.slots[m.slot].feed(m, self.coordinates(len(m.taxels_raw)), ceiling,
                                    raw if raw is not m else None)


class Panel(QFrame):
    def __init__(self, kind, demo, coordinates):
        super().__init__()
        self.setObjectName("panel")
        self.kind = kind
        self.reader = None
        self.last = 0
        self.connected = False
        self.demo = demo
        px = kind == "px6d"
        layout = box(QVBoxLayout(self), 20, 13)
        title = box(QHBoxLayout())
        icon = label("")
        icon.setPixmap(symbol(kind))
        title.addWidget(icon)
        title.addWidget(label(kind.upper(), "model"))
        title.addWidget(label("六维力传感器" if px else "多路触觉传感器"))
        title.addStretch()
        self.state = label("", "chip")
        title.addWidget(self.state)
        layout.addLayout(title)
        inputs = box(QHBoxLayout())
        self.port = Selector()
        self.port.setEditable(True)
        self.port.setInsertPolicy(Selector.InsertPolicy.NoInsert)
        self.port.lineEdit().setPlaceholderText("选择或输入串口路径")
        self.port.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        inputs.addWidget(self.port, 1)
        self.authorizing = None
        self.auth = QProcess(self)
        self.auth.finished.connect(self.auth_finished)
        self.auth.errorOccurred.connect(self.auth_error)
        self.grant = QPushButton("授权串口")
        self.grant.setToolTip("通过系统认证，临时允许当前用户读写所选 USB 串口。重新插拔后可能需要再次授权。")
        self.grant.setVisible(not demo and sys.platform == "linux")
        self.grant.clicked.connect(self.grant_port)
        inputs.addWidget(self.grant)
        self.button = QPushButton("连接设备")
        self.button.setObjectName("primary")
        self.button.setMinimumWidth(106)
        inputs.addWidget(self.button)
        layout.addLayout(inputs)
        metrics = frame("metrics")
        cells = box(QHBoxLayout(metrics), 10, 4)
        self.numbers = []
        for name in ("接收频率  Hz", "接收帧数", "队列溢出", "无效帧"):
            if self.numbers:
                cells.addWidget(rule(True))
            col = box(QVBoxLayout(), gap=2)
            for item in (label("—", "number"), label(name, "muted")):
                item.setAlignment(Qt.AlignmentFlag.AlignCenter)
                col.addWidget(item)
            self.numbers.append(col.itemAt(0).widget())
            cells.addLayout(col, 1)
        layout.addWidget(metrics)
        if px:
            self.filters = FilterBar()
            self.filters.setObjectName("filters")
            layout.addWidget(self.filters)
            self.traces = Trace(), Trace(torque=True)
            self.filters.changed.connect(self.clear_plots)
            for plot in self.traces:
                self.filters.overlay.toggled.connect(plot.set_overlay)
            layout.addWidget(self.traces[0], 1)
            layout.addWidget(rule())
            layout.addWidget(self.traces[1], 1)
        else:
            self.touch = TactileView(coordinates)
            layout.addWidget(self.touch, 1)
        layout.addWidget(rule())
        self.zero = ZeroBar(kind, demo)
        self.zero.changed.connect(self.clear_plots)
        layout.addWidget(self.zero)
        self.info = label("", "muted")
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(22)
        layout.addWidget(self.info)
        self.reset()
        self.port.currentTextChanged.connect(self.port_changed)
        if demo:
            chip(self.state, "模拟", "demo")
            self.port.hide()
            self.button.hide()
            self.info.setText("模拟六轴波形   ·   最近 6 秒" if px else "模拟双模组   ·   合力 + 分布力")

    def refresh(self, found):
        if self.reader or self.demo or self.authorizing:
            return
        match = px6d.matches if self.kind == "px6d" else gen4.matches
        candidates = [p.device for p in found if match(p)]
        others = [p.device for p in found if not px6d.matches(p) and not gen4.matches(p)
                  and not p.device.startswith("/dev/ttyS")]
        self.port.clear()
        self.port.addItems(candidates+others)
        self.port.setCurrentIndex(0 if len(candidates)==1 else -1)
        self.port_changed()

    def port_changed(self):
        if self.reader or self.demo or self.authorizing:
            return
        port = self.port.currentText().strip()
        self.grant.setEnabled(bool(port))
        chip(self.state, "未连接", "idle")
        self.info.setStyleSheet("")
        self.info.setToolTip("")
        self.info.setText("已选择串口，等待连接" if port else "选择串口后连接设备")
        if port and not self.grant.isHidden():
            try:
                node = serial_node(port)
            except (ValueError, OSError, RuntimeError):
                return  # 手动输入的端口即使不支持界面授权，也可能已有采集权限。
            if not node.accessible():
                chip(self.state, "待授权", "warning")
                self.info.setText(f"当前用户无权读写 {node.path}，请点击「授权串口」")

    def grant_port(self):
        if self.reader or self.authorizing or self.grant.isHidden():
            return
        try:
            node = serial_node(self.port.currentText().strip())
            if node.accessible():
                self.reset()
                self.info.setText(f"{node.path} 已有读写权限，可直接连接")
                return
            program, args = grant_command(node)
        except OSError:
            self.reset("无法访问串口，请检查接线并刷新串口")
            return
        except (ValueError, RuntimeError) as exc:
            self.reset(str(exc))
            return
        self.reset()
        self.authorizing = node
        self.port.setEnabled(False)
        self.grant.setEnabled(False)
        self.button.setEnabled(False)
        chip(self.state, "授权中", "warning")
        self.info.setText(f"请在系统认证窗口确认对 {node.path} 的临时读写授权")
        self.auth.start(program, args)

    def auth_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.authorizing = None
            self.reset("无法启动系统认证，请检查 pkexec")

    def auth_finished(self, code, status):
        target, self.authorizing = self.authorizing, None
        detail = bytes(self.auth.readAllStandardError()).decode(errors="replace").strip()
        if status != QProcess.ExitStatus.NormalExit:
            self.reset("系统认证进程已中断")
        elif code == 126:
            self.reset()
            self.info.setText("已取消授权")
        elif code:
            self.reset("授权失败，请从本机桌面终端运行 paxini gui 并检查系统认证服务")
            self.info.setToolTip(detail or self.info.text())
        else:
            try:
                current = serial_node(self.port.currentText().strip())
            except (OSError, ValueError, RuntimeError):
                current = None
            if current != target:
                self.reset("串口已断开或更换，请刷新串口后重试")
            elif not current.accessible():
                self.reset("授权后仍无读写权限，请检查串口权限")
            else:
                self.reset()
                self.info.setText(f"{current.path} 临时授权成功，请点击「连接设备」")

    def reset(self, error=""):
        self.reader = None
        self.last = 0
        self.connected = False
        self.port.setEnabled(True)
        self.grant.setEnabled(bool(self.port.currentText().strip()))
        self.button.setEnabled(True)
        self.button.setText("连接设备")
        self.button.setToolTip("读取设备信息并开始实时采集")
        chip(self.state, "异常" if error else "未连接", "error" if error else "idle")
        for n in self.numbers:
            n.setText("—")
        self.zero.reset()
        self.clear_plots()
        self.info.setText(error or "等待连接")
        self.info.setToolTip(error)
        self.info.setStyleSheet("color:#bc3342;" if error else "")

    def clear_plots(self):
        if self.kind == "px6d":
            if self.filters.smoother:
                self.filters.smoother.reset()
            for plot in self.traces:
                plot.clear()
        else:
            self.touch.clear()

    def display(self, batch):
        # 用最新的原始帧检查调零稳定性，防止显示滤波掩盖实际波动。
        self.zero.observe(batch[-1], self.reader)
        if self.zero.waiting:
            return
        baseline = self.zero.baseline
        if self.kind == "px6d":
            frames = [corrected(f, baseline) for f in batch] if baseline else batch
            smoother = self.filters.smoother
            # 两条曲线共用软件零点。先逐帧滤波，再将同一批结果分别送入力和力矩图。
            filtered = [smoother.update(f) for f in frames] if smoother else None
            for plot in self.traces:
                plot.feed(filtered if smoother else frames, frames if smoother else None)
        else:
            self.touch.feed(corrected(batch[-1], baseline), batch[-1])

    def connect_port(self, port):
        self.reset()
        self.reader = Reader(self.kind, port)
        chip(self.state, "连接中", "warning")
        self.button.setText("断开连接")
        self.button.setToolTip("停止回传并释放串口")
        self.port.setEnabled(False)
        self.grant.setEnabled(False)
        self.info.setText("正在读取设备信息…")
        self.reader.start()

    def disconnect_port(self):
        if self.reader:
            self.zero.set_ready(False)
            self.reader.stop.set()
            self.button.setEnabled(False)
            chip(self.state, "停止中", "warning")

    def stats(self, hz, frames, dropped, invalid):
        for n, value in zip(self.numbers, (f"{hz:.1f}", f"{frames:,}", str(dropped), str(invalid))):
            if n.text() != value:
                n.setText(value)

    def tick(self, paused):
        reader = self.reader
        if not reader:
            return
        if not reader.is_alive():
            error = reader.error
            if "Permission denied" in error or "Errno 13" in error:
                hint = "请检查系统权限" if self.grant.isHidden() else "请点击「授权串口」后重试"
                error = f"没有权限访问 {reader.port}，{hint}"
            self.reset(error)
            return
        if reader.stop.is_set():
            return
        batch, status = reader.take()
        if batch:
            self.last = batch[-1].timestamp_ns
            if self.zero.waiting:
                self.zero.resumed()
        if not self.last:
            return
        self.stats(status.frequency_hz, status.received, status.dropped, status.invalid)
        fresh = monotonic_ns()-self.last < 500_000_000 and not status.last_error
        if batch and fresh and not paused:
            self.display(batch)
        self.zero.set_ready(fresh and not paused)
        if self.zero.waiting:
            self.connected = False
            chip(self.state, "调零中", "warning")
            self.info.setText(self.zero.message)
            return
        if fresh != self.connected:
            self.connected = fresh
            if not fresh and self.kind == "px6d" and self.filters.smoother:
                self.filters.smoother.reset()
            chip(self.state, "已连接" if fresh else "数据超时", "live" if fresh else "warning")
        mode = {1: "仅合力", 2: "仅分布力", 3: "合力 + 分布力"}.get(reader.mode)
        details = f"固件  {reader.firmware}    ·    " + (
            f"模式 {reader.mode}   {mode}" if mode else f"USB    ·    最近 {WINDOW} 秒")
        self.info.setToolTip(details)
        self.info.setText(self.zero.message or details)


class Monitor(QMainWindow):
    def __init__(self, *, demo=False, coordinates=None):
        super().__init__()
        self.demo, self.closing = demo, False
        self.setWindowTitle("PaXini 传感器监视器" + (" · 模拟数据" if demo else ""))
        self.setWindowIcon(QIcon(symbol("logo")))
        self.setStyleSheet(STYLE)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = box(QVBoxLayout(root), gap=0)
        head = frame("header")
        head.setFixedHeight(72)
        row = box(QHBoxLayout(head), gap=14)
        row.setContentsMargins(25, 0, 25, 0)
        logo = label("")
        logo.setPixmap(symbol("logo"))
        row.addWidget(logo)
        row.addWidget(label("PaXini", "brand"))
        separator = rule(True)
        separator.setFixedHeight(23)
        row.addWidget(separator)
        row.addWidget(label("传感器监视器", "title"))
        row.addStretch()
        self.summary = label("", "chip")
        row.addWidget(self.summary)
        if not demo:
            refresh = QPushButton("刷新串口")
            refresh.clicked.connect(self.scan)
            row.addWidget(refresh)
        self.pause = QPushButton("暂停显示")
        self.pause.setCheckable(True)
        self.pause.setToolTip("只冻结曲线与读数，后台采集和统计继续运行")
        self.pause.toggled.connect(self.toggle_pause)
        row.addWidget(self.pause)
        layout.addWidget(head)
        body = box(QHBoxLayout(), 20, 18)
        self.px = Panel("px6d", demo, None)
        self.gen = Panel("gen4", demo, coordinates)
        self.panels = (self.px, self.gen)
        for panel, other in ((self.px, self.gen), (self.gen, self.px)):
            panel.button.clicked.connect(lambda _, a=panel, b=other: self.toggle_device(a, b))
        body.addWidget(self.px, 11)
        body.addWidget(self.gen, 10)
        layout.addLayout(body, 1)
        screen = self.screen().availableGeometry()
        self.resize(min(1280, screen.width()-32), min(840, screen.height()-48))
        self.setMinimumWidth(1000)
        if demo:
            from . import demo as signals
            self.signals = signals
            self.start = monotonic()
            self.demo_frames = 0
            self.demo_ms = -1
            chip(self.summary, "模拟数据 · 无硬件", "demo")
            self.px.display([signals.wrench(i/1000) for i in range(-WINDOW*1000, 0)])
        else:
            self.scan()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(33)
        self.tick()

    def scan(self):
        found = ports()
        for panel in self.panels:
            panel.refresh(found)

    def toggle_device(self, panel, other):
        if panel.reader:
            panel.disconnect_port()
            return
        port = panel.port.currentText().strip()
        if not port:
            panel.reset("请选择或输入串口路径")
        elif other.reader and Path(port).resolve() == Path(other.reader.port).resolve():
            panel.reset("该串口正在由另一台设备使用")
        else:
            panel.connect_port(port)

    def toggle_pause(self, paused):
        self.pause.setText("继续显示" if paused else "暂停显示")
        self.px.filters.setEnabled(not paused)
        if paused:
            for panel in self.panels:
                panel.zero.set_ready(False)
        if not paused:
            self.px.clear_plots()

    def tick(self):
        if self.closing:
            if not self.busy():
                self.close()
            return
        paused = self.pause.isChecked()
        if self.demo:
            t = monotonic()-self.start
            self.demo_frames += 1
            end_ms = int(t*1000)
            self.px.stats(1000, end_ms+1, 0, 0)
            self.gen.stats((self.demo_frames-1)/max(t,.001), self.demo_frames, 0, 0)
            if not paused:
                if end_ms > self.demo_ms:
                    first = max(self.demo_ms+1, end_ms-2047)
                    self.px.display([self.signals.wrench(i/1000) for i in range(first, end_ms+1)])
                self.gen.display([self.signals.touch(t)])
                for panel in self.panels:
                    panel.zero.set_ready(True)
                    if panel.zero.message:
                        panel.info.setText(panel.zero.message)
            self.demo_ms = end_ms
            return
        for panel in self.panels:
            panel.tick(paused)
        count = sum(p.connected for p in self.panels)
        msg = "显示已暂停 · 采集继续" if paused else f"{count} / 2  设备在线"
        if self.summary.text() != "●  " + msg:
            chip(self.summary, msg, "warning" if paused else "live" if count else "idle")

    def stop_all(self):
        for panel in self.panels:
            panel.disconnect_port()
            if panel.authorizing:
                panel.auth.kill()

    def busy(self):
        return any(p.authorizing or (p.reader and p.reader.is_alive()) for p in self.panels)

    def closeEvent(self, event):
        self.stop_all()
        if self.busy():
            self.closing = True
            self.setEnabled(False)
            event.ignore()
        else:
            self.timer.stop()
            event.accept()
