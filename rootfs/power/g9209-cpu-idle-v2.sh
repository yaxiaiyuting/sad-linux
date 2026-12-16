#!/bin/bash
# G9209 / SM-G9209 (Exynos 7420) 灭屏 CPU/GPU 电源策略 v2.1
#
# 改进点：
#   1. 启动即把所有非 WFI 的 cpuidle 状态 disable（cpuidle 联锁，p300 事故后的硬性要求）
#   2. 动态发现 DRM connector DPMS 节点（兼容 Linux 7.4 card0-DPI-1 / DSI-1 / VGA-1）
#   3. 热插拔自检 + 熔断：CPU_ON 不可用（hotplug.bad）时不再空转，
#      自动降级为「灭屏 DVFS 锁低频」策略：
#        - 灭屏 >5s (Tier-1)：A57 scaling_max_freq 降至最低 OPP，GPU 释放 min_freq 并限最低频
#        - 灭屏 >30s (Tier-2)：A53 scaling_max_freq 降至最低 OPP
#        - 亮屏 / 退出：立刻恢复灭屏前（或 g9209-power-profile 写入）的频点上限
#   4. 若热插拔可用：保留原分档下线（5s 下线大核 / 30s 再收敛小核）+ 绝不写 cpu0
#   5. 退出/trap 兜底恢复所有核心与频率限制
#
# 注意：本板 cpuidle-psci 目前不可用（见 文档/05-专项/cpuidle-p300失败分析-20261023.md）。
#       任何情况下都不要把 state1 的 disable 清掉，除非你正在做受控实验。

set -u

TAG="g9209-cpu-idle"
STATE_DIR=/var/lib/g9209
RUN_DIR=/run/g9209
RESTORE_ENV="$RUN_DIR/dvfs-restore.env"
STATUS_FILE="$RUN_DIR/cpu-idle.state"
HOTPLUG_BAD="$STATE_DIR/hotplug.bad"
HOTPLUG_OK="$STATE_DIR/hotplug.ok"
SELFTEST_FLAG=/etc/g9209/hotplug-selftest     # 存在此文件才做一次性 CPU_ON 自检
GPU_DEVFREQ=/sys/class/devfreq/14ac0000.gpu
GPU_PM_DELAY=/sys/devices/platform/soc@0/14ac0000.gpu/power/autosuspend_delay_ms
SCHEDUTIL_RL=/sys/devices/system/cpu/cpufreq/schedutil/rate_limit_us
THP_SHMEM=/sys/kernel/mm/transparent_hugepage/shmem_enabled
T1_DELAY=5          # 灭屏后多久进入 Tier-1（大核 + GPU 降频/下线）
T2_DELAY=30         # 灭屏后多久进入 Tier-2（小核降频/收敛）
MAX_FAIL=3

log() { echo "$TAG: $*"; }
mkdir -p "$STATE_DIR" "$RUN_DIR" 2>/dev/null

# ---------- 动态发现 DPMS 节点 ----------
find_dpms_file() {
    local d st en fallback="" connected_any=""
    for d in /sys/class/drm/card*-*; do
        [ -r "$d/dpms" ] || continue
        [ -n "$fallback" ] || fallback="$d/dpms"
        st=$(cat "$d/status" 2>/dev/null || echo "")
        if [ "$st" = "connected" ]; then
            [ -n "$connected_any" ] || connected_any="$d/dpms"
            en=$(cat "$d/enabled" 2>/dev/null || echo "")
            if [ "$en" = "enabled" ]; then
                echo "$d/dpms"
                return 0
            fi
        fi
    done
    if [ -n "$connected_any" ]; then
        echo "$connected_any"
        return 0
    fi
    if [ -n "$fallback" ]; then
        echo "$fallback"
        return 0
    fi
    return 1
}

