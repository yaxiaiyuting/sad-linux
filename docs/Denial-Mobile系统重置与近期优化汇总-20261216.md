# SM-G9209 Denial Mobile 系统重置与近期优化汇总（2026-12-16）

> **适用设备**：Samsung Galaxy S6 (`SM-G9209` / Exynos 7420 `4×A57 + 4×A53` / Mali-T760 MP8 / MDM9635)  
> **系统基线**：SAD Linux v1.1 (Debian 13 `trixie` arm64) · 主线 Linux `7.4.0-rc5-dirty-camera #25` · **Denial Mobile 0.7.3** + **`greetd`**  
> **详细排障与流水账**：[Denial桌面迁移-问题记录-20261216.md](./Denial桌面迁移-问题记录-20261216.md) · [桌面推荐-Denial-Mobile-SM-G9209适配与流畅度调优-20261216.md](./桌面推荐-Denial-Mobile-SM-G9209适配与流畅度调优-20261216.md)

---

## 一、系统彻底精简与 `greetd` 直启重构

1. **彻底移除 GDM3 / GNOME Shell，切换极简 `greetd`**
   - 解决了此前 `gdm-autologin` 超时偶发回退到 315 MB Debian GNOME 登录屏的问题。
   - 改用 `greetd 0.10.3-4`（仅 `319 kB`）作为显示管理器，开机直进 `vt = 7` 的 Denial Mobile `CLASS=user` 会话（`systemd` 默认目标切为 `graphical.target`）。
   - 为 `session-.scope` 增加 `TimeoutStopSec=10s`（解决退出时 `denial-polkit-agent` 偶发卡等 90 秒的问题），并停用旧 GNOME Mutter 专用的 `g9209-powerkey.service`（由 Denial Mobile 原生接管电源键）。
   - **相关配置**：[`rootfs/denial/greetd-config.toml`](../rootfs/denial/greetd-config.toml)、[`rootfs/denial/greetd-10-g9209.conf`](../rootfs/denial/greetd-10-g9209.conf)、[`rootfs/denial/session-scope-10-g9209.conf`](../rootfs/denial/session-scope-10-g9209.conf)。

2. **安全瘦身（根分区净释放 ~2.6 GB）**
   - 先使用 `apt-mark manual` 显式保护全部核心桌面、硬件、音频、通话/短信、QQ 与指纹相关包，再安全清除 `gdm3`、`gnome-shell`、`mutter`、`cups*`、`tracker`、`orca`、`rygel`、`totem`、`fwupd`、`libllvm15`、`libpython3.11*`、`libmozjs-*` 等约 43,000 个冗余文件。
   - 清理 `/root/` 与 `/etc/` 历史测试残余（保留 1 份 BOOT 备份归档至 `/var/lib/g9209/backups/`），根分区 `/` 占用由 `76%（可用 6.3G）` 降至 **`66%–67%（可用 8.7–8.9G）`**。
   - 完整保留：QQ/SnowLuma（`qq-supervisor` / `snowluma` / `xvfb99`）、4G/VoLTE/Wi-Fi/蓝牙/双摄/PipeWire 音频、`gnome-snapshot` / `gnome-calls` / `chatty` / `gnome-terminal` 及已录入指纹（`right-thumb`）。

3. **锁屏与登录模式原生适配（`g9209-lock-mode` v2）**
   - [`tools/g9209-lock-mode.sh`](../tools/g9209-lock-mode.sh) 已重构为原生 `greetd + Denial Mobile` 架构（支持 `direct` / `lock` / `auth` 三档一键切换，默认 `lock` 模式：开机直进桌面，电源键/息屏进入 Denial 原生指纹/密码锁屏）。
   - 重置并固化 `/root/.config/denial/settings.json` 的 `"version": 30` 合法结构（避免缺省版本号导致整份配置被拒载并回退默认玻璃特效）。

---

## 二、60 FPS 解锁与 4 层流畅度根治

