"""Limbus 窗口抓帧：定位窗口、取客户区、抓图。只依赖 ctypes + Pillow。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w

from PIL import Image, ImageGrab

user32 = ctypes.windll.user32

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def find_windows(sub: str):
    """返回 [(hwnd, title)]，标题包含 sub（不区分大小写）。"""
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, w.HWND, w.LPARAM)
    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if sub.lower() in buf.value.lower():
            hits.append((int(hwnd), buf.value))
        return True

    user32.EnumWindows(_cb, 0)
    return hits


kernel32 = ctypes.windll.kernel32
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_image(pid: int):
    """拿进程的可执行文件名（不含路径）。拿不到返回 None。

    走 QueryFullProcessImageNameW，不依赖 tasklist，
    避免中文 Windows 下 tasklist 输出是 GBK 导致的解码错误。
    """
    if pid <= 0:
        return None
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        size = w.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return None
    finally:
        kernel32.CloseHandle(h)


def windows_of_process(exe_name: str):
    """列出某个进程的所有顶层窗口 [(hwnd, title, w, h)]，大的在前。"""
    target = (exe_name or "").lower()
    if not target:
        return []
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, w.HWND, w.LPARAM)
    def _cb(hwnd, _lparam):
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if user32.IsWindowVisible(hwnd) and (process_image(pid.value) or "").lower() == target:
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            r = w.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            found.append((int(hwnd), buf.value, int(r.right - r.left), int(r.bottom - r.top)))
        return True

    user32.EnumWindows(_cb, 0)
    found.sort(key=lambda x: x[2] * x[3], reverse=True)
    return found


class GameWindow:
    """游戏窗口：客户区矩形 + 抓图 + 坐标换算。"""

    def __init__(self, hwnd: int, title: str = ""):
        self.hwnd = hwnd
        self.title = title

    @classmethod
    def locate(cls, *subs):
        for sub in subs:
            if not sub:
                continue
            hits = find_windows(sub)
            if hits:
                return cls(*hits[0])
        return None

    @classmethod
    def locate_by_process(cls, exe_name):
        """按进程名找窗口，取面积最大的那个（Lethe Launcher 和游戏同进程）。"""
        for hwnd, title, _w, _h in windows_of_process(exe_name):
            return cls(hwnd, title)
        return None

    @classmethod
    def locate_best(cls, exe_name=None, *subs):
        if exe_name:
            w = cls.locate_by_process(exe_name)
            if w:
                return w
        return cls.locate(*subs)

    # ---- 几何 ----
    def client_rect(self):
        """客户区在屏幕上的 (x, y, w, h)。"""
        r = w.RECT()
        if not user32.GetClientRect(self.hwnd, ctypes.byref(r)):
            raise RuntimeError("GetClientRect failed")
        pt = w.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return int(pt.x), int(pt.y), int(r.right), int(r.bottom)

    def window_rect(self):
        r = w.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)

    def is_minimized(self):
        return bool(user32.IsIconic(self.hwnd))

    def client_to_screen(self, cx, cy):
        pt = w.POINT(int(cx), int(cy))
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    # ---- 抓图 ----
    def grab(self, region=None) -> Image.Image:
        """抓客户区画面。

        优先 PrintWindow(PW_RENDERFULLCONTENT)：被遮挡/后台也能拿到画面，
        ImageGrab 对 Unity 这类 DirectX 窗口只会返回一片黑。
        region 为 (cx, cy, cw, ch) 客户区坐标；默认整块客户区。
        """
        cx, cy, cw, ch = self.client_rect()
        if cw <= 0 or ch <= 0:
            raise RuntimeError("窗口客户区为空（最小化？）")
        img = grab_printwindow(self.hwnd)
        wx, wy, _, _ = self.window_rect()
        ox, oy = cx - wx, cy - wy
        img = img.crop((ox, oy, ox + cw, oy + ch))
        if img.size != (cw, ch):
            img = img.resize((cw, ch), Image.BILINEAR)
        if region:
            rx, ry, rw, rh = region
            img = img.crop((rx, ry, rx + rw, ry + rh))
        return img

    def grab_rgb(self, region=None):
        return self.grab(region).convert("RGB")


def foreground_window():
    hwnd = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return int(hwnd), buf.value

# --------------------------------------------------------------------------
# PrintWindow 抓图
# --------------------------------------------------------------------------

gdi32 = ctypes.windll.gdi32


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
        ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
        ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG),
        ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", w.DWORD * 3)]


PW_RENDERFULLCONTENT = 0x00000002


def grab_printwindow(hwnd: int) -> Image.Image:
    """把整窗（含非客户区）渲染进内存位图，返回 RGB 图。"""
    r = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    width, height = int(r.right - r.left), int(r.bottom - r.top)
    if width <= 0 or height <= 0:
        raise RuntimeError("窗口尺寸为 0")

    hdc = user32.GetWindowDC(hwnd)
    if not hdc:
        raise RuntimeError("GetWindowDC failed")
    memdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, width, height)
    old = gdi32.SelectObject(memdc, bmp)
    try:
        user32.PrintWindow(hwnd, memdc, PW_RENDERFULLCONTENT)

        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = width
        bi.bmiHeader.biHeight = -height          # 负数 = 自上而下
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        bi.bmiHeader.biCompression = 0           # BI_RGB

        buf = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(memdc, bmp, 0, height, buf, ctypes.byref(bi), 0)
        return Image.frombuffer("RGBA", (width, height), buf, "raw", "BGRA", 0, 1).convert("RGB")
    finally:
        gdi32.SelectObject(memdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(hwnd, hdc)
