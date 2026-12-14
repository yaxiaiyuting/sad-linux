# D · 时钟 / 电源管理 / regulator / runtime PM 路径调查

- 调查对象：SM-G9209 (Exynos 7420)，WiFi = 157b0000.pcie / BCM4358 (0000:01:00.0)
- 事故内核：`7.4.0-rc5-dirty-camera #17`，boot_id `be39aa50-2331-4435-9c05-07f26c6ac220`
- 现场对照内核：`#18`（只读 SSH 快照，2026-12-14 12:37–12:46 UTC，手机当时 uptime 269–377 s）
- 约束：全程只读；未重启、未 unbind、未写 /sys、未加载模块、未执行破坏性实验。
- 命名约定：内核 DTS label 里 `pcie1` 就是 WiFi 节点 `pcie@157b0000`（驱动内部 `ch_num=1`，CMU_FSYS1）；`pcie0` 是 modem `pcie@155c0000`（`ch_num=0`，CMU_FSYS0，probe 被 deferred）。下文统一用 **157b0000（WiFi）/ 155c0000（modem）** 表述，避免 label 与大/小写混用。

---

## 0. 结论摘要

**12-13 这次故障不是 CMU_FSYS1 门控位被软件清掉导致的；"门控寄存器读回 0xffffffff" 不是异常，而是健康与故障状态下都相同的"全部门控使能"常态值。**

| # | 假设 | 判定 | 一句话依据 |
|---|---|---|---|
| H1 | 软件（CCF / 兄弟驱动 / 直接写寄存器）把 WiFi 的门控位清 0，导致 PHY 参考时钟/总线时钟消失 | **反驳** | 同内核健康启动 `pcie-close.jsonl.gz` 35 个样本、t=5.85–10209.85 s，5 个门控字始终 `0xffffffff`；故障后 `side.jsonl` 和 0004 快照同为 `0xffffffff`；PMU=1、QCH=1；0004 代码的掩码自检通过才会打印 ELBI 行 |
| H2 | "#15 换成 fixed-clock 桩 → CCF 丢了门控管理 → enable_count 与硬件位不一致（账本=1、硬件=0）" | **反驳（针对本故障机制）** | WiFi 的 CMU_FSYS1 门控位根本不在 `clk-exynos7.c` 的 `fsys1_gate_clks[]` 里，CCF 从来只管 UFS/MMC/GPIO 等位；它们只由 `exynos7420_pcie_gates_set()` 在 probe/remove 直接写。驱动无 runtime PM/suspend，运行期没有第二次写门控的路径。fixed-clock 桩的 enable_count 是纯软件账本 |
| H3 | 上游 `CMU_TOP1` 的真实门控/PLL 参考掉了，或 PHY 物理供电/晶振瞬态异常 | **未定（当时不可观测）** | TOP1 因 +0x000 SEA 未注册/禁读；mainline 用 fixed-clock 桩代替，软件不知道 TOP1 门控的真实硬件状态；DTS/驱动无 regulator 关联 |
| H4 | regulator `BUCK2`（S2MPB02，后摄 companion ISP 0.8 V）掉电导致 WiFi 失联 | **反驳** | 该 rail 是后摄专用（`cam_buck2`，i2c_s2mpb02 1-0059）；#17 启动日志 31.71 s `BUCK2: disabling` 之后 WiFi 又正常工作约 6512 s；#18 实时快照 `BUCK2=disabled` 而 WiFi 已关联；二者无软件/供电依赖 |
| H5 | ASPM L1 / runtime PM 进 D3 导致故障 | **部分反驳 / 未定** | #17 在 5.666 s 已施加 `l1_aspm=0, clkpm=0`，且 `power/control=on`、`runtime_suspended_time=0`、D0/active，故障仍发生；#18 实时 `lspci` 证实 LnkCtl = ASPM Disabled、ClockPM−、L1SubCtl1 全关。运行期 PM 不是本次"触发器"；但无故障瞬间的 LnkCtl 寄存器直读 |
| H6 | 故障点在控制器/链路/DBI-config 域，而不是时钟电源域 | **支持（侧带侧证）** | 故障后 ELBI 仍可读：`IRQ_SPECIAL=0x2003c`（bit2 = LINK_DOWN 置位，驱动 `pci-exynos7420.c:71-72`）、IRQ_LEVEL=0x18、LTSSM 低 5 位=0x11(L0)、DSTATE=0；同一 CMU_FSYS1 块内 QCH=1、MUX/DIV 与健康态逐字相同。时钟/电源侧带资源全部可读且处于"使能"值 |

---

## 1. 对 lead 五问的逐条回答

### Q1. 5 个门控寄存器同时 `0xffffffff` 而 qch=0x1，最可能的物理含义？

**最可能是正常态：这 5 个 `ENABLE_*` 是门控使能寄存器，bit=1 表示该门控打开；健康启动里它们一直就是 `0xffffffff`。不是 CSM/总线错误，也不是寄存器子域被关门。**

- 同一内核 `#17`、更早的健康启动 `d5482dac…` 的侧带记录 `after/pcie-close.jsonl.gz`：35 个样本（t=5.84689 s … 10209.847034 s）里 `gates.800/900/a04/a08/a0c` **全部为 4294967295 = 0xffffffff**，`pmu=1, qch=1`，`mux/mux11/mux12 = 0x10020000/0x11111000/0x11011100`、`divider=0`、`ltssm=0x11`、`dstate=0`。`pcie-0945.jsonl.gz` 34 点同样。
- 事故启动的 `side.jsonl`（t=21345.09 s，故障后稳定段，24 个样本 0 次跳变）以及 0004 在 t=6586.134 s 的首次快照也是同一组 `0xffffffff`。
- 数值语义来自驱动本身：`pci-exynos7420.c:405-444` 开时钟用 `val |= MASK`，关时钟用 `val &= ~MASK`；寄存器名是 `ENABLE_ACLK_FSYS1` / `ENABLE_PCLK_FSYS1` / `ENABLE_SCLK_FSYS11/12/13`（`pci-exynos7420.c:84-88`）。所以 1=开，不是 1=故障。
- 反证"总线读失败"：同一次 0004 快照里 `qch=readl(0x156e0f00)=0x1`、`pmu=readl(0x105c071c)=0x1` 都是合理非全 1 值；`side.jsonl` 里同一 CMU 块的 `mux`（0x200/0x204/0x208）和 `divider`（0x600）读出稳定的非全 1 值；并且共享同一组门控位的 UFS 在故障后继续读写根分区数小时。若 CMU_FSYS1 从机/桥不可读，不可能只有这 5 个字返回全 1 而 0xf00、0x200 等正常。
- 关键反向条件：`patches/peripheral/0004-g9209-wifi-first-bad-id.patch:70-78` 在读 ELBI 之前，先检查 `(~ac & ACLK_MASK) || (~pc & PCLK_MASK) || (~s11 & MASK11) || (~s12 & MASK12) || (~s13 & MASK13)`；**任一 WiFi 门控位缺失就 `goto clocks`，不会打印 ELBI 行**。事故日志里 ELBI 行确实打印了（`kernel.jsonl.gz` t=6586.13），说明此刻 5 个寄存器里的全部 WiFi 掩码位都是 1。

