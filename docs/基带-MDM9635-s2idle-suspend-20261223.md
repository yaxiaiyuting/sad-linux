# MDM9635 深睡恢复失败与 suspend-to-idle（s2idle）方案

日期：2026-12-23（CST）
设备：SM-G9200 CHN（zeroflte），序列号 06157df60ca8871f
内核：`6.18.39-4k-gdac8bf159410`（commit `dac8bf1594108beaae84ac662946d1272941248c`）

## 1. 结论

- 真深睡（`/sys/power/mem_sleep` 选 `deep`）会把 FSYS0 掉电，导致 MDM9635 的 PCIe0 端点在一次 suspend/resume 后不再退出 Detect：
  `link did not come back after sleep: -110`，MHI 报 `Unable to change power state from D3hot/D3cold to D0, device inaccessible`，HSIC USB 设备断开并重新枚举，modem 只能由 userspace bringup 冷启动恢复（HAL/radio 会话丢失）。
- 通过把默认挂起方式改为 **suspend-to-idle（s2idle）**，并用内核改动保证 s2idle 期间 HSIC PHY/时钟和 MHI PCI endpoint 不被挂起，modem 的 PCIe 链路、MHI 会话、USB 设备与 HAL 会话可完整跨过一次 RTC 唤醒：
  - HAL / bringup / companion PID 全部不变；
  - bringup 不重启；
  - 无 USB reset，无 05c6:9008 重新枚举；
  - PCIe link 保持 `2.5 GT/s`、D0，MHI 保持工作。
- 代价和限制：
  - s2idle 的功耗高于真 deep sleep；
  - 真深睡下 modem 端点恢复问题仍未解决，**不要**把 `mem_sleep` 改回 `deep`；
  - 无 SIM 时 HAL 每约 14 秒重跑 QMI init 并逐渐耗尽 DMS CID（`QMI allocate DMS CID failed`、IMEI 日志停更），这是既有独立问题，与 suspend/resume 无关。

## 2. 真深睡失败根因（已做过的排查）

### 2.1 FSYS0 掉电与 PSCI

- `exynos7-pm.c` 的 SLEEP PMU 配置中 `FSYS0_SYS_PWR_REG=0`、`FSYS0_OPTION=0xc0001102`、`XXTI=0`。
- 曾尝试让 FSYS0 在 SLEEP 常开（`FSYS0_SYS_PWR_REG=0xf`、`FSYS0_OPTION=0x101`、`XXTI=1`），结果 `PSCI SYSTEM_SUSPEND` 不返回、RTC 唤醒失效（pstore `console-ramoops` 停在 `psci cpu_suspend(0x3000000) entry`）。该配置已回退。
- 深睡掉电后 AP 侧可恢复，但 MDM9635 PCIe 端点不恢复。

### 2.2 AP 侧恢复尝试与诊断结论

已实现并测试（均保留在最终内核 commit 中，但 s2idle 路径不会走这些深睡分支）：

1. PCIe ch0 重训练轮询从 20ms 提高到 200ms（冷启动训练约 95ms）。
2. 在 `dw_pcie_setup_rc()` 前临时切回 generic child ops，重建 DesignWare iATU（FSYS0 掉电会清掉 iATU；驱动自定义 child ops 会让通用 RC setup 跳过 iATU）。
3. 保存/恢复 CMU_FSYS0 的 `MUX_SEL_FSYS00..03`、`MUX_ENABLE_FSYS00/01`、`DIV_FSYS0`、`ENABLE_*FSYS00..04` 门控寄存器。
4. `exynos7-pm.c` 增加 CMU_TOP1 的 `MUX_SEL_TOP10/11/13`、`MUX_SEL_TOP1_FSYS0/1/11`、`DIV_TOP13`、`DIV_TOP1_FSYS0/1/11` 保存/恢复（原厂 clk driver 的 suspend save list 包含它们，而本移植 `clock_top1` 被 disable、只剩 fixed-clock 桩）。
5. PCIe ch0 suspend 按原厂流程：PME_Turn_Off（L23_READY 超时非致命）→ 断言 PERST# → stop LTSSM → mask IRQ → PHY power-off；pcie0_perst 的 pad 休眠态设为 `OUT0`（物理拉低）。
6. resume 时先在 PERST# 仍断言时配置 PHY、等 20ms 再释放 PERST#；每次重试重新拉 PERST#。
7. 每次 ch0 `hw_init` 打印 DBI vendor ID、ELBI LINKUP/LTSSM/DSTATE/L1MODE/CORERST、SYSREG、CMU QCH、PMU、MUX0/1/3、DIV_FSYS0、SCLK1/3/4、PHY PD/PMA、PERST 状态。

