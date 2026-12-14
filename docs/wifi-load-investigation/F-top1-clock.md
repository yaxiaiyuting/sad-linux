# F · CMU_TOP1 上游时钟与 PLL 调查

- 调查对象：SM-G9209（Exynos 7420），Wi-Fi = `pcie@157b0000`（DT label `pcie1`，ch_num=1）/ BCM4358
- 事故：12-13 失联，内核 `7.4.0-rc5-dirty-camera #17`，boot `be39aa50-2331-4435-9c05-07f26c6ac220`
- 只读现场：`#18`（SSH，2026-12-14 13:xx UTC，uptime 约 2070 s；更早一次 1754 s 采样结果相同）
- 约束：全程只读；未改源码、未重启、未 unbind、未写 `/sys`、未加载模块、未跑重负载。
- 命名：`CMU_TOP1 = 0x105e0000`，`CMU_TOPC = 0x10570000`，`CMU_TOP0 = 0x105d0000`，
  `CMU_FSYS1 = 0x156e0000`。以下寄存器偏移无特殊说明均指块内偏移。

---

## 0. 结论摘要

**总判定：对「CMU_TOP1 上游时钟/PLL 异常导致 Wi-Fi 失联」这个假设——共享上游部分「反驳」；
仅剩的 PCIe 专属 `sclk_phy_fsys1` 输出支路（TOP1 gate/enable + mux/div）「未定（低先验、无正面证据）」。
「fixed-clock 桩掩盖 TOP1 硬件状态」这一机制事实「支持」，但它本身不是故障证据。**

| 编号 | 子命题 | 判定 | 一句话依据 |
|---|---|---|---|
| F1 | TOP1 里有 PLL，且 mainline 完全看不到 PLL 状态 | **反驳（事实纠正）** | PLL 不在 TOP1，在 **CMU_TOPC（0x10570000）**：`fout_bus0_pll / bus1_pll / cc_pll / mfc_pll / aud_pll`（`clk-exynos7.c:179-187`）。TOPc 节点在 #17 DTB 中就是 `okay`，live `clk_summary` 直接给出 1600/668/532/468 MHz。 |
| F2 | 共享的 TOP1 父门控 / PLL / clock tree 在故障时失效 | **反驳** | UFS 在故障后继续用 rootfs 工作数小时（B 轴）。而 live 时钟树 + 源码证明 UFS 的 `core_clk`、`sclk_unipro_main`、PHY `ref_clk` **正好分别走 TOP1 的 `aclk_fsys1_200`、`sclk_ufsunipro20`、`sclk_phy_fsys1_26m` 三个输出**（分别依赖 bus0/bus1/mfc PLL + TOP1 mux/div/gate）。这三支在故障后一直活着。 |
| F3 | TOP1 被禁用 → fixed-clock 桩掩盖其门控/mux/div 的真实硬件状态 | **支持（机制事实，非故障证据）** | 当前 DTS `delete-node &clock_top1`（`exynos7420-zeroflte.dts:2277`）、#17 DTB 无 `clock-controller@105e0000`；三个桩是 fixed-clock，驱动仅 `clk_bulk_*` 计数（`pci-exynos7420.c:150-154,805`），不写 TOP1 任何寄存器。`clk_summary` 的 enable_cnt 不能证明 TOP1 输出在出波。 |
| F4 | 桩值 200/26/26 MHz 与 S-Boot 实际配置一致 | **部分反驳（重要发现）** | 用 S-Boot 反汇编的 TOP1 mux/div 写入 + live TOPc PLL 速率反推：`sclk_phy_fsys1_26m` = 26 MHz（吻合）；但 `aclk_fsys1_200` = 100 MHz（桩 200）、`sclk_phy_fsys1` = 100 MHz（桩 26）、`sclk_ufsunipro20` = 167 MHz（桩 200）。DTS 注释「与 S-Boot 实际频率一致」对 2/3 个桩不成立。 |
| F5 | 仅 PCIe 专属的 TOP1 `sclk_phy_fsys1` 输出支路（`ENABLE_SCLK_TOP1_FSYS1` bit0 + `mout_sclk_phy_fsys1` + div）在故障时掉了 | **未定（低先验）** | 这是同域旁证唯一没有覆盖的 TOP1 输出；Linux 从不写 TOP1，因此从 120 小时前的 S-Boot 设定之后无任何软件记录；没有正面寄存器/日志证据。要定案需故障瞬间读 TOP1（见 §4 E-F2）。 |
| F6 | TOPc PLL 发生过瞬时失锁/频率跳变但无人看见 | **未定（无支持证据）** | `clk_summary` 的 rate 是按 PLL CON 寄存器重算，unlock 不会从 summary 看出来；锁位只在 enable/set_rate 时 poll（`clk-pll.c:73-95,1635-1644`）。但 UFS 同域三支在故障后继续工作 4 小时以上，反证持续型失锁。 |

**对阶段一共享事实的一处更正**：任务书/共享事实写「CMU_TOP1 与 TOP0/TOP 都被禁用」。
当前源码、#17 实际 DTB 与 live `/proc/device-tree` 都不是这样：
- `exynos7420-zeroflte.dts:602-608`：`clock-controller@10570000`（TOPC）与 `@105d0000`（TOP0）**`status = "okay"`**；
  `:610-612` 只把 `@105e0000`（TOP1）设 disabled，`:2277` 再 `delete-node/ &clock_top1`。
- `wifi-diagnostic-20261213-0641/candidate/exynos7420-zeroflte.dtb`（#17 用的 DTB）反编译：TOPC/TOP0 可见且 okay，
  **没有** `clock-controller@105e0000` 节点。
- `docs/死区不存在-CMU启用-20261024.md:29,38,46-63` 记录：2026-10-24 重新实测，仅每个 CMU 的 `+0x000` 会 SEA；
  TOPC 全块可读，TOP0/TOPC/PERIC1 已启用（内核 #304），TOP1 的 `0x105E0200` 也读回 `0x00011110`；
  「一读即死 / 整个 TOP1 不可访问」是旧误判。TOP1 保持 disabled 属历史保守处置（+0x000 不读即可访问其余寄存器）。

所以「软件完全看不到 PLL」不成立：**PLL 在 TOPC、节点启用、寄存器可见**；真正盲的是 **TOP1 的 mux/div/gate**。
`patches/0001-linux-6.6-g9209-full.patch:405-411` 也早就写过：
「CMU_TOP1 里 FSYS1 的三个父门控（0x105E080C bit24 / 0x105E0A28 bit16 / 0x105E0A2C bit24）没人打开 ——
fixed-clock 只改软件速率，不写硬件；需由 uniLoader 预置。」（后文 §3 证明这三个门控实际是开的，UFS 在用。）

---

## 1. 源码路径分析

### 1.1 完整的 TOP1 时钟树（`drivers/clk/samsung/clk-exynos7.c:498-689`）

寄存器偏移（`:498-512`）：

