#!/usr/bin/env python3
"""Exercise the patched Exynos + brcmfmac C paths with fake MMIO, never on hardware."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


def extract(source, start, end="\n}"):
    pos = source.index(start)
    return source[pos:source.index(end, pos) + len(end)] + "\n"


def generate(tree):
    host = (tree / "drivers/pci/controller/dwc/pci-exynos7420.c").read_text()
    path = tree / "drivers/net/wireless/broadcom/brcm80211/brcmfmac"
    cfg = (path / "cfg80211.c").read_text()
    msg = (path / "msgbuf.c").read_text()
    parts = [r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <string.h>
typedef uint32_t u32;
typedef unsigned long long u64;
typedef uint16_t u16;
typedef int s32;
#define __iomem
#define BIT(x) (1U << (x))
#define U32_MAX UINT32_MAX
#define NSEC_PER_SEC 1000000000LL
#define NSEC_PER_MSEC 1000000LL
#define PCI_VENDOR_ID_BROADCOM 0x14e4
#define IS_BUILTIN(x) 1
static unsigned int logs;
#define dev_warn(dev, fmt, ...) do { ++logs; if (0) printf(fmt, __VA_ARGS__); } while (0)
struct device { void *driver, *data; };
struct pci_host_bridge { struct { struct device *parent; } dev; };
struct pci_dev { struct device dev; int vendor, device; struct pci_host_bridge *bus; };
static struct { int driver; } exynos7420_pcie_driver;
static bool board = true;
static u64 now;
static int locked;
#define dev_is_pci(dev) ((dev) != NULL)
#define of_machine_is_compatible(name) (board)
#define to_pci_dev(dev) ((struct pci_dev *)(dev))
#define pci_find_host_bridge(b) (b)
#define dev_get_drvdata(d) ((d)->data)
static u64 ktime_get_ns(void) { return now; }
#define raw_spin_lock_irqsave(l, f) do { assert(!locked); locked = (f) = 1; } while (0)
#define raw_spin_unlock_irqrestore(l, f) do { assert(locked && (f)); locked = 0; } while (0)
static bool test_and_set_bit(int bit, unsigned long *word) {
    bool old = *word & BIT(bit);
    *word |= BIT(bit);
    return old;
}
""", extract(host, "struct exynos7420_wifi_event {", "\n};"),
        extract(host, "static void exynos7420_record_id("),
        extract(host, "static void exynos7420_record_irq("),
        extract(host, "static bool exynos7420_wifi_pair(")]
    names = ('EXYNOS7420_PCIE_IRQ_', 'EXYNOS7420_PCIE_ELBI_RDLH_LINKUP',
             'EXYNOS7420_WIFI_DSTATE', 'EXYNOS7420_FSYS1_', 'EXYNOS7420_PCIE_QCH_',
             'EXYNOS7420_PCIE_PMU_PHY_CONTROL')
    for line in host.replace("\\\n", " ").splitlines():
        if line.startswith("#define ") and line.split()[1].startswith(names):
            parts.append(line + "\n")
    parts.append(r"""
struct exynos7420_pcie {
    struct { struct device *dev; struct { struct pci_host_bridge *bridge; } pp; } pci;
    struct { struct exynos7420_wifi_event wifi; struct { struct { u64 end; } before; } msi; } history;
    int ch_num;
    void *gates_base, *elbi_base, *cmu_base, *pmu_base;
    unsigned long wifi_loss_seen;
};
static struct exynos7420_pcie ep;
static u32 gates[1024], elbi[1024], pmu = 1, cmu = 1;
static int irq_during, reads, elbi_reads;
static u32 readl(const void *p) {
    assert(!locked);
    ++reads;
    if ((uintptr_t)p >= (uintptr_t)elbi && (uintptr_t)p < (uintptr_t)(elbi+1024)) {
        ++elbi_reads;
        if (irq_during) {
            exynos7420_record_irq(&ep.history.wifi, now, 0, 2, 0);
            irq_during = 0;
        }
    }
    return *(const u32 *)p;
}
""")
    parts.extend([extract(host, "static u32 exynos7420_wifi_snapshot("),
                  extract(host, "bool exynos7420_wifi_timeout(")])
    parts.append(r"""
enum { BRCMF_VIF_STATUS_CONNECTED = 0, BRCMF_VIF_STATUS_CONNECTING,
       BRCMF_VIF_STATUS_EAP_SUCCESS, BRCMF_VIF_STATUS_ASSOC_SUCCESS,
       BRCMF_SCAN_STATUS_SUPPRESS, NL80211_IFTYPE_STATION, NL80211_IFTYPE_P2P_CLIENT };
#define BRCMF_BUS_UP 1
#define BRCMF_PROTO_MSGBUF 1
#define BRCMF_PROFILE_FWSUP_NONE 0
#define WLAN_REASON_UNSPECIFIED 1
#define BRCMF_C_GET_ASSOCLIST 159
#define brcmf_dbg(...) ((void)0)
#define bphy_err(...) ((void)0)
#define bphy_info_once(...) ((void)0)
#define brcmf_fil_cmd_data_set(...) (++writes, 0)
#define brcmf_set_pmk(...) (++writes)
#define brcmf_btcoex_set_mode(...) (++writes)
#define cfg80211_disconnected(nd, why, ie, len, local, flags) do { \
    assert((nd) && (local) && (why)==WLAN_REASON_UNSPECIFIED); ++notifications; } while (0)
#define brcmf_init_prof(prof) ((prof)->use_fwsup = 0)
#define brcmf_net_setcarrier(ifp, on) do { assert(!(on)); ++dropped; } while (0)
#define test_bit(b, s) (*(s) & BIT(b))
#define clear_bit(b, s) (*(s) &= ~BIT(b))
static bool test_and_clear_bit(int b, unsigned long *s) {
    bool set = test_bit(b, s); clear_bit(b, s); return set;
}
static int writes, notifications, dropped;
struct brcmf_pub {
    struct { int state, proto_type; struct device *dev; } *bus_if;
};
struct brcmf_cfg80211_info {
    struct brcmf_pub *pub;
    unsigned long scan_status;
    struct { int count; } assoclist;
};
struct wireless_dev {
    int iftype;
    void *netdev;
    struct brcmf_cfg80211_info *wiphy;
};
struct brcmf_cfg80211_vif {
    struct wireless_dev wdev;
    unsigned long sme_state;
    struct { int use_fwsup; } profile;
};
struct brcmf_if { struct brcmf_cfg80211_vif *vif; int bsscfgidx; };
#define wiphy_to_cfg(w) (w)
static int query(struct brcmf_pub *drvr, unsigned cmd) {
    int timeout = 0;
""")
    parts.append(extract(msg, "\tif (!timeout) {\n\t\tbphy_err(drvr, \"Timeout on response", "\n\t}"))
    parts.append("    return 0;\n}\n")
    parts.append(extract(cfg, "static void __brcmf_link_down("))
    parts.append("""
static int report(struct brcmf_cfg80211_info *cfg, struct brcmf_if *ifp, int err) {
    struct wireless_dev *wdev = &ifp->vif->wdev;
    struct brcmf_pub *drvr = cfg->pub;
""")
    parts.append(extract(cfg, "\t\t\tif (IS_BUILTIN(CONFIG_PCI_EXYNOS7420) && err == -ENOLINK", "\n\t\t\t}"))
    parts.append(r"""
    return -EOPNOTSUPP;
}
int main(void) {
    struct device controller = { &exynos7420_pcie_driver.driver, &ep };
    struct pci_host_bridge host = { .dev.parent = &controller };
    struct pci_dev card = { .vendor=0x14e4, .device=0x43e9, .bus=&host };
    struct brcmf_pub drvr;
    typeof(*drvr.bus_if) bus = {1, 1, &card.dev};
    drvr.bus_if = &bus;
    struct brcmf_cfg80211_info cfg = { .pub = &drvr };
    struct brcmf_cfg80211_vif vif = { .wdev = {NL80211_IFTYPE_STATION, &card, &cfg},
                                     .sme_state = 15, .profile.use_fwsup = 1 };
    struct brcmf_if ifp = { &vif, 0 };
    struct exynos7420_wifi_event *e = &ep.history.wifi;
    ep.pci.pp.bridge = &host;
    ep.pci.dev = &controller;
    ep.gates_base = gates; ep.elbi_base = elbi; ep.pmu_base = &pmu; ep.cmu_base = &cmu;
    memset(gates, 0xff, sizeof(gates));
    elbi[EXYNOS7420_PCIE_IRQ_SPECIAL/4] = 0x2003c;
    elbi[EXYNOS7420_PCIE_IRQ_EN_SPECIAL/4] = 1;
    elbi[EXYNOS7420_PCIE_IRQ_PULSE/4] = 0x100;
    elbi[EXYNOS7420_PCIE_IRQ_LEVEL/4] = 0x18;
    elbi[EXYNOS7420_PCIE_ELBI_RDLH_LINKUP/4] = 0x3b01f11;
    assert(query(&drvr,159) == -EIO && !reads); /* modem */
    ep.ch_num = 1; board = false;
    assert(query(&drvr,159) == -EIO && !reads);
    board = true; card.device = 0x0001;
    assert(query(&drvr,159) == -EIO && !reads);
    card.device = 0x43e9;
    exynos7420_record_irq(e, 6539486151500ULL, 0, 2, 0x60000);
    ep.history.msi.before.end = 6539486153716ULL;
    now = 6544032000000ULL;
    assert(query(&drvr,159) == -EIO && elbi_reads == 6);
    int n = reads;
    assert(query(&drvr,159) == -EIO && reads == n);
    assert(report(&cfg,&ifp,-EIO) == -EOPNOTSUPP && !notifications && !writes);
    const u64 t = 6586200471522ULL;
    now = t + 2*NSEC_PER_SEC;
    exynos7420_record_id(e,t,U32_MAX);
    assert(!exynos7420_wifi_pair(e,now));
    exynos7420_record_id(e,t+199*NSEC_PER_MSEC,U32_MAX);
    assert(!exynos7420_wifi_pair(e,now));
    exynos7420_record_id(e,t+200*NSEC_PER_MSEC,U32_MAX);
    assert(exynos7420_wifi_pair(e,now));
    exynos7420_record_id(e,t+201*NSEC_PER_MSEC,0xa574144d);
    assert(!exynos7420_wifi_pair(e,now));
    exynos7420_record_id(e,t+202*NSEC_PER_MSEC,U32_MAX);
    exynos7420_record_id(e,t+3*NSEC_PER_SEC,U32_MAX);
    assert(!exynos7420_wifi_pair(e,t+4*NSEC_PER_SEC));
    exynos7420_record_id(e,t+4*NSEC_PER_SEC,0xa574144d);
    /* Replay the incident with a simulated second ID read at +250 ms. */
    exynos7420_record_id(e,t,U32_MAX);
    exynos7420_record_id(e,t+250*NSEC_PER_MSEC,U32_MAX);
    assert(!exynos7420_wifi_pair(e,t+31*NSEC_PER_SEC));
    assert(exynos7420_wifi_pair(e,now));
    struct exynos7420_wifi_event pair = *e;
    pmu = 0; n=elbi_reads;
    assert(query(&drvr,159) == -EIO && elbi_reads == n);
    pmu = 1; cmu = 0;
    assert(query(&drvr,159) == -EIO && elbi_reads == n);
    cmu = 1;
    elbi[EXYNOS7420_PCIE_IRQ_SPECIAL/4] = 0x60000;
    assert(query(&drvr,159) == -EIO);
    elbi[EXYNOS7420_PCIE_IRQ_SPECIAL/4] = U32_MAX;
    assert(query(&drvr,159) == -EIO);
    elbi[EXYNOS7420_PCIE_IRQ_SPECIAL/4] = 0x2003c;
    irq_during = 1;
    assert(query(&drvr,159) == -EIO && !exynos7420_wifi_pair(e,now));
    *e = pair;
    assert(query(&drvr,42) == -EIO);
    assert(query(&drvr,159) == -ENOLINK);
    ifp.bsscfgidx = 1; assert(report(&cfg,&ifp,-ENOLINK) == -EOPNOTSUPP);
    ifp.bsscfgidx = 0; vif.wdev.iftype = NL80211_IFTYPE_P2P_CLIENT;
    assert(report(&cfg,&ifp,-ENOLINK) == -EOPNOTSUPP);
    vif.wdev.iftype = NL80211_IFTYPE_STATION;
    assert(!notifications && !writes && !dropped);
    assert(report(&cfg,&ifp,query(&drvr,159)) == -ENOLINK);
    assert(!vif.sme_state && !vif.profile.use_fwsup);
    assert(report(&cfg,&ifp,-ENOLINK) == -EOPNOTSUPP);
    assert(!writes && notifications == 1 && dropped == 1 && !locked);
    puts("PASS: board and channel guards, timing, intervening IRQ, recovery, invalid MMIO");
    puts("PASS: confirmed timeout withdrew one stale association without extra firmware commands");
    return 0;
}
""")
    return "".join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="patched #18 ARM64 Linux source tree")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "loss.c"
        path.write_text(generate(opts.source))
        exe = path.with_suffix("")
        subprocess.run(["gcc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-O2", str(path), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == "__main__":
    main()

