#!/usr/bin/env python3
"""Correlate this boot's wpa_supplicant outages with local PCIe samples.

Run on the phone. Supply only live.log files from this boot, in time order.
Report no network names, hardware addresses or journal payloads. Timestamps
in the sample log use the phone's local clock.
"""
import argparse
from collections import Counter
from datetime import datetime
import json
import gzip
from pathlib import Path
import re
import subprocess


def episodes(events):
    outage = None
    for at, message in events:
        match = re.search(r"\bwlp1s0: CTRL-EVENT-(CONNECTED|DISCONNECTED|ASSOC-REJECT)\b", message)
        if not match:
            continue
        if match[1] == "DISCONNECTED":
            if outage is None:
                outage = dict(start=at, reasons=[], rejects=0)
            reason = re.search(r"\breason=(\d+)\b", message)
            outage["reasons"].append(int(reason[1]) if reason else None)
        elif outage is not None:
            if match[1] == "CONNECTED":
                yield dict(outage, end=at)
                outage = None
            else:
                outage["rejects"] += 1
    if outage is not None:
        yield dict(outage, end=None)


def journal(monotonic=False):
    command = ["journalctl", "-b", "-u", "wpa_supplicant", "--no-pager", "-o", "json",
               "--output-fields=MESSAGE", "--grep=wlp1s0: CTRL-EVENT-(DISCONNECTED|CONNECTED|ASSOC-REJECT)"]
    for line in subprocess.check_output(command).splitlines():
        record = json.loads(line)
        field = "__MONOTONIC_TIMESTAMP" if monotonic else "__REALTIME_TIMESTAMP"
        yield int(record[field]) / 1e6, record["MESSAGE"]


def samples(paths, boot=None, monotonic=False):
    last = None
    for path in paths:
        opener = gzip.open if path.suffix == ".gz" else open
        identified = False
        with opener(path, "rt") as file:
            for line in file:
                if line.startswith("# watch start ") and " boot=" in line:
                    recorded = line.split(" boot=", 1)[1].split()[0]
                    if boot is not None and recorded != boot:
                        raise ValueError("multiple boots or wrong journal for " + str(path))
                    boot = recorded
                    identified = True
                if not line.startswith("S ") or not line.endswith("\n"):
                    continue
                _, day, clock, *pairs = line.split()
                sample = dict(pair.split("=", 1) for pair in pairs)
                if monotonic:
                    if not identified or not sample.get("monoNs", "").isdecimal():
                        raise ValueError("missing boot ID or monotonic timestamp in " + str(path))
                    at = int(sample["monoNs"]) / 1e9
                else:
                    at = datetime.fromisoformat(day + "T" + clock).timestamp()
                if last is not None and last >= at:
                    raise ValueError("check clock changes, file order or duplicated samples")
                last = at
                yield at, sample


class Metrics:
    def __init__(self):
        self.count = 0
        self.issues = Counter()
        self.gap = 0
        self.first = self.last = None

    def add(self, at, sample):
        self.count += 1
        if self.first is None:
            self.first = (at, sample)
        else:
            self.gap = max(self.gap, at - self.last[0])
        self.last = (at, sample)
        if (sample.get("ep"), sample.get("rp")) != ("43e914e4", "a574144d"):
            self.issues["idAbnormal"] += 1
        if sample.get("to") != "0":
            self.issues["timeoutsOrUnknown"] += 1
        if sample.get("kmsgLost", "0") != "0":
            self.issues["kernelLogOverrun"] += 1
        if sample.get("carrier") == "0":
            self.issues["carrierDown"] += 1

    def result(self):
        if not self.count:
            return {"samples": 0}
        irq = [s.get("irq58", "") for _, s in (self.first, self.last)]
        delta = int(irq[1]) - int(irq[0]) if all(n.isdecimal() for n in irq) else None
        return {"samples": self.count, "span": round(self.last[0] - self.first[0], 3),
                "maxGap": round(self.gap, 3), "msiDelta": delta, "issues": dict(self.issues)}


def signal(sample):
    value = sample.get("sig", "")
    return int(value) if re.fullmatch(r"-?\d+", value) else None


def correlate(rows, events, overall=None, monotonic=False):
    # Keep just first, last and aggregate counts even if the link is down for
    # hours. A row at the exact recovery instant belongs to the next interval.
    overall = Metrics() if overall is None else overall
    it = iter(rows)
    current = next(it, None)
    pending = last_end = None
    for episode in (*episodes(events), None):
        start = episode["start"] if episode else float("inf")
        while current and current[0] < start:
            if (pending and pending["bracketed"] and pending["firstSignalAfter"] is None
                    and current[0] - last_end < 2):
                pending["firstSignalAfter"] = signal(current[1])
            overall.add(*current)
            current = next(it, None)
        if pending:
            yield pending
        if episode is None:
            break
        start, end = episode.pop("start"), episode.pop("end")
        prev = overall.last
        window = Metrics()
        while current and (end is None or current[0] < end):
            overall.add(*current)
            window.add(*current)
            current = next(it, None)
        if monotonic:
            episode["monotonicSec"] = round(start, 6)
        else:
            episode["local"] = datetime.fromtimestamp(start).isoformat(timespec="milliseconds")
        episode["duration"] = round(end - start, 3) if end is not None else None
        episode["bracketed"] = bool(prev and current and end is not None and
                                    0 <= start - prev[0] <= 2 and 0 <= current[0] - end <= 2)
        episode.update(window.result())
        if episode["bracketed"]:
            episode["preSignal"] = signal(prev[1])
            episode["firstSignalAfter"] = None
        pending, last_end = episode, end


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--events", type=Path, help="replay sanitized events in the sample clock's timezone")
    parser.add_argument("--save-events", type=Path, help="write numeric timestamps and event codes only")
    parser.add_argument("--monotonic", action="store_true",
                        help="use monoNs and journal monotonic time for one boot, even across NTP steps")
    args = parser.parse_args()
    if args.events and args.save_events:
        parser.error("use --events or --save-events")
    boot = None if args.events else Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if args.events:
        events = [json.loads(line) for line in args.events.read_text().splitlines()]
        if args.monotonic:
            if not events or not isinstance(events[0], dict) or not events[0].get("monotonicBoot"):
                parser.error("monotonic replay requires events saved with --monotonic")
            boot = events.pop(0)["monotonicBoot"]
        elif events and isinstance(events[0], dict):
            parser.error("replay these events with --monotonic")
    else:
        events = list(journal(args.monotonic))
    if args.save_events:
        with args.save_events.open("x") as out:
            if args.monotonic:
                print(json.dumps({"monotonicBoot": boot}), file=out)
            for at, message in events:
                match = re.search(r"\bwlp1s0: CTRL-EVENT-(CONNECTED|DISCONNECTED|ASSOC-REJECT)\b", message)
                if match:
                    reason = re.search(r"\breason=(\d+)\b", message)
                    desc = match[0] + (" " + reason[0] if reason else "")
                    print(json.dumps([at, desc]), file=out)
    total = Metrics()
    result = list(correlate(samples(args.paths, boot, args.monotonic), events, total, args.monotonic))
    print(json.dumps(total.result()))
    for event in result:
        print(json.dumps(event))


if __name__ == "__main__":
    main()