# ---------- cpuidle 联锁 ----------
# p300 教训：state1（POWERDOWN）在 maxcpus=1 / 无 local-timer-stop 时会一去不回。
# 这里在策略启动时无条件把非 WFI 状态关掉；即使 DTS 又打开了 idle-states 也不会误入。
cpuidle_interlock() {
    local s name
    for s in /sys/devices/system/cpu/cpu*/cpuidle/state*; do
        [ -w "$s/disable" ] || continue
        name=$(cat "$s/name" 2>/dev/null || echo "?")
        case "$name" in
            WFI) : ;;
            *)
                if [ "$(cat "$s/disable" 2>/dev/null)" != "1" ]; then
                    echo 1 > "$s/disable" 2>/dev/null && \
                        log "cpuidle 联锁: 已禁用 $s ($name)"
                fi
                ;;
        esac
    done
}

# ---------- 核心与 cpufreq policy 探测 ----------
BIG=""
LITTLE=""
BIG_POLICIES=""
LITTLE_POLICIES=""

detect_cores() {
    BIG=""
    LITTLE=""
    local cpu="" part=""
    while IFS= read -r line; do
        case "$line" in
            processor*) cpu=$(echo "$line" | cut -d: -f2 | tr -d ' ') ;;
            *"CPU part"*)
                part=$(echo "$line" | cut -d: -f2 | tr -d ' ')
                case "$part" in
                    0xd07) BIG="$BIG $cpu" ;;       # Cortex-A57
                    0xd03) LITTLE="$LITTLE $cpu" ;; # Cortex-A53
                esac
                ;;
        esac
    done < /proc/cpuinfo
}

detect_policies() {
    BIG_POLICIES=""
    LITTLE_POLICIES=""
    local p rcpus first
    for p in /sys/devices/system/cpu/cpufreq/policy*; do
        [ -d "$p" ] || continue
        rcpus=$(cat "$p/related_cpus" 2>/dev/null || echo "")
        first=${rcpus%% *}
        case " $BIG " in
            *" $first "*) BIG_POLICIES="$BIG_POLICIES $p" ;;
            *)            LITTLE_POLICIES="$LITTLE_POLICIES $p" ;;
        esac
    done
}

cpu_online() { [ "$(cat "/sys/devices/system/cpu/cpu$1/online" 2>/dev/null)" = "1" ]; }
can_offline() { [ "$1" != "0" ] && [ -w "/sys/devices/system/cpu/cpu$1/online" ]; }

# ---------- 热插拔自检（一次性，可熔断） ----------
hotplug_selftest() {
    [ -f "$HOTPLUG_BAD" ] && { log "热插拔已标记不可用，启用灭屏 DVFS 降频模式"; return 1; }
    [ -f "$HOTPLUG_OK" ] && return 0
    [ -f "$SELFTEST_FLAG" ] || { log "未启用自检（$SELFTEST_FLAG 不存在），假定可用"; return 0; }

    local probe=""
    for c in $LITTLE $BIG; do
        can_offline "$c" && { probe=$c; break; }
    done
    [ -n "$probe" ] || { log "没有可下线的核，自检跳过"; return 0; }

    log "热插拔自检: 尝试下线并上线 cpu$probe（最多等 8s）"
    if timeout 8 sh -c "echo 0 > /sys/devices/system/cpu/cpu$probe/online" 2>/dev/null &&
       timeout 8 sh -c "echo 1 > /sys/devices/system/cpu/cpu$probe/online" 2>/dev/null; then
        : > "$HOTPLUG_OK"
        log "热插拔自检通过"
        return 0
    fi
    : > "$HOTPLUG_BAD"
    log "热插拔自检失败 → 写入 $HOTPLUG_BAD，改用灭屏 DVFS 降频模式"
    return 1
}

# ---------- 热插拔策略 ----------
LITTLE_KEEP=""      # Tier-2 之后仍保留的小核
OFF_T1=""           # Tier-1 下线的核
OFF_T2=""           # Tier-2 额外下线的核
FAIL_COUNT=0

