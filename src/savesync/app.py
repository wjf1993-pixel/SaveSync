"""应用入口"""

import sys

from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from . import __version__
from .ui.main_window import MainWindow


def _app_icon() -> QIcon | None:
    """从 exe 自身提取窗口/任务栏图标(32×32,任务栏标准尺寸)。

    注意:资源管理器显示的文件图标由 --icon 嵌入的 .ico 决定,
    但运行时任务栏/标题栏图标是另一回事 —— 必须显式 setWindowIcon,
    否则 Windows 显示默认窗口样式。打包后 sys.executable 即 exe 自身。
    """
    try:
        from .metadata import extract_icon

        img = extract_icon(sys.executable)
        if img is None:
            return None
        qimg = QImage(
            img.tobytes("raw", "RGBA"),
            img.width,
            img.height,
            img.width * 4,
            QImage.Format_RGBA8888,
        )
        return QIcon(QPixmap.fromImage(qimg))
    except Exception:
        return None


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SaveSync")
    app.setOrganizationName("SaveSync")
    icon = _app_icon()
    if icon:
        app.setWindowIcon(icon)
    win = MainWindow()
    win.setWindowTitle(f"SaveSync v{__version__} — 游戏存档云同步")
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
