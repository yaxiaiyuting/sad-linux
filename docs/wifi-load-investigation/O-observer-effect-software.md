# O · 观测副作用 / 软件嫌疑（1 Hz 哨兵 v2、#19 补丁）

- 调查对象：2026-12-14 22:29:44 CST（uptime **2536.793447 s**），内核 #19
  （`7.4.0-rc5-dirty-camera`，boot `62f90a47-97b9-4f16-b7ff-34f334e4572e`）。
- 现场目录：`/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`
  （下文 `INC/`；行号均 1-based）。
- 源码：`/tmp/g9209-net18.BwbPtwwZ/linux/`（#19 树）；补丁 `patches/peripheral/0009-*.patch`；
  原厂对照：`基带-modem/evidence/ref-TeamNexus-pci-exynos.c`。
- 只读：未写 `/dev/mem`、未写 `/sys`、未改源码、未重启手机。本文所有新结论都来自静态源码 +
  已有现场文件。

## 0. 结论摘要

| 问题 | 结论 | 关键依据 |
| --- | --- | --- |
| `/dev/mem` 只读的 34 个 MMIO 读会不会直接改硬件状态 | **否（未见 read-to-clear / 读触发）**。ELBI 中断状态是写 1 清零（W1C），原厂和主线都是"读后写回同一值清零"；PHY/TOPC/门控/PMU/SYSREG 读的都是只读状态字或普通控制字的回读 | 哨兵 v2 `tools/g9209-wifi-sentry2.py:117-125`（`O_RDONLY`/`PROT_READ`）；原厂 `ref-TeamNexus-pci-exynos.c:698-720`（读 IRQ_PULSE/LEVEL/SPECIAL 后写回）；原厂轮询 `:329-351`；#19 树 handler `:944-963` |
| sysfs config 1 Hz 读的副作用 | **有真实副作用，但机制与任务书假设不同**：端点 `0000:01:00.0` 不走 `exynos7420_pcie_rd_own_conf`，而走 `dw_child_pcie_ops → dw_pcie_rd_other_conf → 编程 iATU + config 窗口`。因为 iATU 非 unroll、且每个 ATU 访问都经 7420 的 `write_dbi/read_dbi` 包装做 ELBI 握手，**一次 4 字节 config 读约触发 64–72 次 ELBI 写（16–18 次 DBI 事务）**，不是 4 次 ELBI 写 + 1 次 DBI 读 | `pcie-designware-host.c:543`（`child_ops`）、`:731-769`（map_bus）、`:797-821`（rd_other_conf）；`probe.c:1226-1228`；`pcie-designware.c:435-479`、`:533-610`；`pci-exynos7420.c:261-273,458-496`；`dmesg.txt:239`（`iATU: unroll F`） |
| 1 Hz config 读是否是本次 link-down 的触发源 | **未定（弱嫌疑）**。无已知"反复 forced L1-exit 导致掉链"案例；该握手是原厂 7420 访问 DBI 的规定动作，且内核每个 MSI 都自己在做；21:48–21:59 高频 DBI 读风暴未触发掉链。但静息期哨兵是 ELBI 握手的主要来源，慢性累积效应尚缺 A/B | 原厂 `:835-870`（7420 每次 own-conf 都写 0x040/0x0f4）；`pcie-designware-host.c:69-87`（每个 MSI 都读 DBI）；K 轴 §2.2；`samples2.log:3406-3407` |
| 哨兵 v2 是否是失联的必要条件 | **否**。#17 没有 v2、`IRQ_EN_LEVEL=2`（未开 linkdown 中断），同样出现 `special bit2 + DBI 全 1` 签名；#15 在 uptime 30.03 s 首次超时，早于哨兵开始采样 | `SM-G9209-WiFi失联-内核19现场捕捉-20261214.md` §4；`E-history-and-experiments.md:61-67`；`/tmp/wifi-phase4-facts.md:15-16` |
| `2536.79 s ≈ 2536 次采样` 的巧合 | **不成立**。本 boot 哨兵共 **2567 帧 / 2494.34 s**，首帧在 uptime **42.87 s**；link-down 前哨兵实际运行 **2493.9 s**。历史 7 个 uptime 中没有接近 2536 的值 | `INC/samples2.log:841-3407`；`K-trigger-hunt.md` §1/§4 |
| #19 补丁本身是否引起 link-down | **否**。开 `EN_LEVEL bit4` 原厂同款；`wifi_link_event()` 只在 `IRQ_SPECIAL[2]` 已由硬件置位后运行（事后）；快照只在首次读到全 1 或超时后；`topc` 仅 ioremap 后在故障快照里读。唯一副作用是事后 W1C 清掉 `special bit2` → 造成"假连接"（阶段三已定位） | 补丁 `0009-g9209-wifi19-link-event-snapshot.patch`；树 `pci-exynos7420.c:600-618,906-932,1074-1098,1178,1404`；原厂 `:399-402,689-691` |
| 2536.79 s 前后其它软件/PM | **未找到对齐事件**。`power_state=D0`、`runtime_status=active`、`runtime_suspended_time=0`；无 suspend/resume；dmesg 近窗只有 ~3.75 s 周期的 chatty 失败循环；最后健康帧 `ex1=0/exm=1` 稳态 | `INC/pcie.txt:1-3`；`INC/dmesg.txt:11338-11348`；`INC/samples2.log:3405-3407`；K 轴 §3 |
| 综合 | **观测/补丁没有直接致因证据；哨兵 v2 唯一值得继续排除的是 1 Hz 端点 config 读带来的高频 ELBI 握手（≈64–72 写/s，持续 2494 s）**。建议按 §4 做不读 config 的对照/剂量实验 | 全文 |

