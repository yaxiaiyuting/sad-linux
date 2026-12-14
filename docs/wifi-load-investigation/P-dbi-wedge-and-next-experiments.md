# P · 控制器内部 / 故障态可观测性 + 验证 H-A 的实验设计

- 调查对象：SM-G9209（Exynos 7420），Wi-Fi PCIe 控制器 `pcie@157b0000`（ch1），端点 BCM4358（`0000:01:00.0`）
- 现场：内核 `#19`，故障态保留中（2026-12-14 22:29 起）；本次只读探测的 uptime = **6100.36 s**（ELBI/DBI）与 **6263.87 s**（PHY 全表）
- 约束执行：只读 SSH + `/dev/mem` `O_RDONLY` `mmap`；未写手机寄存器、未写 `/sys`、未重启、未刷机、未改源码。仅 2 次 `sysfs config` 读（驱动内部原有的 ELBI 握手写路径）。
- 本报告所有寄存器值均为本次新采；引用其他轴时注明出处。

---

## 0. 结论摘要

1. **当前故障态仍可读的状态面**：
   - 可读且保持健康：ELBI APPL 整页（`0x15660000`）、combo PHY 全部 67 个配置字（`0x15630000`，与 vendor CAL 表逐字一致）、PHY PCS（`0x156f00e4`）、SYSREG block（`0x1005265c`）、PMU（`0x105c071c`）、CMU_FSYS1 门控 5 字（`0x156e0000`）、CMU_TOPC 5 个 PLL CON0（`0x10570000`，lock=0x1f）。
   - 不可读：DBI 整页 `0x157b0000`（本次 26 偏移 × 3 读 = 78 次全部 `0xffffffff`，2.2–2.6 µs/次，单次离群 36.5 µs）、config 窗口 `0x1c000000`（16/16 字全 1）、sysfs 根口/端点 config。
   - **DWC core 状态寄存器（`PORT_LINK_DEBUG0 0x728` / `PORT_LINK_DEBUG1 0x72c` 等）当前没有旁路可读**：DT 里只有 DBI 窗口映射 DWC core 寄存器；config 窗口是 ATU 的下游 PCI config 路径，不是 core 内部寄存器窗口；ELBI 是 Samsung wrapper 的 APPL 寄存器，不含 `0x728` 别名，`/sys/kernel/debug/pci` 也不存在。
2. **`0x01c` 语义纠正（重要）**：vendor Exynos7420 头文件把 ELBI `0x01c` 定义为 **`PCIE_BUS_NUM`**，不是 Exynos5433 的 `CORE_RESET`（`pci-exynos.h:100`）。因此阶段三「7420 也许和 5433 一样在 0x01c 有 core reset」的类比不成立；`0x01c = 0x00100101` 只是稳定的总线号/配置寄存器值，**不要把它当 core reset 位去写**（写它会破坏 root port bus number 配置）。
3. **`0x07c` / `0x084` 仍未定**：vendor 7420 头文件与驱动均未定义/引用这两个偏移；vendor 的寄存器 dump 只把 0–0x130 整段读出来，没有给名字。当前故障态 `0x07c=0x00000001`、`0x084=0x00c00080`（bit7、22、23 置位），`0x070=0x08000410`（vendor dump 称 `LTSSM_H`）。`0x084` 是否编码 link up/width/speed 没有证据，下一健康 boot 的基线是第一步。
4. **H-A 仍是首位，但 H-G 未被排除**：现场只有 `最后成功 DBI 读 2536.0977 s（ATU）/2536.0038 s（MSI）` → `link-down 2536.7934 s` → `首次全 1 2537.2599 s`，盲窗约 0.7 s，两侧都能容纳「DBI 先死」或「同时死」。唯一决定性的方法是**在健康 boot 上用介入实验制造纯 link-down**（§3）。
5. **恢复路径的新缺口**：vendor 7420 的 `exynos_pcie_reset()` 在每次复位前都会对 `gpg2-2`（pinctrl 状态 `pcie_reset`，节点名 `pcie1_link_reset`）做 20 µs 脉冲；mainline 只在 ch0（modem）做这一步，**ch1（WiFi）没有**（`pci-exynos7420.c:1010-1016` 的 `ep->ch_num == 0` 判断）。ch1 的 `pcie_reset` pinctrl 状态在 mainline DTB 里也没有定义。任何恢复实验都应把「pinctrl link-reset 脉冲」列入复位阶梯候选（它可能就是 vendor 能恢复 DBI 而 mainline 原流程做不到的一步）。
6. **H-G 在控制器内部的头号候选是 DBI 专属时钟分支**：vendor clk 表把 `aclk_pcie_wifi1_dbi_aclk` 映射到 CMU_FSYS1 `ENABLE_ACLK_FSYS1` **bit10**（`clk-exynos7420.c:2749-2750`），而 `ENABLE_ACLK_FSYS1=0xffffffff` 只证明门控使能位为 1，不证明该门控输出在出波。可以把「DBI 时钟门控位 off/on」列为 H-G 的证伪/模拟实验（仅在测试 boot、带看门狗）。
7. **#20 捕获扩展必须加的第一项**：在 linkdown IRQ **当刻立即读一次 DBI root ID**（以及 `0x728/0x72c`、ELBI 全页、PHY、TOPC lock），而不是等到 0.4–1 s 后由超时路径去读；外加 `+1 ms/+10 ms/+100 ms/+500 ms/+1 s` 的延迟采样与 link 回 L0 时刻。清单见 §4。
8. **12-13 与 12-14 是同一硬件签名**：12-13 的 `special=0x2003c` = 12-14 link event 的 `0x14`（bit2+bit4）被 handler W1C bit2 后的 `0x20038` 再补上 bit2；`pulse=0x100`、`en_special=1`、`level=0x18`、`link` 低 5 位 `0x11`、`dstate=0` 全部一致。12-13 没有 linkdown 日志只是因为 #17 未使能 `IRQ_EN_LEVEL` bit4，且当时 special bit2 未被清。「超时先、42 s 后全 1」是采样时刻假象：12-13 首次观察到的全 1 只是 6586.200 s 的一次 config 读；结合 2 s 超时反推，DBI 失效实际上界可收紧到首次超时命令发出前，即 `(6539.486, 6542.03] s`，依然落在 linkdown 可能发生的时间段内。

---

## 1. 故障态只读状态清单 + 读数

方法：`ssh root@192.168.42.2 'python3 -'` 管道执行只读 Python；`os.open('/dev/mem', O_RDONLY)` + `mmap(PROT_READ)`；未对任何 MMIO 寄存器写入。探测脚本在主机 `/tmp/p_fault_probe.py`、`/tmp/p_phy_probe.py`，输出在主机 `/tmp/p_fault_probe.out`、`/tmp/p_phy_probe.out`。

### 1.1 窗口可读性总表（uptime 6100.36 / 6263.87 s）

