#!/usr/bin/env python3
"""Limbus 自动化桥：一条命令起服务。

    python run.py               启动桥接 + 引擎（引擎默认不自动跑）
    python run.py --autostart   启动后直接跑引擎
    python run.py --port 8787   改端口
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bridge
from engine import Engine


def load_cfg():
    path = os.path.join(HERE, "config.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--autostart", action="store_true")
    args = ap.parse_args()

    cfg = load_cfg()
    bus = bridge.Bus()
    eng = Engine(cfg, bus, HERE)

    host = cfg.get("bridge", {}).get("host", "127.0.0.1")
    port = args.port or cfg.get("bridge", {}).get("port", 8787)
    srv = bridge.make_server(bus, eng, HERE, host, port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    win = eng.locate()
    print("=" * 56)
    print(" LIMBUS AUTO BRIDGE")
    print(" 面板  http://%s:%d/" % (host, port))
    print(" 游戏窗口: %s" % ("hwnd %d %s" % (win.hwnd, win.title) if win else "未找到（先启动 Lethe / 游戏）"))
    print(" 模板目录: %s" % eng.tpl.dir)
    print("=" * 56)

    bus.set_state(phase="idle", running=False, detail="桥已就绪",
                  overlay=eng.overlay, turn=0, actions=0, frames=0)

    if args.autostart:
        eng.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        eng.stop()
        srv.shutdown()
        print("\n已退出")


if __name__ == "__main__":
    main()
