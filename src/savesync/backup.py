"""云备份流程:变化检测 → 打包 → 原子上传 → 历史版本 → 更新记录"""

import datetime
import tempfile
from pathlib import Path
from typing import Callable

from webdav4.client import Client

from . import paths
from .anchors import expand_save_path
from .archive import ScanResult, build_zip, scan_dir
from .config import Game, Settings
from .process import find_running
from .webdav_client import (
    cleanup_stale_tmp,
    classify_error,
    ensure_dir,
    list_remote_saves,
    with_retry,
    warm_up,
)

ProgressFn = Callable[[str, float], None]  # (阶段文字, 进度 0~1)


class BackupAborted(Exception):
    """用户/前置条件中止(如游戏仍在运行)"""


class NoChangeDetected(BackupAborted):
    """存档无变化,需用户确认是否强制备份"""


def _validate_save_paths(game: Game) -> tuple[list[tuple[Path, list[str]]], list[str]]:
    """展开存档路径,返回((路径, 排除列表), 不存在的路径文本);不存在的条目跳过并警告"""
    expanded: list[tuple[Path, list[str]]] = []
    missing = []
    for entry in game.saves:
        p = expand_save_path(entry, game.exe)
        if p.exists():
            expanded.append((p, list(entry.excludes)))
        else:
            missing.append(str(p))
    return expanded, missing


def check_game_not_running(game: Game) -> None:
    """游戏进程在跑 → 中止备份/恢复"""
    names = game.watch_process or ([Path(game.exe).stem] if game.exe else [])
    running = find_running(names)
    if running:
        raise BackupAborted(f"「{game.name}」正在运行({', '.join(running)}),请先关闭游戏再操作")


def _now_stamp() -> str:
    """可读时间戳,精确到毫秒(避免同秒连续备份互相覆盖)"""
    now = datetime.datetime.now()
    return now.strftime("%Y-%m-%d_%H-%M-%S") + f"-{now.microsecond // 1000:03d}"


def _upload_save_zip(client: Client, local_zip: Path, game_id: str, stamp: str, progress: ProgressFn | None) -> None:
    """上传 save_<stamp>.zip(先 .tmp 再 MOVE,防中断留残缺版本)"""
    remote_dir = paths.remote_game_dir(game_id)
    ensure_dir(client, remote_dir)
    remote_zip = paths.remote_save_zip(game_id, stamp)
    remote_tmp = f"{remote_zip}.tmp"
    cleanup_stale_tmp(client, remote_tmp)

    def cb(done: int) -> None:
        total = max(1, local_zip.stat().st_size)
        frac = min(1.0, done / total)
        if progress:
            progress(f"步骤 4/5: 上传至 NAS ({int(frac * 100)}%)…", frac)

    progress and progress("步骤 4/5: 正在上传至 NAS…", 0.0)
    with_retry()(client.upload_file)(str(local_zip), remote_tmp, overwrite=True, callback=cb)
    with_retry()(client.move)(remote_tmp, remote_zip, overwrite=True)


def _cleanup_remote_saves(client: Client, game_id: str, keep: int) -> None:
    """清理 save_*.zip,保留最新 keep 份(keep<=0 时只保留最新 1 份)"""
    keep = max(1, keep)
    saves = list_remote_saves(client, game_id)
    for e in saves[:-keep]:
        try:
            client.remove(e["name"])
        except Exception:
            pass


def _upload_manifest(client: Client, game: Game) -> None:
    """备份后把存档条目定义同步到 NAS(恢复时的权威来源)"""
    import json

    manifest = {
        "app": "SaveSync",
        "game_id": game.id,
        "game_name": game.name,
        "saves": [e.to_dict() for e in game.saves],
        "backup_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    tmp = Path(tempfile.gettempdir()) / f"manifest_{game.id}.json"
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        with_retry()(client.upload_file)(
            str(tmp), paths.remote_manifest(game.id), overwrite=True
        )
    finally:
        tmp.unlink(missing_ok=True)


def backup_game(
    client: Client,
    game: Game,
    settings: Settings,
    force: bool = False,
    progress: ProgressFn | None = None,
) -> dict:
    """
    执行一次云备份。返回摘要 dict。
    异常:BackupAborted(前置条件)、DavError(远端错误)
    """
    progress and progress("步骤 1/5: 检查游戏与存档路径…", -1.0)
    check_game_not_running(game)
    expanded, missing = _validate_save_paths(game)
    if not expanded:
        raise BackupAborted(
            f"存档路径均不存在:\n" + "\n".join(missing) if missing else "尚未设置存档路径,请先在游戏设置中指定"
        )
    if missing and progress:
        progress(f"警告:以下路径不存在,已跳过:\n" + "\n".join(missing), -1.0)

    # 变化检测(先连通 NAS:长时间未访问可能处于休眠/冷启动)
    progress and progress("步骤 2/5: 连接 NAS…", -1.0)
    warm_up(client, progress=progress)
    progress and progress("步骤 2/5: 扫描存档并检测变化…", -1.0)
    scan = ScanResult()
    for p, excl in expanded:
        s = scan_dir(p, excl)
        scan.files += s.files
        scan.bytes += s.bytes
        scan.max_mtime = max(scan.max_mtime, s.max_mtime)
    prev = ScanResult.from_snapshot(game.last_backup_stat)
    # 远端是否有备份:列出 save_*.zip,非空说明已有历史备份
    remote_saves = list_remote_saves(client, game.id)
    if (
        not force
        and remote_saves
        and prev is not None
        and prev.files == scan.files
        and prev.bytes == scan.bytes
        and abs(prev.max_mtime - scan.max_mtime) < 1.0
    ):
        raise NoChangeDetected("存档无变化")

    # 打包
    total_files = max(1, scan.files)
    progress and progress(f"步骤 3/5: 打包压缩 (0/{scan.files})…", 0.0 if scan.files else -1.0)
    tmp_dir = paths.tmp_dir()
    tmp_dir.mkdir(parents=True, exist_ok=True)
    stamp = _now_stamp()
    local_zip = tmp_dir / f"{game.id}_{stamp}.zip"
    last_reported = 0

    def on_zip_file(done: int) -> None:
        nonlocal last_reported
        if not progress:
            return
        if done == 1 or done == scan.files or done - last_reported >= max(1, total_files // 20):
            last_reported = done
            progress(f"步骤 3/5: 打包压缩 ({done}/{scan.files})…", min(1.0, done / total_files))

    try:
        build_zip(
            [p for p, _ in expanded],
            local_zip,
            settings.zip_level,
            on_file=on_zip_file,
            excludes_per_entry=[e for _, e in expanded],
        )
        _upload_save_zip(client, local_zip, game.id, stamp, progress)
        progress and progress("步骤 5/5: 清理旧版本与同步清单…", -1.0)
        _cleanup_remote_saves(client, game.id, settings.history_keep)
        _upload_manifest(client, game)
    finally:
        local_zip.unlink(missing_ok=True)

    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    game.last_backup_at = now
    game.last_backup_stat = scan.snapshot()
    progress and progress("备份完成", 1.0)
    return {
        "files": scan.files,
        "bytes": scan.bytes,
        "missing": missing,
        "skipped_no_change": False,
    }
