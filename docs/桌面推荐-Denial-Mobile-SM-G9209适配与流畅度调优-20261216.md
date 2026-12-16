# ⭐ 强烈推荐桌面：Denial Mobile 在 SM-G9209 上的适配与流畅度调优

> **官网**：<https://denialwm.org/zh-cn/mobile> · **仓库**：<https://github.com/denialwm/denial>
> **验证版本**：`denial 0.7.3-1` + `denial-flutter-engine 0.7.3-1`（Debian 13 `trixie` 官方签名 `arm64` 包）
> **验证环境**：Samsung Galaxy S6 (`SM-G9209`)，Linux `7.4.0-rc5-dirty-camera #25`，Mesa `25.0.7` (Panfrost Mali-T760)

---

## 为什么强烈推荐把 Denial Mobile 作为 SM-G9209 的主力触控桌面？

相比为 PC 设计的 GNOME 48（小顶栏、通知下拉横向溢出、Electron/Wayland 屏幕键盘兼容坑多），**Denial Mobile** 是从合成器底层（Rust + Smithay + 嵌入式 Flutter Impeller）原生为手机触控打造的 Linux 外壳，实测在 2015 年的 Galaxy S6 上能**开箱直接跑起来**，体验降维打击：

1. **真·手机交互**：原生主屏分页网格与程序坞、上划/侧划最近任务、整片玻璃下拉通知中心与快捷设置面板、内置多布局屏幕键盘（所有应用原生唤起）、锁屏与手势全部由合成器直接绘制。
2. **与 G9209 硬件完美契合**：
   - **Panfrost 硬件 GLES 3.0 零拷贝直接扫描输出**：绕开 Mali-T760 缺失硬件 Vulkan 的限制，日志确认 `XR24 Linear` 直接导入 Exynos DECON 扫描输出，无需额外离屏拷贝。
   - **原生接管 GPU 触控升频**：自动识别 `/sys/class/devfreq/14ac0000.gpu`（`boost_hz=700000000`, `minimum_hz=266000000`），交互时自动拉满 700 MHz，静止回落 266 MHz。
   - **原生识别 Exynos 7420 大小核**：自动划分 `big=1,2,3,4` (Cortex-A57) 与 `little=0,5,6,7` (Cortex-A53)。
   - **原生接管外设**：自动识别 `stmfts` 触屏、`mbr-touchkey` 触控键、`gpio-keys` 电源/音量/Home 键、电源键 DPMS 熄屏与 `Xwayland :0`。
3. **极简轻量、原生直启**：推荐使用极简显示管理器 **`greetd`**（仅 `319 kB`，替代 315 MB 的 GDM3/GNOME Shell）直接启动 Denial Mobile `CLASS=user` 会话，配合 `g9209-desktop` 与 `g9209-lock-mode` 一键管理模式与指纹锁屏；若保留了 GNOME 48，也仍可在 **Denial Mobile / Denial Desktop / GNOME 48** 之间切换。

---

## 一键安装与切换

### 方式 A：使用仓库脚本一键安装（在手机上以 `root` 执行）

```bash
bash /path/to/tools/g9209-install-denial.sh
```

脚本会自动完成：
1. 下载并核对 Denial 官方 OpenPGP 公钥指纹（`AE4108FA5E91E26BE0EE331E0F5B3AD16E023091`）；
2. 添加 Debian 13 `trixie` `arm64` 官方 APT 源，执行 `apt-get install --no-install-recommends denial`；
3. 写入 SM-G9209 专属 `/etc/denial/session.conf`、`/etc/denial/outputs.conf` 与 `greetd` 直启配置（[`rootfs/denial/greetd-config.toml`](../rootfs/denial/greetd-config.toml) + [`rootfs/denial/greetd-10-g9209.conf`](../rootfs/denial/greetd-10-g9209.conf) + [`rootfs/denial/session-scope-10-g9209.conf`](../rootfs/denial/session-scope-10-g9209.conf)）；
4. 安装 `/usr/local/bin/g9209-desktop`、`/usr/local/bin/g9209-lock-mode` 并跑 `denial-session --check` 校验；
5. 启用 `graphical.target` + `greetd.service`（或在旧 GDM 环境下切为 `denial` 会话）并重启显示管理器。

