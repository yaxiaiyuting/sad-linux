#!/usr/bin/env python3
"""
SM-G9209 Event-Driven SIM Hotplug Watcher (QMI UIM 0x002E -> 0x0032 Indication)

Replaces legacy polling script + ModemManager restart with direct QMI UIM
Card Status Indication monitoring over qmi-proxy:
  1. Subscribes to QMI UIM 0x002E (Card Status Indication 0x0032).
  2. When a SIM card transitions to 'present' while g9209-volte is not
     registered (or MM1 SIM is missing), restarts g9209-volte.service.
  3. When a SIM hotplug causes 'error: no-atr-received (3)' (common when
     reinserting the tray while booted), waits 1.5s for contact settle,
     tries QMI SIM power-cycle, and if needed restarts g9209-modem.service
     + g9209-volte.service (with a 30s cooldown to prevent loops).
"""

import logging
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import time

LOG = logging.getLogger("g9209-sim-watch")
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)

QMI_DEV = "/dev/wwan0qmi0"
COOLDOWN_SECS = 30.0
VOLTE_SOCK = "/run/g9209-volte.sock"


def parse_tlvs(pkt, pos):
    out = {}
    while pos + 3 <= len(pkt):
        t, l = struct.unpack_from("<BH", pkt, pos)
        out[t] = pkt[pos + 3 : pos + 3 + l]
        pos += 3 + l
    return out


def parse_card_status(tlv10):
    """Return list of (slot_idx_1based, card_state, err_code) from QMI UIM TLV 0x10."""
    if len(tlv10) < 9:
        return []
    num_slots = tlv10[8]
    pos = 9
    slots = []
    for idx in range(1, num_slots + 1):
        if pos + 6 > len(tlv10):
            break
        card_state, _upin_st, _upin_r, _upuk_r, err_code, num_apps = struct.unpack_from("<BBBBBB", tlv10, pos)
        pos += 6
        slots.append((idx, card_state, err_code))
        for _ in range(num_apps):
            if pos + 4 > len(tlv10):
                break
            aid_len = tlv10[pos + 3]
            pos += 4 + aid_len + 8
    return slots


