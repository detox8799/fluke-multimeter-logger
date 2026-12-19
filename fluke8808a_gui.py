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

VISA_ERROR = ""
try:
    import pyvisa
except Exception as _e:
    pyvisa = None
    VISA_ERROR = "%s: %s" % (type(_e).__name__, _e)

clock = time.monotonic

APP_VERSION = "3.2"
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
    lid = c.create_text(x0 + 9, ym, text=left.upper(), anchor="w", fill=fg, font=(LCD, 12, "bold"))
    if not right:
        return
    # Keep the right-hand text clear of the left label: use a smaller font, then cut the start, if it won't fit
    room_left = (c.bbox(lid) or (0, 0, x0 + 9, 0))[2] + 12
    rid = None
    for size in (11, 10, 9, 8):
        if rid is not None:
            c.delete(rid)
        rid = c.create_text(x1 - 9, ym, text=right, anchor="e", fill=fg, font=(LCD, size, "bold"))
        if (c.bbox(rid) or (x1, 0, x1, 0))[0] >= room_left:
            return
    text = right
    while len(text) > 1 and (c.bbox(rid) or (x1, 0, x1, 0))[0] < room_left:
        text = text[1:]
        c.itemconfigure(rid, text=u"\u2026" + text.lstrip())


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
OVERLOAD = 1e9           # readings this large are the meter's overload / open (OL) value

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
    "max_discharge_ma": 0.0,   # battery's rated limits; 0 = don't check
    "max_charge_ma": 0.0,
}

# Ready-made battery profiles, from the battery maker's datasheet
BUILTIN_BATTERY_PROFILES = {
    "GEB623450 1300mAh Li-po": dict(
        BATTERY_DEFAULTS, capacity_mah=1300.0, voltage=3.7, usable_pct=95.0,
        max_discharge_ma=1300.0, max_charge_ma=1300.0),
    "KAYO KPL623450 1300mAh Li-po": dict(
        BATTERY_DEFAULTS, capacity_mah=1300.0, voltage=3.7, usable_pct=92.0,
        max_discharge_ma=1300.0, max_charge_ma=1300.0),
}
BUILTIN_BATTERY_NOTES = {
    "GEB623450 1300mAh Li-po": (
        "From the GEB datasheet GEB-SPE-RD-2086: 1300 mAh typical, 1230 mAh minimum at 0.2C (260 mA), "
        "so usable capacity is set to 95%. 3.7 V nominal, 4.81 Wh. Max discharge and max charge 1300 mA (1C). "
        "Cut-off 3.0 V; the built-in protection board trips at 1.8-5.0 A or 2.8 V."),
    "KAYO KPL623450 1300mAh Li-po": (
        "From the KAYO datasheet PS-0307 (edition C, 2021-01-25): 1300 mAh typical, 1200 mAh minimum at 0.2C "
        "(260 mA), so usable capacity is set to 92%. 3.7 V nominal, 4.81 Wh. Max charge and max continuous "
        "discharge 1300 mA (1C); standard charge 650 mA. Cut-off 3.0 V; the protection board trips at "
        "2.0-5.0 A or 2.8 V. Capacity is about 80% at 0 C and 50% at -20 C."),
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


# --------------------------------------------------------------------------- meter connections
class MeterError(Exception):
    """A problem with one command or reading. The connection stays up."""


ENDINGS = {"LF": b"\n", "CR": b"\r", "CRLF": b"\r\n"}


def is_visa_address(port):
    return "::" in port


class SerialTransport:
    """RS-232, USB-serial adapters and meters whose USB port shows up as a COM port."""
    kind = "serial"

    def __init__(self, port, cfg):
        parity = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}[cfg.get("parity", "N")]
        bytesize = serial.SEVENBITS if int(cfg.get("bytesize", 8)) == 7 else serial.EIGHTBITS
        stopbits = serial.STOPBITS_TWO if int(cfg.get("stopbits", 1)) == 2 else serial.STOPBITS_ONE
        flow = cfg.get("flow", "none")
        self.ser = serial.Serial(port, int(cfg.get("baud", 9600)), bytesize=bytesize, parity=parity,
                                 stopbits=stopbits, timeout=3, xonxoff=flow == "xonxoff",
                                 rtscts=flow == "rtscts", dsrdtr=flow == "dsrdtr")
        if cfg.get("dtr") is not None:
            self.ser.dtr = bool(cfg["dtr"])
        if cfg.get("rts") is not None:
            self.ser.rts = bool(cfg["rts"])
        self.ending = ENDINGS.get(cfg.get("ending", "LF"), b"\n")

    def write_line(self, text):
        self.ser.write(text.encode("ascii") + self.ending)

    def write_raw(self, data):
        self.ser.write(data)

    def reset_input(self):
        self.ser.reset_input_buffer()

    def _with_timeout(self, timeout, fn):
        old = self.ser.timeout
        if timeout is not None:
            self.ser.timeout = timeout
        try:
            return fn()
        finally:
            self.ser.timeout = old

    def read_line(self, timeout=None):
        """Text up to the next CR or LF; '' if nothing arrives in time."""
        def go():
            buf = b""
            while True:
                c = self.ser.read(1)
                if not c:
                    return buf
                if c in (b"\r", b"\n"):
                    if buf:
                        return buf
                    continue
                buf += c
        return self._with_timeout(timeout, go).decode("ascii", "ignore").strip()

    def read_until(self, marker, timeout=None):
        def go():
            buf = b""
            while True:
                c = self.ser.read(1)
                if not c:
                    return buf
                buf += c
                if buf.endswith(marker):
                    return buf
        return self._with_timeout(timeout, go)

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


class VisaTransport:
    """USB (USB-TMC), LAN and GPIB meters through PyVISA."""
    kind = "visa"

    def __init__(self, address, cfg):
        if pyvisa is None:
            raise RuntimeError("USB/LAN meters need PyVISA, which isn't available:\n%s" % VISA_ERROR)
        self.rm = open_resource_manager()
        self.inst = self.rm.open_resource(address)
        self.inst.timeout = 3000
        self.inst.read_termination = "\n"
        self.inst.write_termination = "\n"

    def write_line(self, text):
        self.inst.write(text)

    def write_raw(self, data):
        self.inst.write_raw(data)

    def reset_input(self):
        pass

    def read_line(self, timeout=None):
        old = self.inst.timeout
        if timeout is not None:
            self.inst.timeout = int(timeout * 1000)
        try:
            return self.inst.read().strip()
        except Exception:
            return ""
        finally:
            self.inst.timeout = old

    def read_until(self, marker, timeout=None):
        raise MeterError("This meter needs a serial (COM port) connection.")

    def close(self):
        for obj in (getattr(self, "inst", None), getattr(self, "rm", None)):
            try:
                obj.close()
            except Exception:
                pass


