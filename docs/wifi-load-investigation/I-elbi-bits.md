# I · 解码 ELBI 位（special / pulse / en_special）

日期：2026-12-14（UTC+8 22:29 现场，23:10–23:17 只读复核）
范围：`0x15660000` ELBI 窗口的 `IRQ_PULSE(0x000)`、`IRQ_LEVEL(0x004)`、`IRQ_SPECIAL(0x008)`、`IRQ_EN_SPECIAL(0x014)`。
约束：只读（现场未重启、未写寄存器）；以下所有结论区分 **已定义 / 观察事实 / 推测**。

---

## 0. 结论摘要

1. **有源码/公开出处的 bit 只有这些**：
   - `IRQ_SPECIAL[2]` = `LINK_DOWN`（本驱动 `EXYNOS7420_PCIE_IRQ_LINK_DOWN = BIT(2)`；原厂 3.10 驱动用 `(0x1 << 2)` 判 link down）。
   - `IRQ_PULSE`：bit0/2/4/6 = `INTA/INTB/INTC/INTD_ASSERT`，bit18 = `RADM_PM_TO_ACK`（TeamNexus `pci-exynos.h`）。**bit8（本次故障的 0x100）没有定义**。
   - `IRQ_LEVEL[1]` = MSI pending（driver 用它做 `pending & BIT(1)` 循环条件）；`IRQ_LEVEL[4]` 原厂在建链时轮询 `LEVEL & 0x10` 作为 link-up 判据；**bit3 未定义**。
   - `IRQ_EN_LEVEL[1]` = MSI 中断使能，`IRQ_EN_LEVEL[4]` = link-down 通知使能（原厂 7420 在 link-up 后置该位；#19 在 post_init 置、在 handler 清）。
2. **`IRQ_SPECIAL` 的 bit3 / bit4 / bit5 / bit17 / bit18 全部没有公开定义**：TeamNexus 7420 头文件、DWC 头文件、mainline `pci-exynos.c`、原厂 `pci-exynos.c` 都没有给它们命名（`基带-modem/evidence/ref-TeamNexus-pci-exynos.c` 只用 bit2）。因此下面只给**观察事实 + 明确标注的推测**，不硬造名字。
3. **`IRQ_EN_SPECIAL` 的 bit0（健康 0 → 故障 1）没有找到写过 1 的软件路径**：全树只有两处把 0x014 写成 0（host_init / remove path）；#19 的 link_event 只写 `IRQ_EN_LEVEL`；手机端哨兵是 `O_RDONLY + PROT_READ`；`tools/test-g9209-wifi-timeout.py` 里的 `elbi[...EN_SPECIAL/4] = 1` 只是主机侧单元测试的模拟内存，不碰硬件。该 bit 的变化在**两次独立故障（12-13 #17、12-14 #19）以及更早故障日志中均出现**，且与本 boot 前 3406 帧恒 0 形成对照 → **观察事实：硬件在失联序列中置起了 bit0（或存在未知的未审计写入路径）**；"谁写的"仍属**未定**。
4. **`IRQ_LEVEL` 掉链瞬间读到的 `0x0` 是原始读数，不是我们先清掉的**：#19 handler 先读 `level`，再打印/记录，最后才 W1C 写回；读到的 0x0 与同刻 `lnk` 低 5 位 `0x02 = Polling.Active`、`special=0x14` 自洽——链路离开 L0 时 `LEVEL` 的 bit3/bit4 电平状态掉到 0；链路回到 L0 后又恢复 `0x18`。
5. **指纹对比确认**：`0x2003c`（#17）= `0x20038`（#19）| `BIT(2)`，逐位差只有 bit2——正是 #19 的 linkdown handler 在 2536.793 读到 `special=0x14` 后 W1C 写回清掉的那一位。`pulse=0x100`、`en_special=1` 两次完全一致。更早的 12-12 故障日志里同样出现 `special=0x2003c`、`en_special=1`，但 `pulse=0x200100`（多了 bit21）——bit21 同样无公开定义。
6. **能说明什么**：ELBI 侧已确定发生了 **真实 link-down（bit2）**，并锁存了一整套可复现的、未公开命名的状态/事件位。最值得注意的是 **bit18：健康/上电基线为 1，link-down 瞬间变 0，链路重训回 L0 后仍为 0**（而 bit17 回到 1）。这只说明"ELBI 级别有一个健康态位在重训后没有恢复"，**不能仅凭这些 bit 给根因定性**（PHY/PLL/供电/端点/控制器都可能产生 link down 和这套位）；根因需要结合其它轴与实验。

