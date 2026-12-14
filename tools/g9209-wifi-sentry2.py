#!/usr/bin/python3
"""
G9209 Wi-Fi 失联哨兵 v2 —— 1 Hz 预兆采样 + 全量快照

背景
----
v1（g9209-wifi-sentry.sh，20 s 采样）只读 DBI vendor ID。
阶段一/二调查指出的盲区（ELBI 握手、PHY/SYSREG、TOPc PLL）它一个都没采。
本脚本把那些寄存器一并纳入，采样频率提到 1 Hz，并在触发条件命中时
立刻把现场落盘、写 TRIGGER、停机（不覆盖）。

每个样本（1 行，空格分隔 key=hex）：
  t=<ISO时间> ep=<DBI vendor id>
  ELBI:  sp=IRQ_SPECIAL lv=IRQ_LEVEL pl=IRQ_PULSE enl=IRQ_EN_LEVEL
         ens=IRQ_EN_SPECIAL enp=IRQ_EN_PULSE lts=APP_LTSSM_ENABLE
         ex1=APP_REQ_EXIT_L1 exm=APP_REQ_EXIT_L1_MODE lnk=RDLH_LINKUP
         dst=DSTATE aw=SLV_AWMISC ar=SLV_ARMISC rn=CORE_RESETN_DISABLE
         pcs=PCS_G_RST pma=PMA_INIT_RST
  CMU_FSYS1 gates: gac= aclk gpc= pclk gs11= sclk11 gs12= sclk12 gs13= sclk13
                   qch= Q-channel force-on
  block= SYSREG 0x1005265c   pmu= PMU 0x105c071c   ppc= phy_pcs 0x156f00e4
  phy0..3 = PHY 0x15630000 的 0x010 / 0x054 / 0x138 / 0x13c
  lock= 4 bit TOPc PLL lock（bit0=bus0 bit1=cc bit2=bus1 bit3=mfc）
  i58= brcmf IRQ sum   i47= GIC 237 父中断 sum
  to= msgbuf 超时计数（5 s 一次）   op= wlp1s0 operstate

触发（任一成立）→ snapshot → TRIGGER → 退出 0：
  · DBI vendor id == 0xffffffff（0.3 s 后、2 s 后再读确认）
  · ELBI IRQ_SPECIAL bit2（LINK_DOWN）置位
  · ELBI IRQ_EN_SPECIAL 非 0
  · LTSSM 低 5 位不在 [0x0d, 0x15]
  · msgbuf 超时计数比基线增加

读法：/dev/mem O_RDONLY + mmap(PROT_READ) 只读 MMIO；
      sysfs config 读走内核驱动自己的读路径（含 ELBI 握手写，是内核既有行为）。
"""
import mmap
import os
import struct
import subprocess
import sys
import time

DIR = os.environ.get("SENTRY_DIR", "/var/lib/wifi-sentry")
INTERVAL = float(os.environ.get("SENTRY_INTERVAL", "1.0"))
RING = int(os.environ.get("SENTRY_RING", "7200"))
START_WAIT = float(os.environ.get("SENTRY_START_WAIT", "30"))
LIVE = os.path.join(DIR, "samples2.log")
TRIGGER = os.path.join(DIR, "TRIGGER")
META = os.path.join(DIR, "TRIGGER.meta")
LAST = os.path.join(DIR, "LAST_INCIDENT")
PIDF = os.path.join(DIR, "sentry2.pid")

DEVID = "0000:01:00.0"
CFG = "/sys/bus/pci/devices/%s/config" % DEVID

# 页对齐的物理基址 → mmap 窗口
WINDOWS = {
    "elbi":   0x15660000,  # link/interrupt 侧带
    "gates":  0x156e0000,  # CMU_FSYS1 门控 + qch
    "phy":    0x15630000,  # combo PHY
    "block":  0x10052000,  # SYSREG (0x1005265c 在本页 +0x65c)
    "pmu":    0x105c0000,  # PMU  (0x105c071c 在本页 +0x71c)
    "ppc":    0x156f0000,  # phy_pcs (0x156f00e4 → +0xe4)
    "topc":   0x10570000,  # CMU_TOPC PLL CON0
}

