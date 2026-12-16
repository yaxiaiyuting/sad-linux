#!/usr/bin/env bash
# G9209 桌面环境一键切换工具（Denial Mobile / Denial Desktop / GNOME）
set -euo pipefail

SESSION_CONF="/etc/denial/session.conf"
OUTPUTS_CONF="/etc/denial/outputs.conf"
ACCOUNTS_FILE="/var/lib/AccountsService/users/root"

detect_connector() {
  local c name
  for c in /sys/class/drm/card*-*; do
    [[ -r "$c/status" ]] || continue
    if [[ "$(cat "$c/status" 2>/dev/null)" == "connected" ]]; then
      name="${c##*/card*-}"
      name="${c##*/}"
      printf '%s\n' "${name#card*-}"
      return 0
    fi
  done
  printf 'DPI-1\n'
}

usage() {
  cat <<'EOF'
Usage: g9209-desktop <command> [options]

Commands:
  status                       查看当前桌面会话、合成器、Denial 配置与缩放
  denial-mobile [--no-restart] 切换到 Denial Mobile 触控外壳（强烈推荐手机模式）
  denial-desktop [--no-restart] 切换到 Denial Desktop 桌面外壳
  gnome [--no-restart]         一键切回原版 GNOME 48 Wayland 桌面
  scale <num> [--no-restart]   调整 Denial 的 DPI-1 缩放倍数（如 2.5 / 3.0 / 3.5）
  app-scale <num>              热调整 Denial 的 apps.scale（推荐 1.0，避免与 3.0x 叠乘到 4.5x 裁切应用）
  effect <glass|blur|fast>     热切换 Denial 视觉特效（blur 推荐均衡 / fast 最流畅 / glass 全折射）
EOF
}

set_gdm_session() {
  local sess="$1"
  if command -v gdbus >/dev/null 2>&1; then
    gdbus call --system \
      -d org.freedesktop.Accounts \
      -o /org/freedesktop/Accounts/User0 \
      -m org.freedesktop.Accounts.User.SetSession "$sess" >/dev/null 2>&1 || true
  fi
  if [[ -f "$ACCOUNTS_FILE" ]]; then
    if grep -q '^Session=' "$ACCOUNTS_FILE"; then
      sed -i "s|^Session=.*|Session=$sess|" "$ACCOUNTS_FILE"
    else
      printf 'Session=%s\n' "$sess" >> "$ACCOUNTS_FILE"
    fi
  fi
}

set_denial_profile() {
  local prof="$1"
  [[ -f "$SESSION_CONF" ]] || { echo "Error: $SESSION_CONF not found (is denial installed?)" >&2; exit 1; }
  if grep -q '^DENIAL_SHELL_PROFILE=' "$SESSION_CONF"; then
    sed -i "s|^DENIAL_SHELL_PROFILE=.*|DENIAL_SHELL_PROFILE=$prof|" "$SESSION_CONF"
  else
    printf '\nDENIAL_SHELL_PROFILE=%s\n' "$prof" >> "$SESSION_CONF"
  fi
}

restart_dm() {
  if systemctl is-enabled greetd.service >/dev/null 2>&1 || systemctl is-active greetd.service >/dev/null 2>&1; then
    systemctl restart greetd.service
  else
    systemctl restart gdm
  fi
}

detect_dm() {
  if systemctl is-active greetd.service >/dev/null 2>&1; then
    echo "greetd"
  elif systemctl is-active gdm.service >/dev/null 2>&1; then
    echo "gdm"
  else
    echo "none"
  fi
}

show_status() {
  local dm
  dm="$(detect_dm)"
  local gdm_sess="denial (greetd)"
  if [[ "$dm" == "gdm" ]] && [[ -f "$ACCOUNTS_FILE" ]]; then
    gdm_sess="$(awk -F= '/^Session=/{print $2; exit}' "$ACCOUNTS_FILE")"
  fi
  local prof="none"
  [[ -f "$SESSION_CONF" ]] && prof="$(awk -F= '/^DENIAL_SHELL_PROFILE=/{print $2; exit}' "$SESSION_CONF")"
  local conn
  conn="$(detect_connector)"
  local scale="auto"
  [[ -f "$OUTPUTS_CONF" ]] && scale="$(awk -F, -v c="$conn" '$1=="scale="c {print $2; exit}' "$OUTPUTS_CONF")"
  local active="none"
  if pgrep -x deniald >/dev/null 2>&1; then
    active="deniald"
  elif pgrep -x gnome-shell >/dev/null 2>&1; then
    active="gnome-shell"
  fi
  echo "Display manager   : $dm"
  echo "Active compositor : $active"
  echo "Session target    : ${gdm_sess:-denial}"
  echo "Denial profile    : ${prof:-unset}"
  echo "Denial $conn scale: ${scale:-auto}"
  if [[ "$active" == "deniald" ]] && command -v denialctl >/dev/null 2>&1; then
    XDG_RUNTIME_DIR=/run/user/0 denialctl outputs 2>/dev/null || true
  fi
}

cmd="${1:-status}"
shift || true