> 关键修正：任务书里"sysfs config 4 字节 → `exynos7420_pcie_rd_own_conf` → 4 次 ELBI 写 + 1 次 DBI 读"
> 是**根端口**路径（`0000:00:00.0/config`）。哨兵 v2 读的是**端点** `0000:01:00.0/config`
> （`tools/g9209-wifi-sentry2.py:54-55,128-136`），走的是 ATU 路径。真正做 4 次 ELBI 写 + 1 次
> DBI 读的是 v1 哨兵每 20 s 的 `setpci -s 0000:00:00.0 00.l`（`tools/g9209-wifi-sentry.sh:51-52,68-76`）。

---

## 1. 观测面盘点（哨兵 v2 每秒实际做了什么）

| 项目 | 频率 | 是否碰硬件 | 副作用面 |
| --- | --- | --- | --- |
| `/dev/mem` mmap：ELBI 16 个、gates 6 个、block/pmu/ppc 3 个、PHY 4 个、TOPC PLL 5 个 = **34 次读** | 1 Hz | 是（APB/CMU 读） | 读本身；见 §2 E1 |
| sysfs endpoint config 前 4 字节 | 1 Hz | 是：1 次 config 读 = 1 次 `pci_config_pm_runtime_get/put` + iATU 重编程 + 生成 1 个 CFG0 TLP | 见 §2 E2；每次约 64–72 次 ELBI 写 |
| `/proc/interrupts`、`operstate`、`dmesg`（每 5 s 一次子进程） | 1 Hz / 0.2 Hz | 否（dmesg 只读内核日志环） | 无 PCIe 访问 |
| 追加 `samples2.log`（~0.5 KB/s） | 1 Hz | 否 | 极小的 UFS 写；阶段一 B 轴已证伪 UFS 负载路径 |
| 触发时 `evidence()` 快照 | 仅触发后 | 会再次读 config（全量） | 发生在 link-down 之后，不影响本次因果 |

哨兵代码 `tools/g9209-wifi-sentry2.py`：窗口/寄存器表 `:58-99`，TOPC PLL `:102-108`，
`/dev/mem` 只读映射 `:117-125`，`read_cfg_id()` `:128-136`，采集循环 `:189-210`，主循环 `:364-404`。

---

## 2. 证据

### E1 · MMIO 读没有 read-to-clear / 读触发语义

1. **哨兵只读，不写**：`os.open("/dev/mem", os.O_RDONLY)` + `mmap(..., PROT_READ)` +
   `struct.unpack_from`（`tools/g9209-wifi-sentry2.py:117-126`）。没有任何 `/dev/mem` 写路径。
