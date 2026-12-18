# -*- coding: utf-8 -*-
"""
Fluke 8808A meter panel
  - big live reading
  - buttons to switch the meter's mode (DC/AC volts, DC/AC amps, ohms, frequency)
  - live graph with selectable time window and hover readout
  - min / max / average
  - CSV logging with "save every N seconds" and "stop after N hours"

Needs only Python (2.7 or 3.x, with the Tkinter that comes with it) and pyserial:
    py -m pip install pyserial
Run:
    py fluke8808a_gui.py

Meter serial settings: 9600 baud, 8 data bits, no parity, echo OFF, print-only rate 0.
Cable: null-modem between the USB-RS232 adapter and the meter.
"""
from __future__ import print_function, division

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

PY2 = sys.version_info[0] == 2
if PY2:
    import Tkinter as tk
    import ttk
    import tkFileDialog as filedialog
    import tkMessageBox as messagebox
    import Queue as queue
else:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    import queue

SERIAL_ERROR = ""
try:
    import serial
    import serial.tools.list_ports as list_ports
except Exception as _e:
    serial = None
    list_ports = None
    SERIAL_ERROR = "%s: %s" % (type(_e).__name__, _e)

clock = getattr(time, "monotonic", time.time)

DEFAULT_PORT = "COM7"
OHM = u"\u03a9"
MICRO = u"\u00b5"

# (command, button label, unit)
MODES = [
    ("VDC", "DC Volts", "V"),
    ("VAC", "AC Volts", "V"),
    ("ADC", "DC Amps", "A"),
    ("AAC", "AC Amps", "A"),
    ("OHMS", "Resistance", OHM),
    ("FREQ", "Frequency", "Hz"),
    ("CONT", "Continuity", OHM),
    ("DIODE", "Diode", "V"),
]
MODE_UNITS = dict((m, u) for m, _, u in MODES)
MODE_NAMES = dict((m, n) for m, n, _ in MODES)
CURRENT_MODES = ("ADC", "AAC")
OVERLOAD = 1e9           # readings this large are the meter's overload / open (OL) value
FIXED_RATE_MODES = ("CONT", "DIODE", "FREQ")   # the meter refuses RATE in these modes
CONT_THRESHOLD = 20.0    # ohms: the 8808A beeps below this in continuity mode
PANEL_BG = "#141414"
PANEL_BEEP_BG = "#0b8a3a"  # reading panel colour while there is continuity

SPEEDS = [("S", "Slow"), ("M", "Medium"), ("F", "Fast")]
POLL_CHOICES = ["0.1", "0.25", "0.5", "1", "2", "5", "10"]
LOG_CHOICES = ["Every reading", "1", "5", "10", "30", "60", "300"]
WINDOW_CHOICES = [("30 s", 30), ("1 min", 60), ("5 min", 300), ("15 min", 900),
                  ("1 hour", 3600), ("6 hours", 21600), ("24 hours", 86400), ("All", 0)]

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
SETTINGS_FILE = "fluke8808a_settings.json"


def build_log_name(pattern, name, date_fmt, time_fmt, mode, when):
    """Turn a pattern like '{name}_{date}_{time}' into a safe .csv file name."""
    df = dict(DATE_FORMATS).get(date_fmt, "")
    tf = dict(TIME_FORMATS).get(time_fmt, "")
    values = {
        "name": name.strip(),
        "date": when.strftime(df) if df else "",
        "time": when.strftime(tf) if tf else "",
        "mode": mode,
    }
    s = pattern or "{name}_{date}_{time}"
    for k, v in values.items():
        s = s.replace("{" + k + "}", v)
    s = re.sub(r'[\\/:*?"<>|]', "-", s)           # characters Windows doesn't allow
    s = re.sub(r"([ _.-])[ _.-]+", r"\1", s)        # tidy separators left by empty parts
    s = s.strip(" _.-")
    if s.lower().endswith(".csv"):
        s = s[:-4]
    return (s or "meter_log") + ".csv"


PREFIXES = [(1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, MICRO), (1e-9, "n")]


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


def fmt_duration(seconds):
    seconds = int(seconds)
    return "%d:%02d:%02d" % (seconds // 3600, (seconds % 3600) // 60, seconds % 60)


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
              10800, 21600, 43200, 86400, 172800]


def open_csv(path):
    if PY2:
        return open(path, "wb")
    return open(path, "w", newline="")


def open_with_default_app(path):
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.call(["open", path])
    else:
        subprocess.call(["xdg-open", path])