- MUX：`MUX_SEL_TOP10 0x200`、`MUX_SEL_TOP11 0x204`、`MUX_SEL_TOP13 0x20C`、
  `MUX_SEL_TOP1_FSYS0 0x224`、`MUX_SEL_TOP1_FSYS1 0x228`、`MUX_SEL_TOP1_FSYS11 0x22C`
- DIV：`DIV_TOP13 0x60C`、`DIV_TOP1_FSYS0 0x624`、`DIV_TOP1_FSYS1 0x628`、`DIV_TOP1_FSYS11 0x62C`
- GATE：`ENABLE_ACLK_TOP13 0x80C`、`ENABLE_SCLK_TOP1_FSYS0 0xA24`、
  `ENABLE_SCLK_TOP1_FSYS1 0xA28`、`ENABLE_SCLK_TOP1_FSYS11 0xA2C`

TOP1 内**没有 PLL**。它的父源来自 TOPC 的 4 个 PLL 的 "B" 门控输出（`:515-531`）：
`{fin_pll, sclk_bus0_pll_b}` / `{fin_pll, sclk_bus1_pll_b}` / `{fin_pll, sclk_cc_pll_b}` / `{fin_pll, sclk_mfc_pll_b}`。

TOP1 的 mux（`:550-589`）：

| 时钟 | 寄存器/位 | 父源 |
|---|---|---|
| `mout_top1_bus0_pll_user` | `MUX_SEL_TOP10[16]` | `fin_pll` / `sclk_bus0_pll_b` |
| `mout_top1_bus1_pll_user` | `MUX_SEL_TOP10[12]` | `fin_pll` / `sclk_bus1_pll_b` |
| `mout_top1_cc_pll_user` | `MUX_SEL_TOP10[8]` | `fin_pll` / `sclk_cc_pll_b` |
| `mout_top1_mfc_pll_user` | `MUX_SEL_TOP10[4]` | `fin_pll` / `sclk_mfc_pll_b` |
| `mout_top1_*_pll_half` | `MUX_SEL_TOP11[4/8/12/16]` | `*_pll_user` / `ffac_top1_*_pll_div2` |
| `mout_top1_group1` | 无寄存器（内部 4 选 1 组） | bus0_half / bus1_half / cc_half / mfc_half |
| `mout_aclk_fsys1_200` | `MUX_SEL_TOP13[25:24]` | group1 |
| `mout_aclk_fsys0_200` | `MUX_SEL_TOP13[29:28]` | group1 |
| `mout_sclk_phy_fsys0_26m` / `mout_sclk_phy_fsys0` / `mout_sclk_mmc2` / `mout_sclk_usbdrd300` | `MUX_SEL_TOP1_FSYS0[1:0] / [9:8] / [17:16] / [29:28]` | group1 |
| **`mout_sclk_phy_fsys1`** | `MUX_SEL_TOP1_FSYS1[1:0]` | group1 |
| **`mout_sclk_ufsunipro20`** | `MUX_SEL_TOP1_FSYS1[17:16]` | group1 |
| `mout_sclk_mmc1` / `mout_sclk_mmc0` | `MUX_SEL_TOP1_FSYS11[1:0] / [13:12]` | group1 |
| **`mout_sclk_phy_fsys1_26m`** | `MUX_SEL_TOP1_FSYS11[25:24]` | group1 |

DIV（`:591-620`，值 +1 为分频比）：`dout_aclk_fsys1_200`/`dout_aclk_fsys0_200`（`DIV_TOP13[27:24]/[31:28]`）、
`dout_sclk_phy_fsys1`（`DIV_TOP1_FSYS1[5:0]`）、`dout_sclk_ufsunipro20`（`DIV_TOP1_FSYS1[21:16]`）、
`dout_sclk_phy_fsys1_26m`（`DIV_TOP1_FSYS11[29:24]`）等。

GATE（`:622-658`）与 FSYS1 相关的 4 个父门控：

| gate 名 | 寄存器/位 | 父源 | 备注 |
|---|---|---|---|
| `aclk_fsys1_200`（CLK ID 10） | `ENABLE_ACLK_TOP13[24]` | `dout_aclk_fsys1_200` | `CLK_IS_CRITICAL`，注释说它是访问 CMU_FSYS1 寄存器所必需（`:647-653`） |
| `sclk_phy_fsys1`（ID 11） | `ENABLE_SCLK_TOP1_FSYS1[0]` | `dout_sclk_phy_fsys1` | **PCIe 专属，残留盲点** |
| `sclk_ufsunipro20`（ID 13） | `ENABLE_SCLK_TOP1_FSYS1[16]` | `dout_sclk_ufsunipro20` | UFS 用 |
| `sclk_phy_fsys1_26m`（ID 12） | `ENABLE_SCLK_TOP1_FSYS11[24]` | `dout_sclk_phy_fsys1_26m` | UFS combo PHY ref_clk 用 |

另外 TOP1 还有 `sclk_phy_fsys0* / sclk_mmc* / sclk_usbdrd300` 等 gate（FSYS0/USB 方向），本次不展开。
`top1_fixed_factor_clks`（`:660-667`）为 4 个 PLL 输出提供 /2 因子。

链路总图：

```
CMU_TOPC 0x10570000（已启用，CCF 可见）
  fout_bus0_pll  1.6 GHz -> dout_sclk_bus0_pll  800 MHz -> sclk_bus0_pll_b ─┐
  fout_bus1_pll  668 MHz -> dout_sclk_bus1_pll  668 MHz -> sclk_bus1_pll_b ─┤
  fout_cc_pll    532 MHz -> dout_sclk_cc_pll    532 MHz -> sclk_cc_pll_b   ─┼─> TOP1 mux(MUX_SEL_TOP10/11)
  fout_mfc_pll   468 MHz -> dout_sclk_mfc_pll   468 MHz -> sclk_mfc_pll_b  ─┘        │
                                                                                     v
CMU_TOP1 0x105e0000（节点被删；寄存器无人读写）                                   group1
  输出 mux (TOP13/FSYS1/FSYS11) -> divider (DIV_TOP13/FSYS1/FSYS11) -> gate (0x80C/0xA28/0xA2C)
        │                                  │                              │
        ├─ aclk_fsys1_200 (100 MHz*) ──────┼──> CMU_FSYS1 MUX_SEL_FSYS10[28] -> dout_pclk_fsys1
        │                                  │         -> aclk_ufs20_link (UFS core_clk)  ── 证实在用
        ├─ sclk_ufsunipro20 (167 MHz*) ────┼──> CMU_FSYS1 MUX_SEL_FSYS11[20] -> sclk_ufsunipro20_user
        │                                  │         -> 15570000.ufs sclk_unipro_main       ── 证实在用
        ├─ sclk_phy_fsys1_26m (26 MHz) ────┼──> CMU_FSYS1 MUX_SEL_FSYS10[17:16]=2 -> mout_fsys1_phyclk_sel1
        │                                  │         -> sclk_combo_phy_embedded_26m -> 15571800.ufs-phy ref_clk ── 证实在用
        └─ sclk_phy_fsys1 (100 MHz*) ──────┴──> CMU_FSYS1 驱动直接写门控 ENABLE_SCLK_FSYS11[0] -> WiFi PCIe PHY
                                                    （* 反推值见 §1.4；只有这支未被 UFS 旁证覆盖）
```

