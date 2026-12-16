#!/usr/bin/env python3
"""
SM-G9209 -> Denial Mobile cellular D-Bus bridge (`org.dmail` at `/org/dmail`).

Implements the exact `org.dmail.Modem1` and `org.dmail.Data1` D-Bus interfaces
consumed by Denial Mobile's Quick Settings (Mobile Data tile, Airplane Mode,
status bar signal/4G/operator indicator) while keeping `g9209-volte.py`'s
`org.freedesktop.ModemManager1` bridge intact for `gnome-calls` and `chatty`.

Key behavior:
  - `org.dmail.Data1.SetEnabled(bool)` toggles ONLY the 4G IPv4 data PDN
    (`rmnet_data0`, mux_id=1) via `/run/g9209-volte.sock` RPC, keeping
    VoLTE/SMS (`rmnet_ims0`, mux_id=2) and cellular radio online!
  - `org.dmail.Modem1.SetRadioPower(bool)` toggles QMI DMS operating mode
    (`online` <-> `low-power`) for Denial's Airplane Mode tile.
  - Persists Mobile Data preference in `/var/lib/g9209/mobile-data-enabled`.
"""

import json
import logging
import os
import re
import signal
import socket
import subprocess
import threading
import time

import gi
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib

LOG = logging.getLogger("g9209-dmail")
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)

BUS_NAME = "org.dmail"
OBJ_PATH = "/org/dmail"
IFACE_MODEM = "org.dmail.Modem1"
IFACE_DATA = "org.dmail.Data1"

QMI_DEV = "/dev/wwan0qmi0"
VOLTE_SOCK = "/run/g9209-volte.sock"
DATA_STATE_FILE = "/var/lib/g9209/mobile-data-enabled"
RMNET_DATA = "rmnet_data0"

INTROSPECTION_XML = """
<node>
  <interface name="org.dmail.Modem1">
    <method name="SetRadioPower">
      <arg type="b" name="powered" direction="in"/>
    </method>
    <method name="UnlockPin">
      <arg type="s" name="pin" direction="in"/>
    </method>
    <property name="State" type="s" access="read"/>
    <property name="Technology" type="s" access="read"/>
    <property name="Signal" type="y" access="read"/>
    <property name="Operator" type="s" access="read"/>
    <property name="PinRetries" type="u" access="read"/>
    <property name="RadioPowered" type="b" access="read"/>
  </interface>
  <interface name="org.dmail.Data1">
    <method name="SetEnabled">
      <arg type="b" name="enabled" direction="in"/>
    </method>
    <property name="Enabled" type="b" access="read"/>
    <property name="State" type="s" access="read"/>
  </interface>
</node>
"""

CARRIER_MAP = {
    ("460", "00"): "中国移动",
    ("460", "02"): "中国移动",
    ("460", "04"): "中国移动",
    ("460", "07"): "中国移动",
    ("460", "08"): "中国移动",
    ("460", "01"): "中国联通",
    ("460", "06"): "中国联通",
    ("460", "09"): "中国联通",
    ("460", "03"): "中国电信",
    ("460", "05"): "中国电信",
    ("460", "11"): "中国电信",
    ("460", "15"): "中国广电",
}


def run_cmd(argv, timeout=6.0):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except Exception:
        return -1, ""


def read_data_enabled():
    try:
        with open(DATA_STATE_FILE, "r", encoding="utf-8") as f:
            return f.read().strip() != "0"
    except FileNotFoundError:
        return True
    except Exception:
        return True


def write_data_enabled(enabled):
    os.makedirs(os.path.dirname(DATA_STATE_FILE), exist_ok=True)
    tmp = DATA_STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("1\n" if enabled else "0\n")
    os.replace(tmp, DATA_STATE_FILE)