# (输出名, 窗口, 窗口内偏移)
REGS = [
    ("sp",  "elbi", 0x008),
    ("lv",  "elbi", 0x004),
    ("pl",  "elbi", 0x000),
    ("enl", "elbi", 0x010),
    ("ens", "elbi", 0x014),
    ("enp", "elbi", 0x00c),
    ("lts", "elbi", 0x02c),
    ("ex1", "elbi", 0x040),
    ("exm", "elbi", 0x0f4),
    ("lnk", "elbi", 0x074),
    ("dst", "elbi", 0x088),
    ("aw",  "elbi", 0x11c),
    ("ar",  "elbi", 0x120),
    ("rn",  "elbi", 0x0f0),
    ("pcs", "elbi", 0x130),
    ("pma", "elbi", 0x134),
    ("gac", "gates", 0x800),
    ("gpc", "gates", 0x900),
    ("gs11", "gates", 0xa04),
    ("gs12", "gates", 0xa08),
    ("gs13", "gates", 0xa0c),
    ("qch", "gates", 0xf00),
    ("blk", "block", 0x65c),
    ("pmu", "pmu", 0x71c),
    ("ppc", "ppc", 0xe4),
    ("phy0", "phy", 0x010),
    ("phy1", "phy", 0x054),
    ("phy2", "phy", 0x138),
    ("phy3", "phy", 0x13c),
]

# CMU_TOPC PLL CON0（lock 位 29）
TOPC_PLLS = [
    ("lock.cc",    0x100),   # CC_PLL_CON0
    ("lock.bus0",  0x110),   # BUS0_PLL_CON0
    ("lock.bus1",  0x120),   # BUS1_DPLL_CON0
    ("lock.mfc",   0x130),   # MFC_PLL_CON0
    ("lock.aud",   0x140),   # AUD_PLL_CON0
]
PLL_LOCK_BIT = 1 << 29


class Window:
    __slots__ = ("mm", "base")

    def __init__(self, base):
        self.base = base
        fd = os.open("/dev/mem", os.O_RDONLY)
        try:
            self.mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED,
                                mmap.PROT_READ, offset=base)
        finally:
            os.close(fd)

    def rd32(self, off):
        return struct.unpack_from("<I", self.mm, off)[0]


def read_cfg_id(cfg_fd):
    """sysfs config 读第一个 dword（内核 exynos7420_pcie_rd_own_conf 路径）"""
    try:
        raw = os.pread(cfg_fd, 4, 0)
        if len(raw) == 4:
            return struct.unpack("<I", raw)[0]
    except OSError:
        pass
    return 0


def irq_sums():
    """brcmf 中断（IRQ58）与 GIC 父中断（IRQ47）各 CPU 之和"""
    i58 = i47 = 0
    try:
        with open("/proc/interrupts") as f:
            for line in f:
                if "brcmf_pcie_intr" in line:
                    p = line.split()
                    i58 = sum(int(x) for x in p[1:9] if x.isdigit())
                elif "exynos7420-pcie" in line and "GIC-0" in line:
                    p = line.split()
                    # 这一行有 237（ch1）和 250（ch0），只取 237
                    if "237" in p:
                        i47 = sum(int(x) for x in p[1:9] if x.isdigit())
    except OSError:
        pass
    return i58, i47


def timeout_count():
    """dmesg 里 msgbuf 超时行数（每 5 s 才真正执行一次）"""
    try:
        out = subprocess.run(["dmesg"], capture_output=True, timeout=10)
        return out.stdout.count(b"msgbuf_query_dcmd: Timeout")
    except Exception:
        return -1


def operstate():
    try:
        with open("/sys/class/net/wlp1s0/operstate") as f:
            return f.read().strip()
    except OSError:
        return "?"


def fmt_now():
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t)) + \
        ".%03d" % int((t % 1) * 1000)


