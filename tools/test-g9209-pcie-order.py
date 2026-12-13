#!/usr/bin/env python3
"""Replay the failure sequences without opening any devices."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("order", Path(__file__).with_name("g9209-pcie-order.py"))
order = importlib.util.module_from_spec(spec)
spec.loader.exec_module(order)

BOOT = "00000000-0000-0000-0000-000000000001"
HEADER = dict(event="start", boot=BOOT, configSeconds=None, intervalMs=250)


def sample(t, special=0x60000, enable=0, timed=True):
    ns = int(t * 1e9)
    row = dict(event="observation", state="sideband", t=t, special=special, enSpecial=enable,
               link=0x3000011, ltssm=17, gic=33, msi=33)
    if timed:
        row.update(specialStartNs=ns + 1, specialDoneNs=ns + 2, enSpecialStartNs=ns + 3,
                   enSpecialDoneNs=ns + 4)
    return row


class TestOrder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.trace = Path(tmp.name) / "trace"
        self.ids = Path(tmp.name) / "live.log"

    def replay(self, *rows, ids=False):
        self.trace.write_text("".join(json.dumps(r) + "\n" for r in [HEADER, *rows]))
        return order.report(self.trace, [self.ids] if ids else [])

    def snapshot(self, **fields):
        base = dict(event="cached-dbi", boot=BOOT, startNs=4100000000, doneNs=4200000000,
                    data=["v1 monotonic_ns",
                          "id 400000000 400000020 a574144d 900000000 900000100 0 0 00000000",
                          "atu 100000 100020 80000000 2000000000 2000000001 2100000000 2100000001 80000000",
                          "msi 4100000001 4100000002 00000000 0 0 0 0 00000000"])
        base.update(fields)
        self.ids.write_text(json.dumps(base))
        return base

    def test_dbi_preread_and_recovery(self):
        self.replay(sample(1), sample(2, 0x2003c, 1))
        self.snapshot()
        report = order.report(self.trace, dbi=self.ids)
        self.assertEqual(report["order"]["specialBit2 vs dbi-id"], "second-before-first")
        self.assertEqual(report["order"]["specialBit2 vs dbi-atu"], "overlap")
        self.assertEqual(report["order"]["specialBit2 vs dbi-msi"], "unresolved")
        self.assertEqual(report["changes"]["dbi-atu"]["after"]["word"], "80000000")
        self.assertEqual(report["changes"]["dbi-msi"]["state"], "no-ones")
        self.assertEqual(report["idRows"], 0)

    def test_dbi_missing_baselines(self):
        rows = ["v1 monotonic_ns", "id 1 2 00000000 3 4 0 0 00000000",
                "atu 0 0 00000000 0 0 0 0 00000000", "msi 0 0 00000000 11 12 0 0 00000000"]
        self.snapshot(data=rows)
        result = order.dbi_edges(self.ids, BOOT)
        self.assertEqual([item["state"] for item in result.values()],
                         ["unexpected-id", "unobserved", "already-ones"])
        self.assertFalse(any("boundsNs" in item for item in result.values()))

    def test_dbi_rejects_mixed_data(self):
        base = self.snapshot()["data"]
        for overrides in (dict(boot="00000000-0000-0000-0000-000000000002"), dict(startNs=4500000000),
                          dict(doneNs=4100000001), dict(event="start"), dict(data=base[:-1])):
            self.snapshot(**overrides)
            with self.assertRaises(ValueError):
                order.dbi_edges(self.ids, BOOT)
        for row in ("msi 400000001 400000100 00000001 0 0 0 0 00000000",
                    "msi 1 2 00000001 1 2 0 0 00000000", "msi 3 2 00000001 0 0 0 0 00000000",
                    "msi 0 0 00000001 0 0 0 0 00000000", "msi 1 2 ffffffff 0 0 0 0 00000000",
                    "msi 1 2 00000000 0 0 5 6 00000000", "id 1 2 00000000 0 0 0 0 00000000"):
            self.snapshot(data=base[:3] + [row])
            with self.assertRaises(ValueError):
                order.dbi_edges(self.ids, BOOT)

    def cfg(self, prev="10 20 0 0 43e914e4", wait="0 0 0 0 00000000",
            bad="30 40 0 0 ffffffff", **overrides):
        data = ["v1 monotonic_ns cfg0_waits status value", "prev " + prev,
                "wait " + wait, "bad " + bad]
        self.snapshot(event="cached-cfg", data=data, **overrides)
        return order.cfg_edge(self.ids, BOOT)

    def test_cfg_mapping_and_real_read(self):
        result = self.cfg()
        self.assertEqual(result["state"], "read-ones")
        self.assertEqual(result["boundsNs"], [10, 40])
        delayed = "30 9000031 1 134 ffffffff"
        result = self.cfg(wait=delayed, bad=delayed)
        self.assertEqual(result["state"], "mapping-failed")
        self.assertEqual(result["bad"]["durationNs"], 9000001)
        self.assertEqual(result["bad"]["cfg0Waits"], 1)
        self.replay(sample(1), sample(2, 0x2003c))
        report = order.report(self.trace, cfg=self.ids)
        self.assertEqual(report["order"]["specialBit2 vs cfg-id"], "second-before-first")
        empty = "0 0 0 0 00000000"
        self.assertNotIn("boundsNs", self.cfg(prev=empty))
        self.assertEqual(self.cfg(prev=empty, bad=empty)["state"], "unobserved")
        self.assertEqual(self.cfg(bad=empty)["state"], "no-bad-sample")
        self.assertNotIn("boundsNs", self.cfg(prev="10 20 0 0 00000000"))
        self.assertEqual(self.cfg(wait="1 8 1 0 43e914e4")["wait"]["startNs"], 1)

    def test_cfg_consistency(self):
        for params in (dict(boot="00000000-0000-0000-0000-000000000005"),
                       dict(doneNs=29, startNs=27), dict(bad="30 40 1 134 ffffffff"),
                       dict(prev="10 31 0 0 43e914e4"), dict(wait="1 5 0 0 43e914e4"),
                       dict(wait="1 5 1 0 ffffffff"), dict(bad="0 0 0 0 ffffffff"),
                       dict(prev="10 20 1 0 43e914e4"), dict(wait="10 20 1 0 43e914e4"),
                       dict(bad="30 40 0 1 ffffffff"), dict(bad="30 40 0 134 00000000"),
                       dict(bad="30 40 -1 0 ffffffff"), dict(bad="30 40 0 0 43e914e4")):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.cfg(**params)

    def test_pretrigger_ring(self):
        start = sample(1)
        trigger = sample(2, 0x2003c)
        report = self.replay(start, trigger, dict(start, event="before"), sample(3, 0x2003c, 1))
        self.assertEqual(report["retained"], 3)
        self.assertEqual(report["order"]["specialBit2 vs enSpecialBit0"], "first-before-second")
        self.assertEqual(report["changes"]["specialBit2"]["boundsNs"], [1000000001, 2000000002])
        report = self.replay(start, sample(1.5, enable=1), sample(2, enable=1), sample(3, 0x2003c, 1))
        self.assertEqual(report["order"]["specialBit2 vs enSpecialBit0"], "second-before-first")

    def test_simultaneous_and_adjacent(self):
        for middle in ([], [sample(2, enable=1)]):
            # In the adjacent case +0x008 was read before +0x014. A change
            # in between is possible, despite distinct first affected rows.
            report = self.replay(sample(1), *middle, sample(3, 0x2003c, 1))
            self.assertEqual(report["order"]["specialBit2 vs enSpecialBit0"], "overlap")

    def test_missing_and_old_samples(self):
        bad = sample(5, 0x2003c, 1)
        report = self.replay(sample(1, timed=False), bad)
        self.assertEqual(report["order"]["specialBit2 vs enSpecialBit0"], "unresolved")
        report = self.replay(dict(sample(1, 0xffffffff, 0xffffffff), state="elbi-unreadable"), bad)
        self.assertEqual(report["changes"]["specialBit2"]["state"], "already-bad")
        self.assertEqual(report["invalid"], 1)
        self.assertIsNone(report["end"])

    def test_id_bounds_and_wrong_boot(self):
        header = f"# watch start 2026-12-12 10:00:00 interval=250ms boot={BOOT}\n"
        entries = ("S 2026-12-12 10:00:00 ep=43e914e4 rp=a574144d monoNs=100 rpDoneNs=120 epDoneNs=130\n"
                   "S 2026-12-12 10:00:01 ep=ffffffff rp=a574144d monoNs=150 rpDoneNs=170 epDoneNs=190\n"
                   "S 2026-12-12 10:00:02 ep=SKIP rp=ffffffff monoNs=200 rpDoneNs=250 epDoneNs=na\n")
        self.ids.write_text(header + entries)
        report = self.replay(sample(1), sample(2, 0x2003c, 1), ids=True)
        self.assertEqual(report["changes"]["rp"]["boundsNs"], [150, 250])
        self.assertEqual(report["changes"]["ep"]["boundsNs"], [120, 190])
        self.assertEqual(report["order"]["rp vs ep"], "overlap")
        self.assertEqual(report["order"]["specialBit2 vs ep"], "second-before-first")
        for data in (entries, (header + entries).replace(BOOT, "wrong"),
                     header + entries.replace("monoNs", "other"),
                     header + entries.replace("rpDoneNs=120", "rpDoneNs=90")):
            self.ids.write_text(data)
            with self.assertRaises(ValueError):
                self.replay(sample(1), ids=True)

    def test_reject_invalid_sequences(self):
        for rows in ([sample(1), sample(1, enable=1)], [sample(1), HEADER],
                     [dict(sample(1), rp="ffffffff")], [dict(sample(1), specialDoneNs=10)],
                     [sample(1), dict(event="end", samples=0)]):
            with self.assertRaises(ValueError):
                self.replay(*rows)


if __name__ == "__main__":
    unittest.main()

