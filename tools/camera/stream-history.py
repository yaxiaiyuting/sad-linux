#!/usr/bin/env python3
"""Check SM-G9209 rear DMA cycles using kernel source times, one boot at a time.

Read journalctl -k -b -o json --output-fields=MESSAGE,_SOURCE_MONOTONIC_TIMESTAMP.
Receipt times only locate events relative to user space. Never subtract a receipt
time from a kernel source time to estimate latency.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from statistics import median
from uuid import UUID


def utc(row):
    return datetime.fromtimestamp(int(row["__REALTIME_TIMESTAMP"]) / 1e6,
                                  timezone.utc).isoformat(timespec="milliseconds")


def application(rows):
    if not rows or rows[0]["event"] != "waiting":
        raise ValueError("missing observer header")
    if any(a["t"] > b["t"] for a, b in zip(rows, rows[1:])):
        raise ValueError("unordered observer samples")
    start = next((r["t"] for r in rows if r["event"] == "application"), None)
    return UUID(rows[0]["boot"]), start, rows[-1]["t"]


def receiver_history(rows):
    """Summarise the app's receiver counters. No assumption about window presentation."""
    _, started, end = application(rows)
    active = {}
    streams = []
    stopped = None
    for row in rows:
        kind = row["event"]
        if kind not in ("stream", "first-buffer-seen", "stop"):
            continue
        side, at = row["side"], row["t"]
        if started is None or at < started or side not in ("front", "rear"):
            raise ValueError("receiver event outside application")
        if kind == "stream":
            # stream_id is ktime_get_ns() in the receiver, independent of
            # _SOURCE_MONOTONIC_TIMESTAMP in the kernel journal.
            if side in active or row["startNs"] <= 0 or row["startNs"] / 1e9 > at + .001:
                raise ValueError("invalid stream start")
            item = dict(side=side, startNs=row["startNs"], firstSeenMs=None, closed=False)
            active[side] = item
            streams.append(item)
        elif side not in active:
            raise ValueError("missing stream start")
        elif kind == "first-buffer-seen":
            item = active[side]
            if item["firstSeenMs"] is not None or row["frames"] < 1:
                raise ValueError("invalid first buffer")
            item["firstSeenMs"] = max(0, round(1000 * (at - item["startNs"] / 1e9)))
            item["seenFrames"] = row["frames"]
            if len(streams) == 1:
                item["applicationToFirstSeenMs"] = round(1000 * (at - started))
            if stopped:
                item["previousSide"] = stopped[0]
                item["stopToFirstSeenMs"] = round(1000 * (at - stopped[1]))
        else:
            item = active.pop(side)
            seconds = at - item["startNs"] / 1e9
            if row["frames"] < item.get("seenFrames", 0) or min(row["frames"], row["discard"]) < 0:
                raise ValueError("regressed receiver count")
            item.update(closed=True, observedMs=round(1000 * seconds),
                        receiverFps=round(row["frames"] / seconds, 2) if seconds >= 1 else None)
            for key in ("frames", "discard", "errors", "syncLost", "status", "maxProgressGapMs", "maxPollMs"):
                item[key] = row.get(key)
            stopped = side, at
    return dict(application=started, lastObservation=end, endReason=rows[-1].get("reason"),
                firstBuffers=[s["side"] for s in rows if s["event"] == "first-buffer-seen"],
                receivers=streams, maxReplyMs=rows[-1].get("maxReplyMs"),
                incomplete=rows[-1].get("incomplete"))


