# -*- coding: utf-8 -*-
"""
Fluke 8808A meter panel

  - big live reading with a range bar graph
  - mode buttons (DC/AC volts, DC/AC amps, ohms, frequency, continuity, diode)
  - speed, range lock and read interval
  - live graph: drag to pan, mouse wheel to zoom, scrollbar, LIVE button, hover readout
  - open an old log file and browse it
  - battery panel: % left, mAh / Wh used and left, time left, estimated empty time,
    configurable battery profiles, shutoff detection
  - CSV logging: per-period min / max / average summary, or every reading

Needs Python 3.8 or newer (with the Tkinter that comes with it) and pyserial:
    py -m pip install pyserial
Run:
    py fluke8808a_gui.py

Meter serial settings: same baud as the app (9600 or 19200), 8 data bits,
no parity, echo off, print-only rate 0. Null-modem cable to the meter.
"""
import array
import bisect
import csv
import datetime
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

import queue
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

SERIAL_ERROR = ""
try:
    import serial
    import serial.tools.list_ports as list_ports
except Exception as _e:
    serial = None
    list_ports = None
    SERIAL_ERROR = "%s: %s" % (type(_e).__name__, _e)

clock = time.monotonic

APP_VERSION = "2.1"
APP_TITLE = "Fluke 8808A Meter"
DEFAULT_PORT = "COM7"
SETTINGS_FILE = "fluke8808a_settings.json"
OHM = u"\u03a9"
MICRO = u"\u00b5"

# --------------------------------------------------------------------------- theme
BG = "#16161a"
PANEL = "#222227"
PANEL2 = "#1a1a1e"
BTN = "#2b2b32"
BTN_HOVER = "#36363f"
BORDER = "#3a3a44"
TEXT = "#e6e6ea"
DIM = "#9b9ba6"
FAINT = "#62626e"
PLOT_BG = "#121215"
GRID = "#2a2a31"
LCD_BG = "#06121a"
LCD_FG = "#35c6ff"

GREEN = "#39ff6a"
LIME = "#b4ff3d"
ORANGE = "#ff9a1f"
YELLOW = "#ffd23f"
CYAN = "#29d3ff"
MAGENTA = "#ff3df0"
RED = "#ff4d4d"
BLUE = "#3d9bff"
CONT_ON_BG = "#0c4a23"

UI = "Segoe UI"
MONO = "Consolas"
LCD = "Consolas"


