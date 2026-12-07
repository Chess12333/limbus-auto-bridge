#!/usr/bin/env python3
"""模板校准工具：从当前游戏画面裁模板 / 测分数。

  python calibrate.py --test                 把 templates/ 里所有模板在当前画面对一遍，打分数
  python calibrate.py --shot out.png         存一张当前画面
  python calibrate.py --crop 开始战斗.png 900 820 354 156
                                             从当前画面裁一块存成模板
  python calibrate.py --crop 胜利.png --at 0.5,0.3 200 80
                                             用相对坐标裁（画面宽高的比例）
  python calibrate.py --find                 列出画面里"像按钮"的块（给你找坐标用）
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import capture
import vision

TPL = os.path.join(HERE, "templates")
THRESH = 0.86
SCALE = 0.4


def game_frame():
    import json
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    g = cfg.get("game", {})
    win = capture.GameWindow.locate_best(
        g.get("windowProcess"), g.get("windowMatch"), g.get("windowMatchFallback")
    )
    if not win:
        print("找不到游戏窗口，先把游戏打开。")
        sys.exit(2)
    print("窗口 hwnd=%d 客户区=%s" % (win.hwnd, win.client_rect()))
    return win.grab()


def cmd_test(img):
    ts = vision.TemplateSet(TPL)
    names = ts.names()
    if not names:
        print("templates/ 是空的，先用 --crop 裁几个模板。")
        return
    fr = vision.Frame(img, SCALE)
    for n in names:
        s, box = ts.find(fr, n, 0.0)
        flag = "  <== 命中" if s >= THRESH else ""
        print("%-28s score=%.3f  box=%s%s" % (n, s, box, flag))


def cmd_crop(img, name, x, y, w, h, rel=False):
    if rel:
        W, H = img.size
        x, y = int(x * W), int(y * H)
    box = (int(x), int(y), int(x) + int(w), int(y) + int(h))
    os.makedirs(TPL, exist_ok=True)
    out = os.path.join(TPL, name if name.endswith(".png") else name + ".png")
    img.crop(box).save(out)
    # 立刻回测
    s, hit = vision.match(img, Image.open(out), 0.0, SCALE)
    print("已存 %s  box=%s  回测 score=%.3f hit=%s" % (out, box, s, hit))


def cmd_find(img):
    """找亮度高、边缘规整的块，给"按钮在哪"提供候选。"""
    g = vision.to_gray(img)
    H, W = g.shape
    step = 24
    blocks = []
    for y in range(0, H - step, step):
        for x in range(0, W - step, step):
            p = g[y : y + step, x : x + step]
            m = float(p.mean())
            if m > 110:  # 亮块
                blocks.append((m, x, y))
    blocks.sort(reverse=True)
    print("亮块候选（亮度, x, y）:")
    for m, x, y in blocks[:25]:
        print("  %.0f  %4d %4d" % (m, x, y))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--find", action="store_true")
    ap.add_argument("--shot")
    ap.add_argument("--crop")
    ap.add_argument("--at", help="相对坐标 x,y（0~1）")
    ap.add_argument("nargs", nargs="*")
    args, rest = ap.parse_known_args()

    img = game_frame()

    if args.shot:
        img.save(args.shot)
        print("已存", args.shot)
        return
    if args.test:
        cmd_test(img)
        return
    if args.find:
        cmd_find(img)
        return
    if args.crop:
        vals = rest
        if args.at:
            rx, ry = [float(v) for v in args.at.split(",")]
            w, h = int(vals[0]), int(vals[1])
            cmd_crop(img, args.crop, rx, ry, w, h, rel=True)
        else:
            x, y, w, h = [int(v) for v in vals[:4]]
            cmd_crop(img, args.crop, x, y, w, h)
        return
    print(__doc__)


if __name__ == "__main__":
    main()
