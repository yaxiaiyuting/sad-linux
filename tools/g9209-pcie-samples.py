#!/usr/bin/env python3
"""Low-overhead input for g9209-pcie-watch.sh. No network changes or scans.

Never include network names, addresses, or packet contents. The hot loop reads
only sysfs, /proc and the kernel log. A slow firmware command or D-Bus call must
not block the next PCI ID check. Use the shell fallback if this board is absent.
"""
import argparse
from datetime import datetime
import errno
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time


WLAN = "wlp1s0"
ROOT = Path("/sys/bus/pci/devices/0000:00:00.0")
ENDPOINT = Path("/sys/bus/pci/devices/0000:01:00.0")
CARRIER = Path("/sys/class/net") / WLAN / "carrier"
MODEL = b"Samsung Galaxy S6 (SM-G9209 / zeroflte)"
NM = "org.freedesktop.NetworkManager"


def target():
    platform = Path("/sys/bus/platform/devices/157b0000.pcie").resolve(strict=True)
    if (Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") != MODEL or
            not ROOT.resolve(strict=True).is_relative_to(platform) or
            not ENDPOINT.resolve(strict=True).is_relative_to(ROOT.resolve()) or
            not (CARRIER.parent / "device").samefile(ENDPOINT)):
        raise ValueError("unexpected SM-G9209 Wi-Fi topology")
    for path, vendor, device in ((ROOT, 0x144d, 0xa574), (ENDPOINT, 0x14e4, 0x43e9)):
        if int((path / "vendor").read_text(), 16) != vendor or int((path / "device").read_text(), 16) != device:
            raise ValueError("different cached PCI identity")


def pci_id(path):
    try:
        with (path / "config").open("rb", buffering=0) as fd:
            value = fd.read(4)
            return value[::-1].hex() if len(value) == 4 else "ERR"
    except OSError:
        return "ERR"


def timed_pair(root=ROOT, ep=ENDPOINT):
    """Bracket sequential sysfs reads, including any scheduler delays."""
    start = time.monotonic_ns()
    rp = pci_id(root)
    root_done = time.monotonic_ns()
    # Do not start a downstream transaction when DBI has already failed.
    if rp != "a574144d":
        return "SKIP", rp, start, root_done, None
    endpoint = pci_id(ep)
    return endpoint, rp, start, root_done, time.monotonic_ns()


def pci_pair(root=ROOT, ep=ENDPOINT):
    return timed_pair(root, ep)[:2]


def link_state():
    """Check the same IDs as the recorder, without polling the radio."""
    try:
        target()
        ids = pci_pair()
        if "ffffffff" in ids:
            time.sleep(.25)
            ids = pci_pair()
            if "ffffffff" in ids:
                return "lost"
        return "ok" if ids == ("43e914e4", "a574144d") else "unknown"
    except (ValueError, OSError):
        return "unknown"


def msi(lines):
    cpus = len(next(lines).split())
    for line in lines:
        if "DW-PCI-MSI-0000:01:00.0" in line and "brcmf" in line:
            return sum(map(int, line.split()[1:cpus + 1]))
    return "na"


def carrier():
    try:
        value = CARRIER.read_text().strip()
        return value if value in ("0", "1") else "na"
    except OSError:
        return "na"


class Timeouts:
    """Count msgbuf timeouts since the oldest available entry on start."""
    def __init__(self):
        self.fd = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        self.count = 0
        self.overruns = 0
        self.update(65536)

    def update(self, limit=512):
        for _ in range(limit):
            try:
                line = os.read(self.fd, 16384)
            except BlockingIOError:
                break
            except OSError as err:
                if err.errno != errno.EPIPE:
                    raise
                self.overruns += 1
                continue
            if not line:
                break
            self.count += int(b"msgbuf_query_dcmd: Timeout" in line)


def radio(text):
    signal_match = re.search(r"^\s*signal:\s*(-?\d+)\s+dBm", text, re.M)
    frequency = re.search(r"^\s*freq:\s*(\d+)", text, re.M)
    return (signal_match[1] if signal_match else "na", frequency[1] if frequency else "na")


class Auxiliary:
    def __init__(self):
        self.latest = None
        self.running = True
        # Carrier may remain asserted for hours after PCIe access is lost.
        self.link_up = False

    def poll(self):
        from gi.repository import Gio, GLib
        bus = path = None
        while self.running:
            started = time.monotonic()
            status = "?"
            rssi = freq = "na"
            try:
                if not path:
                    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
                    path = bus.call_sync(NM, "/org/freedesktop/NetworkManager", NM, "GetDeviceByIpIface",
                                         GLib.Variant("(s)", (WLAN,)), None, 0, 400, None).unpack()[0]
                status = bus.call_sync(NM, path, "org.freedesktop.DBus.Properties", "Get",
                                       GLib.Variant("(ss)", (NM + ".Device", "State")),
                                       None, 0, 400, None).unpack()[0]
            except GLib.Error:
                path = None
            if self.link_up:
                try:
                    link = subprocess.run(["/usr/sbin/iw", "dev", WLAN, "link"], timeout=.7,
                                          capture_output=True, text=True, errors="replace", check=True)
                    rssi, freq = radio(link.stdout)
                except (OSError, subprocess.SubprocessError):
                    pass
            self.latest = (started, status, rssi, freq)
            time.sleep(max(.1, 1.0 - (time.monotonic() - started)))

    def fields(self, now, up):
        latest = self.latest
        if not latest or now - latest[0] > 2:
            return "sig=na nm=? freq=na ageMs=na"
        when, status, rssi, freq = latest
        if not up:
            rssi = freq = "na"
        return f"sig={rssi} nm={status} freq={freq} ageMs={max(0, round((now - when) * 1000))}"


def sample(period, duration):
    target()
    timeout = Timeouts()
    aux = Auxiliary()
    worker = threading.Thread(target=aux.poll, daemon=True)
    worker.start()
    start = deadline = time.monotonic()
    try:
        while deadline < start + duration:
            stamp = datetime.now().isoformat(sep=" ", timespec="milliseconds")
            ep, rp, mono, root_done, ep_done = timed_pair()
            valid = (ep, rp) == ("43e914e4", "a574144d")
            if not valid:
                aux.link_up = False
            with open("/proc/interrupts") as file:
                irq = msi(file)
            up = carrier()
            aux.link_up = up == "1" and valid
            timeout.update()
            fields = aux.fields(time.monotonic(), aux.link_up)
            print(f"S {stamp} ep={ep} rp={rp} irq58={irq} to={timeout.count} {fields} "
                  f"carrier={up} kmsgLost={timeout.overruns} monoNs={mono} "
                  f"rpDoneNs={root_done} epDoneNs={ep_done if ep_done is not None else 'na'}",
                  flush=True)
            deadline += period
            now = time.monotonic()
            if deadline < now:
                deadline = now + period
            time.sleep(max(0, min(deadline, start + duration) - now))
    finally:
        aux.running = False
        os.close(timeout.fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--link-state", action="store_true", help="print ok, lost or unknown and exit")
    parser.add_argument("interval_ms", nargs="?", type=int, choices=range(100, 10001), metavar="100..10000")
    parser.add_argument("duration", nargs="?", type=int, choices=range(1, 86401), metavar="1..86400")
    args = parser.parse_args()
    if args.link_state:
        if args.interval_ms is not None:
            parser.error("--link-state takes no sample interval or duration")
        print(link_state())
        return
    if args.duration is None:
        parser.error("specify interval_ms duration or --link-state")
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    sample(args.interval_ms / 1000, args.duration)


if __name__ == "__main__":
    main()
