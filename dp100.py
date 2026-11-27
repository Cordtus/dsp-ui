#!/usr/bin/env python3
"""dp100.py — protocol for the ALIENTEK DP100 bench supply over USB HID.

Field layouts and framing are pydp100's (proven on hardware), cross-checked
against webdp100's TypeScript parse of the same frames:

  https://github.com/palzhj/pydp100    (frame + samples, powerread/powerup)
  https://github.com/scottbez1/webdp100  (frame-data.ts, basicInfo/basicSet)

USB HID, VID 0x2e3c PID 0xaf01. One thread owns the device: the reader loop
answers control requests from a queue between read polls, so writes and reads
never race on the single HID handle.
"""
import queue
import struct
import threading
import time

VID = 0x2E3C
PID = 0xAF01

H2D = 0xFB          # report id, host -> device
D2H = 0xFA          # report id, device -> host

OP_DEVICE_INFO = 0x10
OP_BASIC_INFO = 0x30
OP_BASIC_SET = 0x35
OP_SYSTEM_INFO = 0x40
OP_SCAN_OUT = 0x50          # preset dump: wire format unproven, not sent
OP_SERIAL_OUT = 0x55

SET_MODIFY = 0x20           # write payload, group 0: the current group
SET_ACT = 0x80              # read payload: fetch the current set