注：`0xffffffff` 对 **DBI/config 窗口**读值是"无响应/设备不可达"的惯例；对 **CMU 门控使能寄存器**是"全开"。同一个数值在两处含义相反，这次线索的"矛盾点"来自把两种语义混用了。

### Q2. 0x800/0x900/0xa04–0xa0c 与 0xf00 是否同一 power domain / 同一 APB 桥？

- 物理上都在 **CMU_FSYS1 的同一个 4 KiB 寄存器页**（`0x156e0000–0x156e0fff`），同一外设从机；没有为 0x800–0xa0c 与 0xf00 分别建模的 power domain、门控或独立桥。
- 源码/DT：
  - `arch/arm64/boot/dts/exynos/exynos7.dtsi:491-505`：`clock_fsys1: clock-controller@156e0000`，`compatible="samsung,exynos7-clock-fsys1"`，`reg = <0x156e0000 0xd00>`；**没有 `power-domains` 属性**。
  - 因为 mainline 的 CMU 节点只覆盖到 `0xd00`，所以 0xf00 的 Q-channel 不在 `clock_fsys1` 的 DT 资源里，而由 157b0000 节点的 `"cmu"` 资源单独映射：`exynos7420-zeroflte.dts:1532`（`<0x00 0x156e0f00 0x00 0x04>`）和 `:1534`（`"gates"` = `<0x00 0x156e0000 0x00 0x0d00>`）。这是 Linux 映射划分，不是硬件分成两个电源域。
  - `clk-exynos7.c:1107-1116` 定义了同一块内的 `MUX_SEL_FSYS10/11/12`(0x200/204/208)、`DIV_FSYS1`(0x600)、`ENABLE_ACLK_FSYS1`(0x800)、`ENABLE_PCLK_FSYS1`(0x900)、`ENABLE_SCLK_FSYS11/12/13`(0xa04/0xa08/0xa0c)。`clk-exynos7.c:1141-1150` 的 `fsys1_clk_regs[]` 一起注册这些寄存器。
  - 同一文件 `:648-653` 的注释特别说明 `aclk_fsys1_200`（TOP1 的 ENABLE_ACLK_TOP13 bit24）**是访问 CMU_FSYS1 寄存器所必需的**，并把它设为 `CLK_IS_CRITICAL`。本板 TOP1 节点被删、用 `fsys1_aclk200` fixed-clock 桩代替（`exynos7420-zeroflte.dts:32-48`），这部分真实硬件门控软件不可见；但 QCH（同一 CMU_FSYS1 块）读得出来，说明 CMU_FSYS1 的访问时钟/总线路径当时是活的。
- 以上说明：不存在"0x800–0xa0c 这一小段被单独关门而 0xf00 还开着"的合理硬件结构。

### Q3. 门控寄存器读回全 1 说明什么——被清了？读数不可靠？

- 说明 **门控位全部为 1 = 全开，没有任何一位被清**。若"门控位被清"应当看到对应位变 0（如 `ac & 0x01323e00` 少位），而不是全 1。
- 读数可靠性：健康启动同值（35 点）、故障后稳定（24 点）、同块 QCH/MUX/DIV 均匀正常、UFS 同寄存器组里的门控位保持工作——所以"读数不可靠/总线错误"解释不成立。
- 唯一无法由这些读数排除的：**门控位=1 只证明门控使能请求在**，不能证明上游晶振/PLL 实际出波或 PHY 物理供电没瞬态跌落；这属于 H3（未定），见 §7。

### Q4. 6586.134 与首次固件超时 6543.962 相隔 42 秒——谁先谁后？

**0004 的代码时序无法把"门控字变成 ffffffff"和 DBI 死掉排序；而且门控字不是"后来变成 ffffffff"，健康态本来就是。能确定的只有观测时间线：**

- `0004` 的快照只在 `exynos7420_pcie_rd_own_conf()` 读到 **root vendor/device dword = U32_MAX** 时触发一次：`0004-...patch:95-104`（`devfn==0 && where==PCI_VENDOR_ID && size==4`），进入 `exynos7420_wifi_first_bad_id()`（`:47`）后先读 pmu/qch/5 个门控字，再读 ELBI。也就是说 **6586.13 这组寄存器读是在"首次检测到 root ID 全 1"的调用里发生的**，不是定时器，也不是超时回调（超时回调属于 #18 的 0008，不在 #17 内核里）。
- 触发这次 root ID 读的是 `wifi-recover.timer`（`OnBootSec=5min, OnUnitActiveSec=60s`）里的 `wifi-recover.sh` → `g9209-pcie-samples.py --link-state`。`link_state()`（`tools/g9209-pcie-samples.py:65-77`）先读一次 `/sys/.../config` 前 4 字节，返回 `ffffffff` 时 `sleep(0.25)` 再读一次确认。`summary.json` 记录 `firstRootOnesReadNs = 6586200471522`（第一次读结束，6586.200472 s），`watch.log` 记录 P 状态落盘时间 22:01:57.540045083 +0800（`summary` 中收到 6586.487319 s）。两次确认之间 250 ms 与代码一致。
- 在这个 60 s 周期、且**只有健康判据失败才调用 link_state**的脚本里，6543.96 第一次超时之后的下一次 timer 才触发 `--link-state`。上一次 timer 轮次在 6543.96 之前（约一个 60 s 周期前），当时健康判据仍成立，脚本会在健康分支早退，**不读 root config ID**。此前内核缓存的 root ID 成功记录是 `dbi.json`：`id` before = 3375.154577 s（`a574144d`），ones = 6586.200472 s（`ffffffff`）；子设备 cfg0 最后成功读 `cfg.json` 也是 3375.154723 s（`43e914e4`）。`summary.json` 里 `lastMSIReadNs = 6539486153716` 是 DW MSI handler 读 `PCIE_MSI_INTR0_STATUS` 的最后一次（值 0x4），不是根口 ID 读。
- 所以 DBI root ID 真正失效时间只能界定在 **(3375.15 s, 6586.20 s]**；首次固件超时 6543.962 s 与首次观测到 root 全 1 之间隔 **42.238 s**，但 42 s 只是轮询/检测延迟，不能证明"DBI 在 6543 还活着、后来才死"；也不能证明它 6543 就已死。（首次超时是 brcmf 等 MSI 完成 2 s 超时，命令大概 6541.96 s 发出；最后一次 MSI 完成处理读是 6539.486 s。）
- 门控字方面：没有 6543 s 的采样，只有 6586.13 s 采样；但 **健康基线整段都是全 1**，且故障值与健康值完全一致，没有"后来才变成全 1"的证据；看门狗/0004 从未记录到任何门控位变化。

