"""为手动开启的离线演示生成模拟数据。"""
from math import sin, cos, exp, pi

from ..gen4 import Tactile, TouchFrame
from ..px6d import Wrench


def wrench(t):
    # 叠加可复现的高频波动，便于对比滤波前后的曲线。
    ripple = .18*sin(2*pi*123*t) + .09*sin(2*pi*77*t)
    return Wrench(round(t * 1e9),
                  2.2*sin(t*2.6) + .25*sin(t*11) + ripple,
                  1.3*cos(t*3.1) - 2 + .24*sin(t*9) - ripple/2,
                  3.6 + 1.6*sin(t*1.7) + .4*cos(t*6) + ripple,
                  .08*cos(t*3.3) + .017*cos(11*t) + ripple/40,
                  .09*sin(t*2.3) - .1 - ripple/35,
                  .11 + .04*cos(5*t) + .02*sin(8*t) + ripple/25)


def touch(t):
    modules = []
    for slot, phase in ((5, t), (9, t+2.5)):
        x, y = 7 + 3*sin(phase), 4 + 1.3*cos(phase)
        points = []
        for i in range(135):
            a, b = i % 15 - x, i // 15 - y
            z = round((18 + 6*cos(phase)) * exp(-.10*a*a - .23*b*b))
            points.append((round(z*sin(phase)/5), round(z*cos(phase)/5), z))
        force = round(19*sin(phase)), round(25*cos(phase)), round(138+42*cos(phase))
        modules.append(Tactile(slot, force, tuple(points), .05, .1))
    return TouchFrame(round(t*1e9), tuple(modules))
