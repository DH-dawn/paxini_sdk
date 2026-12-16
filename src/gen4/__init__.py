"""通过高速通信板读取 PX6AX GEN4 触觉阵列。"""
from .coordinates import load_coordinates
from .high_speed import HighSpeedBoard, GEN4, Module, Tactile, TouchFrame, lrc, request

__all__ = ["HighSpeedBoard", "GEN4", "Module", "Tactile", "TouchFrame", "load_coordinates", "lrc", "request"]
