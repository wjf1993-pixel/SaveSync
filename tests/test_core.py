"""单元测试:锚点展开、slug、zip 安全、DPAPI 往返、配置原子写"""

import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from savesync.anchors import expand_root, expand_save_path, guess_anchor
from savesync.archive import (
    ZipSlipError,
    build_zip,
    extract_safe,
    sanitize_dirname,
    scan_dir,
)
from savesync.config import Game, SaveEntry, Settings, make_slug
from savesync.crypto import decrypt, encrypt


# ---- 锚点 ----
def test_expand_root_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert expand_root("LOCALAPPDATA") == tmp_path / "local"
    assert expand_root("APPDATA") == tmp_path / "roaming"
    assert expand_root("USERPROFILE") == tmp_path
    assert expand_root("GAME_DIR", r"D:\Games\X\game.exe") == Path(r"D:\Games\X")


def test_expand_save_path_custom():
    entry = SaveEntry(root="CUSTOM", rel=r"C:\Odd\Place\save")
    assert expand_save_path(entry) == Path(r"C:\Odd\Place\save")


def test_expand_save_path_join(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "L"))
    (tmp_path / "L").mkdir()
    entry = SaveEntry(root="LOCALAPPDATA", rel="MyGame/Save")
    assert expand_save_path(entry) == tmp_path / "L" / "MyGame" / "Save"


def test_guess_anchor(tmp_path, monkeypatch):
    # 各锚点指到独立子目录,避免真实环境的 USERPROFILE 成为祖先干扰
    for var, sub in (("LOCALAPPDATA", "L"), ("APPDATA", "R"), ("USERPROFILE", "U")):
        (tmp_path / sub).mkdir()
        monkeypatch.setenv(var, str(tmp_path / sub))
    base = tmp_path / "L" / "GameDir"
    base.mkdir(parents=True)
    (base / "Save").mkdir()
    assert guess_anchor(base / "Save") == ("LOCALAPPDATA", "GameDir/Save")
    assert guess_anchor(base) == ("LOCALAPPDATA", "GameDir")
    # 匹配不上 → None(UI 落 CUSTOM)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert guess_anchor(outside) is None


def test_make_slug():
    assert make_slug(r"D:\Games\Elden Ring\EldenRing.exe") == "eldenring"
    assert make_slug("My Game 2.exe") == "my-game-2"
    assert make_slug("___!!!.exe") == "game"


# ---- zip ----
def test_zip_roundtrip(tmp_path):
    saves = []
    for i, sub in enumerate(("A", "B")):
        d = tmp_path / "local" / sub
        d.mkdir(parents=True)
        (d / f"f{i}.txt").write_text(f"hello {i}", encoding="utf-8")
        (d / "子目录").mkdir()
        (d / "子目录" / "中文名.txt").write_text("中文", encoding="utf-8")
        saves.append(d)
    out = tmp_path / "out.zip"
    scan = build_zip(saves, out)
    assert scan.files == 4
    dest = tmp_path / "extract"
    assert extract_safe(out, dest) == 4
    assert (dest / "s0" / "f0.txt").read_text(encoding="utf-8") == "hello 0"
    assert (dest / "s1" / "子目录" / "中文名.txt").read_text(encoding="utf-8") == "中文"


def test_zip_slip_rejected(tmp_path):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("..\\..\\escape.txt", "pwned")
    with pytest.raises(ZipSlipError):
        extract_safe(evil, tmp_path / "dest")

    evil2 = tmp_path / "evil2.zip"
    with zipfile.ZipFile(evil2, "w") as zf:
        zf.writestr("C:\\abs.txt", "pwned")
    with pytest.raises(ZipSlipError):
        extract_safe(evil2, tmp_path / "dest2")


