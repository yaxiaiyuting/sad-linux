#!/usr/bin/env python3
"""Replay one SM-G9209 sideband trace and optionally the same boot's timed ID log.

Recorders emit the trigger before the retained history. Sort on the monotonic
clock and collapse identical observations. A change is only bracketed by
read intervals. Even disjoint brackets do not establish physical causality.
"""
import argparse
import importlib.util
import itertools
import json
import math
from pathlib import Path
import re
from uuid import UUID


def read_trace(path):
    records = {}
    end = None
    with path.open() as stream:
        header = json.loads(next(stream, "{}"))
        if header.get("event") != "start" or "configSeconds" not in header:
            raise ValueError("expected trace header")
        for line in stream:
            row = json.loads(line)
            kind = row.pop("event")
            if end is not None:
                raise ValueError("data after end of trace")
            if kind == "end":
                end = row
                continue
            if kind not in {"observation", "before", "after", "checkpoint"}:
                raise ValueError(f"unexpected record {kind}")
            t = row["t"]
            if not math.isfinite(t) or t < 0:
                raise ValueError("invalid monotonic timestamp")
            for key in ("reason", "previous"):
                row.pop(key, None)
            if header["configSeconds"] is None and ("rp" in row or "ep" in row):
                raise ValueError("config read in passive trace")
            if records.setdefault(t, row) != row:
                raise ValueError("conflicting samples at same monotonic time")
    if not records or end is not None and end["samples"] < len(records):
        raise ValueError("inconsistent sample count")
    return header, [records[t] for t in sorted(records)], end


class FirstLoss:
    def __init__(self):
        self.last_good = None
        self.result = {"state": "unobserved"}

    def add(self, t, bad, start, done):
        if (start is not None or done is not None) and not (
                type(start) is int and type(done) is int and 0 <= start <= done):
            raise ValueError("invalid read interval")
        if "firstBadSec" in self.result:
            return
        if not bad:
            self.last_good = t, start
            self.result = {"state": "no-bad-sample"}
        elif self.last_good is None:
            self.result = {"state": "already-bad", "firstBadSec": t}
        else:
            last, begin = self.last_good
            self.result = {"state": "changed", "lastGoodSec": last, "firstBadSec": t}
            if begin is not None and done is not None:
                if done < begin:
                    raise ValueError("nonmonotonic change interval")
                self.result["boundsNs"] = [begin, done]


def ordering(a, b):
    if "boundsNs" not in a or "boundsNs" not in b:
        return "unresolved"
    start_a, end_a = a["boundsNs"]
    start_b, end_b = b["boundsNs"]
    if end_a < start_b:
        return "first-before-second"
    if end_b < start_a:
        return "second-before-first"
    return "overlap"


def external_ids(paths, boot):
    # Use the same boot and monotonic checks as the association-event replay.
    spec = importlib.util.spec_from_file_location("events", Path(__file__).with_name("g9209-wifi-events.py"))
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    for t, fields in loader.samples(paths, boot=boot, monotonic=True):
        yield t, fields


def dbi_edges(path, boot):
    """Bracket observed values only. Normal MSI status need not be non-zero."""
    obj = json.loads(path.read_text())
    if obj.get("event") != "cached-dbi" or UUID(obj["boot"]) != UUID(boot):
        raise ValueError("not a DBI snapshot of this boot")
    start, done, rows = obj["startNs"], obj["doneNs"], obj["data"]
    if not (type(start) is int and type(done) is int and 0 < start <= done):
        raise ValueError("invalid DBI snapshot time")
    if not isinstance(rows, list) or len(rows) != 4 or rows[0] != "v1 monotonic_ns":
        raise ValueError("unsupported DBI history")
    result, intervals = {}, []
    for name, line in zip(("id", "atu", "msi"), rows[1:]):
        parts = line.split()
        if (len(parts) != 9 or parts[0] != name or
                not all(re.fullmatch("[0-9a-f]{8}", parts[k]) for k in (3, 8))):
            raise ValueError("invalid DBI record")
        record = {}
        previous = 0
        for key, left, right, word in (("before", 1, 2, parts[3]), ("ones", 4, 5, "ffffffff"),
                                       ("after", 6, 7, parts[8])):
            begin, end = int(parts[left]), int(parts[right])
            if begin == end == 0:
                if key != "ones" and word != "00000000":
                    raise ValueError("DBI value without a read")
                continue
            if not (0 < begin <= end <= done and previous <= begin):
                raise ValueError("invalid or out-of-order DBI read")
            if (key != "ones" and word == "ffffffff") or (key == "after" and "ones" not in record):
                raise ValueError("invalid DBI value sequence")
            record[key] = dict(startNs=begin, doneNs=end, word=word)
            intervals.append((begin, end))
            previous = end
        if "ones" not in record:
            record["state"] = "no-ones" if record else "unobserved"
        elif "before" not in record:
            record["state"] = "already-ones"
        elif name == "id" and record["before"]["word"] != "a574144d":
            record["state"] = "unexpected-id"
        else:
            record["state"] = "observed-ones"
            record["boundsNs"] = [record["before"]["startNs"], record["ones"]["doneNs"]]
        result["dbi-" + name] = record
    intervals.sort()
    if any(a[1] > b[0] for a, b in zip(intervals, intervals[1:])):
        raise ValueError("overlapping reads inside DBI lock")
    return result