### 1.2 TOPC 的 PLL 与「软件能不能看到」

- 寄存器（`clk-exynos7.c:20-29`）：`CC_PLL_LOCK 0x0000`、`BUS0_PLL_LOCK 0x0004`、`BUS1_DPLL_LOCK 0x0008`、
  `MFC_PLL_LOCK 0x000C`、`AUD_PLL_LOCK 0x0010`；CON0：`CC 0x0100 / BUS0 0x0110 / BUS1 0x0120 / MFC 0x0130 / AUD 0x0140`。
- 5 个 PLL（`:179-187`）：
  - `fout_bus0_pll`（`pll_1451x`，`BUS0_PLL_LOCK`）
  - `fout_cc_pll`、`fout_bus1_pll`、`fout_mfc_pll`（`pll_1452x`）
  - `fout_aud_pll`（`pll_1460x`，带 24 MHz 表）
- PLL 的 B 支路门控 `sclk_bus0_pll_b` / `sclk_bus1_pll_b` / `sclk_cc_pll_b` / `sclk_mfc_pll_b`
  在 TOPC 的 `ENABLE_SCLK_TOPC1` 里（`:161-176`），是 CCF 门控。
- `exynos7.dtsi:390-394` 的 `clock_topc` 节点在 **#17 实际 DTB 中 `status = "okay"`**；
  live `clk_summary`（#18，只读 SSH）实读：
  - `fout_bus0_pll 1600000000`（enable=1），`dout_sclk_bus0_pll 800000000`，`mout_topc_bus0_pll_half 400000000`（= 1600/4）
  - `fout_bus1_pll 668000000`，`dout_sclk_bus1_pll 668000000`
  - `fout_cc_pll 532000000`，`dout_sclk_cc_pll 532000000`
  - `fout_mfc_pll 468000000`，`dout_sclk_mfc_pll 468000000`
  - 这些 parent/rate 与 S-Boot 对 TOPC 的 mux/div 写入（`sboot_full.S:33298-33350`，MUX_SEL_TOPC0=0x00021111、
    MUX_SEL_TOPC1=0x00111111、DIV_TOPC3=0x00100000）逐项吻合。
- **注意「rate 可见」≠「PLL 真的锁着」**：`pll_1451x/1452x` 用 `samsung_pll35xx_clk_ops`（`clk-pll.c:1635-1644`），
  `recalc_rate` 读 CON 寄存器按公式算（`clk-pll.c:207-214`）；锁位只在 `set_rate`/`enable` 时
  `samsung_pll_lock_wait` 轮询（`clk-pll.c:73-95,295,407`）。运行期没有任何轮询/告警。
  因此：CON 不变而 PLL 停振/失锁时，`clk_summary` 仍显示原速率；需要显式读 TOPC 的 LOCK 寄存器才能知道。
- TOPC 节点可正常 probe 的旁证：2026-10-24 实测 `0x10570000 = 0x00000384`（CC_PLL_LOCK 可读）、
  `0x10570200/0x10570400 = 0x00021111/0x00021111`（mux sel/stat 相等）（`docs/死区不存在-CMU启用-20261024.md:29`）。

### 1.3 fixed-clock 桩顶替了什么

`exynos7420-zeroflte.dts:34-42` 的注释说：因 TOP1 与 TOP0、TOPC 一起被禁用、启用会挂死总线（p69 验证），
所以给出「与 S-Boot 实际频率一致」的固定时钟让 UFS/USB 时钟树在不触碰 TOP1 的前提下建立。实际绑定：

| 桩节点 | 频率 | `clock-output-names` | 顶替的 TOP1 gate（CLK ID） |
|---|---|---|---|
| `fsys1_aclk200`（`:43-48`） | 200 MHz | `aclk_fsys1_200` | `CLK_ACLK_FSYS1_200`（ID 10，`ENABLE_ACLK_TOP13[24]`） |
| `fsys1_phy`（`:67-72`） | 26 MHz | `sclk_phy_fsys1` | `CLK_SCLK_PHY_FSYS1`（ID 11，`ENABLE_SCLK_TOP1_FSYS1[0]`） |
| `fsys1_phy26m`（`:73-77`） | 26 MHz | `sclk_phy_fsys1_26m` | `CLK_SCLK_PHY_FSYS1_26M`（ID 12，`ENABLE_SCLK_TOP1_FSYS11[24]`） |
| `fsys1_mmc0/1`、`fsys1_unipro`（`:50-64`） | 200 MHz | `sclk_mmc0/1`、`sclk_ufsunipro20` | TOP1 的 MMC/UNIPRO 门控（UFS 也用 `sclk_ufsunipro20`） |
| `fsys0_aclk200`、`fsys0_mmc2`、`fsys0_usbdrd300`、`fsys0_fin_pll_26m`（`:79-120`） | 200/26 MHz | fsys0 对应名字 | TOP1 FSYS0 侧 |

WiFi 节点 `pcie1` 的 `clocks = <&fsys1_aclk200>, <&fsys1_phy>, <&fsys1_phy26m>`（`:1565-1568`），
`clock-names = "aclk","sclk_phy","sclk_phy_26m"`。驱动只在 probe 里
`devm_clk_bulk_get_optional_enable()`（`drivers/pci/controller/dwc/pci-exynos7420.c:150-154,805`），
**全文没有 `clk_get_rate()`** 调用。因此桩的副作用仅是：
1. CCF 账本永远显示这些时钟可用/在使能；`clk_summary` 的 rate/enable_cnt 只是软件计数；
2. 驱动不会写任何 TOP1 的 mux/div/gate；TOP1 寄存器状态停留在 S-Boot（及可能的安全世界/其他启动阶段）留下的值；
3. TOP1 的 mux/div/gate 改变对内核完全无感；同时固定桩把 FSYS1 与 TOPC 的 CCF rate 树**切断**——
   即使 TOPC PLL 速率被改了，FSYS1 的桩仍显示 200/26/26，也不向 FSYS1 子时钟传播。

对应地，fsys1 侧真正能读到的只有 CMU_FSYS1 自身的寄存器（驱动直接写/侧带采样）：
`mux=0x10020000`、`mux11=0x11111000`、`mux12=0x11011100`、`divider=0`、5 个门控字 `0xffffffff`（故障与健康均同，D 轴已证）。
这些只覆盖 FSYS1 内部的 mux/gate，**不覆盖 TOP1 内部的 mux/div/gate**。

### 1.4 频率一致性核验：桩值 vs S-Boot 实际配置

