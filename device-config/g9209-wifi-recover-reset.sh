#!/bin/sh
# 监听内核日志：linkdown 控制器恢复成功后，自动触发 brcmfmac 固件重载。
# 配合 g9209-wifi-recover-reset.service 常驻运行（root）。
# 用 dmesg -W（只跟随新消息）：-w 会把整个旧缓冲区重放一遍，服务重启时
# 会被旧 "controller re-initialised" 触发一次多余的 reset。
set -u
LOG=/var/log/g9209-wifi-recover-reset.log
COOLDOWN=10
last=0

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

find_reset() {
    for f in /sys/kernel/debug/ieee80211/phy*/reset; do
        [ -e "$f" ] && { echo "$f"; return 0; }
    done
    return 1
}

dmesg -W | while IFS= read -r line; do
    case "$line" in
        *"Wi-Fi recover: controller re-initialised"*)
            now=$(date +%s)
            if [ $((now - last)) -lt "$COOLDOWN" ]; then
                log "cooldown: skip"
                continue
            fi
            last=$now
            sleep 2
            f=$(find_reset) || { log "reset node not found"; continue; }
            if echo 1 > "$f" 2>/dev/null; then
                log "brcmfmac reset triggered via $f"
            else
                log "write $f failed"
            fi
            ;;
    esac
done