| 窗口 | 物理基址 | 本次读数 | 判定 | 说明 |
|---|---|---|---|---|
| ELBI (APPL) | `0x15660000` | 整页 1024 字扫描成功；非零字见 §1.2 | **可读、值稳定** | Samsung wrapper 侧带；非全 1 |
| DBI (DWC core) | `0x157b0000` | 26 偏移 × 3 次全 `0xffffffff`；相邻 0x000–0x03c 16 字全 1 | **不可达（默认响应）** | 典型 2.2–2.6 µs，无 Oops/SError |
| config 窗口（ATU 下游） | `0x1c000000` | 16/16 字全 `0xffffffff` | **不可达** | 需 ATU 已编程（上次编程保留）；同 DBI 全 1 |
| sysfs 根口 config | `0000:00:00.0/config` | `ffffffff`（26.7 µs） | **不可达** | 走驱动 `read_dbi`（含 ELBI 握手写） |
| sysfs 端点 config | `0000:01:00.0/config` | `ffffffff`（50.8 µs，返回 134） | **不可达** | 0005/0007 的 ATU 门控 |
| combo PHY | `0x15630000` | 67/67 与 CAL 表一致；`0x010=0x90`、`0x054=0x01`、`0x138=0xe0`、`0x13c=0x00` | **可读、配置未丢** | 26 common（0x00..0x64）+ 41 trsv（0xc0..0x160）全表核对 mismatch=0 |
| PHY PCS | `0x156f00e4` | `0x00000002` | **可读、同健康值** | DT resource 是 4 字节，偏移 0 |
| SYSREG block | `0x1005265c` | `0x00000004` | **可读、同健康值** | PHY refclk/ctrl 控制 |
| PMU PHY control | `0x105c071c` | `0x00000001` | **可读、同健康值** | PHY 电源控制位仍为 1 |
| CMU_FSYS1 gates | `0x156e0000` + 0x800/0x900/0xa04/0xa08/0xa0c | 全 `0xffffffff`；QCH +0xf00 = `0x00000001` | **可读、使能位全 1** | 只证明使能位为 1，不证明时钟在出波 |
| CMU_TOPC PLL CON0 | `0x10570000` + 0x100/0x110/0x120/0x130/0x140 | `0xa0850620 / 0xa0c80320 / 0xa0a70620 / 0xa0750321 / 0xa0210122`；bit29 全 1 → `lock=0x1f` | **可读、5 个 PLL 均报锁** | 读的是 CON0 bit29（lock）与配置值 |
| 驱动 sysfs 历史 | `.../157b0000.pcie/wifi_{dbi,cfg}_history` | 新增边沿：无；仍为 2536/2537 ns 记录 | **可读** | 只读缓存，不发起硬件事务 |
| 中断计数 | `/proc/interrupts` | IRQ47 合计 84242（80+84162）；IRQ58 合计 84241（80+84161） | **与故障后冻结值一致** | 约 1 小时无新增中断 |

### 1.2 ELBI 整页非零字（故障态现况，uptime 6100.36 s）

```
0x000 = 0x00000100   IRQ_PULSE（bit8；健康 0，含义未知）
0x004 = 0x00000018   IRQ_LEVEL（bit3,4；健康同）
0x008 = 0x00020038   IRQ_SPECIAL（bit3,4,5,17；bit2 LINK_DOWN 已被 handler W1C；健康 0x60000）
0x010 = 0x00000002   IRQ_EN_LEVEL（仅 bit1 MSI）
0x014 = 0x00000001   IRQ_EN_SPECIAL（驱动 init 写 0，现为 1，来源未定）
0x018 = 0x00000004   SW_WAKE（bit2；健康同）
0x01c = 0x00100101   PCIE_BUS_NUM（vendor 7420 头文件定义；非 core reset）
0x02c = 0x00000001   APP_LTSSM_ENABLE
0x038 = 0x00000001   L1_BUG_FIX_ENABLE
0x070 = 0x08000410   LTSSM_H（vendor dump 名；数值与健康 DBI 0x72c=0x08000410 相同）
0x074 = 0x03bacc11   ELBI_RDLH_LINKUP（低 5 位 = 0x11 = L0；高位随采样变化）
0x07c = 0x00000001   未定义（vendor 头文件/驱动均未引用）
0x084 = 0x00c00080   未定义（bit7/22/23；含义未定）
0x0f0 = 0x00000001   CORE_RESETN_DISABLE
0x0f4 = 0x00000001   APP_REQ_EXIT_L1_MODE
其余 0x000–0x13c 全为 0（含 0x020/0x024/0x040/0x04c/0x088/0x11c/0x120/0x130/0x134）。
```

与 J 轴 4903 s 时扫描逐字一致；`0x074` 高位不同（J 当时 `0x03444d11` / `0x03e9d311`，本次 `0x03bacc11`），低 5 位恒为 `0x11`，与 G/H 轴「高位在健康态也抖动」一致。

### 1.3 DBI 本次直读（`/dev/mem`，不触 ELBI 握手）

偏移：`0x000, 0x004, 0x008, 0x00c, 0x060, 0x070, 0x0f0, 0x100, 0x110, 0x200, 0x300, 0x400, 0x700, 0x704, 0x710, 0x714, 0x718, 0x728, 0x72c, 0x80c, 0x820, 0x828, 0x82c, 0x830, 0x8bc, 0x908`，每偏移 3 次。
- 结果：**78/78 全部 `0xffffffff`**（含 `PORT_LINK_DEBUG0 0x728`、`PORT_LINK_DEBUG1 0x72c`、`0x830` MSI status、`0x908` ATU_REGION_CTRL2）。
- 耗时：首读/冷读最高 8.7 µs（`0x000`），中位数约 2.3–2.6 µs；单次离群 `0x110` 第 3 次 36.5 µs；随后同偏移复读回到 2.3 µs。
- 结论：没有「总线挂起等待」特征；2 µs 级返回全 1 是默认从机/桥接层响应，且值为整字全 1（健康值逐偏移不同，属异常默认值而非真实寄存器内容）。

### 1.4 不可读的 DWC core 状态：为什么 `0x728` 读不到旁路

- DWC core 寄存器空间在 7420 的 DT 里只映射为 `reg[0] "dbi" = 0x157b0000`；`PORT_LINK_DEBUG0=0x728`、`PORT_LINK_DEBUG1=0x72c`、`MSI status=0x830`、ATU 区 `0x900+` 都在这个窗口内。
- `0x1c000000` 是 ATU 下游的 PCI config 窗口（`ranges` 0x00000800），只到端点 config，不是 core 寄存器窗口。
- ELBI（`0x15660000`）与 DBI 是两个独立窗口；vendor 7420 头文件与 mainline driver 的 ELBI 寄存器表里没有 `0x728`/`0x72c`/`0x830` 的别名。`/sys/kernel/debug/pci` 不存在（`CONFIG_PCIE_DW_DEBUGFS` 未开，H 轴已记录；本次 `ls /sys/kernel/debug` 也没有 `pci*`）。
- ELBI 侧带能给的只有：wrapper 中断状态（`0x000/0x004/0x008/0x00c/0x010/0x014`）、link/LTSSM 镜像（`0x074` 低 5 位，`0x070` 的未文档位）、电源状态（`0x088`）和几个控制/未知寄存器（`0x018/0x01c/0x07c/0x084/0x0f0/0x0f4` 等）。**没有 PHY PLL ready/lock、DBI 错误状态或 DWC core 内部寄存器位**（G 轴已核实 vendor ELBI 列表无此类字段）。
- 因此当前故障态 **core 内部 LTSSM 寄存器本身取不到**；能读的只有 ELBI 的 `0x074` 低 5 位（LTSSM 快照）和 `0x070`（LTSSM_H 无文档位）、`0x07c/0x084`（未知）。下一版内核必须在 linkdown 瞬间 DBI 还活着时读取 `0x728` 等（§4），否则只能依赖 ELBI。