2. **ELBI 中断状态是 W1C，不是读清**：原厂 `exynos_pcie_clear_irq_pulse()` 的写法是
   `val=readl(IRQ_PULSE); writel(val, IRQ_PULSE);`
   `val=readl(IRQ_LEVEL); writel(val, IRQ_LEVEL);`
   `val=readl(IRQ_SPECIAL); writel(val, IRQ_SPECIAL);`
   （`ref-TeamNexus-pci-exynos.c:698-720`）。原厂在 link 训练等待中反复读 `IRQ_LEVEL & 0x10`
   （`:329-351`），说明读不会消耗该位；否则原厂自己的轮询和中断处理会互相破坏。
   主线 #19 的 handler 同样是读 `IRQ_LEVEL/IRQ_SPECIAL`，稍后 `writel(level,...)`、
   `writel(val,...)` 清零（`pci-exynos7420.c:944-963`）。
3. **其余 30+ 个寄存器**都是控制字的回读或状态字：
   - ELBI `APP_LTSSM_ENABLE(0x02c)`、`APP_REQ_EXIT_L1(0x040)`、`APP_REQ_EXIT_L1_MODE(0x0f4)`、
     `CORE_RESETN_DISABLE(0x0f0)`、`PCS_G_RST(0x130)`、`PMA_INIT_RST(0x134)`：控制位回读；
   - `RDLH_LINKUP(0x074)`、`DSTATE(0x088)`、`SLV_AWMISC/ARMISC(0x11c/0x120)`：只读状态；
   - PHY `0x010/0x054/0x138/0x13c`：分别是 CAL 配置字 `0x90`、`PWR_CTRL`、`PMA_CTRL0/1`；
     G 轴已核对 67 个 CAL 配置字与表完全一致，`0x010` 不是 lock 位，驱动自己也只读写这些字
     （`G-phy-power.md:101,195-203,231`；`pci-exynos7420.c:819-880`）；
   - `gates(0x156e0000)` 是 CMU_FSYS1 门控位、`block(0x1005265c)` 是 SYSREG 控制字、
     `pmu(0x105c071c)` 是 PMU 控制字、`phy_pcs(0x156f00e4)` 是 PCS 配置/状态；
   - `TOPC PLL CON0(0x10570100/110/120/130/140)` 只取 bit29 lock（`pci-exynos7420.c:1170-1178` 的注释与
     快照读法）；读 PLL 控制/状态字不会改 PLL。
4. **实测**：这些读在 #19 boot 持续 2567 帧、无 SError/Oops、无读挂起，ELBI/门控/PLL 读值在第 3406 帧
   仍全部正常（`INC/samples2.log:3406`）；G 轴在 #18 的只读基线也读同一批寄存器并得到正常值
   （`G-phy-power.md:195-203`）；#18 的 13.2 h 无故障 boot 只证明系统可长跑
   （`E-history-and-experiments.md:94`），不是同一批哨兵读的长跑对照。
5. **评级**：`/dev/mem` 读本身造成 link-down 的假设——**证伪**（软件语义层）。

### E2 · 端点 sysfs config 读的真实路径与开销（修正任务书前提）

1. **端点不走 own-conf**：`dw_pcie_host_init()` 对非 ECAM 端口设置
   `pp->bridge->ops = &dw_pcie_ops; pp->bridge->child_ops = &dw_child_pcie_ops;`
   （`pcie-designware-host.c:538-544`）。子总线创建时优先继承 `host->child_ops`
   （`drivers/pci/probe.c:1226-1228`）。所以 `0000:01:00.0`（bus 1）的 config 读写用
   `dw_child_pcie_ops`（`pcie-designware-host.c:849-853`）：
   `dw_pcie_rd_other_conf` → `dw_pcie_read_cfg_id` → `pci_generic_config_read` →
   `dw_pcie_other_conf_map_bus`（`:731-769`）→ `dw_pcie_link_up`（读 ELBI 0x074，无副作用）
   → `dw_pcie_prog_outbound_atu()`（`:764`）。只读根端口 `0000:00:00.0` 才走
   `exynos7420_pcie_rd_own_conf()`（`pci-exynos7420.c:606-619`）。
