"""存档路径锚点:本地路径 = 锚点展开 + 相对路径,跨机器用户名无关"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

from .config import SaveEntry

ROOTS = ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "DOCUMENTS", "GAME_DIR", "CUSTOM")


def _known_folder_documents() -> Path | None:
    """SHGetKnownFolderPath 取 Documents,失败回退 %USERPROFILE%\\Documents"""
    try:
        FOLDERID_Documents = ctypes.c_char_p(
            bytes.fromhex("FDD39AD0-238F-46AF-ADB4-6C85480369C0")[::-1]
        )
        buf = ctypes.c_void_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(
            FOLDERID_Documents, 0, None, ctypes.byref(buf)
        ) == 0:
            path = ctypes.cast(buf, ctypes.c_wchar_p).value
            ctypes.windll.ole32.CoTaskMemFree(buf)
            return Path(path) if path else None
    except Exception:
        pass
    return Path(os.environ.get("USERPROFILE", "")) / "Documents"


def expand_root(root: str, game_exe: str | None = None) -> Path:
    """展开锚点为绝对路径"""
    root = root.upper()
    if root == "LOCALAPPDATA":
        return Path(os.environ["LOCALAPPDATA"])
    if root == "APPDATA":
        return Path(os.environ["APPDATA"])
    if root == "USERPROFILE":
        return Path(os.environ["USERPROFILE"])
    if root == "DOCUMENTS":
        return _known_folder_documents()
    if root == "GAME_DIR":
        if not game_exe:
            raise ValueError("GAME_DIR 锚点需要 exe 路径")
        return Path(game_exe).parent
    if root == "CUSTOM":
        raise ValueError("CUSTOM 锚点需要完整绝对路径(见 expand_save_path)")
    raise ValueError(f"未知锚点: {root}")


def expand_save_path(entry: SaveEntry | dict, game_exe: str | None = None) -> Path:
    """存档条目 → 本机绝对路径"""
    root = entry.root if isinstance(entry, SaveEntry) else str(entry.get("root", ""))
    rel = entry.rel if isinstance(entry, SaveEntry) else str(entry.get("rel", ""))
    if root.upper() == "CUSTOM":
        return Path(rel)
    return expand_root(root, game_exe) / rel


def guess_anchor(abs_path: Path, game_exe: str | None = None) -> tuple[str, str] | None:
    """绝对路径 → (锚点, 相对路径);匹配不上返回 None(UI 应提示 CUSTOM 风险)"""
    try:
        abs_path = abs_path.resolve()
    except OSError:
        return None
    for root in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "DOCUMENTS"):
        try:
            base = expand_root(root).resolve()
        except Exception:
            continue
        try:
            rel = abs_path.relative_to(base)
            return root, rel.as_posix()
        except ValueError:
            continue
    if game_exe:
        try:
            rel = abs_path.relative_to(Path(game_exe).parent.resolve())
            return "GAME_DIR", rel.as_posix()
        except ValueError:
            pass
    return None
