#!/usr/bin/env python3
"""一键验证：fnOS 静态校验 + 后端自检 + pytest + UI 回归 + 微应用回归。

用法：
    python scripts/verify_all.py            # 全部
    python scripts/verify_all.py --quick    # 仅静态 + 后端 + pytest（无需浏览器）
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKER = Path.home() / ".workbuddy/skills/fnos-app-dev/scripts/check_fpk_project.py"
BASE = "http://127.0.0.1:8090"


def run(name: str, cmd: list[str], cwd: Path = ROOT) -> bool:
    print(f"\n>>> {name}")
    print("    " + " ".join(str(c) for c in cmd))
    proc = subprocess.run(cmd, cwd=str(cwd), shell=False, check=False)
    ok = proc.returncode == 0
    print(f"    {'PASS' if ok else 'FAIL'} (exit {proc.returncode})")
    return ok


def wait_http(url: str, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def kill_port(port: int) -> None:
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", shell=False,
        ).stdout
        pids = {line.split()[-1] for line in out.splitlines() if f":{port}" in line and "LISTENING" in line}
        for pid in pids:
            subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, shell=False)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="跳过浏览器回归")
    args = parser.parse_args()

    results: list[tuple[str, bool]] = []

    # 1. fnOS 官方静态校验
    if CHECKER.exists():
        results.append(("fnOS 静态校验", run("fnOS 静态校验", [sys.executable, str(CHECKER), "."])))
    else:
        print(f"\n>>> 跳过 fnOS 静态校验（未找到 {CHECKER}）")

    # 2. 后端自检
    results.append(("后端自检", run("后端自检", [sys.executable, "-m", "app.server", "--verify"])))

    # 3. pytest
    results.append(("pytest 单测", run("pytest 单测", [sys.executable, "-m", "pytest", "tests/", "-q"])))

    if not args.quick:
        # 启动主程序与全部微应用（Docker + P2 三个）
        ports = [8090, 5801, 5802, 5803, 5804]
        for port in ports:
            kill_port(port)
        env_main = os.environ.copy()
        main_log = open(ROOT / "verify-main.log", "w", encoding="utf-8")
        procs = [subprocess.Popen([sys.executable, "-u", "-m", "app.server", "--port", "8090"],
                                  cwd=str(ROOT), stdout=main_log, stderr=subprocess.STDOUT, env=env_main)]
        micro_specs = [
            ("docker", "FNPANEL_DOCKER_MOCK"),
            ("cron", "FNPANEL_CRON_MOCK"),
            ("wol", "FNPANEL_WOL_MOCK"),
            ("network", "FNPANEL_NETWORK_MOCK"),
        ]
        micro_logs = []
        for app_id, env_key in micro_specs:
            env_micro = os.environ.copy()
            env_micro[env_key] = "true"
            log = open(ROOT / f"verify-{app_id}.log", "w", encoding="utf-8")
            micro_logs.append(log)
            procs.append(subprocess.Popen([sys.executable, "-u", f"microapps/{app_id}/app.py"],
                                          cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, env=env_micro))
        try:
            if not wait_http(f"{BASE}/api/health"):
                print("\n>>> 服务启动失败")
                results.append(("服务启动", False))
            else:
                results.append(("服务启动", True))
                results.append(("v0.6 内核回归 (8 项)", run("v0.6 内核回归", ["node", "scripts/verify_v06.mjs"])))
                results.append(("UI 回归 (37 项)", run("UI 回归", ["node", "scripts/verify_ui.mjs"])))
                results.append(("微应用回归 (6 项)", run("微应用回归", ["node", "scripts/verify_microapp.mjs"])))
                results.append(("P2 微应用回归 (15 项)", run("P2 微应用回归", ["node", "scripts/verify_p2.mjs"])))
                results.append(("网关模式回归 (9 项)", run("网关模式回归", ["node", "scripts/verify_gateway.mjs"])))
        finally:
            for proc in procs:
                proc.terminate()
            main_log.close()
            for log in micro_logs:
                log.close()

    print("\n" + "=" * 64)
    passed = sum(1 for _, ok in results if ok)
    for name, ok in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    print("=" * 64)
    print(f"结果: {passed}/{len(results)} 组通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