def open_resource_manager():
    """NI-VISA / Keysight VISA if installed, else the pure-Python backend."""
    try:
        return pyvisa.ResourceManager()
    except Exception:
        return pyvisa.ResourceManager("@py")


def list_visa_resources():
    if pyvisa is None:
        return []
    try:
        rm = open_resource_manager()
        found = [r for r in rm.list_resources() if not r.upper().startswith("ASRL")]
        rm.close()
        return sorted(found)
    except Exception:
        return []


# --------------------------------------------------------------------------- meter drivers
ALL_MODES = tuple(m[0] for m in MODES)
SCPI_FUNC = {"VDC": "VOLT:DC", "VAC": "VOLT:AC", "ADC": "CURR:DC", "AAC": "CURR:AC",
             "OHMS": "RES", "FREQ": "FREQ", "CONT": "CONT", "DIODE": "DIOD"}
NPLC = {"S": 10, "M": 1, "F": 0.2}
NUM_RE = re.compile(r"[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")


def parse_number(text):
    m = NUM_RE.search(text)
    if not m:
        raise MeterError("Unexpected reply: %r" % text)
    return float(m.group(0))


class MeterDriver:
    """Base class. Each meter family says what it supports and how to talk to it."""
    key = ""
    name = ""
    tested = False
    read_only = False                  # handheld meters: the app logs them but can't change their mode
    connections = ("serial",)          # "serial" and/or "visa" (USB-TMC / LAN)
    serial_defaults = {"baud": 9600, "bytesize": 8, "parity": "N", "stopbits": 1, "flow": "none",
                       "ending": "LF", "dtr": None, "rts": None}
    modes = ALL_MODES
    ranges = {}                        # mode -> full-scale value of each lockable range
    has_speed = True
    fixed_rate_modes = ("CONT", "DIODE", "FREQ")
    cont_threshold = 10.0              # ohms; default for the continuity panel
    note = ""                          # setup hint shown in the settings window

    def __init__(self, transport):
        self.t = transport
        self.mode = None
        self.speed = "M"
        self.range_idx = None

    def ranges_for(self, mode, speed):
        return self.ranges.get(mode, [])

    def connect(self):
        """Identify the meter and put it in remote mode. Returns its ID text."""
        return ""

    def set_mode(self, mode):
        self.mode = mode
        self.range_idx = None

    def set_speed(self, code):
        self.speed = code

    def set_range(self, idx):
        self.range_idx = idx

    def read(self):
        """Returns (value, mode). Overload comes back as a huge value (>= OVERLOAD)."""
        raise NotImplementedError

    def close(self):
        pass


class Fluke45Driver(MeterDriver):
    """Fluke 8808A (tested) and the Fluke 45 command set: every reply ends with a prompt."""
    key = "fluke8808a"
    name = "Fluke 8808A"
    tested = True
    ranges = {"VDC": [0.2, 2, 20, 200, 1000],
              "ADC": [200e-6, 2e-3, 20e-3, 200e-3, 2, 10],
              "OHMS": [200, 2e3, 20e3, 200e3, 2e6, 20e6, 100e6]}
    serial_defaults = dict(MeterDriver.serial_defaults, baud=19200, ending="CRLF")
    cont_threshold = 20.0
    note = ("Meter: same baud as here (9600 or 19200), 8 data bits, no parity, echo off, print-only rate 0. "
            "Null-modem cable.")

    def send(self, command):
        """'=>' OK, '?>' not understood, '!>' could not be carried out."""
        self.t.reset_input()
        self.t.write_line(command)
        raw = self.t.read_until(b">").decode("ascii", "ignore")
        if not raw.endswith(">"):
            raise MeterError("No reply to %s. Check the null-modem cable, COM port and baud rate." % command)
        if raw.endswith("?>"):
            raise MeterError("Meter did not understand %s" % command)
        if raw.endswith("!>"):
            raise MeterError("Meter could not carry out %s" % command)
        return raw[:-2].strip()

    def sync(self):
        """Throw away anything still on the line so the first reply lines up."""
        time.sleep(0.3)
        self.t.reset_input()
        self.t.write_raw(b"\r\n")
        self.t.read_until(b">", timeout=0.5)
        time.sleep(0.1)
        self.t.reset_input()

    def connect(self):
        self.sync()
        try:
            idn = self.send("*IDN?")
        except MeterError:
            idn = ""
        lines = [l.strip() for l in idn.replace("\r", "\n").split("\n") if l.strip()]
        idn = next((l for l in lines if "FLUKE" in l.upper()), lines[-1] if lines else "")
        self.send("REMS")
        self.send("FORMAT 1")
        self.send("TRIGGER 1")
        return idn

    def set_mode(self, mode):
        self.send(mode)
        MeterDriver.set_mode(self, mode)

    def set_speed(self, code):
        self.speed = code
        if self.mode in self.fixed_rate_modes:
            return
        self.send("RATE " + code)

    def set_range(self, idx):
        self.range_idx = idx
        self.send("AUTO" if idx is None else "RANGE %d" % idx)

    def read(self):
        reply = self.send("MEAS1?")
        try:
            return float(reply.split()[-1]), self.mode
        except (ValueError, IndexError):
            raise MeterError("Unexpected reply: %r" % reply)

    def close(self):
        try:
            self.send("LOCS")
        except Exception:
            pass


class Fluke45ModelDriver(Fluke45Driver):
    key = "fluke45"
    name = "Fluke 45"
    tested = False
    serial_defaults = dict(MeterDriver.serial_defaults, baud=9600, ending="CRLF")
    cont_threshold = 30.0
    note = "Meter: RS-232 interface on, same baud as here, echo off. Null-modem cable."
    _fast = {"VDC": [0.3, 3, 30, 300, 1000], "VAC": [0.3, 3, 30, 300, 750],
             "OHMS": [300, 3e3, 30e3, 300e3, 3e6, 30e6, 300e6], "ADC": [0.03, 0.1, 10], "AAC": [0.03, 0.1, 10]}
    _slow = {"VDC": [0.1, 1, 10, 100, 1000], "VAC": [0.1, 1, 10, 100, 750],
             "OHMS": [100, 1e3, 10e3, 100e3, 1e6, 10e6, 100e6], "ADC": [0.01, 0.1, 10], "AAC": [0.01, 0.1, 10]}

    def ranges_for(self, mode, speed):
        return (self._slow if speed == "S" else self._fast).get(mode, [])


