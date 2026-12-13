#!/usr/bin/env python3
"""Exercise incident grouping, carrier events, pidfile handling and fallbacks offline."""
import errno
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import mock_open, patch

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("samples", HERE / "g9209-pcie-samples.py")
sampler = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sampler)
EVENTS = importlib.util.spec_from_file_location("events", HERE / "g9209-wifi-events.py")
events = importlib.util.module_from_spec(EVENTS)
EVENTS.loader.exec_module(events)


class TestEpisodes(unittest.TestCase):
    def test_clock_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "live.log"
            log.write_text("# watch start interval=250ms boot=a\n"
                           "S 2026-12-12 19:17:44.989 monoNs=1000000000\n"
                           "S 2026-12-12 19:17:44.545 monoNs=1250000000\n"
                           "S 2026-12-12 19:17:44.795 monoNs=1500000000\n")
            with self.assertRaises(ValueError):
                list(events.samples([log]))
            with self.assertRaises(ValueError):
                list(events.samples([log], "b", monotonic=True))
            rows = events.samples([log], "a", monotonic=True)
            [episode] = events.correlate(rows, [(1.2, "wlp1s0: CTRL-EVENT-DISCONNECTED"),
                                               (1.4, "wlp1s0: CTRL-EVENT-CONNECTED")],
                                         monotonic=True)
            self.assertTrue(episode["bracketed"])
            self.assertEqual(episode["samples"], 1)
            self.assertEqual(episode["monotonicSec"], 1.2)
            self.assertNotIn("local", episode)
            log.write_text(log.read_text().replace("monoNs=", "other="))
            with self.assertRaises(ValueError):
                list(events.samples([log], monotonic=True))

    def test_do_not_mix_boot_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "live.log"
            log.write_text("# watch start interval=250ms boot=first\n")
            with self.assertRaises(ValueError):
                list(events.samples([log], "second"))
            self.assertEqual(list(events.samples([log], "first")), [])

    def test_merge_and_coverage(self):
        def event(t, s):
            return t, "wlp1s0: CTRL-EVENT-" + s

        journal = [event(0, "CONNECTED"), (1, "other: CTRL-EVENT-DISCONNECTED"),
                   event(2, "DISCONNECTED reason=0"), event(3, "ASSOC-REJECT"),
                   event(4, "DISCONNECTED reason=3"), event(5, "CONNECTED"),
                   event(12, "DISCONNECTED reason=0")]
        rows = [(t, dict(ep="43e914e4", rp="a574144d", irq58=str(t * 20), to="0",
                         sig="-69", carrier="0" if 2 <= t < 5 else "1")) for t in range(8)]
        total = events.Metrics()
        a, b = list(events.correlate(iter(rows), journal, total))
        self.assertEqual(total.result()["samples"], len(rows))
        self.assertEqual(a["firstSignalAfter"], -69)
        self.assertTrue(a["bracketed"])
        self.assertEqual((a["duration"], a["reasons"], a["rejects"]), (3, [0, 3], 1))
        self.assertEqual((a["issues"], a["msiDelta"]), ({"carrierDown": 3}, 40))
        self.assertIsNone(b["duration"])
        self.assertFalse(b["bracketed"])
        self.assertEqual(b["samples"], 0)

    def test_unreadable_and_timeouts(self):
        stats = events.Metrics()
        stats.add(1, dict(ep="SKIP", rp="ffffffff", to="3", kmsgLost="1"))
        s = stats.result()
        self.assertEqual(s["issues"], dict(idAbnormal=1, timeoutsOrUnknown=1, kernelLogOverrun=1))
        self.assertIsNone(s["msiDelta"])

    def test_signal_must_precede_next_outage(self):
        def event(t, s):
            return t, "wlp1s0: CTRL-EVENT-" + s
        journal = [event(1, "DISCONNECTED"), event(2, "CONNECTED"),
                   event(2.2, "DISCONNECTED"), event(3, "CONNECTED")]
        samples = [(0, {"sig": "-60"}), (2, {"sig": "na"}),
                   (2.3, {"sig": "-74"}), (3, {"sig": "-58"})]
        first, second = list(events.correlate(iter(samples), journal))
        self.assertIsNone(first["firstSignalAfter"])
        self.assertEqual(second["firstSignalAfter"], -58)


