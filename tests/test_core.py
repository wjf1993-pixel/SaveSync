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
