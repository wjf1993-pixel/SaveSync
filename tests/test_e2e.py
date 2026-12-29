"""端到端测试:本地 wsgidav 模拟 NAS,完整备份→恢复往返 + 冲突 + backup 回滚"""

import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from savesync.backup import BackupAborted, NoChangeDetected, backup_game
from savesync.config import Game, SaveEntry, Settings
from savesync.restore import RestoreConflict, restore_game


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(autouse=True)
def _isolate_data(tmp_path, monkeypatch):
    """隔离运行时数据目录,避免测试污染真实 SaveSync_data"""
    from savesync import paths as p

    monkeypatch.setattr(p, "data_dir", lambda: tmp_path / "savesync_data")


@pytest.fixture()
def nas(tmp_path):
    """启动本地 wsgidav 服务器(测试账号 tester/tester),返回 (base_url, nas_root)"""
    from cheroot.wsgi import Server
    from wsgidav.fs_dav_provider import FilesystemProvider
    from wsgidav.wsgidav_app import WsgiDAVApp

    root = tmp_path / "nasroot"
    root.mkdir()
    port = _free_port()
    config = {
        "provider_mapping": {"/": FilesystemProvider(str(root))},
        # wsgidav 4.x:domain_controller 为 null 也会启用认证,须显式配置测试账号
        "simple_dc": {"user_mapping": {"*": {"tester": {"password": "tester"}}}},
        "http_authenticator": {
            "accept_basic": True,
            "accept_digest": True,
            "default_to_digest": False,
        },
        "verbose": 0,
        "logging": {"enable_loggers": []},
    }
    server = Server(("127.0.0.1", port), WsgiDAVApp(config))
    t = threading.Thread(target=server.start, daemon=True)
    t.start()
    time.sleep(0.4)
    yield f"http://127.0.0.1:{port}/", root
    server.stop()


def _settings(base_url: str) -> Settings:
    s = Settings({"webdav": {"url": base_url, "username": "tester"}})
    s.set_password("tester")
    return s


def _write_save(local_root: Path, content: str):
    d = local_root / "TestGame" / "Save"
    d.mkdir(parents=True, exist_ok=True)
    (d / "slot1.sav").write_text(content, encoding="utf-8")
    (d / "config.ini").write_text("cfg-v1", encoding="utf-8")


def _make_game(tmp_path, monkeypatch, local_root: Path | None = None) -> Game:
    root = local_root or (tmp_path / "pcA_local")
    _write_save(root, "progress-A")
    monkeypatch.setenv("LOCALAPPDATA", str(root))
    return Game(
        id="testgame",
        name="TestGame",
        exe=str(tmp_path / "testgame.exe"),
        saves=[SaveEntry("LOCALAPPDATA", "TestGame/Save")],
        watch_process=[],
    )


def test_backup_restore_roundtrip(nas, tmp_path, monkeypatch):
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)

    from savesync.webdav_client import make_client

    client = make_client(settings)

    # 备份
    res = backup_game(client, game, settings)
    assert res["files"] == 2
    gdir = nas_root / "savesync" / "testgame"
    assert (gdir / "manifest.json").exists()
    saves = list(gdir.glob("save_*.zip"))
    assert len(saves) == 1
    assert game.last_backup_at is not None

    # 存档无变化 → 抛 NoChangeDetected(UI 弹确认是否强制)
    with pytest.raises(NoChangeDetected):
        backup_game(client, game, settings)

    # 强制备份 → 产生第二份
    backup_game(client, game, settings, force=True)
    assert len(list(gdir.glob("save_*.zip"))) == 2

    # 模拟另一台电脑(不同 LOCALAPPDATA 用户名)恢复
    pc_b = tmp_path / "pcB_local"
    _write_save(pc_b, "progress-B-stale")
    monkeypatch.setenv("LOCALAPPDATA", str(pc_b))
    game.saves = [SaveEntry("LOCALAPPDATA", "TestGame/Save")]
    res2 = restore_game(client, game, settings)
    restored = pc_b / "TestGame" / "Save"
    assert (restored / "slot1.sav").read_text(encoding="utf-8") == "progress-A"
    assert (restored / "config.ini").exists()

    # backup 兜底:恢复前的旧存档完整保留
    from savesync import paths as p

    backup = p.backup_dir()
    backup_files = list(backup.rglob("*"))
    assert any("progress-B-stale" in (f.read_text(encoding="utf-8", errors="ignore") if f.is_file() else "") for f in backup_files)


