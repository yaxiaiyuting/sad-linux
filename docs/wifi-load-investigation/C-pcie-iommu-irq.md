# C · PCIe / IOMMU / DMA / MSI / 中断 路径分析

- 任务：task-3；代理：pcie-iommu；日期：2026-12-14
- 范围：WiFi 控制器 `157b0000.pcie`（DT 标签 `pcie1`，驱动 `ch_num=1`，bus 0000）、端点 `0000:01:00.0`、根端口 `0000:00:00.0`
- 约束：只读调查；未改源码、未刷机、未重启、未写 /sys、未跑重负载。现实状态只采了一份只读快照。
- 快照说明：2026-12-14 12:37–12:42 UTC 通过 SSH 读到的是一次刚重启过的 `#18`（uptime 3–7 分钟），只证明静态配置，不代表故障现场。

---

## 1. 结论摘要

| 假设 | 评级 | 一句话依据 |
|---|---|---|
| H1 WiFi 的 DMA 经 SMMU，与显示等设备共享 IOMMU 域 / 页表 / IOVA | **证伪（当前内核 + DT）** | WiFi DT 节点没有 `iommus`/`msi-parent`/`msi-map`；`dma-ranges` 为 4 GiB 恒等映射；内核里只 probe 了显示的两个 sysmmu；`/sys/kernel/iommu_groups/0` 只有 `13930000.decon`；PCI 设备没有 `iommu_group` |
| H2 zram/UFS/GPU/camera 的 DMA/IOMMU 活动通过共享 iova、SMMU TLB 压垮 PCIe0 | **不支持（机制层面截断）** | 除上面外：zram 无 DMA；brcmf 的 ring 内存在 probe 时一次性 `dma_alloc_coherent`，运行热路径只有 skb 的 `dma_map_single`；全部 RAM < 4 GiB 且端点为 32-bit mask，正常路径走 dma-direct，不需要 bounce；日志里 0 条 IOMMU fault / DMA-API / swiotlb / page-alloc failure |
| H3 MSI 丢失、中断风暴、中断域共享或 CPU2 饥饿导致 IRQ58 冻结 | **不支持** | IRQ47/48/58 属于 WiFi 控制器自己的 iMSI-RX 域；IRQ47 与 IRQ58 计数始终 1:1 并同时冻结；故障快照 ELBI `IRQ_LEVEL=0x18`（bit1 = MSI pending 为 0）、`spurious/unhandled=0`；根端自身 DBI 读全 1 是 CPU 调度解释不了的；CPU2 上只有 `mct_tick2` + 这对 WiFi IRQ，IRQ58 线程亲和性 0-7 |
| H4 “没有 AER / 没有 LINK_DOWN 日志 ⇒ 链路没有断” | **这条推断不成立（观测手段失效）** | AER/PME 的 IRQ48 也挂在同一 DW iMSI-RX 域（`DWPCI-MSI`），要靠 ELBI handler 派发；`#17` 初始化只使能了 MSI（`IRQ_EN_LEVEL=2`），链路断开通知（bit4）没开；故障快照 `IRQ_SPECIAL` bit2 已置位但没产生 IRQ；config 全 1 后 AER 状态本身也读不到 |
| H5 根因在控制器 DBI/AXI/内核时钟域，IRQ 冻结只是结果 | **未定，倾向** | 根端口自己的 DBI（不经 PCIe 链路）也读全 1，同时 ELBI 侧带仍可读、门控寄存器全开；IRQ 只是最先被注意到的症状之一 |
| H6 其他设备的 IOMMU/中断活动在 SoC 供电/时钟/内存带宽层面耦合到 PCIe0 | **未定** | 不属于 IOMMU/iova/IRQ-domain 路径；交由 D 轴与实验验证 |

**给其他轴的两条关键提醒**

1. `IRQ_SPECIAL bit2`（本地补丁注释与 `g9209-pcie-trace.py` 注释都把它当 link-down 指示）在故障快照里是 **置位** 的（`0x2003c`），只是被 `IRQ_EN_LEVEL` 的 linkdown 通知位（bit4）关闭着，所以日志里“无 LINK_DOWN”是**没开中断**，不是“没发生”。`#17` 启动日志里也没有 `Wi-Fi link monitor`（patch 0002 未进该镜像）。
2. “无 AER”同样弱：AER/PME/bwctrl 的 IRQ48 是 `DWPCI-MSI 0 Edge`，由同一个 `exynos7420_pcie_irq_handler → dw_handle_msi_irq` 派发；该路径一旦停摆，AER 中断也进不来，且 config 读全 1 后 AER 寄存器不可读。

---

## 2. 证据列表（带出处）

### E1. 没有起作用的 PCIe IOMMU 域；唯一 iommu group 是显示

- 现实快照（SSH，2026-12-14 12:42 UTC，`#18`）：
  - `ls /sys/kernel/iommu_groups/0/devices` → `13930000.decon`
  - `/sys/bus/pci/devices/0000:01:00.0/iommu_group` 与 `0000:00:00.0/iommu_group` 都**不存在**
  - `/proc/iomem`：`15660000-15660fff : 157b0000.pcie elbi`、`157b0000-157b0fff : 157b0000.pcie dbi`、`1c000000-1c000fff : 157b0000.pcie config`、`1c011000-1ffffffe : pcie@157b0000`；无 `sysmmu` 资源被 PCIe 引用