### 1.5 vendor 窗口定义对照（避免再误命名）

vendor 源文件 `/home/duanjb666/lineage-build/los/kernel/samsung/universal7420/drivers/pci/host/pci-exynos.h:85-127`：

| 偏移 | vendor 名 | mainline 名/现状 |
|---|---|---|
| 0x000 | PCIE_IRQ_PULSE | 同名 |
| 0x004 | PCIE_IRQ_LEVEL | 同名 |
| 0x008 | PCIE_IRQ_SPECIAL | 同名 |
| 0x00c/0x010/0x014 | IRQ_EN_PULSE/LEVEL/SPECIAL | 同名 |
| 0x018 | PCIE_SW_WAKE | 同名（仅定义 BUS_EN bit1） |
| **0x01c** | **PCIE_BUS_NUM** | **未定义；不应套用 Exynos5433 的 PCIE_CORE_RESET** |
| 0x020 | PCIE_RADM_MSG_LTR | 未定义；本次读 0 |
| 0x024 | PCIE_APP_LTR_LATENCY | 未定义；本次读 0 |
| 0x028 | PCIE_APP_INIT_RESET | 未定义；本次读 0 |
| 0x02c | PCIE_APP_LTSSM_ENABLE | 同名 |
| 0x038 | PCIE_L1_BUG_FIX_ENABLE | 同名 |
| 0x040 | PCIE_APP_REQ_EXIT_L1 | 同名 |
| 0x04c | PCIE_APPS_PM_XMT_TURNOFF | 未定义；本次读 0 |
| 0x070 | （无宏；dump 打印名 **LTSSM_H**） | 未定义；本次 `0x08000410` |
| 0x074 | PCIE_ELBI_RDLH_LINKUP | 同名（低 5 位 LTSSM） |
| 0x088 | PCIE_PM_DSTATE | EXYNOS7420_WIFI_DSTATE |
| 0x0f0 | PCIE_CORE_RESETN_DISABLE | 同名 |
| 0x0f4 | PCIE_APP_REQ_EXIT_L1_MODE | 同名 |
| 0x11c/0x120 | ELBI_SLV_AWMISC/ARMISC | 同名 |
| **0x07c / 0x084** | **vendor 头文件未定义、驱动未引用** | 未定义；本次 `0x1` / `0x00c00080` |

补充：
- vendor `exynos_pcie_dump_link_down_status()` 只额外读 ELBI 0x70 并打印为 `LTSSM_H`（`/home/duanjb666/g9209-mainline-port/基带-modem/evidence/ref-TeamNexus-pci-exynos.c:2014-2025`）；`exynos_pcie_register_dump()` 循环读 ELBI 0x0–0x130 全部字（`:82-99`），说明这些偏移读起来是安全的，但没有为 0x7c/0x84 命名。
- vendor 7420 的 core reset 语义没有通过 `0x01c` 提供；主恢复是 `exynos_pcie_reset()`（vendor `:251-416`）的 pinctrl+PERST+PHY+setup_rc+LTSSM 全流程。任何把 `0x01c` 当 core reset 写入的方案会在 7420 上写坏 `PCIE_BUS_NUM`，应从设计里删除。

---

## 2. H-A / H-G 判别

### 2.1 现有证据的时间分辨率

| 时刻（monotonic s） | 事件 | 出处 |
|---|---|---|
| 2536.0038 | 最后一次 MSI status 成功读（`0x830=4`） | `wifi_dbi_history` msi 行 |
| 2536.0977 | 最后一次根口/ATU 成功读（endpoint `43e914e4`，ATU ctrl2 `80000000`） | `wifi_cfg_history` / `wifi_dbi_history` |
| **2536.793447** | link-down：special=`0x14`（bit2+bit4）、level=0、link=`0xc4a4a02`（LTSSM 0x02 Polling.Active）、dstate=0、ltssm_en=1 | `dmesg.txt:11344`；J §1.1 |
| **2537.259921** | 首次 DBI 全 1（ATU ctrl2，2083 ns） | J §1.1 |
| ≈2537–2538 | LTSSM 自回 L0（哨兵样本 `lnk` 低 5 位 0x11、ep=ffffffff） | `samples2.log:3407` |

- 盲区：`t_last_good ≤ t_dbi_dead ≤ t_first_bad`，窗口 0.70 s（2536.0977→2536.7934 之前）与 0.47 s（link event→首次全 1）。在 link event 当刻并没有 DBI 读，尚难判断「link-down 时 DBI 是否还活着」。
- **已成立**：LTSSM 已回到 L0 后 DBI 仍全 1，且 ELBI/PHY/门控/PMU 正常 → 「DBI 可读性仅由当前 LTSSM 状态决定」被证伪。H-A（link-down 使 DBI 进入需复位的状态）与 H-G（共同原因同时/先后打掉两者，且 DBI 状态卡死）都与此相容。
- 目前没有正面共因证据：PHY 67 字配置未变、TOPC 5 个 PLL lock 现在全 1、gates 全 1、DSTATE=0。但这些读值证明「配置/使能/当前锁位」，不覆盖**瞬态**、不覆盖 TOP1 mux/gate 的实际出波、也不覆盖 DBI slave 内部状态机。

### 2.2 控制器内部的 H-G 候选（从 P 轴视角）

1. **DBI 专属时钟分支**：`aclk_pcie_wifi1_dbi_aclk` 来自 `usermux_aclk_fsys1_200`（vendor `clk-exynos7420.c:2749-2750`），门控位为 `ENABLE_ACLK_FSYS1` bit10。`0x800=0xffffffff` 只说明 bit10=1。若 bit10 被误清/时钟门控瞬态，DBI slave 失去时钟；ELBI 可能走另一分支所以仍可读。2 µs 级全 1 更像是「从口默认响应」而不是总线完全挂死，但可以用实验（清 bit10）比较签名。
2. **TOPC PLL/TOP1 mux 瞬态**：F 轴已证明 UFS 同域三支在故障后长期工作，反驳持续性上游失效；但毫秒/秒级瞬态且已恢复的可能仍未被采样覆盖。LOCK 位现在 =0x1f，不覆盖过去。`dw_pcie` core 的 ACLK/SLV clock 分支与 UFS 共享 200M 上游，若上游瞬断，UFS 也会受影响；若只有 CMU_FSYS1 内某个门控输出瞬态，UFS 旁证覆盖不到。
3. **PHY 电气/PLL 瞬态**：由 N 轴主攻。PHY 的 67 字 CAL 配置全在，但校准寄存器不是 lock/loss 状态；vendor 头文件里 `PCIE_PHY_PLL_LOCKED` 属于 5433 的 Purple 寄存器分支，7420 未使用，不可拿来读 7420。
4. **电源瞬态**：PMU 控制位 `0x105c071c=1` 只表示 PHY 电源使能位，不表示电压无跌落；没有 PMIC 遥测。
5. **硬伤/控制器内部 DBI slave 状态**：若与 linkdown 无因果，它必须是同一时刻的独立事件（概率极低），或上游共享事件同时触发二者。H-G 的“共同原因”实际只能在上面的时钟/电源/PHY 瞬态里找，现有现场读值没有一项显示异常。

