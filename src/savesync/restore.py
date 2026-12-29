"""云恢复流程:冲突检测 → 下载校验 → 安全解压 → 本地 backup 兜底 → 覆盖还原"""

import datetime
import json
import shutil
import tempfile
from pathlib import Path
from typing import Callable

from webdav4.client import Client

from . import paths
from .anchors import expand_save_path
from .archive import ScanResult, extract_safe, scan_dir
from .backup import BackupAborted, check_game_not_running
from .config import Game, SaveEntry, Settings
from .webdav_client import classify_error, list_remote_saves, with_retry, warm_up

ProgressFn = Callable[[str, float], None]


class RestoreConflict(Exception):
    """本地存档比 NAS 备份新,需用户确认(UI 弹确认框)"""

    def __init__(self, message: str, local_mtime: float, remote_mtime: float):
        super().__init__(message)
        self.local_mtime = local_mtime
        self.remote_mtime = remote_mtime


def fetch_manifest(client: Client, game_id: str) -> list[dict] | None:
    """下载 NAS manifest.json 存档条目定义(NAS 为权威);缺失返回 None"""
    remote = paths.remote_manifest(game_id)
    try:
        if not client.exists(remote):
            return None
    except Exception:
        return None
    tmp = Path(tempfile.gettempdir()) / f"manifest_{game_id}.json"
    try:
        with_retry()(client.download_file)(remote, str(tmp))
        data = json.loads(tmp.read_text(encoding="utf-8"))
        saves = data.get("saves", [])
        return [s for s in saves if s.get("root") and s.get("rel")] or None
    except Exception:
        return None
    finally:
        tmp.unlink(missing_ok=True)


def _parse_remote_mtime(info: dict) -> float:
    """解析 webdav4 info() 的修改时间(可能是 datetime 对象或 ISO 字符串);失败返回 0"""
    raw = info.get("modified") or info.get("lastmodified")
    if raw is None:
        return 0.0
    try:
        if isinstance(raw, datetime.datetime):
            return raw.timestamp()
        if isinstance(raw, str):
            return datetime.datetime.fromisoformat(raw).timestamp()
        return float(raw)
    except Exception:
        return 0.0


def check_conflict(
    client: Client,
    game: Game,
    settings: Settings,
    local_max_mtime: float,
    remote_zip: str,
) -> None:
    """本地存档比 NAS 备份新时抛 RestoreConflict(受 confirm_conflict 控制)"""
    try:
        info = with_retry()(client.info)(remote_zip)
        remote_mtime = _parse_remote_mtime(info)
    except Exception:
        remote_mtime = 0.0
    if settings.confirm_conflict and local_max_mtime > remote_mtime + 60:
        raise RestoreConflict(
            "本地存档比 NAS 上的备份更新,恢复将覆盖本地更改。确定继续?",
            local_max_mtime,
            remote_mtime,
        )


def _local_max_mtime(game: Game) -> float:
    mtime = 0.0
    for entry in game.saves:
        p = expand_save_path(entry, game.exe)
        if p.exists():
            mtime = max(mtime, scan_dir(p, entry.excludes).max_mtime)
    return mtime


def _move_to_backup(src: Path, game_id: str, stamp: str) -> Path | None:
    """把本地存档整体移入本地 backup,返回目标路径"""
    if not src.exists():
        return None
    backup_root = paths.backup_dir() / game_id / stamp
    target = backup_root / src.name if src.is_dir() else backup_root
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink()
    try:
        shutil.move(str(src), str(target))
        return target
    except Exception:
        # 跨盘/占用失败时退化为复制
        try:
            if src.is_dir():
                shutil.copytree(src, target)
            else:
                shutil.copy2(src, target)
            return target
        except Exception:
            return None