def blend(c1, c2, t):
    """Mix two #rrggbb colours: t=0 gives c1, t=1 gives c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def init_fonts(root):
    global UI, MONO, LCD
    fams = set(f.lower() for f in tkfont.families(root))

    def pick(*names):
        for n in names:
            if n.lower() in fams:
                return n
        return names[-1]
    UI = pick("Segoe UI", "DejaVu Sans", "Helvetica")
    MONO = pick("Consolas", "DejaVu Sans Mono", "Courier New", "Courier")
    LCD = pick("OCR A Extended", "Consolas", "DejaVu Sans Mono", "Courier")


def setup_style(root):
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except tk.TclError:
        pass
    s.configure(".", background=PANEL, foreground=TEXT, fieldbackground=PANEL2,
                bordercolor=BORDER, lightcolor=PANEL, darkcolor=PANEL, troughcolor=PANEL2,
                selectbackground=blend(BLUE, PANEL, 0.5), selectforeground=TEXT,
                insertcolor=TEXT, font=(UI, 9))
    s.configure("TLabel", background=PANEL, foreground=TEXT)
    s.configure("Dim.TLabel", background=PANEL, foreground=DIM)
    s.configure("Bar.TLabel", background=BG, foreground=DIM)
    s.configure("TFrame", background=PANEL)
    s.configure("Bar.TFrame", background=BG)
    s.configure("TButton", background=BTN, foreground=TEXT, bordercolor=BORDER,
                lightcolor=BTN, darkcolor=BTN, focuscolor=BTN, padding=(8, 3))
    s.map("TButton", background=[("pressed", BORDER), ("active", BTN_HOVER), ("disabled", PANEL)],
          foreground=[("disabled", FAINT)])
    s.configure("Accent.TButton", background=blend(GREEN, PANEL, 0.78), foreground=GREEN,
                bordercolor=blend(GREEN, PANEL, 0.4), font=(UI, 9, "bold"))
    s.map("Accent.TButton", background=[("active", blend(GREEN, PANEL, 0.65))])
    s.configure("Stop.TButton", background=blend(RED, PANEL, 0.78), foreground=RED,
                bordercolor=blend(RED, PANEL, 0.4), font=(UI, 9, "bold"))
    s.map("Stop.TButton", background=[("active", blend(RED, PANEL, 0.65))])
    s.configure("TCombobox", fieldbackground=PANEL2, background=BTN, foreground=TEXT,
                arrowcolor=TEXT, bordercolor=BORDER, lightcolor=PANEL2, darkcolor=PANEL2)
    s.map("TCombobox", fieldbackground=[("readonly", PANEL2), ("disabled", PANEL)],
          foreground=[("disabled", FAINT)], arrowcolor=[("disabled", FAINT)])
    s.configure("TEntry", fieldbackground=PANEL2, foreground=TEXT, bordercolor=BORDER,
                lightcolor=PANEL2, darkcolor=PANEL2)
    for w in ("TRadiobutton", "TCheckbutton"):
        s.configure(w, background=PANEL, foreground=TEXT, indicatorbackground=PANEL2,
                    indicatorforeground=GREEN, focuscolor=PANEL)
        s.map(w, background=[("active", PANEL)], foreground=[("disabled", FAINT)],
              indicatorbackground=[("selected", PANEL2), ("disabled", PANEL)])
    s.configure("Horizontal.TScrollbar", background=BTN, troughcolor=PLOT_BG, bordercolor=PANEL,
                arrowcolor=DIM, lightcolor=BTN, darkcolor=BTN)
    s.map("Horizontal.TScrollbar", background=[("active", BTN_HOVER)])
    root.option_add("*TCombobox*Listbox.background", PANEL2)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", blend(BLUE, PANEL, 0.4))
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)


def draw_lcd_bar(c, x0, y0, x1, y1, left, right="", fg=LCD_FG, bg=LCD_BG):
    c.create_rectangle(x0, y0, x1, y1, fill=bg, outline=blend(fg, bg, 0.55))
    ym = (y0 + y1) / 2
    c.create_text(x0 + 9, ym, text=left.upper(), anchor="w", fill=fg, font=(LCD, 12, "bold"))
    if right:
        c.create_text(x1 - 9, ym, text=right, anchor="e", fill=fg, font=(LCD, 11, "bold"))


# --------------------------------------------------------------------------- meter data
# (command, label, unit, colour)
MODES = [
    ("VDC", "DC Volts", "V", ORANGE),
    ("VAC", "AC Volts", "V", YELLOW),
    ("ADC", "DC Amps", "A", GREEN),
    ("AAC", "AC Amps", "A", LIME),
    ("OHMS", "Resistance", OHM, CYAN),
    ("FREQ", "Frequency", "Hz", MAGENTA),
    ("CONT", "Continuity", OHM, CYAN),
    ("DIODE", "Diode", "V", RED),
]
MODE_UNITS = dict((m[0], m[2]) for m in MODES)
MODE_NAMES = dict((m[0], m[1]) for m in MODES)
MODE_COLORS = dict((m[0], m[3]) for m in MODES)
CURRENT_MODES = ("ADC", "AAC")
FIXED_RATE_MODES = ("CONT", "DIODE", "FREQ")   # the meter refuses RATE in these modes
# full-scale values of the meter's ranges, in order (RANGE 1, 2, 3...)
RANGES = {
    "VDC": [0.2, 2, 20, 200, 1000],
    "ADC": [200e-6, 2e-3, 20e-3, 200e-3, 2, 10],
    "OHMS": [200, 2e3, 20e3, 200e3, 2e6, 20e6, 100e6],
}
BAR_RANGES = dict(RANGES)
BAR_RANGES["VAC"] = [0.2, 2, 20, 200, 750]
OVERLOAD = 1e9           # readings this large are the meter's overload / open (OL) value
CONT_THRESHOLD = 20.0    # ohms: the 8808A beeps below this in continuity mode

SPEEDS = [("S", "Slow"), ("M", "Medium"), ("F", "Fast")]
POLL_CHOICES = ["Fastest", "0.1", "0.25", "0.5", "1", "2", "5", "10"]
LOG_CHOICES = ["Every reading", "1", "5", "10", "30", "60", "300"]
WINDOW_CHOICES = [("10 s", 10), ("30 s", 30), ("1 min", 60), ("5 min", 300), ("15 min", 900),
                  ("1 hour", 3600), ("6 hours", 21600), ("24 hours", 86400), ("All", 0)]
PREFIXES = [(1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, MICRO), (1e-9, "n")]

BATTERY_DEFAULTS = {
    "capacity_mah": 1300.0, "voltage": 3.7, "start_pct": 100.0, "usable_pct": 100.0,
    "recent_min": 10.0, "warn_pct": 10.0,
    "shutoff_on": True, "shutoff_ma": 0.2, "shutoff_s": 60.0, "shutoff_stop_log": True,
    "current_sign": 1,      # 1: positive reading = discharging; -1: leads the other way round
}

# ---- log file naming
DATE_FORMATS = [("MM-DD-YYYY", "%m-%d-%Y"), ("DD-MM-YYYY", "%d-%m-%Y"), ("YYYY-MM-DD", "%Y-%m-%d"),
                ("MM-DD-YY", "%m-%d-%y"), ("DD-MM-YY", "%d-%m-%y"), ("YYYYMMDD", "%Y%m%d"),
                ("Mon-DD-YYYY", "%b-%d-%Y"), ("No date", "")]
TIME_FORMATS = [("HH-MM-SS (24 h)", "%H-%M-%S"), ("HH-MM (24 h)", "%H-%M"), ("HHMMSS (24 h)", "%H%M%S"),
                ("hh-MM AM/PM", "%I-%M%p"), ("No time", "")]
PATTERN_PRESETS = ["{name}_{date}_{time}", "{date}_{time}_{name}", "{name}_{date}", "{date}_{name}",
                   "{name}_{mode}_{date}_{time}", "{name}", "{date}_{time}"]
NAMING_DEFAULTS = {"pattern": "{name}_{date}_{time}", "date_fmt": "MM-DD-YYYY",
                   "time_fmt": "HH-MM-SS (24 h)", "folder": ""}


# --------------------------------------------------------------------------- formatting
def pick_prefix(a):
    a = abs(a)
    if a == 0:
        return 1.0, ""
    for scale, p in PREFIXES:
        if a >= scale:
            return scale, p
    return PREFIXES[-1]


def si_format(value, unit):
    if value is None:
        return "----"
    if abs(value) >= OVERLOAD:
        return "OL"
    scale, p = pick_prefix(value)
    v = value / scale
    av = abs(v)
    if av < 10:
        s = "%.4f" % v
    elif av < 100:
        s = "%.3f" % v
    else:
        s = "%.2f" % v
    return u"%s %s%s" % (s, p, unit)


def range_text(full, unit):
    scale, p = pick_prefix(full)
    return u"%g %s%s" % (round(full / scale, 6), p, unit)


def fmt_duration(seconds):
    seconds = int(max(0, seconds))
    d, rem = divmod(seconds, 86400)
    s = "%02d:%02d:%02d" % (rem // 3600, (rem % 3600) // 60, rem % 60)
    return ("%dd %s" % (d, s)) if d else s


def fmt_hours(hours):
    if hours is None or hours != hours or hours < 0 or hours > 1e6:
        return "--"
    m = int(round(hours * 60))
    if m >= 48 * 60:
        return "%dd %dh" % (m // 1440, (m % 1440) // 60)
    return "%dh %02dm" % (m // 60, m % 60)


def fmt_size(n):
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024)
    return "%.1f MB" % (n / (1024 * 1024))


def nice_ticks(lo, hi, n=6):
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = mag * 10
    for m in (1, 2, 2.5, 5, 10):
        if span / (m * mag) <= n:
            step = m * mag
            break
    k0 = int(math.ceil(lo / step))
    k1 = int(math.floor(hi / step))
    return [k * step for k in range(k0, k1 + 1)]


TIME_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200,
              10800, 21600, 43200, 86400, 172800, 345600]


def build_log_name(pattern, name, date_fmt, time_fmt, mode, when):
    """Turn a pattern like '{name}_{date}_{time}' into a safe .csv file name."""
    df = dict(DATE_FORMATS).get(date_fmt, "")
    tf = dict(TIME_FORMATS).get(time_fmt, "")
    values = {"name": name.strip(), "date": when.strftime(df) if df else "",
              "time": when.strftime(tf) if tf else "", "mode": mode}
    s = pattern or "{name}_{date}_{time}"
    for k, v in values.items():
        s = s.replace("{" + k + "}", v)
    s = re.sub(r'[\\/:*?"<>|]', "-", s)           # characters Windows doesn't allow
    s = re.sub(r"([ _.-])[ _.-]+", r"\1", s)        # tidy separators left by empty parts
    s = s.strip(" _.-")
    if s.lower().endswith(".csv"):
        s = s[:-4]
    return (s or "meter_log") + ".csv"


def open_csv(path):
    return open(path, "w", newline="", encoding="utf-8-sig")


def open_csv_read(path):
    return open(path, "r", newline="", encoding="utf-8-sig")


def app_dir():
    """Folder for settings and logs: next to the .exe when packaged, else next to this script."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(name):
    """A file bundled with the app (inside the .exe when packaged)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def open_with_default_app(path):
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.call(["open", path])
    else:
        subprocess.call(["xdg-open", path])


_hour_cache = {}


def parse_stamp(s):
    """'2026-12-18 14:30:05.123' -> epoch seconds (local time), fast."""
    key = s[:13]
    base = _hour_cache.get(key)
    if base is None:
        base = time.mktime((int(s[0:4]), int(s[5:7]), int(s[8:10]), int(s[11:13]), 0, 0, 0, 0, -1))
        _hour_cache[key] = base
    return base + int(s[14:16]) * 60 + float(s[17:])


# --------------------------------------------------------------------------- serial worker
class MeterWorker(threading.Thread):
    """Talks to the meter in the background so the window never freezes."""

    def __init__(self, port, baud, mode, speed, range_idx, interval, out_q):
        threading.Thread.__init__(self)
        self.daemon = True
        self.port, self.baud = port, baud
        self.mode, self.speed, self.range_idx = mode, speed, range_idx
        self.interval = interval
        self.out_q = out_q
        self.cmd_q = queue.Queue()
        self.stop_event = threading.Event()
        self.ser = None

    def _read_prompt(self):
        buf = b""
        while True:
            c = self.ser.read(1)
            if not c:
                return buf
            buf += c
            if c == b">":
                return buf

    def send(self, command):
        """Send a command, return the reply text. The meter ends every reply with
        '=>' (OK), '?>' (not understood) or '!>' (could not be carried out)."""
        self.ser.reset_input_buffer()
        self.ser.write((command + "\r\n").encode("ascii"))
        raw = self._read_prompt().decode("ascii", "ignore")
        if not raw.endswith(">"):
            raise RuntimeError("No reply to %s. Check the null-modem cable, COM port and baud rate." % command)
        if raw.endswith("?>"):
            raise RuntimeError("Meter did not understand %s" % command)
        if raw.endswith("!>"):
            raise RuntimeError("Meter could not carry out %s" % command)
        return raw[:-2].strip()

    def sync(self):
        """Throw away anything still on the line so the first reply lines up."""
        old = self.ser.timeout
        try:
            self.ser.timeout = 0.5
            time.sleep(0.3)
            self.ser.reset_input_buffer()
            self.ser.write(b"\r\n")
            self._read_prompt()
            time.sleep(0.1)
            self.ser.reset_input_buffer()
        finally:
            self.ser.timeout = old

    def run(self):
        try:
            self.ser = serial.Serial(self.port, self.baud, bytesize=8, parity="N",
                                     stopbits=1, timeout=3)
        except Exception as e:
            self.out_q.put(("error", "Could not open %s:\n%s" % (self.port, e)))
            self.out_q.put(("disconnected", None))
            return
        try:
            self.sync()
            try:
                idn = self.send("*IDN?")
            except RuntimeError:
                idn = ""
            lines = [l.strip() for l in idn.replace("\r", "\n").split("\n") if l.strip()]
            idn = next((l for l in lines if "FLUKE" in l.upper()), lines[-1] if lines else "")
            self.send("REMS")
            self.send("FORMAT 1")
            self.send("TRIGGER 1")
            self.send(self.mode)
            self.apply_rate()
            self.apply_range()
            self.out_q.put(("connected", idn))

            fails = 0
            while not self.stop_event.is_set():
                self._run_pending_commands()
                t0 = clock()
                try:
                    reply = self.send("MEAS1?")
                    value = float(reply.split()[-1])
                    fails = 0
                except (RuntimeError, ValueError, IndexError) as e:
                    fails += 1
                    self.out_q.put(("warn", "Missed a reading: %s" % e))
                    if fails >= 5:
                        raise RuntimeError("5 readings in a row failed. Last problem: %s" % e)
                    continue
                self.out_q.put(("reading", time.time(), value, self.mode))
                interval = min(self.interval, 0.1) if self.mode == "CONT" else self.interval
                wait = interval - (clock() - t0)
                if wait > 0:
                    self.stop_event.wait(wait)
        except Exception as e:
            self.out_q.put(("error", str(e)))
        finally:
            try:
                self.send("LOCS")
            except Exception:
                pass
            try:
                self.ser.close()
            except Exception:
                pass
            self.out_q.put(("disconnected", None))

    def _run_pending_commands(self):
        while True:
            try:
                kind, arg = self.cmd_q.get_nowait()
            except queue.Empty:
                return
            try:
                if kind == "mode":
                    self.send(arg)
                    self.mode = arg
                    self.range_idx = None
                    self.apply_rate()
                elif kind == "rate":
                    self.speed = arg
                    self.apply_rate()
                elif kind == "range":
                    self.range_idx = arg
                    self.apply_range(always=True)
            except RuntimeError as e:
                self.out_q.put(("warn", str(e)))

    def apply_rate(self):
        if self.mode in FIXED_RATE_MODES:
            return
        try:
            self.send("RATE " + self.speed)
        except RuntimeError as e:
            self.out_q.put(("warn", "Speed not changed: %s" % e))

    def apply_range(self, always=False):
        if self.range_idx is None and not always:
            return
        try:
            self.send("AUTO" if self.range_idx is None else "RANGE %d" % self.range_idx)
        except RuntimeError as e:
            self.out_q.put(("warn", "Range not changed: %s. For 200 mA and below use the mA jack; "
                                    "for 2 A and 10 A use the 10 A jack." % e))


# --------------------------------------------------------------------------- battery
class BatteryMeter:
    """Counts charge (mAh) from DC current readings: discharging uses it up, charging puts it back."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.reset()

    def reset(self):
        self.used_mah = 0.0           # net: taken out minus put back in
        self.out_mah = 0.0            # total taken out (discharging)
        self.in_mah = 0.0             # total put back (charging)
        self.last = None              # (wall, discharge current in A; negative while charging)
        self.last_d = None
        self.start_wall = None
        self.now_wall = None
        self.hist_t = []              # one sample per second: time and mAh used
        self.hist_q = []
        self.unmeasured_s = 0.0
        self.stopped = None           # (wall, mAh, runtime_s)
        self.above_since = None
        self.low_since = None
        self.armed = False
        self.warned = False

    def gap(self):
        self.last = None

    def add(self, wall, amps):
        d = amps * (-1 if self.cfg.get("current_sign", 1) < 0 else 1)   # + discharging, - charging
        a = abs(d)
        if self.start_wall is None:
            self.start_wall = wall
        if self.last is not None:
            dt = wall - self.last[0]
            if 0 < dt <= 10:
                dq = (self.last[1] + d) / 2.0 * dt / 3.6      # A*s -> mAh
                if dq >= 0:
                    self.out_mah += dq
                else:
                    self.in_mah -= dq
                self.used_mah += dq
                # a battery can't hold more than full: a real charger stops at 100%
                floor = self.start_mah() - self.total_mah()
                if self.used_mah < floor:
                    self.used_mah = floor
            elif dt > 10:
                self.unmeasured_s += dt
        elif self.now_wall is not None and wall - self.now_wall > 10:
            self.unmeasured_s += wall - self.now_wall
        self.last = (wall, d)
        self.last_d = d
        self.now_wall = wall
        if not self.hist_t or wall - self.hist_t[-1] >= 1.0:
            self.hist_t.append(wall)
            self.hist_q.append(self.used_mah)

        event = None
        if self.cfg.get("shutoff_on") and self.stopped is None:
            thr = self.cfg.get("shutoff_ma", 0.2) / 1000.0
            if a > thr:
                self.low_since = None
                if self.above_since is None:
                    self.above_since = wall
                if wall - self.above_since >= 10:
                    self.armed = True
            else:
                self.above_since = None
                if self.armed:
                    if self.low_since is None:
                        self.low_since = (wall, self.used_mah)
                    elif wall - self.low_since[0] >= self.cfg.get("shutoff_s", 60):
                        w0, q0 = self.low_since
                        self.stopped = (w0, q0, w0 - self.start_wall)
                        event = "stopped"
        if self.cfg.get("warn_pct"):
            p = self.percent()
            if p is not None and not self.warned and p <= self.cfg["warn_pct"] and not self.charging():
                self.warned = True
                event = event or "low"
            elif p is not None and self.warned and p > self.cfg["warn_pct"] + 5:
                self.warned = False          # charged back up: warn again next time it runs low
        return event

    def charging(self):
        thr = max(self.cfg.get("shutoff_ma", 0.2), 0.05) / 1000.0
        return self.last_d is not None and self.last_d < -thr

    # ---- derived numbers
    def total_mah(self):
        return self.cfg["capacity_mah"] * self.cfg["usable_pct"] / 100.0

    def start_mah(self):
        return self.total_mah() * self.cfg["start_pct"] / 100.0

    def remaining_mah(self):
        return min(self.total_mah(), max(0.0, self.start_mah() - self.used_mah))

    def percent(self):
        t = self.total_mah()
        return self.remaining_mah() / t * 100.0 if t > 0 else None

    def elapsed_s(self):
        if self.start_wall is None or self.now_wall is None:
            return 0.0
        return self.now_wall - self.start_wall

    def avg_ma(self):
        h = (self.elapsed_s() - self.unmeasured_s) / 3600.0
        return self.used_mah / h if h > 1 / 360.0 else None

    def recent_ma(self):
        if len(self.hist_t) < 5:
            return None
        win = self.cfg.get("recent_min", 10) * 60
        t1, q1 = self.hist_t[-1], self.hist_q[-1]
        i = bisect.bisect_left(self.hist_t, t1 - win)
        t0, q0 = self.hist_t[i], self.hist_q[i]
        return (q1 - q0) / ((t1 - t0) / 3600.0) if t1 - t0 > 5 else None

    def hours_left(self, ma):
        if not ma or ma <= 0:
            return None
        return self.remaining_mah() / ma

    def hours_to_full(self, ma):
        """ma is the net rate (negative while charging)."""
        if not ma or ma >= 0:
            return None
        return (self.total_mah() - self.remaining_mah()) / -ma


