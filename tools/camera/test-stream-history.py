#!/usr/bin/env python3
"""Replay the timing edge cases without a phone, journal or session bus."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("history", Path(__file__).with_name("stream-history.py"))
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)
BOOT = "12345678123456781234567812345678"


def row(stamp, message, receipt=None):
    return {"_BOOT_ID": BOOT, "__MONOTONIC_TIMESTAMP": str(receipt or stamp),
            "__REALTIME_TIMESTAMP": "1797037856067107",
            "_SOURCE_MONOTONIC_TIMESTAMP": str(stamp), "MESSAGE": message}


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.rows = [
            row(30574706423, "rear DMA preparing sensor and CSIS0"),
            row(30584302000, "companion SRAM CRC32 1c5e8d18 expected 1c5e8d18"),
            row(30584624456, "rear DMA sensor stream enabled", 30585337663),
            row(30584626084, "rear DMA stopping FLITE0, sensor active 1", 30585338069),
            row(30584696153, "FLITE drain timed out, status2=0x0", 30585408044),
            row(30584710314, "rear DMA shutdown status -110", 30585424059)]

    def test_source_clock(self):
        events = list(history.cycles(self.rows))
        self.assertEqual(events[0]["streamUs"], 1628)
        self.assertEqual(events[0]["shutdownUs"], 84230)
        group = history.summarize(events)["paths"]["unmarked"]
        self.assertEqual((group["complete"], group["shutdownOK"], group["drainTimeouts"]), (1, 0, 1))

    def test_fault_boundaries(self):
        self.rows.insert(3, row(30584624500, "panfrost 14ac0000.gpu: js fault", 30585337800))
        self.rows.append(row(30585500000, "vblank wait timed out"))
        events = list(history.cycles(self.rows))
        self.assertEqual([e.get("rearPhase") for e in events], ["streaming", None, "outside"])
        self.assertEqual(events[1]["faults"], 1)

    def test_incomplete(self):
        self.rows.insert(1, row(30575300000, "73C2 GPC3 upload 200112 bytes in 844 ms"))
        self.rows[2]["MESSAGE"] = "companion SRAM CRC32 bad expected 1c5e8d18"
        events = list(history.cycles(self.rows[:-1]))
        group = history.summarize(events)["paths"]["GPC3"]
        self.assertEqual((group["attempts"], group["complete"], group["crcOK"]), (1, 0, 0))
        self.assertEqual(group["uploadMsRange"], [844, 844])
        self.assertEqual(history.summarize(list(history.cycles(self.rows[-1:])))["orphanEvents"], 1)

    def test_observer(self):
        header = dict(t=30000, event="waiting", boot=str(history.UUID(BOOT)))
        close = dict(t=30586, event="end")
        self.assertFalse(list(history.cycles(self.rows, [header, close])))
        obs = [header, dict(t=30574, event="application"), close]
        self.assertEqual(len(list(history.cycles(self.rows, obs))), 1)
        self.assertFalse(list(history.cycles(self.rows, [header, dict(t=30600, event="application")])))
        header["boot"] = "0" * 32
        with self.assertRaisesRegex(ValueError, "mixed boots"):
            list(history.cycles(self.rows, obs))

    def test_observed_switch(self):
        rows = [dict(t=1, event="waiting", boot=BOOT), dict(t=2, event="application"),
                dict(t=3.1, event="stream", side="rear", startNs=3000000000),
                dict(t=3.1, event="first-buffer-seen", side="rear", frames=2),
                dict(t=6, event="stop", side="rear", frames=81, discard=9, errors=0, syncLost=0,
                     status=0, maxProgressGapMs=240, maxPollMs=200),
                dict(t=6.25, event="stream", side="front", startNs=6200000000),
                dict(t=6.5, event="first-buffer-seen", side="front", frames=6)]
        a, b = history.receiver_history(rows)["receivers"]
        self.assertEqual((a["firstSeenMs"], a["applicationToFirstSeenMs"], a["receiverFps"]), (100, 1100, 27))
        self.assertEqual((a["maxProgressGapMs"], a["maxPollMs"]), (240, 200))
        self.assertEqual((b["stopToFirstSeenMs"], b["firstSeenMs"], b["closed"]), (500, 300, False))
        self.assertEqual(history.receiver_history(rows[:1])["receivers"], [])
        with self.assertRaisesRegex(ValueError, "regressed"):
            history.receiver_history(rows + [dict(t=8, event="stop", side="front", frames=2, discard=1)])

    def test_short_cycle_without_observed_frame(self):
        rows = [dict(t=1, event="waiting", boot=BOOT), dict(t=2, event="application"),
                dict(t=3, event="stream", side="rear", startNs=3000000000),
                dict(t=3.04, event="stop", side="rear", frames=0, discard=0, status=-110)]
        item, = history.receiver_history(rows)["receivers"]
        self.assertEqual((item["firstSeenMs"], item["receiverFps"], item["status"]), (None, None, -110))
        with self.assertRaisesRegex(ValueError, "missing stream"):
            history.receiver_history(rows[:2] + rows[3:])

    def test_clock_order(self):
        with self.assertRaisesRegex(ValueError, "unordered kernel"):
            list(history.cycles(reversed(self.rows)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