- 启动日志（`wifi-incident-20261213-1806/kernel.jsonl.gz`，以及 `wifi-diagnostic-20261213-0641/after/boot-kernel.jsonl.gz`、`after/kernel-0950.jsonl.gz`）：
  - 只有两条 sysmmu probe：`13a00000.sysmmu`、`13a10000.sysmmu`（显示用），只有 `13930000.decon` 被 attach 到 iommu group 0
  - `iommu: Default domain type: Translated` / `strict mode` 只是全局启动参数，PCIe 没有设备被 attach
- DT 侧：`arch/arm64/boot/dts/exynos/exynos7420-zeroflte.dts:1525-1585` WiFi 节点没有 `iommus`、`msi-parent`、`msi-map`；`exynos7.dtsi:955-989` 整个 exynos7 dtsi 里只有 `sysmmu_disp_ro` / `sysmmu_disp_rw` 两个 sysmmu，且只被 `decon` 引用
- 本仓库自己的移植文档亦已写明：`docs/WiFi移植-20261019.md:206`（PCIe 没有 SYSMMU 绑定，DMA 走 dma-direct）、`:337`（R8 行）

### E2. PCIe DMA 是直接映射，不是共享 IOVA allocator

- WiFi DT `dma-ranges = <0x42000000 0 0  0 0  1 0>`（4 GiB 恒等映射，`exynos7420-zeroflte.dts:1547`）；`/proc/iomem` 与启动打印一致：`IB MEM 0x0000000000..0x00ffffffff -> 0x0000000000`
- 现实快照：`/sys/bus/pci/devices/0000:01:00.0/dma_mask_bits` = `32`；WiFi 端点 `msi_irqs/58 -> msi`（单向量 MSI，不是 MSI-X）
- 物理内存全在 4 GiB 以下（SSH `/proc/iomem` System RAM：`40010000-48001fff`、`48202000-48203fff`、`48244000-e29fffff`、`e3a00000-fe7fffff`），端点 32-bit mask 不需要 bounce
- 内核配置（`wifi-incident-20261213-1806/candidate/config`）：`CONFIG_SWIOTLB=y`、`CONFIG_SWIOTLB_DEFAULT_SIZE_MB=64`、`CONFIG_IOMMU_DEFAULT_DMA_STRICT=y`、`CONFIG_EXYNOS_IOMMU=y`、`CONFIG_PCIE_DW=y`、`CONFIG_PCI_EXYNOS7420=y`；`pci=nomsi` / `swiotlb=force` 都没有在 cmdline 里
- 快照里 `dmesg`：`software IO TLB: mapped [mem 0x76000000-0x7a000000] (64MB)`；debugfs `io_tlb_used=559`（该值为内核计数单位，本次未换算/未溯源；`io_tlb_used_hiwater=0`）。无错误日志，把它列为“待查小项”而非证据。

### E3. 日志里的 IOMMU/DMA/中断异常：0 条 fault，故障窗内 0 条相关消息

对 `kernel.jsonl.gz` 的 `MESSAGE` 字段做大小写不敏感匹配（Python 解析统计）：

- 匹配 `iommu|sysmmu|smmu` 共 75 行，全部是：

  - 启动期全局 `iommu:` 两行；
  - 显示 sysmmu（`13a00000` / `13a10000`）的 probe/attach/suspend/resume；
  - `13930000.decon: Adding to iommu group 0`；
  - `exynos7420-lpass-reset ... SYSMMU_AUD ctrl was 0x3, now 0x0`（音频 reset，一行）；
  - `DSH-DISP decon: ... sysmmu=...` 显示帧缓冲身份映射日志。
- `FAULT occurred` / `Unrecoverable System MMU` / `Unhandled interrupt bit` = **0**
- `DMA-API` / `swiotlb` / `page allocation failure` / `Out of memory` / `oom-kill` = **0**
- `page fault` = **0**
- `IRQ`/`interrupt` 相关行只有启动期（NR_IRQS、串口、pcieport AER IRQ 使能等）以及显示/触摸屏 EINT，故障窗（6500–6586 s）内没有新的 IRQ 行
- 故障窗内只有：`brcmf_msgbuf_query_dcmd: Timeout`（每 6 s，首条 mon=6544.03s / 14:01:15.087 UTC）、`g9209-volte/arris-ddns` 的周期失败、`exynos7420-pcie ... Wi-Fi loss ELBI ...`（mon=6586.2s）

对照 `previous-kernel.jsonl.gz`（同一 `#17` 的上一启动，12-13 10:27 起，运行 5513 s 后因 `cluster0-thermal critical` 硬件保护关机）：

- `iommu|sysmmu|smmu` 153 行，同样全是显示 sysmmu / 全局 iommu / LPASS 行；`FAULT occurred` = **0**
- `panfrost` GPU 自有 MMU 的 fault 行 **18 行**（`Unhandled Page fault in AS0/AS1` 2 行 + `js fault` 等），期间 **没有** 任何 brcmf timeout / link loss，WiFi 到关机前正常
- 这是一个现成的反例：GPU MMU 大量 fault 并不导致 WiFi 失联（GPU 是 panfrost 自带 MMU，不是 sysmmu，但足以说明“MMU fault 数量”本身与 WiFi 失联无相关性）

