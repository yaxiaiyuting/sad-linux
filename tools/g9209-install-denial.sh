#!/usr/bin/env bash
# SM-G9209 (Exynos 7420 + Mali-T760) Denial Mobile 一键安装与适配脚本
# 在手机上以 root 运行；保留原有 GNOME 48 会话，可随时通过 g9209-desktop 切回
set -euo pipefail

KEY_FPR="AE4108FA5E91E26BE0EE331E0F5B3AD16E023091"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SWITCH_NOW=1

for arg in "$@"; do
  case "$arg" in
    --no-switch) SWITCH_NOW=0 ;;
    -h|--help)
      echo "Usage: $0 [--no-switch]"
      echo "  --no-switch  仅安装与配置 Denial Mobile，不立即切换 GDM 会话"
      exit 0
      ;;
  esac
done

echo "[1/5] 导入并校验 DenialWM 官方 OpenPGP 签名公钥..."
mkdir -p /etc/apt/keyrings
curl -fsSL https://packages.denialwm.org/denial-repo-key.asc -o /etc/apt/keyrings/denial.asc
fpr="$(gpg --show-keys --with-colons /etc/apt/keyrings/denial.asc | awk -F: '$1 == "fpr" { print $10; exit }')"
if [[ "$fpr" != "$KEY_FPR" ]]; then
  echo "Error: OpenPGP fingerprint mismatch: got '$fpr', expected '$KEY_FPR'" >&2
  exit 1
fi

cat > /etc/apt/sources.list.d/denial.sources <<'EOF'
Types: deb
URIs: https://packages.denialwm.org/apt
Suites: trixie
Components: main
Architectures: arm64
Signed-By: /etc/apt/keyrings/denial.asc
EOF

echo "[2/5] 安装 DenialWM arm64 软件包（保留现有 GNOME，零卸载）..."
apt-get update -o Dir::Etc::sourcelist="sources.list.d/denial.sources" -o Dir::Etc::sourceparts="-" -o APT::Get::List-Cleanup="0"
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends denial

echo "[3/5] 写入 SM-G9209 专属硬件与竖屏配置..."
cp -n /etc/denial/session.conf /etc/denial/session.conf.dist 2>/dev/null || true
cp -n /etc/denial/outputs.conf /etc/denial/outputs.conf.dist 2>/dev/null || true

if [[ -f "$REPO_ROOT/rootfs/denial/session.conf" ]]; then
  install -m 644 "$REPO_ROOT/rootfs/denial/session.conf" /etc/denial/session.conf
else
  cat > /etc/denial/session.conf <<'EOF'
# G9209 (Exynos 7420 + Mali-T760 Midgard) Denial Mobile 配置
DENIAL_DRM_DEVICE=/dev/dri/card0
DENIAL_RENDER_DEVICE=/dev/dri/renderD128
export DENIAL_NO_VULKAN=1
DENIAL_SHELL_PROFILE=mobile
export DENIAL_NO_SIM_PIN=1
DENIAL_XWAYLAND_SCALE_MODE=integer
EOF
fi

if [[ -f "$REPO_ROOT/rootfs/denial/outputs.conf" ]]; then
  install -m 644 "$REPO_ROOT/rootfs/denial/outputs.conf" /etc/denial/outputs.conf
else
  cat > /etc/denial/outputs.conf <<'EOF'
# SM-G9209 5.1" QHD 1440x2560 (兼容 DSI-1 背光绑定补丁与旧版 DPI-1), 2.0x -> 720x1280 逻辑像素
DSI-1=0,0
DPI-1=0,0
primary=DSI-1
scale=DSI-1,2.0
scale=DPI-1,2.0
EOF
fi

if [[ -f "$SCRIPT_DIR/g9209-desktop.sh" ]]; then
  install -m 755 "$SCRIPT_DIR/g9209-desktop.sh" /usr/local/bin/g9209-desktop
fi
if [[ -f "$SCRIPT_DIR/g9209-lock-mode.sh" ]]; then
  install -m 755 "$SCRIPT_DIR/g9209-lock-mode.sh" /usr/local/bin/g9209-lock-mode
