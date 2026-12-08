#!/usr/bin/env python3
"""构建 fnPanel .fpk 安装包（Python 标准库实现，无需 fnpack）。

.fpk 本质是 gzip 压缩的 tar 包，包含：
  manifest / ICON.PNG / ICON_256.PNG / cmd / config / wizard / app.tgz
app.tgz 是应用运行文件（app/ 目录）的 tar.gz。

用临时目录组装，排除 node_modules / 测试 / 运行时数据 / 文档原型，
产物放到项目 dist/ 目录。

用法：
    python scripts/build_fpk.py
"""
from __future__ import annotations

import io
import shutil
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPNAME = "fnpanel"

INCLUDE_FILES = ("manifest", "ICON.PNG", "ICON_256.PNG")
INCLUDE_DIRS = ("config", "cmd", "wizard")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", "Thumbs.db")


def tar_add(tar: tarfile.TarFile, src: Path, arcname: str) -> None:
    """把文件/目录加入 tar，固定 mtime 保证可复现。

    cmd/ 下的生命周期脚本必须带执行位，否则 fnOS 无法调用。
    """
    def filter_func(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        if arcname == "cmd" or arcname.startswith("cmd/") or "/cmd/" in arcname:
            if info.isfile():
                info.mode = 0o755
        return info

    if src.is_dir():
        tar.add(str(src), arcname=arcname, recursive=True, filter=filter_func)
    else:
        tar.add(str(src), arcname=arcname, recursive=False, filter=filter_func)


def make_app_tgz() -> bytes:
    """把 app/ 目录打成 tar.gz（app.tgz 内容）。"""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=9) as tar:
        for child in sorted((ROOT / "app").iterdir()):
            tar_add(tar, child, child.name)
    return buf.getvalue()


def build() -> Path:
    stage = Path(tempfile.gettempdir()) / f"fnpanel-fpk-{int(time.time())}"
    stage.mkdir(parents=True)

    for name in INCLUDE_FILES:
        src = ROOT / name
        if not src.is_file():
            raise SystemExit(f"缺少打包必需文件: {src}")
        shutil.copy2(src, stage / name)

    for name in INCLUDE_DIRS:
        src = ROOT / name
        if not src.is_dir():
            raise SystemExit(f"缺少打包必需目录: {src}")
        shutil.copytree(src, stage / name, ignore=IGNORE)

    app_tgz = make_app_tgz()
    (stage / "app.tgz").write_bytes(app_tgz)

    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    fpk = dist / f"{APPNAME}.fpk"

    with tarfile.open(fpk, "w:gz", compresslevel=9) as tar:
        # 顶层元数据与配置
        for name in ("manifest", "ICON.PNG", "ICON_256.PNG", "app.tgz"):
            tar_add(tar, stage / name, name)
        for name in INCLUDE_DIRS:
            tar_add(tar, stage / name, name)

    return fpk


def verify(fpk: Path) -> None:
    """验证包结构，并校验 app.tgz 内容。"""
    required = {"manifest", "ICON.PNG", "ICON_256.PNG", "app.tgz",
                "cmd", "config", "wizard"}
    with tarfile.open(fpk, "r:gz") as tar:
        names = {m.name.rstrip("/") for m in tar.getmembers()}
        top = {n.split("/")[0] for n in names}
        missing = required - top
        if missing:
            raise SystemExit(f"包内缺少必需项: {sorted(missing)}")
        forbidden = [n for n in names if "node_modules" in n or "__pycache__" in n]
        if forbidden:
            raise SystemExit(f"包内混入开发文件: {forbidden[:5]}")
        print(f"[verify] .fpk 顶层项: {sorted(top)}")
        print(f"[verify] .fpk 条目数: {len(names)}")

        app_data = tar.extractfile("app.tgz")
        if app_data is None:
            raise SystemExit("app.tgz 不可读")
        with tarfile.open(fileobj=io.BytesIO(app_data.read()), mode="r:gz") as app_tar:
            app_names = {m.name.rstrip("/") for m in app_tar.getmembers()}
            app_top = {n.split("/")[0] for n in app_names}
            print(f"[verify] app.tgz 顶层项: {sorted(app_top)}")
            print(f"[verify] app.tgz 条目数: {len(app_names)}")
            for key in ("server", "www", "ui"):
                if key not in app_top:
                    raise SystemExit(f"app.tgz 缺少 {key}/")
            if "www/index.html" not in app_names:
                raise SystemExit("app.tgz 缺少 www/index.html")


def main() -> None:
    fpk = build()
    size = fpk.stat().st_size
    print(f"[done] 产物: {fpk}  ({size / 1024:.1f} KB)")
    verify(fpk)
    print("\n提示：本包为未签名本地调试包，仅用于手动安装测试，不要公开发布。")


if __name__ == "__main__":
    main()