2. **每次 config 读的 ELBI 握手次数**：
   - `dw_pcie_iatu_detect()` 日志 `iATU: unroll F, 3 ob, 5 ib...`（`INC/dmesg.txt:239`），
     所以 `dw_pcie_select_atu()` 每次都先 `dw_pcie_writel_dbi(IATU_VIEWPORT, ...)`
     （`pcie-designware.c:435-443`）；
   - `dw_pcie_prog_outbound_atu()` 依次写 7 个（DWC ≥4.60A 再多 `ATU_UPPER_LIMIT` 1 个）ATU 寄存器，
     再读 1 次 `ATU_REGION_CTRL2` 轮询（`:533-610`）；每次 ATU 写/读经
     `dw_pcie_writel_atu/readl_atu` 走 `pci->ops->write_dbi/read_dbi`（`:445-479`）；
   - 7420 的 `write_dbi/read_dbi` 每次都 `dbi_prepare(true)`（写 `0x040=1, 0x0f4=0`）+
     访问 + `dbi_prepare(false)`（写 `0x0f4=1, 0x040=0`）（`pci-exynos7420.c:261-273,458-496`），
     即**每个 DBI 事务 4 次 ELBI 写**；
   - 合计：ATU 写 7–8 ×（viewport + 寄存器）= 14–16 次 `write_dbi`，加轮询（1 次 viewport 写 +
     1 次 `read_dbi`）→ **15–17 次 write_dbi + 1 次 read_dbi = 16–18 个 DBI 事务 → 64–72 次 ELBI 写/次 config 读**。
3. **原厂同款**：原厂 7420 的 `exynos_pcie_rd_own_conf()` / `wr_own_conf()` 在每次 DBI 访问前后
   写 `0x040/0x0f4`（`ref-TeamNexus-pci-exynos.c:835-870`），与主线一致；原厂也在 link up 后把
   `IRQ_EN_LEVEL |= IRQ_LINKDOWN_ENABLE`（`:399-402,689-691`）。所以"强制 L1-exit 切换"是这颗 SoC
   的正常 DBI 访问协议，不是我们发明的。**差异**：主线 #19 树把同样的握手挂在所有
   `read_dbi/write_dbi` 回调上，因此 iATU 寄存器访问、MSI 状态读也会逐事务握手（见下一段）；
   原厂证据文件只含 own-conf 包装，3.10 的 DWC/ATU 访问实现不在证据里，未确认原厂 ATU
   路径是否也逐个握手。若原厂只在 own-conf 层包裹，则主线对 iATU 的逐个握手是额外开销。
4. **内核本来就在高频做同样的握手**：每个 MSI 中断都会
   `dw_pcie_readl_dbi(PCIE_MSI_INTR0_STATUS)`（`pcie-designware-host.c:69-87`）→ 一次 DBI 读 = 4 次 ELBI 写。
   `INC/interrupts.txt` 的 IRQ47 计数 84242（`dmesg.txt:11344-11348` 时刻）；按 samples2 的
   `i47` 首尾 791→84242、2494.34 s 算平均 **33.5 次/s**；最后 15 s 仅 53 次（~3.5/s）。
   因此：
   - 全程平均：内核 MSI 路径 ≥4×33.5≈134 次 ELBI 写/s，哨兵 64–72/s（约为 MSI 基线的一半）；
   - 静息期（最后 15 s）：内核 ≥14 次/s，哨兵 64–72 次/s——**静息期哨兵的 ELBI 握手反而是主要来源**。
5. **没有发现"反复 forced L1-exit 导致 link-down"的机制/案例**：
   - DWC 的 `APP_REQ_EXIT_L1` 是给 core 的 L1 退出请求；本机 ASPM 已关（`l1_aspm=0`、`clkpm=0`，
     见 `INC/pcie.txt:8-9`；D 轴已核对 #18 硬件 LnkCtl=ASPM Disabled，L1SubCtl1 全关），
     正常情况下链路并不在 L1，该位不会产生链路级动作。
   - 21:48:57–21:57:22 我们做过 DBI 读风暴实验，samples2 有 120 帧 `ex1=1`、51 帧 `exm=0`
     （`samples2.log:889-950,1234,1317-1406`，K 轴 §2.2），当时**没有** link-down；故障发生在
     32 min 后的静息期。
   - 反向：ASPM L1 实验期间（21:53:47–21:54:17，`lnk=0x14` 32 帧）也未 link-down。
6. **评级**：作为"直接触发源"——**未定但偏不支持**（无时序对齐、无已知机制、短时高频不触发）。
   作为"慢性累积加速因素"——**尚待排除**（42 min、~2500 次 config 读的累积剂量没有被单独对照过）。

### E3 · 历史对照：v2 哨兵/采样次数不是必要条件