def test_restore_conflict(nas, tmp_path, monkeypatch):
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    from savesync.webdav_client import make_client

    client = make_client(settings)
    backup_game(client, game, settings)

    # 本地存档改新(未来时间戳)→ 恢复应抛冲突
    save_file = Path(os.environ["LOCALAPPDATA"]) / "TestGame" / "Save" / "slot1.sav"
    save_file.write_text("newer-local", encoding="utf-8")
    future = time.time() + 300
    os.utime(save_file, (future, future))
    with pytest.raises(RestoreConflict):
        restore_game(client, game, settings)

    # 确认覆盖后恢复成功
    res = restore_game(client, game, settings, confirm_overwrite=True)
    assert (Path(os.environ["LOCALAPPDATA"]) / "TestGame" / "Save" / "slot1.sav").read_text(
        encoding="utf-8"
    ) == "progress-A"


def test_restore_backup_keep(nas, tmp_path, monkeypatch):
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    settings.data["sync"]["backup_keep"] = 2
    from savesync.webdav_client import make_client

    client = make_client(settings)
    backup_game(client, game, settings)

    # 本地多出一个 NAS 上没有的文件(覆盖式恢复应保留,不再严格镜像)
    save_dir = Path(os.environ["LOCALAPPDATA"]) / "TestGame" / "Save"
    (save_dir / "mod.extra").write_text("extra-local", encoding="utf-8")
    restore_game(client, game, settings)

    # 全量替换:本地多出的文件随旧目录一起移入 backup,不在存档目录
    assert not (save_dir / "mod.extra").exists()
    assert (save_dir / "slot1.sav").read_text(encoding="utf-8") == "progress-A"
    assert (save_dir / "config.ini").exists()

    # 兜底:恢复前的旧存档(含多出的 mod.extra)完整保留在本地 backup
    from savesync import paths as p

    backup = p.backup_dir()
    extras = list(backup.rglob("mod.extra"))
    assert len(extras) == 1
    assert extras[0].read_text(encoding="utf-8") == "extra-local"
    # 份数保留:每游戏最多 backup_keep 份
    stamps = [d.name for d in (backup / "testgame").iterdir() if d.is_dir()]
    assert len(stamps) <= 2


def test_backup_aborted_when_missing_saves(nas, tmp_path, monkeypatch):
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    game.saves = [SaveEntry("LOCALAPPDATA", "DoesNotExist/Anywhere")]
    settings = _settings(base_url)
    from savesync.webdav_client import make_client

    client = make_client(settings)
    with pytest.raises(BackupAborted):
        backup_game(client, game, settings)


def test_backup_after_remote_deleted(nas, tmp_path, monkeypatch):
    """NAS 存档被删(save_*.zip 全删)后,本地无变化也应直接重新备份,不判「无变化」"""
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    from savesync.webdav_client import make_client

    client = make_client(settings)
    backup_game(client, game, settings)
    # 删除 NAS 上的所有 save_*.zip(模拟手动删存档)
    gdir = nas_root / "savesync" / "testgame"
    for f in gdir.glob("save_*.zip"):
        client.remove(f"savesync/testgame/{f.name}")
    # 本地无变化,但远端已无备份 → 直接重新备份
    res = backup_game(client, game, settings)
    assert res["files"] == 2
    assert len(list(gdir.glob("save_*.zip"))) == 1


def test_history_keep_zero(nas, tmp_path, monkeypatch):
    """history_keep=0 时只保留最新 1 份(备份后旧版本被清理)"""
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    settings.data["sync"]["history_keep"] = 0
    from savesync.webdav_client import make_client

    client = make_client(settings)
    backup_game(client, game, settings)
    backup_game(client, game, settings, force=True)
    gdir = nas_root / "savesync" / "testgame"
    assert len(list(gdir.glob("save_*.zip"))) == 1


