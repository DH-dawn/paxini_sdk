"""使用 pySerial 和 Linux 伪终端测试 SDK，无需连接实体设备。"""
import math
import os
import select
import struct
import threading
import time
import unittest
from contextlib import contextmanager

from paxini_sdk import ProtocolError
from paxini_sdk.px6d import USB, command, crc8
from paxini_sdk.gen4 import HighSpeedBoard, Module, request

SAMPLE = bytes.fromhex("AA557F03310C0BBD5C7638BDFC35A23C6EE8B7BAE69C243936C89FB943")
VERSION = bytes.fromhex("AA557F070076302E312E31005B")
START = bytes.fromhex("AA557F03049F")
STOP = bytes.fromhex("AA557F0400E8")
ACK = bytes.fromhex("AA557F030000000000000000EC")
PUSH = bytes.fromhex("55AA00101700010001D8")
HALT = bytes.fromhex("55AA00101700010000D9")


def check(body):
    return body + bytes([-sum(body) % 256])


def answer(addr, data, func=3):
    return check(b'\xaa\x55\x00' + struct.pack('<BHH', func, addr, len(data)) + data)


def push(data, error=0):
    return check(b'\xaa\x56\x00' + struct.pack('<HB', len(data)+1, error) + data)


def reg(addr, value):
    if isinstance(value, int):
        value = struct.pack('<H', value)
    return request(3, addr, len(value)), answer(addr, value)


def board(mode=3):
    return [reg(0x10, (1 << 1 | 1 << 9).to_bytes(4, 'little')), reg(0x32, 135),
            reg(0x42, 2), reg(0x16, bytes([mode]))]


@contextmanager
def wire(script):
    master, slave = os.openpty()
    failures = []
    done = threading.Event()

    def simulate():
        try:
            for expected, pieces in script:
                got = b''
                while len(got) < len(expected):
                    if not select.select([master], [], [], 2)[0]:
                        raise AssertionError(f"no command {expected.hex()}, got {got.hex()}")
                    got += os.read(master, len(expected)-len(got))
                if got != expected:
                    raise AssertionError(f"{got.hex()} != {expected.hex()}")
                for part in pieces if isinstance(pieces, list) else [pieces]:
                    if part:
                        os.write(master, part)
                    if isinstance(pieces, list):
                        time.sleep(.002)
        except Exception as exc:
            failures.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=simulate, daemon=True)
    worker.start()
    try:
        yield os.ttyname(slave)
        if not done.wait(3):
            raise AssertionError("virtual device is still waiting for a command")
        if failures:
            raise failures[0]
        if select.select([master], [], [], .005)[0]:
            raise AssertionError(f"unexpected extra write: {os.read(master, 1024).hex()}")
    finally:
        os.close(slave)
        os.close(master)
        worker.join(1)


class TestPX6D(unittest.TestCase):
    def test_commands(self):
        for expected in ("AA557F0101AE", "AA557F020191", "AA557F0219D9", "AA557F03049F",
                         "AA557F0400E8", "AA557F0501FA", "AA557F0701D0", "AA557F1001EC"):
            raw = bytes.fromhex(expected)
            self.assertEqual(command(*raw[2:5]), raw)
        self.assertEqual(crc8(SAMPLE[:-1]), 0x43)
        self.assertEqual(crc8(b'123456789'), 0xF4)

    def test_manual_typo_is_rejected(self):
        bad = bytes.fromhex("AA557F030000704100000041000040400000A0400000B0410000803F7D")
        self.assertEqual(crc8(bad[:-1]), 0xe3)
        with wire([(bytes.fromhex("AA557F0501FA"), bad)]) as port, USB(port, timeout=.06) as ft:
            with self.assertRaises(TimeoutError):
                ft.read_once()
            self.assertEqual(ft.get_status().invalid, 1)

    def test_single(self):
        script = [(bytes.fromhex('AA557F0701D0'), VERSION),
                  (bytes.fromhex('AA557F0501FA'), [b'noise'+SAMPLE[:3], SAMPLE[3:]])]
        with wire(script) as port, USB(port) as ft:
            self.assertEqual(ft.get_version(), "v0.1.1")
            frame = ft.read_once()
            self.assertAlmostEqual(frame.fx, -.03394717)
            self.assertAlmostEqual(frame.mz, -.00030476)
            self.assertGreater(frame.timestamp_ns, 0)

    def test_stream(self):
        bad = SAMPLE[:-1] + b'\0'
        with wire([(START, [ACK[:6], ACK[6:]+bad+SAMPLE[:2], SAMPLE[2:]+SAMPLE]),
                   (STOP, b'')]) as port, USB(port) as ft:
            with ft.streaming(freq=1000):
                with self.assertRaises(RuntimeError):
                    ft.read_once()
                one, two = ft.read(), ft.read()
                self.assertGreaterEqual(two.timestamp_ns, one.timestamp_ns)
                self.assertEqual(ft.get_latest(), two)
                self.assertIsNone(ft.get_latest(max_age=0))
                self.assertEqual(ft.get_status().received, 2)
                self.assertGreaterEqual(ft.get_status().invalid, 1)
                self.assertGreater(ft.get_frequency(), 0)
            self.assertFalse(ft.get_status().streaming)

    def test_overflow(self):
        with wire([(START, SAMPLE*100), (STOP, b'')]) as port, USB(port, queue_size=3) as ft:
            ft.start_stream()
            until = time.monotonic()+.5
            while ft.get_status().received < 100 and time.monotonic() < until:
                time.sleep(.002)
            self.assertEqual(ft.get_status().dropped, 97)
            self.assertEqual(ft.get_status().queued, 3)

    def test_invalid_values(self):
        for val in (math.nan, 998., math.inf):
            payload = SAMPLE[:4] + struct.pack('<6f', *([val]*6))
            with wire([(START, payload+bytes([crc8(payload)])), (STOP, b'')]) as port, USB(port) as ft:
                ft.start_stream()
                with self.assertRaises(ProtocolError):
                    ft.read()
                self.assertEqual(ft.get_status().received, 0)

    def test_explicit_zero(self):
        with wire([(bytes.fromhex("AA557F1001EC"), bytes.fromhex("AA557F100000000000000000E2"))]) as p, USB(p) as ft:
            with self.assertRaises(ValueError):
                ft.zero()
            ft.zero(confirm=True)

    def test_timeout_and_guards(self):
        with wire([(START, b''), (STOP, b'')]) as port, USB(port, timeout=.08) as ft:
            with self.assertRaises(ValueError):
                ft.start_stream(freq=99)
            ft.start_stream()
            with self.assertRaises(TimeoutError):
                ft.read(timeout=.3)
            self.assertIn("TimeoutError", ft.get_status().last_error)