---

## 1. 现场与时间线（只列与 ELBI 有关的读数）

来源：`/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`（下称 `INC/`）；手机 live dmesg 复核见 §6。

| 时刻（uptime / host wall） | 事件 | PULSE 0x000 | LEVEL 0x004 | SPECIAL 0x008 | EN_PULSE 0x00c | EN_LEVEL 0x010 | EN_SPECIAL 0x014 | 备注 | 出处 |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
| 健康稳态（本 boot 3406 帧） | 1 Hz 采样 | 0 | 0x18 | 0x60000 | 0 | 0x02 或 0x12 | 0 | `lnk` 低 5 位 0x11(L0) | `INC/samples2.log:1-3406`、`INC/meta.json` |
| 0.376 s（boot post_init） | `Wi-Fi link monitor: initial level=0x18 special=0x60008 enabled=0x12` | (未打) | 0x18 | **0x60008** | (未打) | 0x12 | (未打) | boot 刚建链后 bit3 置位，随后健康稳态回到 0x60000 | `INC/dmesg.txt:266` |
| 2536.793447 s | `Wi-Fi link event: level=0x0 special=0x14 enable=0x12 link=0xc4a4a02 dstate=0x0 ltssm_en=0x1` | **0x100**（由 `last_irq` 记录确认） | **0x0** | **0x14** | 0（采样） | 0x12→handler 清成 0x02 | (此时值未打印) | `lnk` 低 5 位 0x02=POLL_ACTIVE；`special`=bit2+bit4 | `INC/dmesg.txt:11344`；手机 dmesg:11352（`last_irq=0x100/0x0/0x14`） |
| 2537.217339 s | `Config iATU control read all ones` | — | — | — | — | — | — | DBI 开始不可访问 | `INC/dmesg.txt:11347` |
| 22:29:45.212（≈2538 s） | 哨兵触发样本 `sp=00020038 lv=00000018 pl=00000100 enl=00000002 ens=00000001` | **0x100** | **0x18** | **0x20038** | 0 | 0x02（被我们的 link_event 清掉 bit4） | **0x1** | `lnk` 已回 0x11(L0)，DBI vendor=0xffffffff | `INC/samples2.log:3407`（末行）、`INC/meta.json` |
| 2543.985465 s | `Wi-Fi timeout ELBI special=0x20038 en_special=0x1 pulse=0x100 level=0x18 link=0x3788611 dstate=0x0` | 0x100 | 0x18 | 0x20038 | 0 | 0x02 | 0x1 | 与触发样本一致 | 手机 dmesg:11353（现场复核） |
| 2026-12-14T15:16:57Z（uptime 5366.26 s，故障后约 40 min） | 本次只读 /dev/mem 读 3 帧（间隔 1 s） | 0x100 | 0x18 | 0x20038 | 0 | 0x02 | 0x1 | 3 帧全同；`link` low5=0x11(L0) | 本次 SSH 只读复核（见 §6） |

**关键时序点**：在 2536.793447 的 linkdown 中断里，`last_irq` 记录的 `pulse=0x100, level=0x0, special=0x14`。这说明：

