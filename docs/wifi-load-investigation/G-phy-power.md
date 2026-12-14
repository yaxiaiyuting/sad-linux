# G · PHY 参考时钟与供电瞬态调查

- 任务：task-7（阶段二 G 轴）
- 对象：SM-G9209 (Exynos 7420)，WiFi = BCM4358 on `pcie@157b0000`（DTS label `pcie1`，驱动 `ch_num=1`），端点 `0000:01:00.0`，根端口 `0000:00:00.0`
- 事故内核：`7.4.0-rc5-dirty-camera #17`，boot `be39aa50-2331-4435-9c05-07f26c6ac220`；失败窗 uptime 6543–6600 s
- 现场对照：`#18`（只读 SSH，2026-12-14 13:03–13:10 UTC，uptime 1817–1900 s 量级；由同一源码重建，`build-notes.txt` 给出 #17 源文件 sha256）
- 约束：全程只读；未改源码、未重启、未 unbind、未写 /sys/寄存器、未加载模块。唯一“非常规”读取是用 `/dev/mem` 以 `O_RDONLY` + `PROT_READ` mmap 读 MMIO（与方法见 §5）。实验方案均未执行。
- 行列号按当前 `src/g9209-inst` 代码；#17 构建源 `drivers/pci/controller/dwc/pci-exynos7420.c` 的 sha256 为 `11224930…5eb573b`（`build-notes.txt:54`），与当前树的 PHY 配置/上电函数逐字一致（#18 的 0008 只在 DBI 读路径外新增超时快照，未改 PHY 序列）。

---

## 0. 结论摘要

**总判定：把“PHY 参考时钟丢失 / PHY 供电瞬态”当作本次故障的“已证实根因”，证据不支持；当作“故障窗口内未被观测到的短时触发器”，仍为未定；作为“持续失效状态”，与现有快照冲突。**

| # | 假设 | 判定 | 一句话依据 |
|---|---|---|---|
| G1 | PHY 参考时钟（24/26 MHz）或内部 PLL 失锁，导致 Wi-Fi 失联 | **未定（持续失锁偏反驳）** | 7420 combo PHY 没有文档化的 PLL-lock/PHY-ready 状态位可供本驱动读取（BSP 只写配置、不轮询）；故障快照 ELBI `LTSSM=0x11(L0)`、`DSTATE=D0`，故障后数小时仍为 L0，与“持续失锁”不符；但采样点之前是否发生过短时失锁，现有寄存器无锁存可证 |
| G2 | PHY 供电瞬态（PMU bit0 / 模拟电源轨跌落）导致失联 | **未定** | `PMU 0x105c071c=0x1`、5 个 CMU 门控字=全 1、侧带可读，只证明控制位/门控请求在；Linux 侧没有映射任何 PHY 电源 regulator，故障路径没有读 `block`/`phy`/`phy_pcs`，也没有 PMU/PHY 供电轨的电压监测 |
| G3 | `skip_phy_sysreg` / `skip_phy_pcs` 跳过了 PHY 初始化，留下状态不一致 | **反驳（针对本次）** | 两属性是 bring-up 期“访问未知地址可能挂死”的保险开关；p207 无 skip 实测正常，两行已从 DTS 删除。当前源码、#17/#18 DTB 字符串、#18 `/proc/device-tree` 都无此二属性；实时 `block=0x4, phy_pcs=0x2`，PHY 67 个配置字全部等于 CAL 表 |
| G4 | `BUCK2`（S2MPB02）掉电导致 WiFi/PHY 异常 | **反驳** | 该 `BUCK2` 是摄像 companion ISP 的 `cam_buck2`（`5-002d-BUCK2`，0.8 V），实时 `disabled` 而 WiFi 在线；S2MPS15 的同名 BUCK2 在 DT 里叫 `vdd_atlas`（CPU A57）。PCIe 节点无任何 supply 属性，驱动无 regulator API 调用 |
| G5 | 故障是“PHY 侧单点失效”的结果 | **不支持** | 根端口自身 DBI/config 也读回全 1；PHY 时钟/模拟域只影响串行链路，根端口自身配置空间走控制器 DBI/APB-AXI 时钟（CMU_FSYS1），两者不是同一个 PHY PLL。该现象更符合 H 轴（DBI/AXI 路径）或控制器上游时钟/电源域问题 |
| G6 | 26 MHz 参考源未起振/稳定时间不足 | **反驳（开机时点）；未定（运行期）** | 开机时序有 WL_EN 100 ms、PERST 20 ms、PHY 复位 10/10/20 µs，无 PLL/refclk ready 等待，但 LTSSM 在 3.02 s 成功 link up，说明开机时参考时钟/PLL 足以完成训练；运行期无任何重检机制 |

**给 lead 的净值**：G 轴没有找到 PHY 参考时钟/供电瞬态的直接正证据；能确认的是**可观测性缺口**——故障路径只读 ELBI/PMU/CMU，未读 SYSREG `block`、`phy_pcs` 或 PHY 窗口；驱动不轮询任何 PLL/PHY ready 位，也不存在该位。下一步优先级应低于 H 轴（DBI/AXI），但故障瞬间的 PHY/SYSREG/PCS 快照扩展成本低、值得加入。

---

## 1. 源码与 BSP：PHY 上电序列和可读状态位

### 1.1 实际探测/上电顺序（#17/#18 共用，`pci-exynos7420.c`）