1. **解锁 59.6 FPS（修复 `exynosdrm.ko` i80 TE 时间戳滞后）**
   - 补丁 [`patches/display/0002-g9209-decon-i80-te-vblank-timestamp.patch`](../patches/display/0002-g9209-decon-i80-te-vblank-timestamp.patch) 在 `exynosdrm.ko` 中实现 DRM `get_vblank_timestamp`，直接上报硬件 TE 上升沿时间（绕开 `FRAME_DONE` 带来的 `14.81 ms` 相位滞后），配合 [`rootfs/denial/session.conf`](../rootfs/denial/session.conf) 开启 `DENIAL_RENDER_AHEAD=1`（**0 字节改动 BOOT/DTB**），全桌面滑动、下拉栏与多任务从 `29.8 FPS` 翻倍至 **`59.5–59.6 FPS`**。
   - 纠正 Exynos 7420 真实大小核绑定：`DENIAL_BIG_CPUS=1-4`（4×A57）、`DENIAL_LITTLE_CPUS=0,5-7`（4×A53）。

2. **根治首次滑动 / 快速连续滑动 / 下拉状态栏掉帧**
   - **纯色零玻璃零模糊**：`transparencyMode="off"`、`animations.shadeStyle="sheet"`、`panelOpacity=1.0`、`blurSigma=0.0`、`liquidAnimations=false`（消除 `"fade"` 模式下全屏 `135.7 MB` 4x-MSAA `saveLayer` 分配，`live_textures` 从 `194.3 MB` 降至 `52.5 MB`）。
   - **2 MB 透明大页 + 调度/GPU 常驻调优**：[`rootfs/power/g9209-cpu-idle-v2.sh`](../rootfs/power/g9209-cpu-idle-v2.sh) 在亮屏期启用 `transparent_hugepage/shmem_enabled=within_size`（Panfrost BO 分配提速 2.8–3.1×）、`schedutil/rate_limit_us=1000`、`14ac0000.gpu/power/autosuspend_delay_ms=2000`（灭屏 Tier-1 自动恢复 `50 ms`）。
   - **触摸瞬时提频 + 热保护护栏**：[`rootfs/touchkey/touchkey-remap.c`](../rootfs/touchkey/touchkey-remap.c) **v5** 被动监听 `stmfts` 触屏，落指 `<1 ms` 将 A57/A53 下限提至 `1800/1000 MHz` 保持 `1.5 s`（严格服从 [`rootfs/power/g9209-thermal-guard.c`](../rootfs/power/g9209-thermal-guard.c) 温控上限与灭屏限频）；冷态下拉状态栏 `raster_max` 从 `156.8 ms`（+515 ms 内核阻塞）降至 **`4.56–4.96 ms`**、`fence_create` 峰值从 `253.6 ms` 降至 `0.59 ms`。

---

## 三、应用兼容性、指纹管理与全局缩放修复

1. **修复设置（`denial-settings`）打不开与 GTK4 相机/通话/短信兼容**
   - 升级 [`rootfs/denial/libg9209-denial-dmabuf-fix.c`](../rootfs/denial/libg9209-denial-dmabuf-fix.c) 至 **v2.3**：
     - 增加 `dlopen("libwayland-client.so.0", RTLD_LAZY | RTLD_NOLOAD)` 回退解析，解决 Rust GPUI（`denial-settings` / `denial-polkit-agent`）以 `RTLD_LOCAL` 加载 Wayland 库时 `dlsym(RTLD_NEXT)` 返回 `NULL` 导致无法提交首帧的问题；
     - 严格限定仅对 GTK 4.14+（存在 `gdk_dmabuf_texture_builder_new` 符号）进程拦截 `zwp_linux_dmabuf_v1` 并补发 `main_device`，保证 `gnome-snapshot`、`chatty`、`gnome-calls`、`g9209-fp-gui` 原生 Wayland 零崩溃且正常走 Panfrost 硬件 DMA-BUF。

2. **修复指纹管理闪退与 `g9209-volte` 缺失依赖**
   - 补装并 `apt-mark manual` 保护 `gir1.2-gstreamer-1.0`、`gir1.2-gst-plugins-base-1.0`（恢复 `g9209-volte.service`）及 `gir1.2-gtk-4.0`、`gir1.2-adw-1`、`gir1.2-gdkpixbuf-2.0`（恢复指纹管理 GUI `/usr/local/bin/g9209-fp-gui`）。

