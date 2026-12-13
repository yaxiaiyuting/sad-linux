#!/usr/bin/env python3
"""Exercise the one-shot observer on a host-only test bus and fake receivers."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from gi.repository import Gio, GLib

spec = importlib.util.spec_from_file_location("observer", Path(__file__).with_name("observe-snapshot.py"))
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)
observer.APP = "org.example.G9209Fixture"


class TestObserver(unittest.TestCase):
    def setUp(self):
        self.events = []

    def log(self, event, **fields):
        self.events.append((event, fields))

    def test_receiver(self):
        stream = observer.Stream("rear", self.log)
        for at, start, frames in [(0, 0, 31), (1, 100, 0), (3, 100, 0),
                                  (4, 100, 5), (7, 100, 5), (8, 100, 9)]:
            stream.sample(at, (start, frames, 3, 0, 0, 0))
        stream.sample(9, (0, 10, 3, 1, 0, -110))
        self.assertEqual([e for e, _ in self.events],
                         ["stream", "no-frame-progress", "first-buffer-seen", "resumed",
                          "no-frame-progress", "resumed", "stop", "receiver-status"])
        self.assertEqual(self.events[-2][1]["status"], -110)
        self.assertEqual(self.events[-2][1]["frames"], 10)

    def test_one_session(self):
        with tempfile.TemporaryDirectory() as root:
            os.environ["XDG_RUNTIME_DIR"] = root
            nodes = {name: Path(root) / name for name in ("front", "rear")}
            for node in nodes.values():
                node.mkdir()
                (node / "g9209_last_stop_status").write_text("0")

            def write(front, rear):
                for node, values in zip(nodes.values(), (front, rear)):
                    (node / "g9209_frame_counts").write_text(values + " 2 0 0")
                return False

            write("0 19", "0 18")
            service = subprocess.Popen(
                ["dbus-daemon", "--session", "--nofork", "--print-address=1",
                 "--address=unix:path=" + root + "/fixture"],
                stdout=subprocess.PIPE, text=True)
            try:
                address = service.stdout.readline().strip()
                self.assertTrue(address.startswith("unix:path=" + root + "/fixture"))
                os.environ["DBUS_SESSION_BUS_ADDRESS"] = address
                bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                group = Gio.SimpleActionGroup()
                exported = bus.export_action_group(observer.PATH, group)
                owner = Gio.bus_own_name_on_connection(bus, observer.APP, Gio.BusNameOwnerFlags.NONE, None, None)
                GLib.timeout_add(125, write, "101 7", "0 18")
                GLib.timeout_add(750, write, "0 16", "102 8")
                GLib.timeout_add(1500, Gio.bus_unown_name, owner)
                GLib.timeout_add(1820, write, "0 16", "0 22")
                observer.observe(self.log, 6, nodes)
                bus.unexport_action_group(exported)
                bus.close_sync(None)
                del bus
            finally:
                service.terminate()
                service.wait(timeout=3)
                service.stdout.close()
        self.assertEqual([f["side"] for e, f in self.events if e == "first-buffer-seen"], ["front", "rear"])
        self.assertEqual(sorted(f["frames"] for e, f in self.events if e == "stop"), [16, 22])
        self.assertEqual(self.events[-1][1]["reason"], "application-closed")
        self.assertGreaterEqual(self.events[-1][1]["replies"], 1)
        self.assertEqual(self.events[-1][1]["incomplete"], 0)

    def test_progress_excludes_start_and_close_delays(self):
        stream = observer.Stream("rear", self.log)
        for at, start, frames in [(0, 1, 0), (1.3, 1, 1), (1.4, 1, 2), (1.5, 1, 2),
                                  (1.6, 1, 2), (1.7, 1, 4), (2.6, 0, 5), (4, 9, 3),
                                  (4.1, 9, 5), (5.1, 0, 6)]:
            stream.sample(at, (start, frames, 0, 0, 0, 0))
        stops = [v for e, v in self.events if e == "stop"]
        self.assertEqual([s["maxPollMs"] for s in stops], [100, 100])
        self.assertEqual([s["maxProgressGapMs"] for s in stops], [300, 100])


if __name__ == "__main__":
    unittest.main(verbosity=2)
