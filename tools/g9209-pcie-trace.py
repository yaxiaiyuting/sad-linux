#!/usr/bin/env python3
"""Read SM-G9209 Wi-Fi PCIe sideband registers and retain a bounded transition history."""

import argparse
from collections import deque
from contextlib import ExitStack
import json
import mmap
import os
from pathlib import Path
import struct
import sys
import time


DT = Path("/proc/device-tree")
ROOT = Path("/sys/bus/pci/devices/0000:00:00.0")
EP = Path("/sys/bus/pci/devices/0000:01:00.0")
PLATFORM = Path("/sys/bus/platform/devices/157b0000.pcie")
MODEL = b"Samsung Galaxy S6 (SM-G9209 / zeroflte)"
REGIONS = {b"elbi": (0x15660000, 4096), b"gates": (0x156e0000, 0xd00),
           b"cmu": (0x156e0f00, 4), b"pmu": (0x105c071c, 4)}
# Compare with the Wi-Fi-only masks in pci-exynos7420.c. UFS uses other bits.
GATES = {0x800: 0x01323e00, 0x900: 0xb4400000, 0xa04: 0x11101, 0xa08: 0x1100, 0xa0c: 0x10000000}
ELBI = {"pulse": 0x000, "level": 0x004, "special": 0x008, "enPulse": 0x00c,
        "enLevel": 0x010, "enSpecial": 0x014, "wake": 0x018, "start": 0x02c,
        "l1Fix": 0x038, "exitL1": 0x040, "link": 0x074, "dstate": 0x088,
        "resetDisable": 0x0f0, "l1Mode": 0x0f4, "awMisc": 0x11c, "arMisc": 0x120}


def emit(kind, **fields):
    print(json.dumps({"event": kind, **fields}, separators=(",", ":"), allow_nan=False), flush=True)


def validate_target():
    node = DT / "pcie@157b0000"
    if (DT / "model").read_bytes().rstrip(b"\0") != MODEL or os.uname().machine != "aarch64":
        raise ValueError("expected SM-G9209 arm64")
    names = (node / "reg-names").read_bytes().rstrip(b"\0").split(b"\0")
    regions = dict(zip(names, struct.iter_unpack(">QQ", (node / "reg").read_bytes()), strict=True))
    if ((node / "compatible").read_bytes().split(b"\0")[0] != b"samsung,exynos7420-pcie" or
            any(regions.get(name) != pair for name, pair in REGIONS.items()) or
            not (PLATFORM / "of_node").samefile(node) or not ROOT.resolve().is_relative_to(PLATFORM.resolve()) or
            not EP.resolve().is_relative_to(ROOT.resolve())):
        raise ValueError("unexpected Wi-Fi controller or board resources")
    for path, vendor, device in ((ROOT, 0x144d, 0xa574), (EP, 0x14e4, 0x43e9)):
        if int((path / "vendor").read_text(), 16) != vendor or int((path / "device").read_text(), 16) != device:
            raise ValueError("unexpected cached PCI identity")


def word(page, offset):
    return struct.unpack_from("<I", page, offset)[0]


def pci_id(node):
    # PCI config reads invoke the platform driver's DBI and iATU accessors.
    # Keep these out of the high-frequency, passive sideband sampling loop.
    try:
        with (node / "config").open("rb", buffering=0) as file:
            data = file.read(4)
            return f"{word(data, 0):08x}" if len(data) == 4 else "short"
    except OSError as exc:
        return f"errno-{exc.errno}"


def interrupts():
    rows = Path("/proc/interrupts").read_text().splitlines()
    result = {}
    cpus = len(rows[0].split())
    for line in rows[1:]:
        if "DW-PCI-MSI-0000:01:00.0" in line and "brcmf" in line:
            key = "msi"
        elif "exynos7420-pcie" in line and "237" in line.split()[cpus + 1:]:
            key = "gic"
        else:
            continue
        result[key] = sum(map(int, line.split()[1:cpus + 1]))
    return result


