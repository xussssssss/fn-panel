"""文件管理：根目录白名单 + 路径规范化 + 拒绝 .. + 流式分块传输。

所有路径先解析为绝对路径再校验是否位于允许根目录内；
任何越界请求在落盘/读取前被拒绝并写审计。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .auth import AuthError, User
from .config import Settings

CHUNK_SIZE = 64 * 1024


def allowed_roots(settings: Settings) -> list[Path]:
    """允许访问的根目录；默认仅数据目录，生产环境用环境变量显式声明。"""
    raw = os.environ.get("FNPANEL_FILE_ROOTS", "")
    roots: list[Path] = []
    if raw:
        for item in raw.split(os.pathsep):
            item = item.strip()
            if item:
                roots.append(Path(item).expanduser().resolve())
    if not roots:
        roots.append(settings.data_dir.resolve())
    return roots


def resolve_path(settings: Settings, requested: str) -> Path:
    """路径规范化 + 越界拒绝。符号链接也按真实路径判断。"""
    if not isinstance(requested, str) or not requested.strip():
        raise AuthError(400, "路径不能为空")
    if ".." in Path(requested).parts:
        raise AuthError(403, "路径穿越被拒绝：不允许 ..")
    raw = Path(requested).expanduser()
    candidate = (raw if raw.is_absolute() else allowed_roots(settings)[0] / raw).resolve()
    for root in allowed_roots(settings):
        try:
            if candidate.is_relative_to(root):
                return candidate
        except AttributeError:  # Python < 3.9 兼容兜底
            if str(candidate).startswith(str(root)):
                return candidate
    raise AuthError(403, "路径不在允许访问的根目录内")


def _audit(settings: Settings, user: User, action: str, target: str, result: str = "success") -> None:
    from .audit import record
    record(settings, user.fnos_userid, action, target, result,
           user.display_name, auth_source=user.auth_source)


def list_dir(settings: Settings, path: str, user: User) -> dict:
    target = resolve_path(settings, path)
    if not target.exists():
        raise AuthError(404, "目录不存在")
    if not target.is_dir():
        raise AuthError(400, "目标不是目录")
    entries: list[dict[str, Any]] = []
    try:
        with os.scandir(target) as scanner:
            for entry in scanner:
                try:
                    stat = entry.stat(follow_symlinks=False)
                    entries.append({
                        "name": entry.name,
                        "type": "dir" if entry.is_dir(follow_symlinks=False) else "file",
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                    })
                except OSError:
                    continue
    except OSError as exc:
        raise AuthError(500, f"读取目录失败：{exc.strerror or exc}") from None
    _audit(settings, user, "file.browse", str(target))
    return {"path": str(target), "entries": entries, "total": len(entries)}


def read_file(settings: Settings, path: str, user: User, offset: int = 0, limit: int = CHUNK_SIZE) -> dict:
    """分块读取（base64 编码），避免一次性把大文件载入内存。"""
    import base64
    target = resolve_path(settings, path)
    if not target.is_file():
        raise AuthError(404, "文件不存在")
    offset = max(0, int(offset))
    limit = min(max(1, int(limit)), CHUNK_SIZE * 4)
    with target.open("rb") as fh:
        fh.seek(offset)
        chunk = fh.read(limit)
        fh.seek(0, os.SEEK_END)
        total = fh.tell()
    _audit(settings, user, "file.read", str(target))
    return {
        "path": str(target), "offset": offset, "total": total,
        "size": len(chunk), "data": base64.b64encode(chunk).decode("ascii"),
    }


def write_file(settings: Settings, path: str, data: bytes, user: User, append: bool = False) -> dict:
    target = resolve_path(settings, path)
    if target.exists() and target.is_dir():
        raise AuthError(400, "目标为目录，不可写入")
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "ab" if append else "wb"
    with target.open(mode) as fh:
        fh.write(data)
    _audit(settings, user, "file.write", str(target))
    return {"path": str(target), "written": len(data)}


def delete_path(settings: Settings, path: str, user: User) -> dict:
    target = resolve_path(settings, path)
    if not target.exists():
        raise AuthError(404, "目标不存在")
    if target.is_dir():
        target.rmdir()  # 只允许删空目录，避免误删整棵目录树
    else:
        target.unlink()
    _audit(settings, user, "file.delete", str(target))
    return {"path": str(target), "deleted": True}