class ScpiDriver(MeterDriver):
    """Standard SCPI bench meters: CONFigure to pick the function, READ? for a reading."""
    key = "scpi"
    name = "Generic SCPI meter"
    connections = ("serial", "visa")
    remote_cmd = "SYST:REM"            # needed by most SCPI meters on RS-232; errors are ignored
    err_check = True                   # ask SYST:ERR? after settings, so a refused command is reported
    read_cmd = "READ?"
    ack_lines = False                  # Owon: setting commands answer OK / nOK
    nplc_modes = ("VDC", "ADC", "OHMS")
    note = "Uses CONF:<function> and READ?. Auto range only; ranges vary by model."

    def cmd(self, text):
        self.t.reset_input()
        self.t.write_line(text)
        if self.ack_lines:
            r = self.t.read_line(0.5)
            if r.lower() == "nok":
                raise MeterError("Meter refused %s" % text)

    def query(self, text):
        self.t.reset_input()
        self.t.write_line(text)
        for _ in range(3):
            r = self.t.read_line()
            if not r:
                raise MeterError("No reply to %s. Check the cable, port or address, and the serial settings." % text)
            if r.upper() in ("OK", "NOK"):
                continue
            return r
        raise MeterError("No usable reply to %s" % text)

    def check_errors(self, what):
        if not self.err_check:
            return
        try:
            r = self.query("SYST:ERR?")
        except MeterError:
            return
        try:
            code = int(float(r.split(",")[0].strip()))
        except ValueError:
            return
        if code != 0:
            raise MeterError("%s: meter reported %s" % (what, r))

    def connect(self):
        if self.t.kind == "serial" and self.remote_cmd:
            try:
                self.cmd(self.remote_cmd)
            except MeterError:
                pass
        try:
            self.cmd("*CLS")
        except MeterError:
            pass
        idn = self.query("*IDN?")
        return idn

    def func(self, mode):
        return SCPI_FUNC[mode]

    def set_mode(self, mode):
        self.cmd("CONF:" + self.func(mode))
        MeterDriver.set_mode(self, mode)
        self.check_errors(MODE_NAMES[mode])

    def set_speed(self, code):
        self.speed = code
        if not self.has_speed or self.mode not in self.nplc_modes:
            return
        self.cmd("%s:NPLC %g" % (self.func(self.mode), NPLC[code]))
        self.check_errors("Speed")

    def set_range(self, idx):
        table = self.ranges_for(self.mode, self.speed)
        if not table:
            return
        self.range_idx = idx
        f = self.func(self.mode)
        self.cmd("%s:RANG:AUTO ON" % f if idx is None else "%s:RANG %g" % (f, table[idx - 1]))
        self.check_errors("Range")

    def read(self):
        return parse_number(self.query(self.read_cmd)), self.mode


class Keysight34401ADriver(ScpiDriver):
    key = "34401a"
    name = "Keysight / Agilent / HP 34401A"
    connections = ("serial",)
    serial_defaults = dict(MeterDriver.serial_defaults, baud=9600, bytesize=7, parity="E", stopbits=2,
                           flow="dsrdtr")
    ranges = {"VDC": [0.1, 1, 10, 100, 1000], "VAC": [0.1, 1, 10, 100, 750],
              "ADC": [0.01, 0.1, 1, 3], "AAC": [1, 3], "OHMS": [100, 1e3, 10e3, 100e3, 1e6, 10e6, 100e6]}
    note = ("Meter: I/O MENU set to RS-232, baud and parity to match here (factory: 9600, even parity, "
            "7 data bits). Fixed 2 stop bits, DTR/DSR handshake. Null-modem cable. For GPIB use a VISA address.")


class KeysightTruevoltDriver(ScpiDriver):
    key = "truevolt"
    name = "Keysight 34410A/11A, 34460A/61A/65A/70A"
    connections = ("visa",)
    ranges = {"VDC": [0.1, 1, 10, 100, 1000], "VAC": [0.1, 1, 10, 100, 750],
              "ADC": [100e-6, 1e-3, 10e-3, 0.1, 1, 3], "AAC": [100e-6, 1e-3, 10e-3, 0.1, 1, 3],
              "OHMS": [100, 1e3, 10e3, 100e3, 1e6, 10e6, 100e6]}
    note = "USB or LAN. USB needs NI-VISA or Keysight IO Libraries installed; LAN works without them."


class Keithley2000Driver(ScpiDriver):
    key = "keithley2000"
    name = "Keithley 2000 / 2010 / 2015 / 2016"
    connections = ("serial", "visa")
    serial_defaults = dict(MeterDriver.serial_defaults, baud=4800)
    ranges = {"VDC": [0.1, 1, 10, 100, 1000], "VAC": [0.1, 1, 10, 100, 750],
              "ADC": [0.01, 0.1, 1, 3], "AAC": [1, 3], "OHMS": [100, 1e3, 10e3, 100e3, 1e6, 10e6, 100e6]}
    note = ("Meter: SHIFT, RS232: on, baud to match here (factory 4800). Fixed 8 data bits, no parity, "
            "1 stop bit. Serial needs the SCPI language. GPIB via a VISA address.")


class Keithley2100Driver(ScpiDriver):
    key = "keithley2100"
    name = "Keithley 2100 / 2110"
    connections = ("visa",)
    ranges = {"VDC": [0.1, 1, 10, 100, 1000], "ADC": [0.01, 0.1, 1, 3],
              "OHMS": [100, 1e3, 10e3, 100e3, 1e6, 10e6, 100e6]}
    note = "USB. Needs NI-VISA or Keysight IO Libraries installed."


class Fluke8845Driver(ScpiDriver):
    key = "fluke8845a"
    name = "Fluke 8845A / 8846A, Tektronix DMM4040 / 4050"
    connections = ("serial", "visa")
    ranges = {"VDC": [0.1, 1, 10, 100, 1000], "VAC": [0.1, 1, 10, 100, 750],
              "ADC": [100e-6, 1e-3, 10e-3, 0.1, 0.4, 1, 3, 10],
              "OHMS": [10, 100, 1e3, 10e3, 100e3, 1e6, 10e6, 100e6, 1e9]}
    note = ("Meter must be set to the SCPI language (if it's set to Fluke 45 emulation, pick 'Fluke 45' "
            "instead). RS-232 settings must match here. LAN works through a VISA address.")


class SiglentSdmDriver(ScpiDriver):
    key = "siglent_sdm"
    name = "Siglent SDM3045X / SDM3055 / SDM3065X"
    connections = ("visa",)
    ranges = {"VDC": [0.2, 2, 20, 200, 1000], "ADC": [200e-6, 2e-3, 20e-3, 0.2, 2, 10],
              "OHMS": [200, 2e3, 20e3, 200e3, 2e6, 10e6, 100e6]}
    cont_threshold = 50.0
    note = "USB or LAN. USB needs NI-VISA or Keysight IO Libraries installed; LAN works without them."


