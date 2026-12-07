#!/usr/bin/env python3
"""看门狗：run.py 挂了就自动拉起来。

由 start_bridge.py 以脱离终端的方式启动，自己一直活着。
每 5 秒探一次端口；没响应就重启 run.py。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(HERE, "config.json")
LOG = os.path.join(HERE, "bridge.log")
SUP_LOG = os.path.join(HERE, "supervisor.log")


def port():
    try:
        with open(CFG, encoding="utf-8") as f:
            return int(json.load(f).get("bridge", {}).get("port", 8787))
    except Exception:
        return 8787


def alive(timeout=2):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % port(), timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def note(msg):
    try:
        with open(SUP_LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def main():
    note("supervisor start pid=%d port=%d" % (os.getpid(), port()))
    while True:
        if alive():
            time.sleep(5)
            continue

        note("bridge not responding, starting run.py")
        log = open(LOG, "a", encoding="utf-8", errors="replace")
        try:
            p = subprocess.Popen(
                [sys.executable, "-u", os.path.join(HERE, "run.py"), "--port", str(port())],
                cwd=HERE, stdout=log, stderr=subprocess.STDOUT,
            )
        except Exception as e:
            note("spawn failed: %s" % e)
            time.sleep(5)
            continue

        ok = False
        for _ in range(30):
            time.sleep(0.5)
            if alive():
                ok = True
                break
            if p.poll() is not None:
                break

        if ok:
            note("bridge up pid=%d" % p.pid)
            try:
                p.wait()
            except Exception:
                pass
            note("bridge exited code=%s" % p.returncode)
        else:
            note("bridge failed to come up, retrying")
            try:
                p.kill()
            except Exception:
                pass

        time.sleep(3)


if __name__ == "__main__":
    main()