def restore_game(
    client: Client,
    game: Game,
    settings: Settings,
    confirm_overwrite: bool = False,
    progress: ProgressFn | None = None,
    remote_zip: str | None = None,
) -> dict:
    """
    从 NAS 恢复备份。remote_zip 为 None 时取最新的一份 save_*.zip。
    confirm_overwrite=True 表示 UI 已确认覆盖(跳过 RestoreConflict)。
    异常:BackupAborted、RestoreConflict、DavError
    """
    progress and progress("步骤 1/5: 检查游戏与远端备份…", -1.0)
    check_game_not_running(game)
    warm_up(client, progress=progress)

    if remote_zip is None:
        saves = list_remote_saves(client, game.id)
        if not saves:
            raise BackupAborted("NAS 上没有该游戏的备份,请先备份")
        remote_zip = saves[-1]["name"]  # 文件名时间戳排序,最后一个即最新
    try:
        info = with_retry()(client.info)(remote_zip)
        remote_size = int(info.get("content_length") or info.get("contentlength") or 0)
    except Exception as e:
        raise classify_error(e)

    # 下载并校验
    progress and progress("步骤 2/5: 正在从 NAS 下载…", 0.0 if remote_size > 0 else -1.0)
    tmp_dir = paths.tmp_dir()
    tmp_dir.mkdir(parents=True, exist_ok=True)
    local_zip = tmp_dir / f"restore_{game.id}.zip"

    def on_dl(done: int) -> None:
        if not progress:
            return
        if remote_size > 0:
            frac = min(1.0, done / remote_size)
            progress(f"步骤 2/5: 从 NAS 下载 ({int(frac * 100)}%)…", frac)
        else:
            progress("步骤 2/5: 正在从 NAS 下载…", -1.0)

    try:
        with_retry()(client.download_file)(remote_zip, str(local_zip), callback=on_dl)
        actual = local_zip.stat().st_size
        if remote_size and actual != remote_size:
            raise BackupAborted(f"备份下载不完整({actual}/{remote_size} 字节),已中止,请重试")

        # 解压校验(安全,zip-slip 防护)
        progress and progress("步骤 3/5: 安全解压与校验…", -1.0)
        extract_dir = tmp_dir / f"extract_{game.id}"
        if extract_dir.exists():
            shutil.rmtree(extract_dir, ignore_errors=True)
        extract_safe(local_zip, extract_dir)
    finally:
        local_zip.unlink(missing_ok=True)

    # 权威条目定义:NAS manifest → 本地配置
    manifest_saves = fetch_manifest(client, game.id)
    entries: list[SaveEntry] = []
    if manifest_saves is not None:
        entries = [SaveEntry.from_dict(s) for s in manifest_saves]
    if not entries:
        entries = game.saves  # NAS 无 manifest 时退回本地配置(老备份兼容)
    if not entries:
        raise BackupAborted("无法确定存档位置(NAS 与本机都没有存档条目定义)")

    # 冲突提示
    if not confirm_overwrite:
        check_conflict(client, game, settings, _local_max_mtime(game), remote_zip)

    # 逐条目还原
    progress and progress("步骤 4/5: 备份本地旧存档并还原…", -1.0)
    _now = datetime.datetime.now()
    stamp = _now.strftime("%Y%m%d_%H%M%S") + f"_{_now.microsecond // 1000:03d}"
    restored = []
    keep_backup = settings.backup_keep > 0
    for i, entry in enumerate(entries):
        target = expand_save_path(entry, game.exe)
        src = extract_dir / f"s{i}"
        if not src.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        # 1. 旧存档 → 本地 backup(保留份数 > 0 时才兜底)
        if keep_backup and target.exists():
            _move_to_backup(target, game.id, stamp)
        # 2. 备份内容 → 目标位置(覆盖式)
        if src.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            for item in src.iterdir():
                dst = target / item.name
                if item.is_dir():
                    shutil.copytree(item, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dst)
        else:
            shutil.copy2(src, target)
        restored.append(str(target))

    progress and progress("步骤 5/5: 清理临时与过期备份…", -1.0)
    shutil.rmtree(extract_dir, ignore_errors=True)
    cleanup_backup(settings.backup_keep)
    game.last_restore_at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    progress and progress("恢复完成", 1.0)
    return {"restored": restored, "backup_dir": str(paths.backup_dir() / game.id / stamp)}


def cleanup_backup(keep: int) -> int:
    """每个游戏独立:保留最近 keep 份本地备份,超出删最旧。keep<=0 清空全部。返回清理条目数"""
    backup = paths.backup_dir()
    if not backup.exists():
        return 0
    removed = 0
    if keep <= 0:
        for game_dir in backup.iterdir():
            if game_dir.is_dir():
                removed += sum(1 for _ in game_dir.iterdir())
        shutil.rmtree(backup, ignore_errors=True)
        return removed
    for game_dir in backup.iterdir():
        if not game_dir.is_dir():
            continue
        stamps = sorted(
            (d for d in game_dir.iterdir() if d.is_dir()),
            key=lambda d: d.name,  # 时间戳字符串排序即时间排序
        )
        for d in stamps[:-keep]:
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
    return removed
