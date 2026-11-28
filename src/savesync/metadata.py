"""游戏元数据:exe 图标提取、名称读取、快捷方式解析"""

import re
from pathlib import Path

from PIL import Image

_GENERIC_NAMES = {
    "bootstrappackagedgame",
    "unrealengine",
    "unreal engine",
    "ue4",
    "ue5",
    "ue4game",
    "ue5game",
    "unity",
    "unityplayer",
    "godot",
    "godot engine",
    "game",
    "games",
    "application",
    "app",
    "launcher",
    "client",
    "main",
    "start",
    "run",
    "play",
    "setup",
    "bootstrap",
    "shipping",
    "todo",
}

_TECH_DIR_RE = re.compile(
    r"^(?:bin(?:aries)?(?:32|64)?|win(?:32|64).*|x(?:86|64)|amd64|"
    r"retail|shipping|release|debug|build|dist|engine|app|games?|content|data|system)$",
    re.IGNORECASE,
)

_SHIPPING_SUFFIX_RE = re.compile(
    r"(?:[-_](?:win(?:32|64|gdk)[-_]shipping|win(?:32|64)|x(?:64|86)|shipping))+$",
    re.IGNORECASE,
)


def _is_generic_name(val: str) -> bool:
    s = val.strip()
    if not s:
        return True
    low = s.lower()
    return (
        low in _GENERIC_NAMES
        or low.endswith(".exe")
        or low.startswith("todo:")
        or s.startswith("<")
    )


def get_exe_metadata(exe_path: str | Path) -> dict:
    """从 exe 版本信息读取 ProductName / FileDescription"""
    try:
        import win32api

        exe = str(exe_path)
        try:
            trans = list(win32api.GetFileVersionInfo(exe, r"\VarFileInfo\Translation") or [])
        except Exception:
            trans = []
        for fallback in ((0x0409, 0x04B0), (0x0000, 0x04B0)):
            if fallback not in trans:
                trans.append(fallback)
        name = ""
        desc = ""
        for lang, cp in trans:
            key = f"\\StringFileInfo\\{lang:04X}{cp:04X}\\"
            if not name:
                try:
                    name = (win32api.GetFileVersionInfo(exe, key + "ProductName") or "").strip()
                except Exception:
                    pass
            if not desc:
                try:
                    desc = (win32api.GetFileVersionInfo(exe, key + "FileDescription") or "").strip()
                except Exception:
                    pass
            if name and desc:
                break
        return {"name": name, "description": desc}
    except Exception:
        return {"name": "", "description": ""}


def resolve_lnk(lnk_path: str | Path) -> str | None:
    """解析 .lnk 快捷方式的目标路径"""
    try:
        import win32com.client

        shell = win32com.client.Dispatch("WScript.Shell")
        target = shell.CreateShortcut(str(lnk_path)).Targetpath
        return target or None
    except Exception:
        return None


def _hicon_to_pil(hicon: int) -> Image.Image | None:
    """HICON → PIL Image(BGRA)。GetIconInfo 返回 5 元组 (fIcon, xHot, yHot, hbmMask, hbmColor)"""
    import win32gui
    import win32ui

    try:
        info = win32gui.GetIconInfo(hicon)  # 5 元组
        hbm = info[4] or info[3]  # hbmColor 优先,退化 hbmMask
        if not hbm:
            return None
        bmp = win32ui.CreateBitmapFromHandle(hbm)
        w, h = bmp.GetInfo()["bmWidth"], bmp.GetInfo()["bmHeight"]
        if w <= 0 or h <= 0:
            return None
        bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGBA", (w, h), bits, "raw", "BGRA", 0, 1).copy()
        return img
    except Exception:
        return None
    finally:
        try:
            win32gui.DestroyIcon(hicon)
        except Exception:
            pass


def extract_icon(exe_path: str | Path) -> Image.Image | None:
    """从 exe 提取图标(ExtractIconEx 取 32x32 大图标),返回 RGBA PIL Image;失败返回 None"""
    import win32gui

    exe = str(exe_path)
    large = small = []
    try:
        large, small = win32gui.ExtractIconEx(exe, 0)
        if large:
            img = _hicon_to_pil(large[0])
            if img:
                return img.convert("RGBA")
    except Exception:
        return None
    finally:
        for h in (small + large[1:]):  # 清理未使用的图标句柄
            try:
                win32gui.DestroyIcon(h)
            except Exception:
                pass
    return None


def save_icon(exe_path: str | Path, out_png: Path, size: int = 128) -> bool:
    """提取图标并保存为 PNG(失败返回 False,由调用方决定是否忽略)"""
    img = extract_icon(exe_path)
    if img is None:
        return False
    img = img.resize((size, size), Image.LANCZOS)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return True


def guess_game_name(exe_path: str | Path) -> str:
    """名称优先级:exe 有效版本信息 → 去后缀 exe 名 → 向上跳过技术目录名"""
    meta = get_exe_metadata(exe_path)
    prod = (meta.get("name") or "").strip()
    desc = (meta.get("description") or "").strip()
    if _is_generic_name(prod):
        prod = ""
    if _is_generic_name(desc):
        desc = ""
    # 当 ProductName 只是短代号(如 KCD2)而 FileDescription 是完整标题(如 Kingdom Come: Deliverance II)时优先用完整标题
    if desc and (not prod or (len(prod) <= 5 and len(desc) > len(prod))):
        return desc
    if prod:
        return prod

    p = Path(exe_path)
    cleaned_stem = _SHIPPING_SUFFIX_RE.sub("", p.stem).strip()
    if cleaned_stem and not _is_generic_name(cleaned_stem):
        return cleaned_stem

    for parent in p.parents:
        if parent.name and not _TECH_DIR_RE.match(parent.name):
            return parent.name
    return p.stem