- `PULSE` 的 bit8 在 **linkdown 中断当时就已经置位**（不是 1 秒后才有）；而它被 handler 读后写回清掉，却又在 1 秒后的快照里重新是 0x100（说明它重锁存了，或该位不会被写回清掉）。
- `SPECIAL` 在 linkdown 中断当时只有 bit2+bit4（0x14），**没有** bit3/bit5/bit17/bit18；bit3/5/17 是在之后 1 秒内（链路重训过程中）才出现的（0x20038）。
- `LEVEL=0` 在 linkdown 中断读到时成立；1 秒后链路回到 L0，`LEVEL` 恢复 0x18。

---

## 2. `IRQ_SPECIAL (0x008)` 逐位

### 2.1 位表（32 位）

| bit | 值 | 定义/出处 | 观察事实（健康 → linkdown 中断 → 故障样本） | 判定 |
|---:|---:|---|---|---|
| 0 | 0x1 | 无公开定义 | 0→0→0 | 未定义/未观测到 1 |
| 1 | 0x2 | 无公开定义 | 0→0→0 | 未定义/未观测到 1 |
| **2** | 0x4 | **LINK_DOWN**：`pci-exynos7420.c:72` `#define EXYNOS7420_PCIE_IRQ_LINK_DOWN BIT(2)`；原厂 `ref-TeamNexus-pci-exynos.c:710-720` 用 `val & (0x1 << 2)` 判链路断；`local driver:565-567` 同样判断并 W1C | 0（健康）→ **1**（linkdown 中断 0x14）→ 0（0x20038，#19 handler 已 W1C 清掉） | **已定义** |
| 3 | 0x8 | 无公开定义 | 0（健康稳态）→ 0（linkdown 中断）→ **1**（故障 0x20038）；boot post_init 时为 **1**（0x60008） | 未定义；**观察**：与建链后/重训后的置位时序相关（推测） |
| 4 | 0x10 | 无公开定义 | 0（健康）→ **1**（linkdown 中断 0x14）→ **1**（故障 0x20038）；handler 在 linkdown 用 W1C 写回 0x14 后仍再次为 1 | 未定义；**观察**：link-down 当时出现，且重训后再次锁存（推测：link 变化/重训相关锁存位） |
| 5 | 0x20 | 无公开定义 | 0（健康）→ 0（linkdown 中断）→ **1**（故障 0x20038） | 未定义；**观察**：只在 linkdown 之后的重训窗口出现（推测） |
| 6–16 | 0 | 无公开定义 | 全 0 | 未定义/未观测到 1 |
| **17** | 0x20000 | 无公开定义 | **1**（健康 0x60000、boot 0x60008）→ **0**（linkdown 中断 0x14）→ **1**（故障 0x20038） | 未定义；**观察**：健康为 1，在 linkdown 瞬间掉 0，重训回 L0 后回 1（像电平状态位，推测） |
| **18** | 0x40000 | 无公开定义 | **1**（健康 0x60000、boot 0x60008）→ **0**（linkdown 中断 0x14）→ **0**（故障 0x20038，之后 40 min 仍 0） | 未定义；**观察**：健康为 1，linkdown 掉 0 后**在 LTSSM 回到 L0 仍没恢复**；是整个指纹里唯一持续缺失的健康位（推测：某个 link/DLL/控制器内部状态位，但**无法命名**） |
| 19–31 | 0 | 无公开定义 | 全 0 | 未定义/未观测到 1 |

> W1C 行为：原厂和 mainline handler 都是 `val = readl(SPECIAL); ... writel(val, SPECIAL);`（本驱动 `pci-exynos7420.c:564-567`；原厂 `:710-720`）。#19 在 linkdown 读 `0x14` 后写回 `0x14`，1 秒后 bit2 变 0 → 支持 bit2 是 W1C。
> 健康稳态 `special` 恒为 0x60000（bit17/18=1），而 MSI handler 在此期间仍以约 6.5 次/s 的频率写回 SPECIAL（i58 在 21:23→22:29 从 58338 增到 84241，约 6.5/s）——说明 bit17/18 不是"写 1 清除后保持 0"的普通一次性事件位；它们要么是每次写清后硬件立即再次置起的电平状态，要么不可写清（推测）。
> 另有参考坐标：`IRQ_LEVEL` 的 bit1（MSI pending）在 21:48:13 的样本里曾到 0x1a，证实 `LEVEL` 是活状态寄存器而不是纯事件锁存。

