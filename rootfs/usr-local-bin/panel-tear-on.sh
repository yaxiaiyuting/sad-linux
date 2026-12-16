#!/bin/sh
# G9209: 开机兜底向面板发 SET_TEAR_ON (0x35 0x00)，让 i80 命令模式面板在帧边界锁存 GRAM。
# 说明：
#   1. 新版 exynosdrm.ko 已在 decon_atomic_enable() 内自动下发 0x35 0x00，
#      并在 dsh_dcs_send_set() 内加了 dsim_lock 与 suspended/panel_off 保护；
#   2. 本脚本作为双保险：仅在 DPMS=On 时补发一次，若已息屏（DPMS!=On）则安全跳过，
#      绝不在 DECON 挂起状态下触碰 DSIM 寄存器。
P=/sys/module/exynosdrm/parameters/dcs_send
i=0
while [ $i -lt 60 ]; do
    [ -e "$P" ] && break
    i=$((i + 1))
    sleep 0.5
done
if [ ! -e "$P" ]; then
    echo "panel-tear-on: dcs_send 参数未出现（exynosdrm 未加载）" >&2
    exit 1
fi

dpms="unknown"
for conn in card0-DSI-1 card0-DPI-1; do
    f="/sys/class/drm/$conn/dpms"
    if [ -r "$f" ]; then
        dpms="$(cat "$f" 2>/dev/null || echo unknown)"
        break
    fi
done

if [ "$dpms" != "On" ]; then
    logger -t panel-tear-on "skipped 0x35 0x00 (dpms=$dpms; decon_atomic_enable will send on wake)"
    exit 0
fi

if echo "35,00" > "$P" 2>/dev/null; then
    logger -t panel-tear-on "sent 0x35 0x00 (waited ${i}x0.5s, dpms=$dpms)"
else
    logger -t panel-tear-on "dcs_send returned busy/err (dpms=$dpms; deferred to decon_atomic_enable)"
fi
exit 0