### 2.3 判别矩阵（对下一轮实验）

| 观察 | 支持 | 削弱/反驳 |
|---|---|---|
| 强制 ELBI `0x02c` 1→0→1 制造 link-down 后 DBI 变全 1，随后按复位阶梯可恢复 | **H-A（link-down 本身足够）** | H-G 作为必然解释被削弱（无需共因即可复现） |
| 强制 `0x02c` link-down 后 DBI 始终健康（多次重复，含 200 ms 长断链） | H-A 的「任何 link-down 都杀 DBI」被削弱 | 支持 H-G 或特定模态（硬件端发起的 link drop 才触发） |
| linkdown IRQ 当刻读 DBI：先健康、之后（+100 ms）全 1 | H-A | DBI 先死的 H-G 被排除 |
| 高时间分辨率显示 `t_dbi_bad < t_ltssm_leave_L0` | 支持 H-G（DBI 先行/同时） | 削弱 H-A 因果方向 |
| 清 `ENABLE_ACLK_FSYS1` bit10 后 DBI 同样变全 1 | 给出 H-G 的具体机制候选 | 说明「全 1」签名并非 link-down 独有 |
| 只有 PERST 脉冲能让 linkdown 后 DBI 卡死；纯 `0x02c` 不行 | H-A 需限定为端点/PHY 侧引发的链路掉线 | 纯 LTSSM 关断路径不触发 |
| 任一复位阶梯里 DBI 恢复 | 定位最小复位集合 | 若只有整机重启恢复，说明 7420 没有可用的软件 core reset 路径 |

### 2.4 12-13 vs 12-14 差异复核

| 项目 | 12-13（#17） | 12-14（#19） | 判断 |
|---|---|---|---|
| 首次固件超时 | 6544.032 s（命令发出≈6542.03） | 2543.985 s（link-down 2536.793 后 ~7.2 s） | 12-13 是「首次可见症状」，不是已知的先后顺序 |
| 首次根 ID 全 1 | 6586.200 s（一次 config 读） | 2550.904 s（timeout 快照读 root ID）；更早 2537.260 由 ATU 通路读到全 1 | 12-13 的 42 s 只是下一次 config 读的时刻 |
| 最后成功 DBI 读 | 6539.486 s（`0x830=4`） | 2536.0977 s（endpoint/ATU） | 12-13 的 DBI 失效区间可收紧为 **(6539.486, 6542.03] s**（MSI 停止→首个超时命令发出前） |
| ELBI special | `0x2003c`（bit2,3,4,5,17） | event 当刻 `0x14`（bit2,4）→ handler 清 bit2 后 `0x20038` | **同一签名**：加回 bit2 即 0x2003c |
| pulse / en_special / level / link低5位 / dstate | `0x100` / `1` / `0x18` / `0x11` / 0 | `0x100` / `1` / `0x18` / `0x11` / 0 | 完全一致 |
| linkdown 日志 | 无（`IRQ_EN_LEVEL=2`，bit4 未开；#17 没有 0002/0009 的 link monitor） | 有（`Wi-Fi link event` + `PCIe link down event`） | 差异来自观测软件，不是硬件模式 |
| USB gadget 断开 | 历史记录未报（Q 轴复核） | 0.71 s 后 host `usb 3-1 disconnect` | 唯一可能的新差异，交 Q 轴 |

结论：两次事件可视为**同一种硬件失效模式**；12-13 的「timeout 先于根口全 1」不支持「DBI 先死」也不支持「link 先掉后 DBI 死」，只支持「在 6539.486 之后、6542.03 之前的同一窗口内，linkdown 与 DBI 失效都发生了」。12-14 是唯一有 ns 级边沿时间的一次。

---

## 3. 验证 H-A 的实验设计（仅在健康测试 boot 上执行）

**总原则**：当前保留故障态的机器只做只读；所有写实验换一台可随时重启/断电的测试 boot（同一 #19 基线或下一版 #20 测试内核）。每个实验只改一个变量，做完立刻按 §3.7 恢复。**预期 link-down 可能顺带让 USB gadget 断开（Q 轴线索），因此实验控制/记录必须放在手机本机（内核 work 或落盘脚本）并准备 UART 串口控制台/电源重启通道；不要只依赖 USB 网 SSH。**

本节在阶段三 J §5.2 的 A/B/C 复位阶梯基础上细化：A 对应 E-A，B 对应 E-B，C 对应 E-C；新增 vendor 独有的 pinctrl `pcie_reset` 脉冲（R3）与 DBI 时钟门控 H-G 探针（E-D）。

### 3.0 测试 harness（建议 = #20t 测试内核）

在 #20 捕获扩展（§4）基础上，仅在 `CONFIG_PCIE_EXYNOS7420_TEST` 下导出 debugfs 目录（例如 `/sys/kernel/debug/pcie_wifi/`，默认无副作用）：

- `baseline`（只读）：一次完整 ELBI/PHY/DBI/TOPC 快照。
- `ltssm_pulse_ms`（写整数 ms）：安全地写 ELBI `0x02c=0` → 延时 → `1`，前后自动抓 §4 快照。
- `perst_pulse_ms`：用驱动持有的 `perst_gpio` 断言（`gpiod_set_value_cansleep(perst, 1)`，物理拉低）→ 延时 → 释放（0），抓前后快照。
- `phy_reset` / `reinit`：调 `exynos7420_pcie_phy_config()`（PCS/PMA 复位 + 67 字 + CMN_RST）或 vendor 等价全流程，前后快照。
- `pinctrl_pulse`：切换 ch1 的 `pcie_reset` pinctrl 状态（**需先在测试 DTB 为 pcie1 添加 `pinctrl-names = "default","pcie_reset"` 与 gpg2-2 的 `pcie1_reset` 状态**，并放开 `ep->ch_num == 0` 限制）。
- `probe_dbi`：立刻记录 DBI 0x000/0x728/0x72c/0x908 及耗时。
- `restore`：把本次实验改动过的 ELBI 位写回原值（硬件复位前先记录原值）。

