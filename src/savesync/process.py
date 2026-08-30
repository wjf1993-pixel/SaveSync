"""进程检测:备份/恢复前确认游戏未运行,防存档被占用或写一半"""

import psutil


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