#### 证据来源
1. S-Boot 反汇编 `/home/duanjb666/sboot-analysis/sboot_full.S`（2026-10-23 dump）中
   函数 `0x32bf8`（`:14988` 起）对 TOP1 的完整初始化写入，关键写在 `:15327-15358` 与 `:15462-15477`：
   （下列为实际 `str` 写入指令的地址，均位于 0x33144–0x3339c 之间）
   - `0x33150`：`DIV_TOP13 (0x60C) = 0x77000000`
   - `0x3315c`：`MUX_SEL_TOP13 (0x20C) = 0`
   - `0x33170`：`DIV_TOP1_FSYS0 (0x624) = 0xf00f0711`
   - `0x33180`：`MUX_SEL_TOP1_FSYS0 (0x224) = 3`
   - `0x33194`：`DIV_TOP1_FSYS1 (0x628) = 0x00030307`
   - `0x331a4`：`MUX_SEL_TOP1_FSYS1 (0x228) = 0x00010000`
   - `0x331b8`：`DIV_TOP1_FSYS11 (0x62C) = 0x1100f00f`
   - `0x331cc`：`MUX_SEL_TOP1_FSYS11 (0x22C) = 0x03000000`
   - `0x33370`：`MUX_SEL_TOP10 (0x200) = 0x00011110`
   - `0x3339c`：`MUX_SEL_TOP11 (0x204) = 0`
   （mmio 写点亦可对照 `sboot-analysis/mmio_stores4.txt:500-562,577-578,834-835`。）
2. 2026-10-24 实机读回（`docs/死区不存在-CMU启用-20261024.md:38`）：
   `0x105E0200 = 0x00011110`，正好等于 S-Boot 最终写 `MUX_SEL_TOP10` 的值 ⇒ S-Boot 这组 TOP1 配置确实留在硬件里。
   该文档 `:29` 的 TOPC `MUX_SEL=0x00021111`、`:27` 的 `0x105D0634=0x00900900` 也与 S-Boot 写值一致。
3. live `clk_summary`（#18，2026-12-14）给出 TOPC PLL/输出速率：bus0 800 MHz、bus1 668 MHz、cc 532 MHz、mfc 468 MHz。
4. uniLoader（`loader/0001-uniloader-g9209-full.patch:900-902`）在 USB PHY 初始化时只写了
   `0x105e080c = BIT(28)` 与 `0x105e0a24 = BIT(28)`（FSYS0方向），**没有**写 FSYS1 的 TOP1 门控。

#### 反推（按 `clk-exynos7.c` 的 mux/div 语义）

| TOP1 输出 | S-Boot mux 选择 | S-Boot div | 父源/速率（live TOPC） | 反推实际频率 | 桩值 | 是否一致 |
|---|---|---|---|---|---|---|
| `aclk_fsys1_200` | `MUX_SEL_TOP13[25:24]=0` → group1[0]=bus0_half；`TOP11=0`→user；`TOP10[16]=1`→`sclk_bus0_pll_b` | `DIV_TOP13[27:24]=7` → /8 | 800 MHz | **100 MHz** | 200 MHz | **否** |
| `sclk_phy_fsys1` | `MUX_SEL_TOP1_FSYS1[1:0]=0` → group1[0]=bus0_half | `DIV_TOP1_FSYS1[5:0]=7` → /8 | 800 MHz | **100 MHz** | 26 MHz | **否** |
| `sclk_ufsunipro20` | `MUX_SEL_TOP1_FSYS1[17:16]=1` → group1[1]=bus1_half（`TOP10[12]=1`→bus1_pll_b） | `DIV_TOP1_FSYS1[21:16]=3` → /4 | 668 MHz | **167 MHz** | 200 MHz | **否** |
| `sclk_phy_fsys1_26m` | `MUX_SEL_TOP1_FSYS11[25:24]=3` → group1[3]=mfc_half（`TOP11[4]=0`、`TOP10[4]=1`→mfc_pll_b） | `DIV_TOP1_FSYS11[29:24]=0x11=17` → /18 | 468 MHz | **26 MHz** | 26 MHz | **是** |
| `sclk_phy_fsys0_26m` | `MUX_SEL_TOP1_FSYS0[1:0]=3` → mfc_half | `DIV_TOP1_FSYS0[5:0]=0x11=17` → /18 | 468 MHz | 26 MHz | （fsys0无对应名单，注） | — |
| `sclk_mmc0/mmc1` | `MUX_SEL_TOP1_FSYS11[13:12]=0 / [1:0]=0` → bus0_half | 各 /16 | 800 MHz | 50 MHz | 200 MHz | **否** |
| `aclk_fsys0_200` | `MUX_SEL_TOP13[29:28]=0` → bus0_half | `DIV_TOP13[31:28]=7` → /8 | 800 MHz | 100 MHz | 200 MHz（`fsys0_aclk200`） | **否** |

**解读与限制**
- 静态反推很可靠的部分：S-Boot 最终写入值已被 10-24 的 `0x105E0200` 读回与 TOPC mux/div 的 live 速率两次交叉验证；
  26 MHz 分支（`sclk_phy_fsys1_26m`）与桩值吻合；这也是 UFS PHY 当前 `ref_clk` 使用的分支。
- 限制：本次没有直接读 TOP1 的 `0x228/0x628/0x80c/0xa28` 等寄存器（TOP1 节点被删、`/dev/mem` 在 #18 被 DEVMMEM 拒绝、禁止加载模块），
  所以反推依赖「S-Boot 写后没有其他主控（TZ/后续 loader）改 TOP1」这一前提；不过 0x200 读回与 S-Boot 一致、且没有发现任何后续写路径。
- **结论**：fixed-clock 桩只是软件账本，硬件实际得到的是 100/100/167/26 MHz（若反推成立）；
  DTS 注释「与 S-Boot 实际频率一致」对 `aclk_fsys1_200`、`sclk_phy_fsys1`、`sclk_ufsunipro20` 三个桩并不成立。
  驱动不查询 rate（无 `clk_get_rate`），因此这不会直接改变硬件；但它说明**这套桩不能作为频率事实的依据**，
  并且若将来有软件按 `clk_get_rate` 算 PHY 参数会出错。WiFi 在故障前已正常工作 6500+ s，说明这个账本差异不是本次触发因素。

### 1.5 软件可见性矩阵（回答「PLL 掉/频率变了能不能看见」）

| 变化对象 | Linux 当前能否看见 | 依据 |
|---|---|---|
| TOPC PLL 的 CON0/1 寄存器改变（频率设定变） | **能**：`clk_summary` 的 `fout_*`/`dout_*` rate 会按 CON 重算 | `clk-pll.c:207-214`；live `clk_summary` |
| TOPC PLL 失锁/停振但 CON 不变 | **不能**（无轮询）；只能显式读 TOPC `+0x0000/+0x0004/+0x0008/+0x000C` 的 LOCK 位 | `clk-pll.c:73-95`（只在 enable/set_rate 检查）；`clk-exynos7.c:20-29` |
| TOPC PLL 改变速率 | `fout_*` 可见变化，但 **FSYS1 子时钟不会跟着变**（桩是固定根） | DTS fixed-clock；驱动无 rate 查询 |
| TOP1 的 mux/div/gate 改变（硬件门控被清/被切） | **完全不能**：TOP1 节点被删，CCF 无节点、寄存器无人读写；`clk_summary` 只显示桩 | `exynos7420-zeroflte.dts:2277`；桩定义 `:43-77` |
| CMU_FSYS1 自身 mux/gate | 只能通过侧带直读（`tools/g9209-pcie-trace.py:95-99`）或额外调试接口；正常 CCF 只覆盖 UFS/MMC 部分 | 已有 tracer；D 轴证据 |
| PHY PLL lock / refclk 实际出波 | 不在 CCF；需 PHY 寄存器/示波器（G 轴） | G 轴 |

