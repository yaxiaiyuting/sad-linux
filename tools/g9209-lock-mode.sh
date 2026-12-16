#!/bin/bash
# G9209 / SM-G9209 锁屏与登录方式切换工具 v2 (Denial Mobile + greetd 原生适配)
#
# 支持三种模式：
#   direct (别名: autologin)
#       root 开机免密直进 Denial Mobile 桌面 + 灭屏/唤醒跳过锁屏
#   lock   (别名: unlock, screenlock)
#       root 开机自动进桌面（保证后台服务拉起）+ 电源键/超时灭屏立即进入 Denial 原生锁屏，
#       支持 VFS7xxx 指纹 (pam_fprintd) 或密码解锁
#   auth   (别名: login, full-auth)
#       开机经 greetd 启动 `denial-session --start-locked` 直进 Denial 原生锁屏 + 灭屏锁屏，
#       全程使用 Denial 移动端锁屏界面（告别 Debian GDM 登录页），支持指纹或密码认证
#
# 用法：
#   g9209-lock-mode status
#   g9209-lock-mode direct
#   g9209-lock-mode lock [--idle-delay SEC]
#   g9209-lock-mode auth [--idle-delay SEC] [--force]

set -euo pipefail

GREETD_CONF=/etc/greetd/config.toml
DENIAL_SETTINGS=/root/.config/denial/settings.json
STATE_DIR=/etc/g9209
MODE_FILE="$STATE_DIR/lock-mode"

get_root_passwd_status() {
    passwd -S root 2>/dev/null | awk '{print $2}' || echo "?"
}

get_root_fingerprints() {
    if command -v fprintd-list >/dev/null 2>&1; then
        fprintd-list root 2>/dev/null | awk '/^[[:space:]]*-[[:space:]]*#/ {print $3}' | paste -sd',' - || true
    fi
}

get_greetd_start_locked() {
    if [ -r "$GREETD_CONF" ] && grep -q -- '--start-locked' "$GREETD_CONF"; then
        echo "true"
    else
        echo "false"
    fi
}

get_denial_lock_enabled() {
    if [ -r "$DENIAL_SETTINGS" ]; then
        python3 - "$DENIAL_SETTINGS" <<'PY' 2>/dev/null || echo "true"
import json, sys
d = json.load(open(sys.argv[1]))
print("true" if d.get("power", {}).get("idleLockEnabled", True) else "false")
PY
    else
        echo "unknown"
    fi
}

write_greetd_conf() {
    local locked=$1
    local extra=""
    [ "$locked" = "true" ] && extra=" --start-locked"
    mkdir -p "$(dirname "$GREETD_CONF")"
    cat > "$GREETD_CONF" <<CONF
# G9209 (SM-G9209) — greetd direct Denial Mobile launcher (managed by g9209-lock-mode)
[terminal]
vt = 7

[initial_session]
command = "/usr/bin/env XDG_SESSION_TYPE=wayland XDG_SESSION_DESKTOP=denial XDG_CURRENT_DESKTOP=Denial /usr/bin/denial-session${extra}"
user = "root"

[default_session]
command = "/usr/bin/env XDG_SESSION_TYPE=wayland XDG_SESSION_DESKTOP=denial XDG_CURRENT_DESKTOP=Denial /usr/bin/denial-session${extra}"
user = "root"
CONF
}

update_denial_lock_settings() {
    local lock_en=$1 idle_sec=$2
    [ -f "$DENIAL_SETTINGS" ] || return 0
    python3 - "$DENIAL_SETTINGS" "$lock_en" "$idle_sec" <<'PY'
import json, os, sys
p, lock_en, idle_sec = sys.argv[1], sys.argv[2] == "true", int(sys.argv[3])
with open(p, "r") as f:
    d = json.load(f)
d.setdefault("version", 30)
pw = d.setdefault("power", {})
pw["idleLockEnabled"] = lock_en
pw["idleSuspendEnabled"] = False
pw["screenOffLockDelaySeconds"] = 0
if idle_sec >= 30:
    pw["idleDpmsTimeoutSeconds"] = idle_sec
d["revision"] = int(d.get("revision", 1)) + 1
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(d, f, indent=2, sort_keys=True)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, p)
PY
}

