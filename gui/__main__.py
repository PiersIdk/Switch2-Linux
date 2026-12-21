import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import theme
from .backend import Backend
from .window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("switch2-controllers")
    app.setApplicationDisplayName("Switch 2 Controllers")
    app.setDesktopFileName("switch2-controllers")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.svg"))))
    app.setStyle("Fusion")  # the same everywhere; follows the light / dark palette
    app.setPalette(theme.fixed(app.palette()))
    backend = Backend()
    window = MainWindow(backend)
    window.show()
    code = app.exec()
    backend.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