fi
if [[ -f "$REPO_ROOT/rootfs/denial/greetd-config.toml" ]] && [[ -d /etc/greetd ]]; then
  cp -n /etc/greetd/config.toml /etc/greetd/config.toml.dist 2>/dev/null || true
  install -m 644 "$REPO_ROOT/rootfs/denial/greetd-config.toml" /etc/greetd/config.toml
  mkdir -p /etc/systemd/system/greetd.service.d /etc/systemd/system/session-.scope.d
  install -m 644 "$REPO_ROOT/rootfs/denial/greetd-10-g9209.conf" /etc/systemd/system/greetd.service.d/10-g9209-initial-session.conf
  [[ -f "$REPO_ROOT/rootfs/denial/session-scope-10-g9209.conf" ]] && \
    install -m 644 "$REPO_ROOT/rootfs/denial/session-scope-10-g9209.conf" /etc/systemd/system/session-.scope.d/10-g9209-timeout.conf
  systemctl daemon-reload
  systemctl set-default graphical.target >/dev/null 2>&1 || true
  systemctl enable --force greetd.service >/dev/null 2>&1 || true
  # Denial Mobile 原生接管 KEY_POWER（power_button_action=Dpms），停用旧 GNOME Mutter 专用 powerkeyd
  systemctl disable --now g9209-powerkey.service >/dev/null 2>&1 || true
fi

# 同步安装 GTK 4.18 + Denial 0.7.3 dmabuf v6 反馈空指针绕过库（修复 Snapshot/Chatty/Calls 原生 Wayland 闪退）
if [[ -f "$REPO_ROOT/rootfs/denial/libg9209-denial-dmabuf-fix.so" ]]; then
  install -m 644 "$REPO_ROOT/rootfs/denial/libg9209-denial-dmabuf-fix.so" /usr/local/lib/libg9209-denial-dmabuf-fix.so
elif [[ -f "$REPO_ROOT/rootfs/denial/libg9209-denial-dmabuf-fix.c" ]] && command -v gcc >/dev/null 2>&1; then
  gcc -shared -fPIC -O2 -o /usr/local/lib/libg9209-denial-dmabuf-fix.so "$REPO_ROOT/rootfs/denial/libg9209-denial-dmabuf-fix.c" -ldl
fi
if [[ -r /usr/local/lib/libg9209-denial-dmabuf-fix.so ]]; then
  mkdir -p "/etc/systemd/user/app-sm.puri.Chatty\\x2ddaemon@autostart.service.d" \
           "/etc/systemd/user/app-org.gnome.Calls\\x2ddaemon@autostart.service.d"
  printf '[Service]\nEnvironment=LD_PRELOAD=/usr/local/lib/libg9209-denial-dmabuf-fix.so\n' \
    > "/etc/systemd/user/app-sm.puri.Chatty\\x2ddaemon@autostart.service.d/10-g9209-denial-dmabuf.conf"
  printf '[Service]\nEnvironment=LD_PRELOAD=/usr/local/lib/libg9209-denial-dmabuf-fix.so\n' \
    > "/etc/systemd/user/app-org.gnome.Calls\\x2ddaemon@autostart.service.d/10-g9209-denial-dmabuf.conf"
fi

# 同步安装三大金刚键映射服务（BACK / HOME / RECENT -> Denial Mobile）
if [[ -x "$REPO_ROOT/rootfs/touchkey/touchkey-remap" && -f "$REPO_ROOT/rootfs/touchkey/touchkey-remap.service" ]]; then
  install -m 755 "$REPO_ROOT/rootfs/touchkey/touchkey-remap" /usr/local/bin/touchkey-remap
  install -m 644 "$REPO_ROOT/rootfs/touchkey/touchkey-remap.service" /etc/systemd/system/touchkey-remap.service
  systemctl daemon-reload
  systemctl enable --now touchkey-remap.service || true
fi

