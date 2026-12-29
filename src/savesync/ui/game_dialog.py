"""游戏设置对话框:名称/exe/启动参数、存档路径(完整路径输入,自动锚点识别)、进程名"""

import os
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..anchors import expand_save_path, guess_anchor
from ..config import Game, SaveEntry
from ..metadata import guess_game_name, save_icon
from .. import paths


def _to_relative(text: str, root: str) -> str | None:
    """排除项文本 → 相对存档根目录的 POSIX 路径;绝对路径须位于根目录下,否则丢弃"""
    t = text.strip()
    if not t:
        return None
    try:
        p = Path(os.path.expandvars(t))
    except Exception:
        return None
    if p.is_absolute():
        try:
            rel = p.relative_to(Path(root))
        except ValueError:
            return None
        return None if str(rel) in ("", ".") else rel.as_posix()
    s = t.replace("\\", "/").strip("/")
    if not s or ".." in Path(s).parts:
        return None
    return s


class SaveEntryRow(QWidget):
    """一行:存档完整路径输入 + 浏览 + 删除(内部自动识别锚点,跨机器用户名无关)"""

    def __init__(self, text: str = "", game_exe: str = "", parent=None):
        super().__init__(parent)
        self._game_exe = game_exe
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText(
            "存档完整路径,如 C:\\Users\\Home\\AppData\\Local\\游戏名\\Save 或 %LOCALAPPDATA%\\游戏名\\Save"
        )
        self.path_edit.setText(text)
        btn_browse = QPushButton("浏览…")
        btn_browse.setToolTip("选择目录,自动填完整路径")
        btn_browse.clicked.connect(self._browse)
        btn_del = QPushButton("✕")
        btn_del.setFixedWidth(28)
        btn_del.setToolTip("删除该路径")
        btn_del.clicked.connect(self.deleteLater)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.addWidget(self.path_edit, 1)
        row1.addWidget(btn_browse)
        row1.addWidget(btn_del)
        outer.addLayout(row1)
        # 排除子目录(相对本条目根目录,备份/扫描时跳过)
        self.excludes_layout = QVBoxLayout()
        self.excludes_layout.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(self.excludes_layout)
        btn_add_ex = QPushButton("+ 排除子目录")
        btn_add_ex.setToolTip("备份时跳过该存档根目录下的子目录或文件")
        btn_add_ex.clicked.connect(lambda: self._add_exclude_row())
        outer.addWidget(btn_add_ex)

    def _browse(self):
        start = Path.home()
        cur = self.path_edit.text().strip()
        if cur:
            expanded = Path(os.path.expandvars(cur))
            if expanded.exists():
                start = expanded
        folder = QFileDialog.getExistingDirectory(self, "选择存档目录", str(start))
        if folder:
            self.path_edit.setText(folder)

    def _add_exclude_row(self, text: str = ""):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(24, 0, 0, 0)
        edit = QLineEdit(text)
        edit.setPlaceholderText("排除子目录(相对存档根目录,如 backups)")
        btn_b = QPushButton("浏览…")
        btn_b.setToolTip("选择要排除的子目录")
        btn_b.clicked.connect(lambda: self._browse_exclude(edit))
        btn_d = QPushButton("✕")
        btn_d.setFixedWidth(28)
        btn_d.setToolTip("删除该排除项")
        btn_d.clicked.connect(w.deleteLater)
        h.addWidget(edit, 1)
        h.addWidget(btn_b)
        h.addWidget(btn_d)
        self.excludes_layout.addWidget(w)

    def _browse_exclude(self, edit: QLineEdit):
        start = Path.home()
        entry = self._entry_path()
        if entry is not None and entry.is_dir():
            start = entry
        cur = edit.text().strip()
        if cur:
            p = Path(os.path.expandvars(cur))
            if p.exists():
                start = p
        folder = QFileDialog.getExistingDirectory(self, "选择要排除的子目录", str(start))
        if folder:
            edit.setText(folder)

    def _entry_path(self) -> Path | None:
        raw = self.text()
        if not raw:
            return None
        try:
            return Path(os.path.expandvars(raw))
        except Exception:
            return None

    def text(self) -> str:
        return self.path_edit.text().strip()

    def value(self) -> SaveEntry:
        """完整路径文本 → SaveEntry。能识别到标准位置则存「锚点+相对」(换机器也准确),否则 CUSTOM 绝对路径"""
        raw = self.text()
        if not raw:
            return SaveEntry("CUSTOM", "")
        expanded = os.path.expandvars(raw)
        entry = guess_anchor(Path(expanded), self._game_exe)
        base = SaveEntry(entry[0], entry[1]) if entry else SaveEntry("CUSTOM", expanded)
        base.excludes = self._collect_excludes(expanded)
        return base

    def _collect_excludes(self, expanded_root: str) -> list[str]:
        out = []
        for i in range(self.excludes_layout.count()):
            w = self.excludes_layout.itemAt(i).widget()
            if w is None:
                continue
            edit = w.findChild(QLineEdit)
            if edit is None:
                continue
            rel = _to_relative(edit.text(), expanded_root)
            if rel:
                out.append(rel)
        return out