def cfg_edge(path, boot):
    """Separate a failed generic mapping from a completed read of all ones."""
    obj = json.loads(path.read_text())
    if obj.get("event") != "cached-cfg" or UUID(obj["boot"]) != UUID(boot):
        raise ValueError("not a child config snapshot of this boot")
    start, done, rows = obj["startNs"], obj["doneNs"], obj["data"]
    if not (type(start) is int and type(done) is int and 0 < start <= done):
        raise ValueError("invalid child config snapshot time")
    if (not isinstance(rows, list) or len(rows) != 4 or
            rows[0] != "v1 monotonic_ns cfg0_waits status value"):
        raise ValueError("unsupported child config history")
    record = {}
    for name, line in zip(("prev", "wait", "bad"), rows[1:]):
        parts = line.split()
        if (len(parts) != 6 or parts[0] != name or not re.fullmatch("[0-9a-f]{8}", parts[5])
                or not all(s.isascii() and s.isdigit() for s in parts[1:5])):
            raise ValueError("invalid child config record")
        begin, end, waits, status = map(int, parts[1:5])
        word = parts[5]
        if begin == end == waits == status == 0 and word == "00000000":
            continue
        # This kernel's pci_generic_config_read returns SUCCESSFUL or
        # DEVICE_NOT_FOUND when the mapping callback returns NULL.
        if not (0 < begin <= end <= done and waits < 2**32 and status in (0, 0x86)):
            raise ValueError("invalid child config interval or counter")
        if ((status and word != "ffffffff") or (name == "wait" and not waits) or
                (name == "bad" and word != "ffffffff") or (name == "prev" and word == "ffffffff")):
            raise ValueError("invalid child config value")
        record[name] = dict(startNs=begin, doneNs=end, durationNs=end-begin,
                            cfg0Waits=waits, status=status, word=word)
    prev, wait, bad = (record.get(name) for name in ("prev", "wait", "bad"))
    if prev and bad and prev["doneNs"] > bad["startNs"]:
        raise ValueError("overlapping child ID reads")
    # 'wait' caches the last read with a completed wait. It can duplicate
    # 'bad' or 'prev', or precede both. A successful read need not be present.
    if bad and bad["cfg0Waits"]:
        if wait != bad:
            raise ValueError("missing wait on failed read")
    elif prev and prev["cfg0Waits"]:
        if wait != prev:
            raise ValueError("missing wait on previous read")
    elif wait and (not prev or wait["doneNs"] > prev["startNs"] or wait["word"] == "ffffffff"):
        raise ValueError("inconsistent wait history")
    if not bad:
        record["state"] = "no-bad-sample" if prev else "unobserved"
    else:
        record["state"] = "mapping-failed" if bad["status"] else "read-ones"
        if prev and prev["word"] == "43e914e4":
            record["boundsNs"] = [prev["startNs"], bad["doneNs"]]
    return record


def report(path, samples=(), dbi=None, cfg=None):
    header, rows, end = read_trace(path)
    boot = str(UUID(header["boot"]))
    changes = {key: FirstLoss() for key in ("specialBit2", "enSpecialBit0", "specialBit18Clear", "rp", "ep")}
    changing = 0
    first_link = None
    invalid = 0
    for row in rows:
        if row.get("state") in ("elbi-unreadable", "clock-or-power", "unbound") or any(
                not 0 <= row.get(k, -1) < 0xffffffff for k in ("special", "enSpecial", "link")):
            invalid += 1
            continue
        if first_link is None:
            first_link = row["link"]
        changing |= first_link ^ row["link"]
        for signal, field, mask, active in (("specialBit2", "special", 4, True),
                                            ("enSpecialBit0", "enSpecial", 1, True),
                                            ("specialBit18Clear", "special", 1 << 18, False)):
            changes[signal].add(row["t"], bool(row[field] & mask) == active,
                                row.get(field + "StartNs"), row.get(field + "DoneNs"))
    ids = external_ids(samples, boot) if samples else ((row["t"], row) for row in rows)
    read_count = 0
    for t, row in ids:
        if "rp" not in row:
            continue
        read_count += 1
        start = int(row["monoNs"]) if "monoNs" in row else None
        rp_end = int(row["rpDoneNs"]) if "rpDoneNs" in row else None
        if rp_end is None:
            start = None  # earlier log format has only a sample start
        if row["rp"] in ("a574144d", "ffffffff"):
            changes["rp"].add(t, row["rp"] == "ffffffff", start, rp_end)
        if row.get("ep") in ("43e914e4", "ffffffff"):
            if row["rp"] != "a574144d":
                raise ValueError("endpoint read without a valid root ID")
            ep_end = int(row["epDoneNs"]) if "epDoneNs" in row else None
            changes["ep"].add(t, row["ep"] == "ffffffff", rp_end, ep_end)
    edges = {k: v.result for k, v in changes.items()}
    if dbi:
        edges.update(dbi_edges(dbi, boot))
    if cfg:
        edges["cfg-id"] = cfg_edge(cfg, boot)
    pairs = {" vs ".join((a, b)): ordering(edges[a], edges[b])
             for a, b in itertools.combinations(edges, 2)}
    fields = ("gic", "msi", "special", "enSpecial", "ltssm", "dstate", "pmu", "qch")
    ranges = {}
    for field in fields:
        values = [r[field] for r in rows if field in r]
        if values:
            ranges[field] = [min(values), max(values)]
    return dict(boot=boot, passive=header["configSeconds"] is None, end=end,
                retained=len(rows), invalid=invalid, idRows=read_count,
                firstSec=rows[0]["t"], lastSec=rows[-1]["t"],
                retainedRanges=ranges, linkChangingBits=hex(changing) if first_link is not None else None,
                changes=edges, order=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--samples", type=Path, nargs="+", help="same boot only, with monoNs")
    parser.add_argument("--dbi", type=Path, help="same boot's cached history from --dbi-history")
    parser.add_argument("--cfg", type=Path, help="same boot's child ID results from --cfg-history")
    options = parser.parse_args()
    print(json.dumps(report(options.trace, options.samples, options.dbi, options.cfg), sort_keys=True))