| 步骤 | 代码位置 | 动作 | 延时/等待 |
|---|---|---|---|
| 1 | `:799-809` | `devm_clk_bulk_get_optional_enable()` 持有 3 个 fixed-clock：`aclk`(200 MHz)、`sclk_phy`(26 MHz)、`sclk_phy_26m`(26 MHz) | 无（纯 CCF 账本，硬件无对应门控对象） |
| 2 | `:833-845` | 读 interrupt、取 `perst`(active-low) / `wl-en` GPIO | — |
| 3 | `:839` `gates_set(true)` | CMU_FSYS1 5 个寄存器 RMW OR 上 12 个门控位（`0x800/0x900/0xa04/0xa08/0xa0c`）；含 `sclk_phy_fsys1_gated`(0xa04 bit16，驱动注释“PHY refclk”)、`sclk_combo_phy_wifi1_26m_gated`(0xa0c bit28) | 无 |
| 4 | `:840-843` | `wl-en-gpios` 拉高，发 `msleep(100)`（`EXYNOS7420_PCIE_PWR_ON_DELAY_MS=100`，`:148`） | 100 ms |
| 5 | `:844` `pmu_power(true)` | `PMU 0x105c071c bit0 |= 1`（`EXYNOS7420_PCIE_PMU_PHY_CONTROL`） | 无 |
| 6 | `:845` `phy_all_power_down(false)` | `phy+0x54`（word 0x15，`PWR_CTRL`）清 bits[6:3]；`phy+0x138`（PMA_CTRL0）=0；`phy+0x13c`（PMA_CTRL1）=0 | 无 |
| 7 | `:610-616` | `host_init`：释放 PERST（GPIO 写 0），ch1 `usleep_range(20000, 22000)` | 20–22 ms |
| 8 | `:619-623` | ELBI `0x0f4=1`（EXIT_L1_MODE=HW）、`0x0f0=1`（CORE_RESETN_DISABLE）、CMU `0x156e0f00 |= 1`（Q-channel 强制开） | 无 |
| 9 | `:625-627` → `:498-546` | `exynos7420_pcie_phy_config()`：见下表 | 10+10+10+10+20 µs |
| 10 | `:649-660` | ELBI `0x038=1`（L1 bug fix）；清 `0x018 bit1`（BUS_EN）；`IRQ_EN_PULSE=0`、`IRQ_EN_LEVEL=2`(MSI)、`IRQ_EN_SPECIAL=0` | 无 |
| 11 | DWC `pcie-designware-host.c:655-667` | `dw_pcie_setup_rc()`；`start_link()` → ELBI `0x02c=1`（LTSSM enable，`pci-exynos7420.c:305-323`）；`dw_pcie_wait_for_link()` | 每 90 ms 重试，最多 10 次（`drivers/pci/pci.h:74-75`） |
| 12 | `:295-303` | `link_up()` 读 ELBI `0x074 & 0x1f`，落在 `0x0d..0x15` 即视为 link up | 唯一实际“就绪”判据 |

**`exynos7420_pcie_phy_config()` 具体寄存器写入**（`:505-545`，与 BSP `pci-exynos7420_cal.c:14-56` 逐条对应）：

1. `block 0x1005265c`（SYSREG 内偏移 0x265c）：清 bits[5:4]（`REFCLK_MASK`，选择 refclk 源 0），再把 bits[3:2] 写成 `01`（置 bit2，`PHY_CTRL_VAL`）。
2. ELBI `0x130`（PCS_G_RST）：1 → 10 µs → 0 → 10 µs。
3. ELBI `0x134`（PMA_INIT_RST）：1 → 10 µs → 0 → 10 µs。
4. 向 PHY 窗口写 26 个 common 配置字：`phy+0x00..0x64`（`exynos7420_pcie_phy_cmn_cfg[26]`，`:485-489`）。
5. 向 PHY 窗口写 41 个 trsv 配置字：`phy+0xc0..0x160`（word 0x30..0x58，`:491-496`）。
6. 写 `phy_pcs 0x156f00e4 = 0x2`（`:533-534`）。
7. `block` bit7 `CMN_RST`：清 → 置 1 → 20 µs → 清（`:536-544`）。
8. 随后 `start_link` 写 ELBI `0x02c=1` 开 LTSSM。

**延时总账**：PHY 复位脉冲 10+10+10+10+20 = 60 µs；外加 WL_EN 后 100 ms、PERST 后 20–22 ms。**没有任何 PLL lock/PCLK ready/PHY ready 轮询**。

### 1.2 能读到的 ready / lock 位：没有

- 原厂 7420 BSP 的 PHY 源文件（本地 `vendor_ref/pci-exynos7420_cal.c`）和 7420 专用时钟/主机代码（`vendor_ref/pci-exynos7420.c`、`vendor_ref/pci-exynos.c`）中，PHY 上电/复位流程只写不读状态；没有 `readl_poll_timeout`、没有等待 lock 的循环。
- TeamNexus 3.10 的 `pci-exynos.h` 里确有 `#define PCIE_PHY_PLL_LOCKED 0x010`（“PCIe Purple registers”），但那是 **Exynos 5440 系 PCIe PHY** 的寄存器；上游 `phy-exynos-pcie.c`（4.19）在 `exynos5440_pcie_phy_power_off()` 里对 `PCIE_PHY_PLL_LOCKED` 做 `readl_poll_timeout`。**7420 的 BSP 从未使用该宏**，且 7420 combo PHY 的 `phy+0x10` 正是 CAL 表 cmn[4] 的配置字 `0x90`：实时只读回读 `phy+0x010 = 0x00000090`，与写入表完全一致（§5），证明它不是 lock 状态位。
- 本树 `drivers/phy/samsung/phy-exynos-pcie.c` 只 match `samsung,exynos5433-pcie-phy`（`:138`），Kconfig 中 `# CONFIG_PHY_EXYNOS_PCIE is not set`（`wifi-incident.../candidate/config:7667`），DTS 没有任何 `samsung,exynos5433-pcie-phy` 节点；#18 的 `/sys/kernel/debug/phy/` 只有 `phy-15530000.phy.1`（HSIC）和 `phy-15571800.ufs-phy.0`（UFS），没有 PCIe PHY。**确认该 generic PHY 驱动未参与本板 PCIe**。
- ELBI 寄存器表（本树 `pci-exynos7420.c:44-76` 与 TeamNexus `pci-exynos.h`）只有：`IRQ_PULSE/LEVEL/SPECIAL`、`IRQ_EN_*`、`SW_WAKE`、`APP_LTSSM_ENABLE`、`L1_BUG_FIX_ENABLE`、`APP_REQ_EXIT_L1`、`RDLH_LINKUP(0x74)`、`PM_DSTATE(0x88)`、`CORE_RESETN_DISABLE`、`APP_REQ_EXIT_L1_MODE`、`SLV_AWMISC/ARMISC`、以及 `PCS_G_RST(0x130)/PMA_INIT_RST(0x134)`（复位控制，不是状态）。**ELBI 中没有 PHY PLL lock / PHY ready 位**，可用位只有 LTSSM 低 5 位和 DSTATE。
- 驱动实际使用的“ready”判据只有 `link_up()`：ELBI `0x074` 低 5 位在 `0x0d..0x15`（`:295-303`），由 `dw_pcie_wait_for_link()` 在探测时轮询（90 ms × 最多 10 次）。这只是 LTSSM 状态，不是 PHY PLL lock 指示；且仅在探测时检查一次，运行期无轮询/告警/恢复逻辑。`CONFIG` 里也没有 PHY/PCIe 相关运行时监测。
- `0x000/0x004/0x008` 中断状态位中能间接看到链路事件的只有 `IRQ_SPECIAL bit2`（原厂和本驱动都用作 LINK_DOWN）。没有任何 PHY 状态位。

