"""主窗口:游戏卡片网格 + 工具栏 + 备份/恢复任务调度"""

from pathlib import Path

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, paths
from ..backup import backup_game
from ..config import Game, GameStore, Settings
from ..process import launch_game
from ..restore import restore_game
from ..webdav_client import make_client
from .game_dialog import GameDialog
from .history_dialog import HistoryDialog
from .settings_dialog import SettingsDialog
from .worker import TaskWorker


ICON_DISPLAY = 96  # 卡片游戏图标显示尺寸(原 64 的 1.5 倍)
CARD_WIDTH = 232   # GameCard 固定宽度(与 GameCard.setFixedSize 保持一致)
GRID_SPACING = 12  # 卡片间距
GRID_MARGIN = 12   # 卡片网格四周留白


def _backup_task(game: Game, settings: Settings, force: bool, progress):
    client = make_client(settings)
    return backup_game(client, game, settings, force=force, progress=progress)


def _restore_task(game: Game, settings: Settings, confirm: bool, remote_zip, progress):
    client = make_client(settings)
    return restore_game(
        client, game, settings,
        confirm_overwrite=confirm, progress=progress, remote_zip=remote_zip,
    )


class GameCard(QWidget):
    def __init__(self, game: Game, parent=None):
        super().__init__(parent)
        self.game = game
        self.setFixedSize(CARD_WIDTH, 260)  # 原 228，随图标放大 +32
        self.setStyleSheet("GameCard { border: 1px solid #ccc; border-radius: 8px; background: #fafafa; }")
        self._build()
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(ICON_DISPLAY, ICON_DISPLAY)
        self.icon_label.setAlignment(Qt.AlignCenter)
        self._load_icon()
        layout.addWidget(self.icon_label, 0, Qt.AlignHCenter)
        self.name_label = QLabel(self.game.name)
        self.name_label.setAlignment(Qt.AlignCenter)
        self.name_label.setWordWrap(True)
        layout.addWidget(self.name_label)
        self.info_label = QLabel(self._info_text())
        self.info_label.setAlignment(Qt.AlignCenter)
        self.info_label.setWordWrap(True)
        self.info_label.setStyleSheet("color: #888; font-size: 11px;")
        layout.addWidget(self.info_label)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        layout.addWidget(self.progress)
        row1 = QHBoxLayout()
        btn_run = QPushButton("▶ 运行")
        btn_run.clicked.connect(lambda: self._run())
        btn_set = QPushButton("⚙ 设置")
        btn_set.clicked.connect(lambda: self._on_edit())
        row1.addWidget(btn_run)
        row1.addWidget(btn_set)
        layout.addLayout(row1)
        row2 = QHBoxLayout()
        btn_backup = QPushButton("☁ 备份")
        btn_backup.setToolTip("上传存档到 NAS(右键可强制备份)")
        btn_backup.clicked.connect(lambda: self._on_backup(False))
        btn_backup.setContextMenuPolicy(Qt.CustomContextMenu)
        btn_backup.customContextMenuRequested.connect(lambda _: self._on_backup(True))
        btn_restore = QPushButton("☁ 恢复")
        btn_restore.clicked.connect(lambda: self._on_restore())
        row2.addWidget(btn_backup)
        row2.addWidget(btn_restore)
        layout.addLayout(row2)
        self._buttons = [btn_run, btn_set, btn_backup, btn_restore]

    def _info_text(self) -> str:
        if self.game.last_backup_at:
            return f"上次备份: {self.game.last_backup_at[:16].replace('T', ' ')}"
        return "尚未备份"

    def _load_icon(self):
        icon_path = None
        if self.game.icon:
            p = paths.data_dir() / self.game.icon
            if p.exists():
                icon_path = p
        if icon_path is None and self.game.exe and Path(self.game.exe).exists():
            from ..metadata import save_icon

            icon_path = paths.tmp_dir() / f"card_{self.game.id}.png"
            if not save_icon(self.game.exe, icon_path):
                icon_path = None
        if icon_path and icon_path.exists():
            dpr = max(1.0, self.devicePixelRatioF())
            px = max(ICON_DISPLAY, round(ICON_DISPLAY * dpr))
            pix = QPixmap(str(icon_path)).scaled(
                px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            pix.setDevicePixelRatio(dpr)
            self.icon_label.setPixmap(pix)
        else:
            self.icon_label.setText("🎮")
            self.icon_label.setStyleSheet("font-size: 60px;")  # 原 40px，放大 1.5 倍

    def set_busy(self, stage: str, frac: float):
        self.info_label.setText(stage)
        self.info_label.setStyleSheet("color: #1677ff; font-size: 11px; font-weight: 600;")
        self.progress.setVisible(True)
        if frac < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(frac * 100))
        for b in self._buttons:
            b.setEnabled(False)

    def set_idle(self):
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self.info_label.setText(self._info_text())
        self.info_label.setStyleSheet("color: #888; font-size: 11px;")
        for b in self._buttons:
            b.setEnabled(True)

    def refresh(self):
        self.name_label.setText(self.game.name)
        self.info_label.setText(self._info_text())
        self.info_label.setStyleSheet("color: #888; font-size: 11px;")

    def _run(self):
        if not self.game.exe or not Path(self.game.exe).exists():
            QMessageBox.warning(self, "提示", "游戏程序不存在,请到设置中重新定位")
            return
        try:
            launch_game(self.game.exe, self.game.args)
        except Exception as e:
            QMessageBox.warning(self, "启动失败", f"无法启动游戏:\n{e}")

    def _menu(self, pos):
        menu = QMenu(self)
        act_edit = menu.addAction("编辑")
        act_history = menu.addAction("显示历史版本")
        act_remove = menu.addAction("移除")
        act_open = menu.addAction("打开存档目录")
        chosen = menu.exec(self.mapToGlobal(pos))
        if chosen == act_edit:
            self._on_edit()
        elif chosen == act_history:
            self._on_history()
        elif chosen == act_remove:
            self._on_remove()
        elif chosen == act_open:
            self._open_save_dir()

    def _open_save_dir(self):
        from ..anchors import expand_save_path

        for entry in self.game.saves:
            p = expand_save_path(entry, self.game.exe)
            if p.exists():
                import os

                os.startfile(str(p))
                return
        QMessageBox.information(self, "提示", "存档目录不存在")

    def _on_edit(self):
        main = self.window()
        if hasattr(main, "_edit_game"):
            main._edit_game(self.game)

    def _on_remove(self):
        main = self.window()
        if hasattr(main, "_remove_game"):
            main._remove_game(self.game)

    def _on_history(self):
        main = self.window()
        if hasattr(main, "_show_history"):
            main._show_history(self.game)

    def _on_backup(self, force: bool):
        main = self.window()
        if hasattr(main, "_start_backup"):
            main._start_backup(self.game, force)

    def _on_restore(self):
        main = self.window()
        if hasattr(main, "_start_restore"):
            main._start_restore(self.game)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SaveSync — 游戏存档云同步")
        self.store = GameStore.load()
        self.settings = Settings.load()
        self._restore_window_geometry()
        self.workers: dict[str, TaskWorker] = {}
        self._cards: list[GameCard] = []  # 当前显示的卡片控件(重排时复用,不重建)
        self._cols = 0                    # 当前生效的列数
        self._build()
        self._ensure_icons()
        self._rebuild_cards()

    def _build(self):
        toolbar = self.addToolBar("主")
        toolbar.setMovable(False)
        act_add = QAction("+ 添加游戏", self)
        act_add.triggered.connect(self._add_game)
        toolbar.addAction(act_add)
        act_settings = QAction("⚙ 设置", self)
        act_settings.triggered.connect(self._open_settings)
        toolbar.addAction(act_settings)

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.cards_host = QWidget()
        self.grid = QGridLayout(self.cards_host)
        self.grid.setSpacing(GRID_SPACING)
        self.grid.setContentsMargins(GRID_MARGIN, GRID_MARGIN, GRID_MARGIN, GRID_MARGIN)
        self.scroll.setWidget(self.cards_host)
        # 竖直滚动条出现/消失会改变视口宽度(不伴随窗口 resize),需要单独监听
        self.scroll.viewport().installEventFilter(self)
        outer.addWidget(self.scroll)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(8, 4, 8, 4)
        self.status = QLabel("就绪")
        self.status.setStyleSheet("color: #666;")
        status_row.addWidget(self.status, 1)
        ver_label = QLabel(f"v{__version__}")
        ver_label.setStyleSheet("color: #999; font-size: 11px;")
        status_row.addWidget(ver_label)
        outer.addLayout(status_row)
        self.setCentralWidget(central)

    # ---- 卡片 ----
    def _rebuild_cards(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        self._cards = []
        if not self.store.games:
            tip = QLabel("还没有游戏,点击左上角「+ 添加游戏」开始\n\n存档路径填写示例:%LOCALAPPDATA%\\游戏名\\Save")
            tip.setAlignment(Qt.AlignCenter)
            tip.setStyleSheet("color: #999; font-size: 14px;")
            self.grid.addWidget(tip, 0, 0)
            self._cols = 1
            return
        self._cards = [GameCard(game) for game in self.store.games]
        self._relayout_cards()

    def _column_count(self) -> int:
        """按滚动区视口宽度计算一行能放几列卡片"""
        avail = self.scroll.viewport().width() - 2 * GRID_MARGIN
        if avail < CARD_WIDTH:
            return 1
        return (avail + GRID_SPACING) // (CARD_WIDTH + GRID_SPACING)

    def _relayout_cards(self):
        """按当前列数重新摆放卡片(保留控件,只换网格位置)"""
        if not self._cards:
            return
        cols = self._column_count()
        while self.grid.count():
            self.grid.takeAt(0)
        # 清掉旧列的 stretch(旧列数留下的尾部空列可能还带 stretch)
        for c in range(max(self.grid.columnCount(), self._cols, cols) + 1):
            self.grid.setColumnStretch(c, 0)
        for i, card in enumerate(self._cards):
            self.grid.addWidget(card, i // cols, i % cols, Qt.AlignLeft | Qt.AlignTop)
        self.grid.setColumnStretch(cols, 1)  # 水平多余空间推给右侧空列,卡片从左到右排列
        self.grid.setRowStretch((len(self._cards) - 1) // cols + 1, 1)
        self._cols = cols

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._cards and self._column_count() != self._cols:
            self._relayout_cards()

    def eventFilter(self, obj, event):
        # 视口宽度变化(如滚动条出现/消失)同样影响列数
        if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
            if self._cards and self._column_count() != self._cols:
                self._relayout_cards()
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        # 首次显示时视口宽度在布局完成后才可靠,再校正一次列数
        if self._cards and self._column_count() != self._cols:
            self._relayout_cards()

    # ---- 窗口几何记忆(关闭时保存,启动时恢复) ----
    def _restore_window_geometry(self):
        """恢复上次关闭时的窗口大小/位置;位置越界(如换显示器)则居中"""
        win = self.settings.data.get("window") or {}
        width = int(win.get("width") or 0)
        height = int(win.get("height") or 0)
        if width < 400 or height < 300:
            width, height = 980, 640
        x, y = win.get("x"), win.get("y")
        if x is not None and y is not None:
            if self._rect_on_screen(QRect(int(x), int(y), width, height)):
                self.setGeometry(int(x), int(y), width, height)
            else:
                self.resize(width, height)
                self._center_window()
        else:
            self.resize(width, height)

    def _center_window(self):
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        self.move(avail.center().x() - self.width() // 2, avail.center().y() - self.height() // 2)

    @staticmethod
    def _rect_on_screen(rect: QRect) -> bool:
        return any(scr.availableGeometry().intersects(rect) for scr in QApplication.screens())

    def _save_window_geometry(self):
        g = self.geometry()
        win = self.settings.data.setdefault("window", {})
        win["x"] = g.x()
        win["y"] = g.y()
        win["width"] = g.width()
        win["height"] = g.height()
        self.settings.save()

    def _persist(self):
        self.store.save()

    def _ensure_icons(self):
        """启动时为缺少图标的游戏自动提取高清图标,并自动升级旧版低清缓存图标"""
        from PIL import Image

        from ..metadata import ICON_SIZE, save_icon

        changed = False
        for game in self.store.games:
            if not game.exe or not Path(game.exe).exists():
                continue
            existing = (paths.data_dir() / game.icon) if game.icon else None
            need_refresh = existing is None or not existing.exists()
            if not need_refresh and existing is not None:
                try:
                    with Image.open(existing) as im:
                        need_refresh = min(im.size) < ICON_SIZE
                except Exception:
                    need_refresh = True
            if not need_refresh:
                continue

            slug = game.id or Path(game.exe).stem.lower()
            icon_path = paths.icons_dir() / f"{slug}.png"
            if save_icon(game.exe, icon_path):
                rel = f"icons\\{slug}.png"
                if game.icon != rel:
                    game.icon = rel
                    changed = True
        if changed:
            self._persist()

    # ---- 添加 / 编辑 / 移除 ----
    def _add_game(self):
        dlg = GameDialog(self.store, None, self)
        if dlg.exec():
            self.store.add(dlg.game)
            self._persist()
            self._rebuild_cards()

    def _edit_game(self, game: Game):
        dlg = GameDialog(self.store, game, self)
        if dlg.exec():
            self._persist()
            self._rebuild_cards()

    def _remove_game(self, game: Game):
        if QMessageBox.question(
            self, "移除游戏", f"仅从列表移除「{game.name}」,不删除任何存档文件。继续?"
        ) == QMessageBox.Yes:
            self.store.remove(game.id)
            self._persist()
            self._rebuild_cards()

    def _show_history(self, game: Game):
        if not self.settings.webdav_url:
            QMessageBox.warning(self, "提示", "尚未配置 WebDAV,请先到「设置」填写地址")
            return
        dlg = HistoryDialog(game, self.settings, self)
        if dlg.exec() and dlg.selected_zip:
            self._start_restore(game, dlg.selected_zip)

    def _open_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = Settings.load()

    # ---- 备份 / 恢复 ----
    def _find_card(self, game_id: str) -> GameCard | None:
        for i in range(self.grid.count()):
            w = self.grid.itemAt(i).widget()
            if isinstance(w, GameCard) and w.game.id == game_id:
                return w
        return None

    def _start_backup(self, game: Game, force: bool):
        if game.id in self.workers:
            return
        if not self.settings.webdav_url:
            QMessageBox.warning(self, "提示", "尚未配置 WebDAV,请先到「设置」填写地址")
            return
        card = self._find_card(game.id)
        worker = TaskWorker(_backup_task, (game, self.settings, force), parent=self)
        worker.progress.connect(lambda stage, frac: (card.set_busy(stage, frac), self.status.setText(f"[{game.name}] {stage}")))
        worker.done.connect(lambda res: self._on_backup_done(game, res))
        worker.failed.connect(lambda kind, msg: self._on_task_failed(game, kind, msg, "backup"))
        worker.finished.connect(lambda: (card.set_idle(), self.workers.pop(game.id, None)))
        self.workers[game.id] = worker
        card.set_busy("步骤 1/5: 准备中…", -1.0)
        worker.start()

    def _start_restore(self, game: Game, remote_zip: str | None = None):
        if game.id in self.workers:
            return
        if not self.settings.webdav_url:
            QMessageBox.warning(self, "提示", "尚未配置 WebDAV,请先到「设置」填写地址")
            return
        card = self._find_card(game.id)
        worker = TaskWorker(_restore_task, (game, self.settings, False, remote_zip), parent=self)
        worker.progress.connect(lambda stage, frac: (card.set_busy(stage, frac), self.status.setText(f"[{game.name}] {stage}")))
        worker.done.connect(lambda res: self._on_restore_done(game, res))
        worker.failed.connect(lambda kind, msg: self._on_task_failed(game, kind, msg, "restore"))
        worker.finished.connect(lambda: (card.set_idle(), self.workers.pop(game.id, None)))
        self.workers[game.id] = worker
        card.set_busy("步骤 1/5: 准备中…", -1.0)
        worker.start()

    def _on_backup_done(self, game: Game, res: dict):
        self._persist()
        card = self._find_card(game.id)
        if card:
            card.set_idle()
            card.refresh()
        mb = res.get("bytes", 0)
        size = f"{mb / 1024 / 1024:.1f} MB" if mb >= 1024 * 1024 else f"{mb / 1024:.0f} KB"
        self.status.setText(f"[{game.name}] 备份完成")
        QMessageBox.information(self, "备份完成", f"已备份 {res.get('files', 0)} 个文件({size})")

    def _on_restore_done(self, game: Game, res: dict):
        self._persist()
        card = self._find_card(game.id)
        if card:
            card.set_idle()
            card.refresh()
        self.status.setText(f"[{game.name}] 恢复完成")
        QMessageBox.information(
            self,
            "恢复完成",
            "存档已恢复。原存档已备份到本地备份目录,如需回滚可在设置中查看。",
        )

    def _on_task_failed(self, game: Game, kind: str, msg: str, op: str):
        card = self._find_card(game.id)
        if card:
            card.set_idle()
        if kind == "nochange":
            if QMessageBox.question(
                self, "备份确认", f"{msg},是否强制备份?", QMessageBox.Yes | QMessageBox.No
            ) == QMessageBox.Yes:
                self._retry_backup(game)
            return
        if kind == "conflict":
            if QMessageBox.question(
                self, "恢复确认", f"{msg}\n\n继续恢复?", QMessageBox.Yes | QMessageBox.No
            ) == QMessageBox.Yes:
                self._retry_restore(game)
            return
        icon = QMessageBox.Warning if kind == "warning" else QMessageBox.Critical
        QMessageBox(icon, "提示" if kind == "warning" else "操作失败", msg, QMessageBox.Ok, self).exec()
        self.status.setText(f"[{game.name}] 操作失败")

    def _retry_restore(self, game: Game):
        card = self._find_card(game.id)
        worker = TaskWorker(_restore_task, (game, self.settings, True, None), parent=self)
        worker.progress.connect(lambda stage, frac: (card.set_busy(stage, frac), self.status.setText(f"[{game.name}] {stage}")))
        worker.done.connect(lambda res: self._on_restore_done(game, res))
        worker.failed.connect(lambda kind, msg: self._on_task_failed(game, kind, msg, "restore"))
        worker.finished.connect(lambda: (card.set_idle(), self.workers.pop(game.id, None)))
        self.workers[game.id] = worker
        card.set_busy("步骤 1/5: 准备中…", -1.0)
        worker.start()

    def _retry_backup(self, game: Game):
        card = self._find_card(game.id)
        worker = TaskWorker(_backup_task, (game, self.settings, True), parent=self)
        worker.progress.connect(lambda stage, frac: (card.set_busy(stage, frac), self.status.setText(f"[{game.name}] {stage}")))
        worker.done.connect(lambda res: self._on_backup_done(game, res))
        worker.failed.connect(lambda kind, msg: self._on_task_failed(game, kind, msg, "backup"))
        worker.finished.connect(lambda: (card.set_idle(), self.workers.pop(game.id, None)))
        self.workers[game.id] = worker
        card.set_busy("步骤 1/5: 准备中…", -1.0)
        worker.start()

    def closeEvent(self, event):
        self._save_window_geometry()
        for w in self.workers.values():
            w.wait(3000)
        super().closeEvent(event)