1. **#17（12-13，boot `be39aa50`）**：没有 v2 哨兵，`IRQ_EN_LEVEL=2`（未开 bit4 linkdown 中断），
   但故障态 `special=0x2003c`（含 bit2 LINK_DOWN）、`en_special=1`、`pulse=0x100`、DBI 全 1，
   与本次 `special=0x20038` 签名一致（只差被 #19 handler 清掉的 bit2）。
   出处：`SM-G9209-WiFi失联-内核19现场捕捉-20261214.md` §4；`/tmp/wifi-phase4-facts.md:15-16`。
2. **#15 boot `347b39e4`（12-11）**：uptime **30.03 s** 首次超时，早于任何 1 Hz 哨兵开始采样
   （`E-history-and-experiments.md:65`）；另有 13 h、7 h 级无故障 boot（同文件 `:94,146,149`）。
3. **本 boot 的采样统计**（`INC/samples2.log` 第 841–3407 行，仅 #19 boot）：
   - 帧数 **2567**，时间跨度 21:48:10.870→22:29:45.212 = **2494.34 s**；帧间隔中位 0.952 s
     （脚本 `sleep(INTERVAL-0.05)` + 采集耗时，实际约 1.05 Hz）；
   - 首帧对应 uptime **42.87 s**（boot 真墙钟 21:47:28.00，K 轴 §1）；
   - 故障 uptime 2536.793 s − 42.87 s = **2493.9 s** 的哨兵暴露；
   - 因此"2536.79 / 2536 = 1.0003"没有对象：既不是 2536 帧，也不是 2536 次采样；
     1 Hz 采样从 boot+43 s 才开始，uptime 的秒数与样本数天然同量级，属于算术巧合。
   - 历史 7 个 uptime：30.030 / 981.024 / 1950.016 / 3174.016 / 3444.03 / 6544.032 / 69181.024，
     没有一个接近 2536（最近的是 1950、3174，差 586/638 s）；K 轴 §4 已做差分/模数检验，无周期。
4. **#18 13 h 12 min 无故障 vs #19 42 min 故障**：只能算**弱线索**，理由：
   - 失败时间分布本身高方差（CV≈2.07，中位 52.9 min、均值 3.39 h，`E-history-and-experiments.md:119-123,302`），
     单次 boot 的 42 min 与 13.2 h 不构成统计证据；
   - #18 的哨兵 v1 是 20 s 一次的端点+根口 config 读（`tools/g9209-wifi-sentry.sh:51-52,68-76`）：
     每次端点读（ATU 路径 ≈64–72 次 ELBI 写）+ 根口读（4 次）共 ≈68–76 次 ELBI 写 / 20 s，
     约 **3.4–3.8 次 ELBI 写/s**；v2 的 64–72 次/s 约为 v1 的 18–20 倍，两者剂量不可比；
   - samples2.log 第 1–830 帧（21:23:38–21:36:54，约 13.3 min）是 `enl=2` 的旧 boot，v2 哨兵同样在跑
     （该段帧格式 36 字段完全同 v2），未触发；虽然暴露短，但说明 v2 不是"一开就掉"；
   - #19 的差异同时包含"v2 1 Hz"和"开 bit4 linkdown 中断"两个变量，而 #17 证明后者不是必要条件。
5. **评级**：`2536≈采样次数`——**证伪**；`v2 是必要条件`——**证伪**；`v2 加速/诱发了这一次`——**未定**。

### E4 · #19 补丁逐项审查

补丁 `patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch`（对应树
`/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c`）：

1. **`post_init` 开 `IRQ_EN_LEVEL |= 0x10`**（`:1074-1098`）：ch1 初始化完成时调用（本 boot 无 suspend/resume）；
   先读 `level/special/enable`，只清 stale 的 bit4/bit2，再置 bit4。结果 `enabled=0x12`
   （`INC/dmesg.txt:266`）。这是中断屏蔽位；原厂也在 link up 后置同一位
   （`ref-TeamNexus-pci-exynos.c:399-402,689-691`）。硬件手册层未见该位有除"使能中断"外的语义；
   且本 boot 从 0.376 s 到 2536.79 s 一直开着，没有在 2536.79 s 发生写操作。
2. **`wifi_link_event()`**（`:906-932`）：第一句判断 `special & BIT(2)`（LINK_DOWN）；不置位直接 return。
   它运行在 IRQ handler 里，此时硬件已经把 LINK_DOWN 置位。也就是说它**只可能在 link-down 之后运行**。
   本次 2536.793447 的日志正是它打印（`INC/dmesg.txt:11344-11346`），不是它触发了 link-down。