### 2.2 为什么 bit3/4/5/17/18 不能给出名字

- TeamNexus Exynos7420 3.10 内核的 `drivers/pci/host/pci-exynos.h` 全文（已拉取核对）只定义：
  - `PCIE_IRQ_PULSE` 的 `IRQ_INTA/INTB/INTC/INTD_ASSERT (1<<0/2/4/6)` 与 `IRQ_RADM_PM_TO_ACK (1<<18)`；
  - `PCIE_IRQ_EN_LEVEL` 的 `IRQ_MSI_ENABLE (1<<1)`、`IRQ_LINKDOWN_ENABLE (1<<4)`；
  - **没有** `PCIE_IRQ_SPECIAL` 的任何位宏（驱动正文硬编码 `0x1 << 2`），也**没有** `PCIE_IRQ_EN_SPECIAL` 的任何位宏。
  该头文件还出现在 SkyHigh N920（Exynos 7420）内核源码的同名位置，内容相同（已比对）。
- mainline 的 `drivers/pci/controller/dwc/pcie-designware.h` 没有 Samsung ELBI IRQ 位定义（ELBI 是三星 wrapper，DWC 核心头不描述它）。
- 本树 `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c:42-72` 也只定义了 `PULSE/LEVEL/SPECIAL` 的偏移、`INTA..INTD`、`MSI_ENABLE`、`LINKDOWN_ENABLE`、`LINK_DOWN`，其余位没有名字。
- 唯一相关的"后代 IP"（Samsung gs101 / Exynos 9820 系列 PCIe 驱动 `pcie-exynos-rc.h`）使用不同的 ELBI 布局（IRQ0/1/2 偏移不同，IRQ2 特殊位定义在 bit16/17/24 为 MSI falling/rising、RADM CPL timeout），**不能**把其位号直接套到 7420 的 bit3/4/5/17/18 上。这里只作为"同门 IP 曾把 SPECIAL 类寄存器用于 MSI/CPL 事件"的旁证，**不据此命名 7420 的位**。

**结论**：bit3/4/5/17/18 只能记为"**未公开定义；观察上属于 link-down/重训序列的硬件状态/事件位**"。任何把它们叫成 PHY PLL、电源、DBI、AER 的说法都只是猜测，本文不采纳为结论。

---

## 3. `IRQ_PULSE (0x000)`

| bit | 定义/出处 | 观察 |
|---:|---|---|
| 0 | `IRQ_INTA_ASSERT`（TeamNexus header） | 健康/故障均 0 |
| 2 | `IRQ_INTB_ASSERT` | 0 |
| 4 | `IRQ_INTC_ASSERT` | 0 |
| 6 | `IRQ_INTD_ASSERT` | 0 |
| 18 | `IRQ_RADM_PM_TO_ACK`（原厂 `:1536` 用它等 PME turn-off 的 ACK） | 0 |
| **8** | **无公开定义（0x100）** | 健康 0；**linkdown 中断的 `last_irq` 里已为 0x100**；故障后 1 s 及 40 min 后仍 0x100；#17 故障也是 0x100；12-12 的故障日志为 **0x200100**（bit8+bit21） |
| 21 | 无公开定义（0x200000） | 仅在 12-12 的一次故障日志中出现（与 bit8 同时）；12-13/12-14 未见 |