class Probe:
    def __init__(self, stack):
        validate_target()
        with open("/dev/mem", "rb", buffering=0,
                  opener=lambda path, flags: os.open(path, flags | os.O_SYNC)) as mem:
            for name in ("elbi", "gates", "pmu"):
                base = REGIONS[name.encode()][0] & ~4095
                region = mmap.mmap(mem.fileno(), 4096, flags=mmap.MAP_SHARED,
                                   prot=mmap.PROT_READ, offset=base)
                setattr(self, name, stack.enter_context(region))

    def read(self, config):
        row = {"t": round(time.monotonic(), 6), **interrupts()}
        pmu = word(self.pmu, 0x71c)
        gates = {f"{offset:03x}": word(self.gates, offset) for offset in GATES}
        qch = word(self.gates, 0xf00)
        row.update(pmu=pmu, qch=qch, gates=gates, mux=word(self.gates, 0x200),
                   mux11=word(self.gates, 0x204), mux12=word(self.gates, 0x208),
                   divider=word(self.gates, 0x600))
        if not (PLATFORM / "driver").is_symlink():
            return dict(row, state="unbound")
        if 0xffffffff in (pmu, qch) or not pmu & 1 or not qch & 1 or any(
                gates[f"{reg:03x}"] & mask != mask for reg, mask in GATES.items()):
            return dict(row, state="clock-or-power")
        # Capture bounds around the existing reads. A status and mask change
        # retained in the same sample must not be ordered by JSON key order.
        for key, offset in ELBI.items():
            if key in ("special", "enSpecial"):
                row[key + "StartNs"] = time.monotonic_ns()
                row[key] = word(self.elbi, offset)
                row[key + "DoneNs"] = time.monotonic_ns()
            else:
                row[key] = word(self.elbi, offset)
        if any(row[k] == 0xffffffff for k in ("link", "start", "special", "enSpecial")):
            return dict(row, state="elbi-unreadable")
        row["ltssm"] = row["link"] & 31
        if not row["start"] & 1 or row["ltssm"] not in range(0x0d, 0x16):
            return dict(row, state="link")
        if config:
            row["monoNs"] = time.monotonic_ns()
            row["rp"] = pci_id(ROOT)
            row["rpDoneNs"] = time.monotonic_ns()
            if row["rp"] == "ffffffff":
                return dict(row, state="root-ff")
            if row["rp"] != "a574144d":
                return dict(row, state="read-error")
            row["ep"] = pci_id(EP)
            row["epDoneNs"] = time.monotonic_ns()
            if row["ep"] == "ffffffff":
                return dict(row, state="endpoint-ff")
            if row["ep"] != "43e914e4":
                return dict(row, state="read-error")
        return dict(row, state="ok" if config else "sideband")


def reason(previous, row, last_state):
    state = row["state"]
    if previous is None:
        return "initial"
    if state != "sideband" and state != last_state:
        if state == "ok":
            return "ids-readable"
        return state
    if state == "elbi-unreadable":
        return None
    if previous["state"] == "elbi-unreadable":
        return "elbi-readable"
    for key, mask in (("special", 4), ("level", 0x10)):
        if key in previous and row.get(key, 0) & mask and not previous[key] & mask:
            return f"{key}-rise"
    if previous.get("special", 0) & 4 and "special" in row and not row["special"] & 4:
        return "special-fall"
    # 0x60000 -> 0x2003c on #15 and #16. Other changed bits may move
    # before bit 2, without changing the link state or interrupt mask.
    if "special" in previous and "special" in row and (previous["special"] ^ row["special"]) & 0x40038:
        return "special-bits-change"
    # 0x014 differed between healthy and failed #15 and #16 snapshots.
    # A changed interrupt mask alone does not establish the cause.
    for key in ("enSpecial", "enLevel", "enPulse", "resetDisable", "dstate", "l1Fix"):
        if key in previous and key in row and previous[key] != row[key]:
            return f"{key}-change"
    if state == "sideband" and previous["state"] in ("link", "unbound", "clock-or-power"):
        return "sideband-restored"
    return None


