#!/bin/bash
# G9209 PCIe0（WiFi）失联瞬间抓现场
#
# 背景
# ----
# WiFi 的死法是"静默断链"：PCIe0 的 DBI/config 寄存器域整体读回 0xffffffff，
# 端点与根端口同时失联，modem（PCIe1，同驱动同代码路径）正常。
# 失联时 brcmfmac 的 MSI 计数停止增长。ELBI 的断链指示可能已锁存，
# 正常建链也可能留下 IRQ_LEVEL[4]，需结合配置空间和 IRQ_SPECIAL 区分。
#
# 已排除：内核/DTB 变化（同 sha256）、后摄 probe、S2MPB02 BUCK2（它是
#         VDDD_CORE_0.8V_COMP，后摄 companion ISP 供电）。
#
# 每 0.25 秒检查 PCIe 配置 ID、中断和载波。iw 与 NM 在旁路线程低频更新。
# 任一 ID 变成 0xffffffff 时留存供电与时钟快照。载波丢失单独记录。
#
# 用法
# ----
#   g9209-pcie-watch.sh start [采样间隔毫秒=250] [最多跑多少秒=43200]
#   g9209-pcie-watch.sh status
#   g9209-pcie-watch.sh stop
#   g9209-pcie-watch.sh report
#
# 建议开机自启（用 systemd-run 或装成 service），这样早期故障也能抓。
set -u
umask 077

DIR=/var/log/g9209-pcie-watch
PIDF=$DIR/watch.pid
LIVE=$DIR/live.log
EVT=$DIR/event-$(date +%Y%m%d-%H%M%S).log
IF=wlp1s0
EP=0000:01:00.0
RP=0000:00:00.0
SAMPLER=$(dirname "$(realpath "$0")")/g9209-pcie-samples.py

mkdir -p "$DIR"

watch_pid() {
    local pid arg
    [ -r "$PIDF" ] || return 1
    read -r pid < "$PIDF" || return 1
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
    [ -r "/proc/$pid/cmdline" ] || return 1
    while IFS= read -r -d '' arg; do
        if [ "${arg##*/}" = g9209-pcie-watch.sh ]; then
            printf '%s\n' "$pid"
            return 0
        fi
    done < "/proc/$pid/cmdline"
    return 1
}

sample_once() {
    local ts ep rp irq58 to sig nm carrier
    ts=$(date '+%F %T.%3N')
    rp=$(setpci -s "$RP" 00.l 2>/dev/null || echo ERR)
    [[ "$rp" =~ ^[0-9a-f]{8}$ ]] || rp=ERR
    ep=SKIP
    if [ "$rp" = a574144d ]; then
        ep=$(setpci -s "$EP" 00.l 2>/dev/null || echo ERR)
        [[ "$ep" =~ ^[0-9a-f]{8}$ ]] || ep=ERR
    fi
    irq58=$(awk '/DW-PCI-MSI-0000:01:00.0/ {s=0; for(i=2;i<=9;i++) s+=$i; print s; exit}' /proc/interrupts 2>/dev/null)
    to=$(dmesg 2>/dev/null | grep -c 'msgbuf_query_dcmd: Timeout')
    carrier=$(cat "/sys/class/net/$IF/carrier" 2>/dev/null || echo na)
    sig=na
    if [ "$ep" = 43e914e4 ] && [ "$carrier" = 1 ]; then
        sig=$(iw dev "$IF" link 2>/dev/null | awk '/signal:/{print $2}')
    fi
    nm=$(nmcli -t -f GENERAL.STATE dev show "$IF" 2>/dev/null | cut -d: -f2 | cut -d' ' -f1)
    echo "S $ts ep=$ep rp=$rp irq58=${irq58:-0} to=${to:-0} sig=${sig:-na} nm=${nm:-?} carrier=$carrier source=shell"
}