- 驱动初始化把 `IRQ_EN_PULSE` 写 0（无 INTx 中断）；但 `PULSE` 状态仍会置位（bit8）。因此 `IRQ_EN_PULSE=0` 只表示"不使能该中断源"，不等于"状态不锁存"。
- **已知事实**：bit8 与 linkdown 事件在时间上绑定（linkdown 中断读到时已经置位），且 MSI 计数 i58 在故障前后均为 84241、不再增长，故 bit8 不是普通 MSI 计数/到达事件（推测：可能是 link-down/重训相关的脉冲事件；**未定义，不命名**）。
- 12-12 故障中额外出现 bit21；它与本次无关但说明 `PULSE` 还有其他未知位可在故障序列中置位。

---

## 4. `IRQ_EN_SPECIAL (0x014)`：谁写的？

### 4.1 源码审计

- #19 树（`/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c`）中该寄存器的全部出现：
  - `:50` 宏定义 `EXYNOS7420_PCIE_IRQ_EN_SPECIAL 0x014`
  - `:537` `mask = readl(elbi + EXYNOS7420_PCIE_IRQ_EN_SPECIAL)`（仅读取，用于快照）
  - `:1066` `writel(0, ep->elbi_base + EXYNOS7420_PCIE_IRQ_EN_SPECIAL)`（`host_init` 初始化写 **0**）
  - `:1301` `writel(0, ep->elbi_base + EXYNOS7420_PCIE_IRQ_EN_SPECIAL)`（remove/cleanup 写 **0**）
  - 全树 `grep EXYNOS7420_PCIE_IRQ_EN_SPECIAL` 无其它写点；设备树中 `0x15660000` 只属于该 PCIe 节点。
- `#19` patch 的 `wifi_link_event()` 只写 `IRQ_EN_LEVEL`（清 bit4），不改 `0x014`；正常 IRQ handler 只 W1C `PULSE/LEVEL/SPECIAL`。
- 手机端 `g9209-wifi-sentry2.py` 用 `os.open("/dev/mem", O_RDONLY)`、`mmap(..., PROT_READ)`，是只读采样器；本机构上的 `tools/test-g9209-wifi-timeout.py:173` 虽有 `elbi[EN_SPECIAL/4] = 1`，那是对主机内存数组的单元测试模拟，**不访问真机 MMIO**。
- 结论：**当前核内不存在把该 bit 写 1 的代码路径**。它是"硬件自置"还是"未审计的别的路径"无法仅从源码判定；从现象上看，它只在与 link-down 相同的窗口出现（前 3406 帧恒 0，故障帧=1；#17=1；12-12 故障日志=1），所以**工作假设是硬件/未公开状态机在该事件中使 bit0 变为 1**（推测，不是定论）。

### 4.2 为什么不能直接说"硬件自置已证实"

- 没有总线/寄存器写监视证据（没有 watchpoint / trace），无法排除如某次总线写、硬件侧未公开 FSM、或其他未见的写路径。
- 该寄存器名是 `IRQ_EN_SPECIAL`（按命名应是使能寄存器），但 **bit0 的语义自身都未公开**；也可能它并不纯粹是使能位（例如同时承载状态/自动使能），这在 7420 的手册外无法核实。
- 相关事实：`IRQ_EN_SPECIAL` 在 #17 与 #19 的故障里都从 0→1（健康基线 pcie-close.jsonl.gz 为 0），且 `IRQ_EN_LEVEL` 的 bit4 被 #19 handler 清掉后没有恢复为 0x12——说明这个 0→1 不是由"我们的 handler 操作 EN_LEVEL"直接引起的（handler 没有写 0x014），但不排除硬件在同一事件里的联动。

### 4.3 可验证的实验（不写现场；下一个内核/下一次故障窗口）