# --------------------------------------------------------------------------- serial worker
class MeterWorker(threading.Thread):
    """Talks to the meter in the background so the window never freezes."""

    def __init__(self, port, baud, mode, speed, interval, out_q):
        threading.Thread.__init__(self)
        self.daemon = True
        self.port = port
        self.baud = baud
        self.mode = mode
        self.speed = speed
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
            # keep only the ID line, in case anything else was left on the line
            lines = [l.strip() for l in idn.replace("\r", "\n").split("\n") if l.strip()]
            idn = next((l for l in lines if "FLUKE" in l.upper()), lines[-1] if lines else "")
            self.send("REMS")
            self.send("FORMAT 1")
            self.send("TRIGGER 1")
            self.send(self.mode)
            self.apply_rate()
            self.out_q.put(("connected", idn))

            start = clock()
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
                self.out_q.put(("reading", time.time(), t0 - start, value, self.mode))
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

    def sync(self):
        """Throw away anything still on the line (a reply from a previous session,
        print-only output...) so the first real reply lines up with its command."""
        old = self.ser.timeout
        try:
            self.ser.timeout = 0.5
            time.sleep(0.3)
            self.ser.reset_input_buffer()
            self.ser.write(b"\r\n")       # empty line: the meter just answers with a prompt
            self._read_prompt()
            time.sleep(0.1)
            self.ser.reset_input_buffer()
        finally:
            self.ser.timeout = old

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
                    self.apply_rate()
                elif kind == "rate":
                    self.speed = arg
                    self.apply_rate()
            except RuntimeError as e:
                self.out_q.put(("warn", str(e)))

    def apply_rate(self):
        """Set the reading speed, except in modes where the meter's speed is fixed."""
        if self.mode in FIXED_RATE_MODES:
            return
        try:
            self.send("RATE " + self.speed)
        except RuntimeError as e:
            self.out_q.put(("warn", "Speed not changed: %s" % e))


