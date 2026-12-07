#!/usr/bin/env python3
"""录制游戏操作：按键 / 鼠标点击 + 定期截图，用来反推自动化流程。

    python record.py            录到 rec/STOP 出现为止
    python record.py --secs 300 最多录 5 分钟

产物（limbus/auto/rec/）：
    events.jsonl   每次按键/点击：时间、屏幕坐标、客户区比例坐标
    f_0001.jpg ... 每 1.5 秒一张画面
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import capture  # noqa: E402

user32 = ctypes.windll.user32
OUT = os.path.join(HERE, "rec")

VK_NAMES = {
    0x01: "LButton", 0x02: "RButton", 0x04: "MButton",
    0x0D: "Enter", 0x1B: "Esc", 0x20: "Space", 0x09: "Tab", 0x08: "Backspace",
    0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
    0x10: "Shift", 0x11: "Ctrl", 0x12: "Alt",
}
for i in range(1, 13):
    VK_NAMES[0x6F + i] = "F%d" % i
for c in range(ord("0"), ord("9") + 1):
    VK_NAMES[c] = chr(c)
for c in range(ord("A"), ord("Z") + 1):
    VK_NAMES[c] = chr(c)


def cursor():
    pt = ctypes.wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def main():
    secs = 0
    for i, a in enumerate(sys.argv):
        if a == "--secs" and i + 1 < len(sys.argv):
            secs = float(sys.argv[i + 1])
    os.makedirs(OUT, exist_ok=True)
    stop_file = os.path.join(OUT, "STOP")
    if os.path.exists(stop_file):
        os.remove(stop_file)

    win = capture.GameWindow.locate_best("LimbusCompany.exe")
    if not win:
        print("找不到游戏窗口")
        return 1
    cx, cy, cw, ch = win.client_rect()
    print("窗口 hwnd=%d 客户区=%s 录制到 %s" % (win.hwnd, (cx, cy, cw, ch), OUT), flush=True)

    ev = open(os.path.join(OUT, "events.jsonl"), "w", encoding="utf-8")
    t0 = time.time()
    frame_i = 0
    last_frame = 0.0
    prev = {}
    meta = {"client": [cx, cy, cw, ch], "start": t0, "win": win.title}
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)

    while True:
        now = time.time()
        el = now - t0
        if os.path.exists(stop_file):
            print("收到 STOP", flush=True)
            break
        if secs and el > secs:
            print("到时间了", flush=True)
            break

        # 按键/点击
        for vk, name in VK_NAMES.items():
            down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            if down and not prev.get(vk):
                x, y = cursor()
                inside = cx <= x < cx + cw and cy <= y < cy + ch
                rec = {
                    "t": round(el, 3),
                    "kind": "click" if vk in (0x01, 0x02, 0x04) else "key",
                    "name": name,
                    "x": x, "y": y,
                    "fx": round((x - cx) / cw, 4) if inside else None,
                    "fy": round((y - cy) / ch, 4) if inside else None,
                    "inside": inside,
                }
                ev.write(json.dumps(rec, ensure_ascii=False) + "\n")
                ev.flush()
                print("  %6.2fs %-8s %s %s" % (el, rec["kind"], name,
                                               ("(%.3f, %.3f)" % (rec["fx"], rec["fy"])) if inside else ""),
                      flush=True)
            prev[vk] = down

        # 截图
        if now - last_frame >= 1.5:
            last_frame = now
            try:
                img = win.grab()
                img.thumbnail((1280, 1280), Image.LANCZOS)
                frame_i += 1
                img.save(os.path.join(OUT, "f_%04d.jpg" % frame_i), quality=72)
                ev.write(json.dumps({"t": round(el, 3), "kind": "frame", "n": frame_i}) + "\n")
                ev.flush()
            except Exception as e:
                print("截图失败:", e, flush=True)

        time.sleep(0.06)

    ev.close()
    print("录制结束：%d 帧，事件见 events.jsonl" % frame_i, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