### Q5. `link=0x3b01f11 dstate=0x0 special=0x2003c en_special=0x1 pulse=0x100 level=0x18` 说明什么？

同内核早先健康启动（d5482dac，`side-comparison.json`/`pcie-close.jsonl.gz` 35 点）对齐：

| 寄存器 | 健康（#17 另一次启动） | 事故（#17 boot be39aa50） | 解读 |
|---|---|---|---|
| `IRQ_SPECIAL`(0x008) | `0x60000`（35/35） | `0x2003c` | `0x2003c = 0x20000 + 0x3c`；bit2 对应 `EXYNOS7420_PCIE_IRQ_LINK_DOWN`（`pci-exynos7420.c:71-72`；原厂驱动以 SPECIAL bit2 判定断链，见 `docs/WiFi第二次失联-静默断链取证-20261211.md:150-158,303`）。健康态 bit2=0。同时 bit3/4/5 置位、bit18 由 1 变 0（本树未定义这些位，不能进一步命名）。**说明硬件确实锁存过一次 link-down 事件** |
| `IRQ_EN_SPECIAL`(0x014) | `0x0`（35/35） | `0x1` | 驱动 host_init 明确写 0（`pci-exynos7420.c:660`）且从不写 1；健康=0、故障=1，说明有当前驱动之外的硬件/状态机制把它置位，具体来源未知。注意不是"link-down 中断使能"——那是 `IRQ_EN_LEVEL` bit4，本故障 `EN_LEVEL=0x2` 未开 |
| `IRQ_PULSE`(0x000) | `0x0` | `0x100`（bit8） | 驱动只定义了 bit0/2/4/6（INTA–D，`:66-68`）和把 MSI 使能放在 LEVEL（`:656-660`）；bit8 含义本树未定义。由 0 变 1 是一个未清 / 新锁存事件；因为 GIC/MSI 计数冻结（154900 不涨），handler 不再运行，也就没人 W1C |
| `IRQ_LEVEL`(0x004) | `0x18` | `0x18` | bit3/bit4；bit4 在健康建链时也会 latch（`docs/WiFi第二次失联…:158`），不能作为断链判据 |
| `IRQ_EN_LEVEL`(0x010) | `0x2` | `0x2` | 只开 MSI（bit1），未开 link-down 通知 bit4（`:656-660`），所以 dmesg 没有 "PCIe link down event" 不代表没断链；且中断本身没送到 GIC，handler 没机会打印 |
| `RDLH_LINKUP`(0x074) | 低 5 位=`0x11` | `0x3b01f11`，低5位=`0x11` | `link_up()` 只取 `&0x1f`，0x11 在 `0x0d..0x15` 内判为 up（`pci-exynos7420.c:299-302`）→ 读数当时 LTSSM 状态机仍报 L0；高 16 位在健康采样里本来就频繁变化（前档案：59 种完整链路字，变化位 0x00ffff00）。**单点 L0 不能证明链路一直正常** |
| `DSTATE`(0x088) | `0x0` | `0x0` | 与健康相同；本树未给此寄存器位定义，不能当电源状态证据 |
| `PMU`(0x105c071c) / `QCH`(0x156e0f00) | `0x1` / `0x1` | `0x1` / `0x1` | 驱动写的 PHY 电源控制位（`pci-exynos7420.c:844`）和 Q-channel force-on（`:621-623`）都保持为 1 |

**小结**：ELBI/侧带说明"控制器侧仍活着、状态机报 L0，但 LINK_DOWN 状态被锁存、中断没有送达 GIC、MSI/DBI 停摆"；与之对比，CMU 门控、QCH、PMU、MUX/DIV 全部保持健康态值。这更像控制器/链路/DBI 访问域的问题，而不是 CMU_FSYS1 门控被关。

---

## 2. CMU_FSYS1 源码分析

### 2.1 CMU_FSYS1 域内所有 mux/div/gate 与归属

`drivers/clk/samsung/clk-exynos7.c:1107-1219`（`samsung,exynos7-clock-fsys1`）：

| 类型 | 时钟/寄存器位 | 归属 | 说明 |
|---|---|---|---|
| MUX | `mout_fsys1_phyclk_sel1` `MUX_SEL_FSYS10`(0x200) bit16 w2 | 共享 | 父：fin_pll / fin_pll_26m / sclk_phy_fsys1_26m |
| MUX | `mout_fsys1_phyclk_sel0` 0x200 bit20 w2 | 共享 | 同上 |
| MUX | `mout_aclk_fsys1_200_user` 0x200 bit28 w1 | 共享 | 父：fin_pll / aclk_fsys1_200(板级桩) |
| MUX | `mout_sclk_mmc1_user` / `mout_sclk_mmc0_user` `MUX_SEL_FSYS11`(0x204) bit24/28 | MMC（本板删节点） | |
| MUX | `mout_sclk_ufsunipro20_user` 0x204 bit20 | UFS | |
| MUX | `mout_phyclk_ufs20_rx1/rx0/tx0_symbol_user` `MUX_SEL_FSYS12`(0x208) bit16/24/28 | UFS PHY | |
| DIV | `dout_pclk_fsys1` `DIV_FSYS1`(0x600) bit[1:0] | 共享 | 供 aclk_ufs20_link 等 |
| GATE | `sclk_ufsunipro20_user` `ENABLE_SCLK_FSYS11`(0xa04) bit20 | UFS | `:1182-1184` |
| GATE | `aclk_mmc1` / `aclk_mmc0` `ENABLE_ACLK_FSYS1`(0x800) bit29/30 | MMC | `:1186-1189` |
| GATE | `aclk_ufs20_link` 0x800 bit31 | UFS | `:1191-1192` |
| GATE | `pclk_gpio_fsys1` `ENABLE_PCLK_FSYS1`(0x900) bit30 | GPIO FSYS1 | `:1193-1194` |
| GATE | `phyclk_ufs20_rx1/rx0/tx0_symbol_user` `ENABLE_SCLK_FSYS12`(0xa08) bit16/24/28 | UFS PHY | `:1196-1204` |
| GATE | `oscclk_phy_clkout_embedded_combo_phy` 0xa08 bit4 | UFS 24MHz 晶振 | `CLK_IS_CRITICAL`，`:1211-1214`（#15 修复） |
| GATE | `sclk_combo_phy_embedded_26m` `ENABLE_SCLK_FSYS13`(0xa0c) bit24 | UFS | `CLK_IGNORE_UNUSED`，`:1216-1218` |
| **未在 CCF 注册** | **WiFi 157b0000 专用门控位** | **PCIe 驱动直接写** | 见 §2.2 |