**如果 PLL 失锁或参考时钟丢失，能看见什么（间接）**：
1. LTSSM 离开 L0：`ELBI 0x074 & 0x1f` 不再等于 `0x11`，`link_up()` 返回 false；驱动运行期不读它，只有用户态采样器/手动读能看到。
2. `IRQ_SPECIAL bit2`（LINK_DOWN）置位（已在故障快照中置位，但它尚不足以区分 PHY、端点、电源或控制器内部原因）。
3. 若失锁持续，探测层面会出现 `Link failed to come up`/`Device not found`（`pcie-designware.c:782-805`）；#17 日志中这两条都不存在（开机成功）。
4. **当前故障态反而看到 LTSSM 低 5 位 = `0x11`（L0）、DSTATE=0**，且故障后 21345 s 的侧带采样仍是 `0x11`（`side.jsonl`）。这更符合“LTSSM 状态字段停留在 L0/侧带仍报告 L0”的现象，而不是“参考时钟/PLL 持续丢失”。它**削弱**“持续失锁”假设；**尚未排除**更早、更短、已经恢复的失锁（没有 PLL 锁存位，也没有 250 ms 级侧带样本覆盖 3375–6586 s）。

### 1.3 `skip_phy_sysreg` / `skip_phy_pcs` 是什么、为什么加

- 定义/读取：`pci-exynos7420.c:774-777` 读 DTS 布尔属性 `samsung,skip-phy-sysreg` / `samsung,skip-phy-pcs`；用于：
  - `skip_phy_sysreg`：跳过 `phy_config()` 中全部 3 次 `block` 访问（refclk 选择 + PHY_CTRL 位，`:505-512`；CMN_RST 脉冲，`:536-545`），ch0 路径还跳过 `block bit1` REFCLK_DIS（`:370-379`）。
  - `skip_phy_pcs`：跳过写 `phy_pcs = 0x2`（`:533-534`）。
- 原因：bring-up 阶段 `0x1005265C`（SYSREG）与 `0x156F00E4`（PHY PCS）是“本内核从未碰过的地址”，担心在门控/上电前访问会 AXI 挂死；于是留两个独立跳过开关用于定位（`docs/WiFi移植-20261019.md:14,136,252-256,289-290,318,330-331`；`docs/WiFi联网-20261019.md:101-105`）。
- 后续验证：p207（完整 PHY、无 skip）启动并成功关联 WiFi；p208（两个都跳过）PCIe link 起不来、WiFi 不可用（`docs/WiFi联网-20261019.md:115,291`）。两行属性已被删除（`docs/WiFi联网-20261019.md:275,279,606`）。
- 本次是否生效：**未生效**。
  - 当前 DTS `exynos7420-zeroflte.dts:1525-1569` 无 skip 属性；
  - #17 候选 DTB 与 #18 候选 DTB 用 `strings` 均只见 `perst-gpios`/`wl-en-gpios`，无 `skip-phy`；
  - #18 `/proc/device-tree/pcie@157b0000/` 也没有 `samsung,skip-phy-*`；
  - 因此 `skip_phy_sysreg=false, skip_phy_pcs=false`，§1.1 的完整序列都执行了。
- 假如属性真被打开，会留下什么不一致：refclk 源选择位/PHY_CTRL 位保持 Bootloader 原值，CMN_RST 不复位 PHY common，`phy_pcs` 保持原值（跳过 0x2 写入）；可能导致上电时 link 不训练。这是**开机即失败**形态（p208），与 #17 “开机 link up 并工作约 1 小时”不符。

---

## 2. 供电与参考时钟

### 2.1 三个控制塊的语义和实时值

| 地址/属性 | 本树名称 | 作用（BSP 证据） | #18 只读值 |
|---|---|---|---|
| `0x1005265c` `"block"` | SYSREG PHY 控制（vendor DT `sysreg_disp@0x10050000` 范围 0x10050000–0x10052fff，偏移 0x265c） | bits[5:4] REFCLK_MASK：清 0 选择 refclk 源 0；bits[3:2] PHY_CTRL：置 bit2（写 01）；bit7 CMN_RST：高有效公共复位脉冲 20 µs。BSP 同值（`pci-exynos7420_cal.c:26-27,52-55`），**只写不读** | `0x00000004`（bit2=1，bits[5:4]=0，bit7=0：恰为配置完成后的稳态） |
| `0x105c071c` `"pmu"` | PMU `PCIE_PHY_CONTROL` bit0（PMU base 0x105c0000 + 0x71c） | 上电写 1、下电写 0（BSP `pci-exynos.c:1333,1488`；本驱动 `:449-462`）。可用资料未给出更细的 bit 字段定义；是否等于“PHY 隔离解除/内部电源开关”按原厂命名视为上电控制 | `0x00000001` |
| `0x156f00e4` `"phy_pcs"` | PHY PCS 控制寄存器 | 仅在 PHY 配置序列中写 `0x2`（BSP `pci-exynos7420_cal.c:49`）；可用源码未解释 bit 含义、无读回校验 | `0x00000002` |
| PHY 窗口 `0x15630000` | `"phy"` combo PHY 模拟寄存器 | 26+41 个配置字（见 §1.1）；另 `PWR_CTRL(0x54)` bits[6:3] 为 all-power-down，PMA_CTRL0(0x138)/PMA_CTRL1(0x13c) | 全部 67 个配置字与 CAL 表**逐个相等**（0 个不一致）；`0x54=0x1`、`0x138=0xe0`、`0x13c=0x0` |

- 三个控制块在驱动里都只有 `writel`，没有任何状态位回读校验；因此故障快照即使看到 `pmu=1`，也只等于“驱动写的控制位仍是 1”，不等于 PHY 模拟电源轨/refclk 实际在。
- 访问冲突排查：全树源码中 `15630000`、`156f00e4`、`1005265c`、`105c071c` 只出现在 DTS 与本 PCIe 驱动；没有别的驱动碰 PHY/SYSREG/PCS 窗口。该路径只在 probe 写一次，运行期无第二次写入（也没有 runtime PM/suspend 回调，D 报告已核对）。

### 2.2 regulator / PMIC / 副PMIC