- **实验 I-E1（最先做，只读+加打印）**：在下一次构建的 `exynos7420_wifi_link_event()` 入口、以及 handler 读取 `pulse/level/special` 的同一段里，立即读取并打印 `EN_SPECIAL(0x014)`、`EN_PULSE(0x00c)`（**在任何 W1C 写之前**）；同时在 1 kHz 采样器里记录 `0x000–0x018` 的时间序列，触发条件用现有的 DBI all-ones 或 linkdown IRQ。判据：
  - 若 linkdown handler 读到时 `en_special` 已为 1 → 硬件置位发生在 linkdown 中断被 CPU 取走之前（或至少不在本 handler 代码内）→ 强支持"硬件/外部事件置位"；
  - 若 linkdown handler 读到时为 0、而重训回 L0 后变 1 → 置位发生在重训阶段（可能是 link-up 路径），可进一步把 bit0 与 bit3/4/5/17 的出现顺序对齐。
  - 同时记录 `pulse` 在 W1C 前后是否真的被清：若写完 0x100 后回读又立刻是 0x100，说明该位不是普通 W1C 或硬件立即重锁存。
- **实验 I-E2（后续、需写入权限的单独授权）**：在保留现场的设备上（或在可回退的额外 boot、非当前故障现场）对 `0x014` 写 0：
  - 若保持 0 并伴随中断行为变化 → 说明是普通 RW 使能位，只是被未知来源置 1；
  - 若写 0 后立刻回读为 1 或写操作被忽略 → 说明 bit0 是硬件自置/只读类状态（或该位是粘滞位），从而排除"软件遗漏写 0"的猜测。
  - **本次未执行该写入**（违反现场只读约束）。
- **实验 I-E3（位语义映射，需授权构建/实验窗口）**：在独立可控 boot 上走 `stop_link`/`start_link`（不碰当前现场），每步前后读 `PULSE/LEVEL/SPECIAL/EN_SPECIAL` 并加时间戳，分离"仅 link down"与"重训回到 L0" 两个阶段，验证 bit3/4/5/17/18 哪些是 link-up 事件、哪些是 link-down 事件（只是归因到链路事件，不夸大为 PHY/电源根因）。

---

## 5. `IRQ_LEVEL (0x004)`：掉链瞬间为什么是 0

- 原厂 3.10 驱动在 `exynos_pcie_establish_link()` 里置 LTSSM enable 后，循环等待 `readl(ELBI + PCIE_IRQ_LEVEL) & 0x10` 来判断链路是否已经 up（`ref-TeamNexus-pci-exynos.c:334,347`）；同一驱动在 link-up 后把 `IRQ_EN_LEVEL |= IRQ_LINKDOWN_ENABLE(1<<4)`（`:689-691`）。→ **`LEVEL[4]` 是链路状态/链路变化相关位（原厂用法是建链等待的 link-up 判据；本驱动注释也说 LEVEL[4] 在健康建链时也会锁存，`#19 patch wifi_link_event` 注释）**。
- 本现场：健康 `LEVEL=0x18`（bit3+bit4 常 1）；`#19` 在 2536.793447 的 handler **先 `level = readl(LEVEL)`，打印/记录后才在 handler 后段 `writel(level, LEVEL)`**（见 `patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch` 的 handler hunk 顺序）。所以打印的 `level=0x0` 是**原始读数**：当时 LTSSM 低 5 位 `0x02 = Polling.Active`（链路已离开 L0），`LEVEL` 的 bit4 link 状态与 bit3 一起掉到 0；bit1（MSI pending）也为 0，与 `i58` 在故障后 84241 不再增长一致。
- ~1 秒后链路回到 L0（`lnk` 低 5 位 0x11），`LEVEL` 恢复 0x18（bit4 重新为 1）。→ **level=0 不是软件清出来的，而是"掉链当刻链路状态位=0"的直接结果**；恢复后 bit3/4 又为 1，说明它们是电平/可重锁状态的位。
- `LEVEL[3]` 无公开定义（健康/故障均 1，linkdown 当刻 0，与 bit4 同步），只能记录观察；不能指定语义。

---

## 6. 证据清单（带出处）

