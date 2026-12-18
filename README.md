# Fluke 8808A logger

Read, graph and log measurements from a **Fluke 8808A** bench multimeter over its RS-232 port.

![screenshot](screenshot.png)

## Files

| File | What it is |
|---|---|
| `fluke8808a_gui.py` | Desktop app: live reading, mode buttons, graph, min/max/average, CSV logging |
| `fluke8808a_logger.py` | Minimal command-line logger: DC amps to CSV |

Both work with Python 2.7 and 3.x and need only [pyserial](https://pypi.org/project/pyserial/).

## Setup

1. **Cable:** a USB-to-RS232 adapter, then a **null-modem** cable (or null-modem adapter) to the meter's rear DB-9 port. A straight-through cable will not work.
2. **Meter RS-232 settings:** 9600 baud, 8 data bits, no parity, echo off, print-only rate 0.
3. **Install pyserial:**
   ```
   py -m pip install pyserial
   ```
4. **Run:**
   ```
   py fluke8808a_gui.py
   ```
   On Windows you can also double-click `Start Fluke 8808A.bat`, which starts the app with the same Python as `py`.
   Pick the adapter's COM port (Windows Device Manager → Ports) and click **Connect**.

## App features

- Mode buttons: DC volts, AC volts, DC amps, AC amps, resistance, frequency, continuity, diode.
- Continuity: the reading panel turns green whenever there is continuity (under 20 Ω, the same point at which the meter beeps). When switching between amps and non-amps modes, a reminder pops up to move the red test lead. The meter can't move the lead for you.
- Meter speed (slow / medium / fast) and read interval.
- Live graph with a selectable time window (30 s to 24 h, or all). Hover to see any reading's value and time.
- CSV logging with **Save every N seconds** and **Stop after N hours**. Each row has a timestamp, elapsed seconds, mode, value and unit.
- Log file naming: type a **Name** (e.g. `PSU test`) and it's combined with the date and time, e.g. `PSU test_12-18-2026_14-30-05.csv`. The **Naming...** window sets:
  - the pattern, using `{name}`, `{date}`, `{time}` and `{mode}` plus any text you like (e.g. `PSU-{name}-{date}`)
  - date format: MM-DD-YYYY, DD-MM-YYYY, YYYY-MM-DD, MM-DD-YY, DD-MM-YY, YYYYMMDD or Mon-DD-YYYY
  - time format: 24-hour, AM/PM, or none
  - the folder logs are saved in

  Existing files are never overwritten: `_2`, `_3`... is added instead. Settings are remembered in `fluke8808a_settings.json` next to the app.

## Command-line logger

Edit `PORT`, `INTERVAL_S` and `FUNCTION` at the top of `fluke8808a_logger.py`, then run `py fluke8808a_logger.py`. Press Ctrl+C to stop.

## Meter commands used

`*IDN?`, `REMS` / `LOCS` (remote / local), `VDC` `VAC` `ADC` `AAC` `OHMS` `FREQ` (function), `RATE S|M|F`, `FORMAT 1`, `TRIGGER 1`, `MEAS1?`. Every reply ends with `=>` (OK), `?>` (command not understood) or `!>` (command could not be carried out).