健康基线 `wifi-diagnostic-20261213-0641/after/pcie-close.jsonl.gz`（boot `d5482dac`）：

- 36 条样本，`gic == msi` 始终成立：t=5.85 s 时 79，t=10209.85 s 时 31758 → 平均 **3.10 IRQ/s**
- `special=0x60000`、`enSpecial=0`、`pulse=0`、`level=0x18`、`enLevel=2`、`ltssm=0x11` 全程不变

### E4. 设备中断拓扑：一个控制器一个 DW MSI 域；modem 完全独立

现实快照 `/proc/interrupts`（2026-12-14 12:42 UTC）：

```
 47:   80  0 12821  0 0 0 0 0  GIC-0  237 Level  exynos7420-pcie        (WiFi 父中断 = SPI 205)
 48:    0  0     0  0 0 0 0 0  DWPCI-MSI           0 Edge   PCIe PME, aerdrv, PCIe bwctrl
 50:    0  0     0  0 0 0 0 0  GIC-0  208 Level  13a00000.sysmmu          (显示 RO)
 51:    0  0     0  0 0 0 0 0  GIC-0  211 Level  13a10000.sysmmu          (显示 RW)
 58:   80  0 12821  0 0 0 0 0  DW-PCI-MSI-0000:01:00.0  0 Edge brcmf_pcie_intr
 81: 1143  0     0  0 0 0 0 0  GIC-0  250 Level  exynos7420-pcie         (modem 父中断 = SPI 218)
 82:    0  0     0  0 0 0 0 0  DWPCI-MSI           0 Edge   PCIe PME, aerdrv, PCIe bwctrl
 84-88: 0001:01:00.0 的 bhi/mhi 向量
```

- IRQ47 与 IRQ58 的计数在本次启动一直严格相等（80+12821）
- 当前运行态：`/proc/irq/47/effective_affinity_list = 2`；`/proc/irq/58/effective_affinity_list = 0-7`；`/proc/irq/48` 为 `0-7`；`/proc/irq/58/smp_affinity_list=0-7`（线程 `irq/58-brcmf_pcie_intr` 实际在 CPU6 跑过）；`/proc/irq/47,58/spurious` 全 0
- `/proc/interrupts` 里 CPU2 列非零的只有：`12: mct_tick2`、`47`、`58`；modem 的 81/85 在 CPU0
- 结论：除了 GIC 本身，WiFi 的 MSI 域与 modem/UFS/GPU/camera 都不共享；CPU2 上也没有别的设备 IRQ 与 WiFi 抢

### E5. 故障现场：IRQ 对同步冻结，modem 中断照常涨

来源：`wifi-incident-20261213-1806/summary.json`、`side.jsonl`、`watch.log`、`power-irq.log`、`tune.log`、`side-comparison.json`、`kernel.jsonl.gz`：

- 首次超时：mon=6544.03 s，`brcmf_msgbuf_query_dcmd: Timeout on response for query command`（14:01:15.087 UTC）
- 首次根 ID 全 1：mon=6586.20 s（14:01:57.262 UTC）；`summary.json.lastMSIReadNs=6539486153716`（6539.49 s），到首次根全 1 间隔 46.71 s
- `summary.json.postFaultSideband`：`gic=[154900,154900]`、`msi=[154900,154900]`；`side.jsonl` 在 t=21345.09 s 采样 5.75 s，`samples=24, transitions=0`，`gic/msi=154900` 不变（故障后至少 14759 s 内 0 增长）
- 同期 modem：`power-irq.log` 中 GIC 81 与 mhi 85 均为 63741，`watch.log` 62775，`tune.log` 64961 → 持续增长；UFS/其他设备无异常
- `/proc/irq/47/spurious` 与 `/proc/irq/58/spurious` 在故障后：`count 0, unhandled 0`（58 的 `last_unhandled 5317008 ms`）→ **没有** unhandled/spurious MSI 风暴
- `side.jsonl` / `side-comparison.json` 故障后 ELBI：`pulse=0x100`、`level=0x18`、`special=0x2003c`、`enPulse=0`、`enLevel=2`、`enSpecial=1`、`ltssm=0x11`、`dstate=0`；健康基线为 `pulse=0`、`level=0x18`、`special=0x60000`、`enSpecial=0`
  - `level=0x18` 两次相同，bit1（`IRQ_MSI_ENABLE`/MSI pending）为 0 → 故障后控制器**没有待处理的 MSI**
  - `special bit2`（link-down 指示）在故障后置位（0x2003c = bits 2,3,4,5,17）
  - `enSpecial` 由 0 变 1 的原因未知（本树源码运行期没有写 0x014 的代码；不排除控制器在异常状态改写或采样时序差别），只记录、不当前提
- `tune.log` 故障后仍显示：`47`/`58` 计数 154820（+CPU0 80 = 154900）；modem 从 62539 增至 64961
- 时间关系：`lastMSIRead=6539.49 s` → 首次固件超时 6544.03 s → 根 ID 全 1 / ELBI 快照 6586.20 s。三者相隔仅 ~47 s，且该窗口内没有新的 IOMMU/DMA/IRQ 日志

### E6. 本次启动/健康基线再次验证 `gic == msi`