def volte_rpc(payload, timeout=12.0):
    if not os.path.exists(VOLTE_SOCK):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(VOLTE_SOCK)
        s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            ch = s.recv(4096)
            if not ch:
                break
            buf += ch
        return json.loads(buf.decode("utf-8")) if buf else None
    except Exception as e:
        LOG.debug("volte_rpc %s failed: %s", payload.get("cmd"), e)
        return None
    finally:
        try:
            s.close()
        except Exception:
            pass


def screen_is_on():
    for conn in ("card0-DPI-1", "card0-DSI-1"):
        p = f"/sys/class/drm/{conn}/dpms"
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return f.read().strip().lower() == "on"
            except Exception:
                return True
    return True


def has_ipv4_on(iface):
    rc, out = run_cmd(["ip", "-4", "-o", "addr", "show", "dev", iface], timeout=2.0)
    return rc == 0 and ("inet " in out)


def rsrp_to_pct(rsrp_dbm):
    # LTE RSRP: -120 dBm -> 5%, -75 dBm -> 100%
    pct = int(round((rsrp_dbm + 120.0) * 100.0 / 45.0))
    return max(5, min(100, pct))


def rssi_to_pct(rssi_dbm):
    # RSSI: -113 dBm -> 5%, -51 dBm -> 100%
    pct = int(round((rssi_dbm + 113.0) * 100.0 / 62.0))
    return max(5, min(100, pct))


