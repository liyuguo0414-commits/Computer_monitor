# -*- coding: utf-8 -*-
"""自在星球·任务栏监控（独立版）：分层窗口渲染，圆角卡片，自由拖拽。
左键拖拽=移动（绝对位置），快速左键=横排/竖排切换，右键=设置菜单。
"""
import ctypes
import os
import sys
import threading
import time

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageGrab

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from zm_core import (  # noqa: E402
    Sensors, make_icon, fmt_rate, load_settings, save_settings, set_autostart,
    dlog, SS, APPDATA,
)

u = ctypes.windll.user32
k = ctypes.windll.kernel32
g = ctypes.windll.gdi32
s32 = ctypes.windll.shell32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint,
                             ctypes.c_size_t, ctypes.c_ssize_t)

WS_POPUP, WS_VISIBLE = 0x80000000, 0x10000000
WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_NOACTIVATE = 8, 0x8, 0x80
WM_PAINT, WM_DESTROY, WM_TIMER = 0x000F, 0x0002, 0x0113
WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_COMMAND = 0x0201, 0x0205, 0x0111
WM_MOUSEMOVE, WM_LBUTTONUP, WM_DISPLAYCHANGE = 0x0200, 0x0202, 0x007E
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x4, 0x10
MENU_CHECK = 0x00000008
SW_HIDE, SW_SHOW = 0, 5
WM_TRAYICON = 0x8001
NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
LR_DEFAULTSIZE, LR_LOADFROMFILE = 0x40, 0x10
IMAGE_ICON = 1