3. **handler 重排**（`:938-995`）：把 `writel(level, IRQ_LEVEL)` 从读 special 之前挪到之后；
   新增 `!(level & MSI) && (level & bit4 || special & bit2)` 的提前返回；MSI drain 循环里
   增加 `pending & bit4` 时读 special 调 `wifi_link_event()`。这些路径都是"已经进中断之后"的
   读/清状态操作，且 bit4 只在 linkdown 时才会被本函数的条件命中；不影响链路训练/PHY/时钟。
4. **快照扩展**（`:553-594`）：`exynos7420_wifi_snapshot()` 只在
   `exynos7420_wifi_first_bad_id()`（首次 root vendor dword 全 1，`:600-618`）或
   `exynos7420_wifi_timeout()`（`:1404`）里调用。这两个点都在故障发生之后；2536.79 s 之前
   快照一次都没跑过（dmesg 里无 snapshot 行）。
5. **`topc` ioremap**（`:1178`）：`devm_ioremap(dev, 0x10570000, 0x1000)` 只是建映射；
   第一次读发生在故障快照里。probe 阶段不碰硬件。
6. **事后副作用**（已知，非诱因）：`wifi_link_event()` 之后 handler 的
   `writel(val, IRQ_SPECIAL)` 把 `special bit2` 清掉，导致 2553.55 s 的 timeout 路径
   `wifi_timeout` 看不到 LINK_DOWN → 不通知断开 → NM 仍 100 connected（阶段三/L 轴已给出）。
   这是"假连接"的根因，不是 link-down 的根因。
7. **评级**：作为 link-down 诱因——**证伪**；作为"假连接"原因——**已确认**（与观测无关的既有 bug）。

### E5 · 2536.79 s 当时有没有其它软件/线程/PM 碰 PCIe

1. **PM**：`INC/pcie.txt:1-3`：`power_state: D0`、`power/runtime_status: active`、
   `power/runtime_suspended_time: 0`。整个 boot 的 PCIe 端点从未 runtime suspend。
   `exynos7420_pcie_driver` 没有 runtime PM/suspend/resume 回调；源码 grep 无 `pm_runtime`/timer/
   workqueue 路径。
2. **dmesg 近窗**（`INC/dmesg.txt:11338-11348`）：2515–2545 s 内只有周期 ~3.75 s 的
   `chatty-daemon.service: Failed with result 'exit-code'`（2512.596、2516.394、2520.098、2523.852、
   2527.644、2531.315、2535.076…），没有 PCIe/PM/时钟/网络事件与 2536.793 对齐；K 轴 §3 已确认
   最后一条非周期用户态日志在 22:29:29.706，距掉链 15.09 s。
3. **哨兵自身的相位**：最后健康帧 `22:29:44.050`（`samples2.log:3406`，uptime≈2536.05），
   link-down 在 `22:29:44.793`（2536.793447），下一帧触发样本 `22:29:45.212`
   （`samples2.log:3407`）。即 linkdown 发生在**哨兵 sleep 区间内**，距上一次 MMIO/config 读
   0.743 s、距下一次 0.419 s；它不在任何一次哨兵 config 读的前后微秒窗口内。
   触发帧的 `ep=ffffffff` 是 22:29:45.212 这次 config 读的返回（`pci_user_read_config_dword`
   在 error 时把 val 置 `-1`，sysfs config 读仍把 4 字节全 1 写回，见 `pci-sysfs.c:707-777`）；
   `dmesg.txt:11347` 的
   `Config iATU control read all ones` 时间 2537.217339 正好对应该帧的 config 读，
   是**故障后的第一次 DBI 检测**，不是故障前动作。
4. **最后帧**：`sp=00060000 lv=00000018 pl=00000000 enl=00000012 ens=00000000 ex1=00000000 exm=00000001
   lnk=03ba5011 lock=1f phy0..3=90/1/e0/0`（`:3406`），全部是健康稳态；最后 15 s IRQ 速率
   低于静息基线（K §2.3）。没有 ex1/exm 瞬态与故障相邻；最后 ex1=1 在 21:57:22，距故障 32 min。
5. **评级**：2536.79 s 附近没有可归因的软件/PM 活动——**一致**。

---

## 3. 嫌疑评级汇总

