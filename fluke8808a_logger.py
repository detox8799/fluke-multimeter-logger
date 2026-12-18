"""
Log DC current (amps) from a Fluke 8808A over RS-232 to a CSV file.
Works with old and new Python (2.7 and 3.x).

Run from Command Prompt in this folder:
    py -m pip install pyserial      (once)
    py fluke8808a_logger.py
Press Ctrl+C to stop. Readings are saved to the CSV as they come in.
"""
from __future__ import print_function

import csv
import datetime
import sys
import time

import serial  # pyserial

# ---- Settings you may want to change ---------------------------------------
PORT = "COM7"          # your serial port
BAUD = 9600            # must match the meter (factory default is 9600)
INTERVAL_S = 0.5       # seconds between readings
SPEED = "M"            # meter reading speed: S = slow/most precise, M = medium, F = fast
RANGE = None           # None = autorange. Or 1-6 for 200uA, 2mA, 20mA, 200mA, 2A, 10A
FUNCTION = "ADC"       # "ADC" = DC amps, "AAC" = AC amps
OUTFILE = "amp_log_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + ".csv"
# -----------------------------------------------------------------------------

PY2 = sys.version_info[0] == 2
clock = getattr(time, "monotonic", time.time)


def read_prompt(ser):
    """Read bytes until the meter's prompt character '>' (or timeout)."""
    buf = b""
    while True:
        c = ser.read(1)
        if not c:            # timed out
            return buf
        buf += c
        if c == b">":
            return buf


def send(ser, command):
    """Send one command and return the meter's reply (text before its prompt).

    The 8808A ends every reply with a prompt:
      =>  OK     ?>  command not understood     !>  command could not be carried out
    """
    ser.reset_input_buffer()                       # drop leftover CR/LF from last reply
    ser.write((command + "\r\n").encode("ascii"))
    raw = read_prompt(ser).decode("ascii", "ignore")
    if not raw.endswith(">"):
        raise RuntimeError("No reply to %r. Check cable (null-modem), COM port and baud rate." % command)
    if raw.endswith("?>"):
        raise RuntimeError("Meter did not understand %r" % command)
    if raw.endswith("!>"):
        raise RuntimeError("Meter could not execute %r" % command)
    return raw[:-2].strip()


def open_csv(path):
    if PY2:
        return open(path, "wb")
    return open(path, "w", newline="")


def main():
    try:
        ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=3)
    except serial.SerialException as e:
        sys.exit("Could not open %s: %s" % (PORT, e))

    try:
        send(ser, "REMS")            # remote mode, front panel still usable
        send(ser, FUNCTION)          # DC (or AC) current on the primary display
        if RANGE is not None:
            send(ser, "RANGE %d" % RANGE)
        send(ser, "RATE " + SPEED)
        send(ser, "FORMAT 1")        # numbers only, no units in the reply
        send(ser, "TRIGGER 1")       # internal (continuous) triggering

        print("Logging %s from %s every %ss to %s. Ctrl+C to stop." % (FUNCTION, PORT, INTERVAL_S, OUTFILE))
        f = open_csv(OUTFILE)
        writer = csv.writer(f)
        writer.writerow(["timestamp", "elapsed_s", "amps"])
        start = clock()
        try:
            while True:
                t0 = clock()
                reply = send(ser, "MEAS1?")
                try:
                    amps = float(reply.split()[-1])
                except (ValueError, IndexError):
                    print("Skipped unreadable reply: %r" % reply)
                    continue
                now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                writer.writerow([now, "%.3f" % (t0 - start), amps])
                f.flush()
                print("%s  %+.6e A" % (now, amps))
                wait = INTERVAL_S - (clock() - t0)
                if wait > 0:
                    time.sleep(wait)
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            f.close()
            try:
                send(ser, "LOCS")    # hand control back to the front panel
            except Exception:
                pass
        print("Saved to " + OUTFILE)
    except RuntimeError as e:
        print("Error: %s" % e)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
