#!/bin/bash
# G9209 / SM-G9209 锁屏与登录方式切换工具 (P1-11)
#
# 支持三种模式：
#   direct (别名: autologin)
#       root 开机免密自动登录 + 电源键/Home 键唤醒跳过锁屏直接进桌面（powerkeyd 瞬时亮灭）
#   lock   (别名: unlock, screenlock)
#       root 开机自动登录（保证后台应用/QQ开机即拉起）+ 电源键锁屏，
#       唤醒显示锁屏解锁页，支持 VFS7xxx 指纹 (pam_fprintd) 或密码解锁
#   auth   (别名: login, full-auth)
#       开机进入 GDM 登录界面 + 电源键锁屏，均需指纹 (pam_fprintd) 或密码认证
#
# 用法：
#   g9209-lock-mode status
#   g9209-lock-mode direct
#   g9209-lock-mode lock [--idle-delay SEC]
#   g9209-lock-mode auth [--idle-delay SEC] [--force]

set -euo pipefail

GDM_CONF=/etc/gdm3/daemon.conf
GREETER_CONF=/etc/gdm3/greeter.dconf-defaults
PAM_FP=/etc/pam.d/gdm-fingerprint
PAM_PW=/etc/pam.d/gdm-password
PAM_AUTO=/etc/pam.d/gdm-autologin
DCONF_DIR=/etc/dconf/db/local.d
DCONF_FILE="$DCONF_DIR/05-g9209-lock-mode"
STATE_DIR=/etc/g9209
MODE_FILE="$STATE_DIR/lock-mode"
ROOT_MON=/root/.config/monitors.xml
GDM_MON=/var/lib/gdm3/.config/monitors.xml

export XDG_RUNTIME_DIR=/run/user/0
export DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/0/bus

has_session_bus() {
    [ -S /run/user/0/bus ]
}

get_gdm_autologin() {
    if [ -r "$GDM_CONF" ] && grep -qiE '^[[:space:]]*AutomaticLoginEnable[[:space:]]*=[[:space:]]*true' "$GDM_CONF"; then
        echo "true"
    else
        echo "false"
    fi
}

get_lock_enabled() {
    if has_session_bus; then
        gsettings get org.gnome.desktop.screensaver lock-enabled 2>/dev/null || echo "unknown"
    elif [ -r "$DCONF_FILE" ] && grep -q '^lock-enabled=' "$DCONF_FILE"; then
        grep '^lock-enabled=' "$DCONF_FILE" | tail -n 1 | cut -d= -f2
    else
        echo "unknown"
    fi
}

get_pam_root_allowed() {
    local f=$1
    [ -r "$f" ] || { echo "missing"; return; }
    if grep -qE '^[[:space:]]*auth[[:space:]]+required[[:space:]]+pam_succeed_if\.so[[:space:]]+user[[:space:]]*!=[[:space:]]*root' "$f"; then
        echo "blocked"
    else
        echo "allowed"
    fi
}

get_root_passwd_status() {
    # passwd -S root 第 2 列：P=有密码, NP=空密码, L=锁定
    passwd -S root 2>/dev/null | awk '{print $2}' || echo "?"
}

get_root_fingerprints() {
    if command -v fprintd-list >/dev/null 2>&1; then
        fprintd-list root 2>/dev/null | awk '/^[[:space:]]*-[[:space:]]*#/ {print $3}' | paste -sd',' - || true
    fi
}

allow_root_in_pam() {
    local f=$1
    [ -f "$f" ] || return 0
    cp -n "$f" "${f}.orig" 2>/dev/null || true
    sed -i 's|^\([[:space:]]*auth[[:space:]]\+required[[:space:]]\+pam_succeed_if\.so[[:space:]]\+user[[:space:]]*!=[[:space:]]*root.*\)|# \1|' "$f"
}

sync_gdm_monitors() {
    if [ -f "$ROOT_MON" ]; then
        mkdir -p "$(dirname "$GDM_MON")"
        if ! cmp -s "$ROOT_MON" "$GDM_MON" 2>/dev/null; then
            cp "$ROOT_MON" "$GDM_MON"
            chown Debian-gdm:Debian-gdm "$GDM_MON" 2>/dev/null || true
            chmod 644 "$GDM_MON"
            echo "已同步 monitors.xml（含 DPI-1 2x 缩放）到 GDM"
        fi
    fi
}