### 方式 B：常用日常管理命令（`/usr/local/bin/g9209-desktop` & `/usr/local/bin/g9209-lock-mode`）

```bash
g9209-desktop status            # 查看当前显示管理器（greetd）、合成器、profile 与缩放
g9209-desktop denial-mobile     # 切换至 Denial Mobile 触控外壳（强烈推荐）
g9209-desktop denial-desktop    # 切换至 Denial Desktop 桌面外壳
g9209-desktop scale 3.0         # 调整 DPI-1 输出缩放（推荐 3.0 -> 480x853；可按喜好改 2.5 或 3.5）
g9209-desktop app-scale 1.0     # 调整应用附加倍率（务必保持 1.0，默认 1.5 会与 3.0x 叠乘到 4.5x 过大）
g9209-desktop effect fast       # 热切换特效：fast（零玻璃零模糊 60 FPS 默认）/ blur / glass
g9209-lock-mode lock            # 锁屏模式：direct（免锁）/ lock（息屏指纹锁，默认）/ auth（开机锁）
```

---

## SM-G9209 必须注意的 3 个关键适配项（已固化在 `rootfs/denial/`）

配置文件已归档至 [`rootfs/denial/session.conf`](../rootfs/denial/session.conf) 和 [`rootfs/denial/outputs.conf`](../rootfs/denial/outputs.conf)：

1. **必须显式指定 `DENIAL_DRM_DEVICE` 与 `DENIAL_RENDER_DEVICE`**：
   - Exynos 7420 上 `/dev/dri/card0`（`exynos-drm`）自带 G2D 用的 `renderD129`，这会让 `denial-session` 的自动探测误以为 `card0` 自带 3D 渲染节点，从而错过 Panfrost GPU（`/dev/dri/renderD128`）。
   - 必须在 `/etc/denial/session.conf` 明确写入：
     ```bash
     DENIAL_DRM_DEVICE=/dev/dri/card0
     DENIAL_RENDER_DEVICE=/dev/dri/renderD128
     ```
2. **必须设置 `export DENIAL_NO_VULKAN=1`**：
   - Mali-T760（Midgard 架构）仅支持 OpenGL ES 3.1，**不支持 Vulkan**（`panvk` 仅支持 Bifrost 及更新架构）。若系统装有 `mesa-vulkan-drivers`（含 `lvp_icd.json` 软件 Lavapipe），不设此项可能触发软件 Vulkan 探测。设 `DENIAL_NO_VULKAN=1` 后直走 Panfrost 硬件 Impeller GLES 3.0。
3. **5.1 寸 QHD 屏推荐全局 `scale=2.0`（或 `2.5`）+ `apps.scale=1.0`（且 `settings.json` 必须保留 `"version": 30`）**：
   - 物理分辨率 `1440×2560`：在 `/etc/denial/outputs.conf` 配置 `scale=2.0`（同时写入 `DSI-1` 与 `DPI-1`）得到 **`720×1280`** 逻辑像素（整数 2×、Xwayland `-dpi 192`、保持 `<800` 手机模式），可一次性兼容 Firefox（最小 500 px）、终端（80 列不折行）等桌面 Linux 应用且零裁切；若偏好更大的手机按钮也可随时执行 `g9209-desktop scale 2.5`（Denial 官方 225 PPI 基准 `576×1024`）；
   - 同时必须在 `/root/.config/denial/settings.json` 中设置 `"version": 30` 与 `"apps": {"scale": 1.0}`（否则 Denial 默认 `apps.scale=1.5` 会叠乘放大导致窗口被裁切）。

---

## Mali-T760 流畅度调优记录（解决“有点卡”）

2015 年的 Mali-T760 在 `1440×2560`（370 万像素）上跑实时全屏玻璃折射特效压力很大，实机排查定位并修复了两大瓶颈：