**结论**：`clk-exynos7.c` 的 FSYS1 gate 表里 **没有一条是 WiFi PCIe 通道的位**；CCF 管理的只有 UFS/MMC/GPIO/OSC。WiFi 的 CMU_FSYS1 门控只通过 `gates_base` 直接寄存器写。

### 2.2 WiFi 驱动写了什么、持有几个时钟

`drivers/pci/controller/dwc/pci-exynos7420.c`：

| 位置 | 内容 |
|---|---|
| `:84-88` | FSYS1 寄存器偏移：0x800/0x900/0xa04/0xa08/0xa0c |
| `:90-103` | WiFi 专用门控掩码：ACLK `BIT(9,10,11,12,13,17,20,21,24)`、PCLK `BIT(22,26,28,29,31)`、SCLK11 `BIT(0,8,12,16)`、SCLK12 `BIT(8,12)`、SCLK13 `BIT(28)`；注释明确排除 UFS 的 ACLK BIT(18)/PCLK BIT(27)（#15 修复） |
| 与 CCF 表对比 | 上述掩码与 §2.1 里 CCF 管理的位 **没有交集**（UFS bit31/30/20/16/24/28/4 等均不在掩码里；`0xa0c` WiFi 只用 bit28，UFS 用 bit24；`0x900` WiFi 用 bit22/26/28/29/31，CCF 用 bit30） |
| `:150-154` | `clk_bulk_data`：`aclk`、`sclk_phy`、`sclk_phy_26m` |
| `:799-809` | probe 先 `devm_clk_bulk_get_optional_enable()`（无 `clk_prepare_enable` 分开调用），再打印 `held 3 PCIe clocks`；#18 开机 dmesg 0.138735 s 确认 `held 3 PCIe clocks` |
| `:336-447` | `gates_set(ep, true/false)`：ch1 对 5 个 FSYS1 寄存器读-改-写，仅 OR/AND 上述掩码 |
| `:839-844` | probe 中 `gates_set(ep,true)`、拉高 `wl-en-gpio`、`pmu_power(true)`、`phy_all_power_down(false)`；其中 `wl-en` 只在这里拉高，之后不再动 |
| `:878-899` | 只有 probe 失败路径 / `remove()` 才 `gates_set(ep,false)`、`pmu_power(false)`、拉低 wl-en。**运行期没有任何调用** |
| 全文 grep | `pci-exynos7420.c` **无** `regulator`、**无** `pm_runtime*`、**无** `dev_pm_ops`/`suspend`/`resume`、**无** `clk_disable_unprepare` 运行期调用 |

### 2.3 DTS：pcie 节点时钟与供电

`arch/arm64/boot/dts/exynos/exynos7420-zeroflte.dts`：

- `:43-48` `fsys1_aclk200` fixed-clock 200 MHz，output-name `aclk_fsys1_200`
- `:67-72` `fsys1_phy` fixed-clock 26 MHz，output-name `sclk_phy_fsys1`
- `:73-77` `fsys1_phy26m` fixed-clock 26 MHz，output-name `sclk_phy_fsys1_26m`
- `:1525-1569` 157b0000（WiFi）：`:1532` cmu 映射 0x156e0f00，`:1534` gates 映射 0x156e0000/0xd00；`:1565-1568` `clocks = <&fsys1_aclk200>, <&fsys1_phy>, <&fsys1_phy26m>`，`clock-names = "aclk","sclk_phy","sclk_phy_26m"`；`:1549` 只有 `wl-en-gpios`、`:1548` `perst-gpios`，**没有任何 `*-supply` / regulator 引用**
- `:2216-2249` 155c0000（modem，ch0）：`:2245-2249` 用 `<&fsys0_aclk200>, <&fsys0_fin_pll_26m>, <&fsys0_fin_pll_26m>`；`:2219` `samsung,deferred-poweron`；与本故障 WiFi 节点时钟互相独立
- 注释 `:1553-1564` 记录了 #15 为何必须用 fixed-clock 桩：原写法把 TOP1 的宏 ID 10/11/12 传给 `&clock_fsys1`，撞成 UFS PHY 的 3 个时钟（10=PHYCLK_UFS20_TX0_SYMBOL_USER、11=OSCCLK_PHY_CLKOUT_EMBEDDED_COMBO_PHY、12=SCLK_COMBO_PHY_EMBEDDED_26M），使 157b0000.pcie 成为 UFS 24MHz 晶振门控唯一持有者，unbind 即打死根分区

### 2.4 "#15 fixed-clock 桩" 对 157b0000 的实际影响