- **软件侧没有 PCIe/PHY regulator**：
  - DTS `pcie@157b0000`（`:1525-1569`）只有 `perst-gpios`/`wl-en-gpios`，没有任何 `*-supply`；modem `pcie@155c0000` 同样没有 supply。
  - 驱动 `pci-exynos7420.c` 中 `regulator` 出现次数 = 0；无 `regulator_get`/`devm_regulator_get`。
  - #18 实时 `/sys/kernel/debug/regulator/regulator_summary` 中 consumer 名含 `pcie|157b|155c|phy|fsys` 的行数 = 0；regulator 列表里 27 个 regulator（`regulator.0`–`.26`）没有 PCIe/FSYS1/PHY 专属项。
  - 原厂 BSP 侧：vendor 的 `wlan` 节点只有 `&gpf4 6`(WLAN_EN) 和 `&gpa2 3`(HOST_WAKE) GPIO，无 regulator 属性（`vendor_ref/exynos7420-zero_common.dtsi:1849-1856`）；vendor `dhd_wlan_power()` 只拉 GPIO 再调 `exynos_pcie_poweron()`（见 `docs/WiFi移植-20261019.md:1.3 节`）。vendor PCIe 节点 register 列表同样无 supply。
  - 结论：PHY 的模拟供电属于 SoC 内部电源域/未在 Linux 建模的 regulator，**Linux 侧没有可供观测的电压/电流节点**；软件只能间接看到 PMU bit0 / PHY `PWR_CTRL`。故障路径没有读取后者。
- **BUCK2 复核（与 D 轴一致）**：
  - 事故所提的 `BUCK2` 是 S2MPB02（i2c 0x59，`i2c_s2mpb02`）的 `cam_buck2`，800 mV，`exynos7420-zeroflte-camera.dtsi:18-24`；`BUCK2` 无 consumer，被 regulator core 关闭；#17 启动日志 31.71 s `BUCK2: disabling` 之后 WiFi 继续工作约 6512 s；#18 实时 `regulator.4 BUCK2 disabled`，WiFi 仍在线（`CMCC-YKPt-5G`，D 报告 §2.5/§3 D13）。
  - 另一颗 PMIC S2MPS15（i2c 0x66）的 `buck2` 在 DT 里 regulator-name 是 `vdd_atlas`（CPU A57，`exynos7420-zeroflte.dts:1059-1065`），不是 S2MPB02 的 BUCK2；#18 实时 enabled，约 1000 mV。
  - 两者都与 `pcie@157b0000` 无 supply 关系；`BUCK2` 假设**反驳**。
- 没有发现其他与 PCIe/FSYS1/PHY 绑定的 PMIC/副 PMIC regulator；是否在原理图上有未建模的 always-on rail，仅凭源码/DTS 尚无依据判断（这是硬件实验项，见 §7）。

### 2.3 参考时钟源、频率口径与起振等待

- 驱动 `phy` 注释写 “26 MHz reference”（`:482`），DTS fixed-clock 桩 `fsys1_phy`/`fsys1_phy26m` 都写 26 MHz（`exynos7420-zeroflte.dts:67-77`），驱动 `clk_list` 名字为 `sclk_phy`/`sclk_phy_26m`。
- 但原厂 CAL 表注释明确写 **`/* 24MHz gen1 */`**（`vendor_ref/pci-exynos7420_cal.c:16`），且 DTS 头注释也承认 “PHY 参考时钟实际频率（24 还是 26 MHz）未静态确认，CAL 表按原厂注释是 24MHz gen1，而门控名是 26m”（`docs/WiFi移植-20261019.md:107`）。
- #18 实时 `clk_summary`（只读）显示：
  - fixed 桩 `sclk_phy_fsys1` = 26 MHz、`sclk_phy_fsys1_26m` = 26 MHz（纯软件值，给 pcie 驱动记账）；
  - 实际 FSYS1 选择器 `mout_fsys1_phyclk_sel0` = **24 MHz**（父源 `fin_pll`），`mout_fsys1_phyclk_sel1` = 26 MHz；侧带 `mux=0x10020000` 也解释为 sel0=0（fin_pll 24M）、sel1=2（26M 桩父）、aclk200 选 1。
  - 原厂映射：`sclk_combo_phy_wifi1_26m_gated`（0xa0c bit28，驱动所开）的父是 `mout_fsys1_phyclk_sel0`（vendor `clk-exynos7420.c:2799-2800`）→ 实际选到 24 MHz；`sclk_phy_fsys1_gated`（0xa04 bit16）的父来自 `mout_sclk_phy_fsys1`（CMU_TOP1，mainline 禁用，靠 fixed 桩假装 26M）。
  - 即：**“26m”命名与软件桩频率不是硬件实况**；PHY 的 PLL/refclk 实际可能跑在 24 MHz，这解释了 CAL 表为什么按 24 MHz 注释。软件看不到 TOP1 的真实源，F 轴覆盖。
- **起振/稳定时间**：上电时序里除了 WL_EN 100 ms、PERST 20–22 ms、PHY 复位脉冲共 60 µs，没有为“晶振/OSC 起振”或 PLL 锁定单独等待。`fin_pll`/`fin_pll_26m` 是 SoC 常开时钟，PHY 侧只是经 CMU 门控/分频；Linux 没有独立使能或等待参考晶振的步骤。原厂 BSP 序列同样只等 10/10/10/10/20 µs（`cal.c:29-55`）和 PERST 后的 18–20 ms（`pci-exynos.c` 的 establish_link）。
- 直接发射学后果：若“参考时钟起振慢/不稳定”是根因，应该在开机探测时 link training 失败；#17 的 3.02 s `PCIe Gen.1 x1 link up` 和随后约 3375 s 的可用 DBI 记录反驳该时点假设。运行期是否发生短时参考时钟/PLL 失锁，驱动没有监测，现有数据也尚未证明或证伪。**注意：`dw_pcie_wait_for_link()` 的 100 ms 等待（`pcie-designware.c:769-820`）等价于 `#18 dmesg` 中 LTSSM→link up 的 103 ms 间隔；它只等链路状态，不是等 PLL ready。**

---

## 3. 故障瞬间 ELBI 值能反推什么

### 3.1 数值分解

事故快照（`kernel.jsonl.gz`，uptime 6586.208 s）：`special=0x2003c en_special=0x1 pulse=0x100 level=0x18 link=0x3b01f11 dstate=0x0`。

