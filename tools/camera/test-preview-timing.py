#!/usr/bin/env python3
"""Measure SM-G9209 1080p processing on an idle phone without saving images."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import signal
import statistics
import subprocess as sp
import sys
import threading
import time

BASE = Path("/opt/g9209-camera")
sys.path.insert(0, str(BASE / "bin"))
from receiver_status import counters

CAMERAS = {"front": "/base/i2c-camera-front/camera@35",
           "rear": "platform/i2c-camera-rear/i2c-5/5-002d s5k2p2"}
FRAME = re.compile(r"^(\d+)\.(\d{6}) \([0-9.]+ fps\) cam0-stream0 seq: (\d+) bytesused: (\d+)$")


def temperature():
    return max(int(p.read_text()) for p in Path("/sys/class/thermal").glob("thermal_zone*/temp")) / 1000


def cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_stime + usage.ru_utime


def metrics(times):
    gaps = [(b - a) * 1e3 for a, b in zip(times, times[1:])]
    if min(gaps) <= 0:
        raise ValueError("non-monotonic frames")
    return dict(fps=round(1000 / statistics.mean(gaps), 2), medianMs=round(statistics.median(gaps), 2),
                p95Ms=round(statistics.quantiles(gaps, n=20, method="inclusive")[-1], 2),
                maxMs=round(max(gaps), 2), over50Ms=sum(g > 50 for g in gaps))


def measure(side, prefix, frames):
    for _ in range(40):
        if temperature() < 50:
            break
        time.sleep(1)
    if temperature() >= 55 or sp.run(["pgrep", "-x", "snapshot"], stdout=sp.DEVNULL).returncode != 1:
        raise RuntimeError("phone busy or warm")
    for name in CAMERAS:
        counters(name, running=False)
    env = dict(os.environ, LD_LIBRARY_PATH=str(prefix / "lib"), LIBCAMERA_LOG_NO_COLOR="1",
               LIBCAMERA_IPA_MODULE_PATH=str(prefix / "lib/libcamera"),
               LIBCAMERA_IPA_CONFIG_PATH=str(prefix / "share/libcamera/ipa"),
               LIBCAMERA_IPA_PROXY_PATH=str(prefix / "libexec/libcamera"))
    command = [prefix / "bin/cam", "-c", CAMERAS[side], "-s",
               "role=viewfinder,width=1920,height=1080,pixelformat=ABGR8888", f"--capture={frames}"]
    start_c = peak = temperature()
    rows, messages = [], []
    helper = False
    started = time.monotonic()
    previous = cpu()
    with sp.Popen(command, env=env, stdout=sp.PIPE, stderr=sp.STDOUT, text=True) as process:
        def drain():
            for line in process.stdout:
                at = time.monotonic()
                match = FRAME.fullmatch(line.strip())
                if match:
                    s, us, seq, size = map(int, match.groups())
                    rows.append((s + us / 1e6, seq, size, at))
                else:
                    messages.append(line.strip())

        reader = threading.Thread(target=drain)
        reader.start()
        fault = None
        try:
            while process.poll() is None:
                peak = max(peak, temperature())
                if peak >= 76 or time.monotonic() - started >= 25:
                    fault = f"temperature or timeout ({peak} C)"
                    break
                if not helper:
                    for path in Path(f"/proc/{process.pid}/task").glob("*/comm"):
                        try:
                            helper |= path.read_text().strip() == "g9209-preview"
                        except ProcessLookupError:
                            pass
                        except FileNotFoundError:
                            pass
                time.sleep(.10)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                process.wait(timeout=8)
            reader.join(timeout=2)
    duration_cpu = cpu() - previous
    errors = [m for m in messages if " ERROR " in m or "signature" in m.lower()]
    if fault or process.returncode or reader.is_alive() or len(rows) != frames or errors:
        raise RuntimeError((fault, process.returncode, len(rows), errors[-4:], messages[-6:]))
    if not all(row[2] == 1920 * 1080 * 4 for row in rows):
        raise RuntimeError("unexpected frame size")
    seq = [r[1] for r in rows]
    if any(a >= b for a, b in zip(seq, seq[1:])):
        raise RuntimeError("unexpected sequence number")
    _, delivered, discarded = counters(side, running=False, minimum=frames)
    isp = [int(m.group(1)) for line in messages if (m := re.search(r", (\d+) us/frame", line))]
    if len(isp) != 1:
        raise RuntimeError("missing or ambiguous ISP timing")
    print(json.dumps(dict(side=side, package="installed" if prefix == BASE else "candidate",
                          helper=helper, ispUs=isp[0], received=len(rows), delivered=delivered,
                          discarded=discarded, seqGaps=seq[-1] - seq[0] + 1 - len(rows),
                          sensor=metrics([r[0] for r in rows]), arrival=metrics([r[3] for r in rows]),
                          startupMs=round(1000 * (rows[0][3] - started)), peakC=peak, startC=start_c,
                          processCpuSec=round(duration_cpu, 3))), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("side", choices=CAMERAS)
    parser.add_argument("--frames", type=int, default=100)
    parser.add_argument("--candidate", type=Path, help="standalone libcamera prefix for comparison")
    parser.add_argument("--reverse", action="store_true")
    args = parser.parse_args()
    if not 70 <= args.frames <= 240:
        parser.error("use 70..240 frames")
    if b"SM-G9209" not in Path("/proc/device-tree/model").read_bytes():
        parser.error("wrong phone")
    paths = [BASE] if args.candidate is None else [BASE, args.candidate.resolve(strict=True)]
    with open("/run/g9209-camera-boot.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in reversed(paths) if args.reverse else paths:
            measure(args.side, path, args.frames)

