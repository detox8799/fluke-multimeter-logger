# Fluke 8808A logger

Read, graph and log measurements from a **Fluke 8808A** bench multimeter, and many other RS-232, USB and LAN multimeters.

> [!WARNING]
> **Only tested on the Fluke 8808A.** Support for every other meter listed below was written from the manufacturer's documentation and checked against simulated meters, but **has not been tested on real hardware**. Compare the first readings with the meter's own display. If something doesn't work, please open an issue with the meter model and the message shown in the app.

![screenshot](screenshot.png)

## Download (no Python needed)

Get **`Fluke 8808A Meter.exe`** from the [Releases](../../releases/latest) page (it is rebuilt automatically on every update). Put it in any folder and double-click it. Settings and logs are saved next to the .exe.

Windows may show "Windows protected your PC" the first time, because the app isn't code-signed: click **More info → Run anyway**.

To build it yourself, double-click **`build_exe.bat`** (needs Python on the PC that builds it). The app appears in the `dist` folder.

## Files

| File | What it is |
|---|---|
| `fluke8808a_gui.py` | Desktop app: live reading, mode buttons, graph, min/max/average, CSV logging |
| `fluke8808a_logger.py` | Minimal command-line logger: DC amps to CSV (Fluke 8808A only) |
| `build_exe.bat` | Builds the stand-alone `Fluke 8808A Meter.exe` |
| `fluke8808a.ico` | App icon |