| 字段 | 事故值 | bit 分解 | 原厂/驱动定义 | 能否说明 PHY |
|---|---|---|---|---|
| `link`（ELBI 0x074） | `0x3b01f11`；故障后 t=21345.09 的 `side.jsonl` 中为 `0x3e8fe11` | 低 5 位 = `0x11`（bit0,4）；其余位 bit8–25 抖动 | 原厂只定义 `PCIE_ELBI_RDLH_LINKUP 0x074`，代码只取 `& 0x1f` 判 L0（`pci-exynos7420.c:295-303`）；高 27 位无定义 | `0x11` 表示 LTSSM 报告 L0；高 16 位在健康样本中也频繁变化（健康基线 33/34 个不同全字，变化掩码 `0x00ffff00`），**不可用于反推 PHY** |
| `special`（0x008） | `0x2003c`（bits 2,3,4,5,17） | 对比健康 `0x60000`（bits 17,18）：bit2/3/4/5 新置，bit18 清 0，bit17 不变 | 可用头文件/代码仅定义 **bit2 = LINK_DOWN**（原厂 `(0x1<<2)`，`pci-exynos.h` 与 vendor `pci-exynos.c:706-716`）；bit3/4/5/18 无定义 | bit2 说明至少发生过一次链路断开/训练失败事件；**没有 PHY PLL/供电位**；其余位尚无定义，未命名 |
| `level`（0x004） | `0x18`（bits 3,4） | 健康同为 `0x18` | 原厂头文件仅给 `IRQ_MSI_ENABLE`(bit1) 用于 EN_LEVEL；bit4 在健康训练时也会 latch（前述静默断链报告 `:158`）；本值健康/故障相同 | 不足以作为故障判据 |
| `level` 使能 | `en_level=0x2` | 只有 bit1（MSI）；bit4 linkdown通知未开 | `pci-exynos7420.c:656-660` 写 2；原厂 `IRQ_LINKDOWN_ENABLE=(1<<4)` | 解释了为何 LINK_DOWN bit2 置位但内核无 `PCIe link down event` 打印（IRQ 未使能） |
| `pulse`（0x000） | `0x100`（bit8） | 健康 0 | 原厂头文件只定义 bit0/2/4/6（INTx）和 bit18（`IRQ_RADM_PM_TO_ACK`）；bit8 无定义 | 无 PHY 含义 |
| `en_special`（0x014） | `0x1` | 健康 0 | 驱动写 0 后无其它写路径；原厂头无位定义 | 现象存在但含义/来源未定；非 PHY 专有位（D/C 轴已记录） |
| `dstate`（0x088） | `0x0` | 健康 0x0 | 原厂 `PCIE_PM_DSTATE 0x088`，`&0x7`；`D0_UNINIT=0x4` | 0 = D0 正常态，不是 D3/未初始化，也不编码 PHY 电源 |
| `PMU`(0x105c071c)/`QCH`(0x156e0f00)/5 门控字 | 1/1/全 `0xffffffff` | 健康基线相同 | 见 §2；写 1=开 | 只证明软件控制位仍在；尚不足以证明模拟电压/晶振实际输出 |
| PHY 窗口 / `block` / `phy_pcs` / `phy+0x54` 等 | **故障时未采集** | — | 0004 补丁只读 PMU/QCH/5 gates/ELBI；不读其他 | **这是本轮最大观测缺口** |

补充：`link=0x3b01f11` 与故障后 `0x3e8fe11` 的差异位（bits13–15、19、22）都在健康样本也变化的高位区；两次低 5 位都是 `0x11`。健康基线 `pcie-close.jsonl.gz` 34 条 checkpoint（t=305.8–10209.8 s）中 `special=0x60000`、`enSpecial=0`、`pulse=0`、`level=0x18`、`enLevel=2`、`ltssm=0x11` 全程不变，`link` 全字 33 种、低 5 位恒为 0x11。

**ELBI 是否有 PHY PLL lock 状态位：没有。** 本地驱动与 TeamNexus 原厂头文件的 ELBI 寄存器列表中没有 PHY PLL/ready/lock 项；PHY 锁/就绪信息只可能存在于 PHY 窗口的未文档化寄存器，而本板 BSP 未定义任何此类状态位（§1.2）。`PCS_G_RST/PMA_INIT_RST`（ELBI 0x130/0x134）是复位控制，不是就绪状态。

---

## 4. 日志证据

### 4.1 失败窗扫描

- `wifi-incident-20261213-1806/kernel.jsonl.gz`，按 `__MONOTONIC_TIMESTAMP/1e6` 取 uptime 窗口 6400–6620 s：共 34 条消息。
  - 首次 brcmf 超时：t=6544.032 s，`brcmf_msgbuf_query_dcmd: Timeout on response for query command`；同秒 `brcmf_cfg80211_dump_station: BRCMF_C_GET_ASSOCLIST failed, err=-5`。
  - 核心快照：t=6586.208 s `Wi-Fi loss ELBI special=0x2003c en_special=0x1 pulse=0x100 level=0x18 link=0x3b01f11 dstate=0x0`；t=6586.209 s `Wi-Fi root ID all ones pmu=0x1 qch=0x1 ac=0xffffffff pc=0xffffffff sclk=0xffffffff/0xffffffff/0xffffffff`。
  - 该窗口内匹配 `pll|lock|ready|pma|clock|regulator|brown|thermal|SError|Abort|link down|link up` 的消息数均为 **0**。匹配 `phy` 的 26 条全部是 `ieee80211 phy0:`（Wi-Fi netdev 名，不是 PCIe PHY）。
- 全日志：`exynos7420-pcie 157b0000` 只有 3.01–3.03 s 的探测消息、6586.2 s 的两条快照、以及 6586.208 的 ELBI；无 `PCIe link down event`、无 `Link failed to come up`、无 `No clock`、无 `Device not found`。驱动本来就没有 PHY 状态打印；`PCIe link down event` 只有 `IRQ_SPECIAL bit2` 触发 ELBI IRQ 才会打印，而 `IRQ_EN_LEVEL=2` 未开 linkdown 通知（且 IRQ 已于故障前冻结），因此日志安静**不足以反证** PHY 事件。
- 0004 快照的采集范围（`patches/peripheral/0004-g9209-wifi-first-bad-id.patch:47-92`）：读 pmu/qch/gates(5)+ELBI(6)，然后打印；**没有读 `block`、`phy_pcs`、PHY 窗口、PMU 其它位、PMIC**。全部事件/侧带文件（`activation/near/post-window/prev-wireless/previous-kernel/recoveredlinks/wireless`）中检索 `phy_pcs`/`"phy"`/`block`/`0x15630000`/`0x1005265c`/`0x156f00e4` 亦无有效 PHY 寄存器记录（匹配到的 `block` 均为块设备文本）。

