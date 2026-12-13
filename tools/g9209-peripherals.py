#!/usr/bin/env python3
"""Compare SM-G9209 peripheral resources in stock DTBs and the running tree.

Reads DTB data only. Allow '-' once for stdin. Do not infer IRQ routing or
GPIO availability just from an unclaimed pin or a disabled node.
"""
import argparse
import json
from pathlib import Path
import sys

import libfdt


class Tree:
    def __init__(self, data):
        self.f = libfdt.Fdt(data)
        self.nodes = {}
        node = depth = 0
        while node >= 0 and depth >= 0:
            self.nodes[self.f.get_path(node)] = node
            node, depth = self.f.next_node(node, depth, quiet=(libfdt.NOTFOUND,))

    def locate(self, suffix):
        paths = [p for p in self.nodes if p.lower().endswith(suffix.lower())]
        if len(paths) > 1:
            raise ValueError(f"ambiguous {suffix}: {paths}")
        return paths[0] if paths else None

    def words(self, path, key):
        return self.f.getprop(self.nodes[path], key).as_uint32_list()

    def text(self, path, key):
        return self.f.getprop(self.nodes[path], key).as_str()

    def enabled(self, path):
        while path:
            if self.f.hasprop(self.nodes[path], "status") and self.text(path, "status") not in ("okay", "ok"):
                return False
            path = path.rsplit("/", 1)[0]
        return True

    def pin(self, path, key):
        phandle, index, _ = self.words(path, key)
        bank = self.f.node_offset_by_phandle(phandle)
        if not self.f.hasprop(bank, "gpio-controller") or self.f.getprop(bank, "#gpio-cells").as_uint32() != 2:
            raise ValueError(f"not a GPIO bank for {path}:{key}")
        return self.f.get_name(bank).removesuffix("-gpio-bank") + f"-{index}"

    def controls(self, path):
        groups = {}
        for i in (0, 1):
            field = f"pinctrl-{i}"
            if not self.f.hasprop(self.nodes[path], field):
                continue
            groups[field] = {}
            for phandle in self.words(path, field):
                node = self.f.node_offset_by_phandle(phandle)
                pins = bytes(self.f.getprop(node, "samsung,pins")).rstrip(b"\0").decode().split("\0")
                groups[field][self.f.get_name(node)] = pins
        return groups

    def camera_routes(self):
        """Group enabled stock alternatives by wiring, without probing a bus."""
        routes = {}
        for path, node in self.nodes.items():
            if not self.f.hasprop(node, "sensor_i2c_addr") or not self.enabled(path):
                continue
            position, channel, clock, addr = (
                self.f.getprop(node, key).as_uint32() for key in
                ("position", "sensor_i2c_ch", "mclk_ch", "sensor_i2c_addr"))
            if not 0 < addr <= 0xfe or addr & 1:
                raise ValueError(f"invalid stock write address at {path}")
            key = (position, channel, clock, self.pin(path, "gpio_mclk"), self.pin(path, "gpio_reset"))
            routes.setdefault(key, []).append(dict(path=path, writeHex=f"{addr:#04x}", addr7=f"{addr >> 1:#04x}"))
        if not routes:
            raise ValueError("no enabled stock camera candidates")
        return [dict(position=pos, i2cChannel=bus, mclkChannel=mclk, mclkPin=pin, resetPin=reset,
                     candidates=sorted(items, key=lambda item: item["path"]))
                for (pos, bus, mclk, pin, reset), items in sorted(routes.items())]

    def describe(self):
        result = {"model": self.text("/", "model")}
        vendor = self.f.hasprop(0, "model_info-hw_rev")
        if vendor:
            result["boardRange"] = [self.words("/", "model_info-" + key)[0]
                                    for key in ("hw_rev", "hw_rev_end")]
        elif "SM-G9209" not in result["model"]:
            raise ValueError("expected Samsung SM-G9209")
        modem = self.locate("@155c0000")
        wifi = self.locate("@157b0000")
        devices = {"modem": modem, "wifi": wifi, "hsi2c6": self.locate("@14e00000"),
                   "pmic": self.locate("/s2mpb02@59" if vendor else "/pmic@59"),
                   "hrm": self.locate("/max86900@51"), "nfc": self.locate("@2b"),
                   "ir": self.locate("/ice5lp@50")}
        if not all(devices[k] for k in ("modem", "wifi", "pmic")):
            raise ValueError("incomplete board topology")
        if self.text(devices["pmic"], "compatible") != "samsung,s2mpb02":
            raise ValueError("unexpected PMIC")
        result["devices"] = {k: {"path": p, "enabled": self.enabled(p)} if p else None
                             for k, p in devices.items()}
        torch = devices["pmic"] + "/torch"
        result["torch"] = torch in self.nodes and self.enabled(torch)
        result["modemPins"] = self.controls(modem)
        result["wifiPins"] = self.controls(wifi)
        if vendor:
            signals = {
                "pmic": ["s2mpb02,irq-gpio"],
                "hrm": ["max86900,hrm_int-gpio"],
                "nfc": ["pn547," + k for k in ("ven-gpio", "firm-gpio", "irq-gpio", "clk_req-gpio", "pwr_req")],
                "ir": ["ice5lp," + k for k in ("creset_b", "cdone", "irda_irq", "spi_si_sda",
                                                "spi_clk_scl", "spi_en_rstn")] + ["irled,ldo"],
            }
            result["pins"] = {key: self.pin(devices[tag], key)
                              for tag, keys in signals.items() for key in keys}
            result["supplies"] = {self.text(p, "regulator-name"): p for p, node in self.nodes.items()
                                  if self.f.hasprop(node, "regulator-name")
                                  and self.text(p, "regulator-name") in
                                  ("HRM_VDD_1.8V", "V_HRM_3.3V", "VDD20_1P8_AP")}
        return result


def users(groups, pin):
    return [(state, name) for state, group in groups.items()
            for name, pins in group.items() if pin in pins]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-positions", action="store_true",
                        help="group stock sensor candidates sharing their position, bus, clock and reset")
    parser.add_argument("running", help="running or candidate SM-G9209 DTB, or '-' for stdin")
    parser.add_argument("stock", type=Path, nargs="+", help="stock DTBs for the SM-G9209")
    args = parser.parse_args()
    data = sys.stdin.buffer.read() if args.running == "-" else Path(args.running).read_bytes()
    live = Tree(data).describe()
    print(json.dumps(live, sort_keys=True))
    for path in args.stock:
        tree = Tree(path.read_bytes())
        stock = tree.describe()
        if args.camera_positions:
            stock["cameraRoutes"] = tree.camera_routes()
        pins = stock["pins"]
        reset = pins["ice5lp,creset_b"]
        stock["irResetModemGroups"] = users(live["modemPins"], reset)
        stock["irResetWifiGroups"] = users(live["wifiPins"], reset)
        stock["irSharesPmicIrqPin"] = pins["ice5lp,irda_irq"] == pins["s2mpb02,irq-gpio"]
        print(json.dumps(stock, sort_keys=True))


if __name__ == "__main__":
    main()