- 本次启动多次快照：`47: 80 0 3665` 与 `58: 80 0 3665`；`47: 80 0 6431` 与 `58: 80 0 6431`；`47: 80 0 12821` 与 `58: 80 0 12821`，每次 1:1
- 健康基线 boot 10209 s：`gic=msi=31758`
- 含义：IRQ47 的每一次触发都对应一次 MSI 向量派发（没有纯 INTx/PME 触发，没有 MSI pending 未派发）；反过来，IRQ58 的每一次请求都源于一次 MSI。两者同时冻结 ⇔ 控制器没有收到/没有产生 MSI（或控制器内部 MSI 状态机随 DBI/AXI 域一起死了），而不是子中断或 CPU 调度单独丢事件

### E7. 故障瞬间的 DBI 读路径

- `exynos7420_pcie_rd_own_conf()` 通过 `dw_pcie_read_dbi()` 读控制器自己的 DBI（不是走 PCIe 链路）；根端口 vendor/device 读回 `0xffffffff` 说明 **控制器自己的 DBI 从 APB/AXI 侧读不到**（或读总线返回全 1）
- 同一时刻 ELBI（0x15660000）仍可读、gates（0x156e0000）可读且门控位全开（`side.jsonl`/`tune.log`）→ 整个 PCIe 控制器/FSYS1 没有整体掉电或整体时钟关断，失效点更窄（DBI/AXI 从口、core clock 或控制器内部状态机）
- 驱动读 DBI 时持 `raw_spin_lock_irqsave(&dbi_lock)`，并做 `APP_REQ_EXIT_L1` 软件握手（`pci-exynos7420.c:231-258`）；若持锁者卡死，别的 CPU 的 config 读会**阻塞**，而不是**返回 0xffffffff**。这进一步排除“CPU2 卡死/调度延迟”作为全 1 的直接解释

### E8. 现实快照静态配置（只读）

- `/proc/cmdline`：`... loglevel=8 panic=10 clocksource=arch_sys_counter rcu_cpu_stall_suppress=1 rcupdate.rcu_cpu_stall_suppress=1 ... clk_ignore_unused pd_ignore_unused deferred_probe_timeout=0 rodata=off keep_bootcon mitigations=off nokaslr kpti=off log_buf_len=4M`（没有 `pci=noaer`、`pci=nomsi`、`swiotlb=force`）
- `0000:00:00.0` 与 `0000:01:00.0` 的 `power_state=D0`、runtime_status=`active`；`current_link_speed=2.5 GT/s`、`current_link_width=1`；AER correctable 全 0
- `/sys/module/brcmfmac/parameters`：`alternative_fw_path`、`debug`、`roamoff`
- `/sys/bus/pci/devices/0000:01:00.0/msi_irqs/58 -> msi`；根端口目录下没有 `msi_irqs`（MSI  capability 被 `use_imsi_rx` 移除）

---

## 3. 源码路径分析

### 3.1 设备树

| 位置 | 内容 |
|---|---|
| `arch/arm64/boot/dts/exynos/exynos7420-zeroflte.dts:1525-1585` | WiFi `pcie@157b0000`：`interrupts = <GIC_SPI 205 ...>`（:1543）、`dma-ranges` 4 GiB 恒等（:1547）、`clocks` 由 `fsys1_aclk200/fsys1_phy/fsys1_phy26m` 固定桩提供；**没有** `iommus` / `msi-parent` / `msi-map` |
| `exynos7420-zeroflte.dts:2216-2260` | modem `pcie@155c0000`：`samsung,ch-num=<0>`、`interrupts=<GIC_SPI 218>`（:2236）、`dma-ranges` 0..2 GiB（:2240）；同样没有 iommu/msi 属性 |
| `arch/arm64/boot/dts/exynos/exynos7.dtsi:955-989` | 仅两个 sysmmu 节点（`13a00000` RO / `13a10000` RW，均为 display），`decon` 的 `iommus` 引用它们（:989）；没有 PCIe sysmmu 节点 |

> 命名提醒：任务描述里的“PCIe0 = WiFi”是物理通道习惯叫法；源码/DT 里 WiFi 是 `pcie1@157b0000`（驱动 `ch_num=1`），modem 才是 `pcie0@155c0000`。

### 3.2 PCIe host 驱动（`drivers/pci/controller/dwc/pci-exynos7420.c`，919 行）