build_policy() {
    LITTLE_KEEP="0"
    local first=""
    for c in $LITTLE; do
        [ "$c" = "0" ] && continue
        first=$c; break
    done
    [ -n "$first" ] && LITTLE_KEEP="$LITTLE_KEEP $first"

    OFF_T1=""
    for c in $BIG; do
        can_offline "$c" && OFF_T1="$OFF_T1 $c"
    done

    OFF_T2=""
    for c in $LITTLE; do
        case " $LITTLE_KEEP " in *" $c "*) continue ;; esac
        can_offline "$c" && OFF_T2="$OFF_T2 $c"
    done
}

offline_list() {
    local changed=0 c
    for c in $1; do
        cpu_online "$c" || continue
        if echo 0 > "/sys/devices/system/cpu/cpu$c/online" 2>/dev/null; then
            changed=1
        else
            FAIL_COUNT=$((FAIL_COUNT + 1))
            log "下线 cpu$c 失败（累计 $FAIL_COUNT）"
            [ "$FAIL_COUNT" -ge "$MAX_FAIL" ] && { log "失败次数过多，停止下线尝试"; return 0; }
        fi
    done
    [ "$changed" = 1 ] && log "当前在线: $(cat /sys/devices/system/cpu/online)"
    return 0
}

online_all() {
    local changed=0 c
    for c in $OFF_T1 $OFF_T2; do
        cpu_online "$c" && continue
        echo 1 > "/sys/devices/system/cpu/cpu$c/online" 2>/dev/null && changed=1
    done
    FAIL_COUNT=0
    [ "$changed" = 1 ] && log "已恢复全部核心: $(cat /sys/devices/system/cpu/online)"
    return 0
}

# ---------- DVFS 灭屏降频策略（hotplug 不可用时 + 同步管理 GPU devfreq） ----------
set_gpu_bounds() {
    local target_min=$1 target_max=$2
    [ -d "$GPU_DEVFREQ" ] || return 0
    local cur_max
    cur_max=$(cat "$GPU_DEVFREQ/max_freq" 2>/dev/null || echo 0)
    if [ "$target_max" -ge "$cur_max" ]; then
        echo "$target_max" > "$GPU_DEVFREQ/max_freq" 2>/dev/null || true
        echo "$target_min" > "$GPU_DEVFREQ/min_freq" 2>/dev/null || true
    else
        echo "$target_min" > "$GPU_DEVFREQ/min_freq" 2>/dev/null || true
        echo "$target_max" > "$GPU_DEVFREQ/max_freq" 2>/dev/null || true
    fi
}

gpu_lowest_freq() {
    [ -r "$GPU_DEVFREQ/available_frequencies" ] || { echo 266000000; return; }
    tr ' ' '\n' < "$GPU_DEVFREQ/available_frequencies" | awk '/^[0-9]+$/' | sort -n | head -n 1
}

gpu_highest_freq() {
    [ -r "$GPU_DEVFREQ/available_frequencies" ] || { echo 700000000; return; }
    tr ' ' '\n' < "$GPU_DEVFREQ/available_frequencies" | awk '/^[0-9]+$/' | sort -n | tail -n 1
}

snapshot_dvfs() {
    local tmp="$RESTORE_ENV.tmp" gmin
    : > "$tmp"
    # 仅记录用户是否显式拉高了 GPU min_freq（如 performance 档位）；
    # CPU scaling_max_freq 与 GPU max_freq 可能含温控瞬态降频值，亮屏一律恢复硬件上限，
    # 避免把瞬态温控限频永久锁死成用户上限！
    if [ -d "$GPU_DEVFREQ" ]; then
        gmin=$(cat "$GPU_DEVFREQ/min_freq" 2>/dev/null || echo "")
        [ -n "$gmin" ] && echo "GPU_MIN=${gmin}" >> "$tmp"
    fi
    mv -f "$tmp" "$RESTORE_ENV"
}

