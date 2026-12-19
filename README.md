# Fluke 8808A logger

Read, graph and log measurements from a **Fluke 8808A** bench multimeter over its RS-232 port.

![screenshot](screenshot.png)

## Download (no Python needed)

Get **`Fluke 8808A Meter.exe`** from the [Releases](../../releases) page, or from the latest run on the [Actions](../../actions) tab (open the run, then download *Fluke-8808A-Meter-exe* under Artifacts). Put it in any folder and double-click it. Settings and logs are saved next to the .exe.

Windows may show "Windows protected your PC" the first time, because the app isn't code-signed: click **More info → Run anyway**.

To build it yourself, double-click **`build_exe.bat`** (needs Python on the PC that builds it). The app appears in the `dist` folder.

## Files

| File | What it is |
|---|---|
| `fluke8808a_gui.py` | Desktop app: live reading, mode buttons, graph, min/max/average, CSV logging |
| `fluke8808a_logger.py` | Minimal command-line logger: DC amps to CSV |
| `build_exe.bat` | Builds the stand-alone `Fluke 8808A Meter.exe` |
| `fluke8808a.ico` | App icon |

Both need Python 3.8 or newer and [pyserial](https://pypi.org/project/pyserial/).

## Setup

1. **Cable:** a USB-to-RS232 adapter, then a **null-modem** cable (or null-modem adapter) to the meter's rear DB-9 port. A straight-through cable will not work.
2. **Meter RS-232 settings:** 19200 baud (the app's default; 9600 also works) (SHIFT, then PRINT/BAUD; RANGE confirms, hold RANGE to save), 8 data bits, no parity, echo off, print-only rate 0. Set the same baud in the app.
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

## Battery testing tips

- Use the **mA** jack for devices under 200 mA and lock the range (e.g. 200 mA) so autoranging can't drop spikes or disturb the device.
- Set the meter and app to **19200 baud**, speed **Fast**, read every **Fastest**.
- The meter is precise but not fast: spikes shorter than a few milliseconds can be averaged or fall between readings. For millisecond-level current profiling use a dedicated tool (e.g. Nordic PPK2, Joulescope, Otii).

## Command-line logger

Edit `PORT`, `INTERVAL_S` and `FUNCTION` at the top of `fluke8808a_logger.py`, then run `py fluke8808a_logger.py`. Press Ctrl+C to stop.

## Meter commands used

`*IDN?`, `REMS` / `LOCS` (remote / local), `VDC` `VAC` `ADC` `AAC` `OHMS` `FREQ` (function), `RATE S|M|F`, `FORMAT 1`, `TRIGGER 1`, `MEAS1?`. Every reply ends with `=>` (OK), `?>` (command not understood) or `!>` (command could not be carried out).