sample_regs() {
    local ts
    ts=$(date '+%F %T.%3N')
    echo "R $ts --- regulator states ---"
    for d in /sys/class/regulator/regulator.*/; do
        local n s
        n=$(cat "$d/name" 2>/dev/null)
        s=$(cat "$d/state" 2>/dev/null)
        [ -n "$n" ] && echo "R $ts $n=$s"
    done
    echo "R $ts --- FSYS1 clocks ---"
    grep -E "sclk_phy_fsys1|aclk_fsys1_200|oscclk_phy_clkout" /sys/kernel/debug/clk/clk_summary 2>/dev/null \
        | awk -v ts="$ts" '{printf "R %s clk %s en=%s\n", ts, $1, $2}'
    # current_link_speed and current_link_width both read PCI_EXP_LNKSTA.
    # Even a valid root ID may predate a failed endpoint read in this sample.
    echo "R $ts PCI IDs rp=$1 ep=$2, downstream status reads skipped"
}

begin_log() {
    local boot prior
    read -r boot < /proc/sys/kernel/random/boot_id || return 1
    if [[ -L "$LIVE" || ( -e "$LIVE" && ! -f "$LIVE" ) ]]; then
        echo "采样日志路径异常，已保留现场" >&2
        return 1
    fi
    if [[ -s "$LIVE" ]]; then
        # The final samples before a hard hang can be the only evidence.
        # Rotate under watch.lock and never overwrite an earlier recording.
        prior="$DIR/previous-$(date -u +%Y%m%dT%H%M%SZ)-$BASHPID.log"
        mv -n -- "$LIVE" "$prior" && [[ ! -e "$LIVE" ]] || return 1
        echo "上一轮采样: $prior"
    fi
    echo "# watch start $(date '+%F %T') interval=${1}ms boot=$boot" > "$LIVE"
}