# --------------------------------------------------------------------------- graph
class Graph(tk.Frame):
    """Time graph: drag to pan, wheel to zoom, scrollbar, LIVE follow, hover readout."""
    MAX_POINTS = 10000000
    PAD_L, PAD_R, PAD_T, PAD_B = 78, 16, 30, 28

    def __init__(self, master, on_view_change=None):
        tk.Frame.__init__(self, master, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        self.c = tk.Canvas(self, bg=PLOT_BG, highlightthickness=0, bd=0, cursor="crosshair")
        self.c.pack(fill="both", expand=True)
        self.sb = ttk.Scrollbar(self, orient="horizontal", command=self._on_scrollbar)
        self.sb.pack(fill="x")
        self.on_view_change = on_view_change
        self.times = array.array("d")
        self.values = array.array("d")
        self.wall0 = None
        self.unit, self.color, self.title = "A", GREEN, ""
        self.span = 300.0          # seconds shown; 0 = all
        self.follow = True
        self.view_end = 0.0
        self.markers = []          # (t, label, colour)
        self.pairs = False         # data is (min, max) pairs per period, from a summary log
        self.mouse = None
        self.drag = None
        self.view = None
        self.cols = None
        self.dirty = True
        c = self.c
        c.bind("<Configure>", lambda e: self.redraw())
        c.bind("<Motion>", self._on_motion)
        c.bind("<Leave>", self._on_leave)
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Double-Button-1>", lambda e: self.go_live())
        c.bind("<MouseWheel>", lambda e: self._zoom(e.x, 0.8 if e.delta > 0 else 1.25))
        c.bind("<Button-4>", lambda e: self._zoom(e.x, 0.8))
        c.bind("<Button-5>", lambda e: self._zoom(e.x, 1.25))

    # ---- data
    def set_mode(self, unit, color, title):
        self.unit, self.color, self.title = unit, color, title
        self.dirty = True

    def clear(self):
        self.times = array.array("d")
        self.values = array.array("d")
        self.wall0 = None
        self.markers = []
        self.pairs = False
        self.follow = True
        self.dirty = True

    def add(self, wall, v):
        if self.wall0 is None:
            self.wall0 = wall
        t = wall - self.wall0
        if self.times and t < self.times[-1]:
            t = self.times[-1]
        self.times.append(t)
        self.values.append(v)
        if len(self.times) > self.MAX_POINTS:
            self._thin()
        self.dirty = True

    def add_marker(self, wall, label, color):
        if self.wall0 is None:
            self.wall0 = wall
        self.markers.append((wall - self.wall0, label, color))
        self.dirty = True

    def _thin(self):
        """Halve the stored points, keeping the lowest and highest of every 4 so spikes survive."""
        t, v = self.times, self.values
        nt, nv = array.array("d"), array.array("d")
        n = len(t) - len(t) % 4
        for i in range(0, n, 4):
            seg = v[i:i + 4]
            a = i + seg.index(min(seg))
            b = i + seg.index(max(seg))
            if a > b:
                a, b = b, a
            nt.append(t[a])
            nv.append(v[a])
            if b != a:
                nt.append(t[b])
                nv.append(v[b])
        nt.extend(t[n:])
        nv.extend(v[n:])
        self.times, self.values = nt, nv

    # ---- view
    def _limits(self):
        first, last = self.times[0], self.times[-1]
        span = self.span if self.span else max(last - first, 1.0)
        lo_end = first + span
        hi_end = max(last, lo_end)
        return first, last, span, lo_end, hi_end

    def view_range(self):
        if not self.times:
            return None
        first, last, span, lo_end, hi_end = self._limits()
        if self.span == 0 or self.follow:
            end = hi_end
        else:
            end = min(max(self.view_end, lo_end), hi_end)
        return end - span, end

    def _set_end(self, end):
        first, last, span, lo_end, hi_end = self._limits()
        end = min(max(end, lo_end), hi_end)
        self.view_end = end
        self.follow = end >= hi_end - span * 0.001
        self.redraw()

    def go_live(self):
        self.follow = True
        self.redraw()
        if self.on_view_change:
            self.on_view_change()

    def set_span(self, seconds):
        self.span = float(seconds)
        if seconds == 0:
            self.follow = True
        self.redraw()

    def _zoom(self, x, factor):
        if not self.times or not self.view:
            return
        t0, t1, L, pw = self.view[0], self.view[1], self.view[2], self.view[3]
        frac = min(1.0, max(0.0, (x - L) / float(pw)))
        span = t1 - t0
        tc = t0 + frac * span
        first, last = self.times[0], self.times[-1]
        new = min(max(span * factor, 2.0), max((last - first) * 1.02, 10.0))
        self.span = new
        self.follow = False
        self._set_end(tc - frac * new + new)
        if self.on_view_change:
            self.on_view_change()

    def _on_press(self, e):
        if self.view and self.times:
            self.drag = (e.x, self.view[0], self.view[1])

    def _on_drag(self, e):
        if not self.drag or not self.view:
            return
        x0, t0, t1 = self.drag
        pw = self.view[3]
        dt = -(e.x - x0) / float(pw) * (t1 - t0)
        if self.span == 0:
            self.span = t1 - t0
        self.follow = False
        self.mouse = (e.x, e.y)
        self._set_end(t1 + dt)
        if self.on_view_change:
            self.on_view_change()

    def _on_release(self, e):
        self.drag = None

    def _on_scrollbar(self, *args):
        if not self.times:
            return
        first, last, span, lo_end, hi_end = self._limits()
        total = hi_end - first
        rng = self.view_range()
        if self.span == 0:
            self.span = span
        self.follow = False
        if args[0] == "moveto":
            start = first + float(args[1]) * total
            self._set_end(start + span)
        elif args[0] == "scroll":
            n = int(args[1])
            step = span * (0.9 if args[2] == "pages" else 0.1)
            self._set_end(rng[1] + n * step)
        if self.on_view_change:
            self.on_view_change()

    # ---- drawing
    def _time_label(self, wall, step, span):
        d = datetime.datetime.fromtimestamp(wall)
        if span > 86400 * 1.5:
            return d.strftime("%a %H:%M")
        if step >= 60:
            return d.strftime("%H:%M")
        return d.strftime("%H:%M:%S")

    def redraw(self):
        self.dirty = False
        c = self.c
        c.delete("all")
        self.view = None
        self.cols = None
        w, h = c.winfo_width(), c.winfo_height()
        L, R, T, B = self.PAD_L, self.PAD_R, self.PAD_T, self.PAD_B
        pw, ph = w - L - R, h - T - B
        if pw < 60 or ph < 40:
            return
        c.create_text(L, 15, text=self.title.upper(), anchor="w", fill=self.color, font=(UI, 10, "bold"))
        if not self.times:
            c.create_rectangle(L, T, L + pw, T + ph, outline=GRID)
            c.create_text(L + pw / 2, T + ph / 2, text="Waiting for readings...", fill=FAINT, font=(UI, 11))
            self.sb.set(0, 1)
            return

        start, end = self.view_range()
        span = end - start
        first, last = self.times[0], self.times[-1]
        hi_end = max(last, first + span)
        total = max(hi_end - first, 1e-9)
        self.sb.set((start - first) / total, (end - first) / total)
        state = "LIVE" if (self.follow or self.span == 0) else "PAUSED  -  double-click or press LIVE to follow"
        if self.title.startswith("File:"):
            state = "" if (self.follow or self.span == 0) else "drag, zoom or scroll to explore"
        c.create_text(L + pw, 15, text=state, anchor="e", fill=GREEN if state == "LIVE" else ORANGE,
                      font=(UI, 9, "bold"))

        times, values = self.times, self.values
        i0 = bisect.bisect_left(times, start)
        i1 = bisect.bisect_right(times, end)
        n = i1 - i0
        typ = (times[i1 - 1] - times[i0]) / (n - 1) if n > 1 else 1.0
        if self.pairs:
            typ *= 2
        gap_thr = max(3.0, typ * 20)

        def X(t):
            return L + (t - start) / span * pw

        runs = []           # list of coordinate lists, broken at gaps
        if n > 2 * pw:
            # envelope: lowest and highest reading in each pixel column
            cols = []
            idx = i0
            dt = span / pw
            vmin = vmax = None
            for col in range(pw):
                j = bisect.bisect_right(times, start + (col + 1) * dt, idx, i1)
                if j > idx:
                    seg = values[idx:j]
                    lo, hi = min(seg), max(seg)
                    cols.append((col, lo, hi))
                    vmin = lo if vmin is None else min(vmin, lo)
                    vmax = hi if vmax is None else max(vmax, hi)
                elif 0 < idx < len(times) and times[idx] - times[idx - 1] > gap_thr:
                    cols.append(None)
                idx = j
            self.cols = cols
        else:
            vs = values[i0:i1]
            vmin = min(vs) if n else 0.0
            vmax = max(vs) if n else 1.0

        if vmin is None:
            vmin, vmax = 0.0, 1.0
        pad = (vmax - vmin) * 0.08 if vmax > vmin else (abs(vmax) * 0.05 or 1e-6)
        y0, y1 = vmin - pad, vmax + pad

        def Y(v):
            return T + ph - (v - y0) / (y1 - y0) * ph

        # grid
        scale, prefix = pick_prefix(max(abs(y0), abs(y1)))
        for yv in nice_ticks(y0, y1, 6):
            y = Y(yv)
            c.create_line(L, y, L + pw, y, fill=GRID)
            label = "%.6g" % (yv / scale)
            if label in ("-0", "-0.0"):
                label = "0"
            c.create_text(L - 6, y, text=u"%s %s%s" % (label, prefix, self.unit), anchor="e",
                          fill=DIM, font=(MONO, 9))
        step = TIME_STEPS[-1]
        for s in TIME_STEPS:
            if span / s <= 7:
                step = s
                break
        wall0 = self.wall0
        k = math.ceil((wall0 + start) / step) * step
        while k <= wall0 + end:
            x = X(k - wall0)
            c.create_line(x, T, x, T + ph, fill=GRID)
            if x + 34 <= w:
                c.create_text(x, T + ph + 13, text=self._time_label(k, step, span), fill=DIM, font=(MONO, 9))
            k += step
        c.create_rectangle(L, T, L + pw, T + ph, outline=blend(self.color, PLOT_BG, 0.55))

        # data
        if self.cols is not None:
            cur = []
            for item in self.cols:
                if item is None:
                    if cur:
                        runs.append(cur)
                    cur = []
                    continue
                col, lo, hi = item
                x = L + col + 0.5
                cur.extend((x, Y(lo), x, Y(hi)))
            if cur:
                runs.append(cur)
        elif self.pairs:
            # summary log: a vertical bar from min to max for each period, joined along the minimums
            if i0 % 2:
                i0 -= 1
            bars = []
            cur = []
            prev = None
            for i in range(i0, i1 - 1, 2):
                t = times[i]
                x, ylo, yhi = X(t), Y(values[i]), Y(values[i + 1])
                if prev is not None and t - prev > gap_thr:
                    runs.append(cur)
                    cur = []
                cur.extend((x, ylo))
                if yhi < ylo - 1:
                    bars.append((x, ylo, yhi))
                prev = t
            if cur:
                runs.append(cur)
            for x, ylo, yhi in bars:
                c.create_line(x, ylo, x, yhi, fill=self.color, width=1)
        else:
            cur = []
            prev = None
            for i in range(i0, i1):
                t = times[i]
                if prev is not None and t - prev > gap_thr:
                    runs.append(cur)
                    cur = []
                cur.extend((X(t), Y(values[i])))
                prev = t
            if cur:
                runs.append(cur)
        for run in runs:
            if len(run) >= 4:
                c.create_line(*run, fill=self.color, width=1)
            elif len(run) == 2:
                c.create_oval(run[0] - 2, run[1] - 2, run[0] + 2, run[1] + 2, fill=self.color, outline="")
        if (self.follow or self.span == 0) and n:
            x, y = X(times[i1 - 1]), Y(values[i1 - 1])
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=self.color, outline="")

        # markers
        shown = 0
        for t, label, color in self.markers:
            if start <= t <= end:
                x = X(t)
                c.create_line(x, T, x, T + ph, fill=color, dash=(4, 3))
                c.create_text(x + 4, T + 4 + (shown % 3) * 14, text=label, anchor="nw", fill=color,
                              font=(UI, 8, "bold"))
                shown += 1

        self.view = (start, end, L, pw, T, ph, y0, y1)
        self._draw_hover()

    def _on_motion(self, e):
        self.mouse = (e.x, e.y)
        self._draw_hover()

    def _on_leave(self, e):
        self.mouse = None
        self.c.delete("hover")

    def _draw_hover(self):
        c = self.c
        c.delete("hover")
        if not self.view or not self.times or not self.mouse or self.drag:
            return
        mx, my = self.mouse
        t0, t1, L, pw, T, ph, y0, y1 = self.view
        if mx < L or mx > L + pw or my < T or my > T + ph:
            return
        t = t0 + (mx - L) / float(pw) * (t1 - t0)
        i = bisect.bisect_left(self.times, t)
        if i >= len(self.times):
            i = len(self.times) - 1
        if i > 0 and abs(self.times[i - 1] - t) < abs(self.times[i] - t):
            i -= 1
        tt, v = self.times[i], self.values[i]
        if tt < t0 or tt > t1:
            return
        x = L + (tt - t0) / (t1 - t0) * pw
        y = T + ph - (v - y0) / (y1 - y0) * ph
        c.create_line(x, T, x, T + ph, fill=DIM, dash=(2, 3), tags="hover")
        c.create_oval(x - 4, y - 4, x + 4, y + 4, outline=self.color, width=2, tags="hover")
        text = u"%s\n%s" % (si_format(v, self.unit),
                            datetime.datetime.fromtimestamp(self.wall0 + tt).strftime("%a %Y-%m-%d %H:%M:%S"))
        if self.cols is not None:
            col = int(mx - L)
            for item in self.cols:
                if item and item[0] == col:
                    text += u"\nthis pixel: %s to %s" % (si_format(item[1], self.unit), si_format(item[2], self.unit))
                    break
        anchor = "nw" if x < L + pw - 230 else "ne"
        dx = 12 if anchor == "nw" else -12
        item = c.create_text(x + dx, T + 10, text=text, anchor=anchor, font=(MONO, 9), fill=TEXT, tags="hover")
        bx = c.bbox(item)
        if bx:
            bg = c.create_rectangle(bx[0] - 6, bx[1] - 4, bx[2] + 6, bx[3] + 4, fill=PANEL,
                                    outline=self.color, tags="hover")
            c.tag_lower(bg, item)