- DTS 的三个时钟现在是 **无硬件动作的 fixed-clock 桩**；驱动的 `clk_bulk_get_optional_enable()` 只增加桩的 CCF 引用计数，不写任何硬件门控寄存器。`clk_summary` 里 `aclk_fsys1_200`/`sclk_phy_fsys1`/`sclk_phy_fsys1_26m` 的 `enable_cnt` 1/2 只是账本，不能证明硬件时钟在输出。
- 真正决定 157b0000 硬件门控状态的是 5 个 `ENABLE_*` 寄存器的位。由于这些位**根本不在 CCF 的 gate 表里**，即使驱动没有"持有"它们，CCF 的 `clk_disable_unused()`/兄弟时钟操作也不会去清它们 —— 所谓"CCF 账本 enable_count=1 但硬件位=0"的盲点，对这 5 个字在结构上不适用。
- 另外 cmdline 带 `clk_ignore_unused pd_ignore_unused`；#17 开机日志 1.36 s 明确打印 `clk: Not disabling unused clocks`、1.37 s `PM: genpd: Not disabling unused power domains`。即使 CCF 有管理位，本次也没做 unused clock 清理。
- 保留的风险（不是本次已证实的机理）：
  1. **TOP1 真实上游门控/晶振不可观测**：`clk-exynos7.c:633-657` 的 TOP1 gate 在 ENABLE_SCLK_TOP1_FSYS1/FSYS11/ACLK_TOP13 里，但本板 `clock_top1` 节点被 `delete-node`（`exynos7420-zeroflte.dts` 末尾 `exynos7.dtsi` 的 `clock_top1`；文件头注释说明 TOP0/TOP1/TOP 被禁以免总线挂死），改由 fixed-clock 桩代替。桩无法反映 TOP1 门控位/晶振是否被硬件或别的主控关掉；
  2. **直接 RMW 无跨驱动锁**：`gates_set()` 对共享的 5 个寄存器做 read-modify-write，与 CCF/UFS 的寄存器 RMW 没有共同锁；若并行发生理论上可丢位。但运行期只有 probe 时一次 `gates_set(true)`，之后没有第二次；UFS 运行期也没有在故障窗口发生门控位改变（clk_summary 全程 enable_cnt=1），未发现竞态证据。

### 2.5 regulator 与 runtime PM

- **regulator**：
  - `exynos7420-zeroflte.dts:1548-1549`（157b0000）只有 PERST/WL_EN GPIO，无 supply；`exynos7420-zeroflte-camera.dtsi:19-25` 的 `cam_buck2: buck2`（S2MPB02 @1-0059，`CAM_RAIL(800000)`）是后摄 companion ISP 供电，`buck1` 为 `KEEP_BOOT_RAIL`。实时 #18：
    ```
    BUCK1 enabled  (/sys/devices/platform/i2c-s2mpb02/i2c-1/1-0059)
    BUCK2 disabled (/sys/devices/platform/i2c-s2mpb02/i2c-1/1-0059)
    vdd_atlas enabled / vdd_apollo enabled (/sys/devices/platform/i2c-s2mps15/i2c-2/2-0066)
    ```
    主 PMIC 的 S2MPS15 BUCK2 在 DT 里 regulator-name 是 `vdd_atlas`（CPU A57，`exynos7420-zeroflte.dts:1059-1065`），不是 S2MPB02 的 `BUCK2`，不要混淆。
  - `#17` 日志 t=31.71 s：`BUCK2: disabling`（S2MPB02 buck2 因无 consumer 被 regulator core 关掉）；之后 WiFi 一直工作到 t≈6544 s（约 6512 s 后）；#18 实时 BUCK2 仍 disabled 而 `wlp1s0` 已关联 `CMCC-YKPt-5G`（channel 48）。所以 BUCK2 与 WiFi 无因果。
  - 驱动不调用任何 regulator API；UFS 自己也没有 vdd-hba/vcc/vccq/vccq2 supply（启动日志 `assuming enabled`）。
- **runtime PM**：
  - `pci-exynos7420.c` 没有任何 PM 回调（grep 无 `pm_runtime`/`suspend`/`resume`/`dev_pm_ops`）。
  - 实际起作用的是部署的 `/usr/local/libexec/g9209-wifi-pcie-tune.sh`（#17 `tune-unit.log` 与其一致，开机 `tune.log` 5.666 s）：写 `l1_aspm=0`、`clkpm=0`、根端口与端点 `power/control=on`、父中断 IRQ47 亲和 CPU2。
  - #17 故障后 `power-irq.log`（t=21682 s）：`0000:00:00.0` 和 `0000:01:00.0` 均 `power_state D0`、`runtime_status active`、`runtime_suspended_time 0`、AER 全 0；`aspm-cached.log`（t=21407 s）：`l1_aspm 0`、`clkpm 0`。`tune.log` 5.666 s：`l1_aspm=0 irq=47 affinity=2`、`clkpm 0`。
  - #18 实时只读 `lspci -vv` 实证（tune 服务已运行）：端点 `LnkCap: ASPM L0s L1`，`LnkCtl: ASPM Disabled; RCB 64 bytes, LnkDisable- CommClk+`，`ClockPM-`；根端口 `LnkCap: ASPM L1`，`LnkCtl: ASPM Disabled`；两端 `L1SubCtl1: PCI-PM_L1.2- PCI-PM_L1.1- ASPM_L1.2- ASPM_L1.1-`。说明 sysfs 的 `l1_aspm=0/clkpm=0` 通过 PCI core 确实落到了 LnkCtl/L1SubCtl1 硬件寄存器，而不是只改缓存标志（至少健康 #18 启动如此）。
  - #18 实时 `power/`：`control=on`、`runtime_status=active`、`runtime_suspended_time=0`、`runtime_active_time≈376227 ms` ≈ uptime 376.6 s，说明从开机起从未 runtime suspend。
  - 无法回溯 #17 故障瞬间的 LnkCtl 寄存器；#17 只有 sysfs 缓存读数，但结合开局就写入、故障后 runtime_suspended_time=0，**"runtime PM 进 D3/ASPM L1 触发本次故障"缺少可支持证据**。

---

## 3. 证据列表（带出处）