CARD_BG = (22, 27, 34, 235)
CARD_BORDER = (255, 255, 255, 26)
TXT_MAIN = (230, 237, 243, 255)
TXT_SUB = (139, 148, 158, 255)
BAR_TRACK = (255, 255, 255, 22)
ACCENT = {"cpu": (88, 166, 255), "gpu": (86, 211, 100),
          "mem": (188, 140, 255), "net": (247, 129, 102),
          "fan": (45, 200, 190)}


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_byte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("hwnd", ctypes.c_void_p),
                ("uID", ctypes.c_uint32), ("uFlags", ctypes.c_uint32),
                ("uCallbackMessage", ctypes.c_uint32), ("hIcon", ctypes.c_void_p),
                ("szTip", ctypes.c_wchar * 128), ("dwState", ctypes.c_uint32),
                ("dwStateMask", ctypes.c_uint32), ("szInfo", ctypes.c_wchar * 256),
                ("uTimeout", ctypes.c_uint32), ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", ctypes.c_uint32), ("guidItem", GUID),
                ("hBalloonIcon", ctypes.c_void_p)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", ctypes.c_void_p), ("fErase", ctypes.c_int), ("rcPaint", RECT),
                ("fRestore", ctypes.c_int), ("fIncUpdate", ctypes.c_int),
                ("rgbReserved", ctypes.c_byte * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", ctypes.c_uint32 * 1)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_uint32), ("pt", POINT)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p)]


def _load_font(px, bold=False):
    names = (["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc",
              "C:/Windows/Fonts/simhei.ttf"] if bold else
             ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"])
    for name in names:
        try:
            return ImageFont.truetype(name, px)
        except Exception:
            continue
    return ImageFont.load_default()


def _mix(base, col, t):
    """把半透明叠加色预先混成不透明色（ImageDraw 是替换写入，不能直接画 alpha）。"""
    return tuple(int(base[i] + (col[i] - base[i]) * t) for i in range(3)) + (255,)


def _ic_cpu(px, col):
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(1, px // 9)
    m = int(px * 0.24)
    d.rounded_rectangle([m, m, px - 1 - m, px - 1 - m],
                        radius=int(px * 0.16), outline=col, width=w)
    d.rectangle([int(px * 0.40), int(px * 0.40), int(px * 0.60), int(px * 0.60)], fill=col)
    for t in (int(px * 0.34), int(px * 0.66)):
        d.line([t, 0, t, m], fill=col, width=max(1, w - 1))
        d.line([t, px - 1 - m, t, px], fill=col, width=max(1, w - 1))
        d.line([0, t, m, t], fill=col, width=max(1, w - 1))
        d.line([px - 1 - m, t, px, t], fill=col, width=max(1, w - 1))
    return img


def _ic_gpu(px, col):
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(1, px // 9)
    d.rounded_rectangle([0, int(px * 0.26), px - 1, int(px * 0.78)],
                        radius=int(px * 0.12), outline=col, width=w)
    r = int(px * 0.15)
    cx, cy = int(px * 0.36), int(px * 0.52)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=w)
    d.line([int(px * 0.66), int(px * 0.44), int(px * 0.84), int(px * 0.44)], fill=col, width=w)
    d.line([int(px * 0.66), int(px * 0.60), int(px * 0.84), int(px * 0.60)], fill=col, width=w)
    d.line([int(px * 0.18), int(px * 0.26), int(px * 0.18), int(px * 0.06)],
           fill=col, width=max(1, w - 1))
    return img


def _ic_mem(px, col):
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(1, px // 9)
    d.rounded_rectangle([int(px * 0.06), int(px * 0.28), px - 1 - int(px * 0.06),
                         int(px * 0.66)], radius=int(px * 0.10), outline=col, width=w)
    for t in (0.22, 0.42, 0.62):
        d.rectangle([int(px * t), int(px * 0.38), int(px * t) + max(2, int(px * 0.10)),
                     int(px * 0.56)], fill=col)
    for t in (0.16, 0.36, 0.56, 0.76):
        d.line([int(px * t), int(px * 0.66), int(px * t), int(px * 0.86)],
               fill=col, width=max(1, w - 1))
    return img


def _ic_net(px, col):
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(2, px // 8)
    x1, x2 = int(px * 0.32), int(px * 0.68)
    d.line([x1, int(px * 0.10), x1, int(px * 0.62)], fill=col, width=w)
    d.polygon([(x1 - int(px * 0.16), int(px * 0.58)), (x1 + int(px * 0.16), int(px * 0.58)),
               (x1, int(px * 0.86))], fill=col)
    d.line([x2, int(px * 0.38), x2, int(px * 0.90)], fill=col, width=w)
    d.polygon([(x2 - int(px * 0.16), int(px * 0.42)), (x2 + int(px * 0.16), int(px * 0.42)),
               (x2, int(px * 0.14))], fill=col)
    return img


ICONS = {"cpu": _ic_cpu, "gpu": _ic_gpu, "mem": _ic_mem, "net": _ic_net}

def _ic_fan(px, col):
    import math
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = max(2, px // 8)
    cx, cy = px // 2, px // 2
    r = int(px * 0.42)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=w)
    for ang in (0, 120, 240):
        x2 = cx + int(r * 0.85 * math.cos(math.radians(ang)))
        y2 = cy + int(r * 0.85 * math.sin(math.radians(ang)))
        d.line([cx, cy, x2, y2], fill=col, width=w)
    d.ellipse([cx - int(px * 0.10), cy - int(px * 0.10),
               cx + int(px * 0.10), cy + int(px * 0.10)], fill=col)
    return img


ICONS["fan"] = _ic_fan


class App:
    def _set_signatures(self):
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.CreateWindowExW.restype = ctypes.c_void_p
        u.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                      ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        u.LoadCursorW.restype = ctypes.c_void_p
        u.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.GetDpiForWindow.argtypes = [ctypes.c_void_p]
        u.GetDpiForWindow.restype = ctypes.c_uint
        u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        u.FindWindowW.restype = ctypes.c_void_p
        u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        u.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
        u.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u.PeekMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p,
                                   ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        u.PeekMessageW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        u.BeginPaint.argtypes = [ctypes.c_void_p, ctypes.POINTER(PAINTSTRUCT)]
        u.BeginPaint.restype = ctypes.c_void_p
        u.EndPaint.argtypes = [ctypes.c_void_p, ctypes.POINTER(PAINTSTRUCT)]
        u.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        u.GetDC.restype = ctypes.c_void_p
        u.GetDC.argtypes = [ctypes.c_void_p]
        u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.SelectObject.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        g.CreateDIBSection.restype = ctypes.c_void_p
        g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.POINTER(BITMAPINFO),
                                       ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.c_void_p, ctypes.c_uint]
        g.StretchDIBits.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_uint, ctypes.c_uint]
        u.CreatePopupMenu.restype = ctypes.c_void_p
        u.DestroyMenu.argtypes = [ctypes.c_void_p]
        u.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_ssize_t,
                                  ctypes.c_wchar_p]
        u.CheckMenuItem.argtypes = [ctypes.c_void_p, ctypes.c_ssize_t, ctypes.c_uint]
        u.TrackPopupMenu.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                     ctypes.c_void_p]
        u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        s32.Shell_NotifyIconW.argtypes = [ctypes.c_uint, ctypes.POINTER(NOTIFYICONDATAW)]
        s32.Shell_NotifyIconW.restype = ctypes.c_bool
        u.LoadImageW.restype = ctypes.c_void_p
        u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        k.GetModuleHandleW.restype = ctypes.c_void_p
        u.InvalidateRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        k.CreateEventW.restype = ctypes.c_void_p
        k.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool,
                                   ctypes.c_wchar_p]
        k.OpenEventW.restype = ctypes.c_void_p
        k.OpenEventW.argtypes = [ctypes.c_uint, ctypes.c_bool, ctypes.c_wchar_p]
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k.WaitForSingleObject.restype = ctypes.c_uint
        k.SetEvent.argtypes = [ctypes.c_void_p]
        k.ResetEvent.argtypes = [ctypes.c_void_p]

    def __init__(self):
        self._set_signatures()
        self.s = load_settings()
        for a in sys.argv[1:]:
            if a == "--vertical":
                self.s["vertical"] = True
            elif a == "--horizontal":
                self.s["vertical"] = False
        self.sensors = Sensors()
        threading.Thread(target=self.sensors.run, daemon=True).start()

        self.sc = 1.0
        self.fonts = None
        self.icon_hi = None
        self.back = (32, 32, 32)
        self.fore = (238, 238, 238)
        self.last_sample = 0.0
        self._last_wh = (1, 1)
        self.menu_ids = {
            "vert": 201, "hori": 202,
            "cpu": 211, "gpu": 212, "mem": 213, "net": 214, "fan": 215,
            "a0": 221, "a1": 222, "a2": 223,
            "i1": 231, "i2": 232, "i5": 233,
            "auto": 241, "exit": 250, "toggle": 260,
        }

        hinst = k.GetModuleHandleW(None)
        self.wndproc = WNDPROC(self.wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self.wndproc
        wc.hInstance = hinst
        wc.hCursor = u.LoadCursorW(None, 32512)
        wc.lpszClassName = "ZizaiTaskbarOverlay"
        u.RegisterClassW(ctypes.byref(wc))
        self.hwnd = u.CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_TOPMOST |
                                      WS_EX_NOACTIVATE,
                                      "ZizaiTaskbarOverlay", "ZizaiMonitor",
                                      WS_POPUP | WS_VISIBLE, 0, -2000, 1, 1,
                                      None, None, hinst, None)
        self._ev = k.CreateEventW(None, False, False, "ZizaiMonitor_Ping")
        self._hidden = bool(self.s.get("hidden"))
        self._quit = False
        self._nid = None
        try:
            self._nid = NOTIFYICONDATAW()
            self._nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            self._nid.hwnd = self.hwnd
            self._nid.uID = 1
            self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            self._nid.uCallbackMessage = WM_TRAYICON
            self._nid.hIcon = self._make_tray_icon()
            self._nid.szTip = "自在星球·任务栏监控（左键显隐，右键菜单）"
            ok = s32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
            dlog(f"tray add={ok} gle={k.GetLastError()} icon={self._nid.hIcon}")
        except Exception:
            import traceback
            dlog("tray err " + traceback.format_exc())
        if self._hidden:
            u.ShowWindow(self.hwnd, SW_HIDE)
        dlog(f"v3 create hwnd={self.hwnd} gle={k.GetLastError()}")
        self._update_scale()
        self.tick()
        u.SetTimer(self.hwnd, 1, int(self.s.get("interval_ms", 1000)), None)

    def _update_scale(self):
        try:
            dpi = u.GetDpiForWindow(self.hwnd) or 96
        except Exception:
            dpi = 96
        sc = dpi / 96.0
        if self.fonts is not None and abs(sc - self.sc) < 0.01:
            return
        self.sc = sc

        def f(px, bold=False):
            return _load_font(max(6, int(px * sc * SS)), bold)
        self.fonts = {"val": f(11, True), "sub": f(10), "label": f(10), "head": f(10)}
        self.icon_hi = make_icon(max(8, int(20 * sc * SS)))

    def tray_rect(self):
        tray = u.FindWindowW("Shell_TrayWnd", None)
        if tray:
            r = RECT()
            u.GetWindowRect(tray, ctypes.byref(r))
            if r.right - r.left > 0 and r.bottom - r.top > 0:
                return (r.left, r.top, r.right, r.bottom)
        return (0, u.GetSystemMetrics(1) - 96, u.GetSystemMetrics(0), u.GetSystemMetrics(1))

    def _place(self, w, h):
        tl, tt, tr, tb = self.tray_rect()
        sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        a = self.s.get("anchor", 0)
        side = (tb - tt) > (tr - tl)
        if self.s.get("vertical"):
            if side:
                x = tr + 12 if tl > sw // 2 else tl - w - 12
                y = tt + (tb - tt - h) // 2
            else:
                x = tl + (tr - tl - w) // 2 if a == 1 else (tr - w - 16 if a == 2 else tl + 16)
                y = tt - h - 12
        else:
            if side:
                x = tl + (tr - tl - w) // 2
                y = tt + (tb - tt - h) // 2 if a == 1 else (tb - h - 16 if a == 2 else tt + 16)
            else:
                x = tl + (tr - tl - w) // 2 if a == 1 else (tr - w - 16 if a == 2 else tl + 16)
                y = tt + (tb - tt - h) // 2
        return max(0, min(x, sw - w)), max(0, min(y, sh - h))

    def _rows(self, d):
        rows = []
        if self.s.get("show_cpu"):
            sub, load = self._parts_cpu(d)
            rows.append({"key": "cpu", "label": "处理器", "sub": " · ".join(sub),
                         "val": f"{load:.0f}%" if load is not None else "",
                         "load": load})
        if self.s.get("show_gpu"):
            sub, load = self._parts_gpu(d)
            rows.append({"key": "gpu", "label": "显卡", "sub": " · ".join(sub),
                         "val": f"{load:.0f}%" if load is not None else "",
                         "load": load})
        if self.s.get("show_mem"):
            sub, load = self._parts_mem(d)
            rows.append({"key": "mem", "label": "内存",
                         "sub": " · ".join(sub),
                         "val": f"{load:.0f}%" if load is not None else "",
                         "load": load})
        if self.s.get("show_fan"):
            sub = self._parts_fan(d)
            if sub:
                rows.append({"key": "fan", "label": "风扇",
                             "sub": " · ".join(sub), "val": "", "load": None})
        if self.s.get("show_net"):
            down, up = d.get("net_down"), d.get("net_up")
            rows.append({"key": "net", "label": "网络",
                         "sub": f"↑ {fmt_rate(up)}" if up is not None else "",
                         "val": f"↓ {fmt_rate(down)}" if down is not None else "",
                         "load": None})
        return rows

    # 副读数 + 负载百分比：横排/竖排共用，避免两套格式化漂移
    def _parts_cpu(self, d):
        sub = []
        if d.get("cpu_clock_mhz"):
            ghz = d["cpu_clock_mhz"] / 1000.0
            sub.append(f"{ghz:.1f}GHz" if ghz >= 1 else f"{d['cpu_clock_mhz']:.0f}MHz")
        if d.get("cpu_temp") is not None:
            sub.append(f"{d['cpu_temp']:.0f}°C")
        return sub, d.get("cpu_load")

    def _parts_gpu(self, d):
        sub = []
        if d.get("gpu_clock_mhz"):
            sub.append(f"{d['gpu_clock_mhz']:.0f}MHz")
        if d.get("gpu_temp") is not None:
            sub.append(f"{d['gpu_temp']:.0f}°C")
        if d.get("gpu_mem_used_gb") is not None:
            sub.append(f"{d['gpu_mem_used_gb']:.1f}GB")
        return sub, d.get("gpu_load")

    def _parts_mem(self, d):
        sub = []
        if d.get("mem_used_gb") is not None:
            sub.append(f"{d['mem_used_gb']:.1f}GB")
        if d.get("mem_temp") is not None:
            sub.append(f"{d['mem_temp']:.0f}°C")
        return sub, d.get("mem_load")

    def _parts_fan(self, d):
        sub = []
        if d.get("cpu_fan_rpm"):
            sub.append(f"CPU {d['cpu_fan_rpm']:.0f} RPM")
        if d.get("cha_fan_rpm"):
            sub.append(f"机箱 {d['cha_fan_rpm']:.0f} RPM")
        if d.get("gpu_fan_rpm"):
            sub.append(f"GPU {d['gpu_fan_rpm']:.0f} RPM")
        elif d.get("gpu_fan_pct") is not None:
            sub.append(f"GPU 风扇 {d['gpu_fan_pct']:.0f}%")
        return sub

    def render_vertical(self, rows):
        sc, ss = self.sc, SS
        CW, PX, HH, RH, PB = 270, 14, 28, 33, 8
        w, h = CW, HH + len(rows) * RH + PB
        bg = CARD_BG[:3]
        W, H = int(w * sc * ss), int(h * sc * ss)
        img = Image.new("RGB", (W, H), bg)
        dr = ImageDraw.Draw(img)
        x1 = W
        border_col = _mix(CARD_BG, (255, 255, 255), 0.10)[:3]
        sep_col = _mix(CARD_BG, (255, 255, 255), 0.07)[:3]
        track_col = _mix(CARD_BG, (255, 255, 255), 0.10)[:3]
        glow_col = _mix(CARD_BG, (86, 211, 100), 0.22)[:3]
        dr.rectangle([0, 0, W - 1, H - 1], outline=border_col, width=ss)
        fh = self.fonts["head"]
        iy = (int(HH * sc * ss) - self.icon_hi.height) // 2
        img.paste(self.icon_hi, (int(PX * sc * ss), iy), self.icon_hi)
        tx = int((PX + 26) * sc * ss)
        dr.text((tx, int(HH * sc * ss) // 2), "硬件监控", font=fh,
                fill=TXT_SUB[:3], anchor="lm")
        dot_r = int(3 * sc * ss)
        dcx, dcy = x1 - int(PX * sc * ss) - dot_r, int(HH * sc * ss) // 2
        dr.ellipse([dcx - dot_r * 2, dcy - dot_r * 2, dcx + dot_r * 2, dcy + dot_r * 2],
                   fill=glow_col)
        dr.ellipse([dcx - dot_r, dcy - dot_r, dcx + dot_r, dcy + dot_r],
                   fill=(86, 211, 100))
        dr.line([int(PX * sc * ss), int(HH * sc * ss), x1 - int(PX * sc * ss),
                 int(HH * sc * ss)], fill=sep_col, width=ss)
        fl, fv, fs = self.fonts["label"], self.fonts["val"], self.fonts["sub"]
        icon_sz = int(18 * sc * ss)
        for i, row in enumerate(rows):
            ry = int((HH + i * RH) * sc * ss)
            cy = ry + int(RH * sc * ss) // 2
            ic = ICONS[row["key"]](icon_sz, ACCENT[row["key"]] + (255,))
            img.paste(ic, (int(PX * sc * ss), cy - icon_sz // 2), ic)
            lx = int((PX + 26) * sc * ss)
            dr.text((lx, cy - int(7 * sc * ss)), row["label"], font=fl,
                    fill=TXT_SUB[:3], anchor="lm")
            if row["val"]:
                dr.text((x1 - int(PX * sc * ss), cy - int(7 * sc * ss)), row["val"],
                        font=fv, fill=TXT_MAIN[:3], anchor="rm")
            if row["sub"]:
                vw = dr.textlength(row["val"], font=fv) if row["val"] else 0
                dr.text((x1 - int(PX * sc * ss) - vw - int(10 * sc * ss),
                         cy - int(7 * sc * ss)), row["sub"], font=fs,
                        fill=TXT_SUB[:3], anchor="rm")
            by = ry + int((RH - 7) * sc * ss)
            bh = int(3 * sc * ss)
            bx0, bx1 = lx, x1 - int(PX * sc * ss)
            load = row["load"]
            if load is not None:
                dr.rounded_rectangle([bx0, by, bx1, by + bh], radius=bh // 2, fill=track_col)
                if load > 0.5:
                    fw = max(bh, int((bx1 - bx0) * min(load, 100.0) / 100.0))
                    dr.rounded_rectangle([bx0, by, bx0 + fw, by + bh],
                                         radius=bh // 2, fill=ACCENT[row["key"]])
        return img.resize((int(w * sc), int(h * sc)), Image.LANCZOS)

    def render_horizontal(self, segs):
        sc, ss = self.sc, SS
        tray = self.tray_rect()
        h = (tray[3] - tray[1]) if (tray[3] - tray[1]) < (tray[2] - tray[0]) else int(48 * sc)
        fl = self.fonts["val"]
        pad, gap = int(12 * sc), int(10 * sc)
        icon_w = self.icon_hi.width // ss
        widths = [int(fl.getlength(s[1]) / ss) for s in segs]
        pre = int(18 * sc)  # 圆点+点与文字间距
        w = pad * 2 + (icon_w + int(8 * sc) if segs else 0)
        w += sum(pre + x for x in widths) + gap * max(0, len(segs) - 1)
        W, H = int(w * ss), int(h * ss)
        img = Image.new("RGB", (W, H), self.back)
        dr = ImageDraw.Draw(img)
        fg = self.fore
        div_col = _mix(self.back + (255,), fg + (255,), 0.25)[:3]
        cx = (pad + (icon_w + 8 if segs else 0)) * ss + 6 * ss
        if segs:
            iy = (H - self.icon_hi.height) // 2
            img.paste(self.icon_hi, (pad * ss, iy), self.icon_hi)
        for i, (col, text) in enumerate(segs):
            dr.ellipse([cx - 6 * ss, H // 2 - 3 * ss, cx + 6 * ss, H // 2 + 3 * ss],
                       fill=col)
            dr.text((cx + 6 * ss, H // 2), text, font=fl, fill=fg, anchor="lm")
            cx += (pre + widths[i]) * ss
            if i < len(segs) - 1:
                dr.line([cx - gap * ss // 2, H // 4, cx - gap * ss // 2, H * 3 // 4],
                        fill=div_col, width=ss)
                cx += gap * ss
        return img.resize((w, h), Image.LANCZOS)

    def _blit(self, hdc, img, w, h):
        # StretchDIBits 按 BGR 取色，Pillow 是 RGB；不换通道会把蓝灰任务栏画成桃粉
        bands = img.split()  # 不用 r/g/b，避免覆盖全局 gdi32
        data = Image.merge("RGB", (bands[2], bands[1], bands[0])).tobytes()
        stride3 = w * 3
        stride = (stride3 + 3) // 4 * 4
        if stride != stride3:
            pad = b"\x00" * (stride - stride3)
            data = b"".join(data[i * stride3:(i + 1) * stride3] + pad for i in range(h))
        buf = ctypes.create_string_buffer(data)
        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 24
        g.StretchDIBits(hdc, 0, 0, w, h, 0, 0, w, h, buf,
                        ctypes.byref(bi), 0, 0xCC0020)

    def _sample_bg(self, geom, tray):
        w, h, x, y = geom
        tl, tt, tr, tb = tray
        self.last_sample = time.time()
        self._sampled_pos = (x, y)
        try:
            # 只取中部横带，避免上下边缘线；左右各取一段，用中位数抗图标干扰
            y0 = max(tt, y + max(2, h // 4))
            y1 = max(y0 + 1, min(tb, y + h - max(2, h // 4)))
            boxes = []
            left = (max(tl, x - 16), y0, max(tl, x - 2), y1)
            if left[2] - left[0] >= 2:
                boxes.append(left)
            right = (min(tr, x + w + 2), y0, min(tr, x + w + 16), y1)
            if right[2] - right[0] >= 2:
                boxes.append(right)
            pixels = []
            for box in boxes:
                pixels.extend(ImageGrab.grab(bbox=box, all_screens=True).getdata())
            if not pixels:
                return

            def _median(vals):
                s = sorted(vals)
                n = len(s)
                return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) // 2

            rr, gg, bb = (_median([p[i] for p in pixels]) for i in range(3))
            lum = (0.299 * rr + 0.587 * gg + 0.114 * bb) / 255.0
            self.back = (rr, gg, bb)
            self.fore = (24, 24, 24) if lum > 0.55 else (238, 238, 238)
        except Exception:
            pass  # 采样失败时保留上一帧底色，不跳成深色

    def _segs(self, d):
        segs = []
        for key, label, parts_fn, require_load in (
                ("cpu", "处理器", self._parts_cpu, False),
                ("gpu", "显卡", self._parts_gpu, False),
                ("mem", "内存", self._parts_mem, True),
                ("fan", "风扇", lambda d: (self._parts_fan(d), None), False)):
            if not self.s.get(f"show_{key}", True):
                continue
            sub, load = parts_fn(d)
            if require_load and load is None:
                continue
            parts = list(sub)
            if load is not None:
                parts.append(f"{load:.0f}%")
            if parts:
                segs.append((ACCENT[key], f"{label}: " + " ".join(parts)))
        if d.get("net_down") is not None:
            segs.append((ACCENT["net"], "网速: " + " / ".join(
                [fmt_rate(d["net_down"]), fmt_rate(d.get("net_up", 0))])))
        return segs

    def tick(self):
        if getattr(self, "_hidden", False):
            u.ShowWindow(self.hwnd, SW_HIDE)
            return
        self._update_scale()
        d = self.sensors.snapshot()
        rows = self._rows(d)
        if not rows:
            u.ShowWindow(self.hwnd, SW_HIDE)
            return
        # 背景采样先行：底色变化会使缓存签名失效
        if not self.s.get("vertical"):
            px0, py0 = self.s.get("pos_x"), self.s.get("pos_y")
            if px0 is not None and py0 is not None and (
                    getattr(self, "_sampled_pos", None) != (px0, py0)
                    or time.time() - self.last_sample > 2.0):
                self._sample_bg((self._last_wh[0], self._last_wh[1], px0, py0),
                                self.tray_rect())
        # 渲染缓存：数值/位置/底色都没变时跳过重绘（窗口已显示）
        if self.s.get("vertical"):
            sig = ("v", self.sc, self.s.get("pos_x"), self.s.get("pos_y"),
                   tuple((r["key"], r["sub"], r["val"]) for r in rows))
        else:
            sig = ("h", self.sc, self.s.get("pos_x"), self.s.get("pos_y"),
                   self.back, self.fore,
                   tuple(self._segs(d)))
        if sig == getattr(self, "_last_sig", None) and getattr(self, "_img", None) is not None:
            return
        self._last_sig = sig
        if self.s.get("vertical"):
            img = self.render_vertical(rows)
        else:
            segs = self._segs(d)
            if not segs:
                u.ShowWindow(self.hwnd, SW_HIDE)
                return
            img = self.render_horizontal(segs)
        w, h = img.size
        px, py = self.s.get("pos_x"), self.s.get("pos_y")
        if px is None or py is None:
            px, py = self._place(w, h)
            self.s["pos_x"], self.s["pos_y"] = px, py
        sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        px = max(0, min(int(px), sw - w))
        py = max(0, min(int(py), sh - h))
        self._last_wh = (w, h)
        self._img = img
        u.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), px, py, w, h, SWP_NOACTIVATE)
        u.InvalidateRect(self.hwnd, None, False)
        u.ShowWindow(self.hwnd, SW_SHOW)
        self._n = getattr(self, "_n", 0) + 1
        if self._n % 10 == 3:
            dlog(f"v3 tick rows={[(r['key'], r['val']) for r in rows]} pos=({px},{py}) wh=({w},{h})")

    def _make_tray_icon(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        src = os.path.join(base, "star_normal.png")
        dst = os.path.join(APPDATA, "tray_icon.ico")
        try:
            os.makedirs(APPDATA, exist_ok=True)
            if os.path.exists(src):
                img = Image.open(src).convert("RGBA")
            else:
                img = make_icon(32)
            img.resize((32, 32), Image.LANCZOS).save(dst, format="ICO")
            h = u.LoadImageW(None, dst, IMAGE_ICON, 0, 0, LR_DEFAULTSIZE | LR_LOADFROMFILE)
            if h:
                return h
        except Exception:
            pass
        return u.LoadImageW(None, ctypes.c_wchar_p(32512), IMAGE_ICON, 0, 0, LR_DEFAULTSIZE)

    def _toggle_hidden(self):
        self._hidden = not self._hidden
        self.s["hidden"] = self._hidden
        save_settings(self.s)
        if self._hidden:
            u.ShowWindow(self.hwnd, SW_HIDE)
        else:
            u.ShowWindow(self.hwnd, SW_SHOW)
            self.tick()

    def _tray_menu(self):
        m = u.CreatePopupMenu()
        u.AppendMenuW(m, 0, self.menu_ids["toggle"], "显示/隐藏监控")
        u.AppendMenuW(m, 0x0800, 0, None)
        u.AppendMenuW(m, 0, self.menu_ids["exit"], "退出")
        return m

    def _build_menu(self):
        m = u.CreatePopupMenu()
        ids = self.menu_ids
        MF_STRING, MF_SEPARATOR = 0, 0x0800
        u.AppendMenuW(m, MF_STRING, ids["hori"], "横排布局")
        u.CheckMenuItem(m, ids["hori"], 0 if self.s.get("vertical") else MENU_CHECK)
        u.AppendMenuW(m, MF_STRING, ids["vert"], "竖排布局")
        u.CheckMenuItem(m, ids["vert"], MENU_CHECK if self.s.get("vertical") else 0)
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        for key, mid, label in (("show_cpu", "cpu", "CPU 性能"), ("show_gpu", "gpu", "GPU 性能"),
                                ("show_mem", "mem", "内存性能"), ("show_net", "net", "当前网速"),
                                ("show_fan", "fan", "风扇转速")):
            u.AppendMenuW(m, MF_STRING, ids[mid], label)
            u.CheckMenuItem(m, ids[mid], MENU_CHECK if self.s.get(key) else 0)
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        for mid, label in (("a0", "位置: 靠左"), ("a1", "位置: 居中"), ("a2", "位置: 靠右")):
            u.AppendMenuW(m, MF_STRING, ids[mid], label)
            u.CheckMenuItem(m, ids[mid], MENU_CHECK if self.s.get("anchor") == int(mid[1]) else 0)
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        for mid, label in (("i1", "刷新: 1 秒"), ("i2", "刷新: 2 秒"), ("i5", "刷新: 5 秒")):
            u.AppendMenuW(m, MF_STRING, ids[mid], label)
            u.CheckMenuItem(m, ids[mid],
                            MENU_CHECK if self.s.get("interval_ms") == int(mid[1:]) * 1000 else 0)
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        u.AppendMenuW(m, MF_STRING, ids["auto"], "开机自启")
        u.CheckMenuItem(m, ids["auto"], MENU_CHECK if self.s.get("autostart") else 0)
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        u.AppendMenuW(m, MF_STRING, ids["exit"], "退出")
        return m

    def on_command(self, wid):
        ids = self.menu_ids
        if wid == ids["exit"]:
            self._quit = True
            if self._nid:
                s32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            u.KillTimer(self.hwnd, 1)
            self.sensors.stop_threads()
            u.DestroyWindow(self.hwnd)
            return
        if wid == ids["toggle"]:
            self._toggle_hidden()
            return
        if wid == ids["hori"]:
            self.s["vertical"] = False
        elif wid == ids["vert"]:
            self.s["vertical"] = True
        elif wid == ids["cpu"]:
            self.s["show_cpu"] = not self.s.get("show_cpu")
        elif wid == ids["gpu"]:
            self.s["show_gpu"] = not self.s.get("show_gpu")
        elif wid == ids["mem"]:
            self.s["show_mem"] = not self.s.get("show_mem")
        elif wid == ids["net"]:
            self.s["show_net"] = not self.s.get("show_net")
        elif wid == ids["fan"]:
            self.s["show_fan"] = not self.s.get("show_fan")
        elif wid in (ids["a0"], ids["a1"], ids["a2"]):
            self.s["anchor"] = 0 if wid == ids["a0"] else (1 if wid == ids["a1"] else 2)
            self.s["pos_x"] = self.s["pos_y"] = None  # 重新定位
            self.s["placed"] = False
        elif wid in (ids["i1"], ids["i2"], ids["i5"]):
            ms = {ids["i1"]: 1000, ids["i2"]: 2000, ids["i5"]: 5000}[wid]
            self.s["interval_ms"] = ms
            u.KillTimer(self.hwnd, 1)
            u.SetTimer(self.hwnd, 1, ms, None)
        elif wid == ids["auto"]:
            self.s["autostart"] = not self.s.get("autostart")
            set_autostart(self.s["autostart"])
        save_settings(self.s)
        self.tick()

    def wndproc(self, hwnd, msg, w, l):
        if msg == WM_TRAYICON:
            lv = int(l)
            if lv == 0x0202:  # WM_LBUTTONUP
                self._toggle_hidden()
            elif lv == 0x0205:  # WM_RBUTTONUP
                try:
                    m = self._tray_menu()
                    u.SetForegroundWindow(hwnd)
                    pt = POINT()
                    u.GetCursorPos(ctypes.byref(pt))
                    u.TrackPopupMenu(m, 0x0002, pt.x, pt.y, 0, hwnd, None)
                    u.DestroyMenu(m)
                except Exception:
                    import traceback
                    dlog("tray menu err " + traceback.format_exc())
            return 0
        if msg == WM_PAINT:
            ps = PAINTSTRUCT()
            hdc = u.BeginPaint(hwnd, ctypes.byref(ps))
            try:
                img = getattr(self, "_img", None)
                if img is not None:
                    self._blit(hdc, img, img.width, img.height)
            except Exception:
                import traceback
                dlog("paint err " + traceback.format_exc())
            u.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if msg == WM_TIMER:
            try:
                self.tick()
            except Exception:
                import traceback
                dlog("tick err " + traceback.format_exc())
            return 0
        if msg == WM_LBUTTONDOWN:
            u.SetCapture(hwnd)
            pt = POINT()
            u.GetCursorPos(ctypes.byref(pt))
            r = RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            self._drag = [pt.x, pt.y, r.left, r.top, time.time(), False]
            return 0
        if msg == WM_MOUSEMOVE:
            d = getattr(self, "_drag", None)
            if d and (w & 1):
                pt = POINT()
                u.GetCursorPos(ctypes.byref(pt))
                dx, dy = pt.x - d[0], pt.y - d[1]
                if not d[5] and abs(dx) + abs(dy) > 4:
                    d[5] = True
                if d[5]:
                    sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
                    w_, h_ = self._last_wh
                    nx = max(0, min(d[2] + dx, sw - w_))
                    ny = max(0, min(d[3] + dy, sh - h_))
                    u.SetWindowPos(hwnd, ctypes.c_void_p(-1), nx, ny, 0, 0,
                                   SWP_NOSIZE | SWP_NOACTIVATE)
                    self.s["pos_x"], self.s["pos_y"] = nx, ny
                    self.s["placed"] = True
            return 0
        if msg == WM_LBUTTONUP:
            d = getattr(self, "_drag", None)
            self._drag = None
            u.ReleaseCapture()
            if d and not d[5]:
                self.s["vertical"] = not self.s.get("vertical")
                if not self.s.get("placed"):
                    self.s["pos_x"] = self.s["pos_y"] = None
            save_settings(self.s)
            self.tick()
            return 0
        if msg == WM_RBUTTONDOWN:
            try:
                m = self._build_menu()
                u.SetForegroundWindow(hwnd)
                pt = POINT()
                u.GetCursorPos(ctypes.byref(pt))
                u.TrackPopupMenu(m, 0x0002, pt.x, pt.y, 0, hwnd, None)
            except Exception:
                import traceback
                dlog("menu err " + traceback.format_exc())
            return 0
        if msg == WM_COMMAND:
            self.on_command(int(w) & 0xFFFF)
            return 0
        if msg == WM_DISPLAYCHANGE:
            self.s["pos_x"] = self.s["pos_y"] = None
            self.s["placed"] = False
            return 0
        if msg == WM_DESTROY:
            self._quit = True
            u.PostQuitMessage(0)
            return 0
        u.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                     ctypes.c_ssize_t]
        u.DefWindowProcW.restype = LRESULT
        return u.DefWindowProcW(hwnd, msg, w, l)

    def run(self):
        msg = MSG()
        while u.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
            continue
        if getattr(self, "_quit", False):
            return
        if self._ev and k.WaitForSingleObject(self._ev, 0) == 0:
            k.ResetEvent(self._ev)
            try:  # 再次双击 exe 时把已有实例叫回前台
                self._hidden = False
                self.s["hidden"] = False
                save_settings(self.s)
                dlog("ping: double-click, flash window")
                u.SetWindowPos(self.hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, 0x3)  # HWND_TOP
                u.ShowWindow(self.hwnd, SW_HIDE)
                u.ShowWindow(self.hwnd, SW_SHOW)
                self._last_sig = None  # 双击时强制重绘，避免缓存命中而看起来没反应
                self.tick()
            except Exception:
                pass
        time.sleep(0.005)


def main():
    mutex = k.CreateMutexW(None, False, "ZizaiMonitor_SingleInstance")
    if k.GetLastError() == 183:
        ev = k.OpenEventW(0x00100002, False, "ZizaiMonitor_Ping")
        if ev:
            k.SetEvent(ev)
        return
    try:
        u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    app = App()
    while not getattr(app, "_quit", False):
        try:
            app.run()
        except Exception:
            import traceback
            dlog("loop err " + traceback.format_exc())
            time.sleep(0.2)


if __name__ == "__main__":
    main()
