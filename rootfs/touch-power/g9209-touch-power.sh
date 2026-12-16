#!/bin/bash
# G9209 触摸屏 / 触摸键供电脚本（兼容 #24+ 内核接管模式与 #23 旧内核回退模式）
#
# #24+ 内核（P1-10 已落地）：
#   - S2MPS15 LDO15 (tsp_io 1.85V, reg 0x42) 与 S2MPB02 LDO17 (tsp_avdd 3.3V, reg 0x2e)
#     已由内核 regulator + stmfts 驱动原生接管（含冷启动 2s 供电复位与 sysfs repower 热恢复）。
#   - 严禁再在用户态用 i2cset 强关 LDO15 或 unbind/bind stmfts，否则会与内核驱动竞态并破坏 mutter 的 fd。
#   - 本脚本在 #24+ 下仅负责：
#       1) 确保电容键电源 S2MPS15 LDO21 (vtouch_3.3v, reg 0x48=0xfc) 开启及 mbr-touchkey 绑定；
#       2) 检查 stmfts 状态，仅在异常时通过内核 sysfs repower 无解绑热恢复。
#
# #23 及更早内核（无 stmfts/repower sysfs）：保留原全量 i2cset + unbind/bind 逻辑。

set -u
TAG="g9209-touch-power"
log() { echo "$TAG: $*"; }

for i in $(seq 1 20); do
    command -v i2cset >/dev/null 2>&1 && break
    sleep 0.5
done
command -v i2cset >/dev/null 2>&1 || { log "i2cset 不存在"; exit 1; }