def crc16(data):
    """CRC-16/MODBUS: poly 0x18005 reflected, init 0xFFFF, xorOut 0."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def gen_frame(op_code, data=b""):
    frame = bytes([H2D, op_code & 0xFF, 0x00, len(data) & 0xFF]) + data
    crc = crc16(frame)
    return frame + bytes([crc & 0xFF, (crc >> 8) & 0xFF])


def parse_frame(report):
    """Return (op_code, raw_data) from a 64-byte read, or None."""
    if not report or len(report) < 4 or report[0] != D2H:
        return None
    op = report[1]
    length = report[3]
    if len(report) < 4 + length + 2:
        return None
    body = report[0:4 + length]
    crc = report[4 + length] | (report[5 + length] << 8)
    if crc != crc16(body):
        return None
    return op, report[4:4 + length]


def u16(raw, i):
    return raw[i] | (raw[i + 1] << 8)


def parse_basic_info(raw):
    """Live readings. temps are 0.1 °C, everything else mV/mA."""
    return {
        "vin": u16(raw, 0),        # Type-C input
        "vout": u16(raw, 2),       # actual output
        "iout": u16(raw, 4),       # actual current
        "vo_max": u16(raw, 6),     # max settable from the input
        "temp1": u16(raw, 8),
        "temp2": u16(raw, 10),
        "dc_5v": u16(raw, 12),
        "out_mode": raw[14],       # raw: mapping unverified
        "work_st": raw[15],        # raw: mapping unverified
    }


def parse_basic_set(raw):
    return {
        "index": raw[0],
        "state": raw[1],
        "vset": u16(raw, 2),
        "iset": u16(raw, 4),
        "ovp": u16(raw, 6),
        "ocp": u16(raw, 8),
    }


def set_payload(output, vset, iset, ovp, ocp):
    return bytes([SET_MODIFY, 1 if output else 0]) + \
        struct.pack("<HHHH", vset, iset, ovp, ocp)


class DP100:
    """Owns the HID handle. start() runs the reader loop; snapshot() and
    request() are safe from any thread. on_event(text) fires on connection
    and reply failures, once per state change."""

    def __init__(self):
        self.lock = threading.Lock()
        self.snapshot = {
            "connected": False,
            "info": None,
            "set": None,
            "device": None,
        }
        self.actions = queue.Queue()
        self.stop = threading.Event()
        self.thread = None
        self.on_event = None

    def _emit(self, text):
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:
                pass

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def request(self, op, data=b"", timeout=2.0):
        """Send one frame, wait for its reply. Returns raw bytes; raises on
        failure — a failed command never looks like success."""
        done = queue.Queue()
        self.actions.put((op, data, done))
        op_in, raw = done.get(timeout=timeout)
        if isinstance(raw, Exception):
            raise raw
        return raw

    def _loop(self):
        dev = None
        waiting = False
        while not self.stop.is_set():
            if dev is None:
                try:
                    dev = self._open()
                    waiting = False
                except Exception:
                    if not waiting:
                        self._emit("waiting for the supply")
                        waiting = True
                    self._note(connected=False, error="waiting for the supply",
                               info=None, set=None, device=None)
                    time.sleep(2.0)
                continue
            try:
                self._cycle(dev)
            except Exception as e:
                self._emit(f"disconnected: {e}")
                self._note(connected=False, error=str(e),
                           info=None, set=None, device=None)
                try:
                    dev.close()
                except Exception:
                    pass
                dev = None
                time.sleep(2.0)
        if dev is not None:
            dev.close()

    def _open(self):
        import hid
        dev = hid.Device(VID, PID)
        self._note(connected=True, error=None)
        try:
            self.snapshot["device"] = self._exchange(
                dev, gen_frame(OP_DEVICE_INFO), self._parse_device,
                OP_DEVICE_INFO)
            self._emit(f"connected: {self.snapshot['device']['type']} "
                       f"fw{self.snapshot['device']['app']}")
        except Exception:
            self.snapshot["device"] = None
            self._emit("connected: identity read failed")
        return dev

    def _cycle(self, dev):
        try:
            action = self.actions.get_nowait()
        except queue.Empty:
            action = None
        if action is not None:
            op, data, done = action
            try:
                raw = self._exchange(dev, gen_frame(op, data), None, op)
                done.put((op, raw))
            except Exception as e:
                done.put((op, RuntimeError(str(e))))
        self.snapshot["info"] = self._exchange(
            dev, gen_frame(OP_BASIC_INFO), parse_basic_info, OP_BASIC_INFO)
        time.sleep(0.05)
        self.snapshot["set"] = self._exchange(
            dev, gen_frame(OP_BASIC_SET, bytes([SET_ACT])), parse_basic_set,
            OP_BASIC_SET)
        time.sleep(0.2)

    def _exchange(self, dev, frame, parse, op_want):
        """Send one frame; keep reading until ITS op code answers. The supply
        also streams unsolicited BASIC_INFO frames, so the first valid frame
        may not be the reply."""
        dev.write(frame)
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            try:
                report = dev.read(64, timeout_ms=50)   # hidapi 0.14
            except TypeError:
                report = dev.read(64, timeout=50)      # pip hid 2.x: int ms
            got = parse_frame(report)
            if got is not None and got[0] == op_want:
                raw = got[1]
                if parse is not None:
                    return parse(raw)
                return raw
        raise RuntimeError("no reply")

    @staticmethod
    def _parse_device(raw):
        return {
            "type": raw[0:15].split(b"\x00")[0].decode("utf-8", "replace"),
            "hdw": u16(raw, 16) / 10,
            "app": u16(raw, 18) / 10,
            "boot": u16(raw, 20) / 10,
            "sn": raw[24:35].hex(),
        }

    def _note(self, **kw):
        with self.lock:
            self.snapshot.update(kw)

    def apply(self, output, vset, iset, ovp, ocp):
        """Set points and output state in one write, then read back.

        The device takes vset/iset and the output state through this frame;
        it ignores the ovp/ocp bytes on firmware 1.5 — they belong to the
        preset-group calls (the vendor OpenOut/CloseOut never carried them).
        Verified on hardware 2026-11-27: writes of 3300/60 and 5000/100 both
        read back as the device's own 30500/5050. The bytes stay in the
        payload because the frame format requires them."""
        self.request(OP_BASIC_SET, set_payload(output, vset, iset, ovp, ocp))
        return self.request(OP_BASIC_SET, bytes([SET_ACT]))


if __name__ == "__main__":
    d = DP100()
    d.start()
    time.sleep(3)
    print(d.snapshot)