def test_history_cleanup(nas, tmp_path, monkeypatch):
    """备份超出保留份数时,最旧的被删除"""
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    settings.data["sync"]["history_keep"] = 2
    from savesync.webdav_client import make_client

    client = make_client(settings)
    backup_game(client, game, settings)
    backup_game(client, game, settings, force=True)
    backup_game(client, game, settings, force=True)
    saves = list((nas_root / "savesync" / "testgame").glob("save_*.zip"))
    assert len(saves) == 2


def test_list_and_restore_specific_version(nas, tmp_path, monkeypatch):
    """列出历史版本 + 恢复指定旧版本"""
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    from savesync.webdav_client import list_remote_saves, make_client

    client = make_client(settings)
    backup_game(client, game, settings)
    # 改存档内容,再备份一次(产生第二版本)
    save_file = Path(os.environ["LOCALAPPDATA"]) / "TestGame" / "Save" / "slot1.sav"
    save_file.write_text("progress-v2", encoding="utf-8")
    backup_game(client, game, settings, force=True)

    # 列出两个版本
    saves = list_remote_saves(client, game.id)
    assert len(saves) == 2
    # 恢复第一个(旧的 progress-A)版本
    old_zip = saves[0]["name"]
    restore_game(client, game, settings, confirm_overwrite=True, remote_zip=old_zip)
    assert save_file.read_text(encoding="utf-8") == "progress-A"


def test_delete_version(nas, tmp_path, monkeypatch):
    """删除指定版本"""
    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    from savesync.webdav_client import list_remote_saves, make_client

    client = make_client(settings)
    backup_game(client, game, settings)
    backup_game(client, game, settings, force=True)
    saves = list_remote_saves(client, game.id)
    assert len(saves) == 2
    # 删除最旧的一个
    client.remove(saves[0]["name"])
    assert len(list_remote_saves(client, game.id)) == 1


def test_backup_excludes_subfolder(nas, tmp_path, monkeypatch):
    """排除 backups 子目录:zip 不含它,变化检测只统计保留项,恢复不误删本地 backups"""
    import zipfile

    base_url, nas_root = nas
    game = _make_game(tmp_path, monkeypatch)
    settings = _settings(base_url)
    settings.data["sync"]["backup_keep"] = 0  # 恢复时合并,不整体移走目标
    from savesync.webdav_client import make_client

    client = make_client(settings)
    # 存档根下加 backups 子目录(游戏旧存档副本)
    save_root = Path(os.environ["LOCALAPPDATA"]) / "TestGame" / "Save"
    (save_root / "backups").mkdir()
    (save_root / "backups" / "old.sav").write_text("stale", encoding="utf-8")
    game.saves = [SaveEntry("LOCALAPPDATA", "TestGame/Save", ["backups"])]

    res = backup_game(client, game, settings)
    assert res["files"] == 2  # 只算 slot1.sav + config.ini
    gdir = nas_root / "savesync" / "testgame"
    zips = list(gdir.glob("save_*.zip"))
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0]) as zf:
        names = zf.namelist()
    assert not any("backups" in n for n in names)
    assert any(n.endswith("slot1.sav") for n in names)

    # 另一台电脑恢复:本地已有的 backups 子目录应保留(合并式恢复)
    pc_b = tmp_path / "pcB_local"
    _write_save(pc_b, "progress-B-stale")
    (pc_b / "TestGame" / "Save" / "backups").mkdir(parents=True)
    (pc_b / "TestGame" / "Save" / "backups" / "local-only.sav").write_text("mine", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(pc_b))
    game.saves = [SaveEntry("LOCALAPPDATA", "TestGame/Save", ["backups"])]
    restore_game(client, game, settings)
    assert (pc_b / "TestGame" / "Save" / "slot1.sav").read_text(encoding="utf-8") == "progress-A"
    assert (pc_b / "TestGame" / "Save" / "backups" / "local-only.sav").exists()