- DBI 访问：`exynos7420_pcie_read_dbi()` :231-243（`raw_spin_lock_irqsave(dbi_lock)` → `dbi_prepare` → `dw_pcie_read` → restore）；`dbi_prepare()` :218-229 写 `APP_REQ_EXIT_L1` / `APP_REQ_EXIT_L1_MODE`
- 根端口 config 读：`exynos7420_pcie_rd_own_conf()` :261-274 → 直接读 DBI；根 ID 全 1 的含义由此而来
- 链接：`start_link()` :305-323；`stop_link()` :325-330（只写 `APP_LTSSM_ENABLE=0`）；`link_up()` :295-303 读 ELBI `RDLH_LINKUP` 低 5 位判断 0x0d..0x15
- 时钟门控：`gates_set()` :336-447（ch1 的 ACLK/PCLK/SCLK11/12/13 掩码在 :95-103）；`#17/#18` 均通过外部调优把 `l1_aspm=0`、`clkpm=0`、两端 `power/control=on`
- 中断拓扑：
  - `host_init()` :656-660：`IRQ_EN_PULSE=0`、`IRQ_EN_LEVEL=EXYNOS7420_PCIE_IRQ_MSI_ENABLE(BIT(1))`、`IRQ_EN_SPECIAL=0`
  - `probe()` :822-825 取 DT 第 0 个中断（SPI 205 → virq 47）作为 `pp->irq`；:858-859 `devm_request_irq(..., IRQF_SHARED, "exynos7420-pcie", ep)`
  - :863-864 明确 `pp->msi_irq[0] = -ENODEV`（不走 chained MSI handler，由 ELBI handler 自己派发）
  - `exynos7420_pcie_irq_handler()` :552-591：先 W1C `PULSE/LEVEL/SPECIAL`，再在 `pp->use_imsi_rx && pp->msi_irq_domain` 时循环调用 `dw_handle_msi_irq(pp)`，并读 ELBI `IRQ_LEVEL` 判断是否还有 MSI pending（循环上限 64 次）
- `pci-exynos7420.c:908-915` 的 `platform_driver` **没有 .pm / .runtime_suspend / .suspend 回调**；`pp->use_imsi_rx` 由 DW 核心自动置位（见 3.3）；调优脚本把两端 `power/control=on` 后，控制器自身不会 runtime suspend
- `#ifdef` / 自定义补丁说明：`patches/peripheral/0002-g9209-wifi-link-event.patch` 增加 linkdown 监控（使能 `IRQ_EN_LEVEL bit4` 并在 handler 打印 `Wi-Fi link event`）；`0004-g9209-wifi-first-bad-id.patch` 在根 DBI 全 1 时打印 `Wi-Fi loss ELBI ...`；`0008-g9209-wifi-timeout-link.patch` 再把它改成超时路径的 snapshot。`#17` 启动日志里没有 `Wi-Fi link monitor`，说明这些补丁中至少 0002 未进该镜像（因此“无 LINK_DOWN 日志”是未使能，而非没有事件）

### 3.3 DesignWare iMSI-RX（`drivers/pci/controller/dwc/pcie-designware-host.c`）

- `dw_pcie_host_init()` :590-593：
  `pp->use_imsi_rx = !(pp->ops->msi_init || of_property_present(np,"msi-parent") || of_property_present(np,"msi-map"))`
  → exynos7420 ops 没有 `msi_init`，DT 也没有 msi 属性，所以 **强制走 iMSI-RX**（控制器内置 MSI 接收器）
- `dw_pcie_msi_host_init()` :310-394：
  - :367-377 `if (!(pp->cfg0_base & GENMASK_ULL(63,32))) pp->msi_data = pp->cfg0_base;`
  - WiFi 的 `cfg0_base = 0x1c000000`（`/proc/iomem` 的 `157b0000.pcie config`）→ MSI target 就是 config 窗口地址；按 DWC databook，iMSI-RX 会在内部截获目标为 `MSI_CTRL_ADDR` 的 MWr TLP，不落到 AXI 总线，因此**这条路没有 DMA 内存、也不经过 IOMMU**
- `dw_pci_setup_msi_msg()` :104-115：`msg->address = pp->msi_data`，`msg->data = d->hwirq`（brcmf 单向量 hwirq=0）
- 域创建：`dw_pcie_allocate_msi_domains()` :210-228，:220 `msi_create_parent_irq_domain(&info, &dw_pcie_msi_parent_ops)`，`info.fwnode = dev_fwnode(pci->dev)` → **每个控制器实例一个独立域**（WiFi 与 modem 不共享）
- 派发：`dw_handle_msi_irq()` :68-90，:80 从 DBI 读 `PCIE_MSI_INTR0_STATUS`（0x830），对每个置位调用 `generic_handle_demux_domain_irq(pp->msi_irq_domain, ...)`；ack 是 :145-158 写 DBI `PCIE_MSI_INTR0_STATUS` bit（`dw_pci_bottom_ack`）
- `dw_pcie_setup_rc()` :1192-1196：`use_imsi_rx` 且未保留时移除根端口的 MSI/MSI-X capability（根端口改为走同一 controller MSI 域的 `DWPCI-MSI` 向量，即 IRQ48）→ **AER/PME/bwctrl 与 WiFi 共享同一条 ELBI→dw_handle_msi_irq 派发路径**

要点：故障后 `IRQ_LEVEL` bit1=0 且 `IRQ47/48/58` 都不涨，说明“待处理的 MSI 事件”为 0；如果只是 GIC/CPU2 投递被饿，`IRQ_LEVEL bit1` 应当仍为 1（DW core 的 MSI status 也应在 `0x830` 保持置位直到 ack）。这两点都不支持“中断被投递层丢掉”。

### 3.4 exynos-iommu（`drivers/iommu/exynos-iommu.c`）