class SimWatcher:
    def __init__(self):
        self.running = True
        self.sock = None
        self.cid = None
        self.txid = 1
        self.ctl_txid = 1
        self.last_recovery = 0.0
        self.connected_at = 0.0
        self.prev_slots = {}

    def _recv_qmux(self):
        hdr = b""
        while len(hdr) < 3:
            c = self.sock.recv(3 - len(hdr))
            if not c:
                raise ConnectionError("qmi-proxy EOF")
            hdr += c
        _, ln = struct.unpack("<BH", hdr)
        body = b""
        while len(body) < ln - 2:
            c = self.sock.recv(ln - 2 - len(body))
            if not c:
                raise ConnectionError("qmi-proxy EOF")
            body += c
        return hdr + body

    def _ctl(self, mid, tlvs):
        tid = self.ctl_txid
        self.ctl_txid = (self.ctl_txid % 250) + 1
        sdu = struct.pack("<BBHH", 0x00, tid, mid, len(tlvs)) + tlvs
        self.sock.sendall(struct.pack("<BHBBB", 0x01, 5 + len(sdu), 0, 0, 0) + sdu)
        dl = time.time() + 8.0
        while time.time() < dl:
            pkt = self._recv_qmux()
            if pkt[4] == 0x00:
                _, r_tid, r_mid, _ = struct.unpack_from("<BBHH", pkt, 6)
                if r_tid == tid and r_mid == mid:
                    return parse_tlvs(pkt, 12)
        raise TimeoutError(f"CTL 0x{mid:04x} timeout")

    def _uim_req(self, mid, tlvs=b""):
        tid = self.txid
        self.txid = (self.txid % 65000) + 1
        sdu = struct.pack("<BHHH", 0x00, tid, mid, len(tlvs)) + tlvs
        self.sock.sendall(struct.pack("<BHBBB", 0x01, 5 + len(sdu), 0, 0x0B, self.cid) + sdu)
        dl = time.time() + 8.0
        while time.time() < dl:
            pkt = self._recv_qmux()
            if pkt[4] == 0x0B and pkt[5] == self.cid:
                flags, r_tid, r_mid, _ = struct.unpack_from("<BHHH", pkt, 6)
                if (flags & 0x02) and r_tid == tid and r_mid == mid:
                    return parse_tlvs(pkt, 13)
        raise TimeoutError(f"UIM 0x{mid:04x} timeout")

    def connect(self):
        self.close()
        while self.running and not os.path.exists(QMI_DEV):
            time.sleep(1.0)
        if not self.running:
            return
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(8.0)
        try:
            s.connect("\x00qmi-proxy")
        except (ConnectionRefusedError, FileNotFoundError):
            subprocess.Popen(
                ["/usr/libexec/qmi-proxy"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            for _ in range(20):
                time.sleep(0.2)
                try:
                    s.connect("\x00qmi-proxy")
                    break
                except OSError:
                    pass
            else:
                s.close()
                raise
        self.sock = s
        dev_b = QMI_DEV.encode()
        r = self._ctl(0xFF00, struct.pack("<BH", 0x01, len(dev_b)) + dev_b)
        if r.get(0x02, b"\x01\x00")[:2] != b"\x00\x00":
            raise RuntimeError(f"qmi-proxy open failed: {r}")
        r_cid = self._ctl(0x0022, struct.pack("<BHB", 0x01, 1, 0x0B))
        self.cid = r_cid[0x01][1]

        # Query initial card status
        st = self._uim_req(0x002F)
        if 0x10 in st:
            slots = parse_card_status(st[0x10])
            self.prev_slots = {idx: (cs, err) for idx, cs, err in slots}
            LOG.info("Initial SIM slots: %s", self.prev_slots)

        # Subscribe to UIM Card Status Indications (0x0032)
        self._uim_req(0x002E, struct.pack("<BHI", 0x01, 4, 0x00000001))
        self.sock.setblocking(False)
        self.connected_at = time.monotonic()
        LOG.info("Listening for QMI UIM Card Status Indications (cid=%d)...", self.cid)

    def close(self):
        if self.sock:
            try:
                self.sock.settimeout(2.0)
                if self.cid is not None:
                    self._ctl(0x0023, struct.pack("<BHBB", 0x01, 2, 0x0B, self.cid))
            except Exception:
                pass
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None
        self.cid = None

    def _volte_has_sim(self):
        if not os.path.exists(VOLTE_SOCK):
            return False
        r = subprocess.run(["g9209-volte-ctl", "status"], capture_output=True, text=True, timeout=5)
        return '"registered": true' in r.stdout

    def _handle_slots(self, slots, is_indication=False):
        cur = {idx: (cs, err) for idx, cs, err in slots}
        changed = cur != self.prev_slots
        if not changed and is_indication:
            return
        LOG.info("SIM card event (ind=%s): %s -> %s", is_indication, self.prev_slots, cur)
        old = self.prev_slots
        self.prev_slots = cur

        now = time.time()
        if now - self.last_recovery < COOLDOWN_SECS:
            return

        # Case 1: Any slot became present while VoLTE isn't up
        if any(cs == 1 for cs, _ in cur.values()) and not self._volte_has_sim():
            self.last_recovery = now
            LOG.info("SIM present and VoLTE inactive -> restarting g9209-volte.service")
            subprocess.run(["systemctl", "restart", "g9209-volte.service"], check=False)
            return

        # Case 2: Hotplug indication moved slot 1/2 into error: no-atr-received (3)
        # Ignore MDM9635's initial empty-slot probe right after modem boot (first 8s,
        # transitioning straight from initial (0,0) with no previously-present SIM).
        if is_indication and any(
            cur[idx] == (2, 3) and old.get(idx) != (2, 3)
            for idx in cur
        ):
            since_conn = time.monotonic() - self.connected_at
            had_present = any(cs == 1 for cs, _ in old.values())
            if since_conn < 8.0 and not had_present:
                LOG.info(
                    "Ignoring initial post-boot no-atr-received probe (%.1fs after connect, no prior SIM)",
                    since_conn,
                )
                return
            LOG.info("Detected SIM hotplug ATR failure (no-atr-received); settling 1.5s...")
            time.sleep(1.5)
            # Try clean QMI power-cycle on Slot 1 first
            subprocess.run(["qmicli", "-d", QMI_DEV, "-p", "--uim-sim-power-off=1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.5)
            p_on = subprocess.run(["qmicli", "-d", QMI_DEV, "-p", "--uim-sim-power-on=1"], capture_output=True, text=True)
            if p_on.returncode == 0:
                LOG.info("SIM Slot 1 power-on succeeded; restarting g9209-volte.service")
                self.last_recovery = time.time()
                subprocess.run(["systemctl", "restart", "g9209-volte.service"], check=False)
                return

            # If MDM9635 latched Internal error on tray re-insert, reset modem + VoLTE!
            self.last_recovery = time.time()
            LOG.warning("SIM power-on failed after hotplug -> restarting g9209-modem.service & g9209-volte.service")
            subprocess.run(["systemctl", "stop", "g9209-volte.service"], check=False)
            subprocess.run(["systemctl", "restart", "g9209-modem.service"], check=False)
            subprocess.run(["systemctl", "start", "g9209-volte.service"], check=False)
            raise ConnectionResetError("Reconnecting after modem restart")

    def run(self):
        while self.running:
            try:
                self.connect()
                while self.running:
                    r, _, _ = select.select([self.sock], [], [], 2.0)
                    if not r:
                        continue
                    self.sock.setblocking(True)
                    try:
                        pkt = self._recv_qmux()
                    finally:
                        if self.sock:
                            self.sock.setblocking(False)
                    if pkt[4] == 0x0B and len(pkt) >= 13:
                        flags, _, mid, _ = struct.unpack_from("<BHHH", pkt, 6)
                        if (flags & 0x04) and mid == 0x0032:
                            tlvs = parse_tlvs(pkt, 13)
                            if 0x10 in tlvs:
                                self._handle_slots(parse_card_status(tlvs[0x10]), is_indication=True)
            except Exception as e:
                if self.running:
                    LOG.warning("SIM watcher reconnecting (%s)...", e)
                    self.close()
                    time.sleep(3.0)
        self.close()


def main():
    w = SimWatcher()
    def _stop(signum, frame):
        w.running = False
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    w.run()


if __name__ == "__main__":
    main()
