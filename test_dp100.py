#!/usr/bin/env python3
"""Offline check for dp100.py — no supply needed.

SAMPLES are pydp100's captured device responses (real hardware, 64-byte HID
reports), so the CRC and every field layout are pinned to what the supply
actually sends.
"""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from dp100 import crc16, gen_frame, parse_frame, parse_basic_info, \
    parse_basic_set, set_payload, DP100

SAMPLES = [
    # BASIC_INFO: idle, 0 V out, ~32 °C internal
    "fa300010651400000000ba133f013901cc1302000f2f000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    # DEVICE_INFO: ATK-DP100, hw 1.4, app 1.4
    "fa10002841544b2d445031303000ffffffffffff0e000e000b00aa00e235140000c026220a276905e807010a270d000000000000000000000000000000000000",
    # SYSTEM_INFO: raw system parameters
    "fa40000850001a04020201005a34ffffffffffff0e000e000b00aa00e235140000c026220a276905e807010a270d000000000000000000000000000000000000",
    # BASIC_SET: the supply's defaults, group 0, output off
    "fa35000a0000b80be8032477ba1356abd01302002c710e000b00aa00e235140000c026220a276905e807010a270d000000000000000000000000000000000000",
]

# 1. CRC-16/MODBUS check value.
assert crc16(b"123456789") == 0x4B37, hex(crc16(b"123456789"))

# 2. Every captured frame passes the CRC and parses.
frames = [bytes.fromhex(s) for s in SAMPLES]
got = [parse_frame(f) for f in frames]
assert [op for op, _ in got] == [0x30, 0x10, 0x40, 0x35]
bad = bytearray(frames[0]); bad[10] ^= 0xFF   # flip a byte inside the body
assert parse_frame(bytes(bad)) is None        # -> rejected

# 3. Field layout of the live reading.
info = parse_basic_info(got[0][1])
assert info["vin"] == 0x1465 and info["vout"] == 0 and info["iout"] == 0
assert info["vo_max"] == 0x13BA
assert info["temp1"] == 319                # 0.1 degC -> 31.9
assert info["temp2"] == 313
assert info["dc_5v"] == 5068
assert info["out_mode"] == 2 and info["work_st"] == 0

# 4. Field layout of the device identity.
dev = DP100._parse_device(got[1][1])
assert dev["type"] == "ATK-DP100" and dev["hdw"] == 1.4 and dev["app"] == 1.4

# 5. Field layout of the setpoints: the supply's own defaults.
st = parse_basic_set(got[3][1])
assert st == {"index": 0, "state": 0, "vset": 3000, "iset": 1000,
              "ovp": 30500, "ocp": 5050}, st

# 6. The write payload, byte for byte: flag, state, then four LE u16.
assert set_payload(True, 3000, 1000, 5000, 2000) == \
    bytes([0x20, 1, 0xB8, 0x0B, 0xE8, 0x03, 0x88, 0x13, 0xD0, 0x07])

# 7. Frames we send are well formed: header, length, CRC in place.
f = gen_frame(0x35, set_payload(False, 0, 0, 0, 0))
assert f[0] == 0xFB and f[1] == 0x35 and f[3] == 10
assert crc16(f[:-2]) == f[4 + 10] | (f[5 + 10] << 8)

# 8. Short and empty reports are rejected, not an IndexError (a flaky
#    unplug must not read as a disconnect).
for short in (b"", b"\xfa", b"\xfa\x30", b"\xfa\x30\x00"):
    assert parse_frame(short) is None

print("test_dp100: all assertions passed")