# 同步安装 200ms 快速温控安全护栏（防突发负载冲穿 115°C 过热关机）
if [[ -x "$REPO_ROOT/rootfs/power/g9209-thermal-guard" && -f "$REPO_ROOT/rootfs/power/g9209-thermal-guard.service" ]]; then
  install -m 755 "$REPO_ROOT/rootfs/power/g9209-thermal-guard" /usr/local/libexec/g9209-thermal-guard
  install -m 644 "$REPO_ROOT/rootfs/power/g9209-thermal-guard.service" /etc/systemd/system/g9209-thermal-guard.service
  mkdir -p /etc/systemd/system/g9209-bluetooth.service.d /etc/systemd/system/g9209-modem.service.d
  printf '[Service]\nTimeoutStopSec=5s\n' > /etc/systemd/system/g9209-bluetooth.service.d/10-fast-stop.conf
  if [[ -f "$REPO_ROOT/rootfs/systemd/g9209-modem.service.d/10-fast-stop.conf" ]]; then
    install -m 644 "$REPO_ROOT/rootfs/systemd/g9209-modem.service.d/10-fast-stop.conf" /etc/systemd/system/g9209-modem.service.d/10-fast-stop.conf
  else
    printf '[Service]\nTimeoutStopSec=8s\n' > /etc/systemd/system/g9209-modem.service.d/10-fast-stop.conf
  fi
  systemctl daemon-reload
  systemctl enable --now g9209-thermal-guard.service || true
fi

# 同步安装手机端抓回的开机/息屏优化 unit（与设备实际生效一致）：
# g9209-modem.service（不再 Before=NetworkManager）、no-suspend、bt-up、keys-rebind、
# cpufreq-schedutil、panel-tear-on，以及 modem drop-in（TimeoutStopSec=8s + Nice/IO 优先级）
if [[ -d "$REPO_ROOT/rootfs/systemd" ]]; then
  for u in g9209-modem.service g9209-no-suspend.service g9209-bt-up.service \
           g9209-keys-rebind.service g9209-cpufreq-schedutil.service panel-tear-on.service; do
    [[ -f "$REPO_ROOT/rootfs/systemd/$u" ]] && install -m 644 "$REPO_ROOT/rootfs/systemd/$u" "/etc/systemd/system/$u"
  done
  mkdir -p /etc/systemd/system/g9209-modem.service.d
  [[ -f "$REPO_ROOT/rootfs/systemd/g9209-modem.service.d/10-fast-stop.conf" ]] && \
    install -m 644 "$REPO_ROOT/rootfs/systemd/g9209-modem.service.d/10-fast-stop.conf" /etc/systemd/system/g9209-modem.service.d/10-fast-stop.conf
  systemctl daemon-reload
  for u in g9209-modem.service g9209-cpufreq-schedutil.service g9209-no-suspend.service \
           g9209-bt-up.service g9209-keys-rebind.service panel-tear-on.service; do
    systemctl enable "$u" >/dev/null 2>&1 || true
  done
fi

# XDG 自启错峰（Evolution alarm 禁用；Chatty/Calls daemon 延后 8s）——与 rootfs/denial/autostart 一致
if [[ -d "$REPO_ROOT/rootfs/denial/autostart" ]]; then
  mkdir -p /root/.config/autostart
  install -m 644 "$REPO_ROOT/rootfs/denial/autostart/"*.desktop /root/.config/autostart/
fi

# 若已部署 G9209 基带/VoLTE 栈，同步安装 org.dmail 桥接（接通 Denial 控制面板移动数据/飞行模式/信号/4G 图标）
if [[ -f /etc/systemd/system/g9209-modem.service && -f "$REPO_ROOT/tools/g9209-dmail.py" ]]; then
  install -m 755 "$REPO_ROOT/tools/g9209-dmail.py" /usr/local/bin/g9209-dmail.py
  [[ -f "$REPO_ROOT/rootfs/modem/org.dmail.conf" ]] && install -m 644 "$REPO_ROOT/rootfs/modem/org.dmail.conf" /etc/dbus-1/system.d/org.dmail.conf
  [[ -f "$REPO_ROOT/rootfs/modem/g9209-dmail.service" ]] && install -m 644 "$REPO_ROOT/rootfs/modem/g9209-dmail.service" /etc/systemd/system/g9209-dmail.service
  systemctl reload dbus.service 2>/dev/null || true
  systemctl daemon-reload
  systemctl enable --now g9209-dmail.service || true
fi

# 放开 GNOME Terminal 在 Denial 启动器中的可见性（原 desktop 文件含 OnlyShowIn=GNOME;Unity;）
if [[ -r /usr/share/applications/org.gnome.Terminal.desktop ]]; then
  mkdir -p /usr/local/share/applications
  sed '/^OnlyShowIn=/d' /usr/share/applications/org.gnome.Terminal.desktop > /usr/local/share/applications/org.gnome.Terminal.desktop
  chmod 644 /usr/local/share/applications/org.gnome.Terminal.desktop
  update-desktop-database /usr/local/share/applications 2>/dev/null || true
