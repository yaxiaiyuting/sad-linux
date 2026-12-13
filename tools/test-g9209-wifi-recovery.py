#!/usr/bin/env python3
"""Run the phone's two Wi-Fi watchdogs with stubbed I/O, without a system bus."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

CONFIG = Path(__file__).resolve().parents[1] / "device-config"


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.action = self.root / "actions"
        self.calls = self.root / "calls"
        self.calls.touch()
        self.interrupts = self.root / "interrupts"
        self.set_irq(2)
        self.state = self.root / "wifi-recover.state"
        self.action.touch()
        (self.root / "carrier").write_text("1\n")
        (self.root / "check").touch()
        self.env = dict(os.environ, PATH=f"{self.root}:/usr/bin:/bin",
                        LINK="ok", NM="30", RADIO="enabled", ERRORS="0", UID_TEST="profile-a")
        commands = {
            "dmesg": 'for ((i=0; i<ERRORS; ++i)); do echo "msgbuf_query_dcmd: Timeout"; done',
            "logger": ":",
            "python3": 'echo "$LINK"',
            "ping": '[[ "$*" == "-I wlp1s0 "* ]] || echo unbound >> actions; exit 1',
            "ip": 'if [[ "$*" == *route* ]]; then echo default via 192.0.2.1; '
                  'elif [[ "$NM" = 100 ]]; then echo "inet 192.0.2.2/24"; fi',
            "nmcli": """
case "$*" in
  'radio wifi') echo "$RADIO" ;;
  *GENERAL.STATE*) echo "GENERAL.STATE:$NM" ;;
  *UUID,DEVICE*) echo "$UID_TEST:wlp1s0" ;;
  *'connection up '*) echo up >> actions ;;
  *) echo unexpected >> actions ;;
esac""",
        }
        for name, code in commands.items():
            cmd = self.root / name
            cmd.write_text("#!/bin/bash\necho " + name + " >> calls\n" + code + "\n")
            cmd.chmod(0o700)

    def set_irq(self, count, modem=1000, repeat=1):
        row = f" 58: 80 0 {count} 0 DW-PCI-MSI-0000:01:00.0 0 Edge brcmf_pcie_intr\n"
        self.interrupts.write_text(" CPU0 CPU1 CPU2 CPU3\n" + row * repeat +
                                   f" 84: {modem} 0 0 0 DW-PCI-MSI-0001:01:00.0 0 Edge mhi\n")

    def run_script(self, name):
        script = (CONFIG / name).read_text()
        script = script.replace("/usr/local/bin/g9209-pcie-samples.py", str(self.root / "check"))
        script = script.replace("/sys/class/net/$IF", str(self.root))
        script = script.replace("/proc/interrupts", str(self.interrupts))
        script = script.replace("/var/log/", str(self.root) + "/").replace("/run/", str(self.root) + "/")
        script = script.replace("while true; do", "for iteration in 1 2 3; do").replace("sleep 20", ":")
        subprocess.run(["bash", "-c", script], env=self.env, check=True, cwd=self.root, timeout=4)

    def recover(self, errors):
        self.env["ERRORS"] = str(errors)
        self.run_script("wifi-recover.sh")

    def test_dead_link_and_return(self):
        self.env["LINK"] = "lost"
        for n in range(6):
            self.recover(n)
        self.assertEqual(self.state.read_text().split()[0], "P")
        self.run_script("wifi-guard.sh")
        self.assertEqual(self.action.read_text(), "")
        self.env.update(LINK="ok", NM="100")
        self.recover(5)
        self.assertTrue(self.state.exists(), "stale carrier and IP cannot clear P")
        self.set_irq(3)
        self.recover(5)
        self.assertFalse(self.state.exists())
        self.assertFalse((self.root / "wifi-recover.msi").exists())
        self.env["NM"] = "30"
        self.recover(3000)
        self.assertEqual(self.action.read_text(), "")

    def test_frozen_pcie_avoids_io(self):
        self.env["LINK"] = "lost"
        self.recover(10)
        self.assertEqual(self.calls.read_text().splitlines().count("python3"), 1)
        self.calls.write_text("")
        for i in range(5):
            self.set_irq(2, modem=1000+i)
            self.recover(i + 11)
        self.run_script("wifi-guard.sh")
        self.assertEqual(self.calls.read_text(), "")
        self.assertEqual((self.root / "wifi-recover.msi").read_text(), "82\n")

    def test_existing_p_and_unusable_counts(self):
        self.state.write_text("P 1000\n")
        self.env.update(LINK="ok", NM="100")
        for count, repeat in [(99, 0), (99, 2), ("x", 1), (99, 1), (9, 1), (9, 1)]:
            self.set_irq(count, repeat=repeat)
            self.recover(1)
        self.assertEqual(self.calls.read_text(), "")
        self.assertEqual(self.state.read_text(), "P 1000\n")
        for i, state in enumerate(("unknown", "lost", "ok"), 10):
            self.set_irq(i)
            self.env["LINK"] = state
            self.recover(1)
            self.assertEqual(self.state.exists(), state != "ok")
        self.assertEqual(self.calls.read_text().splitlines().count("python3"), 3)
        self.assertEqual(self.action.read_text(), "")

    def test_budget_and_old_timeouts(self):
        self.recover(25)
        self.assertEqual(self.action.read_text(), "")
        for n in range(26, 34):
            self.recover(n)
        self.assertEqual(self.state.read_text().split()[0], "B")
        self.assertEqual(self.action.read_text().splitlines(), ["up"] * 3)
        self.env.update(NM="100")
        self.recover(33)
        self.assertFalse(self.state.exists())
        self.env.update(NM="30", RADIO="disabled")
        self.recover(34)
        self.assertFalse(self.state.exists())

    def test_gateway_bound_to_wifi_and_current_profile(self):
        for state in ("unknown", "lost", "ok"):
            self.env["LINK"] = state
            self.run_script("wifi-guard.sh")
        self.assertEqual(self.action.read_text(), "up\n")
        self.env["UID_TEST"] = ""
        self.run_script("wifi-guard.sh")
        self.assertEqual(self.action.read_text(), "up\n")

    def test_ordinary_disassociation(self):
        for _ in range(24):
            self.recover(0)
        self.assertEqual(self.state.read_text().split()[0], "G")
        self.assertEqual(self.action.read_text(), "up\n")


if __name__ == "__main__":
    unittest.main()