### 1. 根治亮屏后 GPU 被锁死在 544 MHz 的隐藏 Bug（`g9209-cpu-idle-v2.sh`）
- **现象**：首次灭屏唤醒后，`/sys/class/devfreq/14ac0000.gpu/max_freq` 停在 `544000000` Hz（且 A53 停在 `1200 MHz`），即便 SoC 已降回 54°C 也无法回 700 MHz（`trans_stat` 统计 544 MHz 滞留 49.4s vs 700 MHz 仅 4.1s）。
- **根因**：旧版 `snapshot_dvfs()` 在刚启动温控瞬态降频时把 `scaling_max_freq`/`max_freq` 存成快照，亮屏 `dvfs_restore()` 时原样写回用户上限，把瞬态温控限频变成了**永久限频**。
- **修复**：升级 [`rootfs/power/g9209-cpu-idle-v2.sh`](../rootfs/power/g9209-cpu-idle-v2.sh)，亮屏恢复一律写回硬件 `cpuinfo_max_freq` 与 GPU 最高 OPP（`700 MHz`），且检测到 `deniald` 运行时将 `min_freq` 放开到 `266 MHz` 交由 Denial 原生 `gpu_floor` 按触控动态拉频；温控保护仍由内核 `cooling_device*` 独立接管。

### 2. 纯色零玻璃极速模式（热生效，无需重启）
- 默认 `appearance.transparencyMode: "glass"` + `blurSigma: 15.9` 会为下拉面板、每张通知卡片与每条滑块各自做玻璃折射与实时模糊，Mali-T760 上单帧耗时高达 84–168 ms。
- **注意合法枚举值与 `shadeStyle` 坑**：
  - `appearance.transparencyMode` 仅接受 `"glass" | "blur" | "off"`（写 `"none"` 会静默回退到 `"glass"`！），`appearance.backdropBlurLevel` 仅接受 `"shitty" | "fast" | "good" | "best"`；
  - `animations.shadeStyle` 应保持 **`"sheet"`**（配合 `transparencyMode="off"` + `panelOpacity=1.0` + `liquidAnimations=false` 时是纯色不透明抽屉、零模糊零玻璃 `scopes=0`）；切勿配成 `"fade"` + `panelOpacity=1.0`，否则 `MobileLauncherLayer` 会给整个 `1440×2560` 主屏套 `FadeSnapshot` 全屏 `Opacity` `saveLayer`，单次下拉触发 **`135.7 MB`** 4x-MSAA BO 分配导致 `375–515 ms` 卡顿！
- 推荐使用 `g9209-desktop effect fast`（已作为 SM-G9209 默认值：`transparencyMode="off"`、`shadeStyle="sheet"`、`appsRealGlass=false`、`liquidAnimations=false`、`lockScreen.blurRadius=0.0`，`Denial backdrop graph plan scopes=0`）：
  ```bash
  g9209-desktop effect fast    # 纯色零玻璃零模糊（SM-G9209 强烈推荐默认）
  g9209-desktop effect blur    # 共享单层轻模糊（兼顾视觉）
  g9209-desktop effect glass   # 原生折射玻璃（Mali-T760 负载高，仅体验）
  ```
- **大小核显式亲和**：SM-G9209 主线 7.4 拓扑为 `DENIAL_BIG_CPUS=1-4`（4×A57 2.1 GHz）与 `DENIAL_LITTLE_CPUS=0,5-7`（4×A53 1.4 GHz，注意 `cpu0` 是小核，切勿写反成 `4-7/0-3`）。

### 3. 解锁 60 FPS 与消除冷态首滑卡顿（i80 TE 相位 + 触控瞬时提频 + 2 MB 大页 + GPU 运行态 PM）
- **现象 1（全桌面硬锁 29.8 FPS）**：关闭玻璃与模糊后，Flutter 单帧总渲染仅 `5–7 ms`，但全桌面滑动与多任务窗口仍被硬锁在 **`29.8 FPS`（`33.56 ms`）**。
  - **根因**：SM-G9209 的 `s6e3hf2` i80 命令模式面板 MIPI DSI 传一帧需 **`14.81 ms`**，`exynosdrm.ko` 在 `FRAME_DONE`（`TE + 14.81 ms`）才报 vblank 时间戳，导致 Denial Volition 调度器在 `FRAME_DONE` 后空等 `15.78 ms` 错过了下一次 `TE` 边沿。
  - **修复**：应用 [`patches/display/0002-g9209-decon-i80-te-vblank-timestamp.patch`](../patches/display/0002-g9209-decon-i80-te-vblank-timestamp.patch) 更新 `exynosdrm.ko`（实现 DRM `get_vblank_timestamp` 上报真实 `TE` 边沿，无需刷 BOOT），配合 [`rootfs/denial/session.conf`](../rootfs/denial/session.conf) 开启 `DENIAL_RENDER_AHEAD=1`。实测桌面滑动、下拉栏与多任务窗口全部从 **`29.8 FPS` 翻倍解锁至 `59.5–59.6 FPS`（`16.78–16.79 ms`）**。
