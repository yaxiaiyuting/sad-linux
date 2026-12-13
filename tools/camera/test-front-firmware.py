#!/usr/bin/env python3
"""Replay the stock S5K4E6 linear-mode I2C packet builder with synthetic inputs.

Offline only. Execute the bounded Thumb instruction ranges that assemble the
payloads, stopping before each call. Never execute the transport or access a
sensor. This tests how that branch encodes values, not which branch ran on a
particular phone.
"""
import argparse
import hashlib
from pathlib import Path
import struct

import unicorn as uc
from unicorn import arm_const as reg

SHA256 = "4acdec69c0aba561ad7d3d1c08d70b1411485903f81d9a639dad1a697293b26f"
BASE = 0x82000
STATE = 0x310000
STACK = 0x320000
CALLS = (0x82C50, 0x82C90, 0x82CC8, 0x82D08)


def packets(isp, exposure, gain, digital):
    thumb = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    thumb.mem_map(BASE, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    thumb.mem_write(BASE, isp[BASE:BASE + 0x1000])
    for page in (0x276000, STATE, STACK):
        thumb.mem_map(page, 0x1000, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
    thumb.reg_write(reg.UC_ARM_REG_SP, STACK)
    thumb.reg_write(reg.UC_ARM_REG_R4, STATE)
    thumb.reg_write(reg.UC_ARM_REG_R6, exposure)
    for offset, value in ((0x70, exposure), (0x78, gain), (0x80, digital), (0x190, 0)):
        thumb.mem_write(STATE + offset, struct.pack("<I", value))
    pc = 0x82BDE
    result = []
    for call in CALLS:
        thumb.emu_start(pc | 1, call, timeout=200000, count=96)
        if thumb.reg_read(reg.UC_ARM_REG_PC) != call:
            raise ValueError("linear packet builder diverged")
        buf = thumb.reg_read(reg.UC_ARM_REG_R2)
        size = thumb.reg_read(reg.UC_ARM_REG_R3)
        if size not in (6, 10) or not STACK <= buf <= STACK + 0x1c - size:
            raise ValueError("unexpected packet location")
        result.append(bytes(thumb.mem_read(buf, size)))
        # Skip the BL to the I2C routine at 0x122368.
        pc = call + 4
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("isp", type=Path)
    args = parser.parse_args()
    isp = args.isp.read_bytes()
    if hashlib.sha256(isp).hexdigest() != SHA256:
        parser.error("unexpected firmware")
    print("ISP SHA256", SHA256, "Unicorn", uc.__version__)
    for lines, gain, digital in ((4, 32, 256), (256, 64, 256), (768, 128, 384),
                                 (1536, 256, 512), (2032, 512, 768)):
        result = packets(isp, lines, gain, digital)
        expected = []
        for address, digital_address in ((0x0202, 0x020e), (0x021e, 0x0222)):
            expected.append(struct.pack(">HHH", address, lines, gain))
            expected.append(struct.pack(">H4H", digital_address, *([digital] * 4)))
        if result != expected:
            raise ValueError("the two register banks disagree")
        print(lines, gain, digital, *[payload.hex() for payload in result])


if __name__ == "__main__":
    main()