find_s2mps15() {
    for bus in /dev/i2c-*; do
        n=${bus#/dev/i2c-}
        v=$(i2cget -y -f "$n" 0x66 0x00 2>/dev/null) || continue
        [ "$v" = "0x12" ] && { echo "$n"; return 0; }
    done
    return 1
}

find_s2mpb02() {
    for bus in /dev/i2c-*; do
        n=${bus#/dev/i2c-}
        v=$(i2cget -y -f "$n" 0x59 0x2e 2>/dev/null) || continue
        [ -n "$v" ] && { echo "$n"; return 0; }
    done
    return 1
}

find_stmfts_node() {
    local node
    for node in /sys/bus/i2c/devices/*-0049; do
        [ -r "$node/of_node/compatible" ] || continue
        if tr '\0' '\n' < "$node/of_node/compatible" | grep -Fxq 'st,stmfts'; then
            echo "$node"
            return 0
        fi
    done
    return 1
}

STMFTS_NODE=$(find_stmfts_node || true)

# ============================================================
# 路径 A：#24+ 内核原生接管模式（存在 stmfts repower sysfs）
# ============================================================
if [ -n "$STMFTS_NODE" ] && [ -w "$STMFTS_NODE/repower" ]; then
    log "检测到内核原生触摸供电/复位支持 ($STMFTS_NODE/repower)，跳过 LDO15/17 手动操作与 unbind"

    # 仅确保电容返回/多任务键供电 LDO21 (vtouch_3.3v, reg 0x48 = 0xfc) 开启
    BUS15=$(find_s2mps15 || true)
    if [ -n "$BUS15" ]; then
        cur48=$(i2cget -y -f "$BUS15" 0x66 0x48 2>/dev/null || echo "")
        if [ "$cur48" != "0xfc" ]; then
            i2cset -y -f "$BUS15" 0x66 0x48 0xfc && log "  LDO21(vtouch)=0xfc (3.3V on)"
        else
            log "  LDO21(vtouch) 已开启 (0xfc)"
        fi
    fi

    # 若电容键未绑定，尝试绑定（不解绑已在线的设备）
    if [ -d /sys/bus/i2c/devices/0-0020 ] && [ ! -e /sys/bus/i2c/devices/0-0020/driver ]; then
        echo "0-0020" > /sys/bus/i2c/drivers/mbr-touchkey/bind 2>/dev/null && \
            log "  已绑定 0-0020 (mbr-touchkey)" || true
    fi

    # 检查 stmfts 是否健康；仅在 I2C 读取异常时触发内核无解绑热恢复
    if st=$(cat "$STMFTS_NODE/status" 2>/dev/null) && [ -n "$st" ]; then
        log "✓ 内核托管 stmfts 健康 (status=$st, chip_id=$(cat "$STMFTS_NODE/chip_id" 2>/dev/null || echo ?))"
    else
        log "警告: stmfts 状态读取失败，调用内核无解绑 repower 恢复..."
        if echo 1 > "$STMFTS_NODE/repower" 2>/dev/null; then
            log "✓ 内核 repower 恢复成功 (status=$(cat "$STMFTS_NODE/status" 2>/dev/null || echo ?))"
        else
            log "✗ 内核 repower 恢复失败"
        fi
    fi
    exit 0
fi

# ============================================================
# 路径 B：#23 及更早内核回退模式（保留原全量逻辑）
# ============================================================
BUS15=""
for attempt in $(seq 1 30); do
    BUS15=$(find_s2mps15) && break
    sleep 0.4
done

if [ -n "$BUS15" ]; then
    log "S2MPS15 在 i2c-$BUS15 (ID=0x$(i2cget -y -f "$BUS15" 0x66 0x00 2>/dev/null | sed 's/0x//'))"
    i2cset -y -f "$BUS15" 0x66 0x42 0xee && log "  LDO15(tsp_io)=0xee (1.85V on)"
    i2cset -y -f "$BUS15" 0x66 0x48 0xfc && log "  LDO21(vtouch)=0xfc (3.3V on)"
    i2cset -y -f "$BUS15" 0x66 0x4d 0xd4 && log "  LDO26(codec 1.2V)=0xd4"
    i2cset -y -f "$BUS15" 0x66 0x41 0xe8 && log "  reg0x41(codec 1.8V)=0xe8"
else
    log "警告：找不到 S2MPS15（0x66 ID=0x12）"
fi

BUS02=""
for attempt in $(seq 1 20); do
    BUS02=$(find_s2mpb02) && break
    sleep 0.4
done
if [ -n "$BUS02" ]; then
    log "S2MPB02 在 i2c-$BUS02"
    i2cset -y -f "$BUS02" 0x59 0x2e 0xec && log "  LDO17(tsp_avdd)=0xec (3.3V on)"
else
    log "警告：找不到 S2MPB02（0x59）"
fi

if [ -n "$BUS15" ]; then
    log "触摸屏硬件复位（LDO15 断电/上电）..."
    i2cset -y -f "$BUS15" 0x66 0x42 0x3c || true
    sleep 2
    i2cset -y -f "$BUS15" 0x66 0x42 0xee || true
    sleep 2
    log "  LDO15 回读 = $(i2cget -y -f "$BUS15" 0x66 0x42 2>/dev/null)"
fi

sleep 0.3
for node in /sys/bus/i2c/devices/*-0049; do
    [ -r "$node/of_node/compatible" ] || continue
    tr '\0' '\n' < "$node/of_node/compatible" | grep -Fxq 'st,stmfts' || continue
    dev=${node##*/}
    echo "$dev" > /sys/bus/i2c/drivers/stmfts/unbind 2>/dev/null || true
    sleep 0.2
    echo "$dev" > /sys/bus/i2c/drivers/stmfts/bind 2>/dev/null || true
done
for dev in 0-0020; do
    if [ -d /sys/bus/i2c/devices/$dev ]; then
        echo "$dev" > /sys/bus/i2c/drivers/mbr-touchkey/unbind 2>/dev/null || true
        sleep 0.2
        echo "$dev" > /sys/bus/i2c/drivers/mbr-touchkey/bind 2>/dev/null || true
    fi
done

sleep 0.5
INPUTS=$(cat /sys/class/input/input*/name 2>/dev/null | tr '\n' ' ')
log "输入设备: $INPUTS"
case "$INPUTS" in
    *stmfts*) log "✓ 触摸屏已上线" ;;
    *) log "✗ 触摸屏未出现" ;;
esac
exit 0