class RigolDm3058Driver(ScpiDriver):
    """Rigol's own command set (the meter's default)."""
    key = "rigol_dm3058"
    name = "Rigol DM3058 / DM3058E / DM3068"
    connections = ("serial", "visa")
    ranges = {"VDC": [0.2, 2, 20, 200, 1000], "ADC": [200e-6, 2e-3, 20e-3, 0.2, 2, 10]}
    rate_modes = ("VDC", "VAC", "ADC", "AAC", "OHMS")
    cont_threshold = 50.0
    remote_cmd = None
    note = "Uses Rigol's own (default) command set. RS-232 settings must match here; USB needs NI-VISA."
    _func = {"VDC": "VOLTage:DC", "VAC": "VOLTage:AC", "ADC": "CURRent:DC", "AAC": "CURRent:AC",
             "OHMS": "RESistance", "FREQ": "FREQuency", "CONT": "CONTinuity", "DIODE": "DIODe"}

    def set_mode(self, mode):
        self.cmd(":FUNCtion:" + self._func[mode])
        MeterDriver.set_mode(self, mode)
        self.check_errors(MODE_NAMES[mode])

    def set_speed(self, code):
        self.speed = code
        if self.mode not in self.rate_modes:
            return
        self.cmd(":RATE:%s %s" % (self._func[self.mode], code))
        self.check_errors("Speed")

    def set_range(self, idx):
        if not self.ranges.get(self.mode):
            return
        self.range_idx = idx
        self.cmd(":MEASure AUTO" if idx is None else ":MEASure:%s %d" % (self._func[self.mode], idx - 1))
        self.check_errors("Range")

    def read(self):
        return parse_number(self.query(":MEASure:%s?" % self._func[self.mode])), self.mode


class OwonXdmDriver(ScpiDriver):
    key = "owon_xdm"
    name = "Owon XDM1041 / XDM1241 / XDM2041 (and rebadges)"
    connections = ("serial",)
    serial_defaults = dict(MeterDriver.serial_defaults, baud=115200)
    remote_cmd = None
    err_check = False                  # these meters don't answer SYST:ERR?
    read_cmd = "MEAS1?"
    ack_lines = True
    note = ("USB cable shows up as a COM port (install Owon's CH340 driver if needed). 115200 baud. "
            "Auto range only. Also sold as Multicomp Pro MP730424 and PeakTech 4094/4096.")

    def set_speed(self, code):
        self.speed = code
        if self.mode in self.fixed_rate_modes:
            return
        self.cmd("RATE " + code)


class Fluke28xDriver(MeterDriver):
    """Fluke 287 / 289 handhelds through the IR USB cable. Read-only: QM gives the main display."""
    key = "fluke289"
    name = "Fluke 287 / 289 (IR cable, read-only)"
    read_only = True
    has_speed = False
    serial_defaults = dict(MeterDriver.serial_defaults, baud=115200, ending="CR")
    note = "Fluke IR USB cable (shows up as a COM port), 115200 baud. Set the function with the meter's dial."
    UNITS = {"VDC": "VDC", "VAC": "VAC", "ADC": "ADC", "AAC": "AAC", "OHM": "OHMS", "HZ": "FREQ"}

    def _ask(self, command):
        self.t.reset_input()
        self.t.write_line(command)
        ack = self.t.read_line()
        if ack == "":
            raise MeterError("No reply to %s. Check the IR cable is clipped on and the meter is on." % command)
        if ack != "0":
            raise MeterError("Meter answered %s to %s" % (ack, command))
        return self.t.read_line()

    def connect(self):
        return self._ask("ID")

    def set_mode(self, mode):
        self.mode = mode

    def read(self):
        r = self._ask("QM")
        parts = [p.strip() for p in r.split(",")]
        if len(parts) < 3:
            raise MeterError("Unexpected reply: %r" % r)
        mode = self.UNITS.get(parts[1].upper())
        if mode is None:
            raise MeterError("This app doesn't log the meter's current function (%s)" % parts[1])
        if parts[2].upper().startswith("OL") or parts[2].upper() == "OPEN_TC":
            return 9.9e37, mode
        return parse_number(parts[0]), mode


class Es51922Driver(MeterDriver):
    """UNI-T UT61E and other ES51922-based meters: they stream 14-byte packets. Read-only."""
    key = "ut61e"
    name = "UNI-T UT61E / ES51922 meters (read-only)"
    read_only = True
    has_speed = False
    serial_defaults = dict(MeterDriver.serial_defaults, baud=19200, bytesize=7, parity="O", stopbits=1,
                           dtr=True, rts=False)
    note = ("UT-D04 USB or RS-232 cable (shows up as a COM port). 19200 baud, 7 data bits, odd parity; "
            "DTR on, RTS off powers the cable. Press the meter's RS232 button to start sending.")
    # exponent for each range digit, per function
    EXP = {"V": [-4, -3, -2, -1, -5], "uA": [-8, -7], "mA": [-6, -5], "A": [-3], "A_man": [-4, -3, -2, -1, 0],
           "ohm": [-2, -1, 0, 1, 2, 3, 4], "freq": [-2, -1, 0, 0, 1, 2, 3, 4], "diode": [-4]}
    FUNC = {0x3B: "V", 0x3D: "uA", 0x3F: "mA", 0x30: "A", 0x39: "A_man", 0x33: "ohm", 0x35: "cont",
            0x31: "diode", 0x32: "freq"}

    def connect(self):
        self.read()
        return "UNI-T / ES51922 meter"

    def set_mode(self, mode):
        self.mode = mode

    def packet(self):
        self.t.reset_input()
        for _ in range(4):
            raw = self.t.read_until(b"\r\n", timeout=2)
            if len(raw) >= 14 and raw.endswith(b"\r\n"):
                return bytearray(raw[-14:])
        raise MeterError("No data from the meter. Press its RS232 button and check the cable.")

    def read(self):
        b = self.packet()
        kind = self.FUNC.get(b[6])
        if kind is None:
            raise MeterError("This app doesn't log the meter's current function")
        status, opt3 = b[7], b[10]
        if kind == "freq" and status & 0x08:
            raise MeterError("Duty cycle isn't supported; switch the meter to Hz")
        ac = bool(opt3 & 0x04)
        mode = {"V": "VAC" if ac else "VDC", "ohm": "OHMS", "cont": "CONT", "diode": "DIODE",
                "freq": "FREQ"}.get(kind, "AAC" if ac else "ADC")
        if status & 0x01:
            return 9.9e37, mode
        table = self.EXP["ohm" if kind == "cont" else kind]
        rng = b[0] - 0x30
        if not 0 <= rng < len(table):
            raise MeterError("Unexpected range byte %r" % b[0])
        try:
            digits = int(bytes(b[1:6]).decode("ascii"))
        except ValueError:
            raise MeterError("Unexpected display digits")
        value = digits * 10.0 ** table[rng]
        if status & 0x04:
            value = -value
        return value, mode