| ID | 证据 | 出处 |
|---|---|---|
| D1 | 健康启动同内核 `#17`（boot `d5482dac…`）：`pcie-close.jsonl.gz` 35 个样本 t=5.84689–10209.847034 s 的 `gates` 全 `0xffffffff`，`pmu=1,qch=1,mux=0x10020000,mux11=0x11111000,mux12=0x11011100,divider=0,ltssm=0x11,dstate=0`；`pcie-0945.jsonl.gz` 34 点同样 | `src/linux-7.4-rc5-g9209-camera-build/wifi-diagnostic-20261213-0641/after/pcie-close.jsonl.gz`、`.../after/pcie-0945.jsonl.gz`（本次 Python 汇总） |
| D2 | 事故启动 `#17`（boot `be39aa50…`）t=6586.13 日志：`Wi-Fi loss ELBI special=0x2003c en_special=0x1 pulse=0x100 level=0x18 link=0x3b01f11 dstate=0x0`；紧接着 `Wi-Fi root ID all ones pmu=0x1 qch=0x1 ac=0xffffffff pc=0xffffffff sclk=0xffffffff/0xffffffff/0xffffffff` | `src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/kernel.jsonl.gz`，t=6586.13 两条 `dev_warn`（时间由 `_SOURCE_MONOTONIC_TIMESTAMP/1e6` 秒换算） |
| D3 | 故障后稳定侧带 `side.jsonl`（t=21345.09 s，24 样本 0 跳变）：`gates` 5 个全 `0xffffffff`、`pmu=1,qch=1,mux/mux11/mux12/divider` 与 D1 逐字相同；`special=131132(0x2003c),enSpecial=1,pulse=256(0x100),level=24(0x18),enLevel=2,ltssm=17(0x11),dstate=0` | `.../wifi-incident-20261213-1806/side.jsonl`；`side-comparison.json`（healthy vs incident） |
| D4 | 0004 代码：从 ELBI 快照是否打印的门控掩码检查；以及只在 root vendor/device dword 读 U32_MAX 时触发 | `patches/peripheral/0004-g9209-wifi-first-bad-id.patch:47,62-92,95-104`（门控检查 `:70-78`；触发 `:102-104`） |
| D5 | CMU_FSYS1 寄存器定义/CCF 门控表/无 power-domains；CMU_FSYS1 总线时钟 aclk_fsys1_200 的 critical 注释 | `src/g9209-inst/drivers/clk/samsung/clk-exynos7.c:1107-1116,1141-1150,1153-1218,624-657`；`arch/arm64/boot/dts/exynos/exynos7.dtsi:491-505` |
| D6 | WiFi 门控掩码与 UFS 位不重叠；驱动时钟列表、probe 持有、gates_set、remove、无 regulator/PM 符号 | `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c:84-103,150-154,336-447,799-809,839-844,878-899`；全文 grep 无 `regulator\|pm_runtime\|suspend\|resume` |
| D7 | DTS：fixed-clock 桩；157b0000 时钟与资源；无 supply；155c0000 独立 FSYS0 时钟；#15 注释 | `src/g9209-inst/arch/arm64/boot/dts/exynos/exynos7420-zeroflte.dts:43-48,67-77,1525-1569,2216-2249`；`:1553-1564`；S2MPB02 `exynos7420-zeroflte-camera.dtsi:19-25`；S2MPS15 BUCK2=vdd_atlas `exynos7420-zeroflte.dts:1059-1065` |
| D8 | 故障窗口内核日志无时钟/电源事件：t=25–6586 之间匹配 `clk/clock/regulator/aspm/suspend/resume/runtime_pm/PM:` 的消息只有 25.20 s、4537.51 s 的显示/IOMMU 日志和 41.62 s 的 dummy regulator；无 `PM: suspend entry`、无 `No clock`、无 `clk_disable`；1.36 s `clk: Not disabling unused clocks`；`BUCK2: disabling` 31.71 s；cmdline 含 `clk_ignore_unused pd_ignore_unused` | `.../wifi-incident-20261213-1806/kernel.jsonl.gz`（本次 Python 过滤） |
| D9 | 时序：`summary.json` lastMSIReadNs=6539486153716、firstRootOnesReadNs=6586200471522、lastRecordedChildReadNs=3375154722554；`dbi.json` id before=3375154574469..3375154576636 (a574144d)、ones=6586200469438..6586200471522 (ffffffff)；`cfg.json` last cfg0=3375154722554 (43e914e4)；`watch.log` P 状态时间 22:01:57.540045083 +0800；`wifi-recover.timer` 60 s、`tools/g9209-pcie-samples.py:65-77` 250 ms 二次确认 | 同目录 `summary.json, dbi.json, cfg.json, watch.log`；`device-config/wifi-recover.timer`；`tools/g9209-pcie-samples.py` |
| D10 | 部署调优脚本与实测：tune 5.666 s 写 l1_aspm=0/clkpm=0/control=on；故障后 D0 active、runtime_suspended_time=0；`aspm-cached.log` 0/0 | `.../wifi-incident-.../tune.log,power-irq.log,aspm-cached.log,tune-unit.log`；部署脚本 `/usr/local/libexec/g9209-wifi-pcie-tune.sh`（#18 只读 SSH 读取，与 tune-unit.log SHA 记录对应） |
| D11 | #18 实时只读快照（uptime 376 s）：`clk_summary` 中 fixed 桩 `aclk_fsys1_200` enable_cnt=2（157b0000.pcie aclk + 子 mux）、`sclk_phy_fsys1`=1（157b0000.pcie sclk_phy）、`sclk_phy_fsys1_26m`=2（157b0000.pcie sclk_phy_26m + 子组合 PHY）；UFS 时钟 `aclk_ufs20_link/sclk_ufsunipro20_user/phyclk_ufs20_*` 均 enable_cnt=1、consumer 15570000.ufs / 15571800.ufs-phy；`oscclk..._combo_phy`=1；无 WiFi 专用 CCF 门控条目 | 只读 SSH `192.168.5.34`，2026-12-14 12:44–12:46 UTC |
| D12 | #18 实时 `lspci -vv`（tune 后）：端点 LnkCap ASPM L0s L1，LnkCtl ASPM Disabled / ClockPM−；根端口 LnkCap ASPM L1，LnkCtl ASPM Disabled；两端 L1SubCtl1 全 −；链路 2.5 GT/s x1，根端口 DLActive+；`wlp1s0` 已关联 CMCC-YKPt-5G | 只读 SSH `lspci -vv -s 0000:01:00.0 / 0000:00:00.0`、`iw dev`、`/sys/.../power/*` |
| D13 | #18 实时 regulator：`BUCK2`(i2c_s2mpb02/i2c-1/1-0059) `disabled`，`BUCK1` 同设备 `enabled`；`vdd_atlas`/`vdd_apollo`（i2c_s2mps15/2-0066）enabled；WiFi 正常联网 | 只读 SSH 遍历 `/sys/class/regulator/regulator.*/{name,state}` 及 device 路径 |
| D14 | 既有复盘文档已记录：#16 及 #17 故障后 FSYS1 门控字与健康态相同（均为 ffffffff），只是当时无法判断是否存在更早的瞬时变化；原厂驱动用 IRQ_SPECIAL bit2 判 link-down，本驱动 IRQ_EN_LEVEL 仅 2 未开 link-down notify；`IRQ_LEVEL[4]` 健康建链也 latch | `docs/WiFi第二次失联-静默断链取证-20261211.md:150-158,295-306,555-575`；`docs/SM-G9209-WiFi失联与连接状态滞后-20261213.md:30-31` |

---

## 4. 时序重建（单调秒）