1. **#19 现场、掉链时刻与故障样本**：
   - `INC/dmesg.txt:11344`（2536.793447）：`Wi-Fi link event: level=0x0 special=0x14 enable=0x12 link=0xc4a4a02 dstate=0x0 ltssm_en=0x1`（link 低 5 位 0x02=POLL_ACTIVE）。
   - `INC/dmesg.txt:266`：`Wi-Fi link monitor: initial level=0x18 special=0x60008 enabled=0x12`（boot 基线里 special 有 bit3）。
   - `INC/samples2.log:3407`（22:29:45.212）：`sp=00020038 lv=00000018 pl=00000100 enl=00000002 ens=00000001 ... lnk=0339c511`；同文件第 1–3406 行统计：sp 3406/3406 帧为 `00060000`，pl 全 0，ens 全 0（唯一变化在末帧）。`INC/meta.json` 记录同一触发样本。
   - 手机现场只读复核（2026-12-14T15:16:57Z，uptime 5366.26 s，SSH `/dev/mem` `O_RDONLY`）：连续 3 帧 `pulse=00000100 level=00000018 special=00020038 enp=0 enl=0x2 ens=1 linklow=0x11`；`dmesg` 11352 行 `... last_irq=0x100/0x0/0x14`（2536.793 linkdown handler 当时 PULSE 已是 bit8，LEVEL=0，SPECIAL=0x14）。
2. **#17 对比证据（12-13）**：
   - `src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/kernel.jsonl.gz:1302`：`Wi-Fi loss ELBI special=0x2003c en_special=0x1 pulse=0x100 level=0x18 link=0x3b01f11 dstate=0x0`。
   - 健康基线：`src/linux-7.4-rc5-g9209-camera-build/wifi-diagnostic-20261213-0641/after/pcie-close.jsonl.gz` 第 2 行 JSON `MESSAGE`：`special:393216`（0x60000）、`enSpecial:0`、`pulse:0`、`level:24`(0x18)、`ltssm:17`(0x11)。健康基线另见 `src/linux-7.4-rc5-g9209-camera-build/camera-usb-20261211-1557/wifi-boot16-health.log` 与 `camera-wifi-20261211-2105/wifi-sideband-between-runs.log`（各 1 条 observation，均为 `"special":393216, "enSpecial":0, "level":24, "ltssm":17`）。
   - 更早 12-12 故障：`src/linux-7.4-rc5-g9209-camera-build/camera-incident-20261212-1812/observers.log:12`：`"pulse":2097408,"level":24,"special":131132,"enPulse":0,...,"enSpecial":1"`（0x200100 / 0x2003c / enSpecial=1）。
3. **原厂/头文件来源**：
   - 本地 `基带-modem/evidence/ref-TeamNexus-pci-exynos.c:334,347`（等待 `PCIE_IRQ_LEVEL & 0x10` 判 link-up）；`:704-720`（读 PULSE/LEVEL/SPECIAL，`val & (0x1<<2)` 判 linkdown，写回清）；`:732-740`（EN_PULSE 只使能 INTA–D，EN_LEVEL/EN_SPECIAL 写 0）；`:821-823`（EN_LEVEL |= IRQ_MSI_ENABLE）。
   - 原厂头文件（联网核对，2026-12-14）：`https://raw.githubusercontent.com/TeamNexus/android_kernel_samsung_exynos7420/nx-8.1-new-3.10.108/drivers/pci/host/pci-exynos.h`：`IRQ_INTA/INTB/INTC/INTD_ASSERT = 1<<0/2/4/6`、`IRQ_RADM_PM_TO_ACK = 1<<18`、`IRQ_MSI_ENABLE = 1<<1`、`IRQ_LINKDOWN_ENABLE = 1<<4`；无 `IRQ_SPECIAL` 位宏。另本地克隆 SkyHigh N920 7420 内核（`/tmp/exynos7420-mm`，2026-12-14 核对）同文件内容一致。
   - 本树 `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c:42-72`（偏移与 `EXYNOS7420_PCIE_IRQ_LINK_DOWN BIT(2)`、`IRQ_LINKDOWN_ENABLE BIT(4)`）与 `:558-567`（handler 读/写 SPECIAL）。