do_start() {
    local ival=${1:-250} dur=${2:-43200}
    local pid
    if ! [[ "$ival" =~ ^[1-9][0-9]{2,4}$ && "$dur" =~ ^[1-9][0-9]{0,4}$ ]] ||
        (( ival > 10000 || dur > 86400 )); then
        echo '间隔须为 100..10000 ms，时长须为 1..86400 s' >&2
        return 1
    fi
    if pid=$(watch_pid); then
        echo "已在运行 PID $pid"
        return
    fi
    # 采样间隔换算成秒的小数
    local sleep_s
    sleep_s=$(awk -v ms="$ival" 'BEGIN{printf "%.3f", ms/1000}')
    (
        exec 9>"$DIR/watch.lock"
        flock -n 9 || exit 1
        echo "$BASHPID" > "$PIDF"
        local sampler_pid=''
        trap 'if [ -n "$sampler_pid" ]; then kill "$sampler_pid" 2>/dev/null || :; wait "$sampler_pid" 2>/dev/null || :; fi; rm -f "$PIDF"' EXIT
        trap 'exit 0' TERM INT
        local prev_ep=unknown prev_rp=unknown prev_ok=1 start=$SECONDS
        local fast=0 link=na carrier link_start=-1
        begin_log "$ival" || exit 1
        if [ -f "$SAMPLER" ] && command -v python3 >/dev/null; then
            # Keep the PID, lock and incident handling in this process.
            exec 8< <(exec 9>&-; exec python3 -IB "$SAMPLER" "$ival" "$dur")
            sampler_pid=$!
            fast=1
        fi
        while :; do
            local l
            if [ "$fast" = 1 ] && ! IFS= read -r -u 8 l; then
                exec 8<&-
                wait "$sampler_pid" 2>/dev/null || :
                sampler_pid=''
                fast=0
                if (( SECONDS - start < dur )); then
                    echo "# helper stopped, using shell samples" >> "$LIVE"
                fi
            fi
            if [ "$fast" = 0 ]; then
                (( SECONDS - start >= dur )) && { echo "# timeout" >> "$LIVE"; break; }
                l=$(sample_once)
            fi
            echo "$l" >> "$LIVE"
            local ep rp
            ep=${l#* ep=}
            ep=${ep%% *}
            rp=${l#* rp=}
            rp=${rp%% *}

            if [ "$prev_ok" = 1 ] && { [ "$ep" = ffffffff ] || [ "$rp" = ffffffff ]; }; then
                {
                    echo "===== ★ PCIe0 失联检测到 $(date '+%F %T.%3N') ====="
                    echo "    上一组可读 ID ep=$prev_ep rp=$prev_rp  本帧 ep=$ep rp=$rp"
                    echo "    --- 最近 40 帧采样 ---"
                    tail -40 "$LIVE" | sed 's/^/    /'
                    echo "    --- 失联时全量寄存器/时钟快照 ---"
                    sample_regs "$rp" "$ep" | sed 's/^/    /'
                    echo "    --- dmesg 最后 60 行 ---"
                    dmesg | tail -60 | sed 's/^/    /'
                    echo "    --- 当前在跑的进程（看谁在调 regulator/clk）---"
                    ps -eo pid,stat,etime,comm --sort=-start_time 2>/dev/null | head -20 | sed 's/^/    /'
                    echo "    --- 中断计数 ---"
                    grep -E "DW-PCI-MSI-0000|exynos7420-pcie" /proc/interrupts | sed 's/^/    /'
                    echo "===== 抓现场结束 ====="
                } >> "$EVT" 2>&1
                prev_ok=0
            fi
            if [ "$ep" = 43e914e4 ] && [ "$rp" = a574144d ]; then
                if [ "$prev_ok" = 0 ]; then
                    echo "# ID 恢复 ep=$ep rp=$rp $(date '+%F %T')" >> "$EVT"
                fi
                prev_ok=1
                prev_ep=$ep
                prev_rp=$rp
            fi
            if [[ "$l" =~ " carrier="([01])" " ]]; then
                carrier=${BASH_REMATCH[1]}
                if [ "$link" = 1 ] && [ "$carrier" = 0 ]; then
                    link_start=$SECONDS
                    echo "# carrier-down $l" >> "$LIVE"
                elif [ "$link" = 0 ] && [ "$carrier" = 1 ] && (( link_start >= start )); then
                    echo "# carrier-up elapsed=$((SECONDS - link_start))s $l" >> "$LIVE"
                fi
                link=$carrier
            fi
            if [ "$fast" = 0 ]; then
                sleep "$sleep_s"
            fi
        done
    ) &
    sleep 1
    if ! pid=$(watch_pid); then
        echo "Wi-Fi 观察进程启动失败" >&2
        return 1
    fi
    echo "已启动 PID $pid"
    echo "  实时日志: $LIVE"
    echo "  现场记录: $EVT"
}

latest_event() {
    local f latest=''
    for f in "$DIR"/event-*.log; do
        if [[ -f "$f" && ! -L "$f" && "$f" -nt "$latest" ]]; then
            latest=$f
        fi
    done
    printf '%s\n' "$latest"
}

do_status() {
    local pid
    if pid=$(watch_pid); then
        echo "运行中 PID $pid"
        echo "  采样帧数: $(grep -c '^S ' "$LIVE" 2>/dev/null)"
        echo "  最近 3 帧:"; tail -3 "$LIVE" 2>/dev/null | sed 's/^/    /'
        echo "  现场文件: $(latest_event)"
    else
        echo "未运行"
    fi
}

do_stop() {
    local pid
    if pid=$(watch_pid); then
        kill "$pid" && echo "已请求停止 PID $pid"
    else
        echo "未运行"
    fi
}

do_report() {
    local f
    f=$(latest_event)
    if [ -n "$f" ]; then
        echo "=== 最近一次失联现场: $f ==="
        cat "$f"
    else
        echo "还没有抓到失联事件"
        echo "  实时采样: $(wc -l < "$LIVE" 2>/dev/null) 帧"
        tail -5 "$LIVE" 2>/dev/null
    fi
}

case "${1:-status}" in
    start)   do_start "${2:-250}" "${3:-43200}" ;;
    status)  do_status ;;
    stop)    do_stop ;;
    report)  do_report ;;
    *) echo "用法: $0 {start [间隔ms] [时长s]|status|stop|report}"; exit 1 ;;
esac
