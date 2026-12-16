"""保留 SDK 0.1 的坐标表导入路径，兼容旧版应用。"""
from .gen4.coordinates import load_coordinates

__all__ = ["load_coordinates"]