DRIVERS = [Fluke45Driver, Fluke45ModelDriver, Fluke8845Driver, Keysight34401ADriver, KeysightTruevoltDriver,
           Keithley2000Driver, Keithley2100Driver, SiglentSdmDriver, RigolDm3058Driver, OwonXdmDriver,
           Fluke28xDriver, Es51922Driver, ScpiDriver]
DRIVER_BY_KEY = dict((d.key, d) for d in DRIVERS)


def driver_label(d):
    return "%s  %s" % (d.name, "(tested)" if d.tested else "(untested)")


# --------------------------------------------------------------------------- meter worker
class MeterWorker(threading.Thread):
    """Talks to the meter in the background so the window never freezes."""

    def __init__(self, driver_cls, port, cfg, mode, speed, range_idx, interval, out_q):
        threading.Thread.__init__(self)
        self.daemon = True
        self.driver_cls = driver_cls
        self.port, self.cfg = port, cfg
        self.mode, self.speed, self.range_idx = mode, speed, range_idx
        self.interval = interval
        self.out_q = out_q
        self.cmd_q = queue.Queue()
        self.stop_event = threading.Event()

    def warn(self, text):
        self.out_q.put(("warn", text))

    def apply(self, fn, *args):
        try:
            fn(*args)
            return True
        except MeterError as e:
            self.warn(str(e))
            return False

    def run(self):
        transport = None
        drv = None
        try:
            if is_visa_address(self.port):
                if "visa" not in self.driver_cls.connections:
                    raise RuntimeError("%s connects through a COM port, not a USB/LAN address." % self.driver_cls.name)
                transport = VisaTransport(self.port, self.cfg)
            else:
                if "serial" not in self.driver_cls.connections:
                    raise RuntimeError("%s connects by USB or LAN. Pick its USB0::... or TCPIP::... address."
                                       % self.driver_cls.name)
                transport = SerialTransport(self.port, self.cfg)
        except Exception as e:
            self.out_q.put(("error", "Could not open %s:\n%s" % (self.port, e)))
            self.out_q.put(("disconnected", None))
            return
        try:
            drv = self.driver_cls(transport)
            try:
                idn = drv.connect()
            except MeterError as e:
                raise RuntimeError(str(e))
            drv.speed = self.speed
            if not drv.read_only:
                self.apply(drv.set_mode, self.mode)
                self.apply(drv.set_speed, self.speed)
                if self.range_idx is not None:
                    self.apply(drv.set_range, self.range_idx)
            else:
                drv.mode = self.mode
            self.out_q.put(("connected", idn))

            fails = 0
            while not self.stop_event.is_set():
                self._run_pending(drv)
                t0 = clock()
                try:
                    value, mode = drv.read()
                    fails = 0
                except (MeterError, ValueError, IndexError) as e:
                    fails += 1
                    self.warn("Missed a reading: %s" % e)
                    if fails >= 5:
                        raise RuntimeError("5 readings in a row failed. Last problem: %s" % e)
                    self.stop_event.wait(0.3)
                    continue
                mode = mode or self.mode
                if drv.read_only and mode != self.mode:
                    self.mode = mode
                self.out_q.put(("reading", time.time(), value, mode))
                interval = min(self.interval, 0.1) if mode == "CONT" else self.interval
                wait = interval - (clock() - t0)
                if wait > 0:
                    self.stop_event.wait(wait)
        except Exception as e:
            self.out_q.put(("error", str(e)))
        finally:
            if drv is not None:
                try:
                    drv.close()
                except Exception:
                    pass
            transport.close()
            self.out_q.put(("disconnected", None))

    def _run_pending(self, drv):
        while True:
            try:
                kind, arg = self.cmd_q.get_nowait()
            except queue.Empty:
                return
            if drv.read_only:
                continue
            if kind == "mode":
                if self.apply(drv.set_mode, arg):
                    self.mode = arg
                    self.apply(drv.set_speed, drv.speed)
            elif kind == "rate":
                self.apply(drv.set_speed, arg)
            elif kind == "range":
                self.apply(drv.set_range, arg)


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
        draw_lcd_bar(c, 8, 8, w - 8, 34, "Charging" if info.get("charging") else "Battery",
                     info.get("title", ""), fg=col)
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
        ("max_discharge_ma", "Max discharge current", "mA  (0 = off) - warn above this", 0, 1e7),
        ("max_charge_ma", "Max charge current", "mA  (0 = off) - warn above this", 0, 1e7),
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
        self.profile_box = ttk.Combobox(f, textvariable=self.name_var, width=30, values=self.profile_names())
        self.profile_box.grid(row=0, column=1, columnspan=2, sticky="w", padx=6)
        self.profile_box.bind("<<ComboboxSelected>>", lambda e: self.load_profile())
        pb = ttk.Frame(f)
        pb.grid(row=1, column=1, columnspan=2, sticky="w", padx=6, pady=(4, 2))
        ttk.Button(pb, text="Save as profile", command=self.save_profile).pack(side="left")
        ttk.Button(pb, text="Delete profile", command=self.delete_profile).pack(side="left", padx=6)
        self.profile_note = ttk.Label(f, text=BUILTIN_BATTERY_NOTES.get(self.name_var.get(), ""),
                                      style="Dim.TLabel", wraplength=430, justify="left")
        self.profile_note.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 6))

        self.vars = {}
        r = 3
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

    def profile_names(self):
        user = sorted(n for n in self.app.battery_profiles if n not in BUILTIN_BATTERY_PROFILES)
        return sorted(BUILTIN_BATTERY_PROFILES) + user

    def load_profile(self):
        name = self.name_var.get()
        p = self.app.battery_profiles.get(name) or BUILTIN_BATTERY_PROFILES.get(name)
        self.profile_note.config(text=BUILTIN_BATTERY_NOTES.get(name, ""))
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
        if name in BUILTIN_BATTERY_PROFILES:
            messagebox.showinfo("Built-in profile", "That's a built-in profile. Type a new name to save your own "
                                "version.", parent=self.top)
            return
        try:
            cfg = self.read()
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e), parent=self.top)
            return
        self.app.battery_profiles[name] = cfg
        self.profile_box["values"] = self.profile_names()
        self.app.save_settings()

    def delete_profile(self):
        name = self.name_var.get().strip()
        if name in BUILTIN_BATTERY_PROFILES:
            messagebox.showinfo("Built-in profile", "Built-in profiles can't be deleted.", parent=self.top)
            return
        if name in self.app.battery_profiles:
            del self.app.battery_profiles[name]
            self.profile_box["values"] = self.profile_names()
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