show_status() {
    local slock dlock pws fps saved eff
    slock=$(get_greetd_start_locked)
    dlock=$(get_denial_lock_enabled)
    pws=$(get_root_passwd_status)
    fps=$(get_root_fingerprints)
    saved="(未记录)"
    [ -r "$MODE_FILE" ] && saved=$(cat "$MODE_FILE")

    if [ "$slock" = "true" ] && [ "$dlock" = "true" ]; then
        eff="auth (开机直进 Denial 原生指纹/密码锁屏 + 灭屏锁屏)"
    elif [ "$slock" = "false" ] && [ "$dlock" = "true" ]; then
        eff="lock (开机直进桌面 + 电源键/息屏进入 Denial 原生指纹/密码锁屏)"
    elif [ "$slock" = "false" ] && [ "$dlock" = "false" ]; then
        eff="direct (root 免密开机直进桌面 + 灭屏/唤醒跳过锁屏)"
    else
        eff="custom (start_locked=$slock, idleLockEnabled=$dlock)"
    fi

    echo "=== G9209 锁屏与登录模式状态 (Denial Mobile + greetd) ==="
    echo "当前生效模式 : $eff"
    echo "已保存配置   : $saved"
    echo "开机启动锁屏 : greetd --start-locked=$slock"
    echo "灭屏自动锁屏 : Denial power.idleLockEnabled=$dlock"
    echo "root 密码    : $pws  (P=已设密码, NP=空密码免密, L=锁定)"
    echo "已录指纹     : ${fps:-无}"
    if [ "$pws" = "NP" ]; then
        echo "提示: root 当前为空密码（NP），锁屏支持指纹解锁；如需密码保护可执行 'passwd root'。"
    fi
}

cmd="${1:-status}"
shift || true

IDLE_DELAY=0
FORCE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --idle-delay) IDLE_DELAY="${2:-0}"; shift 2 ;;
        --force)      FORCE=1; shift ;;
        *)            echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

mkdir -p "$STATE_DIR"

case "$cmd" in
    status)
        show_status
        ;;
    direct|autologin|nodialog)
        write_greetd_conf "false"
        update_denial_lock_settings "false" "$IDLE_DELAY"
        echo "direct" > "$MODE_FILE"
        echo "已切换到 direct 模式：开机免密直进桌面，电源键瞬时灭屏/唤醒不弹锁屏。"
        show_status
        ;;
    lock|unlock|screenlock)
        write_greetd_conf "false"
        update_denial_lock_settings "true" "$IDLE_DELAY"
        echo "lock" > "$MODE_FILE"
        echo "已切换到 lock 模式：开机自动进桌面，电源键/息屏立即锁定至 Denial 原生锁屏（指纹/密码解锁）。"
        show_status
        ;;
    auth|login|full-auth)
        pws=$(get_root_passwd_status)
        fps=$(get_root_fingerprints)
        if [ "$pws" != "P" ] && [ -z "$fps" ] && [ "$FORCE" -ne 1 ]; then
            echo "安全拦截: root 既未设置密码（当前=$pws）也未录入指纹，启用开机锁屏可能导致无法解锁。" >&2
            echo "请先运行 'passwd root' 或 'fprintd-enroll root'，或追加 --force 强制切换。" >&2
            exit 1
        fi
        write_greetd_conf "true"
        update_denial_lock_settings "true" "$IDLE_DELAY"
        echo "auth" > "$MODE_FILE"
        echo "已切换到 auth 模式：开机直进 Denial 原生锁屏（--start-locked），灭屏同样锁屏。"
        show_status
        ;;
    *)
        echo "用法: $0 {status|direct|lock|auth} [--idle-delay SEC] [--force]" >&2
        exit 2
        ;;
esac