所以：**「TOP1 的真实门控/PLL 参考掉」之所以被 D 轴列为未定，是因为 TOP1 的 mux/div/gate 不可观测 + PLL 锁位不被轮询；
而不是因为 PLL 节点不存在。PLL 配置本身是可读的（TOPC）。**

---

## 2. 日志 / 现场证据

### 2.1 #17 事故内核日志（`kernel.jsonl.gz`，8107 行，uptime 0–21288 s）

- 全量搜 `clk/pll/fsys/top1/sea/external abort`：无 `Could not lock PLL`、无 SEA、无 TOP1 初始化或时钟错误；
  只有正常启动打印（时间用 `__MONOTONIC_TIMESTAMP`，秒）：
  - `3.014`：`exynos7420-pcie 157b0000.pcie: held 3 PCIe clocks (PHY refclk must never be gated)`
  - `3.015`：`exynos7420-pcie 157b0000.pcie: PCIe clock gates enabled`
  - `3.021`：`pcie ... PCIe Gen.1 x1 link up`
  - `3.081`：`clk: Not disabling unused clocks`（cmdline 有 `clk_ignore_unused`，所以没有 `clk_disable_unused()` 清门控动作）
- 失败窗（kernel 单调时间）：
  - `6544.032`：首个 `brcmf_msgbuf_query_dcmd: Timeout on response for query command`
  - `6550.016 … 6580.032`：每 6 s 一条同类超时
  - `6586.208`：`Wi-Fi loss ELBI special=0x2003c en_special=0x1 pulse=0x100 level=0x18 link=0x3b01f11 dstate=0x0`
  - `6586.209`：`Wi-Fi root ID all ones pmu=0x1 qch=0x1 ac=0xffffffff pc=0xffffffff sclk=0xffffffff/0xffffffff/0xffffffff`
  - 故障窗口内没有 UFS/块层/SEA/PLL/时钟相关打印（B 轴与本次过滤一致）。
- **clk_summary 留档情况**：`wifi-incident-20261213-1806/` 与 `wifi-diagnostic-20261213-0641/` 都没有完整的 clk_summary 文件；
  唯一相关的是 `wifi-incident-20261213-1806/usb-health.log`（首行 `Sun Dec 13 18:08:57 UTC 2026`，即故障后约 4 h）的摘录：
  - `:32 sclk_phy_fsys1_26m 2 2 0 26000000 … 157…`
  - `:33 mout_fsys1_phyclk_sel1 1 1 0 26000000 …`
  - `:34 sclk_phy_fsys1 1 1 0 26000000 … 157…`
  - `:35 aclk_fsys1_200 2 2 0 200000000 … 157…`
  - `:36 mout_aclk_fsys1_200_user 1 1 0 200000000 …`
  - `:39 mout_fsys1_phyclk_sel0 0 0 0 24000000 …`
  这些只是固定桩的 CCF 账本，故障后与健康时无差异（不能证明硬件在出波，但能证明没有驱动/CCF 路径去清门控）。

### 2.2 #17 实际 DTB（`wifi-diagnostic-20261213-0641/candidate/exynos7420-zeroflte.dtb`）

反编译（`dtc -I dtb -O dts -q ...`）：
- `clock-controller@10570000`（TOPC）：`status = "okay"`
- `clock-controller@105d0000`（TOP0）：`status = "okay"`
- **不存在** `clock-controller@105e0000`（TOP1 已删除）；`clock-controller@105b0000`（CCORE）、`@13610000`（PERIC0）disabled
- `clock-controller@156e0000`（FSYS1）`status = "okay"`，其 `clocks` 指向 7 个 fixed-clock 桩
⇒ #17 的 CCF 里确实没有 TOP1；PLL 所在 TOPC 已注册。

### 2.3 live #18 只读核验（2026-12-14，SSH `root@192.168.5.34`）

命令（只读）：`cat /proc/uptime; cat /sys/kernel/debug/clk/clk_summary | grep -E ...; ls /proc/device-tree/soc@0/`
- uptime `2070.87 15684.59`；clk_summary 共 347 行。
- TOPC PLL 存在且速率稳定（节选）：
  ```
  fout_bus0_pll       1 1 0 1600000000 ... deviceless
  mout_topc_bus0_pll_half 2 2 0 400000000 ...
  mout_topc_bus0_pll_out 1 1 0 800000000 ...
  dout_sclk_bus0_pll  1 1 0 800000000 ...
  fout_bus1_pll       0 0 0 668000000 ...
  fout_cc_pll         0 0 0 532000000 ...
  fout_mfc_pll        0 0 0 468000000 ...
  ```
  （enable_cnt 是 CCF 引用计数，不是硬件在出波；但 register-derived rate 与 S-Boot 配置吻合。）
- FSYS1 fixed stubs 与消费者：
  ```
  sclk_phy_fsys1_26m        2 2 0 26000000 ... 157b0000.pcie sclk_phy_26m
    mout_fsys1_phyclk_sel1  1 1 0 26000000 ...
      sclk_combo_phy_embedded_26m 1 1 0 26000000 ... 15571800.ufs-phy ref_clk
  sclk_phy_fsys1            1 1 0 26000000 ... 157b0000.pcie sclk_phy
  sclk_ufsunipro20          1 1 0 200000000 ...
    mout_sclk_ufsunipro20_user 1 1 0 200000000 ...
      sclk_ufsunipro20_user 1 1 0 200000000 ... 15570000.ufs sclk_unipro_main
  aclk_fsys1_200            2 2 0 200000000 ... 157b0000.pcie aclk
    mout_aclk_fsys1_200_user 1 1 0 200000000 ...
      dout_pclk_fsys1       1 1 0 200000000 ...
        aclk_ufs20_link     1 1 0 200000000 ... 15570000.ufs core_clk
  ```
- `/proc/device-tree/soc@0/` 的 clock-controller 列表只有 `@10040000 @10570000 @105b0000 @105d0000 @10e90000 @114c0000 @11800000 @11900000 @13610000 @13ad0000 @14aa0000 @14c80000 @156e0000`，**没有 `@105e0000`**。
- `/sys/kernel/debug/pm_genpd/pm_genpd_summary` 只有 `G3D on`（无相关 power domain）。
- 完整命令与输出（临时留档）：`/tmp/f-live-clk-excerpt.txt`（本次只读 SSH 重采）。

### 2.4 FSYS1 侧带采样（D 轴已有，本轴复用）