3. **通用解决桌面应用窗口缩放/比例裁切（`2.0×` / `720×1280`）**
   - 原 `scale=3.0`（逻辑 `480×853`）窄于 Firefox ESR（最小 `500 px`）等桌面应用导致右/底裁切；现已将 [`rootfs/denial/outputs.conf`](../rootfs/denial/outputs.conf) 及手机 `/etc/denial/outputs.conf` 全局设为 **`scale=2.0`**（逻辑 **`720×1280`**，整数 2×、`Xwayland -dpi 192`、保持 `<800` 手机模式）并配合 `apps.scale = 1.0`。
   - 同步更新 [`tools/g9209-desktop.sh`](../tools/g9209-desktop.sh) 与 [`tools/g9209-install-denial.sh`](../tools/g9209-install-denial.sh)，可随时热切 `2.0` / `2.25` / `2.5` / `3.0`。

---

## 四、控制面板移动数据 / 飞行模式 / 信号原生接通

1. **新增 `org.dmail` D-Bus 桥接服务（`g9209-dmail.service`）**
   - 新增 [`tools/g9209-dmail.py`](../tools/g9209-dmail.py)、[`rootfs/modem/org.dmail.conf`](../rootfs/modem/org.dmail.conf)、[`rootfs/modem/g9209-dmail.service`](../rootfs/modem/g9209-dmail.service)，实现 Denial Mobile 原生优先读取的 `org.dmail.Modem1` 与 `org.dmail.Data1` 接口，同时完整保留 `tools/g9209_mm1.py` 的 `org.freedesktop.ModemManager1` 供 `gnome-calls` 与 `chatty` 使用。
   - 上报实时注册状态、网络制式（`4g`/`3g`/`2g`）、信号百分比、中文运营商名（如「中国电信」）、SIM 缺失/PIN 锁定状态与数据会话状态。

2. **独立 4G 数据 PDN 开关（不断 VoLTE/短信）**
   - 更新 [`tools/g9209-volte.py`](../tools/g9209-volte.py) 与 [`tools/g9209-volte-ctl`](../tools/g9209-volte-ctl)，新增 `data_on` / `data_off` / `data_status`（对应 `g9209-volte-ctl data-on|data-off|data-status`），开关状态持久化至 `/var/lib/g9209/mobile-data-enabled`。
   - 关闭控制面板「移动数据」时仅断开 `rmnet_data0`（`mux_id=1`），`rmnet_ims0` VoLTE 保持在线不断线；开启时 1 秒恢复 `rmnet_data0` 默认路由（`metric 650`，优先让位于 Wi-Fi `600` 并高于 `usb0 700`）。
   - 控制面板「飞行模式」同步联动 `Modem1.SetRadioPower`（QMI DMS `low-power` ↔ `online`）。

---

## 五、Denial 原生亮度滑条、息屏防挂死与帧首自动 TE（已实测生效）

- 在内核模块中合入 [`patches/display/0002-g9209-exynos-dpi-connector-dsi-for-backlight.patch`](../patches/display/0002-g9209-exynos-dpi-connector-dsi-for-backlight.patch) 与 [`patches/display/0003-g9209-decon-dsim-suspend-lock-and-tearon.patch`](../patches/display/0003-g9209-decon-dsim-suspend-lock-and-tearon.patch)（保持 `0001` 防卡死与 `0002` TE 硬件时间戳 60 FPS 补丁，**0 字节改动 BOOT/DTB**），部署至 `/lib/modules/7.4.0-rc5-dirty-camera/kernel/drivers/gpu/drm/exynos/exynosdrm.ko`（原模块备份在 `/var/lib/g9209/backups/exynosdrm.ko.bak-te-dpi`）：
  1. **原生亮度滑条**：内屏连接器改为 `DSI-1`，实测重启后日志确认 `Denial brightness registered the kernel backlight provider outputs=1`，自动接管 `/sys/class/backlight/s6e3hf2`；[`rootfs/denial/outputs.conf`](../rootfs/denial/outputs.conf) 同时兼容 `DSI-1` 与 `DPI-1`。
  2. **息屏 DSIM 总线保护**：新增 `dsim_lock` 互斥锁，在 `dsh_bl_update_status()` 与 `dsh_dcs_send_set()` 内同时检查 `ctx->suspended || ctx->panel_off`（息屏期间背光仅记值不写寄存器，`dcs_send` 安全返回 `-EBUSY`），彻底杜绝息屏期并发写 DSIM 导致 AXI 挂死；同步给 [`rootfs/usr-local-bin/panel-tear-on.sh`](../rootfs/usr-local-bin/panel-tear-on.sh) 加上 DPMS=`On` 前置检查。
  3. **帧首自动 `SET_TEAR_ON (0x35 0x00)`**：`decon_atomic_enable()` 每次亮屏/唤醒时内核自动下发 `0x35 0x00`，开机第 1 帧（`11.047s`）即进入硬件 TE 同步，实测 `te_fallbacks=0`、`te_triggers=frame_done=9/9`、`te_to_fd_us=14813`。