fi

# 更新 SAD Linux fastfetch 的 DE 探测以识别 Denial Mobile / Desktop
if [[ -f "$REPO_ROOT/rootfs/sad-linux/sad-fetch-fields.sh" && -f /usr/local/bin/sad-fetch-fields.sh ]]; then
  install -m 755 "$REPO_ROOT/rootfs/sad-linux/sad-fetch-fields.sh" /usr/local/bin/sad-fetch-fields.sh
fi

# 修正 Denial Mobile 默认 apps.scale=1.5 与 DPI-1 3.0x 叠乘到 4.5x (-dpi 432) 导致应用被裁切，
# 同时启用 Mali-T760 零模糊极速模式（关闭 2K 高斯模糊与液体动画）、120s 息屏与 GTK4 dmabuf v5 补发预加载
if [[ -f /root/.config/denial/settings.json ]]; then
  python3 - <<'PY' || true
import json, os
p = "/root/.config/denial/settings.json"
with open(p) as f:
    d = json.load(f)
d["version"] = 30
d.setdefault("apps", {})["scale"] = 1.0
app = d.setdefault("appearance", {})
app["transparencyMode"] = "off"
app["backdropBlurLevel"] = "shitty"
app["appsRealGlass"] = False
app["liquidAnimations"] = False
app["pauseLiveWallpaperUnderApps"] = True
app["panelOpacity"] = 1.0
app["cardOpacity"] = 1.0
app["focusedWindowOpacity"] = 1.0
app["unfocusedWindowOpacity"] = 1.0
app["backdropBlurPixelOpacityThreshold"] = 1.0
app.pop("backdropBlurOpacityThreshold", None)
g = app.setdefault("glass", {})
g["blurSigma"] = 0.0
g["quality"] = 0.25
g["opacity"] = 1.0
g["windowOpacity"] = 1.0
g["appPanelOpacity"] = 1.0
anim = d.setdefault("animations", {})
# sheet 模式在 panelOpacity=1.0 + transparencyMode=off 下为纯不透明实体抽屉，
# 避免 fade 模式在 HomeSurface 上套全屏 Opacity saveLayer（单次触发 135.7 MB 4x-MSAA BO 分配导致 375~515ms 卡顿）
anim["shadeStyle"] = "sheet"
anim["windowCloseEffect"] = "none"
anim["animateLockScreen"] = False
anim["durationScale"] = 0.6
ls = d.setdefault("lockScreen", {})
ls["blurRadius"] = 0.0
ls["showSystemStatus"] = False
d.setdefault("color", {})["correction"] = False
pw = d.setdefault("power", {})
pw["idleDpmsTimeoutSeconds"] = 120
pw["idleSuspendEnabled"] = False
if os.path.exists("/usr/local/lib/libg9209-denial-dmabuf-fix.so"):
    ae = d.setdefault("applicationEnvironment", {})
    ae.setdefault("default", {})["LD_PRELOAD"] = "/usr/local/lib/libg9209-denial-dmabuf-fix.so"
    ae.setdefault("applications", {})
d["revision"] = int(d.get("revision", 1)) + 1
tmp = p + ".tmp"
with open(tmp, "w") as f:
    json.dump(d, f, indent=2, sort_keys=True)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, p)
PY
fi

echo "[4/5] 校验 Denial 会话自检（确认 card0 + panfrost renderD128 + mobile + GLES）..."
DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/0/bus" XDG_RUNTIME_DIR="/run/user/0" /usr/bin/denial-session --check

echo "[5/5] 切换会话..."
if [[ "$SWITCH_NOW" == 1 ]] && command -v g9209-desktop >/dev/null 2>&1; then
  g9209-desktop denial-mobile
  echo "完成！已切换至 Denial Mobile（可随时执行 g9209-desktop gnome 切回 GNOME，或 g9209-desktop effect blur/fast 调流畅度）。"
else
  echo "安装完成！执行 'g9209-desktop denial-mobile' 即可切换至 Denial Mobile。"
fi
