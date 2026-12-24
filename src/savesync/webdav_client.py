"""WebDAV 客户端封装:URL 规范化、证书开关、错误分类、重试"""

import time
from functools import wraps

from webdav4.client import (
    BadGatewayError,
    Client,
    ClientError,
    HTTPStatusError,
)

from .config import Settings


class DavError(Exception):
    """用户可读的 WebDAV 错误,message 直接用于 UI 提示"""

    def __init__(self, message: str, category: str = "unknown"):
        super().__init__(message)
        self.category = category  # auth | cert | network | notfound | storage | conflict | unknown


def normalize_url(url: str) -> str:
    """补协议(默认 https)与末尾斜杠"""
    url = (url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    return url if url.endswith("/") else url + "/"


def make_client(settings: Settings) -> Client:
    """构造 webdav4 同步客户端;忽略证书通过底层 httpx verify 实现"""
    url = normalize_url(settings.webdav_url)
    if not url:
        raise DavError("尚未配置 WebDAV 地址,请先到设置中填写", "config")
    kwargs = {"verify": not settings.ignore_cert}
    if settings.webdav_username:
        kwargs["auth"] = (settings.webdav_username, settings.get_password())
    return Client(url, **kwargs)


def classify_error(e: Exception) -> DavError:
    """把 webdav4/httpx 异常转成用户可读的 DavError"""
    if isinstance(e, DavError):
        return e
    # webdav4 的 HTTPError 可能不带 status_code 属性,统一从响应对象取
    resp = getattr(e, "response", None) or getattr(e, "http_resp", None)
    code = getattr(resp, "status_code", 0) if resp is not None else 0
    if isinstance(e, HTTPStatusError) or code:
        if code in (401, 403):
            return DavError("认证失败(401):用户名或密码错误,请检查设置", "auth")
        if code == 404:
            return DavError("远端路径不存在(404)", "notfound")
        if code == 405:
            return DavError("该地址不支持 WebDAV(405),请确认地址含 /dav 等正确的 WebDAV 入口路径", "notfound")
        if code == 429:
            return DavError("请求过于频繁(429),已被服务器限流,请稍等几分钟再试", "network")
        if code == 507:
            return DavError("NAS 存储空间不足(507),建议清理历史版本", "storage")
        if code == 409:
            return DavError("远端路径冲突(409)", "conflict")
        if code >= 500:
            return DavError(f"NAS 服务器错误({code})", "server")
        return DavError(f"HTTP 错误({code})", "unknown")
    if isinstance(e, ClientError):
        return DavError("客户端请求错误", "unknown")
    if isinstance(e, BadGatewayError):
        return DavError("NAS 网关错误(502/504),请稍后重试", "network")
    msg = str(e) or type(e).__name__
    low = msg.lower()
    if "certificate" in low or "ssl" in low or "verify" in low:
        return DavError(
            "SSL 证书校验失败:若 NAS 使用自签名证书,请在设置中开启「忽略证书错误」", "cert"
        )
    if "timed out" in low or "timeout" in low or "connect" in low or "unreachable" in low or "refused" in low:
        return DavError("无法连接 NAS:请检查网络与 WebDAV 地址", "network")
    return DavError(f"WebDAV 操作失败: {msg}", "unknown")


def with_retry(times: int = 2, base_delay: float = 1.5):
    """指数退避重试;认证/证书类错误不重试"""

    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            last: Exception | None = None
            for attempt in range(times + 1):
                try:
                    return fn(*args, **kwargs)
                except Exception as e:  # noqa: BLE001 - 统一走 classify
                    last = e
                    dav = classify_error(e)
                    if dav.category in ("auth", "cert", "config", "storage", "conflict"):
                        raise dav
                    if attempt < times:
                        time.sleep(base_delay * (2**attempt))
            raise classify_error(last)
        return wrapper

    return deco


def warm_up(client: Client, progress=None, attempts: int = 4, base_delay: float = 2.0) -> None:
    """NAS 长时间未访问可能休眠/冷启动:轻量探测并给足唤醒窗口,避免首个请求即失败。
    探测 /savesync 是否存在;404(exists 返回 False)同样说明服务可达。
    auth/cert/config 类错误不做无谓重试,直接抛出。""" 
    from . import paths

    last: DavError | None = None
    for i in range(attempts):
        try:
            client.exists(paths.REMOTE_ROOT)
            return
        except Exception as e:
            last = classify_error(e)
            if last.category in ("auth", "cert", "config"):
                raise last
        if i < attempts - 1:
            if progress:
                progress(f"NAS 暂未响应(可能正在唤醒),重试 {i + 2}/{attempts}…", -1.0)
            time.sleep(base_delay * (2**i))
    raise last if last else DavError("无法连接 NAS")


def ensure_dir(client: Client, path: str) -> None:
    """幂等逐级建目录(MKCOL 要求父目录存在,须从根逐级创建);每级带重试,容忍 NAS 冷启动"""
    _exists = with_retry()(client.exists)
    _mkdir = with_retry()(client.mkdir)
    parts = [p for p in path.strip("/").split("/") if p]
    cur = ""
    for part in parts:
        cur = f"{cur}/{part}"
        try:
            if not _exists(cur):
                _mkdir(cur)
        except Exception as e:
            raise classify_error(e)


def cleanup_stale_tmp(client: Client, remote_tmp: str) -> None:
    """清理上次中断残留的 .tmp 文件"""
    try:
        if client.exists(remote_tmp):
            client.remove(remote_tmp)
    except Exception:
        pass


def list_remote_saves(client: Client, game_id: str) -> list[dict]:
    """列出 NAS 上某游戏目录下的所有 save_*.zip,按文件名(时间戳)升序"""
    from . import paths

    try:
        entries = with_retry()(client.ls)(paths.remote_game_dir(game_id))
    except Exception:
        return []
    saves = [
        e for e in entries
        if isinstance(e, dict)
        and str(e.get("name", "")).endswith(".zip")
        and "/save_" in str(e.get("name", ""))
    ]
    saves.sort(key=lambda e: str(e.get("name", "")))
    return saves