# --------------------------------------------------------------------------- graph
class Graph(tk.Canvas):
    PAD_L, PAD_R, PAD_T, PAD_B = 84, 20, 32, 36
    MAX_POINTS = 1000000
    LINE = "#1f6fd1"

    def __init__(self, master):
        tk.Canvas.__init__(self, master, bg="white", highlightthickness=1,
                           highlightbackground="#c8c8c8")
        self.times = []
        self.values = []
        self.window = 300
        self.unit = "A"
        self.title = ""
        self.wall0 = None
        self.view = None
        self.mouse = None
        self.dirty = True
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)

    def clear(self, unit, title):
        self.times = []
        self.values = []
        self.unit = unit
        self.title = title
        self.wall0 = None
        self.dirty = True

    def add(self, t, v, wall):
        if self.wall0 is None:
            self.wall0 = wall - t
        self.times.append(t)
        self.values.append(v)
        if len(self.times) > self.MAX_POINTS:      # keep memory in check on very long runs
            self.times = self.times[::2]
            self.values = self.values[::2]
        self.dirty = True

    def _time_label(self, wall, step, span):
        d = datetime.datetime.fromtimestamp(wall)
        if span > 86400:
            return d.strftime("%a %H:%M")
        if step >= 60:
            return d.strftime("%H:%M")
        return d.strftime("%H:%M:%S")

    def redraw(self):
        self.dirty = False
        self.delete("all")
        self.view = None
        w, h = self.winfo_width(), self.winfo_height()
        L, R, T, B = self.PAD_L, self.PAD_R, self.PAD_T, self.PAD_B
        pw, ph = w - L - R, h - T - B
        if pw < 60 or ph < 40:
            return
        self.create_text(L, 16, text=self.title, anchor="w",
                         font=("Segoe UI", 10, "bold"), fill="#333333")
        if not self.times:
            self.create_rectangle(L, T, L + pw, T + ph, outline="#bbbbbb")
            self.create_text(L + pw / 2, T + ph / 2, text="Waiting for readings...",
                             fill="#888888", font=("Segoe UI", 11))
            return

        # time range shown
        t_last = self.times[-1]
        if self.window:
            if t_last - self.times[0] < self.window:
                t0 = self.times[0]
                t1 = t0 + self.window
            else:
                t1 = t_last
                t0 = t1 - self.window
        else:
            t0 = self.times[0]
            t1 = max(t_last, t0 + 1.0)
        i0 = bisect.bisect_left(self.times, t0)
        ts = self.times[i0:]
        vs = self.values[i0:]
        if not ts:
            return

        # thin out to about 2 points per pixel column (min and max of each column)
        n = len(ts)
        if n > 2 * pw:
            dts, dvs = [], []
            for b in range(pw):
                a = b * n // pw
                e = (b + 1) * n // pw
                if e <= a:
                    continue
                seg = vs[a:e]
                tm = ts[(a + e - 1) // 2]
                dts.extend((tm, tm))
                dvs.extend((min(seg), max(seg)))
            ts, vs = dts, dvs

        vmin, vmax = min(vs), max(vs)
        if vmax == vmin:
            pad = abs(vmax) * 0.05 or 1e-6
        else:
            pad = (vmax - vmin) * 0.08
        y0, y1 = vmin - pad, vmax + pad

        def X(t):
            return L + (t - t0) / (t1 - t0) * pw

        def Y(v):
            return T + ph - (v - y0) / (y1 - y0) * ph

        # y grid and labels
        scale, prefix = pick_prefix(max(abs(y0), abs(y1)))
        for yv in nice_ticks(y0, y1, 6):
            y = Y(yv)
            self.create_line(L, y, L + pw, y, fill="#ececec")
            label = "%.6g" % (yv / scale)
            if label in ("-0", "-0.0"):
                label = "0"
            self.create_text(L - 6, y, text=u"%s %s%s" % (label, prefix, self.unit),
                             anchor="e", fill="#555555", font=("Segoe UI", 9))

        # time grid and labels (aligned to the clock)
        span = t1 - t0
        step = TIME_STEPS[-1]
        for s in TIME_STEPS:
            if span / s <= 7:
                step = s
                break
        wall_start, wall_end = self.wall0 + t0, self.wall0 + t1
        k = math.ceil(wall_start / step) * step
        while k <= wall_end:
            x = X(k - self.wall0)
            self.create_line(x, T, x, T + ph, fill="#ececec")
            if x + 32 <= w:
                self.create_text(x, T + ph + 14, text=self._time_label(k, step, span),
                                 fill="#555555", font=("Segoe UI", 9))
            k += step

        self.create_rectangle(L, T, L + pw, T + ph, outline="#bbbbbb")

        coords = []
        for t, v in zip(ts, vs):
            coords.append(X(t))
            coords.append(Y(v))
        if len(coords) >= 4:
            self.create_line(*coords, fill=self.LINE, width=2)
        x, y = coords[-2], coords[-1]
        self.create_oval(x - 3, y - 3, x + 3, y + 3, fill=self.LINE, outline=self.LINE)

        self.view = (t0, t1, L, pw, T, ph, y0, y1)
        self._draw_hover()

    def _on_motion(self, e):
        self.mouse = (e.x, e.y)
        self._draw_hover()

    def _on_leave(self, e):
        self.mouse = None
        self.delete("hover")

    def _draw_hover(self):
        self.delete("hover")
        if not self.view or not self.times or not self.mouse:
            return
        mx, my = self.mouse
        t0, t1, L, pw, T, ph, y0, y1 = self.view
        if mx < L or mx > L + pw or my < T or my > T + ph:
            return
        t = t0 + (mx - L) / pw * (t1 - t0)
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
        self.create_line(x, T, x, T + ph, fill="#999999", dash=(3, 3), tags="hover")
        self.create_oval(x - 4, y - 4, x + 4, y + 4, outline=self.LINE, width=2, tags="hover")
        text = u"%s\n%s" % (si_format(v, self.unit),
                            datetime.datetime.fromtimestamp(self.wall0 + tt).strftime("%Y-%m-%d %H:%M:%S"))
        anchor = "nw" if x < L + pw - 170 else "ne"
        dx = 10 if anchor == "nw" else -10
        item = self.create_text(x + dx, T + 8, text=text, anchor=anchor,
                                font=("Segoe UI", 9), fill="#222222", tags="hover")
        bx = self.bbox(item)
        if bx:
            bg = self.create_rectangle(bx[0] - 4, bx[1] - 3, bx[2] + 4, bx[3] + 3,
                                       fill="#ffffe8", outline="#bbbbbb", tags="hover")
            self.tag_lower(bg, item)


# --------------------------------------------------------------------------- naming dialog
class NamingDialog(object):
    """Settings window for how log files are named and where they go."""

    def __init__(self, app):
        self.app = app
        top = self.top = tk.Toplevel(app.root)
        top.title("Log file naming")
        top.transient(app.root)
        top.resizable(False, False)
        f = ttk.Frame(top, padding=12)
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
                  foreground="#666666").grid(row=2, column=1, columnspan=2, sticky="w", padx=6)

        ttk.Label(f, text="Date format").grid(row=3, column=0, sticky="w", pady=(10, 0))
        dc = ttk.Combobox(f, textvariable=self.date_var, state="readonly", width=18,
                          values=[n for n, _ in DATE_FORMATS])
        dc.grid(row=3, column=1, sticky="w", padx=6, pady=(10, 0))
        ttk.Label(f, text="Time format").grid(row=4, column=0, sticky="w", pady=(6, 0))
        tc = ttk.Combobox(f, textvariable=self.time_var, state="readonly", width=18,
                          values=[n for n, _ in TIME_FORMATS])
        tc.grid(row=4, column=1, sticky="w", padx=6, pady=(6, 0))

        ttk.Label(f, text="Example").grid(row=5, column=0, sticky="w", pady=(12, 0))
        ttk.Label(f, textvariable=self.preview, foreground="#1a5fb4",
                  font=("Segoe UI", 10, "bold")).grid(row=5, column=1, columnspan=2, sticky="w",
                                                      padx=6, pady=(12, 0))
        ttk.Label(f, text="If the file already exists, _2, _3... is added instead of overwriting.",
                  foreground="#666666").grid(row=6, column=1, columnspan=2, sticky="w", padx=6)

        b = ttk.Frame(f)
        b.grid(row=7, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(b, text="Reset to defaults", command=self.defaults).pack(side="left", padx=(0, 20))
        ttk.Button(b, text="Cancel", command=top.destroy).pack(side="left", padx=4)
        ttk.Button(b, text="Save", command=self.save).pack(side="left")

        for w in (pc, dc, tc):
            w.bind("<<ComboboxSelected>>", lambda e: self.refresh())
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
            messagebox.showerror("Folder not found", "That folder doesn't exist:\n" + n["folder"],
                                 parent=self.top)
            return
        if n["folder"] == self.app.script_dir:
            n["folder"] = ""
        self.app.naming = n
        self.app.save_settings()
        self.app.update_preview()
        self.top.destroy()


# --------------------------------------------------------------------------- main window
class App(object):
    def __init__(self, root):
        self.root = root
        root.title("Fluke 8808A Meter")
        root.geometry("1180x720")
        root.minsize(940, 640)

        self.script_dir = os.path.dirname(os.path.abspath(__file__))
        self.out_q = queue.Queue()
        self.worker = None
        self.connected = False
        self.mode = "ADC"

        self.port_var = tk.StringVar()
        self.baud_var = tk.StringVar(value="9600")
        self.speed_var = tk.StringVar(value="M")
        self.poll_var = tk.StringVar(value="0.5")
        self.status_var = tk.StringVar(value="Not connected")
        self.log_name_var = tk.StringVar()
        self.preview_var = tk.StringVar()
        self.current_log_path = None
        self.last_log_path = None
        self.naming = dict(NAMING_DEFAULTS)
        self.log_every_var = tk.StringVar(value="Every reading")
        self.stop_after_var = tk.StringVar()
        self.log_status_var = tk.StringVar(value="Not logging")
        self.window_var = tk.StringVar(value="5 min")

        self.log_file = None
        self.log_writer = None
        self.log_rows = 0
        self.log_wall0 = None
        self.last_log_wall = None

        self.reset_stats()
        self.load_settings()
        self.build_ui()
        self.refresh_ports()
        self.update_preview()
        self.show_mode()

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll_queue)
        root.after(500, self.tick)
        if serial is None:
            messagebox.showerror(
                "pyserial missing",
                "This Python can't load pyserial:\n%s\n\n"
                "Python running this app:\n%s  (version %s)\n\n"
                "To install pyserial for this exact Python, run in Command Prompt:\n"
                "\"%s\" -m pip install pyserial\n\n"
                "Or start the app with:  py fluke8808a_gui.py"
                % (SERIAL_ERROR, sys.executable, sys.version.split()[0], sys.executable))

    # ---------------- layout
    def build_ui(self):
        root = self.root
        style = ttk.Style()
        try:
            style.configure("Big.TButton", font=("Segoe UI", 10, "bold"))
        except tk.TclError:
            pass

        top = ttk.Frame(root, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Port").pack(side="left")
        self.port_box = ttk.Combobox(top, textvariable=self.port_var, width=10)
        self.port_box.pack(side="left", padx=(4, 2))
        ttk.Button(top, text="Refresh", width=8, command=self.refresh_ports).pack(side="left")
        ttk.Label(top, text="Baud").pack(side="left", padx=(12, 4))
        ttk.Combobox(top, textvariable=self.baud_var, width=7, state="readonly",
                     values=["1200", "2400", "4800", "9600", "19200"]).pack(side="left")
        self.connect_btn = ttk.Button(top, text="Connect", width=12, style="Big.TButton",
                                      command=self.toggle_connect)
        self.connect_btn.pack(side="left", padx=12)
        self.status_label = ttk.Label(top, textvariable=self.status_var, foreground="#555555")
        self.status_label.pack(side="left", fill="x", expand=True)

        body = ttk.Frame(root, padding=(10, 0, 10, 10))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="y")
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))

        # reading display
        rd = self.panel = tk.Frame(left, bg=PANEL_BG, padx=14, pady=6)
        rd.pack(fill="x")
        self.mode_label = tk.Label(rd, text="", bg=PANEL_BG, fg="#8fb8ff",
                                   font=("Segoe UI", 12, "bold"), anchor="w")
        self.mode_label.pack(fill="x")
        self.reading_label = tk.Label(rd, text="----", bg=PANEL_BG, fg="#7CFC00",
                                      font=("Consolas", 32, "bold"), anchor="e", width=13)
        self.reading_label.pack(fill="x")
        self.reading_time = tk.Label(rd, text="", bg=PANEL_BG, fg="#8a8a8a",
                                     font=("Segoe UI", 9), anchor="e")
        self.reading_time.pack(fill="x")

        # mode buttons
        mf = ttk.LabelFrame(left, text="Mode", padding=6)
        mf.pack(fill="x", pady=(8, 0))
        self.mode_buttons = {}
        for i, (cmd, name, unit) in enumerate(MODES):
            b = tk.Button(mf, text=name, width=14, pady=3, relief="groove", bd=2,
                          font=("Segoe UI", 10), cursor="hand2",
                          command=lambda c=cmd: self.on_mode_button(c))
            b.grid(row=i // 2, column=i % 2, padx=3, pady=2, sticky="ew")
            self.mode_buttons[cmd] = b
        mf.columnconfigure(0, weight=1)
        mf.columnconfigure(1, weight=1)

        # speed and polling
        sf = ttk.LabelFrame(left, text="Meter speed  (slow = most precise)", padding=6)
        sf.pack(fill="x", pady=(8, 0))
        srow = ttk.Frame(sf)
        srow.pack(fill="x")
        self.speed_buttons = []
        for code, label in SPEEDS:
            rb = ttk.Radiobutton(srow, text=label, value=code, variable=self.speed_var,
                                 command=self.on_speed)
            rb.pack(side="left", padx=(0, 12))
            self.speed_buttons.append(rb)
        self.speed_note = ttk.Label(srow, text="", foreground="#777777")
        self.speed_note.pack(side="left")
        row = ttk.Frame(sf)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="Read every (seconds)").pack(side="left")
        pb = ttk.Combobox(row, textvariable=self.poll_var, values=POLL_CHOICES, width=6)
        pb.pack(side="left", padx=6)
        pb.bind("<<ComboboxSelected>>", lambda e: self.on_poll())
        pb.bind("<Return>", lambda e: self.on_poll())
        pb.bind("<FocusOut>", lambda e: self.on_poll())

        # stats
        st = ttk.LabelFrame(left, text="Statistics (this mode)", padding=6)
        st.pack(fill="x", pady=(8, 0))
        self.stat_labels = {}
        for i, key in enumerate(("Min", "Max", "Average", "Readings")):
            ttk.Label(st, text=key + ":").grid(row=i // 2, column=(i % 2) * 2, sticky="w", padx=(0, 4))
            lab = ttk.Label(st, text="-", width=13, font=("Consolas", 10))
            lab.grid(row=i // 2, column=(i % 2) * 2 + 1, sticky="w")
            self.stat_labels[key] = lab
        ttk.Button(st, text="Reset", width=7, command=self.on_reset_stats).grid(
            row=0, column=4, rowspan=2, sticky="e", padx=(8, 0))
        st.columnconfigure(4, weight=1)

        # logging
        lf = ttk.LabelFrame(left, text="Logging to CSV", padding=6)
        lf.pack(fill="x", pady=(8, 0))
        ttk.Label(lf, text="Name").grid(row=0, column=0, sticky="w")
        name_entry = ttk.Entry(lf, textvariable=self.log_name_var, width=22)
        name_entry.grid(row=0, column=1, sticky="ew", padx=4)
        name_entry.bind("<KeyRelease>", lambda e: self.update_preview())
        ttk.Button(lf, text="Naming...", width=9, command=self.open_naming_dialog).grid(row=0, column=2)
        ttk.Label(lf, textvariable=self.preview_var, foreground="#1a5fb4").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))
        ttk.Label(lf, text="Save every (s)").grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Combobox(lf, textvariable=self.log_every_var, values=LOG_CHOICES, width=14).grid(
            row=2, column=1, sticky="w", padx=4, pady=(4, 0))
        ttk.Label(lf, text="Stop after (hours)").grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(lf, textvariable=self.stop_after_var, width=8).grid(
            row=3, column=1, sticky="w", padx=4, pady=(4, 0))
        ttk.Label(lf, text="blank = no limit", foreground="#777777").grid(
            row=3, column=1, columnspan=2, sticky="e", pady=(4, 0))
        btns = ttk.Frame(lf)
        btns.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.log_btn = ttk.Button(btns, text="Start logging", width=14, style="Big.TButton",
                                  command=self.toggle_logging)
        self.log_btn.pack(side="left")
        ttk.Button(btns, text="Open file", command=self.on_open_file).pack(side="left", padx=6)
        ttk.Button(btns, text="Open folder", command=self.on_open_folder).pack(side="left")
        ttk.Label(lf, textvariable=self.log_status_var, foreground="#444444",
                  wraplength=320, justify="left").grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))
        lf.columnconfigure(1, weight=1)

        # graph
        gt = ttk.Frame(right)
        gt.pack(fill="x", pady=(0, 6))
        ttk.Label(gt, text="Show last").pack(side="left")
        wb = ttk.Combobox(gt, textvariable=self.window_var, state="readonly", width=9,
                          values=[n for n, _ in WINDOW_CHOICES])
        wb.pack(side="left", padx=6)
        wb.bind("<<ComboboxSelected>>", lambda e: self.on_window())
        ttk.Button(gt, text="Clear graph", command=self.on_clear_graph).pack(side="left", padx=6)
        ttk.Label(gt, text="Hover over the graph to see a reading's value and time",
                  foreground="#777777").pack(side="right")
        self.graph = Graph(right)
        self.graph.pack(fill="both", expand=True)

    # ---------------- connection
    def refresh_ports(self):
        ports = []
        if list_ports is not None:
            try:
                ports = sorted(p.device for p in list_ports.comports())
            except Exception:
                ports = []
        self.port_box["values"] = ports
        current = self.port_var.get()
        if current and current in ports:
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
        self.worker = MeterWorker(port, int(self.baud_var.get()), self.mode,
                                  self.speed_var.get(), self.get_poll(), self.out_q)
        self.worker.start()
        self.connect_btn.config(text="Disconnect")
        self.status_var.set("Connecting to %s..." % port)

    def get_poll(self):
        try:
            v = float(self.poll_var.get())
        except ValueError:
            v = 0.5
            self.poll_var.set("0.5")
        return max(0.05, v)

    # ---------------- controls
    def on_mode_button(self, mode):
        if mode == self.mode:
            return
        if (mode in CURRENT_MODES) != (self.mode in CURRENT_MODES):
            jack = "an amps jack (mA up to 200 mA, 10 A above that)" if mode in CURRENT_MODES \
                else "the V / " + OHM + " jack"
            ok = messagebox.askokcancel(
                "Move the red test lead",
                u"Switching to %s.\n\nMove the red test lead to %s.\n\n"
                u"The meter can't move the lead for you. A lead left in an amps jack "
                u"shorts whatever it touches and can blow the fuse." % (MODE_NAMES[mode], jack))
            if not ok:
                return
        self.mode = mode
        if self.worker is not None:
            self.worker.cmd_q.put(("mode", mode))
        self.show_mode()
        self.reading_label.config(text="----")
        self.reset_stats()
        self.update_stats()
        self.graph.clear(MODE_UNITS[mode], MODE_NAMES[mode])

    def set_panel(self, color):
        for w in (self.panel, self.mode_label, self.reading_label, self.reading_time):
            w.config(bg=color)
        self.reading_time.config(fg="#d8ffd8" if color != PANEL_BG else "#8a8a8a")
        self.mode_label.config(fg="white" if color != PANEL_BG else "#8fb8ff")

    def show_mode(self):
        self.set_panel(PANEL_BG)
        fixed = self.mode in FIXED_RATE_MODES
        for rb in self.speed_buttons:
            rb.config(state="disabled" if fixed else "normal")
        self.speed_note.config(text="fixed in this mode" if fixed else "")
        self.mode_label.config(text=MODE_NAMES[self.mode])
        for cmd, b in self.mode_buttons.items():
            if cmd == self.mode:
                b.config(bg="#1f6fd1", fg="white", activebackground="#1a5fb4",
                         activeforeground="white", relief="sunken")
            else:
                b.config(bg="#ececec", fg="#222222", activebackground="#dcdcdc",
                         activeforeground="#222222", relief="groove")
        self.graph.unit = MODE_UNITS[self.mode]
        self.graph.title = MODE_NAMES[self.mode]
        self.graph.dirty = True

    def on_speed(self):
        if self.worker is not None:
            self.worker.cmd_q.put(("rate", self.speed_var.get()))

    def on_poll(self):
        v = self.get_poll()
        if self.worker is not None:
            self.worker.interval = v

    def on_window(self):
        name = self.window_var.get()
        for n, secs in WINDOW_CHOICES:
            if n == name:
                self.graph.window = secs
        self.graph.redraw()

    def on_clear_graph(self):
        self.graph.clear(MODE_UNITS[self.mode], MODE_NAMES[self.mode])
        self.graph.redraw()

    # ---------------- stats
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
        self.stat_labels["Min"].config(text=si_format(self.st_min, unit))
        self.stat_labels["Max"].config(text=si_format(self.st_max, unit))
        avg = self.st_sum / self.st_n if self.st_n else None
        self.stat_labels["Average"].config(text=si_format(avg, unit))
        self.stat_labels["Readings"].config(text="{:,}".format(self.st_n))

    # ---------------- logging
    # ---- naming and settings
    def log_folder(self):
        folder = self.naming.get("folder") or self.script_dir
        return folder if os.path.isdir(folder) else self.script_dir

    def make_log_name(self, naming=None, name=None, when=None):
        naming = naming or self.naming
        return build_log_name(naming["pattern"],
                              self.log_name_var.get() if name is None else name,
                              naming["date_fmt"], naming["time_fmt"], self.mode,
                              when or datetime.datetime.now())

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

    def load_settings(self):
        path = os.path.join(self.script_dir, SETTINGS_FILE)
        try:
            with open(path) as f:
                data = json.load(f)
        except Exception:
            return
        for k in NAMING_DEFAULTS:
            if k in data:
                self.naming[k] = data[k]
        for key, var in (("name", self.log_name_var), ("port", self.port_var),
                         ("log_every", self.log_every_var), ("stop_after", self.stop_after_var),
                         ("speed", self.speed_var), ("poll", self.poll_var)):
            if key in data:
                var.set(data[key])

    def save_settings(self):
        data = dict(self.naming)
        data.update({"name": self.log_name_var.get(), "port": self.port_var.get(),
                     "log_every": self.log_every_var.get(), "stop_after": self.stop_after_var.get(),
                     "speed": self.speed_var.get(), "poll": self.poll_var.get()})
        try:
            with open(os.path.join(self.script_dir, SETTINGS_FILE), "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def open_naming_dialog(self):
        NamingDialog(self)

    def toggle_logging(self):
        if self.log_file is not None:
            self.stop_logging()
        else:
            self.start_logging()

    def start_logging(self):
        path = self.unique_path(self.make_log_name())
        try:
            self.log_every = self.parse_log_every()
            self.stop_after = self.parse_stop_after()
        except ValueError as e:
            messagebox.showerror("Check the logging settings", str(e))
            return
        try:
            self.log_file = open_csv(path)
        except (IOError, OSError) as e:
            messagebox.showerror("Can't open file", str(e))
            return
        self.current_log_path = path
        self.save_settings()
        self.preview_var.set("File: " + os.path.basename(path))
        self.log_writer = csv.writer(self.log_file)
        self.log_writer.writerow(["timestamp", "elapsed_s", "mode", "value", "unit"])
        self.log_rows = 0
        self.log_wall0 = time.time()
        self.last_log_wall = None
        self.log_btn.config(text="Stop logging")
        self.update_log_status()

    def parse_log_every(self):
        s = self.log_every_var.get().strip()
        if not s or s.lower().startswith("every"):
            return 0.0
        try:
            return max(0.0, float(s))
        except ValueError:
            raise ValueError("'Save every' must be a number of seconds, or 'Every reading'.")

    def parse_stop_after(self):
        s = self.stop_after_var.get().strip()
        if not s:
            return None
        try:
            v = float(s)
        except ValueError:
            raise ValueError("'Stop after' must be a number of hours, or left blank.")
        return v if v > 0 else None

    def log_reading(self, wall, value, mode):
        if self.log_file is None or wall < self.log_wall0:
            return
        if self.last_log_wall is not None and wall - self.last_log_wall < self.log_every - 1e-6:
            return
        self.last_log_wall = wall
        unit = MODE_UNITS[mode]
        val = "OL" if abs(value) >= OVERLOAD else "%.7g" % value
        stamp = datetime.datetime.fromtimestamp(wall).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        row = [stamp, "%.3f" % (wall - self.log_wall0), mode, val,
               unit.encode("utf-8") if PY2 else unit]
        try:
            self.log_writer.writerow(row)
            self.log_file.flush()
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
        path = self.current_log_path
        try:
            self.log_file.close()
        except Exception:
            pass
        self.log_file = None
        self.log_writer = None
        self.log_btn.config(text="Start logging")
        self.log_status_var.set(prefix + "Saved {:,} rows to {}".format(self.log_rows, os.path.basename(path)))
        self.last_log_path = path
        self.current_log_path = None
        self.update_preview()

    def update_log_status(self):
        if self.log_file is None:
            return
        try:
            size = self.log_file.tell()
        except Exception:
            size = 0
        text = "Logging: {:,} rows  |  {}  |  {}".format(
            self.log_rows, fmt_size(size), fmt_duration(time.time() - self.log_wall0))
        if self.stop_after:
            left = self.stop_after * 3600 - (time.time() - self.log_wall0)
            text += "  |  stops in " + fmt_duration(max(0, left))
        if not self.connected:
            text += "\n(not connected - no readings coming in)"
        self.log_status_var.set(text)

    def on_open_file(self):
        path = self.current_log_path or self.last_log_path
        if path and os.path.exists(path):
            open_with_default_app(path)
        else:
            messagebox.showinfo("No file yet", "Start logging first.")

    def on_open_folder(self):
        open_with_default_app(self.log_folder())

    # ---------------- message pump
    def poll_queue(self):
        try:
            while True:
                msg = self.out_q.get_nowait()
                self.handle(msg)
        except queue.Empty:
            pass
        self.root.after(100, self.poll_queue)

    def handle(self, msg):
        kind = msg[0]
        if kind == "reading":
            _, wall, elapsed, value, mode = msg
            if mode != self.mode:
                return              # reading from before a mode switch
            unit = MODE_UNITS[mode]
            over = abs(value) >= OVERLOAD
            if mode == "CONT":
                beep = (not over) and value < CONT_THRESHOLD
                self.set_panel(PANEL_BEEP_BG if beep else PANEL_BG)
                self.mode_label.config(text="Continuity  -  CONNECTED" if beep else "Continuity  -  OPEN")
                self.reading_label.config(text="OPEN" if over else si_format(value, unit),
                                          fg="white" if beep else "#7CFC00")
            else:
                self.reading_label.config(text=si_format(value, unit),
                                          fg="#ff6b6b" if over else "#7CFC00")
            self.reading_time.config(text=datetime.datetime.fromtimestamp(wall).strftime("%H:%M:%S"))
            if abs(value) < OVERLOAD:
                self.st_n += 1
                self.st_sum += value
                self.st_min = value if self.st_min is None else min(self.st_min, value)
                self.st_max = value if self.st_max is None else max(self.st_max, value)
                self.graph.add(elapsed, value, wall)
            self.log_reading(wall, value, mode)
            self.check_stop_after()
        elif kind == "connected":
            self.connected = True
            self.status_var.set("Connected" + (": " + msg[1] if msg[1] else ""))
        elif kind == "warn":
            self.status_var.set(msg[1])
        elif kind == "error":
            self.status_var.set("Error: " + msg[1].split("\n")[0])
            messagebox.showerror("Meter", msg[1])
        elif kind == "disconnected":
            self.connected = False
            self.worker = None
            self.connect_btn.config(text="Connect", state="normal")
            if not self.status_var.get().startswith("Error"):
                self.status_var.set("Not connected")
            self.reading_label.config(text="----", fg="#7CFC00")
            self.show_mode()

    def tick(self):
        self.update_preview()
        self.update_stats()
        self.update_log_status()
        if self.graph.dirty:
            self.graph.redraw()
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