- 故障后 `wifi-incident-20261213-1806/side.jsonl`（t=21345.09 s，24 样本 0 跳变）：
  `pmu=1, qch=1, gates 0x800/0x900/0xa04/0xa08/0xa0c 全 0xffffffff, mux=268566528 (0x10020000), mux11=286330880 (0x11111000), mux12=285282560 (0x11011100), divider=0, pulse=0x100, level=0x18, special=0x2003c, enSpecial=1, enLevel=2, link=0x3b01f11, ltssm=17, dstate=0`。
- 解码：
  - `MUX_SEL_FSYS10`（0x200）：bits[28]=1 → `mout_aclk_fsys1_200_user` 选 `aclk_fsys1_200`（TOP1 输出）；
    bits[17:16]=2 → `mout_fsys1_phyclk_sel1` 选 `sclk_phy_fsys1_26m`（TOP1 输出）；bits[21:20]=0 → sel0 选 `fin_pll`。
  - `MUX_SEL_FSYS11`（0x204）：bit[20]=1 → `mout_sclk_ufsunipro20_user` 选 `sclk_ufsunipro20`（TOP1 输出）。
  - 即：FSYS1 内部硬件 mux 直到故障后仍指向 TOP1 的输出；而 UFS 在用这些输出并一直工作（下节）。

---

## 3. 「同域旁证」的定量评估

### 3.1 UFS 实际依赖的 TOP1 输出（live 时钟树确认）

| UFS 消费者 | 时钟链（live clk_summary） | 经过的 TOP1 输出 / gate | 依赖的 TOPC PLL |
|---|---|---|---|
| `15570000.ufs` `core_clk` | `aclk_ufs20_link` ← `dout_pclk_fsys1` ← `mout_aclk_fsys1_200_user`（FSYS1 mux 选 1） | `aclk_fsys1_200`，`ENABLE_ACLK_TOP13[24]`，`DIV_TOP13 /8` | bus0 |
| `15570000.ufs` `sclk_unipro_main` | `sclk_ufsunipro20_user` ← `mout_sclk_ufsunipro20_user`（FSYS1 mux 选 1） | `sclk_ufsunipro20`，`ENABLE_SCLK_TOP1_FSYS1[16]`，`DIV_TOP1_FSYS1 /4` | bus1 |
| `15571800.ufs-phy` `ref_clk` | `sclk_combo_phy_embedded_26m` ← `mout_fsys1_phyclk_sel1`（FSYS1 mux 选 2） | `sclk_phy_fsys1_26m`，`ENABLE_SCLK_TOP1_FSYS11[24]`，`DIV_TOP1_FSYS11 /18` | mfc |
| （对照）WiFi PHY 时钟 | `sclk_phy_fsys1`（fixed stub）对应 TOP1 gate bit0；另有 CMU_FSYS1 `ENABLE_SCLK_FSYS11[0]` 驱动直接写 | `sclk_phy_fsys1`，`ENABLE_SCLK_TOP1_FSYS1[0]`，`DIV_TOP1_FSYS1 /8` | bus0 |

（UFS 的 `sclk_unipro_main` 的来源在 #15 修复文档里有讨论，最终以 live 树为准：`mout_sclk_ufsunipro20_user` 的父是 TOP1 的 `sclk_ufsunipro20` 桩；`core_clk` 走 `mout_aclk_fsys1_200_user`；PHY ref_clk 走 `mout_fsys1_phyclk_sel1`。三个 FSYS1 mux 的硬件选择值由 `side.jsonl`/`pcie-close.jsonl.gz` 给出，健康与故障一致。）

### 3.2 B 轴证据：UFS 在故障后仍长期工作

- `B-ufs-block.md:13`：失败 boot（uptime 0–21288 s）**0 条** UFS/SCSI/块层/EXT4/JBD2/OOM 错误；UFS 相关日志止于 32.81 s。
- `B-ufs-block.md:53-55`：整 boot 完整 journal 共 22429 条；故障窗口 129 条，无任何 I/O 错误/只读重挂；`swapon` 之后系统一直在读写 rootfs。
- 事故后 4–6 小时仍能通过 SSH 采集日志、执行命令、产生 `usb-health.log`（18:08:57 UTC）等文件，说明 UFS 控制器与 UFS PHY 在故障后持续正常工作。

### 3.3 能把 TOP1 可能性削弱到什么程度

**共享上游时钟（所有 PLL 输出、TOP1 公共 gate/mux/div、整个 CMU_TOP1 断电/复位）→ 基本排除（反驳）。**
因为 UFS 的三个不同输出分别依赖 TOPC 的 **bus0 / bus1 / mfc 三个 PLL**，以及 TOP1 的 `MUX_SEL_TOP10/11/13/FSYS1/FSYS11`、
`ENABLE_ACLK_TOP13[24]`、`ENABLE_SCLK_TOP1_FSYS1[16]`、`ENABLE_SCLK_TOP1_FSYS11[24]` 和各自分频器；
它们若在 6544 s 后失效，UFS 的 core/UniPro/PHY ref 时钟会同时失去，rootfs 不可能继续稳定工作数小时且日志零 UFS 错误。
所以「TOP1 上游 PLL/门控整体掉」与 B 轴证据直接矛盾；F2 被反驳。

**仍然残留的窄假说（F5，未定、低先验）：**
1. 仅 `ENABLE_SCLK_TOP1_FSYS1` **bit0**（`sclk_phy_fsys1`）在故障时被清 0，而同一寄存器的 bit16（UFS `sclk_ufsunipro20`）及其他位保持 1；
   或 `MUX_SEL_TOP1_FSYS1[1:0]`/`DIV_TOP1_FSYS1[5:0]` 被改（fault 前应仍选 bus0_half、/8），
   而 FSYS1 的 `ENABLE_SCLK_FSYS11[0]`（Driver 写的门控，故障时读到 0xffffffff 全 1）为 1。
   ⇒ 这一个 TOP1 输出门控**目前确实没有非破坏性观测值**；但没有任何日志/寄存器/时序证据支持它，且需要「共享 mux/div 和三个兄弟输出全正常、单独一根门控瞬间掉」的巧合。
2. 瞬时失锁/频率跳变后立即恢复：UFS 侧无任何错误，说明即使发生也极短且不影响 UFS；WiFi PHY 是否会被这种瞬态卡死属于 G/H 轴问题。

**反驳仍不完美之处（要诚实写）：**
- `ENABLE_SCLK_TOP1_FSYS1[0]` 与 TOP1 的 mux/div 在故障瞬间**没有直接读数**（阶段一未读，TOP1 节点被删）；
  `clk_summary` 的 fixed-clock 账本证明不了门控位。
- LTSSM 快照 `link=0x3b01f11` 低 5 位 `0x11`（L0）在故障 42 s 后仍读 L0，这对「refclk 完全消失」是弱反证（也可能是 PHY 状态机在无时钟时寄存器保持旧值，无法深究，交 G/H 轴）。
- 如果 TOP1 的 `sclk_bus0_pll_b` 等来自 TOPC 的门控本身被关，UFS 也会受影响——但 live clk_summary 显示 TOPC `sclk_bus0_pll_b` 的 CCF enable_cnt=0（`clk_ignore_unused` 下不等于硬件关），硬件门控位没有直接的只读采样；不过即使它被关，UFS 三支也会掉。仍由 UFS 存活反证。

