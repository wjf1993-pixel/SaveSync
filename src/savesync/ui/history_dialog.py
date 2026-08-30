"""历史版本对话框:列出 NAS 上的 save_*.zip,支持恢复/删除指定版本"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..config import Game, Settings
from ..webdav_client import list_remote_saves, make_client


def _parse_stamp(name: str) -> str:
    """文件名 save_2026-08-17_20-00-00-123.zip → '2026-08-17 20:00:00'"""
    fname = name.rsplit("/", 1)[-1]
    core = fname
    if core.startswith("save_"):
        core = core[5:]
    if core.endswith(".zip"):
        core = core[:-4]
    parts = core.split("_")
    if len(parts) >= 2:
        return f"{parts[0]} {parts[1][:8].replace('-', ':')}"
    return core


class HistoryDialog(QDialog):
    def __init__(self, game: Game, settings: Settings, parent=None):
        super().__init__(parent)
        self.game = game
        self.settings = settings
        self.selected_zip: str | None = None
        self._client = make_client(settings)
        self.setWindowTitle(f"历史版本 — {game.name}")
        self.setMinimumSize(440, 380)
        self._build()
        self._load()

    def _build(self):
        layout = QVBoxLayout(self)
        self.tip = QLabel("NAS 上已备份的版本(最新在前,点击选中):")
        layout.addWidget(self.tip)
        self.listw = QListWidget()
        layout.addWidget(self.listw, 1)
        btns = QHBoxLayout()
        self.btn_restore = QPushButton("恢复选中版本")
        self.btn_restore.clicked.connect(self._restore)
        self.btn_delete = QPushButton("删除选中版本")
        self.btn_delete.clicked.connect(self._delete)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.reject)
        btns.addWidget(self.btn_restore)
        btns.addWidget(self.btn_delete)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        layout.addLayout(btns)

    def _load(self):
        self.listw.clear()
        self.saves = list_remote_saves(self._client, self.game.id)
        if not self.saves:
            self.tip.setText("NAS 上还没有该游戏的备份")
            self.btn_restore.setEnabled(False)
            self.btn_delete.setEnabled(False)
            return
        for e in reversed(self.saves):
            name = str(e.get("name", ""))
            stamp = _parse_stamp(name)
            size = e.get("content_length") or e.get("size") or 0
            size_str = f"{int(size) / 1024 / 1024:.1f} MB" if size else ""
            label = f"{stamp}   {size_str}".rstrip()
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, name)
            self.listw.addItem(item)

    def _selected_name(self) -> str | None:
        it = self.listw.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _restore(self):
        name = self._selected_name()
        if not name:
            QMessageBox.information(self, "提示", "请先选中一个版本")
            return
        self.selected_zip = name
        self.accept()

    def _delete(self):
        name = self._selected_name()
        if not name:
            QMessageBox.information(self, "提示", "请先选中一个版本")
            return
        if QMessageBox.question(
            self, "删除版本", f"确定删除 NAS 上的该备份?\n{name}"
        ) != QMessageBox.Yes:
            return
        try:
            self._client.remove(name)
        except Exception as e:
            QMessageBox.warning(self, "删除失败", str(e))
            return
        self._load()