- `struct exynos_iommu_domain` :258-266：每个 domain 自带 `sysmmu_pte_t *pgtable` / `lv2entcnt`，并持 `domain->lock` / `pgtablelock`；不是全局共享页表
- `exynos_iommu_domain_alloc_paging()` :1040-1065：每次 alloc 一个新的 16 KiB L1 页表；`exynos_iommu_attach_device()` :1185-1210：逐个把 master 的 sysmmu 挂到该 domain 并写 `data->pgtable = pagetable`
- 故障中断 `exynos_sysmmu_irq()` :622-664：打印 `FAULT occurred at ...`，`report_iommu_fault()` → 若返回非 0 打印 `Unrecoverable System MMU Fault! (ignored)`；日志中这类行 0 条
- probe 匹配 :1010-1016（`samsung,exynos7420-sysmmu`、`samsung,exynos-sysmmu`）；本机唯二匹配的是 display 的 13a00000/13a10000
- 结论：其他设备即使有 IOMMU，也各自持页表/lock；PCIe 根本没有 sysmmu 客户端引用，所以没有“共享 IOMMU 域 / 共享页表 / 共享 iova allocator / TLB 压力”这条传导链

### 3.5 brcmfmac 的 DMA / 中断路径

`drivers/net/wireless/broadcom/brcm80211/brcmfmac/pcie.c`（2799 行）与 `msgbuf.c`：

- DMA 初始化（probe 一次性分配）：
  - `brcmf_pcie_init_dmabuffer_for_device()` :1109-1128，`dma_alloc_coherent(..., GFP_KERNEL)`（:1116），把 DMA 地址写入端点 TCM
  - 各 ring 在 `brcmf_pcie_alloc_dma_and_ring()` :1131-1176 建立；`idxbuf` :1257；scratch 区 :1409/:1426 也是 `dma_alloc_coherent`
  - `pci_set_master(pdev)` 在 probe 的 `brcmf_pcie_get_resource()` :1801
- 运行热路径：`brcmf_msgbuf_alloc_pktid()`（`msgbuf.c:320-336`）用 `dma_map_single()` 映射每个 skb（:330）；`dma_alloc_coherent()` 只在初始化/重建时出现（`msgbuf.c:621` 为 rx 数据缓冲）
- 中断：`brcmf_pcie_request_irq()` :968-984
  - `pci_enable_msi(pdev)`（强制单 MSI；硬件为 14e4:43e9，`msi_irqs/58 -> msi`）
  - `request_threaded_irq(pdev->irq, brcmf_pcie_quick_check_isr, brcmf_pcie_isr_thread, IRQF_SHARED, "brcmf_pcie_intr", devinfo)`（:978-981）
  - 主 handler `brcmf_pcie_quick_check_isr()` :928-938：读 mailboxint，非 0 则 disable 设备侧 mailboxmask 并唤醒线程；线程 `brcmf_pcie_isr_thread()` :941-965：读并 W1C mailboxint、处理 mb data/msgbuf、重新 enable
  - 设备侧 `intr_disable/enable` 只操作 endpoint 的 `mailboxmask`，不影响 PCIe MSI 使能；线程若饿死会停止后续 mailbox 中断，但 root DBI 仍应可读 → **“线程被饿死”不足以解释 root DBI 全 1**
- PM：`.suspend = brcmf_pcie_pm_enter_D3`、`.resume = brcmf_pcie_pm_leave_D3`（:2712-2716、:2776-2785）；`pci_driver` 没有 `.err_handler`（AER 发生时不调用 brcmf 的恢复钩子）
- brcmf 的 DMA 分配与 zram/UFS 不共享任何 iova/domain；分配量在 probe 已固定（ring/idx/scratch），运行期只有 skb 的 direct map；日志里 `dma_map_single failed` 0 条

### 3.6 其它

- `CONFIG_PCIEAER`/pcieport 的 IRQ48 走 iMSI-RX 已在 E4/3.3 说明；这解释了“无 AER”为何不足以作为反证
- `pci-exynos7420.c:65-72` 定义 `EXYNOS7420_PCIE_IRQ_SPECIAL` 各 bit；`IRQ_SPECIAL bit2` = `EXYNOS7420_PCIE_IRQ_LINK_DOWN`，`IRQ_EN_LEVEL bit4` = `LINKDOWN_ENABLE`（:71）
- `g9209-pcie-trace.py` 的 `interrupts()` 分别按 `DW-PCI-MSI-0000:01:00.0/brcmf` 和 `exynos7420-pcie/237` 统计，得到的 `msi/gic` 与 E5/E6 一致；`/proc/irq/58` 的 `effective_affinity_list=0-7` 与 `tune` 脚本只写 IRQ47 相符

---

## 4. “别的设备的 DMA/IOMMU 活动会不会影响 PCIe0”逐条回答