class TestGEN4(unittest.TestCase):
    def test_golden(self):
        for addr, size, text in [(0, 15, '55AA000300000F00EF'), (0x10, 4, '55AA000310000400EA'),
                                 (0x30, 56, '55AA00033000380096'), (0x500, 6, '55AA000300050600F3')]:
            self.assertEqual(request(3, addr, size), bytes.fromhex(text))
        self.assertEqual(request(0x10, 0x17, 1, b'\1'), PUSH)
        self.assertEqual(request(0x10, 0x17, 1, b'\0'), HALT)
        self.assertEqual(request(0x17, 2, 1, b'\1'), bytes.fromhex("55AA00170200010001E6"))
        with self.assertRaises(ValueError):
            request(3, 0, 513)

    def test_discovery_and_errors(self):
        mask = (1 << 4 | 1 << 20 | 1 << 27).to_bytes(4, "little")
        with wire([reg(0, b'V1.2'.ljust(15,b'\0')), reg(0x10, mask), reg(0x38, 135),
                   reg(0x66, 25), reg(0x74, 60), reg(0x700, bytes(54)+b'\5\0')]) as p, HighSpeedBoard(p) as b:
            self.assertEqual(b.get_version(), "V1.2")
            self.assertEqual(b.discover(), (Module(4,135), Module(20,25), Module(27,60)))
            self.assertEqual(b.get_errors(), {27: 5})

    def test_single(self):
        script = board()[:3] + [reg(0x536, struct.pack('<hhH', -180, 20, 500)),
                                reg(0x2200, bytes.fromhex('80 7F FF 00 FF 00')), reg(0x712, 0)]
        with wire(script) as port, HighSpeedBoard(port) as b:
            m = b.read_once(slot=9)[9]
            self.assertEqual(m.force_n, (-9., 1., 25.))
            self.assertEqual(m.taxels_raw, ((-128,127,255), (0,-1,0)))
            self.assertEqual(m.taxels_n[0][2], 25.5)

    def test_multichannel(self):
        data = struct.pack('<hhH', -199, 11, 300) + b'\x01\x80\xf0'*135
        data += struct.pack('<hhH', 11, -12, 500) + b'\x03\xfc\x80'*2
        frame = push(data)
        bad = frame[:-1] + bytes([frame[-1]^1])
        ack = answer(0x17, b'\0', 0x10)
        script = board() + [(PUSH, [ack+b'junk'+bad+frame[:4],frame[4:100],frame[100:]+frame]), (HALT,b'')]
        with wire(script) as port, HighSpeedBoard(port) as b, b.streaming():
            for _ in range(2):
                out = b.read()
                self.assertEqual(out[1].force_raw, (-199, 11, 300))
                self.assertEqual(len(out[1].taxels_raw), 135)
                self.assertEqual(out[9].taxels_raw[1], (3,-4,128))
                with self.assertRaises(KeyError):
                    out[2]
            self.assertEqual(b.get_status().invalid, 1)

    def test_gen4_stop_then_immediate_query(self):
        frame = push(bytes(12))
        ack = answer(0x17, b'\0', 0x10)
        script = board(1) + [(PUSH, frame), (HALT, [frame, ack[:4], ack[4:]]),
                             reg(0x700, bytes(56))]
        with wire(script) as port, HighSpeedBoard(port) as dev:
            with dev.streaming():
                dev.read()
            self.assertEqual(dev.get_errors(), {})
            self.assertEqual(dev.get_status().received, 1)

    def test_gen4_stop_rejection(self):
        ack = answer(0x17, b'\1', 0x10)
        script = board(1) + [(PUSH, push(bytes(12))), (HALT, [ack[:4], ack[4:]])]
        with wire(script) as port, HighSpeedBoard(port) as dev:
            dev.start_stream()
            dev.read()
            with self.assertRaisesRegex(ProtocolError, "stop rejected"):
                dev.stop_stream()
            self.assertFalse(dev.get_status().streaming)

    def test_selective_modes(self):
        for mode, data in [(1, bytes(12)), (2, b'\0\0\x80'*137)]:
            with wire(board(mode)+[(PUSH,push(data)),(HALT,b'')]) as port, HighSpeedBoard(port) as b, b.streaming():
                out = b.read()
                self.assertEqual(out[9].force_raw is None, mode == 2)
                self.assertEqual(len(out[9].taxels_raw), 0 if mode == 1 else 2)

    def test_board_error(self):
        with wire(board(1)+[(PUSH,push(bytes(12),1)),(HALT,b'')]) as port, HighSpeedBoard(port) as b, b.streaming():
            with self.assertRaises(ProtocolError):
                b.read()

    def test_no_modules(self):
        with wire([reg(0x10, bytes(4))]) as port, HighSpeedBoard(port) as b:
            with self.assertRaises(ProtocolError):
                b.start_stream()

    def test_mode_and_calibration(self):
        script = [(bytes.fromhex('55AA00101600010003D7'),answer(0x16,b'\0',0x10)),reg(0x16,b'\3'),
                  (bytes.fromhex('55AA00170200010001E6'),answer(2,b'\1',0x17))]
        with wire(script) as port, HighSpeedBoard(port) as b:
            b.set_mode(3)
            with self.assertRaises(ValueError):
                b.zero()
            with self.assertRaises(ProtocolError):
                b.zero(confirm=True)

    def test_simultaneous_independent_ports(self):
        with wire([(START,SAMPLE),(STOP,b'')]) as p1, wire(board(1)+[(PUSH,push(bytes(12))),(HALT,b'')]) as p2:
            with USB(p1) as ft, HighSpeedBoard(p2) as board2, ft.streaming(), board2.streaming():
                self.assertAlmostEqual(ft.read().fx, -.03394717)
                self.assertEqual(board2.read()[9].force_raw, (0,0,0))