4. **写路径审计**：
   - `#19` 树 `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c:50,537,1066,1301`（唯一读/写 EN_SPECIAL 的代码位置，写值均为 0）；全树 grep 无其它写点；DTS `0x15660000` 仅属于 `pcie@157b0000`。
   - `tools/g9209-wifi-sentry2.py:117-120`（`/dev/mem` `O_RDONLY`、`PROT_READ`）；`tools/test-g9209-wifi-timeout.py:173` 仅单元测试内存数组模拟。

---

## 7. 结果能说明什么 / 不能说明什么

**能说明**：
- ELBI 自身仍然可读，且它不是全 1 噪声：PULSE/LEVEL/SPECIAL/EN 寄存器的值都是结构化的。
- 硬件确实锁存过 link-down（SPECIAL[2]）；#19 还抓到了同刻 LTSSM Polling.Active（`0x02`）、LEVEL 链路状态位掉 0、PULSE bit8 置位。
- `SPECIAL bit18` 在健康时为 1，故障后（即使 LTSSM 回到 0x11=L0）一直为 0；`bit3/4/5/17` 在重训后出现/恢复。→ 这套位对"故障前健康 / 故障后不可恢复"有区分力，可作为 ELBI 级故障指纹的一部分；但位名和物理含义未公开。
- 两次独立故障（#17、#19）的 ELBI 指纹除 bit2（被 #19 handler 清）外逐位一致；更早 12-12 故障也同样出现 `special=0x2003c, enSpecial=1`（pulse 额外有 bit21）。→ **现象可复现，不是随机读值。**

**不能说明**：
- 不能用这些未定义位判断根因是 PHY/PLL、供电、端点固件、控制器内部 DBI/AXI 的哪一层；它们最多给出"ELBI 侧在 link-down 时锁存了哪些未知状态"。
- 不能从 `en_special=1` 推出"某个驱动路径漏写/误写"，也不能从"比特名里带 EN"就认定它是软件可控的纯使能位；写 1 的来源仍未定（§4）。
- 不能从 `LEVEL` 是 0 推断"是 handler 先清了才读到 0"；#19 handler 的顺序是先读后写。

---

## 8. 未解问题（下一步）

1. **bit3/4/5/17/18 与 PULSE bit8/21、EN_SPECIAL bit0 的正式语义**需 Exynos 7420 TRM/ELBI 规格或原厂内部头文件；公开 3.10 头与 DWC 头均未命名。建议在后续跟进中把 `EN_SPECIAL` 的 0→1 出现时刻（linkdown handler 内还是重训后）与各 bit 的置位顺序作为首要可视点（§4.3 实验 I-E1）。
2. 如果拿到可写窗口，再执行 §4.3 I-E2（对 0x014 写 0 的可逆测试）；当前故障现场严格保持只读。
3. 对 bit18 的持续缺失，可结合 J 轴（LTSSM↔DBI）与 H 轴（DBI/AXI）现场进一步做"寄存器状态 vs DBI 可读性"的联合采样。

---

## 9. 复核记录（只读）

- 2026-12-14T15:16:57Z：SSH `root@192.168.42.2`，`/dev/mem` `O_RDONLY|O_SYNC` + `mmap(PROT_READ)` 读 `0x15660000` 区，连续 3 帧（间隔 1 s）：
  `pulse=00000100 level=00000018 special=00020038 enp=00000000 enl=00000002 ens=00000001 linklow=11`；同时手机 dmesg 11352/11353 行与 `last_irq=0x100/0x0/0x14` 一致。
- 本次调查未写手机寄存器/未重启/未刷机/未改源码；仅做只读 SSH、只读 mmap 与主机文件读取。