**诊断结果**：resume 后的 AP 侧寄存器与冷启动基线逐项一致：
```
DBI=0xa574144d LINKUP=0x889700 LTSSM=0x0 DSTATE=0x4 L1MODE=0x1 CORERST=0x1
SYSREG=0x4 CMUQCH=0x1 PMU=0x1
MUX0=0x11000000 MUX1=0x1010000 MUX3=0x111100 DIV=0x1190
SCLK1=0xffffffff SCLK3=0xffffffff SCLK4=0xffffffff
PHYPD=0x1 PMA0=0xe0 PMA1=0x0 PERST=0
```
冷启动同项完全相同，且随后能 `PCIe Gen.1 x1 link up`；但 resume 的 10 次重试 LINKUP 低 5 位始终为 0（Detect），DSTATE=0，最终 `-110`。说明 AP 侧 PHY、DWC core、时钟、PERST 都恢复正确，**MDM9635 端点自身在 AP 链路/参考时钟被 FSYS0 掉电打断后不再响应训练**。继续调整 AP 侧初始化顺序无法解决。

### 2.3 HSIC/EHCI 在深睡中的表现

- 保存 EHCI `CONFIGFLAG=1` 与两个 PORTSC：port1 保存 `0x1885`，深睡掉电后恢复读回只剩 `0x1800`（CCS/PE/SUSPEND 位被硬件清掉），modem USB 设备仍断开，随后 companion 退出、bringup 重启。
- 因此深睡下“仅靠 EHCI 寄存器 save/restore 保留 modem USB 会话”不成立。

### 2.4 深睡失败 resume 的连锁故障

- 失败 resume 后，MHI endpoint 处于不可用状态，HAL 仍打开 `/dev/wwan0qmi0`，MHI/QMI 持续报错。
- 一次实际记录（test7a，kind `6.18.39-4k-g1877d766c6ea`）在测试完成约 62 秒后：
  - `mhi mhi0: Device failed to clear MHI Reset`
  - `exynos5-hsi2c 13660000.i2c: tx timeout`
  - `Insufficient stack space to handle exception!`（CPU4-7，DABT）
  - `Kernel panic - not syncing: stack-protector: Kernel stack is corrupted in: kthread_probe_data+0x74/0x78`
  - bootloader `dsh: resets go to recovery until the boot completes`，设备进入 TWRP。
- 之后测试脚本在检测到 `link did not come back after sleep` 时先保存日志并立即 `sync; reboot`，避免停在降级状态触发 panic/TWRP。该保护已在 test7b/test8 验证生效。

## 3. 最终方案：s2idle + 内核保持 + 用户态 HSIC 容错

### 3.1 内核（commit `dac8bf159410...`，分支 `lineage-24.0-android17-6.18-chn`）

**EHCI/HSIC（`drivers/usb/host/ehci-exynos.c`）**
- 深睡路径保留原有 `ehci_suspend()` 后保存 CF/PORTSC，resume 恢复后 `ehci_resume(hcd,false)`（诊断用，单独不足）。
- s2idle 路径（`pm_suspend_target_state == PM_SUSPEND_TO_IDLE`）：
  - 仍调用 `ehci_suspend()`；
  - 对 HSIC 跳过 `exynos_ehci_phy_disable()` 和 `clk_disable_unprepare()`，设置 `hsic_kept`；
  - resume 时跳过 PHY/时钟重新打开和 HSIC state restore，直接 `ehci_resume(hcd, false)`。
- 日志：`HSIC PHY/clock kept on for s2idle`。

**MHI PCI endpoint（`drivers/bus/mhi/host/pci_generic.c`）**
- `mhi_pci_suspend()` 在 `pm_suspend_target_state == PM_SUSPEND_TO_IDLE && mhi_cntrl->no_m3` 时：
  - 设置 `pdev->skip_bus_pm = true`，使 PCI core 的 `pci_pm_suspend_noirq()` 不调用 `pci_prepare_to_sleep()` 将 endpoint 置 D3hot；
  - 不调用 `mhi_pci_runtime_suspend()`，不进入 MHI host M3 状态；
  - 设置 per-device `keep_d0_s2idle` 标志。
- `mhi_pci_resume()` 若 `keep_d0_s2idle` 为真，清标志、清 endpoint/父桥 `skip_bus_pm`，跳过 `mhi_pci_runtime_resume()` 与 `pm_runtime_enable()`。
- 日志：`keeping MHI endpoint in D0 for s2idle`、`MHI endpoint kept in D0 across s2idle`。
- 原因：MDM9635 的 MHI info 标记 `no_m3 = true`；s2idle 下 endpoint 走 D3hot/恢复时 modem firmware 会复位，USB 重新枚举为 PBL `05c6:9008`，随后 MHI reset 失败。保持 D0 后不再发生。