class TestTools(unittest.TestCase):
    def test_rate_command(self):
        cmd = bytes.fromhex('AA557F0219D9')
        with wire([(cmd, cmd)]) as port, USB(port) as ft:
            ft.set_report_frequency(100)
            for bad in (0, 39, 1004):
                with self.assertRaises(ValueError):
                    ft.set_report_frequency(bad)

    def test_restart_transition(self):
        with wire([(START, SAMPLE), (STOP, bytes.fromhex("AA557F04000000000000000084")),
                   (START, ACK + SAMPLE), (STOP, b'')]) as port, USB(port) as ft:
            for _ in range(2):
                with ft.streaming():
                    ft.read()
                    self.assertEqual(ft.get_status().received, 1)
                self.assertFalse(ft.get_status().streaming)

    def test_gen4_cli(self):
        import subprocess
        import sys
        script = [reg(0, b'V1.0.0'.ljust(15,b'\0'))] + board() + [reg(0x700, bytes(56))]
        with wire(script) as port:
            out = subprocess.check_output([sys.executable, '-m','paxini_sdk','gen4',port,'probe'],
                                          text=True, timeout=5)
            self.assertIn('slot=1, count=135',out)

    def test_coordinates(self):
        from paxini_sdk.gen4 import load_coordinates
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from zipfile import ZipFile
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'sample.xlsx'
            with ZipFile(path, 'w') as book:
                book.writestr('xl/worksheets/sheet1.xml',
                              '<sheetData><row/><row><c r="A2"><v>1</v></c><c r="B2"><v>1.2</v></c>'
                              '<c r="C2"><v>-1</v></c><c r="D2"><v>3</v></c></row></sheetData>')
            self.assertEqual(load_coordinates(path, expected_count=1), ((1.2,-1.,3.),))
            with self.assertRaises(ValueError):
                load_coordinates(path, expected_count=2)

    def test_gen4_bad_length_resync(self):
        with wire(board(1)+[(PUSH,b'\xaa\x56\0\xff\xff'+push(bytes(12))),(HALT,b'')]) as port:
            with HighSpeedBoard(port) as b, b.streaming():
                self.assertEqual(len(b.read().modules),2)
                self.assertEqual(b.get_status().invalid,1)