# --------------------------------------------------------------------------- reading panel
class ReadingPanel(tk.Canvas):
    H = 156

    def __init__(self, master):
        tk.Canvas.__init__(self, master, height=self.H, bg=PANEL, highlightthickness=1,
                           highlightbackground=BORDER, bd=0)
        self.st = dict(mode="ADC", text="----", color=GREEN, over=False, frac=None, scale="",
                       time="", sub="", beep=False, right="AUTO")
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, **kw):
        self.st.update(kw)

    def redraw(self):
        c = self
        c.delete("all")
        w, h = c.winfo_width(), self.H
        if w < 60:
            return
        st = self.st
        beep = st["beep"]
        bg = CONT_ON_BG if beep else PANEL
        c.configure(bg=bg)
        mode_col = st["color"]
        color = "#ffffff" if beep else (RED if st["over"] else mode_col)
        draw_lcd_bar(c, 8, 8, w - 8, 34, MODE_NAMES[st["mode"]], st["right"],
                     fg="#c9ffd8" if beep else mode_col, bg="#082a14" if beep else LCD_BG)
        x, y = w - 16, 74
        f = (MONO, 34, "bold")
        glow = blend(color, bg, 0.78)
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
            c.create_text(x + dx, y + dy, text=st["text"], anchor="e", fill=glow, font=f)
        c.create_text(x, y, text=st["text"], anchor="e", fill=color, font=f)
        sub_col = "#d8ffe2" if beep else (RED if st["over"] else DIM)
        c.create_text(16, 110, text=st["sub"], anchor="w", fill=sub_col, font=(UI, 9, "bold"))
        c.create_text(w - 16, 110, text=st["time"], anchor="e", fill="#d8ffe2" if beep else DIM, font=(MONO, 9))
        if st["frac"] is not None:
            n, x0, x1, y0, y1, gap = 32, 16, w - 16, 123, 136, 2
            segw = (x1 - x0 - gap * (n - 1)) / float(n)
            lit = int(math.ceil(min(1.0, max(0.0, st["frac"])) * n - 1e-9))
            for i in range(n):
                sx = x0 + i * (segw + gap)
                segcol = mode_col if i < n * 0.85 else RED
                c.create_rectangle(sx, y0, sx + segw, y1, outline="",
                                   fill=segcol if i < lit else blend(segcol, bg, 0.86))
            c.create_text(16, 146, text="0", anchor="w", fill=FAINT, font=(MONO, 8))
            c.create_text(w - 16, 146, text=st["scale"], anchor="e", fill=FAINT, font=(MONO, 8))


# --------------------------------------------------------------------------- battery panel
class BatteryPanel(tk.Canvas):
    H = 238

    def __init__(self, master):
        tk.Canvas.__init__(self, master, height=self.H, width=350, bg=PANEL, highlightthickness=0, bd=0)
        self.info = None
        self.bind("<Configure>", lambda e: self.redraw())

    def redraw(self):
        c = self
        c.delete("all")
        w = c.winfo_width()
        if w < 100:
            return
        info = self.info or {}
        pct = info.get("pct")
        active = info.get("active", False)
        if pct is None:
            col = FAINT
        elif pct > 50:
            col = GREEN
        elif pct > 20:
            col = YELLOW
        else:
            col = RED
        if info.get("charging"):
            col = BLUE
        if not active:
            col = blend(col, PANEL, 0.35)
        draw_lcd_bar(c, 8, 8, w - 8, 34, "Battery", info.get("title", ""), fg=col)
        # battery outline
        x0, y0, x1, y1 = 16, 48, 168, 102
        c.create_rectangle(x0, y0, x1, y1, outline=col, width=2)
        c.create_rectangle(x1 + 1, (y0 + y1) / 2 - 11, x1 + 9, (y0 + y1) / 2 + 11, outline=col, fill=col)
        n, pad, gap = 10, 5, 3
        segw = (x1 - x0 - 2 * pad - gap * (n - 1)) / float(n)
        lit = int(math.ceil(pct / 10.0 - 1e-9)) if pct is not None else 0
        for i in range(n):
            sx = x0 + pad + i * (segw + gap)
            c.create_rectangle(sx, y0 + pad, sx + segw, y1 - pad, outline="",
                               fill=col if i < lit else blend(col, PANEL, 0.86))
        ptxt = "--.-%" if pct is None else "%.1f%%" % pct
        tx = x1 + 22
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            c.create_text(tx + dx, 66 + dy, text=ptxt, anchor="w", fill=blend(col, PANEL, 0.75), font=(MONO, 24, "bold"))
        c.create_text(tx, 66, text=ptxt, anchor="w", fill=col, font=(MONO, 24, "bold"))
        c.create_text(tx + 2, 94, text=info.get("pct_note", "remaining"), anchor="w",
                      fill=BLUE if info.get("charging") else DIM, font=(UI, 8, "bold" if info.get("charging") else ""))
        rows = info.get("rows", [])
        y = 118
        for label, value, vcol in rows:
            c.create_text(16, y, text=label, anchor="w", fill=DIM, font=(UI, 9))
            c.create_text(98, y, text=value, anchor="w", fill=vcol or TEXT, font=(MONO, 9))
            y += 16
        msg = info.get("msg")
        if msg:
            c.create_text(16, y + 4, text=msg[0], anchor="w", fill=msg[1], font=(UI, 9, "bold"),
                          width=w - 24)


# --------------------------------------------------------------------------- small widgets
def section(parent, title):
    outer = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, bd=0)
    tk.Label(outer, text=title, bg=PANEL, fg=TEXT, font=(UI, 10, "bold")).pack(anchor="w", padx=9, pady=(5, 0))
    inner = tk.Frame(outer, bg=PANEL)
    inner.pack(fill="both", expand=True, padx=9, pady=(3, 8))
    return outer, inner


class NeonButton(tk.Frame):
    def __init__(self, master, text, command, color=GREEN, font=None, pady=4, width=None):
        tk.Frame.__init__(self, master, bg=BORDER)
        self.color = color
        self.b = tk.Button(self, text=text, command=command, relief="flat", bd=0, bg=BTN, fg=TEXT,
                           activebackground=BTN_HOVER, activeforeground=TEXT, cursor="hand2",
                           font=font or (UI, 10), pady=pady, highlightthickness=0)
        if width:
            self.b.config(width=width)
        self.b.pack(fill="both", expand=True, padx=1, pady=1)

    def set_active(self, on, color=None):
        col = color or self.color
        if on:
            self.config(bg=col)
            self.b.config(bg=blend(col, PANEL, 0.8), fg=col, activebackground=blend(col, PANEL, 0.7),
                          activeforeground=col, font=(UI, 10, "bold"))
        else:
            self.config(bg=BORDER)
            self.b.config(bg=BTN, fg=TEXT, activebackground=BTN_HOVER, activeforeground=TEXT, font=(UI, 10))

    def set_text(self, text):
        self.b.config(text=text)

    def set_enabled(self, on):
        self.b.config(state="normal" if on else "disabled", disabledforeground=FAINT,
                      cursor="hand2" if on else "arrow")


