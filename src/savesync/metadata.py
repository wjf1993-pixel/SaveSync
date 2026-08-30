"""游戏元数据:exe 图标提取、名称读取、快捷方式解析"""

from pathlib import Path

from PIL import Image


def get_exe_metadata(exe_path: str | Path) -> dict:
    """从 exe 版本信息读取 ProductName / FileDescription"""
    try:
        import win32api

        info = win32api.GetFileVersionInfo(str(exe_path), "\\")
        trans = info.get("VarFileInfo", {}).get("Translation", [])
        lang, cp = trans[0] if trans else (0x0409, 0x04B0)
        key = f"\\StringFileInfo\\{lang:04X}{cp:04X}\\"
        return {
            "name": info.get(key + "ProductName", ""),
            "description": info.get(key + "FileDescription", ""),
        }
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
    """名称优先级:exe 版本信息 → 目录名 → 文件名"""
    meta = get_exe_metadata(exe_path)
    name = meta.get("name") or meta.get("description") or ""
    if name.strip():
        return name.strip()
    parent = Path(exe_path).parent.name
    if parent and parent.lower() not in ("game", "games"):
        return parent
    return Path(exe_path).stem