不装测试内核时的最小替代：用户态 `/dev/mem` `O_RDWR` 直接写 ELBI `0x02c`（仅 E-A 可做），同时用用户态 1 kHz 探针读 `/dev/mem` 的 DBI `0x000` + ELBI `0x074`；PERST/PHY/pinctrl 级别仍需要测试内核或驱动 debugfs。

### 3.1 E0 · 健康基线（纯只读，先做）

**目的**：采集 `0x01c/0x07c/0x084/0x070/0x074` 以及 DBI `0x728/0x72c/0x830/0x900–0x920` 的健康值，回答「未知偏移在健康与故障是否不同」。
**步骤**：
1. 正常启动 #19（或 #20t），确认 `uname -v`、`/proc/uptime`、Wi-Fi 已连接（`iw dev wlp1s0 link` 有 BSSID，或 ping 网关）。
2. 记录健康 DBI：`0x000=a574144d`、端点 `0x000=43e914e4`、`0x72c=08000410`、`0x830=0`（空闲时）、`0x908=80000000`；记录 `0x728` 的值（LTSSM 低 6 位应为 0x11）。
3. 记录健康 ELBI 整页（含 `0x01c/0x070/0x07c/0x084` 和所有非零字），并与本文 §1.2 的故障值 diff。
4. 记录健康 PHY 67 字、PHY_PCS、block、PMU、gates、TOPC CON0；读 `/proc/interrupts` 做基线。
**判据**：若 `0x084` 健康值与故障值相同（`0x00c00080`）且 `0x07c` 也相同（`1`），它们不是故障特征位，只是静态配置/调试读值；若不同，立即标为候选状态位，并在 E-A/E-T 里重点抓。**耗时** <1 min。

### 3.2 E-A · 纯软件 link-down（最高优先，最小侵入）

**变量**：ELBI `0x02c APP_LTSSM_ENABLE` 1→0→1（driver 的 `stop_link`/`start_link` 正是写这一位；vendor 的 `exynos_pcie_reset` 失败重试里也用 `LTSSM_DISABLE=0`）。
**步骤**：
1. 确认基线（§3.1）正常；停止重载流量（保持 Wi-Fi 接口关联但空闲即可；不要 unbind 驱动，避免引入第二变量）。
2. 起本机记录器：内核/hrtimer 1 kHz（或用户态绑核循环）同时读 ELBI `0x074/0x008/0x07c/0x084`、DBI `0x000`（直读 `/dev/mem` 即可，不经驱动握手）；环形缓冲记录 `ktime_get_ns` 时间戳。记录器必须写到手机持久存储。
3. 通过 debugfs 触发 `0x02c=0`，保持 20 ms（第一轮），随后写 1；轮询 ELBI `0x074 & 0x1f` 确认离开 L0（预期 0x00/0x02/0x04 等），记录 `t_leave`。
4. 等 link 回 L0（`0x074 & 0x1f == 0x11` 或 0x0d..0x15；记录 `t_back_L0`），再在 +1 ms/+10 ms/+100 ms/+1 s 读 DBI `0x000`、`0x008`、`0x908`、`0x830`；做一次完整快照（`baseline`）。
5. 判读：
   - 若 DBI 出现全 1 → 记录 `t_dbi_bad` 相对 `t_leave`、`t_back_L0` 的顺序；停在这里，不再重复破坏，直接进入 §3.7 复位阶梯找最小恢复集合。
   - 若 DBI 始终健康 → 在不同 boot 上重复 3 次；再试一次长关断 200 ms。全部健康 → 「纯 LTSSM 关断」不足以挂 DBI，H-A 需限定模态，转 E-B/E-C/E-T。
6. 恢复：若已返回 L0 且 DBI 健康，运行一次 `baseline` 和 ping/iw 确认；有异常则重启。
**风险**：link-down 期间 brcmfmac 会有 msgbuf 超时（预期，不影响实验结论）；若驱动其它路径在当前链路状态读 DBI，可能出现短时全 1（2 µs 返回，无挂死迹象）；极端情况下 DBI 读挂住 CPU → 需要看门狗/串口重启。
**可逆性**：ELBI 0x02c 写回 1 即恢复链路使能；最坏重启。**耗时** 每轮 <5 s，整组 <2 min。

### 3.3 E-B · PERST# 脉冲（端点复位引发的 link-down）

**变量**：`perst_gpio` 断言 20 ms（mainline 逻辑值 1 = 物理拉低；见 `remove()`/DT `GPIO_ACTIVE_LOW`），释放后等 link。
**步骤**：确认基线 → 起同一记录器 → `perst_pulse_ms=20` → 等 100 ms 观察、等 link 回 L0（或 DSTATE）→ 读 DBI/ELBI/PHY 快照。
**说明/风险**：PERST 会复位 BCM4358 端点，端点固件/驱动状态丢失；DBI 若恢复，WiFi 仍需 `brcmfmac` reset/unbind-bind 或重启才能重新工作——实验只看控制器 DBI 是否被 link-down 挂死。**不要**把「WiFi 不可用」误判为控制器恢复失败；判据仍是 DBI root ID/`0x908` 是否非全 1。
**可逆性**：重启恢复完整 WiFi；控制器侧 link 可重训。**耗时** <10 s。

### 3.4 E-B2（可选）· 端点侧主动掉链（WL_EN / 固件复位）

**变量**：`wl_en_gpio` 关断/开启，或 `echo 1 >` brcmfmac debugfs reset（仅当该树有 reset 节点）触发端点固件复位，使 endpoint 从链路消失 → 主机 LTSSM 退回 Detect/Polling。
**目的**：覆盖「自然故障可能由端点/固件触发」这一模态（M 轴范围）。**风险**：端点重新上电需重新下固件/枚举，操作更重；仅在 E-A/E-B 全部健康时做。**可逆性**：重启。

### 3.5 E-C · vendor 等价完整重初始化 / 最小复位阶梯

按侵入度递增，在**已经处于 DBI 全 1 的测试态**（由 E-A/E-B 制造，或自然故障）执行；每步后都读 DBI `0x000/0x908` + ELBI `0x074`，一旦恢复就停止并记录「最小恢复步」。

| 步 | 动作 | 关键点 / 风险 | 若此步恢复 DBI 的结论 |
|---|---|---|---|
| R0 | 等待 5 s，保持寄存器原值 | 观察是否自发恢复 | 说明是瞬态而非锁死（与现场不符） |
| R1 | 再写 ELBI `0x02c` 0→1，等 link L0 | 与 E-A 同；低风险 | link 重训即可恢复 DBI（最小） |
| R2 | ELBI `0x130/0x134` 做 PCS/PMA 复位脉冲 + 重写 PHY 67 字 + PCS=0x2 + block CMN_RST（`exynos7420_pcie_phy_config`） | 不动 PERST/时钟；PHY 配置与当前相同 | PHY 复位可清 DBI 卡死 |
| R3 | pinctrl `pcie_reset` 状态 20 µs → default（gpg2-2 脉冲） | mainline ch1 目前未实现（§0.5）；测试 DTB 需加状态；与 vendor 复位第一步一致 | link-reset 引脚复位 DBI/core |
| R4 | PERST 断言 20 ms → 释放，等 20 ms；再读 DBI（先不 setup_rc） | 复位端点；需重载端点固件 | PERST/端点复位可清 DBI 卡死（若 R4 后仍全 1，则 vendor 的 dw_pcie_setup_rc 也会落到死窗口） |
| R5 | 在 R3/R4 之后执行 `dw_pcie_setup_rc()` → `0x02c=1` → wait link → `post_init` → ATU/MSI 重编程 → brcmfmac reset | vendor `exynos_pcie_reset()` 全流程等价；`setup_rc` 全是 DBI 写，DBI 仍全 1 时先做 R4 再判 | 完整重初始化成功；同时得到最小集合 |
| R6 | 解除驱动重绑 / 整机 reboot | 最后手段；只证明整机复位可恢复 | 7420 无可用软件 core reset |