class Tile(tk.Frame):
    def __init__(self, master, title, color):
        tk.Frame.__init__(self, master, bg=blend(color, PANEL, 0.35))
        inner = tk.Frame(self, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Label(inner, text=title, bg=PANEL, fg=TEXT, font=(UI, 10)).pack(anchor="w", padx=10, pady=(6, 0))
        self.value = tk.Label(inner, text="----", bg=PANEL, fg=color, font=(MONO, 16, "bold"))
        self.value.pack(anchor="w", padx=10)
        self.sub = tk.Label(inner, text="", bg=PANEL, fg=DIM, font=(UI, 8))
        self.sub.pack(anchor="w", padx=10, pady=(0, 6))

    def set(self, value, sub=""):
        self.value.config(text=value)
        self.sub.config(text=sub)


# --------------------------------------------------------------------------- dialogs
class NamingDialog:
    """How log files are named and where they go."""

    def __init__(self, app):
        self.app = app
        top = self.top = tk.Toplevel(app.root, bg=PANEL)
        top.title("Log file naming")
        top.transient(app.root)
        top.resizable(False, False)
        f = ttk.Frame(top, padding=14)
        f.pack(fill="both", expand=True)
        self.folder_var = tk.StringVar(value=app.naming.get("folder") or app.script_dir)
        self.pattern_var = tk.StringVar(value=app.naming["pattern"])
        self.date_var = tk.StringVar(value=app.naming["date_fmt"])
        self.time_var = tk.StringVar(value=app.naming["time_fmt"])
        self.preview = tk.StringVar()

        ttk.Label(f, text="Save logs in").grid(row=0, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.folder_var, width=44).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f, text="Browse...", command=self.browse).grid(row=0, column=2)
        ttk.Label(f, text="Pattern").grid(row=1, column=0, sticky="w", pady=(10, 0))
        pc = ttk.Combobox(f, textvariable=self.pattern_var, values=PATTERN_PRESETS, width=42)
        pc.grid(row=1, column=1, columnspan=2, sticky="ew", padx=6, pady=(10, 0))
        ttk.Label(f, text="Pick one or type your own. Parts:  {name}  {date}  {time}  {mode}\n"
                          "Anything else is kept as typed, e.g.  PSU-{name}-{date}",
                  style="Dim.TLabel").grid(row=2, column=1, columnspan=2, sticky="w", padx=6)
        ttk.Label(f, text="Date format").grid(row=3, column=0, sticky="w", pady=(10, 0))
        dc = ttk.Combobox(f, textvariable=self.date_var, state="readonly", width=18,
                          values=[n for n, _ in DATE_FORMATS])
        dc.grid(row=3, column=1, sticky="w", padx=6, pady=(10, 0))
        ttk.Label(f, text="Time format").grid(row=4, column=0, sticky="w", pady=(6, 0))
        tc = ttk.Combobox(f, textvariable=self.time_var, state="readonly", width=18,
                          values=[n for n, _ in TIME_FORMATS])
        tc.grid(row=4, column=1, sticky="w", padx=6, pady=(6, 0))
        ttk.Label(f, text="Example").grid(row=5, column=0, sticky="w", pady=(12, 0))
        tk.Label(f, textvariable=self.preview, bg=PANEL, fg=CYAN, font=(UI, 10, "bold")).grid(
            row=5, column=1, columnspan=2, sticky="w", padx=6, pady=(12, 0))
        ttk.Label(f, text="If the file already exists, _2, _3... is added instead of overwriting.",
                  style="Dim.TLabel").grid(row=6, column=1, columnspan=2, sticky="w", padx=6)
        b = ttk.Frame(f)
        b.grid(row=7, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(b, text="Reset to defaults", command=self.defaults).pack(side="left", padx=(0, 20))
        ttk.Button(b, text="Cancel", command=top.destroy).pack(side="left", padx=4)
        ttk.Button(b, text="Save", style="Accent.TButton", command=self.save).pack(side="left")
        for wdg in (pc, dc, tc):
            wdg.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        pc.bind("<KeyRelease>", lambda e: self.refresh())
        self.refresh()
        top.grab_set()

    def current(self):
        return {"pattern": self.pattern_var.get().strip() or NAMING_DEFAULTS["pattern"],
                "date_fmt": self.date_var.get(), "time_fmt": self.time_var.get(),
                "folder": self.folder_var.get().strip()}

    def refresh(self):
        name = self.app.log_name_var.get().strip() or "PSU-test"
        self.preview.set(self.app.make_log_name(self.current(), name=name))

    def browse(self):
        d = filedialog.askdirectory(parent=self.top, initialdir=self.folder_var.get() or self.app.script_dir,
                                    title="Folder for log files")
        if d:
            self.folder_var.set(d)

    def defaults(self):
        self.pattern_var.set(NAMING_DEFAULTS["pattern"])
        self.date_var.set(NAMING_DEFAULTS["date_fmt"])
        self.time_var.set(NAMING_DEFAULTS["time_fmt"])
        self.folder_var.set(self.app.script_dir)
        self.refresh()

    def save(self):
        n = self.current()
        if n["folder"] and not os.path.isdir(n["folder"]):
            messagebox.showerror("Folder not found", "That folder doesn't exist:\n" + n["folder"], parent=self.top)
            return
        if n["folder"] == self.app.script_dir:
            n["folder"] = ""
        self.app.naming = n
        self.app.save_settings()
        self.app.update_preview()
        self.top.destroy()


class BatteryDialog:
    """Battery settings, with named profiles."""
    FIELDS = [  # key, label, unit, minimum, maximum
        ("capacity_mah", "Capacity", "mAh", 0.001, 1e7),
        ("voltage", "Nominal voltage", "V", 0.001, 1000),
        ("start_pct", "Charge at start", "%", 0, 100),
        ("usable_pct", "Usable capacity", "% of rated", 1, 100),
        ("recent_min", "Recent average over", "minutes", 0.5, 1440),
        ("warn_pct", "Low battery warning at", "%  (0 = off)", 0, 100),
        ("shutoff_ma", "Device off below", "mA", 0.0001, 10000),
        ("shutoff_s", "...for at least", "seconds", 1, 86400),
    ]

    def __init__(self, app):
        self.app = app
        top = self.top = tk.Toplevel(app.root, bg=PANEL)
        top.title("Battery settings")
        top.transient(app.root)
        top.resizable(False, False)
        f = ttk.Frame(top, padding=14)
        f.pack(fill="both", expand=True)
        cfg = app.battery_cfg

        ttk.Label(f, text="Profile").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value=app.battery_profile or "")
        self.profile_box = ttk.Combobox(f, textvariable=self.name_var, width=26,
                                        values=sorted(app.battery_profiles.keys()))
        self.profile_box.grid(row=0, column=1, columnspan=2, sticky="w", padx=6)
        self.profile_box.bind("<<ComboboxSelected>>", lambda e: self.load_profile())
        pb = ttk.Frame(f)
        pb.grid(row=1, column=1, columnspan=2, sticky="w", padx=6, pady=(4, 8))
        ttk.Button(pb, text="Save as profile", command=self.save_profile).pack(side="left")
        ttk.Button(pb, text="Delete profile", command=self.delete_profile).pack(side="left", padx=6)

        self.vars = {}
        r = 2
        for key, label, unit, lo, hi in self.FIELDS:
            if key == "shutoff_ma":
                ttk.Separator(f).grid(row=r, column=0, columnspan=3, sticky="ew", pady=8)
                r += 1
                self.shut_on = tk.BooleanVar(value=bool(cfg.get("shutoff_on")))
                ttk.Checkbutton(f, text="Detect when the device turns off (battery empty)",
                                variable=self.shut_on).grid(row=r, column=0, columnspan=3, sticky="w")
                r += 1
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar(value="%g" % cfg.get(key, BATTERY_DEFAULTS[key]))
            e = ttk.Entry(f, textvariable=v, width=10)
            e.grid(row=r, column=1, sticky="w", padx=6, pady=2)
            e.bind("<KeyRelease>", lambda ev: self.refresh_energy())
            ttk.Label(f, text=unit, style="Dim.TLabel").grid(row=r, column=2, sticky="w")
            self.vars[key] = v
            r += 1
            if key == "voltage":
                self.energy = tk.StringVar()
                ttk.Label(f, text="Energy").grid(row=r, column=0, sticky="w", pady=2)
                tk.Label(f, textvariable=self.energy, bg=PANEL, fg=CYAN, font=(MONO, 9)).grid(
                    row=r, column=1, columnspan=2, sticky="w", padx=6)
                r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=3, sticky="ew", pady=8)
        r += 1
        ttk.Label(f, text="Current direction").grid(row=r, column=0, sticky="w")
        self.dir_choices = ["Positive reading = discharging (normal)",
                            "Negative reading = discharging (leads reversed)"]
        self.dir_var = tk.StringVar(value=self.dir_choices[0 if cfg.get("current_sign", 1) >= 0 else 1])
        ttk.Combobox(f, textvariable=self.dir_var, values=self.dir_choices, state="readonly", width=40).grid(
            row=r, column=1, columnspan=2, sticky="w", padx=6)
        r += 1
        ttk.Label(f, text="Charging (the opposite sign) adds charge back, up to 100%.", style="Dim.TLabel").grid(
            row=r, column=1, columnspan=2, sticky="w", padx=6)
        r += 1
        self.stop_log = tk.BooleanVar(value=bool(cfg.get("shutoff_stop_log")))
        ttk.Checkbutton(f, text="Stop logging when the device turns off", variable=self.stop_log).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(4, 0))
        r += 1
        ttk.Label(f, text="Charge is counted from DC current in Battery test mode.\n"
                          "Wh uses the nominal voltage, since the meter measures current only.",
                  style="Dim.TLabel").grid(row=r, column=0, columnspan=3, sticky="w", pady=(10, 0))
        r += 1
        b = ttk.Frame(f)
        b.grid(row=r, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(b, text="Cancel", command=top.destroy).pack(side="left", padx=4)
        ttk.Button(b, text="Apply", style="Accent.TButton", command=self.apply).pack(side="left")
        self.refresh_energy()
        top.grab_set()

    def read(self, quiet=False):
        cfg = {}
        for key, label, unit, lo, hi in self.FIELDS:
            try:
                v = float(self.vars[key].get())
            except ValueError:
                if quiet:
                    return None
                raise ValueError("%s must be a number." % label)
            if not (lo <= v <= hi):
                if quiet:
                    return None
                raise ValueError("%s must be between %g and %g." % (label, lo, hi))
            cfg[key] = v
        cfg["shutoff_on"] = bool(self.shut_on.get())
        cfg["shutoff_stop_log"] = bool(self.stop_log.get())
        cfg["current_sign"] = 1 if self.dir_var.get() == self.dir_choices[0] else -1
        return cfg

    def refresh_energy(self):
        try:
            wh = float(self.vars["capacity_mah"].get()) * float(self.vars["voltage"].get()) / 1000.0
            self.energy.set("%.2f Wh" % wh)
        except ValueError:
            self.energy.set("--")

    def load_profile(self):
        p = self.app.battery_profiles.get(self.name_var.get())
        if not p:
            return
        for key in self.vars:
            if key in p:
                self.vars[key].set("%g" % p[key])
        self.shut_on.set(bool(p.get("shutoff_on", True)))
        self.stop_log.set(bool(p.get("shutoff_stop_log", True)))
        self.dir_var.set(self.dir_choices[0 if p.get("current_sign", 1) >= 0 else 1])
        self.refresh_energy()

    def save_profile(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showinfo("Profile name", "Type a name in the Profile box first.", parent=self.top)
            return
        try:
            cfg = self.read()
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=self.top)
            return
        self.app.battery_profiles[name] = cfg
        self.profile_box["values"] = sorted(self.app.battery_profiles.keys())
        self.app.save_settings()

    def delete_profile(self):
        name = self.name_var.get().strip()
        if name in self.app.battery_profiles:
            del self.app.battery_profiles[name]
            self.profile_box["values"] = sorted(self.app.battery_profiles.keys())
            self.name_var.set("")
            self.app.save_settings()

    def apply(self):
        try:
            cfg = self.read()
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=self.top)
            return
        self.app.battery_cfg.update(cfg)
        self.app.battery_profile = self.name_var.get().strip()
        self.app.save_settings()
        self.app.refresh_battery()
        self.top.destroy()