1. **共享 iova allocator？** 不会。PCIe 没有 `iommu_group`，DMA 是 `dma-direct`（32-bit mask + 4 GiB identity `dma-ranges`）；exynos-iommu 的 domain/页表按 domain 独立。zram 本身不做 DMA；UFS/USB 的 DMA 也是各自设备的 direct DMA。
2. **SMMU 页表 / TLB 压力？** 不成立。内核没有给 PCIe 挂 sysmmu（DT 无 `iommus`，启动日志只 probe 了两个 display sysmmu）；整个调查窗口与历史窗口里 sysmmu fault = 0。
3. **中断线程亲和性（曾把 brcmf MSI 调到 CPU 2）？** 实情是 `g9209-wifi-pcie-tune.sh` 写的是 **IRQ47（GIC hwirq 237 / SPI 205）** 的 `smp_affinity_list=2`；因为 IRQ58 是这个父中断 handler 内同步 demux 出来的子中断，其计数天然也在 CPU2 增加；IRQ58 本身仍为 0-7（线程可迁移，快照里线程也在 CPU6 跑过）。CPU2 上除 `mct_tick2` 外没有别的设备 IRQ。若 CPU2 被用户态占满，硬中断仍可抢占、ELBI level 会保持 pending；只有内核在 CPU2 上长时间关中断才可能拖住硬中断，而这会表现为“pending bit=1 / IRQ 计数稍后补上”，与实测的 `IRQ_LEVEL bit1=0`、`root DBI=ffffffff` 不符。**该机制不足以解释全 1**；是否影响“首次超时提前”未定，可做实验 1。
4. **共享 IRQ domain / msi domain？** 仅 GIC 公共向量域；每个 DW 控制器用 `msi_create_parent_irq_domain` + 自己的 fwnode 建独立 MSI 域（WiFi 的 IRQ47/58，modem 的 IRQ81/85，互不相干；root port 的 AER/PME IRQ48 与 WiFi 端点共享的是同一控制器内部的 iMSI-RX 派发函数，不是与其他外设共享）。

---

## 5. 控制变量实验（2 个必做 + 1 个故障触发判别；本次只写方案，不执行）

> 以下实验都要求先把现有哨兵 `g9209-pcie-watch`（250 ms 粒度）和 `g9209-pcie-trace.py`（ELBI/IRQ 采样）打开，所有实验都在 `#18` 同一镜像、同一 DTB 下进行；每次只改一个变量，并保留上电/重启记录。

### 实验 1：IRQ47 亲和性 / CPU2 饱和度 A/B（区分“中断投递/CPU 饥饿” vs “控制器先死”）

- **变量**
  - A：`irq47.smp_affinity_list = 2`、CPU2 空载（现行配置）
  - B：`irq47.smp_affinity_list = 0-7`、CPU2 空载
  - C：`irq47.smp_affinity_list = 2` + CPU2 跑 100% 用户态负载（`taskset -c 2 nice -n -10 stress-ng --cpu 1 --cpu-load 100 --timeout 0`）；可选只做短时验证
  - 可选 D：`irq47.smp_affinity_list = 0-7` + CPU2 同样满载
- **控制量**：WiFi 流量固定（例如 `iperf3 -c <gw> -t 1800 -b 50M` / ping 1 Hz）；`l1_aspm=0`、`clkpm=0`、两端 `power/control=on` 不变；桌面/相机状态固定；每次只切换 `smp_affinity_list` 一个变量。
- **观测**：`/proc/interrupts` 47/48/58、`spurious/unhandled`、`g9209-pcie-trace.py` 的 `gic/msi/level/pulse/special/enLevel`、根/端点 config ID（250 ms 哨兵）、`brcmf` 超时时间、CPU2 利用率；总计录 12–24 h/臂（先跑 6 h pilot），交替 A/B 以排除时间漂移。
- **可证伪判据**：
  - H(CPU2/投递)成立 ⇒ 在 A/C 下出现超时/IRQ 变慢时，ELBI `IRQ_LEVEL bit1=1`（有 pending MSI）、把 IRQ47 改到 0-7 或撤掉 CPU2 负载后计数会“补齐”、WiFi 恢复，且**根 ID 始终可读**。
  - H(控制器上游失效)成立 ⇒ 出现故障时 `IRQ_LEVEL bit1=0`、根 ID `ffffffff`、改亲和性/撤负载后计数不动、只能重启恢复（实测已如此）。
  - 若 B 在 ≥2× 已观测最长复现时间（当前最长约 6544 s，取 ≥ 6–12 h）内无故障，而 A/C 复现，则支持 CPU2/亲和性有贡献；若 B 也复现，则 CPU2 因素被排除贡献。
- **回滚**：`echo 0-7 > /proc/irq/47/smp_affinity_list`；`pkill stress-ng`；重新 `echo 2 > ...`（或交给开机 tune 脚本）；无需重启。

### 实验 2：DMA / IOMMU 负载解耦（验证“别的设备 DMA/IOMMU 压力 → PCIe”）

- **变量**（同一 WiFi 流量/桌面，改变非 PCIe 设备的 DMA/IOMMU 活动）
  - A：WiFi 保持连接但**不发流量**；同时跑重 DMA/IOMMU/AXI 负载：显示/GPU（panfrost）持续渲染、相机（CSIS/FLITE）预览、zram/内存压力（`stress-ng --vm 4 --vm-bytes 2G`）与 UFS 大文件读写（`dd if=/dev/zero of=/sda20/tmp ... bs=1M`，控制剩余空间）—— 2 h 负载 + 12 h 观察
  - B：A 的重负载 + WiFi 流量（`iperf3`）
  - C：无重负载 + WiFi 流量（对照）
