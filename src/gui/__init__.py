"""可选的 Qt 监视器。仅导入 SDK 时不会加载 Qt。"""


def run(*, demo=False, coordinates=None):
    import signal
    import sys
    try:
        from PySide6.QtWidgets import QApplication
        from .window import Monitor
    except ImportError as exc:
        print(f"无法加载 Qt GUI ({exc})。请在项目目录运行 python -m pip install -e '.[gui]'",
              file=sys.stderr)
        return 1
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    window = Monitor(demo=demo, coordinates=coordinates)
    signal.signal(signal.SIGINT, lambda *_: window.close())
    app.aboutToQuit.connect(window.stop_all)
    window.show()
    return app.exec()
