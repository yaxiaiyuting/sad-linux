#!/bin/bash
# 主机侧：轮询手机上的 WiFi 哨兵，一旦抓到现场就拉回来
#
# 用法：
#   g9209-wifi-sentry-poll.sh            检查一次，没抓到就静默退出 0
#   g9209-wifi-sentry-poll.sh --fetch    抓到的话拉全量现场
#   g9209-wifi-sentry-poll.sh --status   看哨兵状态
#
# 退出码：
#   0 = 健康（未触发）
#   10 = 已触发，现场已存在（未拉取）
#   20 = 已触发并已拉取
set -u

HOSTS="192.168.42.2 192.168.5.34"
LOCAL=${SENTRY_LOCAL:-/home/duanjb666/g9209-wifi-incidents}
REMOTE=/var/lib/wifi-sentry
SSHOPT="-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=6 -o BatchMode=yes"

pick_host() {
    for h in $HOSTS; do
        if timeout 10 ssh $SSHOPT root@"$h" true 2>/dev/null; then echo "$h"; return 0; fi
    done
    return 1
}

H=$(pick_host) || { echo "手机不可达（$HOSTS）" >&2; exit 3; }

case "${1:-check}" in
    --status)
        echo "手机: $H"
        timeout 30 ssh $SSHOPT root@"$H" '
            echo "内核: $(uname -r) $(uname -v | cut -d" " -f1-5)"
            echo "uptime: $(uptime -p)"
            echo "哨兵: $(systemctl is-active g9209-wifi-sentry 2>/dev/null)"
            echo "TRIGGER: $([ -f /var/lib/wifi-sentry/TRIGGER ] && echo "存在 $(cat /var/lib/wifi-sentry/TRIGGER.meta 2>/dev/null | tr -d "\n")" || echo 无)"
            echo "采样帧: $(wc -l < /var/lib/wifi-sentry/samples2.log 2>/dev/null || wc -l < /var/lib/wifi-sentry/samples.log 2>/dev/null || echo 0)"
            echo "现场目录: $(ls -d /var/lib/wifi-sentry/incident-* 2>/dev/null | wc -l) 个"
            echo
            echo "当前健康:"
            echo "  端点=$(setpci -s 0000:01:00.0 00.l 2>/dev/null) 根口=$(setpci -s 0000:00:00.0 00.l 2>/dev/null)"
            echo "  IRQ58=$(awk "/DW-PCI-MSI-0000:01:00.0/{s=0;for(i=2;i<=9;i++)s+=\$i;print s}" /proc/interrupts)"
            echo "  msgbuf 超时=$(dmesg | grep -c "msgbuf_query_dcmd: Timeout")"
        ' 2>&1
        exit 0
        ;;

    --fetch|check)
        T=$(timeout 20 ssh $SSHOPT root@"$H" '[ -f /var/lib/wifi-sentry/TRIGGER ] && echo YES || echo NO' 2>/dev/null)
        if [ "$T" != "YES" ]; then
            [ "${1:-}" = "--fetch" ] && echo "尚未触发"
            exit 0
        fi

        mkdir -p "$LOCAL"
        echo "★ 检测到 WiFi 失联现场"
        timeout 30 ssh $SSHOPT root@"$H" 'cat /var/lib/wifi-sentry/TRIGGER.meta 2>/dev/null' 2>/dev/null | sed 's/^/  /'

        if [ "${1:-}" = "--fetch" ]; then
            D=$(timeout 20 ssh $SSHOPT root@"$H" 'cat /var/lib/wifi-sentry/LAST_INCIDENT 2>/dev/null' 2>/dev/null)
            if [ -n "$D" ]; then
                NAME=$(basename "$D")
                DEST="$LOCAL/$NAME"
                mkdir -p "$DEST"
                timeout 300 ssh $SSHOPT root@"$H" "cd '$D' && tar czf - ." 2>/dev/null | tar xzf - -C "$DEST" 2>/dev/null
                echo "  已拉取到 $DEST ($(du -sh "$DEST" 2>/dev/null | cut -f1), $(find "$DEST" -type f | wc -l) 个文件)"
                # 拉完在手机上打标记，避免重复拉
                timeout 20 ssh $SSHOPT root@"$H" "touch '$D/.fetched'" 2>/dev/null
                exit 20
            fi
        fi
        exit 10
        ;;

    *)
        echo "用法: $0 [check|--fetch|--status]" >&2; exit 2 ;;
esac