ensure_input_uaccess() {
    local rule=/etc/udev/rules.d/99-g9209-input-uaccess.rules
    if [ ! -f "$rule" ]; then
        cat > "$rule" << 'RULE'
SUBSYSTEM=="input", TAG+="uaccess"
RULE
        udevadm control --reload-rules 2>/dev/null || true
        udevadm trigger --subsystem-match=input --action=change 2>/dev/null || true
    fi
    usermod -aG input,video,render Debian-gdm 2>/dev/null || true
}

write_gdm_daemon_conf() {
    local auto_enable=$1
    cp -n "$GDM_CONF" "${GDM_CONF}.orig" 2>/dev/null || true
    cat > "$GDM_CONF" << CONF
[daemon]
AutomaticLoginEnable = ${auto_enable}
AutomaticLogin = root
WaylandEnable = true
CONF
}

configure_gdm_greeter() {
    local disable_list=$1
    [ -f "$GREETER_CONF" ] || return 0
    cp -n "$GREETER_CONF" "${GREETER_CONF}.orig" 2>/dev/null || true
    cat > "$GREETER_CONF" << CONF
# Managed by g9209-lock-mode
[org/gnome/login-screen]
logo='/usr/share/images/vendor-logos/logo-text-version-64.png'
disable-user-list=${disable_list}
enable-fingerprint-authentication=true
enable-smartcard-authentication=false

[org/gnome/settings-daemon/plugins/power]
sleep-inactive-ac-type='nothing'
sleep-inactive-battery-type='nothing'
sleep-inactive-ac-timeout=0
sleep-inactive-battery-timeout=0
CONF
    dconf update 2>/dev/null || true
}

write_dconf_and_gsettings() {
    local lock_en=$1 idle_act=$2 idle_sec=$3
    mkdir -p "$DCONF_DIR"
    cat > "$DCONF_FILE" << DC
# Managed by g9209-lock-mode (overrides 00-g9209-power & 01-g9209-desktop)
[org/gnome/desktop/screensaver]
lock-enabled=${lock_en}
lock-delay=uint32 0
idle-activation-enabled=${idle_act}

[org/gnome/desktop/session]
idle-delay=uint32 ${idle_sec}

[org/gnome/desktop/lockdown]
disable-lock-screen=false
DC
    dconf update 2>/dev/null || true

    if has_session_bus; then
        gsettings set org.gnome.desktop.screensaver lock-enabled "$lock_en" || true
        gsettings set org.gnome.desktop.screensaver lock-delay 0 || true
        gsettings set org.gnome.desktop.screensaver idle-activation-enabled "$idle_act" || true
        gsettings set org.gnome.desktop.lockdown disable-lock-screen false || true
        gsettings set org.gnome.desktop.session idle-delay "$idle_sec" || true
    fi
}