case "$cmd" in
  status)
    show_status
    ;;
  denial-mobile)
    set_denial_profile mobile
    set_gdm_session denial
    echo "Switched session -> denial (DENIAL_SHELL_PROFILE=mobile)"
    if [[ "${1:-}" != "--no-restart" ]]; then
      restart_dm
    fi
    ;;
  denial-desktop)
    set_denial_profile desktop
    set_gdm_session denial
    echo "Switched session -> denial (DENIAL_SHELL_PROFILE=desktop)"
    if [[ "${1:-}" != "--no-restart" ]]; then
      restart_dm
    fi
    ;;
  gnome)
    set_gdm_session gnome
    echo "Switched GDM session -> gnome"
    if [[ "${1:-}" != "--no-restart" ]]; then
      restart_dm
    fi
    ;;
  scale)
    val="${1:-}"
    [[ "$val" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "Error: invalid scale '$val' (e.g. 2.5, 3.0, 3.5)" >&2; exit 1; }
    shift || true
    conn="$(detect_connector)"
    for c in DSI-1 DPI-1; do
      if grep -q "^scale=${c}," "$OUTPUTS_CONF"; then
        sed -i "s|^scale=${c},.*|scale=${c},$val|" "$OUTPUTS_CONF"
      elif [[ "$c" == "$conn" ]]; then
        printf 'scale=%s,%s\n' "$c" "$val" >> "$OUTPUTS_CONF"
      fi
    done
    rm -f /root/.local/state/denial/outputs.conf /root/.local/state/denial/outputs.conf.declarative-source
    echo "Updated $conn scale -> $val"
    if [[ "${1:-}" != "--no-restart" ]]; then
      restart_dm
    fi
    ;;
  app-scale)
    val="${1:-}"
    [[ "$val" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "Error: invalid app-scale '$val' (valid range 1.0..3.0, recommended 1.0)" >&2; exit 1; }
    python3 - "$val" <<'PY'
import json, os, sys
val = float(sys.argv[1])
if not (1.0 <= val <= 3.0):
    print("Error: apps.scale must be within 1.0..3.0", file=sys.stderr)
    sys.exit(1)
p = "/root/.config/denial/settings.json"
if not os.path.exists(p):
    print(f"Error: {p} not found (start Denial at least once first)", file=sys.stderr)
    sys.exit(1)
with open(p, "r") as f:
    d = json.load(f)
d.setdefault("version", 30)
d.setdefault("apps", {})["scale"] = val
d["revision"] = int(d.get("revision", 1)) + 1
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(d, f, indent=2, sort_keys=True)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, p)
print(f"Applied Denial apps.scale -> {val} (live reload)")
PY
    ;;
  effect)
    mode="${1:-}"
    case "$mode" in
      glass) tmode="glass"; sigma="15.9"; blevel="good";   realglass="true";  liq="true";  shade="sheet"; wclose="implode"; lockanim="true";  dur="1.0"; popac="0.47"; copac="0.44"; gopac="0.2"; wopac="0.5"; apopac="0.4" ;;
      blur)  tmode="blur";  sigma="8.0";  blevel="shitty"; realglass="false"; liq="false"; shade="sheet"; wclose="none";    lockanim="false"; dur="0.7"; popac="0.72"; copac="0.68"; gopac="0.5"; wopac="1.0"; apopac="1.0" ;;
      fast)  tmode="off";   sigma="0.0";  blevel="shitty"; realglass="false"; liq="false"; shade="sheet"; wclose="none";    lockanim="false"; dur="0.6"; popac="1.0";  copac="1.0";  gopac="1.0"; wopac="1.0"; apopac="1.0" ;;
      *) echo "Usage: g9209-desktop effect <glass|blur|fast>" >&2; exit 1 ;;
    esac
    python3 - "$tmode" "$sigma" "$blevel" "$realglass" "$liq" "$shade" "$wclose" "$lockanim" "$dur" "$popac" "$copac" "$gopac" "$wopac" "$apopac" <<'PY'
import json, os, sys
tmode, sigma, blevel = sys.argv[1], float(sys.argv[2]), sys.argv[3]
realglass = sys.argv[4] == "true"
liq = sys.argv[5] == "true"
shade, wclose = sys.argv[6], sys.argv[7]
lockanim = sys.argv[8] == "true"
dur, popac, copac, gopac, wopac, apopac = [float(x) for x in sys.argv[9:15]]
p = "/root/.config/denial/settings.json"
if not os.path.exists(p):
    print(f"Error: {p} not found (start Denial at least once first)", file=sys.stderr)
    sys.exit(1)
with open(p, "r") as f:
    d = json.load(f)
d.setdefault("version", 30)
app = d.setdefault("appearance", {})
app["transparencyMode"] = tmode
app["backdropBlurLevel"] = blevel
app["appsRealGlass"] = realglass
app["liquidAnimations"] = liq
app["pauseLiveWallpaperUnderApps"] = True
app["panelOpacity"] = popac
app["cardOpacity"] = copac
app["focusedWindowOpacity"] = 1.0
app["unfocusedWindowOpacity"] = 1.0
app["backdropBlurPixelOpacityThreshold"] = 1.0 if tmode == "off" else 0.19
app.pop("backdropBlurOpacityThreshold", None)
g = app.setdefault("glass", {})
g["blurSigma"] = sigma
g["quality"] = 0.25 if tmode != "glass" else 1.0
g["opacity"] = gopac
g["windowOpacity"] = wopac
g["appPanelOpacity"] = apopac
anim = d.setdefault("animations", {})
anim["shadeStyle"] = shade
anim["windowCloseEffect"] = wclose
anim["animateLockScreen"] = lockanim
anim["durationScale"] = dur
ls = d.setdefault("lockScreen", {})
ls["blurRadius"] = 0.0 if tmode != "glass" else 8.0
ls["showSystemStatus"] = (tmode == "glass")
d.setdefault("color", {})["correction"] = (tmode == "glass")
d["revision"] = int(d.get("revision", 1)) + 1
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(d, f, indent=2, sort_keys=True)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, p)
print(f"Applied Denial effect -> transparencyMode={tmode}, backdropBlurLevel={blevel}, shadeStyle={shade}, animateLockScreen={lockanim}, appsRealGlass={realglass}, liquidAnimations={liq} (live reload)")
PY
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    usage >&2
    exit 1
    ;;
esac
