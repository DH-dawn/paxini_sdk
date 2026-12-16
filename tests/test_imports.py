"""测试 SDK 公共接口、旧版兼容性以及读写设备前的参数校验。"""
import subprocess
import sys
import unittest
from unittest.mock import patch

from paxini_sdk import GEN4, PX6D, Wrench, load_coordinates
from paxini_sdk.coordinates import load_coordinates as legacy_coordinates
from paxini_sdk.gen4 import HighSpeedBoard
from paxini_sdk.gen4.high_speed import GEN4 as LegacyBoard
from paxini_sdk.gen4.coordinates import load_coordinates as gen4_coordinates
from paxini_sdk.px6d import USB, SUPPORTED_PROTOCOLS, Protocol
from paxini_sdk.px6d.usb import PX6D as LegacyUSB, Wrench as USBWrench


class TestLayout(unittest.TestCase):
    def test_public_imports(self):
        self.assertIs(USB, PX6D)
        self.assertIs(Wrench, USBWrench)
        self.assertIs(HighSpeedBoard, GEN4)
        self.assertIs(HighSpeedBoard, LegacyBoard)
        self.assertIs(USB, LegacyUSB)
        self.assertIs(load_coordinates, gen4_coordinates)
        self.assertIs(load_coordinates, legacy_coordinates)

    def test_primary_driver_names(self):
        import paxini_sdk
        for driver, expected in ((USB, "USB"), (HighSpeedBoard, "HighSpeedBoard")):
            with self.subTest(name=expected):
                self.assertEqual(driver.__name__, expected)
                self.assertIs(getattr(paxini_sdk, expected), driver)
                self.assertFalse(driver("test").get_status().connected)

    def test_legacy_package_names(self):
        from paxini_sdk.px6d import PX6D as OldUSB
        from paxini_sdk.gen4 import GEN4 as OldBoard
        self.assertIs(OldUSB, USB)
        self.assertIs(OldBoard, HighSpeedBoard)
        self.assertIs(OldUSB("test", protocol="usb").protocol, Protocol.USB)

    def test_old_and_explicit_usb(self):
        self.assertEqual(SUPPORTED_PROTOCOLS, (Protocol.USB,))
        self.assertIs(PX6D("test").protocol, Protocol.USB)
        for name in ("USB", "usb", Protocol.USB):
            self.assertIs(USB("test", protocol=name).protocol, Protocol.USB)

    @patch("serial.Serial")
    def test_reserved_protocols_never_open_any_port(self, serial):
        for name in ("rs485", "RS-485", "CAN", "CAN-FD", "canfd", "CAN_FD", Protocol.CAN):
            with self.subTest(name=name), self.assertRaises(NotImplementedError):
                PX6D("test", protocol=name).connect()
        for name in (None, "", "ubs", "can0"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                PX6D("test", protocol=name).connect()
        serial.assert_not_called()

    def test_cli_reports_reserved_protocol(self):
        result = subprocess.run([sys.executable, "-m", "paxini_sdk", "px6d", "can0",
                                 "probe", "--protocol", "can"], text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("仅预留接口", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
