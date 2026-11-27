# dsp-ui — a web dashboard for the ALIENTEK DP100 bench power supply

One page, served locally, that replaces the DP100's thumbnail display and
three-button interface with a full readout and control surface over USB.

![Dashboard](docs-screenshot.png)

## What it does

- **Live readout** — output volts, amps, input volts, internal temperature.
- **Setpoints in real units** — volts and amps, applied with an explicit
  Apply button. The fields lock while the output is on.
- **Slide-to-confirm output switch** — a full drag turns the output on,
  a single click turns it off. Enter or End works from the keyboard, so a
  drag is never the only way (WCAG 2.5.7). A stray tap springs back.
- **Whole-run plot** — the full CSV as two instrument strips (voltage over
  current), so a run-to-cutoff curve is one screen.
- **Event console** — connect, disconnect, apply, failures: the same lines
  the server prints in its terminal.
- **Always-on CSV logging** — one file per server run, one row per 0.5 s,
  with copy-to-clipboard and download.

## Setup (Linux, Python 3)

1. HID bindings: `pip install hid` or `sudo pacman -S python-hidapi`.
2. USB permission: copy `99-atk-dp100.rules` to `/etc/udev/rules.d/`, run
   `sudo udevadm control --reload-rules`, and replug the supply.
3. Run: `python3 server.py` → open `http://127.0.0.1:8100`
   (`PORT=` changes the port, `DP100_LOGDIR=` the CSV directory).

Put the supply in "USBD" mode first: double-tap ◀ on the device.

## Notes

- **OVP/OCP are display-only.** On firmware 1.5 the device ignores their
  writes on the basic frame — set them on the device keys before connecting.
  The panel lock that comes with a USB connection is device behaviour; this
  dashboard is the replacement for the locked keys.
- **The output survives the server.** The DP100 does not switch off when the
  page or the server exits; the server prints a red warning on exit if the
  output was live.
- Plain HTTP on `0.0.0.0`, no authentication — for a home bench on a trusted
  network.

## Protocol and tests

`dp100.py` implements the USB-HID framing (VID 0x2e3c, PID 0xaf01). Field
layouts come from [pydp100](https://github.com/palzhj/pydp100) and were
cross-checked against [webdp100](https://github.com/scottbez1/webdp100);
`test_dp100.py` pins the CRC and every field layout against captured
hardware frames:

    python3 test_dp100.py        # no supply needed

Presets and system parameters (backlight, sound, OTP) have no proven wire
format and are intentionally absent.
