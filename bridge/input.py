"""输入注入：SendInput 点击/按键（会移动真实光标，点完还原）。"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as w

user32 = ctypes.windll.user32

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("union", _INPUTunion)]


def _send(inp):
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def get_cursor():
    pt = w.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def set_cursor(x, y):
    user32.SetCursorPos(int(x), int(y))


def screen_size():
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def _mouse(flags, dx=0, dy=0):
    inp = INPUT(type=INPUT_MOUSE)
    inp.union.mi = MOUSEINPUT(dx, dy, 0, flags, 0, None)
    _send(inp)


def move_to(x, y):
    sw, sh = screen_size()
    ax = int(x * 65535 / max(sw - 1, 1))
    ay = int(y * 65535 / max(sh - 1, 1))
    _mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, ax, ay)


def click(x, y, button="left", restore=True, settle_ms=40):
    """屏幕坐标点击。默认点完把光标放回原处。"""
    ox, oy = get_cursor()
    move_to(x, y)
    time.sleep(0.012)
    down = MOUSEEVENTF_LEFTDOWN if button == "left" else MOUSEEVENTF_RIGHTDOWN
    up = MOUSEEVENTF_LEFTUP if button == "left" else MOUSEEVENTF_RIGHTUP
    _mouse(down)
    time.sleep(0.03)
    _mouse(up)
    time.sleep(settle_ms / 1000.0)
    if restore:
        set_cursor(ox, oy)


MOUSEEVENTF_WHEEL = 0x0800


def wheel(delta: int, x=None, y=None):
    """滚轮：delta>0 上滚，<0 下滚。给了 x,y 就先移过去。"""
    if x is not None and y is not None:
        move_to(x, y)
        time.sleep(0.05)
    inp = INPUT(type=INPUT_MOUSE)
    inp.union.mi = MOUSEINPUT(0, 0, delta, MOUSEEVENTF_WHEEL, 0, None)
    _send(inp)


def key(vk: int, hold_ms=30):
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.union.ki = KEYBDINPUT(vk, 0, 0, 0, None)
    _send(inp)
    time.sleep(hold_ms / 1000.0)
    inp2 = INPUT(type=INPUT_KEYBOARD)
    inp2.union.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, None)
    _send(inp2)


def type_text(text: str):
    for ch in text:
        for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.union.ki = KEYBDINPUT(0, ord(ch), flags, 0, None)
            _send(inp)
        time.sleep(0.01)


SW_RESTORE = 9


def bring_to_front(hwnd: int) -> bool:
    """真的把窗口切到前台。

    后台进程直接调 SetForegroundWindow 会被 Windows 拒绝（前台锁），
    要先 AttachThreadInput 到当前前台窗口的线程，才能抢过来。
    """
    kernel32 = ctypes.windll.kernel32
    user32.ShowWindow(hwnd, SW_RESTORE)
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    tid_fg = user32.GetWindowThreadProcessId(fg, None)
    tid_me = kernel32.GetCurrentThreadId()
    attached = False
    if tid_fg and tid_fg != tid_me:
        attached = bool(user32.AttachThreadInput(tid_me, tid_fg, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(tid_me, tid_fg, False)
    return user32.GetForegroundWindow() == hwnd