**深睡相关保留改动**
- `exynos7-pm.c` 回退到可唤醒的 SLEEP 基线；增加 CMU_TOP1 MUX/DIV save/restore。
- PCIe ch0：200ms 重训练、iATU 重建、CMU_FSYS0 save/restore、PERST 流程、提前 PHY 配置、每次 hw_init 诊断 dump。
- pcie0_perst pad 休眠态 `OUT0`（深睡断言 PERST#）。
- 这些改动在 s2idle 下多数不会执行，保留供未来“真深睡 + FSYS0 不掉电”方向继续使用。

### 3.2 设备树/用户态（sad-linux / device tree）

**默认 s2idle（`S6_clean_trees-wt-zeroflte`，分支 `zeroflte/lineage-24.0-chn`，commit `c43b3a689f91d045eb1b53b3db896ef006ecd2c7`）**
- `radio-mdm9635qmi/mdm9635qmi.rc` 的 `on property:sys.boot_completed=1` 增加：
  ```
  write /sys/power/mem_sleep s2idle
  ```
- 部署到设备 `/vendor/etc/init/mdm9635qmi.rc`（SELinux `vendor_configs_file`）。重启后 `/sys/power/mem_sleep` 自动显示 `[s2idle] deep`。

**HSIC companion（`g9209-hsic-companion.c`）**
- USB 909e 断开时不再退出：关闭 usbfs fd、丢弃 URB，轮询 `/sys/bus/usb/devices` 查找新的 `05c6:909e`，重新 `open`/claim 接口 3/5/6/7，重新提交 URB。
- 原 GPIO status/errfatal IRQ 逻辑保留；modem 真故障时仍退出由 bringup/init 处理。
- 初始打开等待逻辑保留（EFS_RAM_DIR 也可由编译宏覆盖）。

**bringup supervisor（`g9209-modem-bringup.c`）**
- 启动 companion 后改为 `WNOHANG` 循环；若 companion 退出则记录状态并退出（init 重启）。
- 若 `/sys/bus/usb/devices` 中 `05c6:909e` 缺失持续 ≥3s（每次 500ms 轮询），只做：
  - EHCI unbind/bind（`15510000.usb`）；
  - `AP2MDM_HSIC_READY=0 → msleep(15) → 1`、`AP2MDM_HOSTRDY=1`。
- 不触碰 PCIe/MHI，不重启 modem；companion 随后自动重连。
- 说明：在最终 s2idle 成功测试中，USB/HSIC 根本没有断开，因此重连和 rearm 分支没有被触发；这是为 HSIC 重枚举场景保留的容错。

**二进制**
- `/system/vendor/bin/g9209-hsic-companion`（2276832 B）
- `/system/vendor/bin/g9209-modem-bringup`（2281032 B）
- SELinux context `u:object_r:mdm9635_bringup_exec:s0`，权限 755。
- 源码与 `.new` 产物位于 `g9209-mainline-port/tools/`（sad-linux master）和 `s6-test-20261220/userspace/`。

## 4. 测试记录

| 轮次 | 内核 | 配置 | 结果 |
|---|---|---|---|
| deep test2/3/4 | ga0a2c09175b2 / 68b5d6d78a04 / f1c1f17b0ada | 深睡；CMU/TOP1/early-PHY 逐步补齐 | 每次 -110；AP 寄存器逐步对齐冷启动后仍 Detect |
| deep test5/6/7 | b9de334d36b8 / g68b5d6d78 / g1877d766c6ea | stock PERST + CMU + TOP1 + 诊断 dump | -110 不变；诊断显示 AP 侧与冷启动一致，端点不响应 |
| FSYS0 常开 | 早期版本 | SLEEP 下 FSYS0_SYS_PWR=0xf、OPTION=0x101、XXTI=1 | PSCI SYSTEM_SUSPEND 不返回，RTC 唤醒失效；已回退 |
| test7a panic | g1877d766c6ea | sleep_phy_off=N，失败 resume 后未立即重启 | 62s 后 MHI reset→i2c timeout→stack panic，进 TWRP；证明降级状态必须避免 |
| s2idle test1 | gc207964afead | s2idle，无 HSIC keep / 无 MHI D0 | EHCI 关 HSIC PHY → USB reset → 9008 → bringup 重启 |
| s2idle test2 | gd768a44a57cd | s2idle + HSIC keep-on | HSIC 不再掉电，但 MHI D3hot → 仍 9008、MHI reset、bringup 重启 |
| s2idle test3 | gdac8bf159410 | s2idle + HSIC keep + MHI keep-D0 + 方案 B | **通过**：无 USB reset/9008，PID 699/1633/2309 不变，bringup 未重启，link D0/2.5GT/s，`/dev/wwan0qmi0` 在 |
| 持久化 test5 | gdac8bf159410 | 重启后由 rc 自动设 `[s2idle]`，脚本不再写 mem_sleep | **通过**：`[s2idle] deep`；PID 710/1654/2343 不变；无 USB reset/9008；bringup 未重启；link 2.5GT/s D0；USB 909e 在 |

