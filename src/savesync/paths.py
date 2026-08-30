"""路径常量:绿色便携版 —— 所有数据放 exe 同目录的 SaveSync_data 下,不写 C 盘"""

import sys
from pathlib import Path


def app_root() -> Path:
    """应用根目录:打包后 = exe 所在目录;开发时 = 项目根目录"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent  # src/savesync/paths.py → 项目根


def data_dir() -> Path:
    """所有运行时数据的根目录(exe 旁的 SaveSync_data,整体拷贝即迁移)"""
    return app_root() / "SaveSync_data"


def settings_path() -> Path:
    return data_dir() / "settings.json"


def games_path() -> Path:
    return data_dir() / "games.json"


def icons_dir() -> Path:
    return data_dir() / "icons"


def logs_dir() -> Path:
    return data_dir() / "logs"


def backup_dir() -> Path:
    """恢复前旧存档的本地备份目录,按份数保留"""
    return data_dir() / "backup"


def tmp_dir() -> Path:
    """zip 打包/解压的本地临时目录"""
    return data_dir() / "tmp"


# ---- NAS(WebDAV)远端结构 ----
REMOTE_ROOT = "savesync"  # <webdav根>/savesync/ 下挂所有游戏


def remote_game_dir(game_id: str) -> str:
    return f"{REMOTE_ROOT}/{game_id}"


def remote_save_zip(game_id: str, stamp: str) -> str:
    """某个时间戳的备份 zip(save_<时间戳>.zip,平铺在游戏目录下)"""
    return f"{remote_game_dir(game_id)}/save_{stamp}.zip"


def remote_manifest(game_id: str) -> str:
    return f"{remote_game_dir(game_id)}/manifest.json"
