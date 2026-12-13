#!/bin/bash
# G9209 WiFi 失联哨兵
#
# 干什么
# ------
# 每 20 秒采一次极便宜的健康指标；一旦判定 PCIe 链路死亡，就把整份现场
# 落到 /var/lib/wifi-sentry/incident-<ts>/ 并停机——现场只抓一次，抓完不再覆盖。
#
# 为什么不用 g9209-pcie-watch
# --------------------------
# 那个服务被 80-wifi18.conf 的 ExecCondition 有意限制成只在 #17 上跑
# （`baseline` 判据 = 内核不是 #18）。#18 上需要独立哨兵，否则没人盯着。
#
# 判定逻辑（避免误报）
# -------------------
#   1. 端点 config 读回 0xffffffff
#   2. 300 ms 后复读仍为 0xffffffff
#   3. 2 秒后再复读，仍为 0xffffffff（排除瞬时读错）
#   4. 且此刻 msgbuf 超时计数 > 0（证明确实有固件通信失败）
# 四条同时成立才判死。任一环读到正常值就重置，不计入故障。
#
# 落的现场
# --------
#   samples.log        失败前最后 200 帧采样（含时间戳、端点/根口 ID、IRQ58、超时计数）
#   dmesg.txt          完整 4 MB 环形缓冲
#   interrupts.txt     /proc/interrupts 全文
#   pcie.txt           三个设备的 config、link、电源、AER
#   regulators.txt     所有 regulator 的 state/microvolts
#   clocks.txt         FSYS1 相关时钟的 enable_count
#   journal.txt        本次启动的 journal（-b 0）
#   net.txt            nmcli / iw / ip 全量
#   ps.txt             进程列表
#   meta.json          时间戳、内核版本、boot_id、判定依据
#   TRIGGER            空文件，主机侧轮询看这个
set -u

DIR=${SENTRY_DIR:-/var/lib/wifi-sentry}
LIVE=$DIR/samples.log
PIDF=$DIR/sentry.pid
INTERVAL=${SENTRY_INTERVAL:-20}
EP=0000:01:00.0
RP=0000:00:00.0
IF=wlp1s0
RING=200

mkdir -p "$DIR"

log() { printf '%s %s\n' "$(date '+%F %T.%3N')" "$*" >> "$LIVE"; }

# 端点 config 前 4 字节
ep_id() { setpci -s "$EP" 00.l 2>/dev/null || echo ERR; }
rp_id() { setpci -s "$RP" 00.l 2>/dev/null || echo ERR; }

# 所有 CPU 的 brcmf MSI 计数之和
irq58() {
    awk '/DW-PCI-MSI-0000:01:00.0/ {s=0; for(i=2;i<=9;i++) s+=$i; print s; exit}' /proc/interrupts 2>/dev/null
}

# ⚠️ 不要写成 `grep -c ... || echo 0`：
# grep -c 在 0 匹配时「输出 0 且退出码 1」，`|| echo 0` 会再补一行，
# 变量变成 "0\n0"，拼进日志就会多出一个孤立字符。先接住再用默认值。
to_count() {
    local n
    n=$(dmesg 2>/dev/null | grep -c 'msgbuf_query_dcmd: Timeout' 2>/dev/null) || true
    printf '%s' "${n:-0}"
}

# 采样一帧（便宜：2 次 setpci + 1 次 /proc 读 + 1 次 dmesg 计数）
frame() {
    local e r i t
    e=$(ep_id); r=$(rp_id); i=$(irq58); t=$(to_count)
    printf '%s ep=%s rp=%s irq58=%s to=%s\n' "$(date '+%F %T.%3N')" "$e" "$r" "${i:-0}" "${t:-0}" >> "$LIVE"
    # 环形裁剪
    local n
    n=$(wc -l < "$LIVE" 2>/dev/null || echo 0)
    if [ "$n" -gt "$RING" ]; then
        tail -n "$RING" "$LIVE" > "$LIVE.tmp" && mv "$LIVE.tmp" "$LIVE"
    fi
}

# 判定是否真的断链
dead() {
    local a b c
    a=$(ep_id)
    [ "$a" = "ffffffff" ] || return 1
    sleep 0.3
    b=$(ep_id)
    [ "$b" = "ffffffff" ] || return 1
    sleep 2
    c=$(ep_id)
    [ "$c" = "ffffffff" ] || return 1
    # 必须有固件通信失败作旁证
    local t
    t=$(to_count)
    [ "${t:-0}" -gt 0 ] || return 1
    return 0
}