### 4.2 时序（日志时间戳口径）

- `kernel.jsonl.gz` 的 `__MONOTONIC_TIMESTAMP`/`__REALTIME_TIMESTAMP` 对探测期的连续消息间隔被压缩（e.g. `gates enabled`→`host bridge ranges` 仅约 0.7 ms），**不适合用来估算上电延时**；它们只适合做序列/故障窗排序。
- #18 实时 `dmesg` 的 printk 时间戳显示真实延时：
  - `0.138735` held 3 clocks → `0.138947` gates enabled → `0.239692` host bridge ranges：约 **100.7 ms**（对应 WL_EN 后 `msleep(100)`）；
  - `0.239862` releasing PERST → `0.261921` configuring PHY：约 **22.1 ms**（对应 `usleep_range(20000,22000)`）；
  - `0.261921` configuring → `0.262048` configured：**约 127 µs**（PHY 复位脉冲共 60 µs + 写入）；
  - `0.262514` starting LTSSM → `0.355658` link up：约 **93 ms +**（对应 `dw_pcie_wait_for_link` 的 90 ms 轮询粒度，第一个轮询点才见 link up）。
- 这些延时证明：开机时 PHY 配置只花百微秒量级，且 **PHY 配置结束 100 ms 内 link 已训练到 L0**。`#17` 同一序列在 `kernel.jsonl.gz` uptime 3.014–3.021 s 出现，顺序一致；同内核健康启动 `pcie-close.jsonl.gz` 同样成功。
- 现有文档检索：`docs/WiFi移植-20261019.md:14,49-54,102-108,330-331` 记录 PHY 定序/风险项；`docs/WiFi联网-20261019.md:95-105,115,275,279` 记录 p207/p208/p209 的 skip 验证；无任何历史文档记录过“PHY PLL 失锁”或“PHY 供电瞬态”的实测证据；只有 D 轴 H3 将它列为未定。

---

## 5. 只读实时观测（#18，健康态）

设备在线期间（只读 SSH `root@192.168.5.34`；未写任何文件或寄存器）执行：

- sysfs/debugfs：`/sys/class/regulator/regulator.*/{name,state}`、`/sys/kernel/debug/regulator/regulator_summary`、`/sys/kernel/debug/clk/clk_summary`、`/sys/kernel/debug/phy/`、`/sys/kernel/debug/gpio`、`/sys/bus/pci/devices/.../{config,power_state,link/*}`、`lspci -vv -s 0000:01:00.0`、`dmesg`。
- 用 root 的 Python，`os.open('/dev/mem', O_RDONLY|O_SYNC)` + `mmap(..., PROT_READ, offset=page)` 逐字读 MMIO（只读）。内核配置 `CONFIG_DEVMEM=y`、`CONFIG_STRICT_DEVMEM=y`、`CONFIG_IO_STRICT_DEVMEM` 未设（`candidate/config`），本次实测 MMIO 读取成功；读取范围均为驱动已持有门控/已上电的块，流程与 vendor `exynos_pcie_register_dump()`（`pci-exynos.c:84-110`）同类的只读 dump。

实测结果（2026-12-14 13:05–13:08 UTC 左右）：

```
block     (0x1005265c) = 0x00000004
pmu       (0x105c071c) = 0x00000001
phy_pcs   (0x156f00e4) = 0x00000002
ELBI: 0x004=0x00000018, 0x008=0x00060000, 0x010=0x00000002,
      0x018=0x00000004, 0x02c=0x00000001, 0x038=0x00000001,
      0x074=0x03542911 (低5位0x11), 0x088=0x00000000,
      0x0f0=0x00000001, 0x0f4=0x00000001
PHY 配置回读：26 个 common 字(0x000..0x064) + 41 个 trsv 字(0x0c0..0x160)
              与驱动 CAL 表逐一比较，mismatch = 0
  关键点：phy+0x010=0x90（cmn[4] 配置字，不是 PLL lock）
          phy+0x054=0x01（PWR_CTRL，非 all-power-down）
          phy+0x138=0xe0（PMA_CTRL0）、phy+0x13c=0x00（PMA_CTRL1）
root ID (0x157b0000) = 0xa574144d；endpoint vendor/device = 0x14e4:0x43e9
lspci: LnkCtl ASPM Disabled; ClockPM-; L1SubCtl1 全关；power_state D0；
       link/clkpm=0, link/l1_aspm=0；kernel driver = brcmfmac
GPIO: gpf4-6 wl-en out hi；gpg2-0 perst out hi ACTIVE LOW
clk_summary: mout_fsys1_phyclk_sel0 = 24 MHz (fin_pll)；
             mout_fsys1_phyclk_sel1 = 26 MHz；
             sclk_phy_fsys1 / sclk_phy_fsys1_26m fixed 桩 = 26 MHz (enable_cnt 1/2)
regulators: BUCK2 / regulator.4 = disabled（consumer 仅 5-002d-BUCK2）；
            vdd_atlas = enabled；无 pcie/phy/fsys consumer
/sys/kernel/debug/phy/: 只有 HSIC 与 UFS PHY，无 PCIe PHY
/proc/device-tree/pcie@157b0000/: 无 skip-phy-* 属性
```

意义：
- 证明驱动写入的 PHY 配置字**完整驻留**（67/67），不存在配置丢失或 PHY 窗口写失败；
- 证明正常态 `block=0x4`、`pmu=1`、`phy_pcs=2`、ELBI `special=0x60000`/`level=0x18`/`enLevel=2`/`ltssm=0x11`/`dstate=0` 的基线，可作为故障快照扩展的对照值；
- 证明 `phy+0x10` 是配置字不是 PLL lock 状态；
- **这是重启后的 #18 健康态，不是 #17 故障态**；只用于建立基线和验证只读可观测性，尚不足以倒推故障时的值。

---

## 6. 证据清单（带出处）