def test_scan_dir(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.bin").write_bytes(b"y" * 10)
    res = scan_dir(tmp_path)
    assert res.files == 2
    assert res.bytes == 11
    assert res.max_mtime > 0


def test_sanitize_dirname():
    assert sanitize_dirname("My Game (v2)!") == "My-Game--v2"


# ---- DPAPI ----
def test_dpapi_roundtrip():
    plain = "P@ssw0rd-中文"
    enc = encrypt(plain)
    assert enc != plain
    assert decrypt(enc) == plain
    assert encrypt("") == ""
    assert decrypt("") == ""


# ---- 配置 ----
def test_settings_defaults():
    s = Settings({})
    assert s.history_keep == 5
    assert s.backup_keep == 5
    s2 = Settings({"sync": {"history_keep": 3}})
    assert s2.history_keep == 3
    assert s2.zip_level == 6


def test_settings_password_roundtrip(tmp_path, monkeypatch):
    from savesync import paths as p

    monkeypatch.setattr(p, "data_dir", lambda: tmp_path)
    s = Settings()
    s.set_password("secret")
    s.save()
    loaded = Settings.load()
    assert loaded.get_password() == "secret"


def test_atomic_write(tmp_path):
    from savesync.config import atomic_write_json

    f = tmp_path / "x.json"
    atomic_write_json(f, {"a": 1})
    assert json.loads(f.read_text(encoding="utf-8")) == {"a": 1}
    assert not f.with_suffix(".json.tmp").exists()


def test_corrupt_config_recovers(tmp_path, monkeypatch):
    from savesync import paths as p
    from savesync.config import read_json_safe

    f = tmp_path / "games.json"
    f.write_text("{broken json", encoding="utf-8")
    monkeypatch.setattr(p, "games_path", lambda: f)
    assert read_json_safe(p.games_path(), {"games": []}) == {"games": []}
    assert f.with_suffix(".json.bak").exists()


def test_game_serialize_roundtrip():
    g = Game(
        id="mygame",
        name="我的游戏",
        exe=r"D:\Games\My\my.exe",
        saves=[SaveEntry("LOCALAPPDATA", "My/Save")],
        watch_process=["my"],
    )
    g2 = Game.from_dict(g.to_dict())
    assert g2.id == g.id
    assert g2.saves[0].root == "LOCALAPPDATA"
    assert g2.watch_process == ["my"]


def test_cleanup_backup(tmp_path, monkeypatch):
    from savesync import paths as p
    from savesync.restore import cleanup_backup

    monkeypatch.setattr(p, "data_dir", lambda: tmp_path)
    backup = p.backup_dir()
    # 游戏A:3 份
    for name in ("20200101_000000_000", "20200102_000000_000", "20200103_000000_000"):
        (backup / "gameA" / name).mkdir(parents=True)
    # 游戏B:1 份(不足保留份数,应全保留)
    (backup / "gameB" / "20200101_000000_000").mkdir(parents=True)

    cleanup_backup(2)  # 每游戏保留最近 2 份

    stamps_a = sorted(d.name for d in (backup / "gameA").iterdir())
    assert stamps_a == ["20200102_000000_000", "20200103_000000_000"]
    assert sorted(d.name for d in (backup / "gameB").iterdir()) == ["20200101_000000_000"]


def test_cleanup_backup_zero(tmp_path, monkeypatch):
    from savesync import paths as p
    from savesync.restore import cleanup_backup

    monkeypatch.setattr(p, "data_dir", lambda: tmp_path)
    backup = p.backup_dir()
    (backup / "gameA" / "20200101_000000_000").mkdir(parents=True)
    cleanup_backup(0)             # 0 = 清空全部
    assert not backup.exists()


# ---- 启动游戏 ----
def test_clean_launch_env_strips_pyinstaller(monkeypatch):
    from savesync.process import _clean_launch_env

    fake_mei = r"D:\SaveSync\dist\SaveSync\_internal"
    monkeypatch.setattr(sys, "_MEIPASS", fake_mei, raising=False)
    monkeypatch.setenv("QT_PLUGIN_PATH", fake_mei + r"\PySide6\plugins")
    monkeypatch.setenv("QML2_IMPORT_PATH", fake_mei + r"\PySide6\qml")
    sys_dir = r"C:\Windows\System32"
    monkeypatch.setenv("PATH", f"{fake_mei}{os.pathsep}{sys_dir}")

    env = _clean_launch_env()
    assert "QT_PLUGIN_PATH" not in env
    assert "QML2_IMPORT_PATH" not in env
    assert fake_mei not in env["PATH"].split(os.pathsep)
    assert sys_dir in env["PATH"].split(os.pathsep)


def test_launch_game_sets_cwd_and_args(tmp_path, monkeypatch):
    from savesync import process as proc_mod

    exe = tmp_path / "Game" / "PRAGMATA.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")

    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(proc_mod.subprocess, "Popen", fake_popen)
    proc_mod.launch_game(str(exe), '-dx12 -name "a b"')

    assert captured["kwargs"]["cwd"] == str(exe.parent)
    assert captured["kwargs"]["close_fds"] is True
    assert captured["cmd"] == f'"{exe}" -dx12 -name "a b"'

    proc_mod.launch_game(str(exe), "")
    assert captured["cmd"] == [str(exe)]