class Sampler:
    def __init__(self):
        self.w = {k: Window(v) for k, v in WINDOWS.items()}
        self.cfg_fd = os.open(CFG, os.O_RDONLY)
        self.live_lines = 0
        self.to = -1
        self.to_tick = 0

    def collect(self):
        d = {"t": fmt_now()}
        d["ep"] = "%08x" % read_cfg_id(self.cfg_fd)
        for name, win, off in REGS:
            d[name] = "%08x" % self.w[win].rd32(off)
        # PLL lock 状态位
        lock = 0
        for bit, (name, off) in enumerate(TOPC_PLLS):
            if self.w["topc"].rd32(off) & PLL_LOCK_BIT:
                lock |= 1 << bit
        d["lock"] = "%x" % lock
        i58, i47 = irq_sums()
        d["i58"] = str(i58)
        d["i47"] = str(i47)
        if self.to_tick % 5 == 0 or self.to < 0:
            v = timeout_count()
            if v >= 0:
                self.to = v
        self.to_tick += 1
        d["to"] = str(self.to)
        d["op"] = operstate()
        return d

    def append_live(self, line):
        with open(LIVE, "a") as f:
            f.write(line + "\n")
        self.live_lines += 1
        if self.live_lines > RING + 300:
            try:
                with open(LIVE) as f:
                    lines = f.readlines()
                lines = lines[-RING:]
                tmp = LIVE + ".tmp"
                with open(tmp, "w") as f:
                    f.writelines(lines)
                os.replace(tmp, LIVE)
                self.live_lines = len(lines)
            except OSError:
                pass


def line_of(d):
    keys = ["t", "ep", "sp", "lv", "pl", "enl", "ens", "enp", "lts", "ex1",
            "exm", "lnk", "dst", "aw", "ar", "rn", "pcs", "pma", "gac", "gpc",
            "gs11", "gs12", "gs13", "qch", "blk", "pmu", "ppc", "phy0", "phy1",
            "phy2", "phy3", "lock", "i58", "i47", "to", "op"]
    return " ".join("%s=%s" % (k, d.get(k, "?")) for k in keys)


def evidence(kind, s, extra=""):
    """把触发瞬间的寄存器/文件全部落盘"""
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = os.path.join(DIR, "incident2-%s-%s" % (ts, kind))
    os.makedirs(out, exist_ok=True)
    try:
        # 采样缓冲
        with open(LIVE) as f:
            lines = f.readlines()
        with open(os.path.join(out, "samples2.log"), "w") as f:
            f.writelines(lines[-7200:])
        # 触发瞬间寄存器全表
        with open(os.path.join(out, "regs.txt"), "w") as f:
            for k, v in s.items():
                f.write("%s=%s\n" % (k, v))
        # dmesg
        try:
            with open(os.path.join(out, "dmesg.txt"), "w") as f:
                subprocess.run(["dmesg"], stdout=f, timeout=10)
        except Exception:
            pass
        # interrupts
        try:
            with open("/proc/interrupts") as src, \
                 open(os.path.join(out, "interrupts.txt"), "w") as dst:
                dst.write(src.read())
        except OSError:
            pass
        # config 全量 hexdump
        try:
            with open(CFG, "rb") as f:
                raw = f.read()
            with open(os.path.join(out, "config.txt"), "w") as f:
                for i in range(0, len(raw), 16):
                    f.write("%04x: %s\n" % (i, raw[i:i+16].hex()))
        except OSError:
            pass
        # sysfs 状态
        try:
            with open(os.path.join(out, "pcie.txt"), "w") as f:
                for p in ["power_state", "power/runtime_status",
                          "power/runtime_suspended_time", "link/current_link_speed",
                          "link/current_link_width", "link/max_link_speed",
                          "link/max_link_width", "link/l1_aspm", "link/clkpm",
                          "aer_dev_correctable", "aer_dev_fatal",
                          "aer_dev_nonfatal"]:
                    try:
                        with open("/sys/bus/pci/devices/%s/%s" % (DEVID, p)) as g:
                            f.write("%s: %s\n" % (p, g.read().strip().replace("\n", " ")))
                    except OSError:
                        f.write("%s: <unreadable>\n" % p)
        except OSError:
            pass
        # 网络
        try:
            with open(os.path.join(out, "net.txt"), "w") as f:
                for cmd in (["ip", "-4", "-o", "addr", "show"],
                            ["nmcli", "-t", "-f", "GENERAL.STATE,GENERAL.CONNECTION",
                             "dev", "show", "wlp1s0"]):
                    try:
                        f.write(subprocess.run(cmd, capture_output=True,
                                               text=True, timeout=5).stdout)
                    except Exception:
                        pass
        except OSError:
            pass
        # journal 尾部
        try:
            with open(os.path.join(out, "journal.txt"), "w") as f:
                subprocess.run(["journalctl", "-b", "0", "--no-pager", "-n", "4000"],
                               stdout=f, timeout=20)
        except Exception:
            pass
        # dmesg 中 brcmf / pcie 近况
        try:
            with open(os.path.join(out, "meta.json"), "w") as f:
                import json
                json.dump({
                    "trigger": kind,
                    "detected_at": s.get("t"),
                    "kernel": os.uname().release,
                    "uptime_s": open("/proc/uptime").read().split()[0],
                    "boot_id": open("/proc/sys/kernel/random/boot_id").read().strip(),
                    "sample": s,
                    "extra": extra,
                }, f, indent=2)
        except OSError:
            pass
        with open(TRIGGER, "w") as f:
            f.write(kind + "\n")
        with open(META, "w") as f:
            import json
            json.dump({"trigger": kind, "at": s.get("t"),
                       "sample": s}, f)
        with open(LAST, "w") as f:
            f.write(out + "\n")
        with open(os.path.join(DIR, "sentry2.log"), "a") as f:
            f.write("%s TRIGGER %s -> %s\n" % (fmt_now(), kind, out))
    except Exception as e:
        with open(os.path.join(DIR, "sentry2.err"), "a") as f:
            f.write("%s snapshot error: %r\n" % (fmt_now(), e))
        raise