---

## 4. 实验方案（只写、不执行；≥2 个可复现/可证伪的控制变量实验）

### E-F1（只读；现即可做）共享上游/旁路时钟连续对照观测（把 D 轴 E1 扩到 TOPC PLL + UFS 心跳）

- **目的**：证伪/支持「故障时共享 TOP1 上游或 FSYS1 时钟路径发生变化」；无法观测 TOP1 寄存器（清楚标注局限）。
- **变量**：唯一自变量是自然发生的 Wi-Fi 失联事件（brcmf timeout / root config 全 1）；不施加负载、不改时钟、不写 `/sys`、不 unbind。
- **对照**：同一 boot 故障前 ≥30 min 基线；健康 boot（或 #18）同条件；历史失败 boot 的 ELBI/门控值；三组对齐到事件时刻。
- **观测（1 Hz，持续落盘，低开销）**：
  1. `/sys/kernel/debug/clk/clk_summary` 过滤 `fout_(bus0|bus1|cc|mfc)_pll|dout_sclk_*_pll|mout_topc_*|sclk_phy_fsys1|sclk_ufsunipro20|aclk_fsys1_200|mout_fsys1_*|aclk_ufs20_link|sclk_combo_phy_embedded_26m` 的 rate/父链；
  2. 现有 `g9209-pcie-trace.py`（或等价只读侧带采样）的 `mux/mux11/mux12/divider/5 gates/pmu/qch/ELBI`（FSYS1 侧）；
  3. UFS 活跃心跳：`/proc/diskstats`（或用 `dd`? 不允许写；仅读统计）与 `/sys/block/sda/stat` 的读/写扇区增量；不主动制造负载；
  4. PCIe：root/endpoint `config` 前 4 字节、`/proc/interrupts` IRQ47/58；brcmf timeout 计数。
- **判据（可证伪）**：
  - 若事件瞬间 TOPC PLL rate/父链不变、FSYS1 mux/gate 不变、且 UFS 扇区计数继续增长、无 UFS 错误，同时 ELBI/LTSSM 出现 link-down / root ID 全 1
    → **共享上游时钟失效被证伪**（F2 不成立；不能区分 F5 窄门控与 H 轴 DBI/链路）。
  - 若事件前/同时任一 TOPC PLL rate 改变或父链跳变，或 UFS 扇区增长停滞/出现 UFS 错误
    → **共享时钟树假说获支持**，转 E-F2 定位；若 FSYS1 gates 位变 0（与 D 轴现有证据矛盾）→ 重开 D 轴。
  - 若只有 brcmf 超时/root ID 死而所有时钟账本稳定、UFS 活跃 → 与 D 轴 H6 一致，转 H/G 轴。
- **耗时**：准备 0.5 h；连续 7×24 h 或到故障（历史故障 0.5–21 h 不等，建议 ≥1 周且至少重复 3 次事件）；采样 1 Hz 负载可忽略。
- **可复现**：固定采集脚本版本、固定 SSH 只读命令、保存原始 `clk_summary`/`pcie` jsonl 与事件时间戳。

### E-F2（需另批；只读探针）TOP1 mux/div/gate 与 TOPC PLL 锁位的故障瞬间快照

- **目的**：直接观测 F5/F6，补齐 fixed-clock 掩盖的硬件位；这是唯一能对「TOP1 某个门控/分频被切」下判据的实验。
- **实现（只读，不写硬件）**：
  - 另批一个只读内核模块（或扩展已有 `/proc/exytest` 接口，不写任何寄存器）或 uniLoader 提供的一次性读出通道，1 Hz 记录并在 root ID 首次全 1 时同步抓帧、写入 pstore/ramoops 或内核环（掉电后仍可取证）：
    - TOP1 非 +0x000 区域：`0x105E0200`（TOP10）、`0x105E0204`（TOP11）、`0x105E020C`（TOP13）、`0x105E0224/228/22C`（FSYS0/1/11）、
      `0x105E060C/624/628/62C`（DIV）、`0x105E080C`（ACLK_TOP13）、`0x105E0A24/0A28/0A2C`（SCLK_TOP1_FSYS0/1/11）。
      **严禁读 `+0x000`（SEA，10-24 已实测）；只做严格 4 字节 readl。**
    - TOPC 锁位：`0x10570000`（CC_PLL_LOCK）、`0x10570004`（BUS0）、`0x10570008`（BUS1_DPLL）、`0x1057000C`（MFC），以及 CON0。
    - 同步：FSYS1 gates/mux、ELBI、PMU/QCH、UFS 心跳、root config。
  - 阶段二不改源码，故此实验需 lead 另行批准（改内核/加载模块/重启不在本阶段授权内）；本报告只给方案。
- **变量**：故障事件；对照：同一 boot 故障前、健康 boot、S-Boot/10-24 读回的期望位值
  （MUX_TOP10=0x00011110、MUX_TOP11=0、MUX_TOP13=0、MUX_FSYS1=0x00010000、MUX_FSYS11=0x03000000、DIV_TOP13=0x77000000、DIV_FSYS1=0x00030307、DIV_FSYS11=0x1100f00f；门控位需同 boot 前后比较）。
- **判据（可证伪）**：
  - `ENABLE_SCLK_TOP1_FSYS1` bit0 由 1→0（或 `MUX_SEL_TOP1_FSYS1[1:0]`/`DIV_TOP1_FSYS1[5:0]` 偏离 S-Boot 值）且 bit16 与其他位不变，同时 DBI/ELBI 失效
    → **支持 F5（PCIe 专属 TOP1 支路）**；
  - 所有 TOP1 gate=1、mux/div 等于 S-Boot 期望值、TOPC 锁位=1，且同一时刻 root ID 全 1 / ELBI LINK_DOWN
    → **F5/F6 被证伪（至少不是持续型 TOP1/PLL 故障）**，转 G/H；
  - TOPC PLL 锁位掉 0（bus0/bus1/mfc）且伴随 UFS 错误/停滞 → 支持共享 PLL 失锁；若仅锁位掉 0 但 UFS 仍活跃 → 先怀疑读数/瞬态，重测；
  - 多个 TOP1 gate 位同时掉 0 → 支持「TOP1 公共电源/复位」类假设（与 B 轴 UFS 存活矛盾，若出现必须重审 B）。
- **耗时**：只读模块开发+回归约 0.5–1 天（需单独审批/测试机）；数据采集同 E-F1（≥1 周或至 3 次故障）；风险最低（只读、避开 +0x000），但模块加载与重启需另批。
- **备注**：10-24 已证明 `0x105E0200` 可读；`+0x000` 会 SEA 且 `copy_from_kernel_nofault` 救不了，须严格 ioremap+readl 并保持代码白名单偏移。

### E-F3（需另批；与 G/H 联测）故障瞬间 combo PHY 锁位/LTSSM 与 TOP1 同步快照