class GameDialog(QDialog):
    """添加/编辑游戏"""

    def __init__(self, store, game: Game | None = None, parent=None):
        super().__init__(parent)
        self._store = store
        self.game = game or Game(id="", name="")
        self._icon_ok = False
        self.setWindowTitle("编辑游戏" if game else "添加游戏")
        self.setMinimumWidth(560)
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(self.game.name)
        form.addRow("游戏名称", self.name_edit)
        exe_row = QHBoxLayout()
        self.exe_edit = QLineEdit(self.game.exe)
        self.exe_edit.setPlaceholderText("选择游戏 exe 或快捷方式 (.lnk)")
        btn_exe = QPushButton("浏览…")
        btn_exe.clicked.connect(self._pick_exe)
        exe_row.addWidget(self.exe_edit, 1)
        exe_row.addWidget(btn_exe)
        form.addRow("游戏程序", exe_row)
        self.args_edit = QLineEdit(self.game.args)
        form.addRow("启动参数", self.args_edit)
        layout.addLayout(form)

        layout.addWidget(QLabel("存档位置(可多个):"))
        self.rows_layout = QVBoxLayout()
        layout.addLayout(self.rows_layout)
        btn_add = QPushButton("+ 添加存档路径")
        btn_add.clicked.connect(lambda: self._add_row())
        layout.addWidget(btn_add)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_ok = QPushButton("保存")
        btn_ok.clicked.connect(self._save)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)

        for entry in self.game.saves:
            self._add_row(entry)
        if not self.game.saves:
            self._add_row()

    def _add_row(self, entry: SaveEntry | None = None):
        text = ""
        if entry is not None:
            try:
                text = str(expand_save_path(entry, self.exe_edit.text()))
            except Exception:
                text = entry.rel
        row = SaveEntryRow(text, self.exe_edit.text())
        if entry is not None:
            for ex in entry.excludes:
                row._add_exclude_row(ex)
        self.rows_layout.addWidget(row)

    def _pick_exe(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择游戏程序", "", "程序 (*.exe *.lnk)"
        )
        if not path:
            return
        # 选了快捷方式(.lnk)→ 直接解析并填入真实 exe 路径,
        # 否则保存 .lnk 会导致「运行」用 subprocess 启动 .lnk 失败
        if path.lower().endswith(".lnk"):
            from ..metadata import resolve_lnk

            target = resolve_lnk(path)
            if target and target.lower().endswith(".exe"):
                path = target
            else:
                QMessageBox.warning(self, "提示", "无法解析该快捷方式,请直接选择游戏 exe")
                return
        self.exe_edit.setText(path)
        self._auto_fill(path, refresh_icon=True)

    def _auto_fill(self, path: str, refresh_icon: bool = False):
        # path 已是真实 exe 路径(_pick_exe 已把 .lnk 解析为真实路径)
        exe_for_meta = path
        if not self.name_edit.text():
            self.name_edit.setText(guess_game_name(exe_for_meta))
        if refresh_icon or not self.game.icon:
            slug = self.game.id or Path(exe_for_meta).stem.lower()
            icon_path = paths.icons_dir() / f"{slug}.png"
            if save_icon(exe_for_meta, icon_path):
                self.game.icon = f"icons\\{slug}.png"
                self._icon_ok = True
        # 自动建议存档路径:exe 名在 %LOCALAPPDATA% 下同名目录
        stem = Path(exe_for_meta).stem
        candidate = Path(os.environ["LOCALAPPDATA"]) / stem
        if candidate.exists() and not any(
            r.rel.lower().startswith(stem.lower()) for r in self._rows()
        ):
            self._add_row(SaveEntry(root="LOCALAPPDATA", rel=stem))
        self.hint.setText(f"图标提取: {'成功' if self._icon_ok else '失败(将使用默认图标)'}")

    def _rows(self) -> list[SaveEntry]:
        rows = []
        for i in range(self.rows_layout.count()):
            w = self.rows_layout.itemAt(i).widget()
            if isinstance(w, SaveEntryRow):
                rows.append(w.value())
        return rows

    def _save(self):
        name = self.name_edit.text().strip()
        exe = self.exe_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "提示", "请填写游戏名称")
            return
        if not exe:
            QMessageBox.warning(self, "提示", "请选择游戏程序路径")
            return
        saves = [s for s in self._rows() if s.rel]
        if not saves:
            QMessageBox.warning(self, "提示", "请至少添加一个存档位置")
            return
        slug = self.game.id or Path(exe).stem.lower()
        self.game.id = slug
        self.game.name = name
        self.game.exe = exe
        self.game.args = self.args_edit.text().strip()
        self.game.saves = saves
        if not self.game.watch_process and exe:
            self.game.watch_process = [Path(exe).stem]
        if self.game.icon and not Path(paths.data_dir() / self.game.icon).exists():
            self.game.icon = ""
        self.accept()