| 候选 | 评级 | 说明 |
| --- | --- | --- |
| `/dev/mem` 寄存器读直接触发 | **证伪** | W1C 语义、无读清；34 读/帧 ×2567 帧稳定 |
| v2 的 1 Hz 端点 config 读（高频 ELBI 握手）直接/急性触发 | **未定，偏不支持** | 掉链在 sleep 区间；高频风暴实验未触发；无已知机制 |
| v2 的 1 Hz config 读慢性累积加速 | **未定，尚需 A/B** | 静息期哨兵贡献约 64–72 次 ELBI 写/s，占多数；42 min 累计 ~170k 次握手 |
| #19 开 linkdown 中断 bit4 | **证伪** | 原厂同款；boot 0.376 s 置位，2536.79 s 无写；#17 未开也失联 |
| #19 handler `wifi_link_event` | **证伪（作为原因）** | 只在 special bit2 已置位后运行；清 bit2 只影响事后检测（假连接） |
| #19 快照/topc ioremap | **证伪** | 故障后才读；映射无硬件写 |
| 2536.79 s 采样次数巧合 | **证伪** | 实际 2567 帧/2494 s，首帧 uptime 42.87 s |
| 内核周期线程/定时器/PM | **未找到证据** | D0/active、无 suspend、无对齐日志 |

---

## 4. 实验建议（下一步，只写方案，不在本次执行）

> 原则：保持下一版内核（暂称 #20）的 linkdown IRQ + 快照（它是目前唯一不依赖用户态高频采样的现场捕获手段）；
> 用 `wifi_dbi_history`（驱动内缓存，读取不发起硬件事务；`pci-exynos7420.c:325-344`）或
> 主机侧 USB 轮询 dmesg 取代 1 Hz config 读，先把"观测者"因素降为零。

### O-E1 · 无哨兵对照（排除 v2 必要性的直接方法）

- **变量**：#20 内核 + linkdown 中断开启；`sentry v2 on（现配置）` vs `sentry off`。
- **对照**：off 组保留内核 dmesg 的 linkdown 事件 + `INC` 快照；不运行任何读写 config 的用户态程序。
  主机仅经 USB 网每 60 s 读 dmesg（非周期 config 读）。
- **判据**：off 组若出现同样签名（`special bit2 → DBI 全 1`）即证伪"v2 必要条件"；
  若 off 组长期无事件，比较两组按曝光小时归一化的 link-down 率。
- **时长**：每组至少 24–72 h 或累计 2 次 linkdown。按历史 7 次/82 h 的粗率（≈12 h/次）估算，
  72 h 期望约 6 次事件；若 72 h 无事件，则说明 #20 本身的故障率已显著下降（需排查构建差异）。
- **注意**：每次 linkdown 后需要用户配合重启/重新上电；只读阶段不要写。

### O-E2 · 剂量-响应加速实验（检验"高频握手/累积"说）

- **变量**：在健康 boot 上，用只读脚本以 1 / 10 / 50 Hz 读端点 config（或只用 `/dev/mem` ELBI 读、
  完全不读 config，作为 0 Hz 控制），每个频率段 10–20 min，段间恢复 10 min；全程由内核 linkdown
  IRQ 记录事件。
- **对照**：同 boot 的 0 Hz（仅 ELBI mmap）/ 校准段；跨 boot 随机顺序。
- **判据**：若 50 Hz 累计 ≈ 30,000–60,000 次 config 读（≈12–24 倍于本次 1 Hz×42 min 的 ~2500 次）
  仍不触发 linkdown，则"config 读慢性剂量"假设基本被削弱；若触发，则直接支持观测副作用，
  再用 O-E3 拆分 `/dev/mem` vs config。
- **时长**：约 2–3 h/boot。注意：高频段期间若真的 link-down，按现场保留流程抓 snapshot。

### O-E3 · 拆分 `/dev/mem` 读 vs sysfs config 读（2×2）

- **变量**：
  1. full v2（现配置：34 次 MMIO + 1 次 endpoint config 读）；
  2. mmap-only（删掉 `read_cfg_id`，触发改看 `sp bit2`/`lnk` 异常，不读 config）；
  3. config-only（不读 MMIO，仅 1 Hz 读 config，检查全 1，触发后读 ELBI 寄存器）；
  4. no-sentry。