def cycles(rows, observer=None):
    boot = first = last = previous = current = None
    if observer is not None:
        boot, first, last = application(observer)
    for row in rows:
        if boot is None:
            boot = UUID(row["_BOOT_ID"])
        if UUID(row["_BOOT_ID"]) != boot:
            raise ValueError("mixed boots")
        receipt = int(row["__MONOTONIC_TIMESTAMP"]) / 1e6
        if observer is not None and (first is None or not first - .25 <= receipt <= last + .25):
            continue
        msg = row["MESSAGE"]
        if not isinstance(msg, str) or not re.search(
                "rear DMA |73C2 (GPC3|GPIO) upload|companion SRAM CRC32|FLITE drain timed out|"
                "panfrost .*js fault|vblank wait timed out", msg):
            continue
        at = int(row["_SOURCE_MONOTONIC_TIMESTAMP"])
        if previous is not None and previous > at:
            raise ValueError("unordered kernel source timestamps")
        previous = at
        if "rear DMA preparing sensor" in msg:
            if current is not None:
                yield current
            current = dict(event="cycle", utc=utc(row), receipt=receipt, prepareUs=at,
                           path="unmarked", drainTimeout=False, crcOK=None, faults=0)
        elif "js fault" in msg or "vblank wait timed out" in msg:
            phase = "outside"
            if current is not None:
                phase = "stopping" if "stopUs" in current else "streaming" if "onUs" in current else "preparing"
                current["faults"] += 1
            yield dict(event="gpu" if "js fault" in msg else "vblank", utc=utc(row),
                       receipt=receipt, rearPhase=phase)
        elif current is None:
            # A rear sensor-only test can also produce a valid CRC.
            if "companion SRAM CRC32" in msg or "73C2" in msg:
                continue
            if re.search("rear DMA (sensor stream enabled|stopping FLITE0|shutdown status)|FLITE drain timed out", msg):
                yield dict(event="orphan", utc=utc(row), receipt=receipt)
        elif m := re.search(r"73C2 (GPC3|GPIO) upload (\d+) bytes in (\d+) ms", msg):
            current.update(path=m[1], size=int(m[2]), uploadMs=int(m[3]))
        elif m := re.search(r"companion SRAM CRC32 (\w+) expected (\w+)", msg):
            current["crcOK"] = current["crcOK"] is not False and m[1] == m[2] == "1c5e8d18"
        elif "rear DMA sensor stream enabled" in msg:
            current.update(onUs=at, prepareMs=(at - current["prepareUs"]) / 1000)
        elif "rear DMA stopping FLITE0" in msg:
            current.update(stopUs=at)
            if "onUs" in current:
                current["streamUs"] = at - current["onUs"]
        elif "FLITE drain timed out" in msg:
            current["drainTimeout"] = True
        elif m := re.search(r"rear DMA shutdown status (-?\d+)", msg):
            current["status"] = int(m[1])
            if "stopUs" in current:
                current["shutdownUs"] = at - current["stopUs"]
            yield current
            current = None
    if current is not None:
        yield current


def summarize(events):
    groups = {}
    for path in sorted({e["path"] for e in events if e["event"] == "cycle"}):
        group = [e for e in events if e.get("path") == path]
        complete = [e for e in group if "streamUs" in e and "shutdownUs" in e]
        prep = [e["prepareMs"] for e in complete]
        upload = [e["uploadMs"] for e in group if "uploadMs" in e]
        groups[path] = dict(attempts=len(group), complete=len(complete),
                            crcOK=sum(e["crcOK"] is True for e in group),
                            shutdownOK=sum(e["status"] == 0 for e in complete),
                            stoppedWithin10ms=sum(e["streamUs"] <= 10000 for e in complete),
                            drainTimeouts=sum(e["drainTimeout"] for e in group),
                            medianPrepareMs=median(prep) if prep else None,
                            uploadMsRange=[min(upload), max(upload)] if upload else None)
    return dict(paths=groups, gpu=sum(e["event"] == "gpu" for e in events),
                vblank=sum(e["event"] == "vblank" for e in events),
                orphanEvents=sum(e["event"] == "orphan" for e in events))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=Path)
    parser.add_argument("--observer", type=Path, help="only journal receipts near the observed application")
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    observer = None
    if args.observer:
        observer = [json.loads(x) for x in args.observer.read_text().splitlines()]
        print(json.dumps(receiver_history(observer)))
    with args.kernel.open() as source:
        events = list(cycles((json.loads(x) for x in source), observer))
    print(json.dumps(summarize(events)))
    if args.details:
        for event in events:
            print(json.dumps(event))


if __name__ == "__main__":
    main()
