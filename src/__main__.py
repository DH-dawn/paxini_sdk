"""支持通过 python -m paxini_sdk 和安装后的 paxini 命令启动程序。"""
from .cli.main import main

if __name__ == "__main__":
    raise SystemExit(main(prog="python -m paxini_sdk"))