**关于 `0x0f0 CORE_RESETN_DISABLE` 与 `0x028 APP_INIT_RESET`**：vendor 7420 只初始化写 `0x0f0=1`，从未写 `0x028`；写 `0x0f0=0` 是否等同于 core reset 没有文档。可以把它们作为 R2.5 的探索项（写前保存值、写后复读、异常就复位），但放在 R1–R5 之后，不要混进首版恢复流程。**勿写 `0x01c`**。

**E-C 判据**：记录每步之后的 `{t, ELBI 0x074, DBI 0x000, 0x908, 0x728, 0x72c, 0x830, PHY 字, lock}`；恢复定义是 DBI 直读与 sysfs 读均非全 1（root `a574144d`、端点 `43e914e4`），且 link L0；**不以 `link_up` 单独判成功**。**风险**：pinctrl/PERST/PHY 重写都属于硬件复位量级；仅测试 boot，准备串口/断电。**耗时** 每步 <2 s，整组 <5 min 含重启。

### 3.6 E-T · 下一次自然故障的高时间分辨率排序（可与 E-A 并行）

- 在健康测试 boot 上常驻运行 J-E3 的只读高频探针（ELBI `0x074` + DBI `0x000`，≥1 kHz，环形缓冲），等自然 link-down；触发后保存 `t_lnk_leave / t_dbi_bad / t_lnk_l0` 的前后 5 s 数据。
- 在 #20t 上同时启用 §4 的 linkdown 立即 DBI 读与延迟采样，交叉验证。
- 判据同 §2.3：`t_dbi_bad` 在 `t_lnk_leave` 之后 → H-A；早于 → H-G；同一采样 → 需要 #20 的 IRQ 当刻读或 E-A 介入实验。
- **复现率说明**：历史 8 次故障 uptime 跨度 30 s–19 h（E 轴），纯等待实验可能耗时数小时到数天；E-A 是主动复现，优先。

### 3.7 E-D · H-G 具体机制探针（可选，高风阻，最后做）

1. **DBI 时钟门控测试**：在测试 boot 正常 L0 下，记录基线；清 `ENABLE_ACLK_FSYS1 (0x156e0800) bit10`，立即（同一次操作）读 ELBI `0x074` 与 DBI `0x000`，随后立刻把 bit10 置回 1。观察：
   - DBI 读是否变全 1（立即返回）且 ELBI 仍可读 → 与现场签名一致，证明「DBI 专属时钟分支异常」能独立制造该现象。
   - DBI 读是否挂住/CPU 卡死 → 说明时钟停止更可能表现为挂死，反推现场全 1 不是简单时钟停止。
   - **风险**：门控下有在途 AXI 事务会造成总线异常/挂死；需硬件看门狗 + 串口，单独一次，不与其他实验同轮。务必在退出前写回 bit10=1（或重启恢复）。
2. **`0x0f0` 写 0/1**：健康态保存当前值 1，写 0 后读 `0x074`/DBI，再写回 1；观察是否触发 core 复位或 DBI 失效。语义未知，仅在 E-A/B/C 完成后尝试。
3. **CMU_FSYS1 其它门控/TOP1 mux**：当前证据不要求逐一测试；如 E-T 显示 DBI 先死再考虑。不要动 UFS 共用的 gate 位（见 D/F 轴）。

**失败/中断约定**：任何一步出现 ssh 断开、USB gadget 断开、系统无响应 >10 s → 判为测试态不可控，主机侧停止实验并走电源重启；记录最后一条已落盘时间戳。

### 3.8 总体风险与回滚（写入任一实验前的检查单）

- [ ] 当前故障态手机未触碰；实验在另一测试 boot 或测试内核 #20t 上。
- [ ] 已备份可启动内核/DTB（已知能起 #19）与 dtbo；知道如何从串口或电源键重启。
- [ ] 实验脚本/记录在手机本机内存或持久分区同步落盘，非仅依赖 USB SSH（Q 轴的 USB 断开风险）。
- [ ] 已记录每步会修改的 ELBI/PHY 原值；R 阶梯每步后都有 DBI 判定，失败即停。
- [ ] 勿写 `0x01c`；勿动 CMU_FSYS1 gate 其它位（除 E-D 的 bit10 专项）；勿 unbind 主驱动（除 R6）。
- [ ] 实验后回滚：`0x02c=1`、恢复 `0x0f0=1`、`PERST` 释放、pinctrl default、CMU bit10=1；必要时整机重启；确认 `0x000=a574144d`、`0x908=80000000`、`0x074` 低 5 位 0x11、ping 通。

---

## 4. #20 内核「link-down 捕获扩展」清单

### 4.1 #19 现状缺口（引用 #19 树行号）

- `exynos7420_wifi_link_event()`（`drivers/pci/controller/dwc/pci-exynos7420.c:906-936`）仅打印 level/special/enable/link/dstate/ltssm_en + gates；没有任何 PHY/TOPC/PHY PCS/ELBI 稀有偏移/DBI 读数。
- `exynos7420_wifi_snapshot()`（`:505-598`）只在 `first_bad_id`（`:603`）和 `wifi_timeout`（`:1404`）被调用，**不在 linkdown 事件路径**；因此现场的物理边沿（2536.793）没有对应快照，只有 2537.26 之后间接边沿。
- `exynos7420_pcie_irq_handler()` 在 `:963` 立刻 W1C `IRQ_SPECIAL`，把 bit2 清掉；后续 `wifi_timeout` 快照看不到 LINK_DOWN → 假连接（L 轴 P0 修复）。
- 没有延迟采样/环缓冲：link 回 L0 的时刻、DBI 是在 linkdown 当刻还是之后变全 1，当前都没有数据。
- `#19` 快照里的 DBI 侧完全空白（只读 ELBI/PHY/TOPC）。

### 4.2 P0（下一版 #20 必需）