snapshot() {
    local ts out
    ts=$(date '+%Y%m%d-%H%M%S')
    out=$DIR/incident-$ts
    mkdir -p "$out"

    # 冻结采样，避免抢 IO
    cp -f "$LIVE" "$out/samples.log" 2>/dev/null

    dmesg > "$out/dmesg.txt" 2>&1
    cp /proc/interrupts "$out/interrupts.txt" 2>/dev/null

    {
        echo "=== 抓取时间 $(date -Is) ==="
        echo "=== 判定前 300ms / 2s 三次复读均 ffffffff，且 msgbuf 超时 > 0 ==="
        echo
        echo "--- 端点 $EP ---"
        setpci -s "$EP" 00.l 2>&1
        setpci -s "$EP" 04.l 2>&1
        setpci -s "$EP" 10.l 2>&1
        echo "power_state: $(cat /sys/bus/pci/devices/$EP/power_state 2>/dev/null)"
        echo "runtime:     $(cat /sys/bus/pci/devices/$EP/power/runtime_status 2>/dev/null)"
        echo "l1_aspm:     $(cat /sys/bus/pci/devices/$EP/link/l1_aspm 2>/dev/null)"
        echo "clkpm:       $(cat /sys/bus/pci/devices/$EP/link/clkpm 2>/dev/null)"
        for f in current_link_speed current_link_width max_link_speed max_link_width; do
            echo "$f: $(cat /sys/bus/pci/devices/$EP/$f 2>/dev/null)"
        done
        echo "AER correctable: $(cat /sys/bus/pci/devices/$EP/aer_dev_correctable 2>/dev/null | tr '\n' ' ')"
        echo "AER fatal:       $(cat /sys/bus/pci/devices/$EP/aer_dev_fatal 2>/dev/null | tr '\n' ' ')"
        echo "AER nonfatal:    $(cat /sys/bus/pci/devices/$EP/aer_dev_nonfatal 2>/dev/null | tr '\n' ' ')"
        echo
        echo "--- 根口 $RP ---"
        setpci -s "$RP" 00.l 2>&1
        setpci -s "$RP" 04.l 2>&1
        echo
        echo "--- 对照：modem 0001:01:00.0 ---"
        setpci -s 0001:01:00.0 00.l 2>&1
        echo
        echo "--- 中断相关 ---"
        grep -E "DW-PCI-MSI|exynos7420-pcie" /proc/interrupts 2>/dev/null
        echo
        echo "--- 采样缓冲最后 30 帧 ---"
        tail -30 "$out/samples.log" 2>/dev/null
    } > "$out/pcie.txt" 2>&1

    {
        for d in /sys/class/regulator/regulator.*/; do
            n=$(cat "$d/name" 2>/dev/null)
            [ -n "$n" ] && printf '%-28s %-10s %s uV\n' "$n" "$(cat $d/state 2>/dev/null)" "$(cat $d/microvolts 2>/dev/null)"
        done
    } > "$out/regulators.txt" 2>&1

    grep -E "sclk_phy_fsys1|aclk_fsys1_200|oscclk_phy_clkout" /sys/kernel/debug/clk/clk_summary 2>/dev/null \
        > "$out/clocks.txt"

    journalctl -b 0 --no-pager > "$out/journal.txt" 2>&1

    {
        echo "--- nmcli ---"
        nmcli -t -f GENERAL.STATE,GENERAL.CONNECTION dev show "$IF" 2>&1
        echo "--- iw link ---"
        iw dev "$IF" link 2>&1
        echo "--- ip ---"
        ip -4 -o addr show 2>&1
        echo "--- operstate/carrier ---"
        echo "operstate=$(cat /sys/class/net/$IF/operstate 2>/dev/null) carrier=$(cat /sys/class/net/$IF/carrier 2>/dev/null)"
    } > "$out/net.txt" 2>&1

    ps -eo pid,ppid,stat,etime,pcpu,pmem,comm --sort=-pcpu 2>/dev/null | head -40 > "$out/ps.txt"

    cat > "$out/meta.json" <<JSON
{
  "detected_at": "$(date -Is)",
  "kernel": "$(uname -r)",
  "kernel_build": "$(uname -v)",
  "boot_id": "$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)",
  "uptime_seconds": $(awk '{printf "%d", $1}' /proc/uptime 2>/dev/null || echo 0),
  "endpoint": "$EP",
  "rootport": "$RP",
  "endpoint_id": "$(ep_id)",
  "rootport_id": "$(rp_id)",
  "irq58": $(irq58 2>/dev/null || echo 0),
  "msgbuf_timeouts": $(to_count 2>/dev/null || echo 0),
  "sampler": "g9209-wifi-sentry",
  "interval_seconds": $INTERVAL
}
JSON

    # 触发标记（主机侧轮询这个）
    : > "$DIR/TRIGGER"
    cp -f "$out/meta.json" "$DIR/TRIGGER.meta" 2>/dev/null

    sync
    echo "$out" > "$DIR/LAST_INCIDENT"
}

# ── 主循环 ──
echo $$ > "$PIDF"
# ⚠️ INT/TERM 的 trap 必须显式 exit：
# 如果只删 pidfile 不退出，主循环会继续跑到下一个分片 sleep 结束，
# systemd 等满 TimeoutStopSec 后 SIGKILL，日志里就会出现
# "Failed with result 'timeout'"（实测踩到过两次）。
trap 'rm -f "$PIDF"; exit 0' INT TERM
trap 'rm -f "$PIDF"' EXIT

log "# sentry start interval=${INTERVAL}s kernel=$(uname -r)"

# 启动自检：刚开机时 PCIe 还没枚举完，先等 30 秒。
# ⚠️ 必须拆成 1 秒粒度：bash 在前台 sleep 期间不处理 TERM，
# 单个 sleep 30 会让 systemctl stop 卡满 22 秒以上（实测踩到）。
remain=30
while [ "$remain" -gt 0 ]; do
    sleep 1
    remain=$((remain - 1))
done

while :; do
    # 已有现场就退出，不再覆盖
    [ -f "$DIR/TRIGGER" ] && { log "# TRIGGER 已存在，退出"; break; }

    frame

    if dead; then
        log "# ★ 判定断链：三次复读均 ffffffff 且 msgbuf 超时 > 0"
        snapshot
        log "# 现场已保存到 $(cat "$DIR/LAST_INCIDENT" 2>/dev/null)"
        break
    fi

    # 1 秒粒度分片 sleep：收到 TERM 最多 1 秒就能响应
    remain=$INTERVAL
    while [ "$remain" -gt 0 ]; do
        sleep 1
        remain=$((remain - 1))
    done
done

log "# sentry exit"
rm -f "$PIDF"