def main():
    os.makedirs(DIR, exist_ok=True)
    if os.path.exists(TRIGGER):
        print("TRIGGER already exists, exit")
        return 0
    with open(PIDF, "w") as f:
        f.write("%d\n" % os.getpid())

    s = Sampler()
    # 启动等待（1 s 粒度，便于 systemd 及时停止）
    wait = START_WAIT
    while wait > 0:
        time.sleep(1)
        wait -= 1

    with open(os.path.join(DIR, "sentry2.log"), "a") as f:
        f.write("%s start interval=%.1fs kernel=%s\n" %
                (fmt_now(), INTERVAL, os.uname().release))

    last_to = None
    prev = None
    try:
        while True:
            d = s.collect()
            if last_to is None:
                last_to = int(d["to"]) if d["to"].lstrip("-").isdigit() else 0
            s.append_live(line_of(d))

            kind = None
            extra = ""
            # 1) DBI vendor id 全 1（三次确认）
            if d["ep"] == "ffffffff":
                time.sleep(0.3)
                a = "%08x" % read_cfg_id(s.cfg_fd)
                if a == "ffffffff":
                    time.sleep(2.0)
                    b = "%08x" % read_cfg_id(s.cfg_fd)
                    if b == "ffffffff":
                        kind = "DBI_ALL_ONES"
                        extra = "ep=ffffffff confirmed 0.3s+2s"
            # 2) LINK_DOWN 位
            if kind is None and (int(d["sp"], 16) & 0x4):
                kind = "LINK_DOWN"
            # 3) IRQ_EN_SPECIAL 非 0（健康时是 0）
            if kind is None and int(d["ens"], 16) != 0:
                kind = "EN_SPECIAL"
            # 4) LTSSM 低 5 位跑出 0x0d..0x15
            if kind is None:
                lt = int(d["lnk"], 16) & 0x1f
                if not (0x0d <= lt <= 0x15):
                    kind = "LTSSM_OUT"
            # 5) msgbuf 超时增加
            if kind is None:
                to = int(d["to"]) if d["to"].lstrip("-").isdigit() else -1
                if to > last_to:
                    kind = "MSGBUF_TIMEOUT"
            if kind:
                evidence(kind, d, extra)
                return 0
            if d["to"].lstrip("-").isdigit():
                last_to = int(d["to"])
            prev = d
            time.sleep(max(0.05, INTERVAL - 0.05))
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            os.unlink(PIDF)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