class DmailBridge:
    def __init__(self):
        self.bus = None
        self.loop = GLib.MainLoop()
        self.node_info = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML)
        self.lock = threading.Lock()
        self.op_lock = threading.Lock()
        self.running = True
        self.wake_evt = threading.Event()
        self.busy_data = False

        self.modem = {
            "State": "starting",
            "Technology": "none",
            "Signal": 0,
            "Operator": "",
            "PinRetries": 0,
            "RadioPowered": True,
        }
        self.data = {
            "Enabled": read_data_enabled(),
            "State": "off",
        }

    # ------------------------------------------------------------------
    # Hardware & Daemon State Polling
    # ------------------------------------------------------------------
    def _probe_snapshot(self):
        data_enabled = read_data_enabled()
        if not os.path.exists(QMI_DEV):
            return (
                {
                    "State": "starting",
                    "Technology": "none",
                    "Signal": 0,
                    "Operator": "",
                    "PinRetries": 0,
                    "RadioPowered": True,
                },
                {"Enabled": data_enabled, "State": "off"},
            )

        # 1. DMS Operating Mode (RadioPowered)
        rc, out = run_cmd(["qmicli", "-p", "-d", QMI_DEV, "--dms-get-operating-mode"], timeout=4.0)
        mode_m = re.search(r"Mode:\s*'([^']+)'", out) if rc == 0 else None
        op_mode = mode_m.group(1).lower() if mode_m else "online"
        radio_powered = op_mode == "online"

        if not radio_powered:
            return (
                {
                    "State": "off",
                    "Technology": "none",
                    "Signal": 0,
                    "Operator": "",
                    "PinRetries": 0,
                    "RadioPowered": False,
                },
                {"Enabled": data_enabled, "State": "off"},
            )

        # 2. UIM Card Status (SIM present / locked / absent)
        rc, uim_out = run_cmd(["qmicli", "-p", "-d", QMI_DEV, "--uim-get-card-status"], timeout=4.0)
        sim_present = "Card state: 'present'" in uim_out if rc == 0 else False
        sim_locked = False
        pin_retries = 0
        if sim_present:
            if "PIN1 state: 'enabled-not-verified'" in uim_out:
                sim_locked = True
                m_ret = re.search(r"PIN1 retries:\s*'(\d+)'", uim_out)
                pin_retries = int(m_ret.group(1)) if m_ret else 3
            elif "PIN1 state: 'blocked'" in uim_out:
                sim_locked = True
                pin_retries = 0
        elif rc == 0:
            return (
                {
                    "State": "no-sim",
                    "Technology": "none",
                    "Signal": 0,
                    "Operator": "",
                    "PinRetries": 0,
                    "RadioPowered": True,
                },
                {"Enabled": data_enabled, "State": "off"},
            )

        if sim_locked:
            return (
                {
                    "State": "locked",
                    "Technology": "none",
                    "Signal": 0,
                    "Operator": "",
                    "PinRetries": pin_retries,
                    "RadioPowered": True,
                },
                {"Enabled": data_enabled, "State": "off"},
            )

        # 3. NAS Serving System (registration, technology, operator)
        state = "searching"
        tech = "none"
        operator = ""
        rc, nas_out = run_cmd(["qmicli", "-p", "-d", QMI_DEV, "--nas-get-serving-system"], timeout=4.0)
        if rc == 0:
            reg_m = re.search(r"Registration state:\s*'([^']+)'", nas_out)
            reg_state = reg_m.group(1).lower() if reg_m else ""
            if reg_state == "registered":
                state = "registered"
            mcc_m = re.search(r"MCC:\s*'(\d+)'", nas_out)
            mnc_m = re.search(r"MNC:\s*'(\d+)'", nas_out)
            desc_m = re.search(r"Description:\s*'([^']*)'", nas_out)
            if mcc_m and mnc_m:
                operator = CARRIER_MAP.get((mcc_m.group(1), mnc_m.group(1).zfill(2)), "")
            if not operator and desc_m:
                operator = desc_m.group(1).strip()

            lower_nas = nas_out.lower()
            if "'lte'" in lower_nas:
                tech = "4g"
            elif any(k in lower_nas for k in ("'umts'", "'hsdpa'", "'hsupa'", "'hspa'", "'td-scdma'", "'evdo'")):
                tech = "3g"
            elif any(k in lower_nas for k in ("'gsm'", "'edge'", "'gprs'", "'cdma-1x'")):
                tech = "2g"

        # 4. NAS Signal Strength
        sig_pct = 0
        if state == "registered":
            rc, sig_out = run_cmd(["qmicli", "-p", "-d", QMI_DEV, "--nas-get-signal-strength"], timeout=4.0)
            if rc == 0:
                rsrp_m = re.search(r"RSRP:\s*\n\s*Network\s*'[^']+':\s*'(-?\d+)\s*dBm'", sig_out)
                rssi_m = re.search(r"Current:\s*\n\s*Network\s*'[^']+':\s*'(-?\d+)\s*dBm'", sig_out)
                if rsrp_m:
                    sig_pct = rsrp_to_pct(int(rsrp_m.group(1)))
                elif rssi_m:
                    sig_pct = rssi_to_pct(int(rssi_m.group(1)))

        # 5. Data Session State (rmnet_data0)
        data_connected = has_ipv4_on(RMNET_DATA)
        if not data_enabled:
            data_state = "off"
        elif data_connected:
            data_state = "connected"
        elif self.busy_data or state == "registered":
            data_state = "connecting" if self.busy_data else "disconnected"
        else:
            data_state = "disconnected"

        return (
            {
                "State": state,
                "Technology": tech,
                "Signal": sig_pct,
                "Operator": operator,
                "PinRetries": 0,
                "RadioPowered": True,
            },
            {
                "Enabled": data_enabled,
                "State": data_state,
            },
        )

    def _apply_snapshot(self, new_modem, new_data):
        changed_modem = {}
        changed_data = {}
        with self.lock:
            for k, v in new_modem.items():
                if self.modem.get(k) != v:
                    self.modem[k] = v
                    changed_modem[k] = v
            for k, v in new_data.items():
                if self.data.get(k) != v:
                    self.data[k] = v
                    changed_data[k] = v

        if changed_modem:
            LOG.info("Modem1 changed: %s", changed_modem)
            self._emit_props_changed(IFACE_MODEM, changed_modem)
        if changed_data:
            LOG.info("Data1 changed: %s", changed_data)
            self._emit_props_changed(IFACE_DATA, changed_data)

    def refresh_now(self):
        try:
            m, d = self._probe_snapshot()
            self._apply_snapshot(m, d)
        except Exception as e:
            LOG.warning("refresh_now error: %s", e)

    def _poll_loop(self):
        while self.running:
            self.refresh_now()
            interval = 5.0 if screen_is_on() else 30.0
            self.wake_evt.wait(timeout=interval)
            self.wake_evt.clear()

    # ------------------------------------------------------------------
    # D-Bus Property Encoding & Signals
    # ------------------------------------------------------------------
    @staticmethod
    def _to_variant(iface, key, val):
        if iface == IFACE_MODEM:
            if key == "Signal":
                return GLib.Variant("y", max(0, min(255, int(val))))
            if key == "PinRetries":
                return GLib.Variant("u", max(0, int(val)))
            if key == "RadioPowered":
                return GLib.Variant("b", bool(val))
            return GLib.Variant("s", str(val))
        else:
            if key == "Enabled":
                return GLib.Variant("b", bool(val))
            return GLib.Variant("s", str(val))

    def _emit_props_changed(self, iface, changed_dict):
        if not self.bus or not changed_dict:
            return
        vmap = {k: self._to_variant(iface, k, v) for k, v in changed_dict.items()}
        payload = GLib.Variant("(sa{sv}as)", (iface, vmap, []))

        def _do():
            try:
                if self.bus:
                    self.bus.emit_signal(
                        None,
                        OBJ_PATH,
                        "org.freedesktop.DBus.Properties",
                        "PropertiesChanged",
                        payload,
                    )
            except Exception as e:
                LOG.warning("emit PropertiesChanged failed: %s", e)
            return False

        GLib.idle_add(_do)

    # ------------------------------------------------------------------
    # D-Bus Method Implementations (executed on worker thread)
    # ------------------------------------------------------------------
    def _do_set_data_enabled(self, enabled):
        with self.op_lock:
            LOG.info("Data1.SetEnabled(%s) requested", enabled)
            write_data_enabled(enabled)
            self.busy_data = True
            self._apply_snapshot(
                dict(self.modem),
                {"Enabled": enabled, "State": "connecting" if enabled else "off"},
            )
            try:
                if enabled:
                    res = volte_rpc({"cmd": "data_on"}, timeout=15.0)
                    if res is None:
                        # Ensure g9209-volte is running; it will read DATA_STATE_FILE=1 on bring-up
                        run_cmd(["systemctl", "start", "--no-block", "g9209-volte.service"], timeout=5.0)
                        for _ in range(16):
                            time.sleep(0.5)
                            res = volte_rpc({"cmd": "data_on"}, timeout=8.0)
                            if res is not None:
                                break
                    if res is not None and not res.get("ok"):
                        raise RuntimeError(res.get("error", "data_on failed"))
                else:
                    res = volte_rpc({"cmd": "data_off"}, timeout=12.0)
                    if res is None:
                        # Even if volte daemon isn't running, ensure rmnet_data0 has no route/IP
                        subprocess.run(
                            f"ip route del default dev {RMNET_DATA} 2>/dev/null || true; "
                            f"ip -4 addr flush dev {RMNET_DATA} 2>/dev/null || true; "
                            f"ip link set {RMNET_DATA} down 2>/dev/null || true",
                            shell=True, check=False,
                        )
            finally:
                self.busy_data = False
                self.refresh_now()

    def _do_set_radio_power(self, powered):
        with self.op_lock:
            LOG.info("Modem1.SetRadioPower(%s) requested", powered)
            if not powered:
                # Stopping g9209-volte tears down rmnet_data0 & rmnet_ims0 cleanly
                # while preserving user's DATA_STATE_FILE preference across Airplane Mode.
                run_cmd(["systemctl", "stop", "g9209-volte.service"], timeout=10.0)
                rc, out = run_cmd(
                    ["qmicli", "-p", "-d", QMI_DEV, "--dms-set-operating-mode=low-power"],
                    timeout=8.0,
                )
                if rc != 0:
                    LOG.warning("DMS low-power returned rc=%d: %s", rc, out.strip())
            else:
                rc, out = run_cmd(
                    ["qmicli", "-p", "-d", QMI_DEV, "--dms-set-operating-mode=online"],
                    timeout=8.0,
                )
                if rc != 0:
                    raise RuntimeError(f"DMS online failed (rc={rc}): {out.strip()}")
                run_cmd(["systemctl", "start", "--no-block", "g9209-volte.service"], timeout=5.0)
            self.refresh_now()
            self.wake_evt.set()

    def _do_unlock_pin(self, pin):
        with self.op_lock:
            LOG.info("Modem1.UnlockPin requested")
            rc, out = run_cmd(
                ["qmicli", "-p", "-d", QMI_DEV, f"--uim-verify-pin=PIN1,{pin}"],
                timeout=10.0,
            )
            self.refresh_now()
            if rc != 0:
                raise RuntimeError(out.strip() or f"PIN verify failed (rc={rc})")

    # ------------------------------------------------------------------
    # Gio D-Bus Handlers
    # ------------------------------------------------------------------
    def _on_get_prop(self, conn, sender, path, iface, prop):
        with self.lock:
            src = self.modem if iface == IFACE_MODEM else self.data
            if prop not in src:
                return None
            return self._to_variant(iface, prop, src[prop])

    def _on_method(self, conn, sender, path, iface, method, params, inv):
        def _run_async(fn, *args):
            def _worker():
                try:
                    fn(*args)
                    GLib.idle_add(lambda: (inv.return_value(None), False)[1])
                except Exception as e:
                    msg = str(e)
                    LOG.error("%s.%s failed: %s", iface, method, msg)
                    GLib.idle_add(lambda: (inv.return_dbus_error(f"{iface}.Failed", msg), False)[1])
            threading.Thread(target=_worker, daemon=True).start()

        if iface == IFACE_DATA and method == "SetEnabled":
            (enabled,) = params.unpack()
            _run_async(self._do_set_data_enabled, bool(enabled))
        elif iface == IFACE_MODEM and method == "SetRadioPower":
            (powered,) = params.unpack()
            _run_async(self._do_set_radio_power, bool(powered))
        elif iface == IFACE_MODEM and method == "UnlockPin":
            (pin,) = params.unpack()
            _run_async(self._do_unlock_pin, str(pin))
        else:
            inv.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", f"Unknown method {iface}.{method}")

    def _on_bus_acquired(self, conn, name):
        self.bus = conn
        for iface in self.node_info.interfaces:
            conn.register_object(OBJ_PATH, iface, self._on_method, self._on_get_prop, None)
        LOG.info("Registered %s interfaces on %s", BUS_NAME, OBJ_PATH)

    def _on_name_acquired(self, conn, name):
        LOG.info("Acquired system D-Bus name %s", name)
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def _on_name_lost(self, conn, name):
        LOG.error("Lost D-Bus name %s", name)
        self.running = False
        self.wake_evt.set()
        self.loop.quit()

    def run(self):
        own_id = Gio.bus_own_name(
            Gio.BusType.SYSTEM,
            BUS_NAME,
            Gio.BusNameOwnerFlags.ALLOW_REPLACEMENT | Gio.BusNameOwnerFlags.REPLACE,
            self._on_bus_acquired,
            self._on_name_acquired,
            self._on_name_lost,
        )
        try:
            self.loop.run()
        finally:
            self.running = False
            self.wake_evt.set()
            Gio.bus_unown_name(own_id)


def main():
    bridge = DmailBridge()

    def _stop(signum, frame):
        LOG.info("Received signal %d, stopping g9209-dmail...", signum)
        bridge.running = False
        bridge.wake_evt.set()
        GLib.idle_add(bridge.loop.quit)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    bridge.run()


if __name__ == "__main__":
    main()