apply_interactive_tuning() {
    # 1. schedutil rate_limit_us: 30000 -> 1000 us（消除 30 ms 调频滞后，匹配 60 Hz 帧周期）
    [ -w "$SCHEDUTIL_RL" ] && echo 1000 > "$SCHEDUTIL_RL" 2>/dev/null || true
    # 2. drm_gem_shmem 2MB THP: 将 Panfrost 15~60MB BO 分配/释放耗时降低 ~3x
    [ -w "$THP_SHMEM" ] && echo within_size > "$THP_SHMEM" 2>/dev/null || true
    # 3. 亮屏期间将 Mali-T760 runtime PM 挂起延时由 50ms 提至 2000ms，消除停顿 >50ms 后的冷唤醒卡顿
    [ -w "$GPU_PM_DELAY" ] && echo 2000 > "$GPU_PM_DELAY" 2>/dev/null || true
    [ -w "$GPU_DEVFREQ/polling_interval" ] && echo 20 > "$GPU_DEVFREQ/polling_interval" 2>/dev/null || true
}

dvfs_cap_policies() {
    local p minf changed=0
    for p in $1; do
        [ -w "$p/scaling_max_freq" ] || continue
        minf=$(cat "$p/cpuinfo_min_freq" 2>/dev/null || echo "")
        [ -n "$minf" ] || continue
        # 先释放 touch-boost 可能拉高的 scaling_min_freq，避免 scaling_max_freq 写入失败
        if [ -w "$p/scaling_min_freq" ] && [ "$(cat "$p/scaling_min_freq" 2>/dev/null)" != "$minf" ]; then
            echo "$minf" > "$p/scaling_min_freq" 2>/dev/null || true
        fi
        if [ "$(cat "$p/scaling_max_freq" 2>/dev/null)" != "$minf" ]; then
            echo "$minf" > "$p/scaling_max_freq" 2>/dev/null && changed=1
        fi
    done
    return 0
}

dvfs_tier1() {
    [ -f "$RESTORE_ENV" ] || snapshot_dvfs
    dvfs_cap_policies "$BIG_POLICIES"
    if [ -d "$GPU_DEVFREQ" ]; then
        local glow
        glow=$(gpu_lowest_freq)
        [ -n "$glow" ] && set_gpu_bounds "$glow" "$glow"
    fi
    # 灭屏后恢复 50ms GPU 快速下电以最大化待机省电
    [ -w "$GPU_PM_DELAY" ] && echo 50 > "$GPU_PM_DELAY" 2>/dev/null || true
    log "灭屏 Tier-1 DVFS: A57 限最低频, GPU 限 $(cat "$GPU_DEVFREQ/max_freq" 2>/dev/null || echo n/a) Hz (autosuspend=50ms)"
}

dvfs_tier2() {
    dvfs_cap_policies "$LITTLE_POLICIES"
    log "灭屏 Tier-2 DVFS: A53 限最低频 ($(for p in $LITTLE_POLICIES; do cat "$p/scaling_max_freq" 2>/dev/null; done | tr '\n' ' '))"
}

dvfs_restore() {
    local p val gmin="" gmax=""
    if [ -r "$RESTORE_ENV" ]; then
        # shellcheck disable=SC1090
        . "$RESTORE_ENV"
    fi
    for p in $BIG_POLICIES $LITTLE_POLICIES; do
        [ -w "$p/scaling_max_freq" ] || continue
        val=$(cat "$p/cpuinfo_max_freq" 2>/dev/null || echo "")
        [ -n "$val" ] && echo "$val" > "$p/scaling_max_freq" 2>/dev/null || true
    done
    if [ -d "$GPU_DEVFREQ" ]; then
        gmax=$(gpu_highest_freq)
        # 若 deniald 正在接管 GPU 交互提频（gpu_floor），保持 min_freq 为最低档让 deniald 自行升降
        if pgrep -x deniald >/dev/null 2>&1; then
            gmin=$(gpu_lowest_freq)
        else
            gmin="${GPU_MIN:-$(gpu_lowest_freq)}"
        fi
        [ -n "$gmin" ] && [ -n "$gmax" ] && set_gpu_bounds "$gmin" "$gmax"
    fi
    apply_interactive_tuning
    rm -f "$RESTORE_ENV"
    log "已恢复亮屏 DVFS: A53=$(for p in $LITTLE_POLICIES; do cat "$p/scaling_max_freq" 2>/dev/null; done) A57=$(for p in $BIG_POLICIES; do cat "$p/scaling_max_freq" 2>/dev/null; done) GPU=$(cat "$GPU_DEVFREQ/min_freq" 2>/dev/null || echo n/a)..$(cat "$GPU_DEVFREQ/max_freq" 2>/dev/null || echo n/a)"
}