# --------------------------------------------------------------------------- main window
class App:
    def __init__(self, root):
        self.root = root
        root.title("%s  v%s" % (APP_TITLE, APP_VERSION))
        root.configure(bg=BG)
        root.geometry("1320x830")
        root.minsize(1180, 780)
        init_fonts(root)
        setup_style(root)

        self.script_dir = app_dir()
        try:
            root.iconbitmap(default=resource_path("fluke8808a.ico"))
        except Exception:
            pass
        self.out_q = queue.Queue()
        self.worker = None
        self.connected = False
        self.idn = ""
        self.mode = "ADC"
        self.range_idx = None
        self.test_mode = "general"      # "general" or "battery"

        self.port_var = tk.StringVar()
        self.baud_var = tk.StringVar(value="19200")
        self.speed_var = tk.StringVar(value="M")
        self.poll_var = tk.StringVar(value="0.5")
        self.range_var = tk.StringVar(value="Auto")
        self.status_var = tk.StringVar(value="Not connected")
        self.log_name_var = tk.StringVar()
        self.preview_var = tk.StringVar()
        self.log_every_var = tk.StringVar(value="1")
        self.stop_after_var = tk.StringVar()
        self.log_status_var = tk.StringVar(value="Not logging")
        self.window_var = tk.StringVar(value="5 min")

        self.naming = dict(NAMING_DEFAULTS)
        self.battery_cfg = dict(BATTERY_DEFAULTS)
        self.battery_profiles = {}
        self.battery_profile = ""
        self.battery = BatteryMeter(self.battery_cfg)
        self.battery_msg = None

        self.log_file = None
        self.log_writer = None
        self.log_rows = 0
        self.log_wall0 = None
        self.log_every = 1.0
        self.stop_after = None
        self.bucket = None
        self.current_log_path = None
        self.last_log_path = None

        self.viewing_file = None
        self.rate_n = 0
        self.rate = 0.0
        self.rate_t = clock()
        self.last_over_warn = 0
        self.panel_dirty = True
        self.reset_stats()

        self.load_settings()
        self.build_ui()
        self.refresh_ports()
        self.show_mode()
        self.apply_test_mode()
        self.update_preview()
        self.refresh_battery()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll_queue)
        root.after(500, self.tick)
        if serial is None:
            messagebox.showerror(
                "pyserial missing",
                "This Python can't load pyserial:\n%s\n\n"
                "Python running this app:\n%s  (version %s)\n\n"
                "To install pyserial for this exact Python, run in Command Prompt:\n"
                "\"%s\" -m pip install pyserial"
                % (SERIAL_ERROR, sys.executable, sys.version.split()[0], sys.executable))

    # ================================================================ layout
    def build_ui(self):
        root = self.root

        # ---- top bar
        top = ttk.Frame(root, padding=(12, 8), style="Bar.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="Port", style="Bar.TLabel").pack(side="left")
        self.port_box = ttk.Combobox(top, textvariable=self.port_var, width=9)
        self.port_box.pack(side="left", padx=(5, 3))
        ttk.Button(top, text="Refresh", command=self.refresh_ports).pack(side="left")
        ttk.Label(top, text="Baud", style="Bar.TLabel").pack(side="left", padx=(14, 5))
        ttk.Combobox(top, textvariable=self.baud_var, width=7, state="readonly",
                     values=["1200", "2400", "4800", "9600", "19200"]).pack(side="left")
        self.connect_btn = ttk.Button(top, text="Connect", width=13, style="Accent.TButton",
                                      command=self.toggle_connect)
        self.connect_btn.pack(side="left", padx=14)
        ttk.Button(top, text="Open log...", command=self.on_open_log).pack(side="left")
        ttk.Label(top, text="Testing mode", style="Bar.TLabel").pack(side="left", padx=(22, 6))
        self.tm_buttons = {}
        for key, label, color in (("general", "General", BLUE), ("battery", "Battery test", GREEN)):
            b = NeonButton(top, label, lambda k=key: self.set_test_mode(k), color=color, font=(UI, 9), pady=2,
                           width=12)
            b.pack(side="left", padx=(0, 4))
            self.tm_buttons[key] = b

        # ---- status bar (packed before the body so it stays visible)
        sbar = tk.Frame(root, bg=PANEL2, height=30)
        sbar.pack(side="bottom", fill="x")
        self.dot = tk.Canvas(sbar, width=12, height=12, bg=PANEL2, highlightthickness=0)
        self.dot.pack(side="left", padx=(12, 6))
        tk.Label(sbar, textvariable=self.status_var, bg=PANEL2, fg=DIM, font=(UI, 9)).pack(side="left")
        self.lcd_timer = tk.Label(sbar, text="00:00:00", bg=LCD_BG, fg=blend(LCD_FG, LCD_BG, 0.6),
                                  font=(LCD, 13, "bold"), padx=8)
        self.lcd_timer.pack(side="right", padx=(6, 12), pady=3)
        tk.Label(sbar, text="LOG", bg=PANEL2, fg=FAINT, font=(UI, 8, "bold")).pack(side="right")
        pyver = "%d.%d.%d" % sys.version_info[:3]
        ver = tk.Label(sbar, text="App v%s  |  Python %s" % (APP_VERSION, pyver), bg=PANEL2, fg=FAINT,
                       font=(UI, 8), cursor="hand2")
        ver.pack(side="right", padx=(0, 14))
        ver.bind("<Button-1>", lambda e: messagebox.showinfo(
            "Versions", "%s  v%s\n\nPython %s\n%s\n\npyserial %s"
            % (APP_TITLE, APP_VERSION, pyver, sys.executable,
               getattr(serial, "__version__", "not installed") if serial else "not installed")))
        self.rate_label = tk.Label(sbar, text="", bg=PANEL2, fg=DIM, font=(UI, 9))
        self.rate_label.pack(side="right", padx=14)

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        left = tk.Frame(body, bg=BG, width=372)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))

        # ---- reading
        self.panel = ReadingPanel(left)
        self.panel.pack(fill="x")

        # ---- modes
        o, mf = section(left, "Mode")
        o.pack(fill="x", pady=(10, 0))
        self.mode_buttons = {}
        for i, (cmd, name, unit, color) in enumerate(MODES):
            b = NeonButton(mf, name, lambda c=cmd: self.on_mode_button(c), color=color)
            b.grid(row=i // 2, column=i % 2, padx=3, pady=3, sticky="ew")
            self.mode_buttons[cmd] = b
        mf.columnconfigure(0, weight=1)
        mf.columnconfigure(1, weight=1)

        # ---- measurement
        o, sf = section(left, "Measurement")
        o.pack(fill="x", pady=(10, 0))
        ttk.Label(sf, text="Speed").grid(row=0, column=0, sticky="w")
        srow = ttk.Frame(sf)
        srow.grid(row=0, column=1, columnspan=2, sticky="w")
        self.speed_buttons = []
        for code, label in SPEEDS:
            rb = ttk.Radiobutton(srow, text=label, value=code, variable=self.speed_var, command=self.on_speed)
            rb.pack(side="left", padx=(0, 10))
            self.speed_buttons.append(rb)
        self.speed_note = ttk.Label(srow, text="", style="Dim.TLabel")
        self.speed_note.pack(side="left")
        ttk.Label(sf, text="Range").grid(row=1, column=0, sticky="w", pady=(5, 0))
        self.range_box = ttk.Combobox(sf, textvariable=self.range_var, state="readonly", width=10)
        self.range_box.grid(row=1, column=1, sticky="w", pady=(5, 0))
        self.range_box.bind("<<ComboboxSelected>>", lambda e: self.on_range())
        self.range_note = ttk.Label(sf, text="", style="Dim.TLabel")
        self.range_note.grid(row=1, column=2, sticky="w", padx=6, pady=(5, 0))
        ttk.Label(sf, text="Read every").grid(row=2, column=0, sticky="w", pady=(5, 0))
        pb = ttk.Combobox(sf, textvariable=self.poll_var, values=POLL_CHOICES, width=10)
        pb.grid(row=2, column=1, sticky="w", pady=(5, 0))
        pb.bind("<<ComboboxSelected>>", lambda e: self.on_poll())
        pb.bind("<Return>", lambda e: self.on_poll())
        pb.bind("<FocusOut>", lambda e: self.on_poll())
        ttk.Label(sf, text="seconds", style="Dim.TLabel").grid(row=2, column=2, sticky="w", padx=6, pady=(5, 0))
        sf.columnconfigure(2, weight=1)

        # ---- logging
        o, lf = section(left, "Logging to CSV")
        o.pack(fill="both", expand=True, pady=(10, 0))
        ttk.Label(lf, text="Name").grid(row=0, column=0, sticky="w")
        ne = ttk.Entry(lf, textvariable=self.log_name_var, width=20)
        ne.grid(row=0, column=1, sticky="ew", padx=5)
        ne.bind("<KeyRelease>", lambda e: self.update_preview())
        ttk.Button(lf, text="Naming...", command=lambda: NamingDialog(self)).grid(row=0, column=2)
        tk.Label(lf, textvariable=self.preview_var, bg=PANEL, fg=CYAN, font=(UI, 9)).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))
        ttk.Label(lf, text="Save every").grid(row=2, column=0, sticky="w", pady=(5, 0))
        ttk.Combobox(lf, textvariable=self.log_every_var, values=LOG_CHOICES, width=13).grid(
            row=2, column=1, sticky="w", padx=5, pady=(5, 0))
        ttk.Label(lf, text="s  (min/max/avg)", style="Dim.TLabel").grid(row=2, column=2, sticky="w", pady=(5, 0))
        ttk.Label(lf, text="Stop after").grid(row=3, column=0, sticky="w", pady=(5, 0))
        ttk.Entry(lf, textvariable=self.stop_after_var, width=8).grid(row=3, column=1, sticky="w", padx=5, pady=(5, 0))
        ttk.Label(lf, text="hours (blank = no limit)", style="Dim.TLabel").grid(
            row=3, column=1, columnspan=2, sticky="e", pady=(5, 0))
        btns = ttk.Frame(lf)
        btns.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.log_btn = ttk.Button(btns, text="Start logging", width=14, style="Accent.TButton",
                                  command=self.toggle_logging)
        self.log_btn.pack(side="left")
        ttk.Button(btns, text="Open file", command=self.on_open_file).pack(side="left", padx=6)
        ttk.Button(btns, text="Folder", command=self.on_open_folder).pack(side="left")
        tk.Label(lf, textvariable=self.log_status_var, bg=PANEL, fg=DIM, font=(UI, 9), justify="left",
                 wraplength=330).grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))
        lf.columnconfigure(1, weight=1)

        # ---- graph toolbar
        gt = tk.Frame(right, bg=BG)
        gt.pack(fill="x", pady=(0, 6))
        ttk.Label(gt, text="Show", style="Bar.TLabel").pack(side="left")
        self.window_box = ttk.Combobox(gt, textvariable=self.window_var, state="readonly", width=9,
                                       values=[n for n, _ in WINDOW_CHOICES])
        self.window_box.pack(side="left", padx=6)
        self.window_box.bind("<<ComboboxSelected>>", lambda e: self.on_window())
        self.live_btn = NeonButton(gt, "LIVE", self.on_live, color=GREEN, font=(UI, 9, "bold"), pady=1, width=12)
        self.live_btn.pack(side="left", padx=6)
        ttk.Button(gt, text="Clear graph", command=self.on_clear_graph).pack(side="left", padx=6)
        ttk.Label(gt, text="Drag: move   Wheel: zoom   Double-click: live",
                  style="Bar.TLabel").pack(side="right")

        # ---- bottom row: battery + tiles
        bottom = tk.Frame(right, bg=BG)
        bottom.pack(side="bottom", fill="x", pady=(10, 0))
        bat = self.bat_frame = tk.Frame(bottom, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        bat.pack(side="left", fill="y")
        self.battery_panel = BatteryPanel(bat)
        self.battery_panel.pack(fill="both", expand=True)
        bb = ttk.Frame(bat, padding=(8, 0, 8, 8))
        bb.pack(fill="x")
        ttk.Button(bb, text="Battery settings...", command=lambda: BatteryDialog(self)).pack(side="left")
        ttk.Button(bb, text="Reset count", command=self.on_reset_battery).pack(side="left", padx=6)
        tiles = self.tiles_frame = tk.Frame(bottom, bg=BG)
        tiles.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.tiles = {}
        self.tile_order = []
        for key, title, color in (("min", "Minimum", CYAN), ("max", "Maximum / peak", ORANGE),
                                  ("avg", "Average", GREEN), ("n", "Readings", MAGENTA)):
            self.tiles[key] = Tile(tiles, title, color)
            self.tile_order.append(key)
        self.reset_stats_btn = ttk.Button(tiles, text="Reset stats", command=self.on_reset_stats)

        self.graph = Graph(right, on_view_change=self.on_graph_view_changed)
        self.graph.pack(fill="both", expand=True)
        for n, secs in WINDOW_CHOICES:
            if n == self.window_var.get():
                self.graph.span = secs

    # ================================================================ settings
    def load_settings(self):
        try:
            with open(os.path.join(self.script_dir, SETTINGS_FILE)) as f:
                data = json.load(f)
        except Exception:
            return
        for k in NAMING_DEFAULTS:
            if k in data:
                self.naming[k] = data[k]
        for key, var in (("name", self.log_name_var), ("port", self.port_var), ("baud", self.baud_var),
                         ("log_every", self.log_every_var), ("stop_after", self.stop_after_var),
                         ("speed", self.speed_var), ("poll", self.poll_var), ("window", self.window_var)):
            if key in data:
                var.set(data[key])
        if isinstance(data.get("battery"), dict):
            for k in BATTERY_DEFAULTS:
                if k in data["battery"]:
                    self.battery_cfg[k] = data["battery"][k]
        if isinstance(data.get("battery_profiles"), dict):
            self.battery_profiles = data["battery_profiles"]
        self.battery_profile = data.get("battery_profile", "")
        if data.get("test_mode") in ("general", "battery"):
            self.test_mode = data["test_mode"]

    def save_settings(self):
        data = dict(self.naming)
        data.update({"name": self.log_name_var.get(), "port": self.port_var.get(), "baud": self.baud_var.get(),
                     "log_every": self.log_every_var.get(), "stop_after": self.stop_after_var.get(),
                     "speed": self.speed_var.get(), "poll": self.poll_var.get(), "window": self.window_var.get(),
                     "battery": self.battery_cfg, "battery_profiles": self.battery_profiles,
                     "battery_profile": self.battery_profile, "test_mode": self.test_mode})
        try:
            with open(os.path.join(self.script_dir, SETTINGS_FILE), "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    # ================================================================ connection
    def refresh_ports(self):
        ports = []
        if list_ports is not None:
            try:
                ports = sorted(p.device for p in list_ports.comports())
            except Exception:
                ports = []
        self.port_box["values"] = ports
        current = self.port_var.get()
        if current and (current in ports or not ports):
            return
        if DEFAULT_PORT in ports or not ports:
            self.port_var.set(DEFAULT_PORT)
        else:
            self.port_var.set(ports[0])

    def toggle_connect(self):
        if self.worker is not None:
            self.worker.stop_event.set()
            self.connect_btn.config(state="disabled")
            self.status_var.set("Disconnecting...")
            return
        if serial is None:
            messagebox.showerror("pyserial missing", "Run: py -m pip install pyserial")
            return
        port = self.port_var.get().strip()
        if not port:
            messagebox.showerror("No port", "Pick the COM port of your USB-RS232 adapter.")
            return
        if self.viewing_file:
            self.viewing_file = None
            self.graph.clear()
            self.battery.reset()
            self.reset_stats()
            self.show_mode()
        self.worker = MeterWorker(port, int(self.baud_var.get()), self.mode, self.speed_var.get(),
                                  self.range_idx, self.get_poll(), self.out_q)
        self.worker.start()
        self.connect_btn.config(text="Disconnect", style="Stop.TButton")
        self.status_var.set("Connecting to %s at %s baud..." % (port, self.baud_var.get()))
        self.save_settings()

    def get_poll(self):
        s = self.poll_var.get().strip()
        if s.lower().startswith("fast"):
            return 0.0
        try:
            return max(0.0, float(s))
        except ValueError:
            self.poll_var.set("0.5")
            return 0.5

    # ================================================================ controls
    def on_mode_button(self, mode, force=False):
        if mode == self.mode:
            return True
        if self.test_mode == "battery" and not force:
            return False
        if (mode in CURRENT_MODES) != (self.mode in CURRENT_MODES):
            jack = "an amps jack (mA up to 200 mA, 10 A above that)" if mode in CURRENT_MODES \
                else u"the V / " + OHM + u" input jack"
            if not messagebox.askokcancel(
                    "Move the red test lead",
                    u"Switching to %s.\n\nMove the red test lead to %s.\n\n"
                    u"The meter can't move the lead for you. A lead left in an amps jack "
                    u"shorts whatever it touches and can blow the fuse." % (MODE_NAMES[mode], jack)):
                return False
        if self.bucket is not None:
            self.flush_bucket()
        self.mode = mode
        self.range_idx = None
        if self.worker is not None:
            self.worker.cmd_q.put(("mode", mode))
        self.battery.gap()
        self.reset_stats()
        self.graph.clear()
        self.show_mode()
        return True

    def set_test_mode(self, key):
        if key == self.test_mode:
            return
        if self.log_file is not None:
            messagebox.showinfo("Logging in progress", "Stop logging before switching testing mode.")
            return
        if key == "battery" and self.mode != "ADC":
            if self.viewing_file:
                messagebox.showinfo("Not a current log", "Battery test needs a DC Amps log. "
                                                         "This file is %s." % MODE_NAMES[self.mode])
                return
            if not self.on_mode_button("ADC", force=True):
                return
        self.test_mode = key
        self.apply_test_mode()
        self.save_settings()

    def apply_test_mode(self):
        battery = self.test_mode == "battery"
        for k, b in self.tm_buttons.items():
            b.set_active(k == self.test_mode)
        for cmd, b in self.mode_buttons.items():
            b.set_enabled(not battery or cmd == "ADC")
        self.show_mode()
        # bottom row: battery panel + 2x2 tiles, or 4 tiles in a row
        for t in self.tiles.values():
            t.grid_forget()
        self.reset_stats_btn.grid_forget()
        for i in range(4):
            self.tiles_frame.columnconfigure(i, weight=0)
            self.tiles_frame.rowconfigure(i, weight=0)
        if battery:
            self.bat_frame.pack(side="left", fill="y", before=self.tiles_frame)
            for i, key in enumerate(self.tile_order):
                self.tiles[key].grid(row=i // 2, column=i % 2, sticky="nsew",
                                     padx=(0 if i % 2 == 0 else 5, 0), pady=(0 if i < 2 else 5, 0))
            for i in range(2):
                self.tiles_frame.columnconfigure(i, weight=1)
                self.tiles_frame.rowconfigure(i, weight=1)
            self.reset_stats_btn.grid(row=2, column=1, sticky="e", pady=(6, 0))
            self.tiles_frame.pack_configure(padx=(10, 0))
        else:
            self.bat_frame.pack_forget()
            for i, key in enumerate(self.tile_order):
                self.tiles[key].grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 5, 0))
                self.tiles_frame.columnconfigure(i, weight=1)
            self.reset_stats_btn.grid(row=1, column=3, sticky="e", pady=(6, 0))
            self.tiles_frame.pack_configure(padx=(0, 0))
        if self.log_file is None:
            self.log_btn.config(text="Start battery test" if battery else "Start logging")
        self.refresh_battery()

    def show_mode(self):
        mode = self.mode
        color = MODE_COLORS[mode]
        for cmd, b in self.mode_buttons.items():
            b.set_active(cmd == mode, MODE_COLORS[cmd])
        fixed = mode in FIXED_RATE_MODES
        for rb in self.speed_buttons:
            rb.config(state="disabled" if fixed else "normal")
        self.speed_note.config(text="fixed in this mode" if fixed else "")
        if mode in RANGES:
            self.range_box.config(values=["Auto"] + [range_text(r, MODE_UNITS[mode]) for r in RANGES[mode]],
                                  state="readonly")
            self.range_note.config(text="lock it for battery tests" if mode == "ADC" else "")
        else:
            self.range_box.config(values=["Auto"], state="disabled")
            self.range_note.config(text="auto only in this mode")
        self.range_var.set("Auto" if self.range_idx is None else
                           range_text(RANGES[mode][self.range_idx - 1], MODE_UNITS[mode]))
        self.graph.set_mode(MODE_UNITS[mode], color, MODE_NAMES[mode])
        self.panel.set(mode=mode, color=color, text="----", over=False, beep=False, sub="", time="",
                       frac=None, scale="", right=self.range_header())
        self.panel_dirty = True
        self.update_stats()
        self.refresh_battery()

    def range_header(self):
        if self.mode in FIXED_RATE_MODES:
            return ""
        if self.range_idx is None:
            return "AUTO"
        return u"LOCK " + range_text(RANGES[self.mode][self.range_idx - 1], MODE_UNITS[self.mode])

    def on_range(self):
        label = self.range_var.get()
        idx = None
        if self.mode in RANGES and label != "Auto":
            labels = [range_text(r, MODE_UNITS[self.mode]) for r in RANGES[self.mode]]
            if label in labels:
                idx = labels.index(label) + 1
        self.range_idx = idx
        if self.worker is not None:
            self.worker.cmd_q.put(("range", idx))
        self.panel.set(right=self.range_header())
        self.panel_dirty = True

    def on_speed(self):
        if self.worker is not None:
            self.worker.cmd_q.put(("rate", self.speed_var.get()))

    def on_poll(self):
        v = self.get_poll()
        if self.worker is not None:
            self.worker.interval = v

    def on_window(self):
        for n, secs in WINDOW_CHOICES:
            if n == self.window_var.get():
                self.graph.set_span(secs)
        self.update_live_button()

    def on_graph_view_changed(self):
        g = self.graph
        span = g.span
        match = [n for n, secs in WINDOW_CHOICES if secs and abs(secs - span) < 0.5]
        if match:
            self.window_var.set(match[0])
        elif span:
            self.window_var.set(fmt_duration(span) if span >= 60 else "%.0f s" % span)
        self.update_live_button()

    def on_live(self):
        if self.viewing_file:
            self.window_var.set("All")
            self.graph.set_span(0)
        self.graph.go_live()

    def update_live_button(self):
        live = self.graph.follow or self.graph.span == 0
        if self.viewing_file:
            self.live_btn.set_active(True, CYAN)
            self.live_btn.set_text("FILE  -  show all" if not live else "FILE")
        elif live:
            self.live_btn.set_active(True, GREEN)
            self.live_btn.set_text(u"\u25cf LIVE")
        else:
            self.live_btn.set_active(True, ORANGE)
            self.live_btn.set_text(u"\u25b6 GO LIVE")

    def on_clear_graph(self):
        self.graph.clear()
        self.graph.redraw()

    # ================================================================ stats
    def reset_stats(self):
        self.st_n = 0
        self.st_sum = 0.0
        self.st_min = None
        self.st_max = None

    def on_reset_stats(self):
        self.reset_stats()
        self.update_stats()

    def update_stats(self):
        unit = MODE_UNITS[self.mode]

        def when(item):
            return datetime.datetime.fromtimestamp(item[1]).strftime("at %H:%M:%S  %a") if item else ""
        self.tiles["min"].set(si_format(self.st_min[0] if self.st_min else None, unit), when(self.st_min))
        self.tiles["max"].set(si_format(self.st_max[0] if self.st_max else None, unit), when(self.st_max))
        avg = self.st_sum / self.st_n if self.st_n else None
        self.tiles["avg"].set(si_format(avg, unit), "of all readings in this mode")
        self.tiles["n"].set("{:,}".format(self.st_n), ("%.1f readings / second" % self.rate) if self.connected else "")

    # ================================================================ battery
    def on_reset_battery(self):
        if self.battery.used_mah > 0 and not messagebox.askyesno(
                "Reset battery count", "Set charge used back to zero and start a new battery count?"):
            return
        self.battery.reset()
        self.battery_msg = None
        self.refresh_battery()

    def refresh_battery(self):
        b = self.battery
        cfg = self.battery_cfg
        active = self.mode == "ADC"
        pct = b.percent()
        avg = b.avg_ma()
        rec = b.recent_ma()
        v = cfg["voltage"]
        left = b.remaining_mah()
        charging = active and b.charging()

        def mah_wh(q):
            return "%8.1f mAh   %6.3f Wh" % (q, q * v / 1000.0)
        rows = [("Used", mah_wh(b.out_mah), None)]
        if b.in_mah >= 0.05 or charging:
            rows.append(("Charged", mah_wh(b.in_mah), BLUE))
        rows.append(("Left", mah_wh(left), None))
        rows.append(("Avg current", "%s   recent %s" % (si_format(avg / 1000.0, "A") if avg else "--",
                                                        si_format(rec / 1000.0, "A") if rec else "--"), None))
        if charging:
            rate = rec if (rec is not None and rec < 0) else (b.last_d * 1000.0 if b.last_d else None)
            hf = b.hours_to_full(rate)
            rows.append(("Time to full", fmt_hours(hf) if hf is not None else "--", BLUE))
            if hf is not None and b.now_wall:
                full = datetime.datetime.fromtimestamp(b.now_wall + hf * 3600)
                rows.append(("Full at", full.strftime("%a %b %d  %H:%M") + "  (est.)", BLUE))
            else:
                rows.append(("Full at", "--", None))
        elif b.stopped:
            rows.append(("Time left", "device is off", MAGENTA))
            rows.append(("Turned off", datetime.datetime.fromtimestamp(b.stopped[0]).strftime("%a %b %d  %H:%M:%S"),
                         MAGENTA))
        else:
            hl_avg = b.hours_left(avg)
            hl_rec = b.hours_left(rec)
            rows.append(("Time left", "%s   recent %s" % (fmt_hours(hl_avg), fmt_hours(hl_rec)), None))
            hl = hl_rec if hl_rec is not None else hl_avg
            if hl is not None and b.now_wall:
                end = datetime.datetime.fromtimestamp(b.now_wall + hl * 3600)
                rows.append(("Empty at", end.strftime("%a %b %d  %H:%M") + "  (est.)", CYAN))
            else:
                rows.append(("Empty at", "--", None))
        rows = rows[:6]
        title = ("CHARGING   " if charging else "") + "%g mAh  %g V" % (cfg["capacity_mah"], v)
        msg = self.battery_msg
        if msg is None:
            if not active:
                msg = ("Switch to DC Amps to count battery use.", FAINT)
            elif b.start_wall is None:
                msg = ("Counts charge used while connected in DC Amps.", FAINT)
            elif b.unmeasured_s > 0:
                msg = ("%s not measured (disconnected or no readings)." % fmt_duration(b.unmeasured_s), ORANGE)
        if charging:
            note = "charging"
        else:
            note = ("remaining  -  " + self.battery_profile)[:34] if self.battery_profile else "remaining"
        self.battery_panel.info = {"pct": pct, "active": active or b.start_wall is not None, "rows": rows,
                                   "title": title, "msg": msg, "charging": charging, "pct_note": note}
        self.battery_panel.redraw()

    def on_battery_event(self, event, wall):
        if event == "stopped":
            w0, used, runtime = self.battery.stopped
            stamp = datetime.datetime.fromtimestamp(w0).strftime("%a %H:%M:%S")
            self.graph.add_marker(w0, "DEVICE OFF", MAGENTA)
            self.battery_msg = (u"Device off after %s  |  %.1f mAh  |  %.3f Wh delivered"
                                % (fmt_duration(runtime), used, used * self.battery_cfg["voltage"] / 1000.0),
                                MAGENTA)
            self.status_var.set("Device turned off at %s" % stamp)
            if self.battery_cfg.get("shutoff_stop_log") and self.log_file is not None:
                self.stop_logging("Device turned off. ")
            self.root.bell()
        elif event == "low":
            self.status_var.set("Battery low: %.1f%% left" % (self.battery.percent() or 0))
            self.graph.add_marker(wall, "LOW %g%%" % self.battery_cfg["warn_pct"], YELLOW)
            self.root.bell()

    # ================================================================ naming / logging
    def log_folder(self):
        folder = self.naming.get("folder") or self.script_dir
        return folder if os.path.isdir(folder) else self.script_dir

    def make_log_name(self, naming=None, name=None, when=None):
        naming = naming or self.naming
        return build_log_name(naming["pattern"], self.log_name_var.get() if name is None else name,
                              naming["date_fmt"], naming["time_fmt"], self.mode, when or datetime.datetime.now())

    def unique_path(self, filename):
        path = os.path.join(self.log_folder(), filename)
        base, ext = os.path.splitext(path)
        n = 2
        while os.path.exists(path):
            path = "%s_%d%s" % (base, n, ext)
            n += 1
        return path

    def update_preview(self):
        if self.log_file is None:
            self.preview_var.set("File: " + self.make_log_name())

    def toggle_logging(self):
        if self.log_file is not None:
            self.stop_logging()
        else:
            self.start_logging()

    def parse_log_every(self):
        s = self.log_every_var.get().strip()
        if not s or s.lower().startswith("every"):
            return 0.0
        try:
            v = float(s)
        except ValueError:
            raise ValueError("'Save every' must be a number of seconds, or 'Every reading'.")
        if v <= 0:
            return 0.0
        return v

    def parse_stop_after(self):
        s = self.stop_after_var.get().strip()
        if not s:
            return None
        try:
            v = float(s)
        except ValueError:
            raise ValueError("'Stop after' must be a number of hours, or left blank.")
        return v if v > 0 else None

    def start_logging(self):
        try:
            self.log_every = self.parse_log_every()
            self.stop_after = self.parse_stop_after()
        except ValueError as e:
            messagebox.showerror("Check the logging settings", str(e))
            return
        self.log_battery = self.test_mode == "battery"
        if self.log_battery and self.battery.used_mah > 0.0005:
            if messagebox.askyesno("New battery test?",
                                   "The battery count already shows %.2f mAh used.\n\n"
                                   "Start a new test from zero?  (No = keep counting from where it is)"
                                   % self.battery.used_mah):
                self.battery.reset()
                self.battery_msg = None
        path = self.unique_path(self.make_log_name())
        try:
            self.log_file = open_csv(path)
        except (IOError, OSError) as e:
            messagebox.showerror("Can't open file", str(e))
            return
        self.current_log_path = path
        self.save_settings()
        self.preview_var.set("File: " + os.path.basename(path))
        self.log_writer = csv.writer(self.log_file)
        extra = ["mah_used", "battery_pct"] if self.log_battery else []
        if self.log_every:
            self.log_writer.writerow(["timestamp", "elapsed_s", "mode", "unit", "avg", "min", "max",
                                      "samples", "overloads"] + extra)
        else:
            self.log_writer.writerow(["timestamp", "elapsed_s", "mode", "unit", "value"] + extra)
        self.log_rows = 0
        self.log_wall0 = time.time()
        self.bucket = None
        self.log_btn.config(text="Stop battery test" if self.log_battery else "Stop logging", style="Stop.TButton")
        self.update_log_status()

    def battery_cols(self, mode):
        if not getattr(self, "log_battery", False):
            return []
        if mode != "ADC" or self.battery.start_wall is None:
            return ["", ""]
        p = self.battery.percent()
        return ["%.4f" % self.battery.used_mah, "" if p is None else "%.2f" % p]

    def log_reading(self, wall, value, mode, over):
        if self.log_file is None or wall < self.log_wall0:
            return
        if not self.log_every:
            stamp = datetime.datetime.fromtimestamp(wall).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            self.write_row([stamp, "%.3f" % (wall - self.log_wall0), mode, MODE_UNITS[mode],
                            "OL" if over else "%.7g" % value] + self.battery_cols(mode))
            return
        b = self.bucket
        if b is not None and (mode != b["mode"] or wall >= b["end"]):
            self.flush_bucket()
            b = None
        if b is None:
            start = math.floor(wall / self.log_every) * self.log_every
            b = self.bucket = {"start": start, "end": start + self.log_every, "mode": mode,
                               "n": 0, "sum": 0.0, "lo": None, "hi": None, "ol": 0}
        if over:
            b["ol"] += 1
        else:
            b["n"] += 1
            b["sum"] += value
            b["lo"] = value if b["lo"] is None else min(b["lo"], value)
            b["hi"] = value if b["hi"] is None else max(b["hi"], value)

    def flush_bucket(self):
        b = self.bucket
        self.bucket = None
        if b is None or self.log_file is None:
            return
        stamp = datetime.datetime.fromtimestamp(b["start"]).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        if b["n"]:
            avg, lo, hi = "%.7g" % (b["sum"] / b["n"]), "%.7g" % b["lo"], "%.7g" % b["hi"]
        else:
            avg = lo = hi = "OL"
        self.write_row([stamp, "%.3f" % max(0.0, b["start"] - self.log_wall0), b["mode"],
                        MODE_UNITS[b["mode"]], avg, lo, hi, b["n"], b["ol"]] + self.battery_cols(b["mode"]))

    def write_row(self, row):
        try:
            self.log_writer.writerow(row)
            self.log_rows += 1
        except (IOError, OSError) as e:
            self.stop_logging()
            messagebox.showerror("Logging stopped", "Could not write to the log file:\n%s" % e)

    def check_stop_after(self):
        if self.log_file is not None and self.stop_after:
            if time.time() - self.log_wall0 >= self.stop_after * 3600:
                self.stop_logging("Finished after %g hours. " % self.stop_after)

    def stop_logging(self, prefix=""):
        if self.log_file is None:
            return
        self.flush_bucket()
        path = self.current_log_path
        try:
            self.log_file.close()
        except Exception:
            pass
        self.log_file = None
        self.log_writer = None
        self.log_btn.config(text="Start battery test" if self.test_mode == "battery" else "Start logging",
                            style="Accent.TButton")
        self.log_status_var.set(prefix + "Saved {:,} rows to {}".format(self.log_rows, os.path.basename(path)))
        self.last_log_path = path
        self.current_log_path = None
        self.update_preview()

    def update_log_status(self):
        if self.log_file is None:
            self.lcd_timer.config(fg=blend(LCD_FG, LCD_BG, 0.6))
            return
        try:
            self.log_file.flush()
            size = self.log_file.tell()
        except Exception:
            size = 0
        el = time.time() - self.log_wall0
        text = "Logging: {:,} rows  |  {}".format(self.log_rows, fmt_size(size))
        if self.stop_after:
            text += "  |  stops in " + fmt_duration(self.stop_after * 3600 - el)
        if not self.connected:
            text += "\n(not connected - no readings coming in)"
        self.log_status_var.set(text)
        self.lcd_timer.config(text=fmt_duration(el), fg=LCD_FG)

    def on_open_file(self):
        path = self.current_log_path or self.last_log_path
        if path and os.path.exists(path):
            open_with_default_app(path)
        else:
            messagebox.showinfo("No file yet", "Start logging first.")

    def on_open_folder(self):
        open_with_default_app(self.log_folder())

    # ================================================================ open an old log
    def on_open_log(self):
        if self.worker is not None:
            messagebox.showinfo("Disconnect first", "Disconnect from the meter before opening a log file.")
            return
        path = filedialog.askopenfilename(title="Open a log file", initialdir=self.log_folder(),
                                          filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        self.status_var.set("Loading %s..." % os.path.basename(path))
        self.root.update_idletasks()
        try:
            self.load_log(path)
        except Exception as e:
            messagebox.showerror("Can't read that file", "%s\n\n%s" % (path, e))
            self.status_var.set("Not connected")

    def load_log(self, path):
        with open_csv_read(path) as f:
            reader = csv.reader(f)
            header = [h.strip().lower() for h in next(reader)]
            col = dict((h, i) for i, h in enumerate(header))
            if "timestamp" not in col or not ("value" in col or "avg" in col):
                raise ValueError("This doesn't look like a log made by this app.")
            summary = "avg" in col
            mode = None
            g = self.graph
            g.clear()
            self.battery.reset()
            self.battery_msg = None
            self.reset_stats()
            rows = 0
            for r in reader:
                if not r or len(r) <= col["timestamp"]:
                    continue
                m = r[col["mode"]] if "mode" in col else "ADC"
                if mode is None:
                    mode = m if m in MODE_NAMES else "ADC"
                if m != mode:
                    continue
                try:
                    wall = parse_stamp(r[col["timestamp"]])
                except (ValueError, IndexError):
                    continue
                if summary:
                    try:
                        lo, hi, avg = float(r[col["min"]]), float(r[col["max"]]), float(r[col["avg"]])
                    except (ValueError, IndexError, KeyError):
                        self.battery.gap()
                        continue
                    n = int(r[col["samples"]]) if "samples" in col and r[col["samples"]].isdigit() else 1
                    g.add(wall, lo)
                    g.add(wall + 0.0005, hi)
                    self._add_stat(lo, wall)
                    self._add_stat(hi, wall)
                    self.st_sum += avg * n - (lo + hi)
                    self.st_n += n - 2
                    val = avg
                else:
                    try:
                        val = float(r[col["value"]])
                    except (ValueError, IndexError):
                        self.battery.gap()
                        continue
                    g.add(wall, val)
                    self._add_stat(val, wall)
                if mode == "ADC":
                    self.battery.add(wall, val)
                rows += 1
        if mode is None:
            raise ValueError("No readings found in the file.")
        g.pairs = summary
        self.viewing_file = path
        self.mode = mode
        self.range_idx = None
        g.span = 0
        g.follow = True
        self.window_var.set("All")
        self.show_mode()
        g.set_mode(MODE_UNITS[mode], MODE_COLORS[mode], "File: " + os.path.basename(path))
        self.panel.set(text=si_format(g.values[-1], MODE_UNITS[mode]) if len(g.values) else "----",
                       sub="FROM FILE", time=datetime.datetime.fromtimestamp(g.wall0 + g.times[-1]).strftime(
                           "%a %H:%M:%S") if len(g.times) else "")
        self.panel_dirty = True
        g.redraw()
        self.update_live_button()
        self.status_var.set("Viewing %s  -  {:,} rows  -  %s".format(rows) %
                            (os.path.basename(path), fmt_duration(g.times[-1] - g.times[0]) if len(g.times) else ""))

    def _add_stat(self, v, wall):
        self.st_n += 1
        self.st_sum += v
        if self.st_min is None or v < self.st_min[0]:
            self.st_min = (v, wall)
        if self.st_max is None or v > self.st_max[0]:
            self.st_max = (v, wall)

    # ================================================================ readings
    def poll_queue(self):
        try:
            for _ in range(5000):
                self.handle(self.out_q.get_nowait())
        except queue.Empty:
            pass
        if self.panel_dirty:
            self.panel_dirty = False
            self.panel.redraw()
        self.root.after(100, self.poll_queue)

    def handle(self, msg):
        kind = msg[0]
        if kind == "reading":
            self.on_reading(msg[1], msg[2], msg[3])
        elif kind == "connected":
            self.connected = True
            self.idn = msg[1]
            self.rate_n = 0
            self.rate_t = clock()
            if len(self.graph.times):
                self.graph.add_marker(time.time(), "RECONNECTED", BLUE)
            self.status_var.set("Connected  -  %s  -  %s @ %s baud" % (msg[1] or "meter", self.port_var.get(),
                                                                         self.baud_var.get()))
        elif kind == "warn":
            self.status_var.set(msg[1])
        elif kind == "error":
            self.status_var.set("Error: " + msg[1].split("\n")[0])
            messagebox.showerror("Meter", msg[1])
        elif kind == "disconnected":
            was = self.connected
            self.connected = False
            self.worker = None
            self.battery.gap()
            if was and len(self.graph.times):
                self.graph.add_marker(time.time(), "DISCONNECTED", RED)
            self.connect_btn.config(text="Connect", state="normal", style="Accent.TButton")
            if not self.status_var.get().startswith("Error"):
                self.status_var.set("Not connected")
            self.panel.set(text="----", over=False, beep=False, sub="", frac=None)
            self.panel_dirty = True

    def full_scale(self, value):
        table = BAR_RANGES.get(self.mode)
        if not table:
            return None
        if self.range_idx and self.mode in RANGES:
            return RANGES[self.mode][self.range_idx - 1]
        for r in table:
            if abs(value) <= r:
                return r
        return table[-1]

    def on_reading(self, wall, value, mode):
        if mode != self.mode:
            return                      # reading from before a mode switch
        self.rate_n += 1
        unit = MODE_UNITS[mode]
        over = abs(value) >= OVERLOAD
        stamp = datetime.datetime.fromtimestamp(wall).strftime("%H:%M:%S")
        if mode == "CONT":
            beep = (not over) and value < CONT_THRESHOLD
            self.panel.set(text="OPEN" if over else si_format(value, unit), over=False, beep=beep,
                           sub="CONNECTED  (under 20 %s)" % OHM if beep else "OPEN", time=stamp, frac=None)
        else:
            fs = None if over else self.full_scale(value)
            sub = ""
            if over:
                sub = "OVER RANGE - pick a higher range" if self.range_idx else "OVERLOAD"
            self.panel.set(text=si_format(value, unit), over=over, beep=False, sub=sub, time=stamp,
                           frac=(abs(value) / fs) if fs else None, scale=range_text(fs, unit) if fs else "")
        self.panel_dirty = True
        if over:
            if self.range_idx and time.time() - self.last_over_warn > 5:
                self.last_over_warn = time.time()
                self.status_var.set("Reading is over the locked %s range - pick a higher range."
                                    % range_text(RANGES[mode][self.range_idx - 1], unit))
        else:
            self._add_stat(value, wall)
            self.graph.add(wall, value)
        if mode == "ADC" and self.test_mode == "battery":
            if over:
                self.battery.gap()
            else:
                ev = self.battery.add(wall, value)
                if ev:
                    self.on_battery_event(ev, wall)
        self.log_reading(wall, value, mode, over)
        self.check_stop_after()

    def tick(self):
        now = clock()
        if now - self.rate_t >= 1.0:
            self.rate = self.rate_n / (now - self.rate_t)
            self.rate_n = 0
            self.rate_t = now
            self.rate_label.config(text=("%.1f readings/s" % self.rate) if self.connected else "")
        self.dot.delete("all")
        self.dot.create_oval(2, 2, 11, 11, outline="",
                             fill=GREEN if self.connected else (CYAN if self.viewing_file else FAINT))
        self.update_preview()
        self.update_stats()
        self.update_log_status()
        self.refresh_battery()
        if self.graph.dirty:
            self.graph.redraw()
        self.update_live_button()
        self.root.after(500, self.tick)

    def on_close(self):
        self.save_settings()
        if self.log_file is not None:
            if not messagebox.askyesno("Logging in progress", "Stop logging and close?"):
                return
            self.stop_logging()
        if self.worker is not None:
            self.worker.stop_event.set()
            self.worker.join(4)
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