- **现象 2（首次滑动 / 快速连续滑 + 下拉状态栏掉帧）**：
  - **四层根治**：
    1. `animations.shadeStyle="sheet"`（配合零玻璃纯色模式）消除下拉栏 `135.7 MB` 全屏 4x-MSAA `saveLayer` 分配（`live_textures` `194.3 MB → 52.5 MB`）；
    2. [`rootfs/power/g9209-cpu-idle-v2.sh`](../rootfs/power/g9209-cpu-idle-v2.sh) 亮屏期启用 `transparent_hugepage/shmem_enabled=within_size`（Panfrost 15–60 MB BO 分配提速 **2.8–3.1×**）、`schedutil/rate_limit_us=1000`（消除 30 ms 调频滞后）、`14ac0000.gpu/power/autosuspend_delay_ms=2000`（消除停顿 >50 ms 后的 GPU 下电冷唤醒，灭屏 Tier-1 自动恢复 `50 ms`）；
    3. [`rootfs/touchkey/touchkey-remap.c`](../rootfs/touchkey/touchkey-remap.c) **v5** 被动监听 `stmfts` 触摸屏（不 grab），替代内核缺失的 `CONFIG_UCLAMP_TASK`，落指 `<1 ms` 将 A57/A53 `scaling_min_freq` 提至 `1800/1000 MHz` 维持 `1.5 s`（严格服从 [`g9209-thermal-guard`](../rootfs/power/g9209-thermal-guard.c) 与灭屏限频），松手后自动回落 `800/600 MHz`。
  - **实测结果**：冷空闲 4 s 后连续 3 次主屏快滑 + 连续下拉状态栏，`frames=58 FPS`，下拉状态栏 `raster_max` 从 `156.8 ms`（及内核 `panfrost_ioctl_create_bo` `515 ms`）降至 **`4.56–4.96 ms`**（`engine_over_budget=0`），`fence_create` 峰值从 **`253.6 ms → 0.59 ms`**！

---

## 已知小遗憾与后续跟进

1. **快捷面板亮度滑条（`s6e3hf2`）**：已通过 [`patches/display/0002-g9209-exynos-dpi-connector-dsi-for-backlight.patch`](../patches/display/0002-g9209-exynos-dpi-connector-dsi-for-backlight.patch) 在 `exynosdrm.ko` 中将内屏连接器由 `DPI-1` 上报为 `DSI-1`（无需刷 BOOT，`outputs.conf` 已做 `DSI-1`/`DPI-1` 双兼容），下次重启加载新版 `exynosdrm.ko` 后 Denial 自动绑定 `/sys/class/backlight/s6e3hf2`。
2. **移动数据 / 飞行模式 / 信号格原生接通**：已通过 [`tools/g9209-dmail.py`](../tools/g9209-dmail.py)（`g9209-dmail.service`）暴露 Denial 优先读取的 `org.dmail`（`Modem1` + `Data1`）D-Bus 接口，联动 `g9209-volte` 独立开关 4G `rmnet_data0` 而不中断 VoLTE/SMS（`rmnet_ims0`）。
3. **GPU 算力天花板**：Mali-T760 毕竟是 2015 年芯片，开全折射玻璃动画仍会有掉帧；建议日常使用默认 `g9209-desktop effect fast`（纯色零玻璃 60 FPS）。
4. **息屏时间**：默认 30 秒，已在 `/root/.config/denial/settings.json` 调为 `120` 秒（可在设置里随时修改）。
