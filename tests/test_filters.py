"""测试 PX6D 连续采集滤波器，无需安装可选的 Qt 组件。"""
import math
import unittest

from paxini_sdk.px6d import LowPass, MovingAverage, Wrench


def sample(i, value):
    return Wrench(i*1_000_000, *(value * k for k in (1., -2., 3., -.1, .2, -.3)))


class TestFilters(unittest.TestCase):
    def test_mean_startup_eviction_reset(self):
        avg = MovingAverage(3)
        for i, expected in enumerate((1, 1.5, 2, 3, 4)):
            raw = sample(i, i+1)
            smooth = avg.update(raw)
            self.assertEqual(smooth.timestamp_ns, raw.timestamp_ns)
            self.assertEqual(raw, sample(i, i+1))
            for a, b in zip(smooth.values, sample(i, expected).values):
                self.assertAlmostEqual(a, b)
        avg.reset()
        self.assertEqual(avg.update(sample(7, 8)), sample(7, 8))
        self.assertEqual(MovingAverage().window, 5)

    def test_independent_axes_and_sessions(self):
        for factory in (LowPass, MovingAverage):
            left, right = factory(), factory()
            baseline = Wrench(0, 5, -1, 0, 4, -3, 6)
            step = Wrench(1, 0, -1, 0, 4, -3, 6)
            self.assertEqual(left.update(baseline), baseline)
            change = left.update(step)
            self.assertEqual(change.values[1:], baseline.values[1:])
            self.assertTrue(0 < change.fx < 5)
            self.assertEqual(right.update(step), step)
            left.reset()
            self.assertEqual(left.update(step), step)

    def test_lowpass_frequency_response(self):
        for rate, cutoff, freq in ((1000, 20, 20), (1000, 100, 100), (500, 50, 50),
                                   (1000, 20, 200), (1000, 20, 1)):
            with self.subTest(rate=rate, cutoff=cutoff, signal=freq):
                lp = LowPass(cutoff, sample_rate_hz=rate)
                output = [lp.update(sample(i, math.sin(2*math.pi*i*freq/rate))).fx
                          for i in range(2*rate)]
                gain = math.sqrt(2*sum(x*x for x in output[rate:])/rate)
                if freq == cutoff:
                    self.assertAlmostEqual(gain, math.sqrt(.5), places=6)
                elif freq == 200:
                    self.assertLess(gain, .12)
                else:
                    self.assertGreater(gain, .99)

    def test_parameter_limits(self):
        for window in (False, 0, -1, 2.5):
            with self.assertRaises(ValueError):
                MovingAverage(window)
        for cutoff, rate in ((0, 1000), (-1, 20), (500, 1000), (20, 30),
                             (math.nan, 1000), (20, math.inf), (1, -2)):
            with self.assertRaises(ValueError):
                LowPass(cutoff, sample_rate_hz=rate)