write_status() {
    printf 'mode=%s\nstate=%s\ndpms=%s\n' "$MODE" "$STATE" "${DPMS_FILE:-none}" > "$STATUS_FILE" 2>/dev/null || true
}

# ---------- 主流程 ----------
cpuidle_interlock
apply_interactive_tuning
detect_cores
detect_policies
build_policy

MODE="hotplug"
if ! hotplug_selftest; then
    MODE="dvfs"
fi

DPMS_FILE=""
for _ in $(seq 1 60); do
    DPMS_FILE=$(find_dpms_file || true)
    [ -n "$DPMS_FILE" ] && [ -r "$DPMS_FILE" ] && break
    sleep 1
done

if [ -z "$DPMS_FILE" ] || [ ! -r "$DPMS_FILE" ]; then
    log "找不到任何 DRM DPMS 节点 → 仅保持 cpuidle 联锁"
    STATE="nolock"
    write_status
    trap 'exit 0' TERM INT EXIT
    while :; do sleep 3600; done
fi

log "启动。模式=$MODE DPMS=$DPMS_FILE 在线=$(cat /sys/devices/system/cpu/online)"
log "A57=[$BIG ] policies=[$BIG_POLICIES ] | A53=[$LITTLE ] policies=[$LITTLE_POLICIES ]"

cleanup() {
    if [ "$MODE" = "hotplug" ]; then
        online_all
    fi
    if [ "$STATE" != "on" ] || [ -f "$RESTORE_ENV" ]; then
        dvfs_restore
    fi
    log "退出，已恢复所有核心与频点"
    exit 0
}
trap cleanup TERM INT EXIT

STATE=on           # on | t1 | t2
OFF_SINCE=0
write_status

while :; do
    if [ ! -r "$DPMS_FILE" ]; then
        DPMS_FILE=$(find_dpms_file || echo "$DPMS_FILE")
    fi
    CUR=$(cat "$DPMS_FILE" 2>/dev/null || echo "On")
    NOW=$(cut -d. -f1 /proc/uptime)

    if [ "$CUR" = "On" ]; then
        if [ "$STATE" != "on" ]; then
            [ "$MODE" = "hotplug" ] && online_all
            dvfs_restore
            STATE=on
            write_status
        fi
        OFF_SINCE=0
    else
        [ "$OFF_SINCE" = 0 ] && OFF_SINCE=$NOW
        OFF_FOR=$((NOW - OFF_SINCE))

        if [ "$STATE" = "on" ] && [ "$OFF_FOR" -ge "$T1_DELAY" ]; then
            [ -f "$RESTORE_ENV" ] || snapshot_dvfs
            if [ "$MODE" = "hotplug" ]; then
                offline_list "$OFF_T1"
            fi
            dvfs_tier1
            STATE=t1
            write_status
        fi
        if [ "$STATE" = "t1" ] && [ "$OFF_FOR" -ge "$T2_DELAY" ]; then
            if [ "$MODE" = "hotplug" ]; then
                offline_list "$OFF_T2"
            fi
            dvfs_tier2
            STATE=t2
            write_status
        fi
    fi
    if [ "$STATE" = "on" ]; then
        sleep 2
    else
        sleep 0.5
    fi
done