class MeterSettingsDialog:
    """Connection settings for the selected meter, prefilled with its defaults."""
    FLOWS = [("none", "None"), ("dsrdtr", "DTR/DSR"), ("rtscts", "RTS/CTS"), ("xonxoff", "XON/XOFF")]
    LINE = [("default", "Leave as is"), ("on", "On"), ("off", "Off")]

    def __init__(self, app):
        self.app = app
        d = self.d = app.driver_cls
        cfg = app.meter_cfg()
        top = self.top = tk.Toplevel(app.root, bg=PANEL)
        top.title("Meter settings - " + d.name)
        top.transient(app.root)
        top.resizable(False, False)
        f = ttk.Frame(top, padding=14)
        f.pack(fill="both", expand=True)
        tk.Label(f, text=d.name, bg=PANEL, fg=TEXT, font=(UI, 11, "bold")).grid(row=0, column=0, columnspan=3,
                                                                                sticky="w")
        tk.Label(f, text="Tested on real hardware" if d.tested else
                 "Not tested on real hardware yet - written from the manufacturer's documentation",
                 bg=PANEL, fg=GREEN if d.tested else ORANGE, font=(UI, 9, "bold")).grid(
            row=1, column=0, columnspan=3, sticky="w")
        conns = " and ".join({"serial": "COM port (RS-232 / USB-serial)", "visa": "USB-TMC / LAN address"}[c]
                             for c in d.connections)
        ttk.Label(f, text="Connects by: " + conns + (".  Read-only: set its function on the meter."
                                                     if d.read_only else ""),
                  style="Dim.TLabel", wraplength=470, justify="left").grid(row=2, column=0, columnspan=3,
                                                                           sticky="w", pady=(2, 0))
        if d.note:
            ttk.Label(f, text=d.note, style="Dim.TLabel", wraplength=470, justify="left").grid(
                row=3, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Separator(f).grid(row=4, column=0, columnspan=3, sticky="ew", pady=10)

        serial_ok = "serial" in d.connections
        self.vars = {}

        def row(r, label, key, values, value, width=12):
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=value)
            ttk.Combobox(f, textvariable=v, values=values, width=width,
                         state="readonly" if serial_ok else "disabled").grid(row=r, column=1, sticky="w", padx=6,
                                                                              pady=2)
            self.vars[key] = v
        row(5, "Baud rate", "baud", ["300", "600", "1200", "2400", "4800", "9600", "19200", "38400", "57600",
                                     "115200"], str(cfg["baud"]))
        row(6, "Data bits", "bytesize", ["7", "8"], str(cfg["bytesize"]))
        row(7, "Parity", "parity", ["None", "Even", "Odd"], {"N": "None", "E": "Even", "O": "Odd"}[cfg["parity"]])
        row(8, "Stop bits", "stopbits", ["1", "2"], str(cfg["stopbits"]))
        row(9, "Handshake", "flow", [n for _, n in self.FLOWS], dict(self.FLOWS)[cfg["flow"]])
        row(10, "Line ending", "ending", ["LF", "CR", "CRLF"], cfg["ending"])
        line = lambda v: "Leave as is" if v is None else ("On" if v else "Off")
        row(11, "DTR line", "dtr", [n for _, n in self.LINE], line(cfg["dtr"]))
        row(12, "RTS line", "rts", [n for _, n in self.LINE], line(cfg["rts"]))
        if not serial_ok:
            ttk.Label(f, text="(serial settings don't apply to USB/LAN meters)", style="Dim.TLabel").grid(
                row=5, column=2, sticky="w")
        ttk.Separator(f).grid(row=13, column=0, columnspan=3, sticky="ew", pady=10)
        ttk.Label(f, text="Continuity: green below").grid(row=14, column=0, sticky="w")
        self.cont_var = tk.StringVar(value="%g" % float(cfg["cont_threshold"]))
        ttk.Entry(f, textvariable=self.cont_var, width=8).grid(row=14, column=1, sticky="w", padx=6)
        ttk.Label(f, text=OHM + "  (set it to match the meter's beep threshold)", style="Dim.TLabel").grid(
            row=14, column=2, sticky="w")
        b = ttk.Frame(f)
        b.grid(row=15, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(b, text="Meter defaults", command=self.defaults).pack(side="left", padx=(0, 20))
        ttk.Button(b, text="Cancel", command=top.destroy).pack(side="left", padx=4)
        ttk.Button(b, text="Save", style="Accent.TButton", command=self.save).pack(side="left")
        top.grab_set()

    def defaults(self):
        d = self.d
        cfg = dict(d.serial_defaults)
        self.vars["baud"].set(str(cfg["baud"]))
        self.vars["bytesize"].set(str(cfg["bytesize"]))
        self.vars["parity"].set({"N": "None", "E": "Even", "O": "Odd"}[cfg["parity"]])
        self.vars["stopbits"].set(str(cfg["stopbits"]))
        self.vars["flow"].set(dict(self.FLOWS)[cfg["flow"]])
        self.vars["ending"].set(cfg["ending"])
        for k in ("dtr", "rts"):
            v = cfg[k]
            self.vars[k].set("Leave as is" if v is None else ("On" if v else "Off"))
        self.cont_var.set("%g" % d.cont_threshold)

    def save(self):
        try:
            thr = float(self.cont_var.get())
            if thr <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Check the settings", "The continuity threshold must be a positive number.",
                                 parent=self.top)
            return
        rev_flow = dict((n, k) for k, n in self.FLOWS)
        line = {"Leave as is": None, "On": True, "Off": False}
        cfg = {"baud": int(self.vars["baud"].get()), "bytesize": int(self.vars["bytesize"].get()),
               "parity": {"None": "N", "Even": "E", "Odd": "O"}[self.vars["parity"].get()],
               "stopbits": int(self.vars["stopbits"].get()), "flow": rev_flow[self.vars["flow"].get()],
               "ending": self.vars["ending"].get(), "dtr": line[self.vars["dtr"].get()],
               "rts": line[self.vars["rts"].get()], "cont_threshold": thr}
        self.app.meter_cfgs[self.d.key] = cfg
        self.app.baud_var.set(str(cfg["baud"]))
        self.app.save_settings()
        if self.app.worker is not None:
            self.app.status_var.set("Settings saved. Disconnect and reconnect to use the new serial settings.")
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
        self.driver_cls = Fluke45Driver
        self.meter_cfgs = {}             # per meter: serial settings and continuity threshold
        self.untested_ok = set()
        self.meter_var = tk.StringVar(value=driver_label(Fluke45Driver))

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
        ttk.Label(top, text="Meter", style="Bar.TLabel").pack(side="left")
        self.meter_box = ttk.Combobox(top, textvariable=self.meter_var, state="readonly", width=24,
                                      values=[driver_label(d) for d in DRIVERS])
        self.meter_box.pack(side="left", padx=(5, 3))
        self.meter_box.bind("<<ComboboxSelected>>", lambda e: self.on_meter_selected())
        ttk.Button(top, text="Settings...", command=lambda: MeterSettingsDialog(self)).pack(side="left")
        ttk.Label(top, text="Port", style="Bar.TLabel").pack(side="left", padx=(10, 4))
        self.port_box = ttk.Combobox(top, textvariable=self.port_var, width=11)
        self.port_box.pack(side="left", padx=(0, 3))
        ttk.Button(top, text="Refresh", width=7, command=self.refresh_ports).pack(side="left")
        ttk.Label(top, text="Baud", style="Bar.TLabel").pack(side="left", padx=(10, 4))
        self.baud_box = ttk.Combobox(top, textvariable=self.baud_var, width=7, state="readonly",
                                     values=["1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"])
        self.baud_box.pack(side="left")
        self.baud_box.bind("<<ComboboxSelected>>", lambda e: self.on_baud())
        self.connect_btn = ttk.Button(top, text="Connect", width=11, style="Accent.TButton",
                                      command=self.toggle_connect)
        self.connect_btn.pack(side="left", padx=10)
        self.tm_buttons = {}
        for key, label, color in (("battery", "Battery test", GREEN), ("general", "General", BLUE)):
            b = NeonButton(top, label, lambda k=key: self.set_test_mode(k), color=color, font=(UI, 9), pady=2,
                           width=10)
            b.pack(side="right", padx=(4, 0))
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
        ver.bind("<Button-1>", lambda e: messagebox.showinfo("Versions", version_text()))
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
        ttk.Button(gt, text="Open log...", command=self.on_open_log).pack(side="left")
        ttk.Label(gt, text="Drag: move   Wheel: zoom",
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
        if isinstance(data.get("meter_cfg"), dict):
            self.meter_cfgs = data["meter_cfg"]
        elif data.get("baud"):          # settings from v2.1 and earlier: the 8808A's baud
            self.meter_cfgs = {"fluke8808a": {"baud": int(data["baud"])}}
        if data.get("meter") in DRIVER_BY_KEY:
            self.driver_cls = DRIVER_BY_KEY[data["meter"]]
            self.meter_var.set(driver_label(self.driver_cls))
        self.baud_var.set(str(self.meter_cfg()["baud"]))
        if data.get("test_mode") in ("general", "battery"):
            self.test_mode = data["test_mode"]

    def save_settings(self):
        data = dict(self.naming)
        data.update({"name": self.log_name_var.get(), "port": self.port_var.get(), "baud": self.baud_var.get(),
                     "log_every": self.log_every_var.get(), "stop_after": self.stop_after_var.get(),
                     "speed": self.speed_var.get(), "poll": self.poll_var.get(), "window": self.window_var.get(),
                     "battery": self.battery_cfg, "battery_profiles": self.battery_profiles,
                     "battery_profile": self.battery_profile, "test_mode": self.test_mode,
                     "meter": self.driver_cls.key, "meter_cfg": self.meter_cfgs})
        try:
            with open(os.path.join(self.script_dir, SETTINGS_FILE), "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    # ================================================================ connection
    def meter_cfg(self, key=None):
        """Serial settings + continuity threshold for a meter: its defaults, then anything the user changed."""
        d = DRIVER_BY_KEY.get(key, self.driver_cls) if key else self.driver_cls
        cfg = dict(d.serial_defaults)
        cfg["cont_threshold"] = d.cont_threshold
        cfg.update(self.meter_cfgs.get(d.key, {}))
        return cfg

    def on_baud(self):
        self.meter_cfgs.setdefault(self.driver_cls.key, {})["baud"] = int(self.baud_var.get())
        self.save_settings()

    def on_meter_selected(self):
        label = self.meter_var.get()
        new = next((d for d in DRIVERS if driver_label(d) == label), self.driver_cls)
        if new is self.driver_cls:
            return
        if self.worker is not None or self.log_file is not None:
            messagebox.showinfo("Meter in use", "Disconnect (and stop logging) before choosing another meter.")
            self.meter_var.set(driver_label(self.driver_cls))
            return
        self.driver_cls = new
        self.baud_var.set(str(self.meter_cfg()["baud"]))
        self.baud_box.config(state="readonly" if "serial" in new.connections else "disabled")
        if self.mode not in new.modes or (self.test_mode == "battery" and "ADC" not in new.modes):
            self.mode = "ADC" if "ADC" in new.modes else new.modes[0]
        self.range_idx = None
        self.refresh_ports()
        self.reset_stats()
        self.graph.clear()
        self.show_mode()
        self.apply_test_mode()
        self.save_settings()
        if not new.tested:
            self.status_var.set("%s: written from the manual, not tested on real hardware yet." % new.name)

    def refresh_ports(self):
        ports = []
        d = self.driver_cls
        if list_ports is not None and "serial" in d.connections:
            try:
                ports = sorted(p.device for p in list_ports.comports())
            except Exception:
                ports = []
        if "visa" in d.connections:
            ports += list_visa_resources()
        self.port_box["values"] = ports
        if hasattr(self, "baud_box"):
            self.baud_box.config(state="readonly" if "serial" in d.connections else "disabled")
        current = self.port_var.get()
        if current and (current in ports or not ports):
            return
        if (DEFAULT_PORT in ports or not ports) and "serial" in d.connections:
            self.port_var.set(DEFAULT_PORT)
        elif ports:
            self.port_var.set(ports[0])
        else:
            self.port_var.set("TCPIP::192.168.1.100::INSTR")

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
            messagebox.showerror("No port", "Pick the meter's COM port, or its USB0::... / TCPIP::... address.")
            return
        d = self.driver_cls
        if not d.tested and d.key not in self.untested_ok:
            if not messagebox.askokcancel(
                    "Untested meter",
                    "%s support was written from the manufacturer's documentation but hasn't been tested "
                    "on a real meter yet (only the Fluke 8808A has been).\n\nCompare the first readings with "
                    "the meter's own display. Continue?" % d.name):
                return
            self.untested_ok.add(d.key)
        if self.viewing_file:
            self.viewing_file = None
            self.graph.clear()
            self.battery.reset()
            self.reset_stats()
            self.show_mode()
        cfg = self.meter_cfg()
        self.worker = MeterWorker(d, port, cfg, self.mode, self.speed_var.get(),
                                  self.range_idx, self.get_poll(), self.out_q)
        self.worker.start()
        self.connect_btn.config(text="Disconnect", style="Stop.TButton")
        self.status_var.set("Connecting to %s on %s..." % (d.name, port))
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
        if self.driver_cls.read_only or mode not in self.driver_cls.modes:
            return False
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
        if key == "battery" and "ADC" not in self.driver_cls.modes:
            messagebox.showinfo("No DC current", "%s can't measure DC current." % self.driver_cls.name)
            return
        if key == "battery" and self.mode != "ADC" and self.driver_cls.read_only:
            pass                                    # the meter's dial decides; counting starts in DC amps
        elif key == "battery" and self.mode != "ADC":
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
        d = self.driver_cls
        for cmd, b in self.mode_buttons.items():
            b.set_enabled(cmd in d.modes and not d.read_only and (not battery or cmd == "ADC"))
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

    def follow_meter_mode(self, mode):
        """A read-only (handheld) meter changed function with its dial: follow it."""
        if self.bucket is not None:
            self.flush_bucket()
        self.mode = mode
        self.range_idx = None
        self.battery.gap()
        self.reset_stats()
        self.graph.clear()
        self.show_mode()
        self.apply_test_mode()

    def show_mode(self):
        mode = self.mode
        color = MODE_COLORS[mode]
        for cmd, b in self.mode_buttons.items():
            b.set_active(cmd == mode, MODE_COLORS[cmd])
        d = self.driver_cls
        fixed = mode in d.fixed_rate_modes or not d.has_speed or d.read_only
        for rb in self.speed_buttons:
            rb.config(state="disabled" if fixed else "normal")
        self.speed_note.config(text="on meter" if d.read_only else
                               ("fixed in this mode" if fixed else ""))
        table = self.range_table()
        if table and not d.read_only:
            self.range_box.config(values=["Auto"] + [range_text(r, MODE_UNITS[mode]) for r in table],
                                  state="readonly")
            self.range_note.config(text="lock it for battery tests" if mode == "ADC" else "")
        else:
            self.range_box.config(values=["Auto"], state="disabled")
            self.range_note.config(text="set on the meter" if d.read_only else "auto only here")
        if self.range_idx is not None and self.range_idx > len(table):
            self.range_idx = None
        self.range_var.set("Auto" if self.range_idx is None else
                           range_text(table[self.range_idx - 1], MODE_UNITS[mode]))
        self.graph.set_mode(MODE_UNITS[mode], color, MODE_NAMES[mode])
        self.panel.set(mode=mode, color=color, text="----", over=False, beep=False, sub="", time="",
                       frac=None, scale="", right=self.range_header())
        self.panel_dirty = True
        self.update_stats()
        self.refresh_battery()

    def range_table(self, mode=None):
        return self.driver_cls(None).ranges_for(mode or self.mode, self.speed_var.get())

    def range_header(self):
        if self.driver_cls.read_only:
            return "READ-ONLY"
        if self.mode in self.driver_cls.fixed_rate_modes:
            return ""
        if self.range_idx is None:
            return "AUTO"
        return u"LOCK " + range_text(self.range_table()[self.range_idx - 1], MODE_UNITS[self.mode])

    def on_range(self):
        label = self.range_var.get()
        idx = None
        table = self.range_table()
        if table and label != "Auto":
            labels = [range_text(r, MODE_UNITS[self.mode]) for r in table]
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
        if self.driver_cls is Fluke45ModelDriver:      # the Fluke 45's ranges depend on its speed
            self.show_mode_ranges()

    def show_mode_ranges(self):
        table = self.range_table()
        if table and not self.driver_cls.read_only:
            self.range_box.config(values=["Auto"] + [range_text(r, MODE_UNITS[self.mode]) for r in table])
            if self.range_idx is not None:
                self.range_var.set(range_text(table[self.range_idx - 1], MODE_UNITS[self.mode]))
        self.panel.set(right=self.range_header())
        self.panel_dirty = True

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
        title = "%g mAh  %g V" % (cfg["capacity_mah"], v)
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

    def check_battery_limits(self, wall, amps):
        """Warn when the current is above the battery's rated discharge or charge current."""
        cfg = self.battery_cfg
        ma = amps * 1000.0 * (-1 if cfg.get("current_sign", 1) < 0 else 1)
        kind = None
        if cfg.get("max_discharge_ma") and ma > cfg["max_discharge_ma"]:
            kind, limit = "discharge", cfg["max_discharge_ma"]
        elif cfg.get("max_charge_ma") and -ma > cfg["max_charge_ma"]:
            kind, limit = "charge", cfg["max_charge_ma"]
        if kind is None:
            self.over_limit = None
            return
        if getattr(self, "over_limit", None) != kind:          # mark the start of each excursion once
            self.over_limit = kind
            self.graph.add_marker(wall, "OVER MAX %s" % kind.upper(), RED)
            self.root.bell()
        self.over_limit_count = getattr(self, "over_limit_count", 0) + 1
        if time.time() - getattr(self, "last_limit_warn", 0) > 5:
            self.last_limit_warn = time.time()
            self.status_var.set("Current %.1f mA is above the battery's max %s current (%g mA)"
                                % (abs(ma), kind, limit))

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
            port = self.port_var.get()
            where = port if is_visa_address(port) else "%s @ %s baud" % (port, self.baud_var.get())
            self.status_var.set("Connected  -  %s  -  %s%s" % (msg[1] or self.driver_cls.name, where,
                                                              "" if self.driver_cls.tested else "  -  untested meter"))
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
        table = self.range_table()
        if not table:
            return None
        if self.range_idx:
            return table[self.range_idx - 1]
        for r in table:
            if abs(value) <= r:
                return r
        return table[-1]

    def on_reading(self, wall, value, mode):
        if mode != self.mode:
            if not self.driver_cls.read_only:
                return                  # reading from before a mode switch
            self.follow_meter_mode(mode)    # handheld meter: its dial changed function
        self.rate_n += 1
        unit = MODE_UNITS[mode]
        over = abs(value) >= OVERLOAD
        stamp = datetime.datetime.fromtimestamp(wall).strftime("%H:%M:%S")
        if mode == "CONT":
            thr = float(self.meter_cfg().get("cont_threshold", 10))
            beep = (not over) and value < thr
            self.panel.set(text="OPEN" if over else si_format(value, unit), over=False, beep=beep,
                           sub="CONNECTED  (under %g %s)" % (thr, OHM) if beep else "OPEN", time=stamp, frac=None)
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
                                    % range_text(self.range_table()[self.range_idx - 1], unit))
        else:
            self._add_stat(value, wall)
            self.graph.add(wall, value)
        if mode == "ADC" and self.test_mode == "battery":
            if over:
                self.battery.gap()
            else:
                self.check_battery_limits(wall, value)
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


def version_text():
    lines = ["%s  v%s" % (APP_TITLE, APP_VERSION), "",
             "Python %d.%d.%d" % sys.version_info[:3], sys.executable, "",
             "pyserial %s" % (getattr(serial, "__version__", "?") if serial else "not available: " + SERIAL_ERROR)]
    if pyvisa is None:
        lines.append("PyVISA not available (USB-TMC / LAN meters disabled): " + VISA_ERROR)
    else:
        backend = "none"
        try:
            rm = open_resource_manager()
            backend = str(rm.visalib)
            rm.close()
        except Exception as e:
            backend = "error: %s" % e
        lines.append("PyVISA %s, backend: %s" % (getattr(pyvisa, "__version__", "?"), backend))
    return "\n".join(lines)


def main():
    if "--versions" in sys.argv:
        print(version_text())
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