def trace(probe, seconds, period, config_interval, checkpoint=0):
    history = deque(maxlen=40)
    start = deadline = next_config = time.monotonic()
    next_checkpoint = start + checkpoint
    previous = last_state = None
    events = post = 0
    samples = overruns = 0
    while True:
        now = time.monotonic()
        config = config_interval is not None and now >= next_config
        if config:
            next_config = now + config_interval - period * 0.1
        row = probe.read(config)
        samples += 1
        why = reason(previous, row, last_state)
        if why:
            emit("observation", reason=why, previous=last_state, **row)
            if previous is not None:
                events += 1
                for old in history:
                    emit("before", **old)
                history.clear()
                post = 12
        elif post:
            emit("after", **row)
            post -= 1
        elif checkpoint and now >= next_checkpoint:
            # Reuse existing measurements. Never issue an extra config read.
            emit("checkpoint", **row)
            next_checkpoint = now + checkpoint
        if config_interval is None or row["state"] != "sideband":
            last_state = row["state"]
        history.append(row)
        previous = row
        deadline += period
        now = time.monotonic()
        if events >= 6 or deadline >= start + seconds:
            break
        if deadline <= now:
            overruns += 1
            deadline = now + period
        time.sleep(max(0, deadline - now))
    emit("end", samples=samples, transitions=events, overruns=overruns,
         duration=round(time.monotonic() - start, 3), last=last_state)


def cached_dbi(cfg=False):
    """Read the selected driver cache without opening /dev/mem or PCI config."""
    if ((DT / "model").read_bytes().rstrip(b"\0") != MODEL or
            (PLATFORM / "driver").resolve(strict=True).name != "exynos7420-pcie" or
            not (PLATFORM / "of_node").samefile(DT / "pcie@157b0000")):
        raise ValueError("unexpected SM-G9209 Wi-Fi host")
    name = "wifi_cfg_history" if cfg else "wifi_dbi_history"
    header = "v1 monotonic_ns cfg0_waits status value" if cfg else "v1 monotonic_ns"
    start = time.monotonic_ns()
    data = (PLATFORM / name).read_text(encoding="ascii").splitlines()
    done = time.monotonic_ns()
    if len(data) != 4 or data[0] != header:
        raise ValueError(f"invalid {name} snapshot")
    return dict(startNs=start, doneNs=done, data=data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=0, help="default one snapshot, max 43200")
    parser.add_argument("--interval-ms", type=int, default=250, help="sideband period, 100..2000 ms")
    parser.add_argument("--checkpoint-seconds", type=int, default=0,
                        help="log an existing sample every 30..3600 seconds (default off)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--config-seconds", type=int, default=2, help="PCI config period, 1..60 s")
    mode.add_argument("--sideband-only", action="store_true",
                      help="never initiate PCI config transactions, even on the first sample")
    mode.add_argument("--dbi-history", action="store_true",
                      help="only copy patch 0006's cached DBI history once, without MMIO or config reads")
    mode.add_argument("--cfg-history", action="store_true",
                      help="only copy patch 0007's cached child ID intervals and CFG0 wait counts")
    args = parser.parse_args()
    if (args.dbi_history or args.cfg_history) and (args.seconds or args.checkpoint_seconds):
        parser.error("history options are for single cached snapshots")
    if not (0 <= args.seconds <= 43200 and 100 <= args.interval_ms <= 2000 and
            1 <= args.config_seconds <= 60 and
            (args.checkpoint_seconds == 0 or 30 <= args.checkpoint_seconds <= 3600)):
        parser.error("invalid capture interval or duration")
    try:
        if args.dbi_history or args.cfg_history:
            emit("cached-cfg" if args.cfg_history else "cached-dbi",
                 boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                 release=os.uname().release, **cached_dbi(args.cfg_history))
            return
        with ExitStack() as stack:
            probe = Probe(stack)
            interval = None if args.sideband_only else args.config_seconds
            emit("start", boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                 release=os.uname().release, intervalMs=args.interval_ms, configSeconds=interval)
            trace(probe, args.seconds, args.interval_ms / 1000, interval, args.checkpoint_seconds)
    except (OSError, ValueError, struct.error) as exc:
        sys.exit(f"PCIe trace unavailable: {exc}")


if __name__ == "__main__":
    main()
