"""在无硬件环境下测试已安装的命令、旧版语法和串口选择逻辑。"""
import csv
import io
import json
import struct
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from paxini_sdk.cli.main import main
from test_sdk import HALT, PUSH, SAMPLE, START, STOP, VERSION, board, push, reg, wire

VERSION_QUERY = (bytes.fromhex("AA557F0701D0"), VERSION)


def candidate(device):
    return SimpleNamespace(device=device, vid=0x28e9, pid=0x018a, manufacturer="GigaDevice",
                           product="GD32-CDC_ACM", description="USB", hwid="test")


class TestCLI(unittest.TestCase):
    def test_passive_list_and_ambiguous_ports(self):
        a, b, c = (candidate(f"/dev/test{i}") for i in range(3))
        c.product = "PXSR-STDOT04B"
        with patch("serial.Serial") as serial, patch("paxini_sdk.cli.main.ports", return_value=[a,b,c]):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["list"]), 0)
            self.assertEqual(out.getvalue().count("px6d 候选"), 2)
            self.assertIn("gen4 候选", out.getvalue())
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as result:
                main(["px6d", "once"])
            self.assertEqual(result.exception.code, 2)
            self.assertIn("--port", err.getvalue())
            serial.assert_not_called()

    def test_unknown_port_not_probed(self):
        other = candidate("/dev/test0")
        other.product = "unrelated"
        with patch("serial.Serial") as serial, patch("paxini_sdk.cli.main.ports", return_value=[other]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["px6d", "probe"])
            serial.assert_not_called()

    def test_auto_once(self):
        with wire([VERSION_QUERY, (bytes.fromhex("AA557F0501FA"), SAMPLE)]) as port:
            with patch("paxini_sdk.cli.main.ports", return_value=[candidate(port)]):
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main(["px6d", "once"]), 0)
                self.assertIn("v0.1.1", out.getvalue())
                self.assertIn("-0.0339", out.getvalue())

    def test_legacy_stream(self):
        with wire([VERSION_QUERY, (START, SAMPLE*3), (STOP, b"")]) as port:
            out = subprocess.check_output([sys.executable, "-m", "paxini_sdk", "px6d", port,
                                           "stream", "--seconds", ".2"], text=True, timeout=5)
            self.assertIn("接收 3 帧", out)

    def test_csv_and_no_overwrite(self):
        with TemporaryDirectory() as folder:
            output = Path(folder) / "sensor.csv"
            with wire([VERSION_QUERY, (START, SAMPLE*3), (STOP, b"")]) as port:
                args = ["px6d", "record", "-p", port, "--seconds", ".2", "-o", str(output)]
                with redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(main(args), 0)
                self.assertIn("写入 3 帧", log.getvalue())
                self.assertIn("接收 3 帧", log.getvalue())
            with output.open() as data:
                rows = list(csv.DictReader(data))
            self.assertEqual(len(rows), 3)
            self.assertGreater(int(rows[0]["timestamp_ns"]), 0)
            self.assertAlmostEqual(float(rows[0]["fx_N"]), -.03394717)
            self.assertAlmostEqual(float(rows[2]["mz_Nm"]), -.00030476)
            saved = output.read_bytes()
            with redirect_stderr(io.StringIO()), patch("serial.Serial") as serial:
                self.assertEqual(main(args), 1)
                serial.assert_not_called()
            self.assertEqual(saved, output.read_bytes())

    def test_module_record_with_positional_port(self):
        with TemporaryDirectory() as folder, wire([VERSION_QUERY, (START, SAMPLE), (STOP, b"")]) as port:
            output = Path(folder) / "force.csv"
            subprocess.check_output([sys.executable, "-m", "paxini_sdk", "px6d", port, "record",
                                     "--output", str(output), "--seconds", ".2"], timeout=5)
            self.assertEqual(len(output.read_text().splitlines()), 2)

    def test_no_samples(self):
        with TemporaryDirectory() as folder, wire([VERSION_QUERY, (START, b""), (STOP, b"")]) as port:
            output = Path(folder) / "empty.csv"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(["px6d", "record", "-p", port, "-o", str(output),
                                       "--seconds", ".1"]), 1)
            self.assertIn("没有收到有效数据", err.getvalue())
            self.assertFalse(output.exists())

    def test_invalid_record_options_before_open(self):
        with patch("serial.Serial") as serial, redirect_stderr(io.StringIO()):
            for options in (["stream", "-o", "test.csv"], ["record", "--seconds", "0"]):
                with self.subTest(options=options), self.assertRaises(SystemExit) as result:
                    main(["px6d", *options, "--port", "/dev/test"])
                self.assertEqual(result.exception.code, 2)
            serial.assert_not_called()

    def test_installed_gen4_record(self):
        probe = [reg(0, b"V1.0.0".ljust(15, b"\0"))] + board() + [reg(0x700, bytes(56))]
        sample = push(struct.pack("<hhH", -1, 2, 300) + bytes(137*3+6))
        script = probe + board() + [(PUSH, sample*2), (HALT, b"")]
        with TemporaryDirectory() as folder, wire(script) as port:
            subprocess.check_output([str(Path(sys.executable).with_name("paxini")), "gen4", "record",
                                     "--port", port, "--seconds", ".2"], cwd=folder, timeout=5)
            path, = Path(folder).glob("gen4_*.jsonl")
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual(len(rows), 2)
            first, second = rows[0]["modules"]
            self.assertEqual([first["slot"], second["slot"]], [1, 9])
            self.assertEqual(first["force_raw"], [-1, 2, 300])
            self.assertEqual(first["force_N_per_count"], .05)
            self.assertEqual(len(second["taxels_raw"]), 2)

    def test_filter_arguments_before_serial_access(self):
        with patch("serial.Serial") as serial, redirect_stderr(io.StringIO()):
            for cmd in ("gen4 stream --filter mean", "px6d once --filter lowpass",
                        "px6d probe --filter mean", "px6d stream --window 3",
                        "px6d stream --filter mean --window 0", "px6d record --filter mean --cutoff 4",
                        "px6d record --filter lowpass --window 5", "px6d stream --filter lowpass --cutoff 500"):
                with self.subTest(cmd=cmd), self.assertRaises(SystemExit) as result:
                    main([*cmd.split(), "-p", "/dev/test"])
                self.assertEqual(result.exception.code, 2)
            serial.assert_not_called()

    def test_filtered_csv_and_stream(self):
        from paxini_sdk.px6d import LowPass, MovingAverage, Wrench, crc8
        def packet(x):
            body = SAMPLE[:4] + struct.pack("<6f", *([x]*6))
            return body + bytes([crc8(body)])
        data = b"".join(packet(i) for i in range(4))
        for options, smoother in (("mean --window 2", MovingAverage(2)),
                                  ("lowpass --cutoff 10", LowPass(10))):
            script = [VERSION_QUERY, (START, data), (STOP, b"")]
            with TemporaryDirectory() as folder, wire(script) as port, redirect_stdout(io.StringIO()):
                output = Path(folder) / "test.csv"
                self.assertEqual(main(["px6d", "record", "-p", port, "--seconds", ".15",
                                       "-o", str(output), "--filter", *options.split()]), 0)
                with output.open() as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 4)
                for i, row in enumerate(rows):
                    self.assertEqual(row["filter"], options.split()[0])
                    self.assertEqual(row["sample_rate_hz"], "1000" if row["filter"] == "mean" else "1000.0")
                    self.assertEqual(row["window_samples"], "2" if row["filter"] == "mean" else "")
                    self.assertEqual(row["cutoff_hz"], "10.0" if row["filter"] == "lowpass" else "")
                    expected = smoother.update(Wrench(int(row["timestamp_ns"]), *([i]*6)))
                    for key in ("fx_N","fy_N","fz_N","mx_Nm","my_Nm","mz_Nm"):
                        self.assertEqual(float(row[key]), i)
                        self.assertAlmostEqual(float(row["filtered_"+key]), expected.fx)
            with wire(script) as port, redirect_stdout(io.StringIO()) as log:
                self.assertEqual(main(["px6d", "stream", "-p", port, "--seconds", ".15",
                                       "--filter", *options.split()]), 0)
                self.assertIn("原始  ", log.getvalue())
                self.assertIn("滤波  ", log.getvalue())
