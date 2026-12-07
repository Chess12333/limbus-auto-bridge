#!/usr/bin/env python3
"""后台启动桥接服务（脱离当前终端，关掉窗口也不会停）。

    python start_bridge.py            # 启动
    python start_bridge.py --stop     # 停掉
    python start_bridge.py --status   # 看状态
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(HERE, "bridge.pid")
LOG_FILE = os.path.join(HERE, "bridge.log")
CFG = os.path.join(HERE, "config.json")


def port():
    try:
        with open(CFG, encoding="utf-8") as f:
            return int(json.load(f).get("bridge", {}).get("port", 8787))
    except Exception:
        return 8787


def alive():
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % port(), timeout=2) as r:
            return json.loads(r.read().decode()) is not None
    except Exception:
        return False


def start():
    if alive():
        print("桥已经在跑了：http://127.0.0.1:%d/" % port())
        return 0
    DETACHED_PROCESS = 0x00000008
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_NO_WINDOW = 0x08000000
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    log = open(LOG_FILE, "a", encoding="utf-8", errors="replace")
    # 交给看门狗，run.py 崩了会被自动拉起
    p = subprocess.Popen(
        [sys.executable, "-u", os.path.join(HERE, "supervisor.py")],
        cwd=HERE, stdout=log, stderr=subprocess.STDOUT,
        creationflags=flags, close_fds=True,
    )
    with open(PID_FILE, "w", encoding="utf-8") as f:
        f.write(str(p.pid))
    for _ in range(40):
        time.sleep(0.25)
        if alive():
            print("已启动 pid=%d  http://127.0.0.1:%d/" % (p.pid, port()))
            return 0
    print("启动失败，看 %s" % LOG_FILE)
    return 1


def stop():
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            pid = int(f.read().strip())
    except Exception:
        print("没有记录 pid（可能不是用它启动的）")
        return 1
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                       capture_output=True, timeout=10)
        os.remove(PID_FILE)
        print("已停止 pid=%d" % pid)
    except Exception as e:
        print("停止失败：%s" % e)
        return 1
    return 0


def status():
    ok = alive()
    print("桥：%s  http://127.0.0.1:%d/" % ("运行中" if ok else "未运行", port()))
    if ok:
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/state" % port(), timeout=2) as r:
                st = json.loads(r.read().decode()).get("state", {})
            print("  阶段=%s 回合=%s 运行=%s" % (st.get("phase"), st.get("turn"), st.get("running")))
        except Exception:
            pass
    return 0 if ok else 1


if __name__ == "__main__":
    if "--stop" in sys.argv:
        sys.exit(stop())
    if "--status" in sys.argv:
        sys.exit(status())
    sys.exit(start())