**关键日志（持久化 test5，已保存 `s2idle-persist-test-20261223/`）**
```
156.597074 PM: suspend entry (s2idle)
156.664468 exynos-ehci 15510000.usb: HSIC PHY/clock kept on for s2idle
156.664640 mhi-pci-generic 0001:01:00.0: keeping MHI endpoint in D0 for s2idle
156.803940 mhi-pci-generic 0001:01:00.0: MHI endpoint kept in D0 across s2idle
157.005639 PM: suspend exit
```
post：HAL 710 / bringup 1654 / companion 2343；`pci speed 2.5 GT/s PCIe power D0`；`usb1-2: 05c6:909e`；`/dev/wwan0qmi0` 存在；无 `usb 1-2: reset`、无 `05c6:9008`、无 MHI 错误。

其他证据目录（host）：
- `s2idle-test-success-20261223/deepsleep-test4.log` / `deepsleep-test4-dmesg.txt`（首次通过）
- `s2idle-persist-test-20261223/deepsleep-test5.log` / `deepsleep-test5-dmesg.txt`（持久化确认）
- `resume-test7-20261223/`、`resume-test6-20261222/`、`resume-test5-20261222/`、`resume-test4-20261222/`、`resume-test3-20261222/` 等（深睡失败记录）
- `twrp-recovery-20261222/last_kmsg.txt`（深睡失败后 panic 记录）
- `boot-backup-before-*.img`、`vendor-modules-before-*.tar`、`userspace/backup/`（旧二进制备份）

QMI/IMEI 说明：无 SIM 时 HAL 每 ~14s 重跑 QMI init，反复 open/close `/dev/wwan0qmi0`，逐渐耗尽 CID，日志出现 `QMI allocate DMS CID failed`，IMEI 日志不再刷新（test4/test5 均如此，睡前已存在）。因此 suspend 验证以 PCIe/MHI 保持、PID 不变、bringup 不重启为主；QMI 设备节点和 HAL fd/打开操作仍正常。

## 5. 回滚

- 恢复旧 boot：host 上 `boot-backup-before-mhi-d0.img`（或更早的 `boot-backup-before-*.img`），`dd if=... of=/dev/block/by-name/BOOT bs=1048576 conv=fsync`，随后重启。
- 恢复旧模块：`vendor-modules-before-mhi-d0.tar` 解压到 `/system/vendor/lib/modules`（remount rw、chown/chmod/restorecon、remount ro）。
- 恢复旧 userspace：`userspace/backup/g9209-hsic-companion.old`、`g9209-modem-bringup.old` 复制回 `/system/vendor/bin` 并恢复 context `mdm9635_bringup_exec`。
- 恢复旧 rc / 默认 deep：`git revert c43b3a6`（device-tree 分支），或手工删除 rc 中 `write /sys/power/mem_sleep s2idle` 行并部署。
- 注意：回退后若 `mem_sleep=deep`，深睡 resume 会重现 modem -110 和后续 MHI panic 风险。

## 6. 遗留与后续

1. **真深睡**：FSYS0 掉电后 MDM9635 PCIe 端点不重新训练；AP 侧恢复流程已做到与冷启动一致仍无效。若必须支持真深睡，只能让 FSYS0（至少 PCIe0/HSIC 相关部分）跨 SLEEP 保持供电，或采用更浅的 suspend 状态。之前的 FSYS0 常开 PMU 配置（0xf/0x101/XXTI=1）会导致 PSCI SYSTEM_SUSPEND 不返回，需要有依据地重新确定 PMU 配置并做挂死可恢复验证；在未验证前不要改动当前 SLEEP 表。
2. **深睡失败 resume 的 panic 级联**：s2idle 默认下不会触发；若未来重新启用深睡，必须保证失败路径不会让 MHI/QMI 停留在不可用状态，或确保用户态及时停止/重启 modem，而不是等 MHI reset 超时后触发 i2c timeout / stack panic。
3. **无 SIM 时 HAL QMI 重试/CID 泄漏**：每 ~14s 重跑导致 `QMI allocate DMS CID failed` 和 IMEI 日志停更；需要 HAL/框架侧修复（限制重试/重建 QMI 客户端或复用 CID），不要在 suspend 测试中把它误判为 resume 失败。
4. **s2idle 功耗**：高于真深睡；这是当前保证 modem 不掉线的代价，用户需要知晓。
5. 内核 commit 中保留了深睡诊断/实验代码；如需上游化或清理提交，可在确认 s2idle 方案长期使用后单独整理。