---

## 六、开机首帧与启动耗时优化（实测总启动缩短 51.5%）

| 阶段 / 指标 | 优化前 | 优化后（实测） | 改善 |
|---|---|---|---|
| `systemd-analyze time` 总耗时 | `38.184s`（userspace `35.739s`） | **`18.526s`**（userspace `16.053s`） | **-19.7s（-51.5%）** |
| `graphical.target` 到达 | `31.921s` | **`12.231s`** | **-19.7s（-61.7%）** |
| `greetd` 启动桌面 | `14.17s` | **`9.21s`** | **-5.0s** |
| `deniald` 点亮 `DSI-1`（`irq#1`） | `15.60s` | **`11.05s`** | **-4.55s** |
| 首帧可见桌面画面（`irq#2`） | `21.42s` | **`17.09s`** | **-4.33s** |
| 硬件 TE `0x35 0x00` 生效 | `36.41s` | **`11.047s`**（第 1 帧前） | **-25.4s** |
| 实体按键 `gpio-keys rebound` | `17.39s` | **`11.07s`** | **-6.3s** |

具体改动：
1. **解除 `greetd` / `NetworkManager` 对基带 6.5s 串行等待**：从 `g9209-modem.service` 移除 `Before=NetworkManager.service`，并设 `Nice=5` 与后台 I/O 优先级；[`rootfs/denial/greetd-10-g9209.conf`](../rootfs/denial/greetd-10-g9209.conf) 显式等待 `g9209-cpufreq-schedutil.service`。
2. **后台化长阻塞服务与消除循环依赖**：`g9209-bt-up.service`（原阻塞 27.1s）与 `g9209-keys-rebind.service`（原阻塞 10.1s，现 `sleep 2`）改为 `Type=simple`；`g9209-no-suspend.service` 改为 `WantedBy=graphical.target`，开机零循环依赖。
3. **错峰 XDG 自启与修复冷启 SIM 误判**：禁用 Evolution 日历提醒自启，将 `chatty` / `gnome-calls` 延后 8s 启动（[`rootfs/denial/autostart/`](../rootfs/denial/autostart/)），并在 [`tools/g9209-sim-watch.py`](../tools/g9209-sim-watch.py) 中忽略冷启前 8s 无先验 SIM 的空槽 `no-atr-received` 探测，避免开机首帧期重复冷重启 61 MB 基带。

---

## 七、常用管理命令速查

```bash
# 查看桌面、显示管理器、连接器与当前缩放
g9209-desktop status

# 切换全局输出缩放（推荐 2.0；2.5 更偏大号手机按钮）
g9209-desktop scale 2.0

# 切换特效预设（fast=零玻璃零模糊60FPS默认 / blur=轻模糊 / glass=全折射）
g9209-desktop effect fast

# 切换锁屏模式（direct=全免锁 / lock=息屏指纹锁[默认] / auth=开机即锁）
g9209-lock-mode lock

# 查看/切换 4G 移动数据与 VoLTE 状态
g9209-volte-ctl status
g9209-volte-ctl data-on
g9209-volte-ctl data-off
```
