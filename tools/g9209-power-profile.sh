#!/bin/bash
# G9209 / SM-G9209 (Exynos 7420) 电源与性能档位管理
#
# 用法：
#   g9209-power-profile status
#   g9209-power-profile balanced       # 均衡模式（日常推荐，配合 #24 devfreq 调优可动态 266..700 MHz）
#   g9209-power-profile performance    # 性能模式（CPU 全频 + GPU 锁 700 MHz，等同 gpu-freq-max）
#   g9209-power-profile sdp-charge     # 弱 USB (500mA SDP) 补电/低温模式（限制大核与 GPU 并适度降背光）
#
# 可选参数：
#   --keep-backlight                   # sdp-charge 时不调整当前背光

set -euo pipefail

FG=/sys/class/power_supply/max77843-fuelgauge
CHG=/sys/class/power_supply/max77843-charger
GPU=/sys/class/devfreq/14ac0000.gpu
BL=/sys/class/backlight/s6e3hf2
RUN_DIR=/run/g9209
RESTORE_ENV="$RUN_DIR/dvfs-restore.env"
PROFILE_FILE="$RUN_DIR/power-profile"

mkdir -p "$RUN_DIR" 2>/dev/null || true

find_dpms_file() {
    local d st
    for d in /sys/class/drm/card*-*; do
        [ -r "$d/dpms" ] || continue
        st=$(cat "$d/status" 2>/dev/null || echo "")
        [ "$st" = "connected" ] && { echo "$d/dpms"; return 0; }
    done
    for d in /sys/class/drm/card*-*; do
        [ -r "$d/dpms" ] && { echo "$d/dpms"; return 0; }
    done
    echo ""
}

detect_policies() {
    BIG_POL=""
    LITTLE_POL=""
    local p rcpus first part
    for p in /sys/devices/system/cpu/cpufreq/policy*; do
        [ -d "$p" ] || continue
        rcpus=$(cat "$p/related_cpus" 2>/dev/null || echo "")
        first=${rcpus%% *}
        part=$(awk -v c="$first" '
            /^processor/ { cur=$3 }
            /CPU part/ && cur==c { print $4; exit }
        ' /proc/cpuinfo)
        if [ "$part" = "0xd07" ]; then
            BIG_POL="$p"
        else
            LITTLE_POL="$p"
        fi
    done
}

set_gpu_bounds() {
    local gmin=$1 gmax=$2
    [ -d "$GPU" ] || return 0
    local cur_max
    cur_max=$(cat "$GPU/max_freq" 2>/dev/null || echo 0)
    if [ "$gmax" -ge "$cur_max" ]; then
        echo "$gmax" > "$GPU/max_freq"
        echo "$gmin" > "$GPU/min_freq"
    else
        echo "$gmin" > "$GPU/min_freq"
        echo "$gmax" > "$GPU/max_freq"
    fi
}

apply_target() {
    local little_max=$1 big_max=$2 gpu_min=$3 gpu_max=$4 name=$5
    local dpms dpms_val="On"
    dpms=$(find_dpms_file)
    [ -n "$dpms" ] && dpms_val=$(cat "$dpms" 2>/dev/null || echo "On")

    echo "$name" > "$PROFILE_FILE"

    # 若当前处于灭屏 DVFS 降频态，写入 restore 文件，亮屏时自动应用新档位，不打断灭屏省电
    if [ "$dpms_val" != "On" ] && [ -f "$RESTORE_ENV" ]; then
        {
            [ -n "$LITTLE_POL" ] && echo "CPU_MAX_$(basename "$LITTLE_POL")=$little_max"
            [ -n "$BIG_POL" ] && echo "CPU_MAX_$(basename "$BIG_POL")=$big_max"
            echo "GPU_MIN=$gpu_min"
            echo "GPU_MAX=$gpu_max"
        } > "$RESTORE_ENV.tmp"
        mv -f "$RESTORE_ENV.tmp" "$RESTORE_ENV"
        echo "已设置档位: $name（当前灭屏省电中，亮屏时自动生效）"
        return 0
    fi

    [ -n "$LITTLE_POL" ] && [ -w "$LITTLE_POL/scaling_max_freq" ] && echo "$little_max" > "$LITTLE_POL/scaling_max_freq"
    [ -n "$BIG_POL" ] && [ -w "$BIG_POL/scaling_max_freq" ] && echo "$big_max" > "$BIG_POL/scaling_max_freq"
    set_gpu_bounds "$gpu_min" "$gpu_max"
    echo "已应用档位: $name"
}

show_status() {
    detect_policies
    local dpms dpms_val="n/a" prof="custom"
    dpms=$(find_dpms_file)
    [ -n "$dpms" ] && dpms_val=$(cat "$dpms" 2>/dev/null || echo "n/a")
    [ -r "$PROFILE_FILE" ] && prof=$(cat "$PROFILE_FILE")

    echo "=== G9209 电源与性能状态 (profile=$prof) ==="
    if [ -d "$FG" ]; then
        local cap st uv cn ca bt
        cap=$(cat "$FG/capacity" 2>/dev/null || echo "?")
        st=$(cat "$FG/status" 2>/dev/null || echo "?")
        uv=$(( $(cat "$FG/voltage_now" 2>/dev/null || echo 0) / 1000 ))
        cn=$(( $(cat "$FG/current_now" 2>/dev/null || echo 0) / 1000 ))
        ca=$(( $(cat "$FG/current_avg" 2>/dev/null || echo 0) / 1000 ))
        bt=$(awk -v t="$(cat "$FG/temp" 2>/dev/null || echo 0)" 'BEGIN { printf "%.1f", t/10 }')
        echo "电池: ${cap}% (${st})  电压=${uv}mV  实时电流=${cn}mA  均值电流=${ca}mA  电池温度=${bt}°C"
    fi
    if [ -d "$CHG" ]; then
        echo "充电器: status=$(cat "$CHG/status" 2>/dev/null || echo ?)  online=$(cat "$CHG/online" 2>/dev/null || echo ?)  type=$(cat "$CHG/charge_type" 2>/dev/null || echo ?)"
    fi
    for tz in /sys/class/thermal/thermal_zone*; do
        [ -r "$tz/temp" ] || continue
        local tname tval
        tname=$(cat "$tz/type" 2>/dev/null || basename "$tz")
        tval=$(awk -v t="$(cat "$tz/temp" 2>/dev/null || echo 0)" 'BEGIN { printf "%.1f", t/1000 }')
        echo "温区 $(basename "$tz") ($tname): ${tval}°C"
    done
    echo "显示: DPMS=${dpms_val} (${dpms:-none})  背光=$(cat "$BL/brightness" 2>/dev/null || echo n/a)/$(cat "$BL/max_brightness" 2>/dev/null || echo n/a)"
    for p in $LITTLE_POL $BIG_POL; do
        [ -n "$p" ] || continue
        local tag="A53"
        [ "$p" = "$BIG_POL" ] && tag="A57"
        echo "CPU $tag ($(basename "$p"), cpus=$(cat "$p/related_cpus")): cur=$(cat "$p/scaling_cur_freq")  limit=$(cat "$p/scaling_min_freq")..$(cat "$p/scaling_max_freq")  hw=$(cat "$p/cpuinfo_min_freq")..$(cat "$p/cpuinfo_max_freq")  gov=$(cat "$p/scaling_governor")"
    done
    if [ -d "$GPU" ]; then
        echo "GPU ($(basename "$GPU")): cur=$(cat "$GPU/cur_freq")  limit=$(cat "$GPU/min_freq")..$(cat "$GPU/max_freq")  gov=$(cat "$GPU/governor")  poll=$(cat "$GPU/polling_interval")ms"
    fi
    if [ -r "$RUN_DIR/cpu-idle.state" ]; then
        echo "cpu-idle-v2: $(tr '\n' ' ' < "$RUN_DIR/cpu-idle.state")"
    fi
}

cmd="${1:-status}"
shift || true
KEEP_BL=0
for arg in "$@"; do
    case "$arg" in
        --keep-backlight) KEEP_BL=1 ;;
    esac
