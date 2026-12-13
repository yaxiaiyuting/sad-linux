#!/usr/bin/env python3
"""Test SM-G9209 camera route grouping with synthetic device trees."""
from pathlib import Path
import runpy
import subprocess
import unittest

Tree = runpy.run_path(str(Path(__file__).with_name("g9209-peripherals.py")))["Tree"]


def fixture(*, second_addr=0x34, reset=5, disabled=False, bank=0x21):
    status = "disabled" if disabled else "okay"
    source = f"""/dts-v1/;
    / {{
        gpc0 {{ gpio-controller; #gpio-cells = <2>; phandle = <{bank}>; }};
        gpd7 {{ gpio-controller; #gpio-cells = <2>; phandle = <{bank + 1}>; }};
        placeholder {{ id = <2>; }};
        a {{ position = <0>; sensor_i2c_ch = <0>; mclk_ch = <0>;
            sensor_i2c_addr = <0x5a>; gpio_mclk = <{bank + 1} 0 1>;
            gpio_reset = <{bank} 5 1>; }};
        container {{ status = "{status}";
            b {{ position = <0>; sensor_i2c_ch = <0>; mclk_ch = <0>;
               sensor_i2c_addr = <{second_addr}>; gpio_mclk = <{bank + 1} 0 1>;
               gpio_reset = <{bank} {reset} 1>; }};
        }};
        c {{ position = <1>; sensor_i2c_ch = <1>; mclk_ch = <2>;
            sensor_i2c_addr = <0x6a>; gpio_mclk = <{bank + 1} 2 1>;
            gpio_reset = <{bank} 4 1>; }};
    }};"""
    dtb = subprocess.run(["dtc", "-I", "dts", "-O", "dtb"], input=source.encode(),
                         stdout=subprocess.PIPE, check=True).stdout
    return Tree(dtb).camera_routes()


class TestCameras(unittest.TestCase):
    def test_alternatives(self):
        rear, front = fixture()
        self.assertEqual([item["addr7"] for item in rear["candidates"]], ["0x2d", "0x1a"])
        self.assertEqual(rear["resetPin"], "gpc0-5")
        self.assertEqual(front["mclkPin"], "gpd7-2")
        self.assertEqual(front["candidates"][0]["addr7"], "0x35")
        self.assertEqual(fixture(bank=88), [rear, front])

    def test_separate_reset(self):
        self.assertEqual(len(fixture(reset=6)), 3)

    def test_disabled_parent(self):
        self.assertEqual(len(fixture(disabled=True)[0]["candidates"]), 1)

    def test_bad_address(self):
        for addr in (0, 0x35, 0x100):
            with self.subTest(addr=addr), self.assertRaises(ValueError):
                fixture(second_addr=addr)


if __name__ == "__main__":
    unittest.main()