```
t≈3375.154577  dbi.json id before: root vendor/device 0xa574144d（该内核缓存里最后一次成功 4 字节 root ID 读）
t≈3375.154723  cfg.json cfg0 子设备 0x43e914e4
        （此后到 6586 无 root ID 缓存读；0006 history 的 edge.before 被每次成功读覆盖，故 3375 是最后一次成功）
t≈6539.486154  lastMSIReadNs：DW MSI handler 最后一次读 MSI status = 0x4（之后无 MSI 完成）
t≈6541.96      由 brcmf 2 s query timeout 反推的首条 query 发出（约）
t≈6543.962     第一条 brcmf_msgbuf_query_dcmd Timeout（连续超时开始；每 ~6 s 一条）
t≈6586.13      kernel.jsonl: "Wi-Fi loss ELBI ..." + "Wi-Fi root ID all ones pmu=1 qch=1 ac/pc/sclk=ffffffff..."
               （0004 仅在 root conf dword 读 = U32_MAX 时触发，此快照=该次调用内读数）
t≈6586.200472  ktime 结束：firstRootOnesReadNs（第一次读 root /config 前 4 字节返回 ffffffff）
t≈6586.450     250 ms 后第二次读仍 ffffffff → link_state() == "lost"
t≈6586.487319  wifi-recover 写 P 状态（watch.log 22:01:57.540 +0800）
（之后 21345 s 的 side.jsonl：门控/PMU/QCH/MUX/DIV 仍与开机健康值相同；interrupts 154900 冻结）
```

注意：`#17` 内核在 t=6586 时只有 0004（无 0008 的 timeout 回调），所以 **6586.13 是第一次 root ID 读失败触发，而非超时回调触发**；首个固件超时与第一次 root ID 观测之间没有共享代码路径，不能互证"同时发生"。

---

## 5. 控制变量实验（只写方案；E1 只读可立即执行，E2/E3 需另批）

> 共同约束：不改变当前线上机配置；实验前固定内核/DTB/cmdline/负载脚本；所有时间戳用 CLOCK_MONOTONIC；每次只改一个变量；保留 USB 串口/可重启余量；不 unbind 157b0000（#15 事故已证明可连带打死 UFS）。

### E1（只读、可立即做）门控/时钟账本连续记录，检验"故障前门控位是否下跌"

- **假设 H_D1**：失联由 WiFi 的 CMU_FSYS1 门控位被清 0 引起（软件/CCF/兄弟驱动/寄存器竞态）。
- **变量**：时间（健康段 vs 首次异常段）；观测对象 = 5 个 `ENABLE_*` 全字（不仅掩码位）、`QCH`、`PMU`、`MUX_SEL_FSYS10/11/12`、`DIV_FSYS1`，外加 `clk_summary` 中 fsys1 相关 enable_cnt（fixed 桩 + UFS 管理的门控）、`/proc/interrupts` IRQ47/58、以及 brcmf timeout 计数。
- **对照**：同一启动健康段；历史健康启动 `d5482dac` 的 `pcie-close.jsonl.gz`（已知 35 点全 ffffffff）。
- **步骤**（手机上只读）：
  1. 用已有侧带采样器 `tools/g9209-pcie-trace.py --sideband-only --interval-ms 250 --seconds 43200`（只 ioremap 读 ELBI/CMU/PMU/门控，不发 PCI config 事务）按 250 ms 落盘 JSON；
  2. 并行每 2 s 采样 `cat /sys/kernel/debug/clk/clk_summary | grep -E 'fsys1|ufs|combo'` 和 `/proc/interrupts`（写独立文件，避免拖慢采样）；
  3. 自然复现后保留首条 timeout、首条 root ID 全 1、每次门控字变化的纳秒时间戳。
- **判据**：若在首次 timeout 之前（或同时，且不晚于首次 timeout）任意 WiFi 掩码位出现 1→0，且 PMU/QCH 仍 1，则支持 H_D1 并给出具体位；若从健康到故障后 60 s 五个字始终 `0xffffffff`、QCH=1、PMU=1、UFS 时钟 enable_cnt 稳定，则反驳"门控被清"（不能排除 <250 ms 瞬态）。反之若门控位跌到 0 但系统无异常，则说明该假设不充分，也记录。
- **耗时**：连续跑 72 h 或直至自然复现（历史 16 min–32 h；#17 为 1.82 h）。先跑 1 h 仅做采样器自检（对照 D1）。
- **可证伪点**：日志里门控位 1→0 的直接位级时间戳，与首次 timeout 的先后顺序。

### E2（需另批 + 可重启测试机；控制 ASPM/runtime PM 策略）PM 是否影响故障率

- **变量**：157b0000 的 PCIe 链路电源策略，三组：
  - A（现状/对照）：`link/l1_aspm=0`、`link/clkpm=0`、根端口+端点 `power/control=on`；
  - B：`l1_aspm=1`（允许 kernel 按端点 LnkCap L1 协商 ASPM L1），其余同 A；
  - C：`power/control=auto`（允许 PCIe runtime PM），`l1_aspm=0/clkpm=0` 同 A。
- **对照固定项**：同一 `#18` 镜像+DTB、同 cmdline、同 WiFi 关联 AP、同负载脚本（例如相机采集 + UFS 写入 + 内存压力脚本，需在另一轴实验中固定）、同每次开机后等待 60 s 再开启负载；每组至少 3 次独立启动，7×24 h 计时或到首次失败，观察者盲于分组进行寄存器/症状判读。
- **测量**：每次开机到首次 brcmf timeout/root ID 全 1 的秒数、故障前 dmesg 是否有 PCIe PM 转换痕迹、故障时 5 个门控字与 PMU/QCH/ELBI、LnkCtl/L1SubCtl 寄存器值、runtime_suspended_time 增量、AER 计数。
- **判据**：若 A 与 B/C 的失败率/生存曲线无差异，且 B/C 故障前无 PM 进入/退出记录 → runtime PM/ASPM 不是必要因素；若 B 或 C 显著更早失败且故障前有 PM 转换 → PM 是加速/触发因素，再用主机侧/PMU 日志定位。若 A 组本身 3 次全部无故障，则需延长时长或扩大 N；统计不显著时结论为"未定"。
- **耗时**：每组至少 3×24 h 观察（或按历史中位失败时间调整到 ≥2 倍）；总约 1–2 周。风险：允许 runtime PM/ASPM 可能增加失败概率，测试机必须可硬重启且保留 USB 控制台。
- **说明**：本实验不重新引入时钟门控变量；它回答的是"在时钟仍全开的前提下，PM 状态变化是否改变故障率"。

### E3（需另批 + 报废级测试启动，仅用于证伪"门控关掉能复现本签名"）