| ID | 证据 | 出处 |
|---|---|---|
| G-E1 | PHY/上电完整序列：门控 → WL_EN+100ms → PMU bit0 → PHY all-power-down 清除 → PERST+20ms → ELBI config → phy_config（block 两段、PCS/PMA 复位、26+41 配置、phy_pcs=2、CMN_RST 20µs）→ LTSSM | `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c:498-546,610-627,799-845`；BSP `vendor_ref/pci-exynos7420_cal.c:14-56`；`docs/WiFi移植-20261019.md:49-54` |
| G-E2 | 无 PHY ready/lock 轮询、无 ELBI PHY 状态位；唯一就绪判据是 ELBI 0x74 低5位；运行期不检查 | `pci-exynos7420.c:295-303`；`pcie-designware.c:769-820`；`pcie-designware-host.c:655-667`；`pci-exynos.h`（TeamNexus URL） |
| G-E3 | `PCIE_PHY_PLL_LOCKED 0x010` 属 Exynos 5440 PHY 驱动语义，7420 未用；实时 `phy+0x10=0x90` 等于 CAL cmn[4] | 上游 v4.19 `phy-exynos-pcie.c`（`exynos5440_pcie_phy_power_off`）；本地 `drivers/phy/samsung/phy-exynos-pcie.c:138`；实时只读 /dev/mem；`candidate/config:7667` |
| G-E4 | 本板不使用 generic PHY 驱动；debugfs 无 PCIe PHY；无 DTS phy 节点 | `drivers/phy/samsung/phy-exynos-pcie.c:138`；本地 `phy-exynos-pcie.c` 的 `of_match` 仅 5433；`/sys/kernel/debug/phy/` 只读列表 |
| G-E5 | skip 两属性来源、p207/p208/p209 结果、当前 DTS/DTB 无属性 | `docs/WiFi移植-20261019.md:14,136,289-290,330-331`；`docs/WiFi联网-20261019.md:101-105,115,275,279,291,606`；`exynos7420-zeroflte.dts:1525-1569`；`strings` #17/#18 DTB；#18 `/proc/device-tree/pcie@157b0000/` |
| G-E6 | PMU/block/PCS 语义与只写特性；#18 值 block=4, pmu=1, pcs=2 | `pci-exynos7420.c:77-81,137-144,449-479,505-545`；`vendor_ref/pci-exynos7420_cal.c:26-27,49,52-55`；`vendor_ref/pci-exynos.c:1333,1488`；实时 /dev/mem |
| G-E7 | 无 PCIe/PHY regulator；BUCK2 是后摄 rail；S2MPS15 BUCK2=vdd_atlas；PCIe 无 supply | `exynos7420-zeroflte.dts:1525-1569,1059-1065`；`exynos7420-zeroflte-camera.dtsi:18-24`；`pci-exynos7420.c` 无 regulator API；#18 `regulator_summary`/list；D 报告 §2.5、§3 D13 |
| G-E8 | 参考时钟口径：驱动注释 26 MHz、BSP 注释 24 MHz gen1、fixed 桩 26 MHz、实时 sel0=24 MHz/sel1=26 MHz；无起振等待 | `pci-exynos7420.c:482`；`exynos7420-zeroflte.dts:67-77`；`vendor_ref/pci-exynos7420_cal.c:16`；#18 `clk_summary` 只读；`docs/WiFi移植-20261019.md:107` |
| G-E9 | 故障 ELBI 数值与 bit 定义；健康对照 | `kernel.jsonl.gz` t=6544.032/6586.208/6586.209 s；`side.jsonl` t=21345.09 s（link=0x3e8fe11、special=0x2003c、ltssm=0x11）；`wifi-diagnostic-20261213-0641/after/pcie-close.jsonl.gz`（34 checkpoint，特殊状态恒 0x60000、enSpecial=0、pulse=0、level=0x18、enLevel=2、link 33 种）、`pcie-0945.jsonl.gz`；`side-comparison.json` |
| G-E10 | 故障窗无 PHY/PLL/regulator 日志；0004 未采 PHY/SYSREG/PCS；所有侧带文件无 PHY 寄存器 | `kernel.jsonl.gz` 窗口扫描；`patches/peripheral/0004-g9209-wifi-first-bad-id.patch:47-92`；`*.jsonl(.gz)` 的 `phy_pcs`/`0x15630000`/`0x1005265c` 检索 |
| G-E11 | #18 探测时序（真实 printk 延时）与 PHY/SYSREG 配置驻留 | #18 `dmesg`：0.138735→0.239692（100.7ms）、0.239862→0.261921（22.1ms）、0.261921→0.262048（127µs）、0.262514→0.355658（103ms）；/dev/mem 67/67 匹配 |
| G-E12 | `phytool` 不可用/无 PHY 调试节点：`/sys/kernel/debug/phy` 无 PCIe PHY；`/dev/mem` 可只读 MMIO | #18 SSH 只读输出 2026-12-14 |

---

## 7. 实验方案（只写，未执行）

### 实验 E1（只读，可立即在下一轮只读阶段执行）：扩展“故障瞬间 PHY/SYSREG 快照”的观测点

- **目的**：补齐故障时 `block`/`phy_pcs`/PHY 窗口的读数缺口，判断 PHY 配置/电源控制位是否在故障前发生改变。
- **变量/对照**：唯一变量 = WiFi 负载/故障是否发生；对照组 = 同一 #18 健康启动的基线（本报告 §5 的 67/67 回读、block=4、pcs=2）。全程零写入。
- **方法 A（无需改内核，用户态只读）**：在 P1 手机运行一个只读采样脚本（Python + `/dev/mem` O_RDONLY mmap，250 ms 间隔），记录：
  `ELBI[0x000,0x004,0x008,0x010,0x014,0x074,0x088]`、`block(0x1005265c)`、`phy(0x15630000 + 0x00/0x04/0x08/0x0c/0x10/0x14/0x54/0x138/0x13c)`、`phy_pcs(0x156f00e4)`、`PMU(0x105c071c)`、`QCH(0x156e0f00)`、root config 前 4 字节、`/sys/bus/pci/devices/0000:01:00.0/link/*`；输出 JSONL 到本地只读挂载日志（或只打印到串口），采样失败记录 exc/timeout（`timeout` 包裹每次读，避免总线异常使进程卡死）。
- **方法 B（需另一批，#19 内核）**：在 0004 的 `exynos7420_wifi_first_bad_id()` 快照里追加读：
  - `block`、`phy_pcs`、`phy+0x54`（PWR_CTRL）、`phy+0x138`、`phy+0x13c`、PHY 0x00–0x17c 全 dump（复制 vendor `exynos_pcie_register_dump` 的 PHY 部分，只读）；
  - `phy` 关键 PLL/配置字（0x08/0x0c/0x14/0x10 等）；
  - `clk_summary` 里 `mout_fsys1_phyclk_sel0/1` 相关在内核外读不到的 TOP1 位（若可安全读则读，否则注明跳过）；PMU 其它位。
  采样点同时保留首次 brcmf 超时（6543.96）与首次 DBI 全 1（6586.20）的先后差。
