"""进程检测与游戏启动:备份/恢复前确认游戏未运行;启动游戏时切工作目录并隔离打包环境"""

import ctypes
import os
import shlex
import subprocess
import sys
from pathlib import Path

import psutil


def _clean_launch_env() -> dict[str, str]:
    """剔除 PyInstaller 注入的 Qt/内部路径环境变量,防止污染游戏子进程"""
    env = os.environ.copy()
    for key in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "_MEIPASS2"):
        env.pop(key, None)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and "PATH" in env:
        norm_mei = os.path.normcase(os.path.normpath(meipass))
        parts = [
            p
            for p in env["PATH"].split(os.pathsep)
            if os.path.normcase(os.path.normpath(p)) != norm_mei
        ]
        env["PATH"] = os.pathsep.join(parts)
    return env


def launch_game(exe: str, args: str = "") -> None:
    """以游戏所在目录为工作目录启动游戏;遇需管理员权限(WinError 740)自动走 UAC 提权"""
    exe_path = Path(os.path.abspath(exe))
    work_dir = str(exe_path.parent)
    env = _clean_launch_env()
    arg_str = args.strip()

    if sys.platform != "win32":
        cmd = [str(exe_path)] + (shlex.split(arg_str) if arg_str else [])
        subprocess.Popen(cmd, cwd=work_dir, env=env, close_fds=True)
        return

    cmd: list[str] | str = f'"{exe_path}" {arg_str}' if arg_str else [str(exe_path)]
    try:
        subprocess.Popen(
            cmd,
            cwd=work_dir,
            env=env,
            close_fds=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    except OSError as e:
        if getattr(e, "winerror", None) != 740:
            raise
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        rc = shell32.ShellExecuteW(
            None, "runas", str(exe_path), arg_str or None, work_dir, 1
        )
        if rc <= 32:
            if ctypes.get_last_error() == 1223:  # ERROR_CANCELLED: 用户取消了 UAC 提示
                return
            raise OSError(f"ShellExecuteW 提权启动失败 (返回码 {rc})") from e


def find_running(process_names: list[str]) -> list[str]:
    """按进程名(不区分大小写,不含 .exe)匹配,返回正在运行的名字列表"""
    wanted = {
        n.lower().removesuffix(".exe") for n in process_names if n and n.strip()
    }
    if not wanted:
        return []
    running = []
    for p in psutil.process_iter(["name"]):
        try:
            name = (p.info["name"] or "").lower().removesuffix(".exe")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if name in wanted and name not in running:
            running.append(name)
    return running
