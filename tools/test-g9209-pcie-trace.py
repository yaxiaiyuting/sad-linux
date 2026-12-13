#!/usr/bin/env python3
"""Offline tests for the read-only SM-G9209 sideband trace."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("trace", Path(__file__).with_name("g9209-pcie-trace.py"))
trace = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trace)


class TraceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "driver").symlink_to(self.root)
        self.probe = object.__new__(trace.Probe)
        self.probe.gates = bytearray(b"\xff" * 4096)
        self.probe.pmu = bytearray(4096)
        self.probe.elbi = bytearray(4096)
        struct.pack_into("<I", self.probe.pmu, 0x71c, 1)
        struct.pack_into("<I", self.probe.gates, 0xf00, 1)
        struct.pack_into("<I", self.probe.elbi, 0x02c, 1)
        struct.pack_into("<I", self.probe.elbi, 0x074, 0x033f0011)
        struct.pack_into("<I", self.probe.elbi, 0x008, 0x60000)
        overrides = patch.multiple(trace, PLATFORM=self.root, interrupts=lambda: {"msi": 0})
        overrides.start()
        self.addCleanup(overrides.stop)

    def test_no_config_even_on_first_read(self):
        with patch.object(trace, "pci_id", side_effect=AssertionError("unexpected config read")), \
                patch.object(trace, "emit") as emit:
            trace.trace(self.probe, .03, .01, None)
        self.assertEqual(emit.call_args_list[0].kwargs["state"], "sideband")
        self.assertNotIn("rp", emit.call_args_list[0].kwargs)
        self.assertEqual(emit.call_args_list[-1].kwargs["transitions"], 0)

    def test_cache_only(self):
        board = self.root / "dt"
        (board / "pcie@157b0000").mkdir(parents=True)
        (board / "model").write_bytes(trace.MODEL + b"\0")
        (self.root / "of_node").symlink_to(board / "pcie@157b0000")
        driver = self.root / "exynos7420-pcie"
        driver.mkdir()
        (self.root / "driver").unlink()
        (self.root / "driver").symlink_to(driver)
        cache = self.root / "wifi_dbi_history"
        with patch.object(trace, "DT", board), patch.object(trace, "Probe", side_effect=AssertionError), \
                patch.object(trace, "pci_id", side_effect=AssertionError), patch.object(trace, "emit") as emit, \
                patch.object(trace.sys, "argv", ["trace", "--dbi-history"]):
            with self.assertRaises(SystemExit):
                trace.main()
            cache.write_text("unknown\nid\natu\nmsi\n")
            with self.assertRaises(ValueError):
                trace.cached_dbi()
            cache.write_text("v1 monotonic_ns\nid\natu\nmsi\n")
            trace.main()
            self.assertEqual(emit.call_args.args[0], "cached-dbi")
            self.assertLessEqual(emit.call_args.kwargs["startNs"], emit.call_args.kwargs["doneNs"])
            with patch.object(trace.sys, "argv", ["trace", "--cfg-history"]):
                with self.assertRaises(SystemExit):
                    trace.main()
                child = self.root / "wifi_cfg_history"
                child.write_text(cache.read_text())
                with self.assertRaises(SystemExit):
                    trace.main()
                child.write_text("v1 monotonic_ns cfg0_waits status value\nprev\nwait\nbad\n")
                trace.main()
                self.assertEqual(emit.call_args.args[0], "cached-cfg")
                self.assertEqual(emit.call_args.kwargs["data"][2], "wait")
            (board / "model").write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                trace.cached_dbi()

    def test_irq_signatures(self):
        healthy = self.probe.read(False)
        struct.pack_into("<I", self.probe.elbi, 0x014, 1)
        first = self.probe.read(False)
        self.assertEqual(trace.reason(healthy, first, "sideband"), "enSpecial-change")
        struct.pack_into("<I", self.probe.elbi, 0x008, 0x2003c)
        failed = self.probe.read(False)
        self.assertEqual(trace.reason(first, failed, "sideband"), "special-rise")
        self.assertEqual(trace.reason(healthy, failed, "sideband"), "special-rise")
        self.assertEqual(trace.reason(failed, first, "sideband"), "special-fall")
        self.assertIsNone(trace.reason(failed, failed, "sideband"))
        for bit in (3, 4, 5, 18):
            early = dict(healthy, special=healthy["special"] ^ (1 << bit))
            self.assertEqual(trace.reason(healthy, early, "sideband"), "special-bits-change")

    def test_read_bounds_without_extra_accesses(self):
        with patch.object(trace, "word", wraps=trace.word) as read, \
                patch.object(trace.time, "monotonic_ns", side_effect=range(1, 8)), \
                patch.object(trace, "pci_id", side_effect=["a574144d", "ffffffff"]) as config:
            row = self.probe.read(True)
        self.assertEqual(config.call_count, 2)
        self.assertEqual([c.args[1] for c in read.call_args_list if c.args[0] is self.probe.elbi],
                         list(trace.ELBI.values()))
        self.assertEqual([row[k] for k in ("specialStartNs", "specialDoneNs", "enSpecialStartNs",
                                          "enSpecialDoneNs", "monoNs", "rpDoneNs", "epDoneNs")],
                         list(range(1, 8)))
        self.assertEqual(row["state"], "endpoint-ff")

    def test_unreadable_elbi_blocks_config_and_false_edge(self):
        previous = self.probe.read(False)
        for reg in (0x008, 0x014, 0x02c, 0x074):
            saved = self.probe.elbi[reg:reg + 4]
            struct.pack_into("<I", self.probe.elbi, reg, 0xffffffff)
            with patch.object(trace, "pci_id", side_effect=AssertionError("unexpected config read")):
                bad = self.probe.read(True)
                self.assertEqual(trace.reason(previous, bad, "sideband"), "elbi-unreadable")
                self.assertIsNone(trace.reason(bad, bad, "elbi-unreadable"))
                self.assertEqual(trace.reason(bad, previous, "elbi-unreadable"), "elbi-readable")
            self.probe.elbi[reg:reg + 4] = saved

    def test_checkpoints_reuse_sideband_samples(self):
        now = [0.]

        def advance(delay):
            now[0] += delay

        with patch.object(trace, "pci_id", side_effect=AssertionError("unexpected config read")), \
                patch.object(trace.time, "monotonic", side_effect=lambda: now[0]), \
                patch.object(trace.time, "sleep", side_effect=advance), \
                patch.object(self.probe, "read", wraps=self.probe.read) as read, \
                patch.object(trace, "emit") as emit:
            trace.trace(self.probe, 61, .25, None, checkpoint=30)
        self.assertEqual(read.call_count, 244)
        self.assertEqual([c.args[0] for c in emit.call_args_list],
                         ["observation", "checkpoint", "checkpoint", "end"])
        self.assertEqual([c.kwargs["t"] for c in emit.call_args_list[1:3]], [30., 60.])
        self.assertEqual(emit.call_args_list[-1].kwargs["transitions"], 0)

    def test_no_elbi_on_power_or_gate_failure(self):
        self.probe.elbi = None
        for region, offset in [(self.probe.pmu, 0x71c), (self.probe.gates, 0xf00),
                               *((self.probe.gates, reg) for reg in trace.GATES)]:
            original = region[offset:offset + 4]
            struct.pack_into("<I", region, offset, 0)
            self.assertEqual(self.probe.read(False)["state"], "clock-or-power")
            region[offset:offset + 4] = original
        (self.root / "driver").unlink()
        self.assertEqual(self.probe.read(False)["state"], "unbound")

    def test_root_failure_blocks_downstream(self):
        with patch.object(trace, "pci_id", return_value="ffffffff") as read:
            self.assertEqual(self.probe.read(True)["state"], "root-ff")
            read.assert_called_once_with(trace.ROOT)

    def test_unreadable_power_or_qchannel_skips_elbi_and_pci(self):
        self.probe.elbi = None
        with patch.object(trace, "pci_id", side_effect=AssertionError("unexpected config read")):
            for region, offset in ((self.probe.pmu, 0x71c), (self.probe.gates, 0xf00)):
                struct.pack_into("<I", region, offset, 0xffffffff)
                self.assertEqual(self.probe.read(True)["state"], "clock-or-power")
                struct.pack_into("<I", region, offset, 1)


if __name__ == "__main__":
    unittest.main()
