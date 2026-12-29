"""配置与游戏列表存储:JSON + 原子写 + 损坏自恢复"""

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from .crypto import decrypt, encrypt

DEFAULT_SETTINGS: dict = {
    "webdav": {"url": "", "username": "", "password_enc": "", "ignore_cert": False},
    "sync": {
        "history_keep": 5,
        "confirm_conflict": True,
        "zip_level": 6,
        "backup_keep": 5,
    },
    "window": {"x": None, "y": None, "width": 980, "height": 640},
}


def _deep_merge(base: dict, override: dict | None) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def atomic_write_json(path: Path, data: dict) -> None:
    """先写 tmp 再 rename,防写一半损坏"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json_safe(path: Path, default: dict) -> dict:
    """读取 JSON;文件损坏时备份 .bak 并返回默认值"""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        try:
            shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
        except OSError:
            pass
        return default


class Settings:
    def __init__(self, data: dict | None = None):
        self.data: dict = _deep_merge(DEFAULT_SETTINGS, data or {})
        # 清理废弃的旧配置键(严格镜像 / 按天数的 trash 已移除)
        self.data["sync"].pop("mirror_restore", None)
        self.data.pop("trash_keep_days", None)

    # ---- 读取 ----
    @property
    def webdav_url(self) -> str:
        return str(self.data["webdav"].get("url", "")).strip()

    @property
    def webdav_username(self) -> str:
        return str(self.data["webdav"].get("username", ""))

    @property
    def ignore_cert(self) -> bool:
        return bool(self.data["webdav"].get("ignore_cert", False))

    @property
    def history_keep(self) -> int:
        return max(0, int(self.data["sync"].get("history_keep", 5)))

    @property
    def confirm_conflict(self) -> bool:
        return bool(self.data["sync"].get("confirm_conflict", True))

    @property
    def zip_level(self) -> int:
        return max(0, min(9, int(self.data["sync"].get("zip_level", 6))))

    @property
    def backup_keep(self) -> int:
        return max(0, int(self.data["sync"].get("backup_keep", 5)))

    # ---- 密码 ----
    def set_password(self, plain: str) -> None:
        self.data["webdav"]["password_enc"] = encrypt(plain)

    def get_password(self) -> str:
        try:
            return decrypt(str(self.data["webdav"].get("password_enc", "")))
        except Exception:
            return ""

    # ---- 持久化 ----
    @classmethod
    def load(cls) -> "Settings":
        return cls(read_json_safe(paths.settings_path(), {}))

    def save(self) -> None:
        atomic_write_json(paths.settings_path(), self.data)


@dataclass
class SaveEntry:
    root: str
    rel: str
    # 相对本条目根目录的排除路径(备份/扫描时跳过该文件或子目录树,如 "backups")
    excludes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"root": self.root, "rel": self.rel, "excludes": list(self.excludes)}

    @classmethod
    def from_dict(cls, d: dict) -> "SaveEntry":
        return cls(
            root=str(d.get("root", "")),
            rel=str(d.get("rel", "")),
            excludes=[str(e) for e in (d.get("excludes") or [])],
        )


@dataclass
class Game:
    id: str
    name: str
    exe: str = ""
    args: str = ""
    icon: str = ""
    saves: list[SaveEntry] = field(default_factory=list)
    watch_process: list[str] = field(default_factory=list)
    last_backup_at: str | None = None
    last_backup_stat: dict | None = None
    last_restore_at: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "exe": self.exe,
            "args": self.args,
            "icon": self.icon,
            "saves": [s.to_dict() for s in self.saves],
            "watch_process": list(self.watch_process),
            "last_backup_at": self.last_backup_at,
            "last_backup_stat": self.last_backup_stat,
            "last_restore_at": self.last_restore_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Game":
        return cls(
            id=str(d.get("id", "")),
            name=str(d.get("name", "")),
            exe=str(d.get("exe", "")),
            args=str(d.get("args", "")),
            icon=str(d.get("icon", "")),
            saves=[SaveEntry.from_dict(s) for s in d.get("saves", [])],
            watch_process=[str(n) for n in d.get("watch_process", [])],
            last_backup_at=d.get("last_backup_at"),
            last_backup_stat=d.get("last_backup_stat"),
            last_restore_at=d.get("last_restore_at"),
        )


class GameStore:
    def __init__(self, data: dict | None = None):
        self.games: list[Game] = [
            Game.from_dict(g) for g in (data or {}).get("games", [])
        ]

    def get(self, game_id: str) -> Game | None:
        for g in self.games:
            if g.id == game_id:
                return g
        return None

    def add(self, game: Game) -> None:
        if self.get(game.id) is not None:
            raise ValueError(f"游戏 id 已存在: {game.id}")
        self.games.append(game)

    def remove(self, game_id: str) -> None:
        self.games = [g for g in self.games if g.id != game_id]

    @classmethod
    def load(cls) -> "GameStore":
        return cls(read_json_safe(paths.games_path(), {"games": []}))

    def save(self) -> None:
        atomic_write_json(
            paths.games_path(), {"version": 1, "games": [g.to_dict() for g in self.games]}
        )


def make_slug(exe_path: str | Path) -> str:
    """从 exe 文件名生成稳定的 game_id:小写、去扩展名、非字母数字转 -"""
    stem = Path(exe_path).stem.lower()
    slug = "".join(c if c.isalnum() else "-" for c in stem).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug or "game"