show_status() {
    local auto lock fp_pam pw_pam pws fps mon_dpi saved eff
    auto=$(get_gdm_autologin)
    lock=$(get_lock_enabled)
    fp_pam=$(get_pam_root_allowed "$PAM_FP")
    pw_pam=$(get_pam_root_allowed "$PAM_PW")
    pws=$(get_root_passwd_status)
    fps=$(get_root_fingerprints)
    mon_dpi="no"
    grep -q '<connector>DPI-1</connector>' "$GDM_MON" 2>/dev/null && mon_dpi="yes"
    saved="(未记录)"
    [ -r "$MODE_FILE" ] && saved=$(cat "$MODE_FILE")

    if [ "$auto" = "false" ] && [ "$lock" = "true" ]; then
        eff="auth (开机登录页 + 锁屏指纹/密码认证)"
    elif [ "$auto" = "true" ] && [ "$lock" = "true" ]; then
        eff="lock (开机自动进桌面 + 锁屏指纹/密码解锁)"
    elif [ "$auto" = "true" ] && [ "$lock" = "false" ]; then
        eff="direct (root 免密自动登录 + 电源键跳过锁屏直进桌面)"
    else
        eff="custom (autologin=$auto, lock-enabled=$lock)"
    fi

    echo "=== G9209 锁屏与登录模式状态 ==="
    echo "当前生效模式 : $eff"
    echo "已保存配置   : $saved"
    echo "开机自动登录 : AutomaticLoginEnable=$auto (user=root)"
    echo "电源键锁屏   : org.gnome.desktop.screensaver lock-enabled=$lock"
    echo "PAM root允许 : gdm-password=$pw_pam  gdm-fingerprint=$fp_pam"
    echo "root 密码    : $pws  (P=已设密码, NP=空密码免密, L=锁定)"
    echo "已录指纹     : ${fps:-无}"
    echo "GDM DPI-1缩放: $mon_dpi"
    if [ "$fp_pam" = "blocked" ]; then
        echo "提示: /etc/pam.d/gdm-fingerprint 当前仍禁止 root，切换到 lock/auth 模式会自动修复。"
    fi
    if [ "$pws" = "NP" ]; then
        echo "提示: root 当前为空密码（NP）。如需真正阻止无密码解锁，请执行 'passwd root' 设置密码。"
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
        write_gdm_daemon_conf "true"
        allow_root_in_pam "$PAM_AUTO"
        write_dconf_and_gsettings "false" "false" "0"
        echo "direct" > "$MODE_FILE"
        echo "已切换到 direct 模式：root 免密开机直进桌面，电源键瞬时灭屏/唤醒不弹锁屏。"
        show_status
        ;;
    lock|unlock|screenlock)
        allow_root_in_pam "$PAM_PW"
        allow_root_in_pam "$PAM_FP"
        allow_root_in_pam "$PAM_AUTO"
        ensure_input_uaccess
        sync_gdm_monitors
        write_gdm_daemon_conf "true"
        idle_act="false"
        [ "$IDLE_DELAY" -gt 0 ] && idle_act="true"
        write_dconf_and_gsettings "true" "$idle_act" "$IDLE_DELAY"
        echo "lock" > "$MODE_FILE"
        echo "已切换到 lock 模式：开机自动进桌面，按电源键锁屏，唤醒支持指纹/密码解锁。"
        if [ "$(get_root_passwd_status)" = "NP" ]; then
            echo "注意: 当前 root 仍为空密码（NP），锁屏界面的指纹可用，但直接按回车也可免密解锁；"
            echo "      若需要密码保护，请运行: passwd root"
        fi
        show_status
        ;;
    auth|login|full-auth)
        pws=$(get_root_passwd_status)
        fps=$(get_root_fingerprints)
        if [ "$pws" != "P" ] && [ -z "$fps" ] && [ "$FORCE" -ne 1 ]; then
            echo "安全拦截: root 既未设置密码（当前=$pws）也未录入指纹，禁用自动登录可能导致体验异常。" >&2
            echo "请先运行 'passwd root' 或 'fprintd-enroll root'，或追加 --force 强制切换。" >&2
            exit 1
        fi
        allow_root_in_pam "$PAM_PW"
        allow_root_in_pam "$PAM_FP"
        ensure_input_uaccess
        sync_gdm_monitors
        write_gdm_daemon_conf "false"
        # 若系统无 uid>=1000 普通用户，GDM 用户列表为空，需设 disable-user-list=true 直接显示用户名输入
        non_root=$(awk -F: '$3>=1000 && $3<65534 {c++} END {print c+0}' /etc/passwd)
        if [ "$non_root" -eq 0 ]; then
            configure_gdm_greeter "true"
        else
            configure_gdm_greeter "false"
        fi
        idle_act="false"
        [ "$IDLE_DELAY" -gt 0 ] && idle_act="true"
        write_dconf_and_gsettings "true" "$idle_act" "$IDLE_DELAY"
        echo "auth" > "$MODE_FILE"
        echo "已切换到 auth 模式：锁屏立即生效；开机 GDM 登录页将在下次重启（或重启 gdm）后生效。"
        if [ "$non_root" -eq 0 ]; then
            echo "提示: 本机仅有 root 用户，GDM 已设 disable-user-list=true，开机直接输入 root 即可用指纹/密码登录。"
        fi
        show_status
        ;;
    *)
        echo "用法: $0 {status|direct|lock|auth} [--idle-delay SEC] [--force]" >&2
        exit 2
        ;;
esac