- **判据**：full 与 mmap-only 的事件率相同 → config 路径无贡献；config-only 与 full 相近而
  mmap-only 与 no-sentry 相近 → config 读是嫌疑；都相同 → 观测非因素。
- **时长**：每臂至少 24 h 或 1 次事件，优先在 #20 上轮换多个 boot。
- **说明**：v2 的 `/dev/mem` 读与 config 读可以独立开关；仅读 ELBI 的 mmap 触发条件
  `sp & 4` 在 linkdown 后会因 handler 已清 bit2 而漏报，故需要保留内核 linkdown 日志作为主触发。

### O-E4 · 下一版内核的最小观测取证（用于定相）

- 在 #20 上增加**只读、仅内存**的计数/时间戳（不写硬件寄存器）：
  - `exynos7420_pcie_dbi_prepare()` 入口记录 `last_dbi_prepare_ns`，并对每次事务计数；
  - `wifi_link_event()` 打印 `now - last_dbi_prepare_ns`、当前 `dbi_in_flight` 标志、
    当前 `APP_REQ_EXIT_L1/APP_REQ_EXIT_L1_MODE` 值，以及调用来源（MSI/ATU/own-conf）；
  - 同时记录最后一次 `dw_pcie_link_up`/进程上下文，便于区分内核 MSI 路径与哨兵 config 读。
- **判据**：若 linkdown 时 `now - last_dbi_prepare_ns` 远大于一次 ATU 序列（例如 >1 ms），
  或 `dbi_in_flight=0`，则哨兵/内核 DBI 握手与掉链无时间耦合；若多次故障都落在握手后
  µs 量级，则支持"握手窗口内被触发"。
- **时长**：随下一次构建部署，零额外风险。

### O-E5 · 若保留哨兵：去掉 config 读

- 用驱动 `wifi_dbi_history` sysfs 缓存（`:325-344`，注释明确 "A reader must never initiate a
  hardware transaction"）代替 1 Hz `pread(config)` 做 DBI 健康判断；哨兵的 MMIO 读保留即可。
  这把 ELBI 写从 ~64–72 次/s 降到 0；若之后失联率不变，#19 观测即彻底排除。

---

## 5. 局限

- 没有芯片级寄存器手册（ELBI/CMU/TOPC），"读无副作用"的结论基于原厂驱动用法、主线代码与
  2567 帧实测行为，而不是寄存器 TRM 的逐位证明。
- 1 Hz 采样看不到亚毫秒前兆；"掉链发生在 sleep 区间"只能说明不是哨兵在读的同一微秒窗口，
  尚未排除 config 读诱发了延迟硬件状态机变化（故列为未定）。
- 观测侧还有 ~0.5 KB/s 的日志写和每 5 s 的 `dmesg` 子进程，但两者不触 PCIe；A/B 轴已证伪
  UFS/内存路径，本报告未再重复实验。
- 历史 boot 的哨兵版本/是否运行并非全部有日志；#18 的 13.2 h 依据是 journal 的无超时记录
  （`E-history-and-experiments.md:94`），哨兵 v1 的存在来自 lead 任务书与 `tools/` 脚本设计，
  本报告按这一前提使用。

---

## 6. 引用清单

- `tools/g9209-wifi-sentry2.py`（v2 采集/触发逻辑）
- `tools/g9209-wifi-sentry.sh`（v1 20 s 版，根口 setpci 路径）
- `patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch`
- `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c`
- `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pcie-designware.c`
- `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pcie-designware-host.c`
- `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/probe.c`
- `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/pci-sysfs.c:707-777`（config 读错误响应全 1）
- `基带-modem/evidence/ref-TeamNexus-pci-exynos.c`
- `INC/dmesg.txt:239,266,11338-11348`
- `INC/samples2.log:1-3,841,3405-3407`
- `INC/pcie.txt:1-3`
- `INC/interrupts.txt`（IRQ47 计数）
- `docs/wifi-load-investigation/K-trigger-hunt.md` §1–§4
- `docs/wifi-load-investigation/E-history-and-experiments.md:61-67,94,119-123,146,149,302`
- `docs/wifi-load-investigation/H-dbi-axi.md:70-91`
- `docs/wifi-load-investigation/G-phy-power.md:101,195-203,231`
- `docs/SM-G9209-WiFi失联-内核19现场捕捉-20261214.md` §1–§4
- `/tmp/wifi-phase4-facts.md:15-16,34,41-55`
