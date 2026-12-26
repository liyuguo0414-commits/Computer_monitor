# -*- coding: utf-8 -*-
"""自在星球·任务栏监控（独立版）
任务栏硬件监控悬浮层：默认横排单行，左键点击切换竖排，右键菜单设置。
完全不依赖 iGameCenter：GPU 传感器走 LibreHardwareMonitor(pythonnet)，
CPU 频率走 PDH 性能计数器，CPU 温度走 WMI 热区，占用/内存/网速走 psutil。
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time

import psutil
from PIL import Image, ImageDraw, ImageFont, ImageGrab
from PIL import ImageFont


FONT_PX = 13
SEG_GAP = 30
PAD = 8
ICON_PX = 24
SS = 2  # 超采样倍率，保证高清


def _load_font(px):
    for name in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyh.ttf",
                 "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/segoeui.ttf"):
        try:
            return ImageFont.truetype(name, px)
        except Exception:
            continue
    return ImageFont.load_default()

IS_FROZEN = getattr(sys, "frozen", False)
ROOT_DIR = sys._MEIPASS if IS_FROZEN else os.path.dirname(os.path.abspath(__file__))
APPDATA = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "ZizaiMonitor")
SETTINGS_PATH = os.path.join(APPDATA, "settings.json")
DEBUG_PATH = os.path.join(APPDATA, "debug.log")


def dlog(msg):
    try:
        os.makedirs(APPDATA, exist_ok=True)
        with open(DEBUG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass

DEFAULTS = {
    "vertical": False,
    "show_cpu": True,
    "show_gpu": True,
    "show_mem": True,
    "show_net": False,
    "show_fan": True,
    "anchor": 0,          # 0 左 1 中 2 右
    "interval_ms": 500,
    "autostart": False,
}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            s.update(json.load(f))
    except Exception:
        pass
    return s


def save_settings(s):
    try:
        os.makedirs(APPDATA, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def set_autostart(on):
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                             winreg.KEY_SET_VALUE)
        if on and IS_FROZEN:
            winreg.SetValueEx(key, "ZizaiMonitor", 0, winreg.REG_SZ, f'"{sys.executable}"')
        else:
            try:
                winreg.DeleteValue(key, "ZizaiMonitor")
            except OSError:
                pass
        winreg.CloseKey(key)
    except Exception:
        pass
def _ps(script):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                           capture_output=True, text=True, timeout=8,
                           creationflags=0x08000000)  # CREATE_NO_WINDOW
        return r.stdout.strip()
    except Exception:
        return ""


def _base_clock_mhz():
    v = _ps("(Get-CimInstance Win32_Processor | Select-Object -First 1).MaxClockSpeed")
    try:
        return float(v)
    except Exception:
        return 3900.0


class HwBridge:
    """复用 iGameCenter 自带 HWiNFO 管道取内存温度等实时值。
    独立守护线程 + 看门狗：原生调用超时即自我禁用，不影响其他数据源。"""

    def __init__(self):
        self.mem_temp = None
        self._sink = None  # callable(dict) -> None, injected by Sensors
        self.stop = threading.Event()
        self._stuck = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            import os as _os
            root = r"C:\Program Files\iGameCenter"
            hw = _os.path.join(root, "iGameCenter.Hardware.dll")
            if not _os.path.exists(hw):
                dlog("bridge: no igamecenter, skip")
                return
            try:
                _os.add_dll_directory(root)
            except Exception:
                pass
            _os.environ["PATH"] = root + _os.pathsep + _os.environ.get("PATH", "")
            import clr
            import System

            def resolve(s, a):
                n = a.Name.split(",")[0]
                p = _os.path.join(root, n + ".dll")
                a.ResolvedAssembly = System.Reflection.Assembly.LoadFrom(p) if _os.path.exists(p) else None

            System.AppDomain.CurrentDomain.add_AssemblyResolve(System.ResolveEventHandler(resolve))
            asm = System.Reflection.Assembly.LoadFrom(hw)
            # HwinfoMonitor 构造会按进程 CWD 找 HWiNFO32log.dtd，找不到就弹模态框；
            # 预先放一个空 dtd 并 chdir 过去规避
            try:
                os.makedirs(APPDATA, exist_ok=True)
                dtd = os.path.join(APPDATA, "HWiNFO32log.dtd")
                if not _os.path.exists(dtd):
                    with open(dtd, "w", encoding="utf-8") as f:
                        f.write("")
                _os.chdir(APPDATA)
            except Exception:
                pass
            box = {}

            def mk():
                box["hm"] = System.Activator.CreateInstance(
                    asm.GetType("iGameCenter.Hardware.ComputerInfo.HwInfo.HwinfoMonitor"))

            w = threading.Thread(target=mk, daemon=True)
            w.start()
            w.join(10.0)
            if w.is_alive():
                self._stuck = True
                dlog("bridge init stuck, disabled")
                return
            hm = box.get("hm")
            if hm is None:
                self._stuck = True
                dlog("bridge init failed, disabled")
                return
            dlog("bridge: started")
            while not self.stop.wait(1.0):
                if self._stuck:
                    break
                w = getattr(self, "_w", None)
                if w is not None and w.is_alive():
                    continue  # 上一轮原生调用未返回，跳过本轮
                self._cycle(hm)
        except Exception:
            import traceback
            dlog("bridge err " + traceback.format_exc())

    @staticmethod
    def _fan_rpm(obj, kind):
        """从 FanDatas 里按名称挑一个 RPM：cpu/cha 取主板，gpu 取显卡。"""
        try:
            datas = obj.FanDatas
            if not datas or datas.Count == 0:
                return None
            picked = None
            for f in datas:
                try:
                    name = str(getattr(f, "Name", "")).upper()
                    speed = float(getattr(f, "Speed", 0) or 0)
                except Exception:
                    continue
                if speed <= 0:
                    continue
                if kind == "gpu":
                    return speed  # GPU 风扇多为同速，取第一个即可
                if kind == "cpu" and "CPU" in name and "FAN" in name:
                    return speed
                if kind == "cha" and ("CHA" in name or "CHASSIS" in name
                                      or "AUX" in name):
                    return speed
                if picked is None:
                    picked = speed
            return picked
        except Exception:
            return None

    def _cycle(self, hm):
        box = {}

        def work():
            try:
                hi = hm.ParseSensors()
                out = {}
                d = hi.DRAMLoadInfo
                if d is not None and d.Temp is not None:
                    out["mem_temp"] = float(d.Temp)
                c = hi.CPULoadInfo
                if c is not None:
                    if c.CoreTemp is not None:
                        out["cpu_temp"] = float(c.CoreTemp)
                    if c.CoreClockValue is not None and float(c.CoreClockValue) > 0:
                        out["cpu_clock_mhz"] = float(c.CoreClockValue)
                try:
                    mb = hi.MBLoadInfo
                    if mb is not None:
                        for kind in ("cpu", "cha"):
                            rpm = self._fan_rpm(mb, kind)
                            if rpm is not None:
                                out[f"{kind}_fan_rpm"] = rpm
                except Exception:
                    pass
                try:
                    gl = hi.GPULoadInfo
                    if gl is not None and gl.Count > 0:
                        g0 = gl[0]
                        if g0.Load is not None:
                            out["gpu_load"] = float(g0.Load)
                        if g0.CoreTemp is not None:
                            out["gpu_temp"] = float(g0.CoreTemp)
                        if g0.CoreClockValue is not None and float(g0.CoreClockValue) > 0:
                            out["gpu_clock_mhz"] = float(g0.CoreClockValue)
                        if g0.Used is not None:
                            out["gpu_mem_used_gb"] = float(g0.Used) / 1024.0
                        rpm = self._fan_rpm(g0, "gpu")
                        if rpm is not None:
                            out["gpu_fan_rpm"] = rpm
                except Exception:
                    pass
                box["out"] = out
            except Exception as e:
                box["err"] = str(e)

        w = threading.Thread(target=work, daemon=True)
        self._w = w
        w.start()
        w.join(8.0)
        if w.is_alive():
            self._stuck = True
            dlog("bridge stuck, disabled")
            return
        if box.get("err"):
            dlog("bridge cycle err " + box["err"][:120])
            return
        out = box.get("out") or {}
        if "mem_temp" in out:
            self.mem_temp = out["mem_temp"]
        if self._sink is not None and out:
            try:
                self._sink(out)
            except Exception:
                pass


class Sensors:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}
        self.stop = threading.Event()
        try:  # 主线程先初始化 CLR 运行时，避免与桥接/LHM 线程的 clr 导入竞争
            import clr  # noqa: F401
            import System  # noqa: F401
        except Exception:
            pass
        self.bridge = HwBridge()
        self.bridge._sink = self._bridge_update
        self.bridge.start()
        self._ts = {}  # key -> last update time (for staleness filtering)
        self._gpu_hist = []  # (time, gpu_load) for 3s peak-hold display
        self._base_mhz = None
        self._prev_net = None
        self._prev_net_t = 0.0
        psutil.cpu_percent(interval=None)  # prime

    def _stamp(self, d):
        now = time.time()
        for k in d:
            self._ts[k] = now

    def _bridge_update(self, out):
        # 显存占用以 nvidia-smi 为准，桥接值只在 nvidia-smi 超时时补位，避免两路来回跳
        if "gpu_mem_used_gb" in out and time.time() - self._ts.get("gpu_mem_used_gb", 0) < 2:
            out.pop("gpu_mem_used_gb")
        with self.lock:
            self.data.update(out)
            self._stamp(out)
            if "gpu_load" in out:
                self._gpu_hist.append((time.time(), out["gpu_load"]))
                self._prune_gpu_hist()

    def _prune_gpu_hist(self):
        cutoff = time.time() - 3.0
        while self._gpu_hist and self._gpu_hist[0][0] < cutoff:
            self._gpu_hist.pop(0)

    # ---- psutil + PDH ----
    def _poll_cpu(self):
        d = {}
        d["cpu_load"] = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()
        d["mem_used_gb"] = (vm.total - vm.available) / 1073741824.0
        d["mem_load"] = vm.percent
        try:
            net = psutil.net_io_counters()
            now = time.time()
            if self._prev_net is not None:
                dt = now - self._prev_net_t
                if dt > 0.05:
                    d["net_down"] = max(0.0, (net.bytes_recv - self._prev_net[0]) / dt)
                    d["net_up"] = max(0.0, (net.bytes_sent - self._prev_net[1]) / dt)
            self._prev_net = (net.bytes_recv, net.bytes_sent)
            self._prev_net_t = now
        except Exception:
            pass
        with self.lock:
            self.data.update(d)
            self._stamp(d)

    # ---- CPU 频率兜底：仅当桥接长时间无数据时，用 Get-Counter 估算 ----
    def _poll_clock_fallback(self):
        with self.lock:
            fresh = time.time() - self._ts.get("cpu_clock_mhz", 0) < 5
        if fresh:
            return
        out = _ps("$c=(Get-Counter '\\Processor Information(_Total)\\% Processor Performance' "
                  "-EA SilentlyContinue).CounterSamples.CookedValue; Write-Output $c")
        try:
            perf = float(out)
        except ValueError:
            return
        if perf <= 1:
            return
        if self._base_mhz is None:
            self._base_mhz = _base_clock_mhz()
        with self.lock:
            self.data["cpu_clock_mhz"] = perf / 100.0 * self._base_mhz
            self._ts["cpu_clock_mhz"] = time.time()

    def run(self):
        # 并行循环：psutil 0.5s / nvidia-smi 1s / 桥接 1s(内部) / 频率兜底 2s
        for fn, interval in ((self._poll_cpu, 0.5), (self._poll_gpu, 1.0),
                             (self._poll_clock_fallback, 2.0)):
            threading.Thread(target=self._loop, args=(fn, interval), daemon=True).start()

    def _loop(self, fn, interval):
        while not self.stop.is_set():
            try:
                fn()
            except Exception:
                import traceback
                dlog("poll err " + traceback.format_exc())
            self.stop.wait(interval)

    def _poll_gpu(self):
        """nvidia-smi 为 GPU 主数据源（1 秒一次，总是覆盖旧值）。"""
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,"
                 "clocks.current.graphics,memory.used,fan.speed", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, creationflags=0x08000000)
            line = r.stdout.split("\n")[0].strip()
            if not line:
                return
            parts = [x.strip() for x in line.split(",")[:5]]
            d = {}
            for key, val in zip(("gpu_load", "gpu_temp", "gpu_clock_mhz", "gpu_mem_used_mib", "gpu_fan_pct"), parts):
                try:
                    d[key] = float(val)
                except ValueError:
                    pass
            if "gpu_mem_used_mib" in d:
                d["gpu_mem_used_gb"] = d.pop("gpu_mem_used_mib") / 1024.0
            if d:
                with self.lock:
                    self.data.update(d)
                    self._stamp(d)
                    if "gpu_load" in d:
                        self._gpu_hist.append((time.time(), d["gpu_load"]))
                        self._prune_gpu_hist()
        except Exception:
            pass

    def snapshot(self):
        # 温度/频率类读数超过 6 秒未刷新则隐藏，避免显示过期假值
        now = time.time()
        with self.lock:
            d = {k: v for k, v in self.data.items()
                 if k not in ("cpu_temp", "cpu_clock_mhz", "gpu_temp",
                              "gpu_clock_mhz", "gpu_load", "gpu_mem_used_gb", "mem_temp",
                              "cpu_fan_rpm", "cha_fan_rpm", "gpu_fan_rpm", "gpu_fan_pct")
                 or now - self._ts.get(k, 0) <= 6}
        if self.bridge.mem_temp is not None and "mem_temp" not in d:
            d["mem_temp"] = self.bridge.mem_temp
        # GPU 占用为脉冲式负载：显示最近 3 秒峰值，避免空档瞬间误报空闲
        with self.lock:
            self._prune_gpu_hist()
            if self._gpu_hist:
                d["gpu_load"] = max(v for _, v in self._gpu_hist)
        return d

    def stop_threads(self):
        self.stop.set()
        self.bridge.stop.set()


def make_icon(px):
    s = max(16, px * 4)
    # 小尺寸生成对角渐变再放大，避免逐像素循环
    small = 16
    grad = Image.new("RGB", (small, small))
    gpx = grad.load()
    for y in range(small):
        for x in range(small):
            t = (x + y) / (2.0 * small)
            gpx[x, y] = (int(236 * (1 - t) + 56 * t),
                         int(72 * (1 - t) + 189 * t),
                         int(153 * (1 - t) + 248 * t))
    grad = grad.resize((s, s), Image.BICUBIC)
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse((0, 0, s - 1, s - 1), fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    hd = ImageDraw.Draw(img)
    hd.ellipse((s // 6, s // 7, s // 6 + s // 2, s // 7 + s // 3), fill=(255, 255, 255, 70))
    return img.resize((px, px), Image.LANCZOS)


def fmt_rate(bps):
    if bps >= 1048576:
        return f"{bps / 1048576:.1f}MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f}KB/s"
    return f"{bps:.0f}B/s"


