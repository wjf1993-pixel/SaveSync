"""游戏元数据:exe 高清图标提取、名称读取、快捷方式解析"""

import ctypes
from ctypes import wintypes
import re
from pathlib import Path

from PIL import Image, ImageOps

ICON_SIZE = 256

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
    """HICON → PIL Image(RGBA)。支持 32 位带 Alpha 图标与使用 hbmMask 透明的传统图标"""
    import win32gui
    import win32ui

    hbm_mask = hbm_color = 0
    try:
        info = win32gui.GetIconInfo(hicon)  # 5 元组: (fIcon, xHot, yHot, hbmMask, hbmColor)
        hbm_mask, hbm_color = info[3], info[4]
        if hbm_color:
            bmp = win32ui.CreateBitmapFromHandle(hbm_color)
            bi = bmp.GetInfo()
            w, h, bpp = bi["bmWidth"], bi["bmHeight"], bi["bmBitsPixel"]
            if w > 0 and h > 0 and bpp == 32:
                bits = bmp.GetBitmapBits(True)
                img = Image.frombuffer("RGBA", (w, h), bits, "raw", "BGRA", 0, 1).copy()
                # 传统 32bpp 图标(Alpha 全 0)改用 AND 掩码位图恢复透明度
                if img.getchannel("A").getextrema() == (0, 0):
                    if hbm_mask:
                        bmp_m = win32ui.CreateBitmapFromHandle(hbm_mask)
                        bi_m = bmp_m.GetInfo()
                        mask = Image.frombytes(
                            "1",
                            (bi_m["bmWidth"], bi_m["bmHeight"]),
                            bmp_m.GetBitmapBits(True),
                        ).convert("L")
                        if mask.size != img.size:
                            mask = mask.resize(img.size, Image.NEAREST)
                        img.putalpha(ImageOps.invert(mask))
                    else:
                        img.putalpha(255)
                return img

        # 兜底:低色深/单色图标用黑白双底 DrawIconEx 合成精确 Alpha
        ref_hbm = hbm_color or hbm_mask
        if not ref_hbm:
            return None
        bi = win32ui.CreateBitmapFromHandle(ref_hbm).GetInfo()
        w = bi["bmWidth"]
        h = bi["bmHeight"] // (2 if not hbm_color else 1)
        if w <= 0 or h <= 0:
            return None
        return _draw_icon_alpha(hicon, w, h)
    except Exception:
        return None
    finally:
        for hbm in (hbm_mask, hbm_color):
            if hbm:
                try:
                    win32gui.DeleteObject(hbm)
                except Exception:
                    pass
        try:
            win32gui.DestroyIcon(hicon)
        except Exception:
            pass


def _draw_icon_alpha(hicon: int, w: int, h: int) -> Image.Image | None:
    """用黑/白双背景绘制低色深 HICON 并推算 Alpha 通道"""
    import win32con
    import win32gui
    import win32ui

    def render(fill_color: int) -> Image.Image:
        hdc_screen = win32gui.GetDC(0)
        dc = win32ui.CreateDCFromHandle(hdc_screen)
        mem = dc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(dc, w, h)
        old = mem.SelectObject(bmp)
        try:
            mem.FillSolidRect((0, 0, w, h), fill_color)
            win32gui.DrawIconEx(mem.GetSafeHdc(), 0, 0, hicon, w, h, 0, None, win32con.DI_NORMAL)
            # GetBitmapBits 在 32bpp 桌面返回 BGRA,若非 32bpp 仍可退化
            bi = bmp.GetInfo()
            if bi["bmBitsPixel"] == 32:
                return Image.frombuffer("RGBA", (w, h), bmp.GetBitmapBits(True), "raw", "BGRA", 0, 1).convert("RGB")
            return Image.new("RGB", (w, h), (0, 0, 0))
        finally:
            mem.SelectObject(old)
            win32gui.DeleteObject(bmp.GetHandle())
            mem.DeleteDC()
            dc.DeleteDC()
            win32gui.ReleaseDC(0, hdc_screen)

    black = render(0x000000)
    white = render(0xFFFFFF)
    b_bytes = black.tobytes()
    w_bytes = white.tobytes()
    out = bytearray(w * h * 4)
    for i in range(0, len(b_bytes), 3):
        br, bg, bb = b_bytes[i], b_bytes[i + 1], b_bytes[i + 2]
        wr, wg, wb = w_bytes[i], w_bytes[i + 1], w_bytes[i + 2]
        a = max(0, min(255, 255 - ((wr - br + wg - bg + wb - bb) // 3)))
        j = (i // 3) * 4
        if a > 0:
            out[j] = min(255, br * 255 // a)
            out[j + 1] = min(255, bg * 255 // a)
            out[j + 2] = min(255, bb * 255 // a)
        out[j + 3] = a
    return Image.frombytes("RGBA", (w, h), bytes(out))


def extract_icon(exe_path: str | Path, size: int = ICON_SIZE) -> Image.Image | None:
    """从 exe 提取高清图标(优先 PrivateExtractIconsW 按 size 取大图,失败回退 ExtractIconEx)"""
    import win32gui

    exe = str(exe_path)
    try:
        user32 = ctypes.windll.user32
        private_extract = user32.PrivateExtractIconsW
        private_extract.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(wintypes.HICON),
            ctypes.POINTER(wintypes.UINT),
            wintypes.UINT,
            wintypes.UINT,
        ]
        private_extract.restype = wintypes.UINT
        hicon = wintypes.HICON()
        icon_id = wintypes.UINT()
        count = private_extract(exe, 0, size, size, ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0)
        if count and hicon.value:
            img = _hicon_to_pil(hicon.value)
            if img:
                return img.convert("RGBA")
    except Exception:
        pass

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


def save_icon(exe_path: str | Path, out_png: Path, size: int = ICON_SIZE) -> bool:
    """提取高清图标并保存为 PNG(失败返回 False,由调用方决定是否忽略)"""
    img = extract_icon(exe_path, size=size)
    if img is None:
        return False
    if img.size != (size, size):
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
