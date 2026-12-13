#!/usr/bin/env python3
"""Replay the tuning script with an isolated SM-G9209 sysfs/procfs fixture."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class Tune(unittest.TestCase):
    modem = " 71: 0 9 GIC-0 250 Level exynos7420-pcie\n"
    parent = " 39: 7 9 GIC-0 237 Level exynos7420-pcie\n"
    msi = " 66: 2 3 DW-PCI-MSI-0000:01:00.0 0 Edge brcmf_pcie_intr\n"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        rp = self.root / 'sys/bus/platform/devices/157b0000.pcie/pci0000:00/0000:00:00.0'
        self.ep = rp / '0000:01:00.0'
        pci = self.root / 'sys/bus/pci/devices'
        pci.mkdir(parents=True)
        for dev, vendor, device in ((rp, '0x144d', '0xa574'), (self.ep, '0x14e4', '0x43e9')):
            (dev / 'power').mkdir(parents=True)
            (dev / 'power/control').write_text('auto\n')
            (dev / 'vendor').write_text(vendor)
            (dev / 'device').write_text(device)
            (pci / dev.name).symlink_to(dev)
        (self.ep / 'link').mkdir()
        self.l1 = self.ep / 'link/l1_aspm'
        self.l1.write_text('1\n')
        (self.root / 'run').mkdir()
        for number in (39, 66, 71):
            path = self.root / f'proc/irq/{number}'
            path.mkdir(parents=True)
            (path / 'smp_affinity_list').write_text('0\n')

    def run_tune(self, extra=""):
        (self.root / 'proc/interrupts').write_text(
            ' CPU0 CPU1\n' + self.modem + self.parent + self.msi + extra)
        path = Path(__file__).resolve().parents[1] / 'device-config/g9209-wifi-pcie-tune.sh'
        script = path.read_text()
        self.assertNotIn("setpci", script)
        for prefix in ('/sys/', '/run/', '/proc/'):
            script = script.replace(prefix, str(self.root) + prefix)
        subprocess.run(['bash', '-c', script], check=True, capture_output=True, timeout=5)
        self.assertEqual(self.irq(71), "0")

    def irq(self, number):
        return (self.root / f'proc/irq/{number}/smp_affinity_list').read_text().strip()

    def test_wifi_after_modem(self):
        self.run_tune()
        self.assertEqual((self.irq(39), self.irq(66)), ("2", "2"))
        self.assertEqual(self.l1.read_text().strip(), "0")
        self.assertEqual((self.ep / 'power/control').read_text().strip(), "on")

    def test_duplicate_irqs(self):
        self.run_tune(self.parent + self.msi)
        self.assertEqual((self.irq(39), self.irq(66)), ("0", "0"))

    def test_fault(self):
        (self.root / 'run/wifi-recover.state').write_text('P 1797170517\n')
        self.run_tune()
        self.assertEqual((self.irq(39), self.irq(66), self.l1.read_text().strip()), ("0", "0", "1"))

    def test_other_wifi_chip(self):
        (self.ep / 'device').write_text('0x43ea')
        self.run_tune()
        self.assertEqual((self.irq(39), self.irq(66), self.l1.read_text().strip()), ("0", "0", "1"))


if __name__ == "__main__":
    unittest.main()