- **变量**：在可重启测试机启动到 WiFi 正常后，只清 WiFi 专属的 CMU_FSYS1 门控掩码位（`pci-exynos7420.c:95-103` 的并集；这些位与 UFS 位严格不重叠），通过内核测试模块或受控 MMIO 写把 **一个掩码字** 的位清零，逐次记录；每次写后立刻回读 5 个字、QCH、PMU、ELBI、root ID，并检查根分区是否仍 rw/UFS 是否正常。
- **对照**：同一启动清零前基线；健康 D1 基线；#17 故障快照 `side.jsonl`/0004 行。
- **预测/判据**：
  - 若"门控位被清"就是本故障机理，则清掉该位后应出现与事故同类的 root ID `0xffffffff` / ELBI 异常，且回读的门控字对应位应为 0；
  - 若清位后 **5 个字回读不再全 1**（对应位为 0）且现象与事故签名（全 1 门控字 + 全 1 root ID）不同，或清位只导致 UFS/总线挂死，则说明自然故障的"门控全 1 + DBI 全 1"不可能由门控位清除解释，H_D1 被证伪；
  - 若清位后根口 ID 仍正常（时钟位冗余/复位重写），则进一步说明单一位清除不足以复现，H_D1 更弱。
- **恢复/安全**：每次测试后避免写回原值的假设，直接 `echo b > /proc/sysrq-trigger` 硬重启（#15 文档证明根分区可恢复）；全程 USB 控制台，不接线上机。耗时：每次启动 ~2 min，一组 5 个掩码字 ×（基线+清零+回读）≈ 30 min。
- **证伪点**：回读门控位=0 与事故"回读门控位=1"的矛盾是可直接观察的硬判据。

---

## 6. 未定问题与后续建议

1. **TOP1 上游时钟/PLL/晶振与 PHY 物理 refclk**：本板 TOP1 节点被删、软件只能看 fixed-clock 桩；若硬件上 TOP1 门控位或 26 MHz 源被别的主控/PMU 瞬态关掉，CMU_FSYS1 的门控位可能仍读全 1 而 PHY 实际没时钟。测法需要在 uniLoader/安全世界读 TOP1 的 `ENABLE_SCLK_TOP1_FSYS1/FSYS11/ENABLE_ACLK_TOP13` 或示波器量 refclk（属破坏性/需停机，未做）。
2. **ELBI `IRQ_SPECIAL` bit3/4/5/18、`IRQ_PULSE` bit8、`IRQ_EN_SPECIAL` bit0 的硬件语义**：本树没有原厂头文件注释，只能确认相对健康态发生翻转；若拿到 TeamNexus/vendor `pci-exynos.h` 逐位定义，可进一步确认这些状态是 link 训练还是掉电/复位事件。
3. **故障瞬间的 LnkCtl/L1SubCtl/PCI_PM_CTRL 寄存器**：#17 只有 sysfs 缓存；#18 实时已证 sysfs 写入会落到 LnkCtl。后续 0008 类型补丁可在故障时把这几个 PCIe cap 寄存器值一并快照（只读 config space，需 0004 的触发路径）。
4. **CMU_FSYS1 寄存器访问总线时钟（aclk_fsys1_200 真实 TOP1 gate）**：#18 实时能读出 QCH/mux，说明当前没问题；但 #17 故障瞬间只有 0xf00 可读的间接证据，无法读 TOP1 位；固定桩掩盖了这一可观测性。
5. 本报告不支持把责任归到 regulator 或已部署的 ASPM/runtime PM 设置；#17 是在这些设置生效下仍然发生了失联（5.666 s 已设置，6544 s 故障），因此这些设置既不是充分修复，也不是本次触发原因的证据。

---

## 7. 附录：本次只读现场命令（可复现）

```bash
# 1) 只读侧带/时钟/regulator 快照（#18，手机 192.168.5.34）
ssh -o StrictHostKeyChecking=no root@192.168.5.34 '
  cat /proc/uptime
  grep -E "fsys1|ufs|pcie|oscclk_phy_clkout|sclk_combo" /sys/kernel/debug/clk/clk_summary
  for d in /sys/class/regulator/regulator.*; do
    echo "$(cat $d/name) $(cat $d/state 2>/dev/null) $(readlink -f $d/device 2>/dev/null)"
  done
  for f in /sys/bus/pci/devices/0000:01:00.0/link/*; do echo "$(basename $f)=$(cat $f)"; done
  for d in 0000:00:00.0 0000:01:00.0; do
    echo "$d control=$(cat /sys/bus/pci/devices/$d/power/control) status=$(cat /sys/bus/pci/devices/$d/power/runtime_status) suspended=$(cat /sys/bus/pci/devices/$d/power/runtime_suspended_time)"
  done
  lspci -vv -s 0000:01:00.0 | grep -E "LnkCap|LnkCtl:|LnkSta|L1SubCtl1|ClockPM"
  lspci -vv -s 0000:00:00.0 | grep -E "LnkCap|LnkCtl:|LnkSta|L1SubCtl1"
'
# 2) #17 故障窗口日志过滤
cd /home/duanjb666/g9209-mainline-port/src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806
python3 - <<'EOF'
import json,gzip
for l in gzip.open('kernel.jsonl.gz','rt'):
    d=json.loads(l); t=int(d.get('_SOURCE_MONOTONIC_TIMESTAMP','0'))/1e6
    if 6480<=t<=6660: print(round(t,2), d.get('MESSAGE','')[:240])
EOF
# 3) 健康基线汇总（pcie-close.jsonl.gz 内嵌 journal MESSAGE JSON）
python3 - <<'EOF'
import json,gzip,collections
c=collections.Counter(); keys=('gates','pmu','qch','mux','mux11','mux12','divider','ltssm','dstate')
for l in gzip.open('/home/duanjb666/g9209-mainline-port/src/linux-7.4-rc5-g9209-camera-build/wifi-diagnostic-20261213-0641/after/pcie-close.jsonl.gz','rt'):
    d=json.loads(l); m=d.get('MESSAGE')
    if isinstance(m,str):
        try: d=json.loads(m)
        except: pass
    if 'gates' in d:
        for k in keys: c[(k,str(d.get(k)))]+=1
print(c)
EOF
```

（实时只读查询时，`/dev/mem` 直接读 CMU 寄存器被内核的 DEVMMEM 限制以 `EFAULT` 拒绝，故故障寄存器来自历史 0004 快照与侧带采样器，而非实时寄存器读。本报告未向手机写入任何内容。）