done

detect_policies

case "$cmd" in
    status)
        show_status
        ;;
    balanced)
        lmax=$(cat "$LITTLE_POL/cpuinfo_max_freq")
        bmax=$(cat "$BIG_POL/cpuinfo_max_freq")
        lmin=$(cat "$LITTLE_POL/cpuinfo_min_freq" 2>/dev/null || echo 1000000)
        # #24+ 内核已调优 Panfrost simple_ondemand 阈值（#24: 20/5@25ms；#25: 25/17@50ms 消乒乓），
        # 并新增 A53 600MHz OPP，可直接用 266MHz 起步；#23 旧内核用 420MHz 起步保流畅。
        if [ "$lmin" -le 600000 ]; then
            gmin=266000000
        else
            gmin=420000000
        fi
        apply_target "$lmax" "$bmax" "$gmin" 700000000 "balanced"
        show_status
        ;;
    performance|perf)
        lmax=$(cat "$LITTLE_POL/cpuinfo_max_freq")
        bmax=$(cat "$BIG_POL/cpuinfo_max_freq")
        apply_target "$lmax" "$bmax" 700000000 700000000 "performance"
        show_status
        ;;
    sdp-charge|powersave|low)
        lmin=$(cat "$LITTLE_POL/cpuinfo_min_freq")
        bmin=$(cat "$BIG_POL/cpuinfo_min_freq")
        # 小核尽量限制在 1000 MHz 以内（#24 上允许 600..1000MHz 弹性，不至于卡顿）
        lcap=1000000
        [ "$lmin" -gt "$lcap" ] && lcap="$lmin"
        apply_target "$lcap" "$bmin" 266000000 420000000 "sdp-charge"
        if [ "$KEEP_BL" -eq 0 ] && [ -w "$BL/brightness" ]; then
            cur_bl=$(cat "$BL/brightness" 2>/dev/null || echo 0)
            if [ "$cur_bl" -gt 48 ]; then
                echo 48 > "$BL/brightness" || true
                echo "背光已降至 48/255（可用 --keep-backlight 跳过）"
            fi
        fi
        show_status
        ;;
    *)
        echo "用法: $0 {status|balanced|performance|sdp-charge} [--keep-backlight]" >&2
        exit 2
        ;;
esac