1. **latch LINK_DOWN + 时间戳**：在 `wifi_link_event` 中记录 `link_irq_ns`、`link_event_seen`（bit），清 EN bit4 前先保存 original `special`（含 bit2）；**W1C bit2 由 timeout/恢复 worker 完成，不在 link_event 里清**（与 L 轴 P0 一致）。记录 `level`、`enable`、`w1c` 前值。
2. **立即 DBI 探针**（在 link_event/IRQ 里，复用 `dbi_lock` 的短读或直接 `readl(ep->pci.dbi_base + off)`；每个偏移一次，记录前/后 `ktime_get_ns`）：
   - 必读：`0x000`（VID/DID，healthy `a574144d`）、`0x008`（class/rev）、`0x728`（PORT_LINK_DEBUG0/LTSSM）、`0x72c`（PORT_LINK_DEBUG1）、`0x830`（MSI status）、`0x908`（ATU_REGION_CTRL2，healthy `80000000`）、`0x78`（Device Status，vendor dump 关心）、`0x80`（Link Status）、`0x104/0x110/0x130`（根口 AER 相关，vendor `register_dump` 同款）。
   - 记录每个值是否 `U32_MAX`、`dbi_ok` 布尔、耗时；读耗时 >1 ms 就停止该组后续读并在日志标记 `dbi_slow`（避免故障态长时间占用 IRQ）。
   - 若 DBI 在 link_event 当刻仍健康、之后变坏 → linkdown 先于 DBI；若当刻已全 1 → DBI 先死或与 linkdown 同刻（配合高频探针）。
3. **完整 ELBI 快照**：`0x000..0x13c` 全部（至少把 `0x018/0x01c/0x020/0x024/0x028/0x02c/0x038/0x040/0x04c/0x070/0x074/0x07c/0x084/0x088/0x0f0/0x0f4/0x11c/0x120/0x130/0x134` 逐项打印或存入缓冲）；另存 `0x040/0x0f4` 握手态。
4. **完整 PHY/时钟快照**：PHY 全部 67 字（26 common + 41 trsv）或至少比较表 diff、`PHY_PCS 0x156f00e4`、`block 0x1005265c`、`PMU 0x105c071c`、QCH `0x156e0f00`、gates 5 字、TOPC 5 个 CON0 原值 + lock 位合成。最好输出 PHY 与 CAL 表的 mismatch 列表（健康时应为 0）。
5. **延迟采样（workqueue，非 IRQ 上下文）**：在 linkdown 后 `+1 ms, +10 ms, +100 ms, +500 ms, +1 s, +2 s` 各读一次 `{DBI 0x000 直读, ELBI 0x074, ELBI 0x008, ELBI 0x088}`；另以 1 ms 轮询捕捉 `0x074` 回 0x11 的时间（≤2 s）。采样结果进同一 ring buffer，避免每步 `dev_warn` 刷屏；只打印一行汇总（含 `t_irq`, `dbi_first_bad`, `link_back_L0`, `dbi_recovered`）。
6. **一次性防抖**：`atomic/tgl_ok` 保证每次 linkdown 只抓一轮；恢复或成功重新 probe 后清。保留 #19 的 `wifi_loss_seen` 行为不变。
7. **统一调用**：把原 `exynos7420_wifi_snapshot()` 与新 link snapshot 合并为 helper，`wifi_timeout`/`first_bad_id` 也走同一 helper，确保任何检测路径都能拿到完整状态。
8. **sysfs/环缓冲导出**：新增 `wifi_link_history`（或扩展 `wifi_dbi_history` 格式）供下一轮只读获取；内容含原始 ELBI/PHY/DBI 数值与 ns 时间戳。

### 4.3 P1（推荐，成本低）

- **根口 AER**：`0x104/0x110/0x130/0x138` 在 DBI 活着时由 link_event/延迟 work 读；端点 AER（总线 1）在延迟 work 里经 `pci_bus_read_config_dword` 读（前提：DBI/ATU 仍活）；记录 `Uncorrectable Error Status` 等。
- **PCI config 状态**：`0x78 Device Status`（Correctable/Non-Fatal/Fatal Detected、Aux Power、Transactions Pending、Slot Clock Config）、`0x80 Link Status`（Negotiated Width/Speed、Link Training、Slot Clock、DLLLA）——健康/故障对比，以及 link event 当刻值。
- **ELBI 0x07c/0x084/0x070**：逐事件全量记录，等下一轮健康基线对齐后命名；先保留原始字。
- **PHY PLL/锁相**：7420 的 PHY 状态位文档缺失；至少记录 `PHY 0x010/0x014/0x054/0x138/0x13c` 并保留完整 67 字，供与 N/G 轴 CAL 表比对。
- **事件前最后的 DBI 成功时间**：在 `dbi_history` 增加 `last_good_ns`，与 `link_irq_ns` 配对输出（现在 `id` 的 before 只在 1666.84 s，不代表最后一次成功）。
- **记录 `0x074` 高位的原始值**：虽然不可解释，用于跨故障对比抖动模式。

### 4.4 采集代码草图（仅方案，未改源码）

```c
struct exynos7420_link_probe {
    u64 irq_ns, real_ns;
    u32 elbi[0x140 / 4];          /* 0x000..0x13c */
    u32 phy[67];                  /* 26 cmn + 41 trsv */
    u32 phy_pcs, block, pmu, qch, gates[5], topc_con0[5], topc_lock;
    u32 dbi[12];                  /* 0x000,008,078,080,104,110,130,728,72c,830,908 ... */
    u64 dbi_ns[12];
    bool dbi_ones[12];
    u64 followup_ns[6];
    u32 followup_elbi_link[6], followup_dbi_id[6];
};

static void exynos7420_wifi_link_probe_irq(struct exynos7420_pcie *ep, u32 special)
{
    /* 1) latch special bit2 + irq_ns；不清 bit2 */
    /* 2) 读 ELBI 全页、PHY 67 字、PHY_PCS/block/pmu/qch/gates/topc */
    /* 3) 逐个偏移直读 ep->pci.dbi_base + off，记前/后 ktime 与 U32_MAX 标志 */
    /* 4) 速记 dbi_id_ok 后只打印一行汇总；调度 delayed work */
    schedule_delayed_work(&ep->link_probe_work, msecs_to_jiffies(1));
}

static void exynos7420_wifi_link_probe_work(struct work_struct *w)
{
    /* 按 1ms,10ms,100ms,500ms,1s,2s 顺序读取：
     *   raw DBI 0x000（不握手，耗时上限保护）
     *   ELBI 0x074 & 0x1f、0x008、0x088
     * 若 link 回 L0 且尚未做过完整快照，立即做一次完整快照。
     */
}
```

### 4.5 采集判据（下一自然故障或 E-A 验证）

- `dbi_at_link_irq == a574144d` 且后续变全 1 → **linkdown 当刻 DBI 仍活，DBI 失效在 linkdown 之后** → 支持 H-A。
- `dbi_at_link_irq == ffffffff` 且高频探针显示 `t_dbi_bad < t_lnk_leave` → **DBI 先失效** → 支持 H-G。
- `dbi_at_link_irq == ffffffff` 而高频探针同一采样内 `t_dbi_bad ≈ t_lnk_leave` → 需要 #20 延迟 work 的微秒级边沿或 E-A 介入。
- 若 `0x01c/0x07c/0x084` 在事件前后发生翻转，标为候选状态位，下一轮命名；若不变，记录为静态配置。
- 若 link event 后 link 回 L0 之前 DBI 已恢复 → 与现场不同，说明自然故障与受控 linkdown 机制有差异。