- **目的**：把「TOP1 refclk 假说」与「PHY 自身/PLL 失锁」分开。
- **变量**：故障事件；**对照**：健康/故障前基线；**观测**：在 E-F2 的同一帧里加上 ELBI `RDLH_LINKUP/IRQ_SPECIAL/IRQ_LEVEL/DSTATE`、PHY PLL lock/ready 位（`drivers/pci/controller/dwc/pci-exynos7420.c:485-560` 的自有 combo PHY 寄存器，G 轴定义）、root/endpoint config。
- **判据**：若故障前/时 PHY PLL lock 掉、LTSSM 离开 L0，而 TOP1 各 gate/div/mux 与 PLL lock 不变 → 失联在 PHY/参考选择/供电（G 轴），非 TOP1；
  若 TOP1 位变而 PHY 只是随后掉锁 → TOP1 假说成立；
  若 PHY PLL 一直锁、LTSSM 仍报 L0 而 DBI config 全 1 → 支持 H 轴（DBI/AXI 访问路径）而不是时钟域。
- **耗时**：需新内核补丁（类似 0004 的故障触发快照）+ 构建/刷机/验证 ≈ 1–2 天，另批；与 G/H 轴共享故障帧数据，避免重复实验。

> 关于「从 SMC/TrustZone 或 PHY PLL ready 位反推」：目前没有任何文档化 SMC ID 用于读 TOP1；vendor 侧 UFS FMP/SMU 走 SMC 的记录（B 轴）不提供时钟读接口，盲试 SMC 调用有复位/安全异常的不可控风险，不建议作为首选。
> 直接非安全态读 TOP1 的 `0x200+` 偏移已被 10-24 实测可行（仅 `+0x000` SEA），所以「只读探针 + 故障瞬间抓帧」是更可控的验证路径。
> PHY PLL ready 位可在 PHY 寄存器中直接/间接观测（详见 G 轴），但它只能反推 PHY 参考是否存在，不能证明 TOP1 的具体门控位；需与 E-F2 同步采样才能定案。

---

## 5. 未定问题与后续

1. **F5 唯一残留**：`ENABLE_SCLK_TOP1_FSYS1` bit0（`sclk_phy_fsys1`）与 `mux/div` 在 6544–6586 s 的真实值未知。必须靠 E-F2 在故障瞬间读 TOP1（只读）。
2. **F6**：TOPc PLL 锁位没有运行期记录；当前 `clk_summary` 只证明 CON 内容/S-Boot 配置还在，不能证明 6544 s 时锁着。E-F2 需加入 TOPC LOCK 寄存器。
3. **桩频率与 S-Boot 不一致（F4）**：这里反推为 `aclk_fsys1_200=100MHz`、`sclk_phy_fsys1=100MHz`、`sclk_ufsunipro20=167MHz`，与桩 200/26/200 不符；
   建议在另批的维护窗口用只读探针直接读 TOP1 `0x228/0x628/0x60c/0x20c/0x200/0x204` 并核对（与 E-F2 同一探针即可）。
   **注意：当前驱动不查询 rate，且 WiFi 工作 6500+ s，故这不构成本次失联的解释；它只是说明桩不能当作真实频率的可靠依据。**
4. **供 G/H 轴的线索**：
   - G 轴：故障 ELBI `link=0x3b01f11` 的 LTSSM 仍是 L0，需读 PHY PLL lock/ready 判断 refclk 是否曾消失；`sclk_phy_fsys1` TOP1 门控 bit0 若掉，与 PHY 失锁的时序应是同时的。
   - H 轴：DBI config 全 1、ELBI 可读、CMU_FSYS1 门控全 1 的组合仍更符合控制器/DBI/AXI 路径问题（D 轴 H6）；`clk_summary`/同域证据不支持共享时钟原因。
5. **对阶段一主报告的更正**：`CMU_TOP0`/`CMU_TOPC` 实际是启用的（`exynos7420-zeroflte.dts:602-608`、#17 候选 DTB、live `/proc/device-tree`），
   只有 `CMU_TOP1` 被 delete-node；因此「PLL 完全不可见」的说法应改为「PLL 内容可见但锁位不轮询；TOP1 的 mux/div/gate 不可见」。
   另外 `D-clock-power.md` 中 H3 的表述（TOP1 的 PLL 参考不可观测）可按本报告细化。

---

## 附录 A：本次只读命令与输出留存

```bash
# 1) #17 日志时钟/PLL/故障窗过滤
python3 - <<'EOF'
import json,gzip
for l in gzip.open('src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/kernel.jsonl.gz','rt'):
    d=json.loads(l); m=d.get('MESSAGE',''); t=int(d.get('__MONOTONIC_TIMESTAMP','0'))/1e6
    if any(k in m for k in ['exynos7420-pcie 157b0000','clk: Not disabling','PLL','SEA','external abort']):
        print(round(t,3), m[:200])
EOF

# 2) #17 实际 DTB 拓扑
dtc -I dtb -O dts -q \
  src/linux-7.4-rc5-g9209-camera-build/wifi-diagnostic-20261213-0641/candidate/exynos7420-zeroflte.dtb \
  | grep -n -E 'clock-controller@10570000|clock-controller@105d0000|clock-controller@105e0000|status = "okay"' | head

# 3) live #18 只读（无写操作）
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 root@192.168.5.34 '
  cat /proc/uptime
  grep -E "fout_(bus0|bus1|cc|mfc)_pll |dout_sclk_(bus0|bus1|cc|mfc)_pll |mout_topc_|sclk_phy_fsys1_26m|sclk_combo_phy_embedded_26m|mout_fsys1_phyclk_sel1|sclk_phy_fsys1 |aclk_fsys1_200|mout_aclk_fsys1_200_user|dout_pclk_fsys1|aclk_ufs20_link|sclk_ufsunipro20" /sys/kernel/debug/clk/clk_summary
  ls /proc/device-tree/soc@0/ | grep clock-controller
'

# 4) S-Boot TOP1 写入点（离线反汇编）
grep -n -E "33150:|3315c:|33170:|33180:|33194:|331a4:|331b8:|331cc:|33370:|3339c:" \
  /home/duanjb666/sboot-analysis/sboot_full.S
```

- 本次 live 输出临时文件：`/tmp/f-live-clk-excerpt.txt`
- 证据等级说明：
  - 「强证据（反推，无 live TOP1 直读）」：S-Boot 反汇编 + 10-24 读回 + live TOPC 速率三重一致的频率反推（F4 中的 100/167/100 MHz）。
  - 「证伪」：共享 TOP1 上游持续性失效（F2），由 UFS 故障后数小时活跃 + 三支时钟链同源证据反驳。
  - 「未定」：F5（仅 `ENABLE_SCLK_TOP1_FSYS1[0]` 支路）与 F6（PLL 瞬时失锁），均需 E-F2 故障瞬间只读快照。
- 可回滚/清理：本轴未向手机写入任何内容；SSH 仅执行 `cat/grep/ls`；未加载/卸载模块、未改任何寄存器。
