"""从本地读取厂商提供的 GEN4 三维坐标表，安装包不附带表格。"""
import math
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile


def load_coordinates(path: str | Path, *, expected_count: int) -> tuple[tuple[float, float, float], ...]:
    """读取可信厂商提供的 XLSX 文件中首张工作表的 A 至 D 列，测点编号从 1 开始。"""
    with ZipFile(path) as book:
        sheet = 'xl/worksheets/sheet1.xml'
        if book.getinfo(sheet).file_size > 4_000_000:
            raise ValueError("unexpectedly large GEN4 coordinate sheet")
        rows = ElementTree.fromstring(book.read(sheet)).findall('.//{*}row')
    result = []
    for number, row in enumerate(rows[1:], 1):
        cells = list(row)[:4]
        if (len(cells) != 4 or any(c.get('r') != f'{col}{number+1}' or c.get('t','n') != 'n'
                                  for col, c in zip('ABCD', cells))):
            raise ValueError(f"invalid GEN4 coordinate row {number+1}")
        index, x, y, z = (float(c.findtext('{*}v', 'nan')) for c in cells)
        if index != number or not all(map(math.isfinite, (x,y,z))):
            raise ValueError(f"invalid index/coordinate at taxel {number}")
        result.append((x, y, z))
    if len(result) != expected_count or not result:
        raise ValueError(f"sheet contains {len(result)} taxels, expected {expected_count}")
    return tuple(result)