class TestInput(unittest.TestCase):
    def test_ordered_id_windows(self):
        # Replay the exact transition from #16. No second endpoint access.
        irq = "CPU0\n58: 2236121 DW-PCI-MSI-0000:01:00.0 8 brcmf_pcie_intr\n"
        def read(node):
            calls.append(node)
            return next(ids)

        calls = []
        ids = iter(["a574144d", "ffffffff", "ffffffff"])
        with patch.object(sampler, "target"), patch.object(sampler, "Timeouts") as timeouts, \
                patch.object(sampler, "pci_id", side_effect=read), patch.object(sampler, "time") as clock, \
                patch.object(sampler, "carrier", return_value="1"), patch.object(sampler, "os"), \
                patch.object(sampler.threading, "Thread"), patch("builtins.open", mock_open(read_data=irq)), \
                patch("builtins.print") as output:
            clock.monotonic.return_value = 1
            clock.monotonic_ns.side_effect = [100, 120, 165, 250000100, 250000130]
            timeouts.return_value.count = timeouts.return_value.overruns = 0
            sampler.sample(.25, .5)
        self.assertEqual(calls, [sampler.ROOT, sampler.ENDPOINT, sampler.ROOT])
        a, b = [call.args[0] for call in output.call_args_list]
        self.assertIn("ep=ffffffff rp=a574144d irq58=2236121", a)
        self.assertIn("monoNs=100 rpDoneNs=120 epDoneNs=165", a)
        self.assertIn("ep=SKIP rp=ffffffff irq58=2236121", b)
        self.assertIn("monoNs=250000100 rpDoneNs=250000130 epDoneNs=na", b)
        self.assertFalse(sampler.Auxiliary().link_up)

    def test_confirmed_loss(self):
        good = ("43e914e4", "a574144d")
        ep = ("ffffffff", "a574144d")
        root = ("SKIP", "ffffffff")
        with patch.object(sampler, "target"), patch.object(sampler.time, "sleep"):
            for reads, expected in [([good], "ok"), ([ep, root], "lost"), ([root, root], "lost"),
                                    ([root, good], "ok"), ([ep, ("SKIP", "ERR")], "unknown")]:
                with patch.object(sampler, "pci_pair", side_effect=reads):
                    self.assertEqual(sampler.link_state(), expected)
        with patch.object(sampler, "target", side_effect=ValueError()), patch.object(sampler, "pci_pair") as read:
            self.assertEqual(sampler.link_state(), "unknown")
            read.assert_not_called()

    def test_ids(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ep = root / "ep"
            ep.mkdir()
            for data, result in [(b"", "ERR"), (b"\xff" * 4, "ffffffff"), (b"\x01", "ERR")]:
                (root / "config").write_bytes(data)
                self.assertEqual(sampler.pci_pair(root, ep), ("SKIP", result))
            (root / "config").write_bytes(bytes.fromhex("4d1474a5"))
            self.assertEqual(sampler.pci_pair(root, ep), ("ERR", "a574144d"))
            (ep / "config").write_bytes(bytes.fromhex("e414e9430000"))
            self.assertEqual(sampler.pci_pair(root, ep), ("43e914e4", "a574144d"))

    def test_signals(self):
        lines = ["CPU0 CPU3", "41: 44 55 DW-PCI-MSI-0001:01:00.0 1 modem",
                 "58: 19 34 DW-PCI-MSI-0000:01:00.0 8 brcmf_pcie_intr"]
        self.assertEqual(sampler.msi(iter(lines)), 53)
        self.assertEqual(sampler.msi(iter(lines[:2])), "na")
        self.assertEqual(sampler.radio("SSID: test\n freq: 5240.0\n signal: -61 dBm\n"), ("-61", "5240"))
        self.assertEqual(sampler.radio("Not connected."), ("na", "na"))
        aux = sampler.Auxiliary()
        aux.latest = (0., 100, "-61", "5240")
        self.assertIn("sig=-61 nm=100 freq=5240", aux.fields(.25, True))
        self.assertIn("sig=na nm=100 freq=na", aux.fields(.25, False))
        self.assertIn("nm=?", aux.fields(3, True))

    def test_kmsg(self):
        with patch.object(sampler.os, "open", return_value=42), patch.object(
                sampler.os, "read", side_effect=[b"ok", OSError(errno.EPIPE, "lost"),
                                                 b"msgbuf_query_dcmd: Timeout", BlockingIOError(),
                                                 BlockingIOError()]):
            counter = sampler.Timeouts()
            counter.update()
            self.assertEqual((counter.count, counter.overruns), (1, 1))


class TestWatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pid = self.root / "watch.pid"
        self.live = self.root / "live.log"
        self.helper = self.root / "g9209-pcie-samples.py"
        self.script = self.root / "g9209-pcie-watch.sh"
        source = (HERE / self.script.name).read_text().replace(
            "DIR=/var/log/g9209-pcie-watch", 'DIR=$(dirname "$0")')
        self.assertNotIn("DIR=/var/log", source)
        self.snapshot = source.split("do_start() {")[0].replace("/sys/", '"$DIR"/sys/')
        # Keep the real state machine but stub all device and personal data.
        stubs = """
sample_regs() { echo "mock-snapshot $1 $2"; }
sample_once() { echo "S shell ep=43e914e4 rp=a574144d carrier=1 source=shell"; }
dmesg() { :; }
ps() { :; }
"""
        self.script.write_text(source.replace("do_start() {", stubs + "do_start() {").replace(
            "/proc/interrupts", "/dev/null"))
        self.addCleanup(self.stop)

    def run_watch(self, *args):
        output = self.root / "out"
        with output.open("w") as f:
            subprocess.run(["bash", self.script, *args], stdout=f, stderr=f, check=True, timeout=5)
        return output.read_text()

    def stop(self):
        if self.pid.is_file():
            self.run_watch("stop")
            for _ in range(50):
                if not self.pid.exists():
                    return
                time.sleep(.03)
            self.fail("watcher did not exit")

    def test_fault_snapshot_skips_downstream(self):
        # Execute the real snapshot function against an empty fake sysfs.
        # Record even unsuccessful attempts to retrieve endpoint link state.
        probe = self.snapshot + """
cat() {
    case "$1" in
        */bus/pci/*) echo "$1" >> "$DIR/accesses" ;;
    esac
}
sample_regs "$1" "$2"
"""
        for rp, ep in (("a574144d", "ffffffff"), ("ffffffff", "SKIP")):
            result = subprocess.run(["bash", "-c", probe, self.script, rp, ep], text=True,
                                    capture_output=True, timeout=3, check=True)
            self.assertFalse((self.root / "accesses").exists())
            self.assertIn(f"rp={rp} ep={ep}, downstream status reads skipped", result.stdout)

    def test_transitions(self):
        self.helper.write_text("""
import time
ok = "ep=43e914e4 rp=a574144d"
dbi = "ep=SKIP rp=ffffffff"
for pair, link in [(ok, 1), (ok, 0), (ok, 0), (ok, 1),
                   (dbi, 0), (dbi, 0), ("ep=ERR rp=ERR", 0), (dbi, 0),
                   (ok, 1), ("ep=ffffffff rp=a574144d", 1), (ok, 1)]:
    print(f"S sample {pair} carrier={link} kmsgLost=0", flush=True)
time.sleep(10)
""")
        self.run_watch("start", "250", "20")
        self.assertIn("已在运行", self.run_watch("start"))
        report = self.run_watch("report")
        self.assertEqual(report.count("失联检测到"), 2)
        self.assertEqual(report.count("ID 恢复"), 2)
        self.assertEqual(report.count("mock-snapshot"), 2)
        self.assertIn("mock-snapshot ffffffff SKIP", report)
        self.assertIn("mock-snapshot a574144d ffffffff", report)
        live = self.live.read_text()
        self.assertEqual(live.count("# carrier-down"), 2)
        self.assertEqual(live.count("# carrier-up"), 2)
        self.stop()

    def test_fallback(self):
        self.live.write_text("evidence before reboot\n")
        self.pid.write_text(f"{os.getpid()}\n")
        self.assertIn("未运行", self.run_watch("stop"))
        self.helper.write_text("raise SystemExit(1)\n")
        self.run_watch("start", "250", "8")
        self.assertIn("# helper stopped", self.live.read_text())
        self.assertIn("source=shell", self.live.read_text())
        self.assertIn(" boot=", self.live.read_text().splitlines()[0])
        saved, = self.root.glob("previous-*.log")
        self.assertEqual(saved.read_text(), "evidence before reboot\n")


if __name__ == "__main__":
    unittest.main()