---

## 5. 证据表

| 编号 | 事实 | 证实 / 证伪 / 未定 | 出处 |
|---|---|---|---|
| E1 | 故障态 DBI 26 偏移 78 次全 `0xffffffff`，2.2–2.6 µs；config 窗口/sysfs 全 1；ELBI 整页可读且稳定；PHY 67 字与 CAL 表全等（mismatch=0）；TOPC PLL lock=0x1f；gates 全 1 | **证实**（可观测面与 DBI 失效范围） | 本次只读探测 `/tmp/p_fault_probe.py` `/tmp/p_phy_probe.py` 输出，uptime 6100–6264 s；§1.1–1.3 |
| E2 | vendor 7420 头文件：`PCIE_BUS_NUM=0x01c`；未定义 0x07c/0x084；0x070 仅 dump 名 `LTSSM_H`；0x0f0=CORE_RESETN_DISABLE，0x028=APP_INIT_RESET（7420 driver 未使用） | **证实**（纠正 0x01c core-reset 类比）；0x7c/84 语义未定 | `/home/duanjb666/lineage-build/los/kernel/samsung/universal7420/drivers/pci/host/pci-exynos.h:85-127`；vendor `pci-exynos.c:2014-2025` |
| E3 | DWC core 状态寄存器（0x728/0x72c/0x830）只在 DBI/config 路径；ELBI 无别名；debugfs pci 不存在 → 当前读不到 core LTSSM 寄存器 | **证实**（当前没有旁路） | `pcie-designware.h:128-133`、`:849-860`；本树 DTS pcie1 `reg` 映射（`exynos7420-zeroflte.dts:1525-1537`）；本次 `/sys/kernel/debug` 列表无 pci* |
| E4 | vendor 7420 `exynos_pcie_reset()` 顺序包含 `pinctrl "pcie_reset"` 脉冲（gpg2-2 / `pcie1_link_reset`）→ PERST→PHY 配置→setup_rc→LTSSM→轮询→重试；mainline ch1 的 `host_init` 仅在 `ch_num==0` 做该 pinctrl 脉冲，DT pcie1 也没有 `pcie_reset` 状态 | **证实**（恢复路径缺口） | vendor `ref-TeamNexus-pci-exynos.c:251-416`；vendor DTS pinctrl `exynos7420-pinctrl.dtsi:832-838`；mainline `pci-exynos7420.c:1009-1016`；mainline DTS `:1551` |
| E5 | DBI 有专属门控 `aclk_pcie_wifi1_dbi_aclk` = CMU_FSYS1 `ENABLE_ACLK_FSYS1 bit10`；故障态 bit10=1；H-G 的时钟分支候选 | **未定**（机制候选，无实际时钟频率观测） | vendor `clk-exynos7420.c:2749-2750`；vendor `pci-exynos7420.c:35-42`；实测 gates `0x156e0800=0xffffffff` |
| E6 | 12-13：最后成功 DBI `6539.486 s`（`0x830=4`），首超时 `6544.032 s`（命令 ≈6542.03），首全 1 `6586.200 s`；special=`0x2003c` 含 bit2；EN_LEVEL=2 | **证实**（时间窗收紧到 `(6539.486, 6542.03]`；与 12-14 同签名）；先后顺序仍**未定** | `H-dbi-axi.md` §3.1–3.2、E6；`G-phy-power.md` §4.1；`docs/SM-G9209-WiFi失联-阶段三-现场分析-20261214.md` |
| E7 | 12-14：link event `2536.793447`（special=0x14、LTSSM 0x02）→ 首次 DBI 全 1 `2537.259921`；回到 L0 后 DBI 仍全 1；ELBI/PHY 四字不变 | **证实**（先后顺序的粗边界；0.47 s 盲区）；H-A vs H-G **未定** | `J-ltssm-dbi.md` §1.1、§1.2；`incident2.../dmesg.txt:11344-11347`；`samples2.log:3406-3407` |
| E8 | 12-13 #17 未开 `IRQ_EN_LEVEL bit4`，所以无 linkdown 日志，但 special bit2 已置位（`0x2003c`）；12-14 handler 清 bit2 后 `0x20038`，补上 bit2 即同值 | **证实**（同一种硬件失效模式；日志差异是观测软件差异） | `H-dbi-axi.md` E6/E1；`J-ltssm-dbi.md` §1.1；vendor `pci-exynos.c:710-723` |
| E9 | 当前故障态 PHY 67 字全表匹配 CAL 表；`phy_pcs=2`、`block=4`、`pmu=1`、`topc_lock=1f`；`0x074` 低 5 位 L0 | **证实**（配置/状态位未丢；不覆盖模拟瞬态） | 本次 `/tmp/p_phy_probe.out`；G 轴 §5；`pci-exynos7420_cal.c:14-56` |

---

## 6. 未决 / 下一轮交接

1. **健康基线（E0）必须最先做**：取 `0x01c/0x07c/0x084/0x070/0x074` 与 DBI `0x728/0x72c` 的健康值，才能给未知位定性。
2. **H-A 介入实验（E-A）需要批准与测试 boot**：主要交付物是「强制 link-down 是否复现 DBI 全 1」与「最小恢复阶梯到哪一步」；现有机型若只有断电重启能恢复，需要把 P2/重启兜底重新评估。
3. **#20 捕获扩展**按 §4 P0 做；在下一自然故障或 E-A 中验证 `dbi_at_link_irq`、`t_dbi_bad`、`t_back_L0`。
4. **`0x0f0 CORE_RESETN_DISABLE` 写 0 的语义、`0x028 APP_INIT_RESET`、`0x07c/0x084`** 留作未决；在获得文档或实验前保持只读。
5. **Q 轴**：USB gadget 0.71 s 后断开是否由 link-down 触发？若是，实验控制链路本身要按「会掉 USB」设计；这也会影响对 12-14 后续行为的解释。
6. **根因仍在 N/M/Q 轴**：P 轴只负责控制器内部可观测性和 H-A 证伪；link 为什么掉（PHY/电气、端点固件、共享时钟瞬态）尚未定。

---

### 附：本次只读探测的复现命令

```bash
# 主机上准备脚本（见 /tmp/p_fault_probe.py、/tmp/p_phy_probe.py），经 stdin 在手机执行；
# 手机端只调用 os.open('/dev/mem', O_RDONLY) + mmap(PROT_READ)，无任何写路径。
timeout 40 ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    root@192.168.42.2 'python3 -' < /tmp/p_fault_probe.py \
    > /tmp/p_fault_probe.out 2>/tmp/p_fault_probe.err
timeout 25 ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    root@192.168.42.2 'python3 -' < /tmp/p_phy_probe.py \
    > /tmp/p_phy_probe.out 2>/tmp/p_phy_probe.err
```