def test_launch_game_uac_fallback(tmp_path, monkeypatch):
    from savesync import process as proc_mod

    exe = tmp_path / "Game" / "AdminGame.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")

    def raise_740(*args, **kwargs):
        err = OSError("elevation required")
        err.winerror = 740
        raise err

    called = {}

    class FakeShell32:
        def ShellExecuteW(self, hwnd, op, file, params, directory, show):
            called["args"] = (hwnd, op, file, params, directory, show)
            return 42

    monkeypatch.setattr(proc_mod.subprocess, "Popen", raise_740)
    monkeypatch.setattr(proc_mod.ctypes, "WinDLL", lambda *a, **kw: FakeShell32())

    proc_mod.launch_game(str(exe), "-arg1")
    assert called["args"] == (None, "runas", str(exe), "-arg1", str(exe.parent), 1)


# ---- 名称识别 ----
def test_guess_game_name_skips_tech_dirs_and_generic_meta(monkeypatch):
    from savesync import metadata

    # 1. 元数据缺失时:跳过 Win64MasterMasterSteamPGO 等技术目录,优先取 exe 文件名
    monkeypatch.setattr(metadata, "get_exe_metadata", lambda _: {"name": "", "description": ""})
    assert (
        metadata.guess_game_name(
            r"G:\Kingdom Come Deliverance II Mysteria Ecclesiae\Bin\Win64MasterMasterSteamPGO\KingdomCome.exe"
        )
        == "KingdomCome"
    )
    assert (
        metadata.guess_game_name(r"D:\Games\CoolGame\Binaries\Win64\CoolGame-Win64-Shipping.exe")
        == "CoolGame"
    )
    # 若 exe 本身也是通用名(如 Game.exe),则向上跳过技术目录找游戏目录名
    assert (
        metadata.guess_game_name(r"D:\Games\MyAwesomeGame\Bin\Win64\Game.exe")
        == "MyAwesomeGame"
    )

    # 2. 忽略 Unreal BootstrapPackagedGame 等引擎占位元数据
    monkeypatch.setattr(
        metadata,
        "get_exe_metadata",
        lambda _: {"name": "BootstrapPackagedGame", "description": "BootstrapPackagedGame"},
    )
    assert metadata.guess_game_name(r"E:\AbioticFactor\AbioticFactor.exe") == "AbioticFactor"

    # 3. ProductName 是短代号而 FileDescription 是完整标题时优先取完整标题
    monkeypatch.setattr(
        metadata,
        "get_exe_metadata",
        lambda _: {"name": "KCD2", "description": "Kingdom Come: Deliverance II"},
    )
    assert (
        metadata.guess_game_name(
            r"G:\Kingdom Come Deliverance II Mysteria Ecclesiae\Bin\Win64MasterMasterSteamPGO\KingdomCome.exe"
        )
        == "Kingdom Come: Deliverance II"
    )


