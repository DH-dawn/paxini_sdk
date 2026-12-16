"""在无显示器环境下对可选的 Qt 监视器进行集成测试。"""
import os
import stat
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    raise unittest.SkipTest("install the gui extra to run Qt tests")

from paxini_sdk.gui.window import Monitor
from paxini_sdk.gui.permissions import SerialNode, grant_command, serial_node
from test_sdk import HALT, PUSH, SAMPLE, START, STOP, VERSION, answer, board, push, reg, wire


class TestMonitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def start(self, **options):
        with patch("paxini_sdk.gui.window.ports", return_value=[]) as scan:
            self.window = Monitor(**options)
            if options.get("demo"):
                scan.assert_not_called()
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.close)
        return self.window

    def until(self, condition, timeout=2):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(condition())

    def close(self):
        self.window.close()
        self.until(lambda: not self.window.isVisible())

    def test_preview_and_pause(self):
        with patch("serial.Serial") as serial:
            w = self.start(demo=True, coordinates=Path("nonexistent.xlsx"))
            self.assertTrue(w.px.grant.isHidden())
            self.assertTrue(w.gen.grant.isHidden())
            w.grab()
            self.assertEqual(list(w.gen.touch.slots), [5, 9])
            self.assertEqual(len(w.gen.touch.slots[5].array.points), 135)
            self.assertIn("无法匹配", w.gen.touch.note.text())
            old = w.gen.touch.latest
            w.pause.click()
            w.tick()
            self.assertIs(w.gen.touch.latest, old)
            w.pause.click()
            w.tick()
            self.assertIsNot(w.gen.touch.latest, old)
            serial.assert_not_called()

    def test_two_devices_stop_and_release(self):
        px = [(bytes.fromhex("AA557F0701D0"), VERSION), (START, SAMPLE*3), (STOP, b"")]
        probe = [reg(0, b"ADAPTER_FW02.32"), reg(0x16, b"\3")] + board()[:3] + [reg(0x700, bytes(56))]
        gen = probe + board() + [(PUSH, push(bytes(12+137*3))), (HALT, answer(0x17,b"\0",0x10))]
        w = self.start()
        with wire(px) as ft, wire(gen) as board_port:
            w.px.port.setEditText(ft)
            w.px.button.click()
            w.gen.port.setEditText(ft)
            w.gen.button.click()
            self.assertIsNone(w.gen.reader)
            self.assertIn("另一台设备", w.gen.info.text())
            w.gen.port.setEditText(board_port)
            w.gen.button.click()
            self.until(lambda: w.px.connected and w.gen.connected)
            self.assertFalse(w.px.grant.isEnabled())
            self.assertFalse(w.gen.grant.isEnabled())
            self.assertEqual(w.px.numbers[1].text(), "3")
            self.assertEqual(list(w.gen.touch.slots), [1,9])
            self.assertIsNotNone(w.px.traces[1].latest)
            readers = (w.gen.reader, w.px.reader)
            w.gen.button.click()
            self.until(lambda: w.gen.reader is None)
            self.assertTrue(w.px.connected)
            self.close()
            for reader in readers:
                self.assertFalse(reader.is_alive())
                self.assertFalse(reader.device.get_status().connected)

    def test_permission_error_recovery(self):
        w = self.start()
        w.px.port.setEditText("/dev/not-a-port")
        with patch("serial.Serial", side_effect=PermissionError(13, "Permission denied")):
            w.px.button.click()
            self.until(lambda: w.px.reader is None)
        self.assertIn("权限", w.px.info.text())
        self.assertTrue(w.px.port.isEnabled())
        self.assertTrue(w.gen.button.isEnabled())

    @unittest.skipUnless(sys.platform == "linux", "Linux ACL")
    def test_usb_serial_command(self):
        device = SimpleNamespace(st_mode=stat.S_IFCHR, st_uid=0, st_ino=42,
                                 st_rdev=os.makedev(166, 1))
        with patch("os.lstat", return_value=device), patch.object(
                Path, "resolve", return_value=Path("/dev/ttyACM1")):
            node = serial_node("/dev/serial/by-id/usb-test")
            with self.assertRaises(ValueError):
                serial_node("/dev/ttyUSB1")
            device.st_mode = stat.S_IFREG
            with self.assertRaises(ValueError):
                serial_node("/dev/ttyACM1")
        with patch("os.access", return_value=True):
            self.assertEqual(grant_command(node), ("/usr/bin/pkexec",
                ["--disable-internal-agent", "/usr/bin/setfacl", "-m",
                 f"u:{os.getuid()}:rw", "--", "/dev/ttyACM1"]))
        with patch("os.access", return_value=False), self.assertRaises(RuntimeError):
            grant_command(node)

    @unittest.skipUnless(sys.platform == "linux", "Linux ACL")
    @patch("paxini_sdk.gui.window.grant_command")
    def test_grant_preflight(self, command):
        w = self.start()
        self.assertFalse(w.px.grant.isEnabled())
        for port in ("/etc/passwd", "/dev/null", "/dev/ttyACM0;id", "/dev/ttyUSB0/../null"):
            w.px.port.setEditText(port)
            w.px.grant.click()
            self.assertIn("仅支持", w.px.info.text())
        node = SerialNode("/dev/ttyACM0", 1, 2)
        with patch("paxini_sdk.gui.window.serial_node", return_value=node), \
                patch.object(SerialNode, "accessible", return_value=True):
            w.gen.port.setEditText(node.path)
            w.gen.grant.click()
            self.assertIn("已有读写权限", w.gen.info.text())
        command.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux ACL")
    def test_grant_with_simulated_auth_agent(self):
        w = self.start()
        p = w.px
        node = SerialNode("/dev/ttyACM1", 1, 2)
        replacement = SerialNode(node.path, 3, 2)
        for code, after, access, expected in (
            (0, node, True, "授权成功"), (126, node, False, "已取消"),
            (127, node, False, "授权失败"), (0, node, False, "仍无读写权限"),
            (0, replacement, True, "更换"), (None, node, False, "无法启动"),
        ):
            cmd = (sys.executable, ["-c", f"raise SystemExit({code})"]) if code is not None else (
                "/nonexistent/pkexec", [])
            with self.subTest(expected=expected), \
                    patch("paxini_sdk.gui.window.serial_node", return_value=node) as lookup, \
                    patch.object(SerialNode, "accessible", return_value=False) as allowed, \
                    patch("paxini_sdk.gui.window.grant_command", return_value=cmd):
                p.port.setEditText(node.path)
                p.port_changed()
                self.assertIn("待授权", p.state.text())
                p.grant.click()
                self.assertFalse(p.button.isEnabled())
                self.assertFalse(p.grant.isEnabled())
                self.assertTrue(w.gen.button.isEnabled())
                p.refresh([])
                self.assertEqual(p.port.currentText(), node.path)
                lookup.return_value = after
                allowed.return_value = access
                self.until(lambda: p.authorizing is None)
                self.assertIn(expected, p.info.text())
                self.assertTrue(p.button.isEnabled() and p.grant.isEnabled() and p.port.isEnabled())
                self.assertIsNone(p.reader)

    @unittest.skipUnless(sys.platform == "linux", "Linux ACL")
    def test_close_while_authenticating(self):
        w = self.start()
        node = SerialNode("/dev/ttyACM1", 1, 2)
        cmd = (sys.executable, ["-c", "import time; time.sleep(5)"])
        with patch("paxini_sdk.gui.window.serial_node", return_value=node), \
                patch.object(SerialNode, "accessible", return_value=False), \
                patch("paxini_sdk.gui.window.grant_command", return_value=cmd):
            w.gen.port.setEditText(node.path)
            w.gen.grant.click()
            self.assertTrue(w.busy())
            self.close()
            self.assertFalse(w.busy())

    def test_display_zero_and_restore(self):
        from dataclasses import replace
        from paxini_sdk.gui.demo import touch, wrench
        w = self.start(demo=True)
        w.timer.stop()
        a, b = w.px.zero, w.gen.zero
        self.assertFalse(a.hard.isEnabled() or b.hard.isEnabled())
        b.scope.setCurrentIndex(b.scope.findData(5))
        a.soft.click()
        b.soft.click()
        raw = touch(0)
        for i in range(13):
            stamp = i * 50_000_000
            w.px.display([replace(wrench(0), timestamp_ns=stamp)])
            w.gen.display([replace(raw, timestamp_ns=stamp)])
        self.assertEqual(w.px.traces[0].latest, (0, 0, 0))
        self.assertEqual(w.px.traces[1].latest, (0, 0, 0))
        self.assertEqual(w.gen.touch.latest[5].force_raw, (0, 0, 0))
        self.assertFalse(any(any(p) for p in w.gen.touch.latest[5].taxels_raw))
        self.assertEqual(w.gen.touch.latest[9], raw[9])
        self.assertEqual(w.gen.touch.slots[5].array.original, raw[5])
        self.assertNotEqual(raw[5].force_raw, (0, 0, 0))
        a.undo.click()
        b.undo.click()
        w.px.display([wrench(0)])
        w.gen.display([raw])
        self.assertEqual(w.px.traces[0].latest[2], wrench(0).fz)
        self.assertIs(w.gen.touch.latest, raw)
        b.soft.click()
        w.pause.click()
        self.assertIsNone(b.samples)
        self.assertFalse(b.soft.isEnabled())

    def test_motion_and_incomplete_samples(self):
        from paxini_sdk.gui.calibration import corrected, offsets
        from paxini_sdk.gui.demo import touch, wrench
        from dataclasses import replace
        with self.assertRaisesRegex(ValueError, "波动"):
            offsets([wrench(0), wrench(1)])
        with self.assertRaisesRegex(ValueError, "波动"):
            offsets([touch(0), touch(1)])
        for attr, empty in (("force_raw", None), ("taxels_raw", ())):
            frame = touch(0)
            frame = replace(frame, modules=tuple(replace(m, **{attr: empty}) for m in frame.modules))
            result = corrected(frame, offsets([frame]))
            self.assertEqual(getattr(result[9], attr), empty)
        w = self.start(demo=True)
        w.gen.zero.soft.click()
        w.gen.display([touch(1)])
        w.gen.display([touch(2)])
        self.assertFalse(w.gen.zero.baseline)
        self.assertIn("不连续", w.gen.zero.message)

    def confirm_zero(self, panel, accept):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox
        results = []
        def choose():
            box = self.app.activeModalWidget()
            results.append(box.defaultButton().text())
            if accept:
                next(b for b in box.buttons()
                     if box.buttonRole(b) == QMessageBox.ButtonRole.AcceptRole).click()
            else:
                box.defaultButton().click()
        QTimer.singleShot(10, choose)
        panel.zero.hard.click()
        self.assertEqual(results, ["取消"])

    def test_hardware_zero_px_cancel_and_resume(self):
        script = [(bytes.fromhex("AA557F0701D0"), VERSION), (START, [SAMPLE]*420),
                  (STOP, b""), (bytes.fromhex("AA557F1001EC"), bytes.fromhex("AA557F100000000000000000E2")),
                  (START, SAMPLE), (STOP, b"")]
        w = self.start()
        p = w.px
        self.assertFalse(p.zero.soft.isEnabled() or p.zero.hard.isEnabled())
        with wire(script) as port:
            p.connect_port(port)
            self.until(lambda: p.connected)
            self.confirm_zero(p, False)
            self.assertIsNone(p.zero.samples)
            self.confirm_zero(p, True)
            self.assertFalse(p.zero.hard.isEnabled())
            self.until(lambda: "采集已恢复" in p.info.text(), 3)
            self.assertTrue(p.connected)
            self.assertEqual(p.numbers[1].text(), "1")
            self.assertIsNotNone(p.traces[0].latest)
            self.close()

    def test_hardware_zero_gen4_entire_board(self):
        probe = [reg(0, b"ADAPTER_FW02.32"), reg(0x16, b"\3")] + board()[:3] + [reg(0x700, bytes(56))]
        frame = push(bytes(12+137*3))
        halt = (HALT, answer(0x17, b"\0", 0x10))
        for result in (0, 1):
            script = probe + board() + [(PUSH, [frame]*410), halt,
                       (bytes.fromhex("55AA00170200010001E6"), answer(2, bytes([result]), 0x17))]
            if result == 0:
                script += board() + [(PUSH, frame), halt]
            w = self.start()
            p = w.gen
            with self.subTest(code=result), wire(script) as port:
                p.connect_port(port)
                self.until(lambda: p.connected)
                p.zero.scope.setCurrentIndex(1)
                self.assertFalse(p.zero.hard.isEnabled())
                p.zero.scope.setCurrentIndex(0)
                self.confirm_zero(p, True)
                if result:
                    self.until(lambda: p.reader is None, 3)
                    self.assertIn("硬件调零未确认", p.info.text())
                else:
                    self.until(lambda: "采集已恢复" in p.info.text(), 3)
                    self.assertEqual(list(p.touch.slots), [1, 9])
                    self.assertTrue(p.connected)
                self.close()

    def test_px_filter_batch_overlay_and_reset(self):
        from paxini_sdk.px6d import LowPass, Wrench
        w = self.start(demo=True)
        w.timer.stop()
        p, controls = w.px, w.px.filters
        self.assertFalse(hasattr(w.gen, "filters"))
        self.assertIsNone(controls.smoother)
        controls.toggle.click()
        self.assertEqual(controls.smoother.window, 5)
        controls.overlay.click()
        batch = [Wrench(i*1_000_000, *([i]*6)) for i in range(10)]
        p.display(batch[:4])
        p.display(batch[4:])
        for plot in p.traces:
            self.assertTrue(plot.overlay)
            self.assertEqual(plot.latest, (7, 7, 7))
            self.assertEqual(plot.raw_bins[-1][2], [9, 9, 9])
        w.grab()
        controls.mode.setCurrentIndex(1)
        self.assertEqual(controls.smoother.cutoff_hz, 20)
        self.assertIsNone(p.traces[0].latest)
        controls.value.setCurrentIndex(1)
        reference = LowPass(10)
        p.display(batch)
        for raw in batch:
            expected = reference.update(raw)
        self.assertEqual(p.traces[0].latest[0], expected.fx)
        w.pause.click()
        self.assertFalse(controls.isEnabled())
        w.pause.click()
        p.display(batch[-1:])
        self.assertEqual(p.traces[0].latest[0], 9)
        p.zero.baseline = {None: (1, 1, 1, 1, 1, 1)}
        p.zero.changed.emit()
        p.display(batch[-1:])
        self.assertEqual(p.traces[1].latest[0], 8)
        controls.toggle.click()
        p.display(batch)
        self.assertFalse(p.traces[0].raw_bins)
        self.assertEqual(p.traces[1].latest[0], 8)

    def test_filter_does_not_mask_unstable_zero(self):
        from paxini_sdk.px6d import Wrench
        w = self.start()
        w.timer.stop()
        p = w.px
        p.filters.toggle.click()
        p.filters.value.setCurrentIndex(4)
        p.zero.set_ready(True)
        p.zero.soft.click()
        for i in range(13):
            p.display([Wrench(p.zero.started+i*50_000_000, int(i == 8), 0, 0, 0, 0, 0)])
        self.assertIn("波动过大", p.zero.message)
        self.assertFalse(p.zero.baseline)
