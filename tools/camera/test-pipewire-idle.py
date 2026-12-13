#!/usr/bin/env python3
"""Check for a second SM-G9209 start near the WirePlumber idle deadline."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import time

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

sys.path.insert(0, "/opt/g9209-camera/bin")
from receiver_status import counters


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def temperature():
    return max(int(p.read_text()) for p in Path("/sys/class/thermal").glob("thermal_zone*/temp")) / 1000


def status(side):
    graph = json.loads(sp.check_output(["pw-dump", "-N"], timeout=6))
    matches = []
    for entry in graph:
        if not entry["type"].endswith(":Node"):
            continue
        info = entry["info"]
        props = info.get("props", {})
        if props.get("media.class") != "Video/Source":
            continue
        check(info["state"] in ("idle", "suspended"), "video source in use")
        if props.get("api.libcamera.location") == {"rear": "back", "front": "front"}[side]:
            matches.append((int(props["object.serial"]), info["state"],
                            props.get("node.suspend-on-idle", False),
                            props.get("session.suspend-timeout-seconds", 5)))
    check(len(matches) == 1, "missing or ambiguous camera")
    return matches[0]


def capture(side, wait, last, *, cancel=False):
    if last is not None:
        time.sleep(max(0, last + wait - time.monotonic() - .10))
    serial, state, suspend, timeout = status(side)
    if last is not None:
        time.sleep(max(0, last + wait - time.monotonic() - .02))
    check(sp.run(["pgrep", "-x", "snapshot"], stdout=sp.DEVNULL).returncode == 1, "Snapshot active")
    for name in ("front", "rear"):
        counters(name, running=False)
    peak = temperature()
    check(peak < 62, "too warm to start")
    pipeline = Gst.parse_launch(
        f'pipewiresrc target-object="{serial}" num-buffers=24 ! '
        'video/x-raw,format=RGBA,interlace-mode=progressive,width=1920,height=1080 ! '
        'fakesink name=sink signal-handoffs=true enable-last-sample=false sync=false')
    sink = pipeline.get_by_name("sink")
    seen = []
    sink.connect("handoff", lambda *_: seen.append(time.monotonic()))
    bus = pipeline.get_bus()
    start = time.monotonic()
    try:
        check(pipeline.set_state(Gst.State.PLAYING) != Gst.StateChangeReturn.FAILURE, "start failed")
        while True:
            peak = max(peak, temperature())
            check(peak < 75 and time.monotonic() < start + 12, "thermal limit or stalled")
            msg = bus.timed_pop_filtered(50 * Gst.MSECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            if msg:
                if msg.type == Gst.MessageType.ERROR:
                    raise RuntimeError(msg.parse_error())
                break
            if cancel and time.monotonic() >= start + .6:
                check(not seen, "rear already delivered a frame before cancellation")
                break
    finally:
        pipeline.set_state(Gst.State.NULL)
    check(len(seen) == (0 if cancel else 24), "frame count")
    for _ in range(120):
        try:
            _, done, discard = counters(side, running=False, minimum=len(seen))
            break
        except ValueError:
            time.sleep(.02)
    else:
        raise RuntimeError("receiver did not close cleanly")
    stopped = time.monotonic()
    print(json.dumps(dict(side=side, t=start, stopped=stopped, startGap=None if last is None else
                          round(start-last, 3), initialState=state, suspend=suspend, timeout=timeout,
                          cancelled=cancel, firstMs=round(1000*(seen[0]-start)) if seen else None,
                          closeMs=round(1000*(stopped-seen[-1])) if seen else None,
                          frames=done, discard=discard, peakC=peak)), flush=True)
    return stopped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("side", choices=("front", "rear"))
    parser.add_argument("delays", nargs="+", type=float, help="seconds after complete receiver stop")
    parser.add_argument("--cancel-first", action="store_true",
                        help="cancel rear before delivery and use front once inside each idle interval")
    args = parser.parse_args()
    check(len(args.delays) <= 12 and all(.3 <= d <= 10 for d in args.delays), "invalid delays")
    if args.cancel_first:
        check(args.side == "rear" and min(args.delays) >= 2.5 and len(args.delays) <= 5,
              "cancel test needs rear and up to five intervals of at least 2.5 s")
    check(b"SM-G9209" in Path("/proc/device-tree/model").read_bytes(), "wrong phone")
    Gst.init(None)
    plugin = Gst.ElementFactory.find("pipewiresrc").load().get_plugin().get_filename()
    check(plugin == "/usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgstpipewire.so",
          f"unexpected plugin {plugin}")
    with open("/run/g9209-camera-boot.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(dict(boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                              side=args.side, delays=args.delays, plugin=plugin)), flush=True)
        if args.cancel_first:
            for delay in args.delays:
                stopped = capture("rear", 0, None, cancel=True)
                capture("front", 0, None)
                capture("rear", delay, stopped)
                time.sleep(.7)
            return
        previous = None
        for delay in [0.0] + args.delays:
            previous = capture(args.side, delay, previous)


if __name__ == "__main__":
    main()