- **观测**：sysmmu IRQ50/51 计数、`dmesg | grep -E "FAULT occurred|Unrecoverable System MMU"`、`/sys/kernel/iommu_groups/` 内容、`/proc/interrupts` 47/48/58 与 modem 81/85、`io_tlb_used`/`hiwater`、UFS `iostat`、zram `mm_stat`、panfrost fault、config ID/ELBI 快照。
- **可证伪判据**：
  - 若 H(共享 IOMMU/DMA 资源) 成立 ⇒ A/B 的故障率显著高于 C，且故障与 sysmmu IRQ50/51 增长、sysmmu fault 或 swiotlb/iova 分配错误同时出现。
  - 若 C 发生失联而 sysmmu 计数始终 0、无 IOMMU/DMA 错误，或 A/B 在 2× 复现时间内无故障 → 否定“IOMMU/DMA 负载 → WiFi”的直接因果；历史已有支持：上一启动 18 次 panfrost fault 时 WiFi 正常。
  - 若 A 单独能诱发故障但 sysmmu 仍 0 → 说明是 SoC 层面（供电/时钟/带宽）而非 IOMMU/iova 路径，转 D 轴。
- **耗时**：每臂 12–24 h 或直到故障；4 臂共约 2–4 天（可先 2 h 重负载短跑验证无立即可见异常）。
- **回滚**：停止 stress/相机/GPU 负载；删除临时大文件；无需重启。

### 实验 3（故障触发，零额外负载）：待处理 MSI 与亲和性“冲洗”判别

- 现有 `g9209-pcie-watch.sh` 一旦检测到根/端点 ID `ffffffff`（P 状态），立即（用 root 只读采样 + 一次受控可逆的亲和性写）：
  1. 读并按顺序记录：`/proc/interrupts`（47/48/58/81/85）、`/proc/irq/{47,58}/spurious`、ELBI `level/special/pulse/enLevel/enSpecial`、根/端点 config ID（重复 2 次，间隔 250 ms）、`dmesg` 尾部；
  2. 把 `/proc/irq/47/smp_affinity_list` 从 `2` 改 `0-7`，等 500 ms，再读计数；
  3. 还原 `2`（避免破坏后续对照）。
- **判据**：
  - 若“中断投递/CPU2 饥饿”成立 ⇒ 第 1 步出现 `IRQ_LEVEL bit1=1` 或 58 的 pending；第 2 步后 IRQ47/58 计数跳变；根 ID 仍为 `a574144d`；无需重启可恢复。
  - 若“控制器上游（DBI/AXI/链路/供电）”失效 ⇒ 第 1 步 `IRQ_LEVEL bit1=0`、根 ID `ffffffff`；第 2 步计数不变；只能重启（即当前已见的签名）。
- **成本**：每次故障 1 次脚本执行；对内核与负载零改动；属于“下一次自然复现时顺手取证”，比长时间 A/B 更快给出分界。回滚：亲和性还原为 2；对其他 sysfs 零写入。

---

## 6. 本次只读复现命令（可原样再跑）

```bash
# 1) /proc/interrupts 与亲和性（只读）
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@192.168.5.34 '
  grep -E "brcmf_pcie_intr|exynos7420-pcie|DW-PCI-MSI|DWPCI-MSI|sysmmu" /proc/interrupts
  for i in 47 48 58; do echo -n "irq$i eff="; cat /proc/irq/$i/effective_affinity_list; done
  cat /proc/irq/47/spurious; cat /proc/irq/58/spurious
  ls /sys/kernel/iommu_groups/0/devices
  ls /sys/bus/pci/devices/0000:01:00.0/iommu_group /sys/bus/pci/devices/0000:00:00.0/iommu_group
  cat /sys/bus/pci/devices/0000:01:00.0/dma_mask_bits
  ls /sys/bus/pci/devices/0000:01:00.0/msi_irqs
  grep -E "System RAM|pcie|sysmmu|config" /proc/iomem
  dmesg | grep -iE "iommu|swiotlb|fault|MSI"'
```

```python
# 2) 日志统计（对 wifi-incident-20261213-1806 目录）
import gzip, json, re
f = "kernel.jsonl.gz"
pat = re.compile(r"iommu|sysmmu|smmu|FAULT occurred|DMA-API|swiotlb|page fault", re.I)
for line in gzip.open(f, "rt", errors="replace"):
    o = json.loads(line); m = o.get("MESSAGE", "")
    if pat.search(m):
        print(o.get("__MONOTONIC_TIMESTAMP"), m[:200])
```

期望输出：只有启动/显示 sysmmu 行，无 `FAULT occurred`、无 `DMA-API`、无 `swiotlb`、无故障窗内的 IOMMU 行；`iommu_groups/0/devices` 仅 `13930000.decon`；`dma_mask_bits` 为 `32`。

---

## 7. 未决与限制

- 本次只读快照在一台刚重启的 `#18` 上采集（uptime 3–7 min），未复核故障现场；故障数值均来自 `wifi-incident-20261213-1806` 的 `#17` 日志与 `#18` 重建后的既有 dump。
- `enSpecial` 由 0→1、`pulse=0x100` 的写入者/时序未定；没有连续前后样本，未定序。
- `io_tlb_used=559` 的来源未查（RAM 全在 4 GiB 内，正常 PCIe 不该 bounce；不排除某设备有受限 mask/特殊 API）；无错误，暂不作相关性结论。
- “root DBI 全 1”指向控制器 DBI/AXI 域而非中断投递；但 DBI/AXI 为什么先死（供电、CMU_FSYS1 门控、Q-channel、AFI 互连、PCIe core 内部状态）不在 C 轴证据内，需 D 轴/后续实验。
- 所有 A/B 均为方案，未在本轮执行。