Both need Python 3.8 or newer and [pyserial](https://pypi.org/project/pyserial/). USB/LAN meters also need [PyVISA](https://pypi.org/project/PyVISA/) and pyvisa-py (`py -m pip install pyvisa pyvisa-py`); the .exe already includes them.

## Supported meters

| Meter | Connection | Control from the app | Status |
|---|---|---|---|
| **Fluke 8808A** | RS-232 | Full | **Tested** |
| Fluke 45 | RS-232 | Full | Untested |
| Fluke 8845A / 8846A, Tektronix DMM4040 / DMM4050 (SCPI mode) | RS-232, LAN | Full | Untested |
| Keysight / Agilent / HP 34401A | RS-232 | Full | Untested |
| Keysight 34410A / 34411A, 34460A / 34461A / 34465A / 34470A | USB, LAN | Full | Untested |
| Keithley 2000 / 2010 / 2015 / 2016 | RS-232, GPIB* | Full | Untested |
| Keithley 2100 / 2110 | USB | Full | Untested |
| Siglent SDM3045X / SDM3055 / SDM3065X | USB, LAN | Full | Untested |
| Rigol DM3058 / DM3058E / DM3068 | RS-232, USB | Full (range lock: DC V, DC A) | Untested |
| Owon XDM1041 / XDM1241 / XDM2041 (also Multicomp Pro MP730424, PeakTech 4094/4096) | USB (virtual COM port) | Mode and speed; auto range | Untested |
| Fluke 287 / 289 | IR USB cable | Read-only (use the dial) | Untested |
| UNI-T UT61E and other ES51922-based meters | UT-D04 USB / RS-232 cable | Read-only (use the dial) | Untested |
| Other SCPI meters (`CONF:<function>` / `READ?`) | RS-232, USB, LAN | Mode and speed; auto range | Untested |

\* GPIB through a VISA address (needs a GPIB adapter and NI-VISA or Keysight IO Libraries).

**Connections**
- **RS-232 / USB-serial**: pick the COM port. Pick the meter first: the app fills in its usual serial settings (baud, data bits, parity, stop bits, handshake, line ending), which you can change under **Settings...**.
- **USB (USB-TMC)**: install the free **NI-VISA** or **Keysight IO Libraries Suite**, then pick the meter's `USB0::...` address from the Port list.
- **LAN**: type the address into Port, e.g. `TCPIP::192.168.1.50::INSTR`. No extra software needed.



1. **Cable:** a USB-to-RS232 adapter, then a **null-modem** cable (or null-modem adapter) to the meter's rear DB-9 port. A straight-through cable will not work.
2. **Meter RS-232 settings:** 19200 baud (the app's default; 9600 also works) (SHIFT, then PRINT/BAUD; RANGE confirms, hold RANGE to save), 8 data bits, no parity, echo off, print-only rate 0. Set the same baud in the app.
3. **Install pyserial** (and PyVISA for USB/LAN meters):
   ```
   py -m pip install pyserial pyvisa pyvisa-py
   ```
4. **Run:**
   ```
   py fluke8808a_gui.py
   ```
   On Windows you can also double-click `Start Fluke 8808A.bat`, which starts the app with the same Python as `py`.
   Pick your **Meter**, then its COM port (Windows Device Manager → Ports) or USB/LAN address, and click **Connect**.

## App features

- **Two testing modes**, switched at the top of the window:
  - **General**: every meter mode, with min / max / average / readings in a row under the graph.
  - **Battery test**: locked to DC Amps, adds the battery panel and shutoff detection; **Start battery test** resets the battery count and starts the log together, and the log gets mAh used and battery % columns.
- **Dark neon interface**: big live reading with a segmented bar showing how much of the meter's range is in use.
- **Mode buttons**: DC volts, AC volts, DC amps, AC amps, resistance, frequency, continuity, diode. When switching between amps and non-amps modes, a reminder pops up to move the red test lead. Continuity turns the reading panel green under 20 Ω, the same point at which the meter beeps.
- **Measurement**: meter speed (slow / medium / fast), **range lock** (recommended for battery tests, so autoranging can't miss spikes), and read interval down to *Fastest* (as fast as the serial link allows, roughly 25-40 readings/s at 19200 baud).
- **Graph**: drag to move back in time, mouse wheel to zoom, scrollbar, **LIVE** button to return to the newest readings, hover for exact value and time. Zoomed out, every pixel shows the lowest and highest reading in it, so short spikes never disappear. Keeps up to 10 million points (60+ hours at full speed); beyond that it thins the oldest data while keeping every peak. Markers show disconnects, reconnects, low battery and device shutoff.
- **Open log**: load an earlier CSV and browse it the same way.
- **Battery panel** (DC Amps): % left with a battery graphic, mAh and Wh used and left. **Charging** (negative current) adds charge back, up to 100%: the panel turns blue and shows charge added, time to full and when it'll be full. A *Current direction* setting handles leads wired the other way round. Also average and recent current, time left and estimated empty time. **Battery settings** (capacity, nominal voltage, starting charge, usable capacity, warning level, shutoff detection) are saved as named profiles. **Shutoff detection** spots when the device stops drawing current, records the runtime and mAh delivered, and can stop logging.
- **CSV logging**: by default one row per second with average, minimum, maximum, sample count, mAh used and battery %, so spikes show in the max column while a 60-hour file stays around 10 MB. Choose *Every reading* to save each raw reading instead. Optional *Stop after N hours*.
- **Log file naming**: type a **Name** (e.g. `PSU test`) and it's combined with the date and time, e.g. `PSU test_12-18-2026_14-30-05.csv`. The **Naming...** window sets:
  - the pattern, using `{name}`, `{date}`, `{time}` and `{mode}` plus any text you like (e.g. `PSU-{name}-{date}`)
  - date format: MM-DD-YYYY, DD-MM-YYYY, YYYY-MM-DD, MM-DD-YY, DD-MM-YY, YYYYMMDD or Mon-DD-YYYY
  - time format: 24-hour, AM/PM, or none
  - the folder logs are saved in

  Existing files are never overwritten: `_2`, `_3`... is added instead. Settings are remembered in `fluke8808a_settings.json` next to the app.

## Built-in battery profiles

Pick one under **Battery test → Battery settings → Profile**. Values come from the makers' datasheets.

| Profile | Capacity (typ / min) | Usable set to | Max discharge | Max charge | Cut-off |
|---|---|---|---|---|---|
| GEB623450 1300mAh Li-po | 1300 / 1230 mAh | 95% | 1300 mA (1C) | 1300 mA (1C) | 3.0 V |
| KAYO KPL623450 1300mAh Li-po | 1300 / 1200 mAh | 92% | 1300 mA (1C) | 1300 mA (1C) | 3.0 V |

If the measured current goes above the profile's max discharge or max charge current, the app beeps, shows a warning and puts a red marker on the graph. Set either limit to 0 to turn the check off. Built-in profiles can't be changed or deleted, but you can save an edited copy under a new name.

## Battery testing tips

- Use the **mA** jack for devices under 200 mA and lock the range (e.g. 200 mA) so autoranging can't drop spikes or disturb the device.
- Set the meter and app to **19200 baud**, speed **Fast**, read every **Fastest**.
- The meter is precise but not fast: spikes shorter than a few milliseconds can be averaged or fall between readings. For millisecond-level current profiling use a dedicated tool (e.g. Nordic PPK2, Joulescope, Otii).

## Command-line logger

Edit `PORT`, `INTERVAL_S` and `FUNCTION` at the top of `fluke8808a_logger.py`, then run `py fluke8808a_logger.py`. Press Ctrl+C to stop.

## Meter commands used

`*IDN?`, `REMS` / `LOCS` (remote / local), `VDC` `VAC` `ADC` `AAC` `OHMS` `FREQ` (function), `RATE S|M|F`, `FORMAT 1`, `TRIGGER 1`, `MEAS1?`. Every reply ends with `=>` (OK), `?>` (command not understood) or `!>` (command could not be carried out).
