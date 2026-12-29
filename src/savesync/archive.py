"""存档扫描 / zip 打包 / 安全解压(zip-slip 防护)"""

import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class ZipSlipError(Exception):
    """zip 条目包含绝对路径 / .. / 盘符等危险路径"""


@dataclass
class ScanResult:
    files: int = 0
    bytes: int = 0
    max_mtime: float = 0.0

    def snapshot(self) -> dict:
        """变化检测用快照"""
        return {"files": self.files, "bytes": self.bytes, "max_mtime": self.max_mtime}

    @classmethod
    def from_snapshot(cls, d: dict | None) -> "ScanResult | None":
        if not d:
            return None
        return cls(
            files=int(d.get("files", 0)),
            bytes=int(d.get("bytes", 0)),
            max_mtime=float(d.get("max_mtime", 0.0)),
        )


def _normalize_excludes(excludes) -> list[Path]:
    """排除路径(相对条目根目录) → Path 列表;只认相对路径,丢弃绝对/越界项"""
    out: list[Path] = []
    for e in excludes or ():
        s = str(e).strip().replace("\\", "/")
        if not s or s == ".":
            continue
        p = Path(s)
        if p.is_absolute() or ".." in p.parts:
            continue
        out.append(p)
    return out


def _is_excluded(rel: Path, excludes: list[Path]) -> bool:
    """rel(相对条目根目录)是否命中排除:等于排除项或位于其子树下"""
    return any(rel == ex or ex in rel.parents for ex in excludes)


def scan_dir(path: Path, excludes=()) -> ScanResult:
    """递归统计文件数 / 总字节 / 最新 mtime;跳过符号链接与排除项"""
    result = ScanResult()
    if not path.exists():
        return result
    excl = _normalize_excludes(excludes)
    for root, dirs, files in os_walk_no_symlink(path):
        rel_root = Path(root).relative_to(path)
        if excl:
            dirs[:] = [d for d in dirs if not _is_excluded(rel_root / d, excl)]
        for name in files:
            if excl and _is_excluded(rel_root / name, excl):
                continue
            fp = Path(root) / name
            try:
                st = fp.stat()
            except OSError:
                continue
            result.files += 1
            result.bytes += st.st_size
            result.max_mtime = max(result.max_mtime, st.st_mtime)
    return result


def os_walk_no_symlink(path: Path):
    import os

    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not (Path(root) / d).is_symlink()]
        yield root, dirs, files


def sanitize_dirname(name: str) -> str:
    """zip 内条目目录名清洗(只保留安全字符)"""
    cleaned = "".join(c if c.isalnum() or c in "-_" else "-" for c in name).strip("-")
    return cleaned or "save"


def build_zip(
    save_paths: list[Path],
    out_zip: Path,
    level: int = 6,
    on_file: Callable[[int], None] | None = None,
    excludes_per_entry: list[list[str]] | None = None,
) -> ScanResult:
    """
    打包多个存档路径到一个 zip。

    结构:zip 内按条目序号分顶层目录 `s0/`、`s1/` …,恢复时按 manifest 条目顺序还原。
    文件以相对各条目根目录的路径存放。
    """
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    result = ScanResult()
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as zf:
        for i, base in enumerate(save_paths):
            prefix = f"s{i}/"
            excl = _normalize_excludes(
                excludes_per_entry[i]
                if excludes_per_entry and i < len(excludes_per_entry)
                else ()
            )
            if base.is_file():
                if excl and _is_excluded(Path(base.name), excl):
                    continue
                zf.write(base, prefix + base.name)
                st = base.stat()
                result.files += 1
                result.bytes += st.st_size
                result.max_mtime = max(result.max_mtime, st.st_mtime)
                if on_file:
                    on_file(result.files)
                continue
            if not base.is_dir():
                continue
            for root, dirs, files in os_walk_no_symlink(base):
                rel_root = Path(root).relative_to(base)
                dirs[:] = [
                    d for d in dirs
                    if not (Path(root) / d).is_symlink()
                    and not _is_excluded(rel_root / d, excl)
                ]
                for name in files:
                    if _is_excluded(rel_root / name, excl):
                        continue
                    fp = Path(root) / name
                    if fp.is_symlink():
                        continue
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    arc = prefix + (rel_root / name).as_posix()
                    zf.write(fp, arc)
                    result.files += 1
                    result.bytes += st.st_size
                    result.max_mtime = max(result.max_mtime, st.st_mtime)
                    if on_file:
                        on_file(result.files)
    return result


def _check_entry_name(name: str) -> None:
    """zip-slip 防护:拒绝绝对路径、盘符、.. 路径段"""
    if name.startswith("/") or name.startswith("\\"):
        raise ZipSlipError(f"绝对路径条目: {name}")
    if len(name) >= 2 and name[1] == ":":
        raise ZipSlipError(f"盘符条目: {name}")
    parts = Path(name).parts
    if ".." in parts:
        raise ZipSlipError(f"越界路径条目: {name}")


def extract_safe(zip_path: Path, dest: Path) -> int:
    """安全解压到 dest,返回解压文件数;任何危险条目立即中止"""
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            _check_entry_name(info.filename)
            target = dest / info.filename
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            # 目标文件若是已存在的目录(恶意 zip 结构),跳过该条目
            if target.exists() and target.is_dir():
                continue
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    return count