# ---- 高清图标提取 ----
def test_extract_and_save_hires_icon(tmp_path):
    from PIL import Image
    from savesync.metadata import ICON_SIZE, extract_icon, save_icon

    notepad = Path(r"C:\Windows\System32\notepad.exe")
    if not notepad.exists():
        pytest.skip("notepad.exe unavailable")

    img = extract_icon(notepad)
    assert img is not None
    assert img.size == (ICON_SIZE, ICON_SIZE)
    assert img.mode == "RGBA"
    # 确保未退化成全透明
    assert img.getchannel("A").getextrema()[1] > 0

    out = tmp_path / "icon.png"
    assert save_icon(notepad, out) is True
    with Image.open(out) as saved:
        assert saved.size == (ICON_SIZE, ICON_SIZE)



# ---- NAS 冷启动:连通预热与建目录重试 ----
def test_warm_up_ok_when_reachable():
    from savesync.webdav_client import warm_up

    class Fake:
        def exists(self, p):
            return False  # 404 → exists 返回 False,说明服务可达

    warm_up(Fake(), base_delay=0)  # 不应抛异常


def test_warm_up_retries_then_succeeds():
    import httpx

    from savesync.webdav_client import warm_up

    calls = {"n": 0}

    class Fake:
        def exists(self, p):
            calls["n"] += 1
            if calls["n"] < 3:
                raise httpx.ConnectError("refused")
            return True

    warm_up(Fake(), attempts=4, base_delay=0)
    assert calls["n"] == 3


def test_warm_up_raises_on_unreachable():
    from webdav4.client import Client

    from savesync.webdav_client import DavError, warm_up

    c = Client("http://127.0.0.1:9/")  # 必然拒绝连接
    with pytest.raises(DavError):
        warm_up(c, attempts=2, base_delay=0)


def test_ensure_dir_retries_cold_start():
    import httpx

    from savesync.webdav_client import ensure_dir

    state = {"fail": 1, "mkdir": []}

    class Fake:
        def exists(self, p):
            if state["fail"] > 0:
                state["fail"] -= 1
                raise httpx.ConnectError("refused")
            return p.endswith("/x")

        def mkdir(self, p):
            state["mkdir"].append(p)

    ensure_dir(Fake(), "savesync/x")
    assert state["mkdir"] == ["/savesync"]  # 逐级路径带前导斜杠


# ---- 排除子目录 ----
def test_save_entry_excludes_roundtrip():
    e = SaveEntry("APPDATA", "Glaiel Games/Mewgenics/76561198113282212/saves", ["backups"])
    d = e.to_dict()
    assert d["excludes"] == ["backups"]
    assert SaveEntry.from_dict(d).excludes == ["backups"]
    # 老配置无 excludes 字段 → 默认空
    assert SaveEntry.from_dict({"root": "CUSTOM", "rel": r"C:\x"}).excludes == []


def test_scan_dir_excludes(tmp_path):
    (tmp_path / "slot1.sav").write_text("x")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "old.sav").write_text("y" * 100)
    (tmp_path / "backups" / "deep").mkdir()
    (tmp_path / "backups" / "deep" / "d.sav").write_text("z")
    assert scan_dir(tmp_path).files == 3
    assert scan_dir(tmp_path, ["backups"]).files == 1
    assert scan_dir(tmp_path, ["slot1.sav"]).files == 2


def test_build_zip_excludes(tmp_path):
    d = tmp_path / "saves"
    d.mkdir()
    (d / "slot1.sav").write_text("keep")
    (d / "backups").mkdir()
    (d / "backups" / "old.sav").write_text("drop")
    (d / "backups" / "deep").mkdir()
    (d / "backups" / "deep" / "d.sav").write_text("drop2")
    out = tmp_path / "out.zip"
    res = build_zip([d], out, excludes_per_entry=[["backups"]])
    assert res.files == 1
    with zipfile.ZipFile(out) as zf:
        assert zf.namelist() == ["s0/slot1.sav"]
    # 无排除时包含全部
    assert build_zip([d], tmp_path / "all.zip").files == 3