- **成功/证伪判据**：
  - 若故障前/时 `block` 的 bit2/bit7、`phy_pcs`、`phy+0x54` bits[6:3]、PMA_CTRL0/1 或任一 CAL 配置字偏离 §5 基线 → **支持 PHY 配置/供电控制瞬态**；
  - 若这些值与健康基线逐位一致、且 LTSSM 仍在 0x11，同时只有 DBI 读全 1/brcmf 超时 → **削弱 PHY 瞬态假设**（仍保留“快于 250ms 的纯模拟瞬态”未定）；
  - 若 E1（用户态 250 ms 采样）在故障前抓到 LTSSM 先离开 0x11，随后才出现 root ID 全 1/brcmf 超时 → 支持“PHY/链路先坏”；若 root ID 先全 1、LTSSM 一直 0x11 → 支持 H 轴（DBI/AXI）优先。
- **预计耗时/风险**：方法 A 连续 1–24 h，CPU/IO 可忽略，只读；方法 B 构建+刷机+复现约半天，需另批（刷机/重启）。

### 实验 E2（需另批，破坏性但可恢复）：受控“WiFi PHY 26m 参考门控切断”正例实验

- **目的**：验证 0x156e0a0c bit28（`sclk_combo_phy_wifi1_26m_gated`，WiFi 专属）或 0x156e0a04 bit16（`sclk_phy_fsys1_gated`，与 UFS 共用，风险高，作为第二档）被切断时，硬件到底表现为何，和 #17 故障签名对比，建立“参考时钟丢失”的可证伪正例。
- **变量**：在已 link up、WiFi 空闲的 #18 上，单次 RMW 清 0x156e0a0c bit28（WiFi-only）；保持/恢复操作另做对照（写回原值，确认无副作用）。不碰 0x156e0a04 bit16 除非单独审批（会同时影响 UFS，需先确认 UFS 用 oscclk 24M 等，风险与回滚）。
- **观测**：写入前后每 50 ms 读 ELBI 0x074/0x008/0x088、`block`、`pcs`、root config ID、dmesg、IRQ47/58 计数；记录“LTSSM 何时离开 0x11”“root ID 何时变全 1”“是否出现 LINK_DOWN bit2”“是否恢复需要重启”。
- **证伪判据**：若切断 26m 后系统出现“LTSSM 立即离开 L0（≠0x11）+ link 掉线 + root DBI 可能仍可读”而 #17 是“LTSSM 一路 0x11 + root ID 全 1” → 说明 #17 不是该参考门控丢失的签名（反驳 G1 持续态）；若切断后精确复现 `special=0x2003c`、LTSSM 仍 0x11、DBI 全 1、IRQ 冻结 → 说明该时钟丢失与故障签名兼容（支持 G1 可能性）。同时记录上电恢复/重启是否恢复，界定可恢复性。
- **回滚**：写回原值、若未恢复则冷重启；提前备份本轮 #18 配置/镜像；不可在无 WDT/串口的会话中执行。
- **预计耗时/风险**：需另批；会杀 Wi-Fi，UFS 第二档可能影响根盘，需停机时段。

### 实验 E3（需另批，物理测量）：26 MHz（实际 24 MHz）参考时钟与 PHY 供电轨的示波器/逻辑分析仪测量

- **目的**：直接回答“参考时钟是否稳定 / PHY 供电是否瞬态跌落”，这是软件寄存器唯一超出软件寄存器回答范围的部分。
- **变量**：PHY 参考时钟源（TOP1 输出的 24/26 MHz 节点或 CLKREQ/PHY 参考测试点）、PHY 供电轨（原理图确认的 combo PHY 电源/PMU 0x105c071c 对应内部轨，若可引出测试点）、PMU bit0/WL_EN；对照 = 空闲 vs WiFi 打流/负载 vs 故障复现。
- **方法**：示波器供电轨用 AC 耦合高带宽探头设欠压/纹波触发；逻辑分析仪测参考时钟周期/丢失/占空比；触发源可用 GPIO（PERST/WL_HOST_WAKE）或软件在故障时翻转一个空闲 GPIO（需另批写 GPIO）；同步抓 `dmesg`/ELBI。无测试点时需先看原理图/维修点位，避免盲操作。
- **判据**：故障时参考时钟频率/幅度持续合规且供电轨无超出阈值的跌落 → **反驳** PHY 参考时钟/供电瞬态；出现时钟停摆/频偏或电压跌落与失联同步 → **支持**该假设。
- **预计耗时/风险**：需拆机/测试点测量，另批硬件工时；属于外部仪器项，未执行。

---

## 8. 未决点与建议（交接给 lead）

1. **最大缺口**：故障路径没有读 `block`/`phy_pcs`/PHY 窗口（0004 补丁范围之外）；#17 唯一故障侧带快照只有 ELBI/PMU/QCH/gates。E1 方法 A（只读、零固件改动）可在下一故障前直接跑；方法 B 作为 #19 诊断内核候选。
2. **PHY 参考时钟的可观测性**：7420 combo PHY 没有可用 PLL-lock 状态；唯一间接信号是 ELBI 0x074 低 5 位 LTSSM 和 `IRQ_SPECIAL bit2`。`PLL_LOCKED` 宏是 5440 IP，不是 7420。任何“确认 PHY PLL 正常”的结论都要靠链路训练成功或硬件仪器。
3. **频率口径**：BSP CAL 注释是 24 MHz gen1，DTS 桩写 26 MHz，实时 FSYS1 `phyclk_sel0` 实际选 24 MHz fin_pll（sel1 26 MHz 给 UFS embedded combo PHY）。这是既有移植记录里已知的“桩频率 vs 硬件”差距，与 F 轴重叠；在 link 启动并稳定工作的前提下，不构成本次故障的解释，但若以后 link 失败应先按 24 MHz 变体核对。
4. **当前证据排序**：G 轴相对 H 轴（DBI/AXI 根端口自身读全 1）没有优势；建议把“故障瞬间读 PHY/SYSREG/PCS + 供电轨”作为低成本补充观测，而不是优先改写 PHY 驱动。
