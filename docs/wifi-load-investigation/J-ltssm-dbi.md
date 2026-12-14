# J · LTSSM ↔ DBI 可达性机制

- 任务：task-10；代理：ltssm-dbi；日期：2026-12-14
- 对象：Wi-Fi 控制器 `157b0000.pcie`（DT label `pcie1`，`ch_num=1`，CMU_FSYS1），根端口 `0000:00:00.0`，端点 `0000:01:00.0`（BCM4358，`14e4:43e9`）
- 事故内核：`7.4.0-rc5-dirty-camera #19 SMP PREEMPT Mon Dec 14 21:30:00 GMT 2026`，boot `62f90a47-97b9-4f16-b7ff-34f334e4572e`
- 事故：2026-12-14 22:29:44 CST（uptime 2536.793447 s）link-down；0.4 s 后 DBI 读全 1；之后 LTSSM 报 L0 但 DBI 再未恢复
- 约束：**全程只读**。没有重启、刷机、unbind、写 `/sys`、写 `/dev/mem`。实时侧只用了 `/dev/mem` 的 `open(O_RDONLY)+mmap(PROT_READ)` 和 `open("/sys/.../config",O_RDONLY)+pread()`；后者按内核驱动既有设计会在驱动内触发 ELBI 0x040/0x0f4 的握手写（与阶段二 H 轴同一做法），不是用户态写寄存器。手机保持故障现场（本次观测时 uptime 4634→4912 s，即故障后 ~35–40 min，仍在故障态且 IRQ47/58 计数冻结）。

---

## 0. 结论摘要

**一句话**：LTSSM 从 `0x02 Polling.Active` 自主重训回 `0x11 L0` 是正常的链路状态机行为；**DBI 窗口整页"快速返回 ffffffff"是控制器/包装层 DBI 从口在 link-down 之后进入了只有控制器复位/重初始化才能清除的状态**。LTSSM=L0 只说明链路训练状态机在跑，不代表 DBI 从口可用；三星的 ELBI L1-exit 握手（0x040/0x0f4）本身在故障态仍在执行且写确实落地，它不是 DBI 全 1 的原因。原厂 3.10 驱动对 ch1 link-down 的唯一动作就是通知 Wi-Fi 走 off/on，off/on 会把 `exynos_pcie_poweroff()/poweron()→exynos_pcie_reset()` 整条控制器重初始化走一遍；mainline #19 在 link-down 里只清中断+打印，没有任何恢复/复位路径。

| # | 机制假设 | 判定 | 关键依据 |
|---|---|---|---|
| H-A | **主假设**：link-down 事件使 DWC core / 三星包装层的 DBI slave 通路进入未复位态（类似 core/controller reset 挂起）；LTSSM 硬件状态机自主重训回 L0，但 DBI 从口不会被 link retrain 恢复，必须整条控制器复位/重初始化 | **强支持（直接证据+原厂流程+其它 DWC 平台公开同型行为）；"7420 内部具体是哪个逻辑"未定** | DBI 失效时间窗 (2536.0977, 2537.2599] 内唯一事件是 2536.793447 的 link-down；之后约 39 min（uptime 4903）LTSSM=L0、D0、门控全开、PLL 全锁，DBI 仍全 1；#19 的 link-event 路径**完全不碰 DBI**；原厂 ch1 link-down → `dhd_host_recover_link()` → 只能通过 off/on→`exynos_pcie_reset()` 恢复 |
| H-B | 驱动的 ELBI L1-exit 握手（`dbi_prepare(true): 0x040=1,0x0f4=0`）失效/没执行，DBI 停在低功耗态 | **反驳（作为本次全 1 的原因）** | 故障态实测：sysfs config 读期间子进程在 ELBI 0x040/0x0f4 看到 `ex1/exm` 瞬态 `(1,1)/(0,0)`，说明 `dbi_prepare()` 的两次写确实落地并复原；且**完全绕过握手**的 `/dev/mem` 直读 DBI 也全 1（H 轴 E8 已证健康态直读不经握手也能读）。稳态 `ex1/exm=0/1` 与健康逐位相同 |
| H-C | 「LTSSM 在 Polling / 曾经 link-down」本身就让 DBI 不可读，是 DWC 的正常表现 | **反驳（作为一般 DWC 规律）** | 本树 `dw_pcie_wait_for_link()` 的超时路径用 `dw_pcie_get_ltssm()` → DWC 读 DBI `PORT_LINK_DEBUG0(0x728)` 来区分 Detect/Polling（`pcie-designware.c:769-819`、`pcie-designware.h:849-860`）；`dw_pcie_host_init()` 的 setup_rc/start_link 全程依赖 DBI。DWC 默认假设 link-down 时 DBI 仍可读。7420 上出现长期全 1 是**平台/控制器卡死**，不是正常 link-down |
| H-D | `dbi_lock` 阻塞 / 读超时 / 总线挂死 | **反驳** | 故障态直读 DBI 每次 1.7–2.2 µs、sysfs 9–26 µs 干净返回；无 SError/Oops；若算 bus hang，读会卡住而不是 2 µs 返回全 1。`dw_pcie_read_dbi()` 也没有错误/ACK 检查，全 1 只是 `readl()` 的数据值 |
| H-E | 门控 / PMU / PHY 供电或 PLL 此刻关掉（阶段一 D、阶段二 F/G 已查） | **反驳（对本次稳态）** | gates 全 `0xffffffff`、`qch=1`、`pmu=1`、`topc_lock=0x1f`、PHY 配置字 90/1/e0/0 与健康相同；且 LTSSM 在 0.4 s 内从 `0x02` 变成 `0x11`，说明 core/LTSSM 时钟在走。只有"亚毫秒级模拟瞬态"仍不可排除 |
| H-F | 控制器落到 ELBI `DSTATE==D0_UNINIT(0x4)`（原厂判链路失败的依据） | **反驳** | 故障态 `dstate=0x0`（D0），与健康相同（G 轴：`D0_UNINIT=0x4`）。原厂对 D0_UNINIT 的检查（ref:361-362）在这里不触发，说明 ELBI 没有任何状态位能指出 DBI 已死 |
| H-G | 共同诱因：某次控制器内部/供电/时钟瞬态在 2536.79 前后**同时**打掉链路和 DBI slave（DBI 死可能略早于 link-down） | **未定（不能排除）** | 2536.0977（最后一次 DBI 成功）到 2537.2599（首次全 1）之间没有 DBI 读样本，只有 2536.793 的 link-down 事件；需要 J-E2（模拟 link-down，不碰时钟/供电）或 J-E3（高时间分辨率）来分辨 |

**三条给 lead 的新增要点**

1. **H-B 可以降级了**：本次在故障态把 ELBI 握手写"看"到了（`0x040/0x0f4` 在 sysfs config 读期间确实翻转），并且 `/dev/mem` 直读（不经握手）与 sysfs config 读（经握手）都返回全 1。所以"ELBI 握手没生效导致 DBI 读不到"这条阶段二候选基本被排除；剩下的是 DBI 从口/其时钟复位层本身，且最可能的状态是"需要控制器复位才能恢复"。
2. **顺序仍是"先 link-down（2536.793447），后首次观测到 DBI 全 1（2537.259921 monotonic）"**；最后一次 DBI 成功读结束于 2536.097674（s，值 `43e914e4`，status=0，waits=0），首次全 1 读是 ATU `REGION_CTRL2` 的 2083 ns 读（值 `ffffffff`），对应 `Config iATU control read all ones, skipping access`。**但窗口内无法再分"DBI 死在 LTSSM 回 L0 之前还是之后"**（2537.26 的哨兵样本里 lnk 已是 L0）。
3. **#19 的 link-event 路径不碰 DBI**：`exynos7420_wifi_link_event()` 只读 ELBI/gates、写 ELBI `IRQ_EN_LEVEL`；主 handler 因 `level` bit1=0 且 `special` bit2=1 在 `:964-967` 提前返回，没有走 `dw_handle_msi_irq()`。因此全 1 不是我们的日志代码触发的，是 link-down 硬件事件本身的结果。

---

## 1. 本次只读观测（故障态保留中）

所有时间戳：`dmesg` 用 uptime 秒；`wifi_dbi_history` / `wifi_cfg_history` 用 CLOCK_MONOTONIC 纳秒（0006/0007 补丁记录）。会话存活期间的多次重采（uptime 4634 / 4661 / 4903 / 4912）结果稳定一致。

### 1.1 精确时间线（融合三份证据）

| 时间（uptime s） | 事件 / 读值 | 出处 |
|---|---|---|
| 2536.097674（end） | **最后一次端点 config 读成功**：`bus1/dev0/where0/size4`，status=0、waits=0、value=`43e914e4`；同次 ATU `REGION_CTRL2` 成功读到 `80000000`（end 2536.097714） | 手机 `wifi_cfg_history` 的 `prev`、`wifi_dbi_history` 的 `atu ... before`（monotonic ns） |
| 2536.003770（end） | **最后一次 MSI 状态读成功**：DBI `0x830 = 00000004` | `wifi_dbi_history` `msi`（H 轴已记录同一值） |
| **2536.793447** | **link event**：`special=0x14`（bit2 LINK_DOWN + bit4）、`level=0`、`enable=0x12`（MSI+LINKDOWN_ENABLE）、`link=0xc4a4a02`（低 5 位 **0x02 = POLL_ACTIVE**）、`dstate=0`、`ltssm_en=1` | 主机 `dmesg.txt:11344`；同刻 gates 全 1（`:11345`） |
| 2536.793528 | `PCIe link down event` | `dmesg.txt:11346` |
| 2536.836107 | 0008 记录的 `irq_ns`（截止 2543.985 超时打印时，handler 最后一次进入时间） | 手机 dmesg `Wi-Fi timeout ... irq_ns=2536836106953`；`msi` 无 ones 记录 |
| **2537.259921–2537.259923**（start–end，2083 ns） | **首次 DBI 全 1**：ATU `REGION_CTRL2` 读回 `ffffffff`（0006 的 `atu.ones` 边沿） | 手机 `wifi_dbi_history` `atu` 行 |
| 2537.259880–2537.259957 | 同一次端点 config 读被 0007 记为 `bad`：status=**134**（`PCIBIOS_DEVICE_NOT_FOUND`，`map_bus` 返回 NULL）、value=`ffffffff` | 手机 `wifi_cfg_history` `bad` 行；`dmesg.txt:11347` 的 `Config iATU control read all ones, skipping access` 是这次（0005 的 `dev_err_once`，2537.217339，printk 与 monotonic 时钟有 ~40 ms 偏差） |
| 22:29:44.050（wall） | 哨兵样本：`ep=43e914e4`、`lnk=03ba5011`（低 5 位 0x11 L0） | 主机 `samples2.log:3406` |
| **22:29:45.212（wall）** | 哨兵触发样本：`ep=ffffffff`、`lnk=0339c511`（低 5 位 **0x11 L0**）、`sp=00020038`（handler 已清 bit2）、`enl=2`、`ens=1`、`pl=0x100`、`ex1=0/exm=1`、gates 全 1、`lock=1f` | 主机 `samples2.log:3407`、`regs.txt`、`meta.json` |
| 2550.861498 | 0008 快照：`link=0x3c7bd11`（L0）、`enl=0x2`、`ex1=0 exm=1`、`rn=1`、`lts=1`、`phy=90/1/e0/0`、`topc_lock=0x1f` | 手机 dmesg `Wi-Fi loss ELBI ...`（`docs/SM-G9209-WiFi失联-内核19现场捕捉-20261214.md:53`） |
| 4634–4912（本次重采） | DBI 仍全 `ffffffff`；ELBI 稳定；IRQ47/58 各 CPU 合计 **84242 / 84241，与 22:29:45 样本相同**（约 40 min 无中断）；`brcmf_msgbuf_query_dcmd: Timeout` 累计 465 条 | 本次 SSH 只读（见 §1.2、§6） |

→ **DBI 失效窗口** = `(2536.097674, 2537.259921]` s（按 monotonic），其中唯一被记录到的事件是 2536.793447 的 link-down。**首次全 1 距 link-down 0.466 s**。样本 45.212 里 LTSSM 已是 L0，所以无法说清 DBI 是在 Polling 期间死的还是回 L0 的一刻死的（需要 J-E3）。

### 1.2 三路径 DBI 可达性（故障态此刻）

脚本：`/tmp/j_e1_probe.py`（完整代码见 §5.1），经 `ssh ... 'python3 -'` 在手机内存里执行、不落盘。结果（uptime 4903.38，22:29 失事后约 39 min）：

| 访问路径 | 地址 / 偏移 | 结果 | 耗时 |
|---|---|---|---|
| `/dev/mem` **直读 DBI**（无 ELBI 握手） | `0x157b0000`：0x000/0x004/0x008/0x72c/0x830/0x8bc/0x8f8/0x900/0x904/0x908（首轮另测 29 个偏移，3 次/偏移） | **全部 `ffffffff`**（29 个偏移 87 次读全部 ffffffff） | **1.7–2.2 µs/次** |
| `/dev/mem` 直读 config 窗口（依赖 ATU 仍保持上次编程） | `0x1c000000` +0/4/8/c | 全部 `ffffffff` | 1.9 µs/次 |
| sysfs 根口 config（走驱动 `read_dbi`：握手写 + 读 DBI） | 0x000、0x72c、0x900、0x908 | 全部 `ffffffff` | 9–72 µs/次（首次冷读偏大，后续 0x72c/0x900/0x908 约 9–11 µs，0x000 约 26 µs） |
| sysfs 端点 config（`map_bus`：ELBI link_up + ATU 写/轮询 + cfg 窗口） | 0x000 | `ffffffff` | 53–73 µs/次（被 0005 的 `CHECK_CFG_ATU` 拦下，返回 134） |
| ELBI 侧带（同刻） | 见下 | 全部正常、非全 1 | — |

同刻 ELBI（`/dev/mem` 读）：

```
pulse=00000100  level=00000018  special=00020038  enLevel=00000002  enSpecial=00000001
wake=00000004   start(APP_LTSSM_ENABLE)=00000001  l1Fix=00000001
exitL1(APP_REQ_EXIT_L1)=00000000  l1Mode(APP_REQ_EXIT_L1_MODE)=00000001
link=03444d11 → 低 5 位 = 0x11 (L0)   dstate=00000000   resetDisable(CORE_RESETN_DISABLE)=00000001
awMisc=00000000 arMisc=00000000 pcsRst=00000000 pmaRst=00000000
```

追加做了 ELBI 整页 0x000–0x1fc 扫描（只列非 0/非全 1 的字），发现**本树从未引用过的几个寄存器**（语义未知，待健康基线对照）：

```
000=00000100 004=00000018 008=00020038 010=00000002 014=00000001 018=00000004
01c=00100101 02c=00000001 038=00000001 070=08000410 074=03e9d311(L0)
07c=00000001 084=00c00080 0f0=00000001 0f4=00000001
```

- `0x070=0x08000410` 与健康 DBI `PORT_LINK_DEBUG1(0x72c)=0x08000410` 同值；原厂 `exynos_pcie_dump_link_down_status()` 把 ELBI 0x070 打印成 `LTSSM_H`（ref:2013-2021）。
- `0x01c=0x00100101` 在 Exynos5433 主线驱动里正是 `PCIE_CORE_RESET` 的偏移（`pci-exynos.c:40`，bit0=CORE_RESET_ENABLE，主机初始化时 assert 再 deassert，见 `:96-118,225-240`）；7420 原厂头文件未引用它。**7420 上 0x01c 是否同义、位 8/20 是什么，本树无定义，记为未定**；但值得在下一 boot 的健康基线里连同 0x07c/0x084 一起采集。

### 1.3 ELBI 握手写在故障态确实落地（关键新证据）

方法：fork 子进程绑 CPU0，用 `/dev/mem mmap(PROT_READ)` 死循环读 ELBI 0x040/0x0f4/0x02c；父进程绑 CPU1，对根口 sysfs config 发起 N 次 4 字节 `pread`（内核驱动每次都会 `dbi_prepare(true)→读 DBI→dbi_prepare(false)`，写入 0x040=1、0x0f4=0、0x0f4=1、0x040=0）。

结果：

```
parent: N=2000, ok=2000, dur=0.0118s, 170144 reads/s   （后续 N=300 复测：300/300，0.0017s，181093 reads/s）
child 观察到 (ex1, exm, lts) 元组序列：
  (0,1,1) 稳态  →  (1,1,1)  ← 0x040=1 已写入、mode 还没切
                →  (0,0,1)  ← 撕裂样本：ex1 读在写 0x040=1 之前/之后、exm 读在写 0x0f4=0 之后，三者非同刻
  事后 ELBI 读回 (0,1,1)，与健康稳态一致
```

- 说明 `exynos7420_pcie_dbi_prepare()` 的写对真实硬件生效、且每轮都恢复到 `(0,1)`；不是"ELBI 写通路死了/reg 写不进去"。
- sysfs config 读本轮平均 ~5.7–5.9 µs/次（2000 次共 11.8 ms；300 次共 1.7 ms），DBI 直读 2 µs 级别——**不是**总线挂死。
- 因此 H-B 被排除：全 1 发生在 DBI 从口这一层（或其时钟/复位/内部状态），而不是 L1-exit 握手这一层的寄存器位没写进去。
- 注意：ELBI 位翻转 ≠ 证明 DWC core 内部状态机"接受"了 L1-exit 请求；但在健康 L0 态直读 DBI 不需要握手也能读（H 轴 E8 已证），而故障态直读同样全 1，所以握手无效仍解释不了全 1。

---

## 2. 代码分析

### 2.1 驱动里的 DBI 访问协议（`src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c`）

- `:213-229`：注释与 `exynos7420_pcie_dbi_prepare(ep, on)`。`on=true`：写 ELBI `0x040(APP_REQ_EXIT_L1)=1`、`0x0f4(APP_REQ_EXIT_L1_MODE)=0`；`on=false`：先 `0x0f4=1`、再 `0x040=0`。注释："The DBI register space is only reachable while the L1 exit request is forced and the L1 exit mode is switched to software."
- `:231-245`：`exynos7420_pcie_read_dbi()`：`raw_spin_lock_irqsave(&dbi_lock)` → `dbi_prepare(true)` → `dw_pcie_read(base+reg,size,&val)`（返回值未检查）→ `dbi_prepare(false)` → unlock。`write_dbi()` 同型（`:247-258`）。
- `:260-271`：根口 `exynos7420_pcie_rd_own_conf()` 只检查 `PCI_SLOT(devfn)==0`，然后无条件 `dw_pcie_read_dbi()` 并返回 `PCIBIOS_SUCCESSFUL`；**没有任何 link/状态检查**。
- `:295-303`：`exynos7420_pcie_link_up()` 只取 ELBI `0x074 & 0x1f`，落在 `0x0d..0x15` 即判 up（所以 L0 的根口 config 读不会因 link 检查被拦，会一路走到 DBI 全 1）。
- 与原厂 3.10 逐字一致：`基带-modem/evidence/ref-TeamNexus-pci-exynos.c:835-873`（读/写 own conf 各两次写 0x040/0x0f4）；主初始化 `:646-650`（mode=HW=1、`CORE_RESETN_DISABLE=1`、QCH 强制开），`resume` 同样（`:1217-1221`）。

### 2.2 DWC 层：DBI 可访问性并不由链路状态门控

- `pcie-designware.c:389-403`：`dw_pcie_read_dbi()` 若驱动提供 `ops->read_dbi` 直接 `return ops->read_dbi(...)`，**不检查错误、无 ACK/超时**；否则走 `dw_pcie_read()`（`:349-366`，只是 `readl/readw/readb`）。所以 `ffffffff` 是 `readl()` 原样返回的数据值，驱动无法区分"寄存器真的全 1"与"从口返回默认/全 1"。没有 SError、耗时 2 µs → 不是 AXI 外发错误挂死，更像从口/互连的默认响应。
- `pcie-designware.c:769-819` `dw_pcie_wait_for_link()`：链路超时后调用 `dw_pcie_get_ltssm()`；`pcie-designware.h:849-860` 默认实现是 `dw_pcie_readl_dbi(pci, PORT_LINK_DEBUG0)`（`0x728`）。本驱动 `dw_pcie_ops` **没有** `get_ltssm`（`:672-678`），所以默认走 DBI 读 LTSSM。**DWC 通用代码在 link-down 时也认为 DBI 可读**（否则拿不到 LTSSM 来区分 Device not found / Device found but not active，`:783-805`）。
- `pcie-designware-host.c:596-667`：`dw_pcie_host_init()` 顺序 = 胶水 `ops->init`（本驱动 `host_init`: 释放 PERST、设 mode/reset disable、PHY 配置、L1 fix、清 BUS_EN、开 MSI IRQ、换桥 ops）→ `dw_pcie_setup_rc()`（大量 DBI 读写，`:1123-1200`）→ `start_link`（写 ELBI 0x02c=1）→ `wait_for_link` → `pci_host_probe`。**整个 host 层没有 link-down 处理/复位回调**。
- 本驱动 `host_init`（`:597-666`）：`:618-620` 写 `0x0f4=1`（HW 模式）+ `0x0f0=1`（CORE_RESETN_DISABLE）+ QCH 强制开；`:649` L1_BUG_FIX_ENABLE=1；`:656-660` 只开 MSI IRQ、写 `IRQ_EN_SPECIAL=0`。**这些值在运行期再没有第二次写**（除了 dbi_prepare 临时动 0x040/0x0f4）。驱动里没有任何 core soft-reset / DBI reset / link-down reset 路径。
- `start_link/stop_link`（`:305-330`）只写 ELBI `0x02c`；`remove`（`:887-900`）才 `dw_pcie_host_deinit`→`stop_link`→拉 PERST→PHY power down→GT 关——**它是全系统唯一的重初始化相关路径，运行期从不调用**。

### 2.3 为什么「链路回 L0 了 DBI 仍全 1」在机制上成立

1. **LTSSM 与 DBI 从口是两个部分**：LTSSM 及其 link training 由 core 硬件状态机 + PHY/PIPE 时钟驱动，链路重新训练（Polling→Configuration→L0）是全自动的，不需要 DBI 从口应答；而 DWC 的 DBI 是应用侧（ACLK/PCLK）访问的寄存器从口。两者共享 core 但并非同一个状态机分支。**LTSSM=L0 不能推出 DBI slave 活着**——本次现场就是这个分离的直接证明：ELBI 的 `link` 低 5 位在故障前是 0x11、link event 当刻是 0x02、0.47 s 后又是 0x11（说明 LTSSM 值在实时变化、不是冻结的旧值），而 DBI 从 2537.26 起一直是 ffffffff 至今。
2. **DBI 从口在 link-down 后需要控制器复位才能恢复**，是 DWC 这一类控制器被其它平台公开记录过的行为：
   - R-Car S4（DWC host）：意外 link-down 后几百 µs 内发起的 DBI 访问"do not complete and hang the host"，修复方式是 pre-MSI 回调里检查 APP reset 状态、`pci_host_handle_link_down()` → `reset_root_port()` 复位控制器 [1]。
   - Cortina CS7542（DWC host）驱动注释："The DBI interface needs a controller reset after link loss."；"A secondary bus reset can leave the CS7542 DBI aperture inaccessible until the controller is reset, **even after APP reports Link Active**"；"APP remains accessible after link loss, unlike the DBI port debug bank." [2][3]
   - DWC endpoint 主线补丁：`LINK_DOWN` 会让部分非 sticky 的 DWC 寄存器丢状态，链路回来后需要重新初始化（`dw_pcie_ep_init_non_sticky_registers()`）[4]。
   这些不是 7420 的硬件手册，但足以说明"**包装层/APP 侧带仍可读、链路报 Active/L0、DBI 窗口却全 1 且只有复位能恢复**"是 DWC 类控制器的已知失效型。
3. **本 SoC 原厂驱动把 ch1 的每次 link-down 都当成必须重启 Wi-Fi/控制器的致命事件**：
   - 中断路径：`exynos_pcie_clear_irq_pulse()`（ref:698-723）在 SPECIAL bit2 置位且 `state==LINK_UP` 时，ch1 先 `exynos_pcie_register_dump()`（里面会经握手读 DBI RC Conf，ref:100-131），然后 `queue_work(pcie_wq, &work)`；
   - `exynos_pcie_work()`（ref:442-501）对 ch1 调 `dhd_host_recover_link()`（`wifi off and on`，ref:495-496）；`CONFIG_PCI_EXYNOS_TEST` 打开时甚至直接 `exynos_pcie_poweroff()/poweron()`（ref:491-493）；
   - `poweron()`（ref:1313-1435）在 `probe_ok` 后走 `exynos_pcie_reset()`（ref:251-416）：原厂用整数 GPIO API，`gpio_set_value(perst,1)`=PERST# 拉高（释放，ref:294-299）、`gpio_set_value(perst,0)`=拉低（断言，ref:367）；然后 LTSSM disable（ref:369-370）、PHY 重新配置/CAL、`dw_pcie_setup_rc()`、LTSSM enable、轮询 link up，失败/DSTATE==D0_UNINIT 就重试最多 10 次；成功后 `pci_load_saved_state()/pci_restore_state()`（ref:1399-1412）重放端点 config。mainline 用 gpiod API，极性相反地表达同一物理动作：`gpiod_set_value(perst,0)`=释放（host_init，`pci-exynos7420.c:611`），`gpiod_set_value(perst,1)`=断言（remove，`:894`）。
   - 原厂对"link 已报 up 但 DSTATE==D0_UNINIT"也判失败重试（ref:357-375、1736-1755），即**原厂从不假设 LTSSM 报 link up 就等于控制器/DBI 可用**。
   - mainline 的 #19 在 link-down 时只清 `IRQ_EN_LEVEL` bit4 + 打印 + 清 `IRQ_SPECIAL`；**没有 queue_work，没有复位**。于是 DBI 状态保持坏，`msgbuf` 每 ~6 s 超时，NM 仍是假连接。
4. **mainline 的 7420 驱动没有可用的"core reset"入口**：同是三星 ELBI 包装的 Exynos5433 主线驱动有 `PCIE_CORE_RESET=0x01c`（bit0=CORE_RESET_ENABLE），host_init 里 `assert_core_reset()`/`deassert_core_reset()` 并写 `STICKY_RESET(0x020)/NONSTICKY_RESET(0x024)/APP_INIT_RESET(0x028)`（`src/g9209-inst/drivers/pci/controller/dwc/pci-exynos.c:40-41,96-118,225-240`）。7420 原厂序列只用 ELBI `0x0f0 CORE_RESETN_DISABLE=1`（ref:646-650、1217-1221），mainline 照抄（`pci-exynos7420.c:620`）；本次故障态读到 ELBI `0x01c=0x00100101`（见 §1.2），但本树对该偏移无定义。**在没有确认 7420 的 core reset 位之前，要恢复 DBI 只能走原厂那条 PERST+PHY+LTSSM 全流程，或先做 J-E2 的逐级实验找出最小复位集合。**

### 2.4 对"哪一层坏了"的最终表述

- 证据能支持的最强结论：**在当前故障态，157b0000 的 DBI 从口（0x157b0000 起整页，含根口 config、ATU、MSI）对 CPU 侧即时的读请求一律返回 0xffffffff/1.7–2.2 µs，而同一控制器的 ELBI 侧带、D0 状态、门控位、PLL 锁位全都正常；ELBI L1-exit 握手写仍能落地。DBI 窗口在 2536.0977–2537.2599 之间进入该状态，唯一被记录的事件是 2536.793447 的 link-down。**
- 与 H 轴（阶段二）相比，本次新增把"L1-exit 握手失效"排除（H-B），把"LTSSM 在 Polling 所以 DBI 读不到是正常"排除（H-C），并把"控制器需要复位才能恢复 DBI"这一原厂流程型机制提到首位（H-A）；剩余的不能区分是（a）link-down 本身触发 DBI 从口被 held/reset，还是（b）共同诱因同时打掉链路与 DBI（H-G）。这是一个可证伪分支，见 J-E2/J-E3。

---

## 3. 证据表（带出处，≥3 条）

| 编号 | 证据 | 证实 / 证伪 / 未定 | 出处 |
|---|---|---|---|
| E1 | 2536.097674（end）最后一次端点 config 成功 `43e914e4`、status=0、ATU=`80000000`；2536.793447 link event（LTSSM 0x02、special bit2）；2537.259921 首次 DBI 全 1（ATU ctrl2，2083 ns）；2537.259880 config `bad` status=134 | **证实：先后顺序 link-down → DBI 全 1；窗口 (2536.0977, 2537.2599]** | 手机 `wifi_cfg_history`/`wifi_dbi_history`（uptime 4634 采集）；`/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/dmesg.txt:11344-11347`、`samples2.log:3406-3407` |
| E2 | 故障态 39 min 后：ELBI 稳定（lnk 低 5 位 0x11 L0，dstate=0，lts=1，ex1=0，exm=1，rn=1），DBI 0x157b0000 页直读 10 偏移（首轮 29 偏移×3）全 ffffffff、1.7–2.2 µs；config 窗口全 ffffffff；sysfs 根口 4 偏移全 ffffffff；端点 config ffffffff；IRQ47/58 合计 84242/84241 冻结 | **证实：DBI 从口整体不可达 + 非超时/非锁死 + ELBI 侧带与时钟门控正常** | 本报告 §1.2，本次 SSH 只读（uptime 4634→4912）；`/proc/interrupts`；`/tmp/j_e1_probe.out` |
| E3 | 故障态 sysfs config 读 2000 次（11.8 ms）期间 ELBI `0x040/0x0f4` 被观察到 (0,1)→(1,1)/(0,0)→恢复 (0,1)；直读（无握手）与 sysfs（有握手）都全 1 | **证伪 H-B**（ELBI L1-exit 握手写失效）；**证实握手写仍落地** | 本报告 §1.3；`/tmp/j_handshake_obs.py` 运行输出 |
| E4 | #19 `exynos7420_wifi_link_event()` 只读 ELBI/gates、写 `IRQ_EN_LEVEL`；主 handler 在 `level` bit1=0 且 special bit2=1 时于 `:964-967` 提前返回，不进 `dw_handle_msi_irq()`；`link_event` 路径没有任何 DBI 读/写 | **证实：DBI 全 1 不是软件日志路径触发的，是 link-down 硬件事件结果** | `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c:906-936, 938-997`（尤其是 964-967）；`patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch` |
| E5 | 原厂 ch1 link-down 处理：special bit2 → `exynos_pcie_register_dump(1)` + queue work → `exynos_pcie_work()` ch1 → `dhd_host_recover_link()`；`poweron()` probe_ok 路径 → `exynos_pcie_reset()`（PERST/LTSSM disable/PHY/dw_pcie_setup_rc/重训，失败或 DSTATE==D0_UNINIT 重试）；`check_pcie_link_status()` 要求 link_up 且 DSTATE 非 D0_UNINIT | **支持 H-A：原厂把 ch1 link-down 当致命事件，恢复只能整控制器重初始化；不信任单纯 LTSSM=L0** | `基带-modem/evidence/ref-TeamNexus-pci-exynos.c:442-501, 495-496, 698-723, 251-416, 361-375, 1313-1435, 1399-1412, 1736-1755` |
| E6 | 其它 DWC 控制器公开记录："unexpected link down 后 DBI 访问会 hang 主机，需 reset_root_port 复位控制器"（R-Car S4）；"DBI needs a controller reset after link loss"、"DBI aperture inaccessible even after APP reports Link Active"、"APP remains accessible after link loss"（CS7542）；DWC EP：LINK_DOWN 清非 sticky 寄存器，link 回来需重 init | **支持 H-A（仅外部类比，不是 7420 文档）** | [1] https://marc.info/?l=linux-kernel&m=179011337629073&w=1 ；[2] https://patchwork.ozlabs.org/project/linux-pci/patch/20261123-b4-cs7542-pcie-v2-7-f589a9cd0bef@gmail.com/mbox/ ；[3] https://marc.info/?l=linux-kernel&m=179706360917815&w=1 ；[4] https://lore.kernel.org/linux-arm-kernel/20240224-pci-dbi-rework-v8-8-64c7fd0cfe64@linaro.org/ |
| E7 | DWC 通用代码在 link 超时路径读 DBI 0x728 取 LTSSM；`dw_pcie_read_dbi` 无错误检查；`exynos7420_pcie_link_up` 只用 ELBI 低 5 位；mainline exynos5433 有 ELBI core reset（0x1c/0x20/0x24/0x28），7420 原厂/本驱动没有 | **反驳 H-C；证实驱动没有 core-reset 能力** | `pcie-designware.c:389-403, 769-819`；`pcie-designware.h:849-860`；`pci-exynos7420.c:295-303, 618-620, 887-900`；`pci-exynos.c:40-41, 96-118, 225-240` |
| E8 | ELBI `0x01c=0x00100101`、`0x07c=00000001`、`0x084=00c00080` 在故障态非零且本树无定义；`DSTATE=0` 健康/故障相同（不是 0x4 D0_UNINIT） | **未定**（新发现的未知寄存器，需健康基线对照；DSTATE 不解释故障） | 本报告 §1.2 ELBI 整页扫描；`G-phy-power.md:148` |

---

## 4. 机制假设排序与可证伪预测

| 排序 | 假设 | 若成立应看到 | 若被证伪会看到 |
|---|---|---|---|
| 1 | **H-A**：link-down 使 DBI slave 通路挂死，需控制器复位/重初始化才恢复 | 健康 boot 上用**纯软件/引脚方式模拟 link-down**（只动 ELBI `0x02c` 或 PERST，不动时钟/供电）后，重训回 L0 时 DBI 变全 1；随后按原厂完整 reset 序列可恢复 DBI | 模拟 link-down 后 DBI 仍可读（甚至健康如常）→ H-A 被证伪，转向 H-G（共同诱因）或其它按链路状态门控的内部位 |
| 2 | **H-G**：与 link-down 同源的控制器内部/供电瞬态同时打掉 DBI（DBI 死可能略早于 link-down） | 见 J-E3：DBI 全 1 出现在 LTSSM 离开 L0 **之前**；模拟 link-down（无瞬态）不杀 DBI；自然故障时其它供电/时钟监测会同时异常（目前未看到） | 模拟 link-down 足以杀 DBI（支持 H-A）；高时间分辨率显示 DBI 在 LTSSM 离 L0 之后才死 |
| 3 | **H-B'**：DWC core 内部没有"接受" ELBI L1-exit 请求（ELBI 位在动但 core 侧同步器/电源状态机卡住） | 直接强制 `ex1=1,exm=0` 并等待/轮询后 DBI 恢复（需写，另批） | 直读不需要握手也全 1（已观察到）且握手位翻转不改变全 1（已观察到）→ 弱化；不排除"握手位翻但 core 内部逻辑卡"的极小可能，可归入"DBI 从口状态机卡死"的大类 |

---

## 5. 可复现、可证伪的实验 / 代码修改建议（≥2）

### 5.1 J-E1（已完成，随时可复现，纯只读）：三路径 DBI 可达性 + ELBI 握手可见性探针

**变量**：访问路径 = sysfs config（经内核 ELBI 握手） vs `/dev/mem` 直读 DBI（绕过握手） vs `/dev/mem` 读 config 窗口（ATU→链路→端点）；并同时观察 sysfs 读期间 ELBI 0x040/0x0f4 的瞬态。**对照**：健康 #18 基线（H 轴 E8：直读 `a574144d`、ATU `80000000`、config 窗口 `43e914e4`）。**判据**：
- 若直读健康、sysfs 全 1 → 握手路径问题（H-B）成立；若两者都全 1 → DBI 从口/时钟复位层问题（H-A/H-G），H-B 被证伪。
- 若 config 窗口仍返回 `43e914e4`（ATU 内容仍有效）而 DBI 全 1 → ATU/链路/端点数据通路仍活，故障只在 DBI 寄存器从口；若 config 窗口也全 1 → 数据通路也不可用（注意本窗口依赖 ATU 未被破坏，ATU 已无法通过 DBI 读回，需在判定里注明）。

**脚本**（已落主机 `/tmp/j_e1_probe.py`，原样可跑；手机不落盘）：

```python
#!/usr/bin/env python3
# J-E1: read-only DBI reachability + ELBI handshake visibility probe.
# No user-space writes to /dev/mem or /sys. sysfs config reads invoke the
# driver's existing ELBI handshake writes inside the kernel.
import json, mmap, os, struct, time, select
DBI, ELBI, CFGW = 0x157b0000, 0x15660000, 0x1c000000
ROOT_CFG, EP_CFG = "/sys/bus/pci/devices/0000:00:00.0/config", "/sys/bus/pci/devices/0000:01:00.0/config"
DBI_OFFS = [0x000,0x004,0x008,0x72c,0x830,0x8bc,0x8f8,0x900,0x904,0x908]
ELBI_OFFS = {"pulse":0x000,"level":0x004,"special":0x008,"enLevel":0x010,"enSpecial":0x014,
             "wake":0x018,"start":0x02c,"l1Fix":0x038,"exitL1":0x040,"link":0x074,"dstate":0x088,
             "resetDisable":0x0f0,"l1Mode":0x0f4,"awMisc":0x11c,"arMisc":0x120}

def win(base):
    fd = os.open("/dev/mem", os.O_RDONLY)
    mm = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=base)
    os.close(fd); return mm
def rd32(mm, o):
    t = time.monotonic_ns(); v = struct.unpack_from("<I", mm, o)[0]
    return v, time.monotonic_ns() - t
def pread(path, off, size=4):
    t = time.monotonic_ns()
    try:
        fd = os.open(path, os.O_RDONLY)
        try: b = os.pread(fd, size, off)
        finally: os.close(fd)
        return (struct.unpack("<I", b)[0] if len(b) == 4 and size == 4 else b.hex()), time.monotonic_ns() - t, None
    except OSError as e:
        return None, time.monotonic_ns() - t, e.errno

def snapshot():
    dbi, elbi, cfg = win(DBI), win(ELBI), win(CFGW)
    out = {"uptime": open("/proc/uptime").read().split()[0]}
    out["elbi"] = {k: f"{rd32(elbi,o)[0]:08x}" for k,o in ELBI_OFFS.items()}
    out["dbi_devmem"] = {}
    for o in DBI_OFFS:
        v, dt = rd32(dbi, o)
        out["dbi_devmem"][f"{o:03x}"] = [f"{v:08x}", dt]
    out["cfgwin0"] = [f"{rd32(cfg,0)[0]:08x}", rd32(cfg,0)[1]]
    out["sysfs_root"] = {}
    for o in (0x000, 0x72c, 0x900, 0x908):
        v, dt, e = pread(ROOT_CFG, o)
        out["sysfs_root"][f"{o:03x}"] = [f"{v:08x}" if v is not None else None, dt, e]
    v, dt, e = pread(EP_CFG, 0)
    out["sysfs_ep"] = [f"{v:08x}" if v is not None else None, dt, e]
    out["elbi_after"] = {k: f"{rd32(elbi,o)[0]:08x}" for k,o in ELBI_OFFS.items()}
    return out

def handshake_observe(n):
    elbi = win(ELBI)
    sr, sw = os.pipe()   # stop: parent closes sw
    rr, rw = os.pipe()   # result
    pid = os.fork()
    if pid == 0:
        os.close(sw); os.close(rr)
        try: os.sched_setaffinity(0, {0})
        except OSError: pass
        seen = set(); polls = 0; t0 = time.monotonic()
        while not select.select([sr], [], [], 0)[0]:
            a = struct.unpack_from("<I", elbi, 0x040)[0] & 1
            b = struct.unpack_from("<I", elbi, 0x0f4)[0] & 1
            c = struct.unpack_from("<I", elbi, 0x02c)[0] & 1
            tup = (a, b, c); polls += 1
            if tup not in seen:
                seen.add(tup)
                os.write(rw, ("tuple=%s at=%.6f\n" % (tup, time.monotonic()-t0)).encode())
        os.write(rw, ("polls=%d dur=%.4f\n" % (polls, time.monotonic()-t0)).encode())
        os._exit(0)
    os.close(sr); os.close(rw)
    try: os.sched_setaffinity(0, {1})
    except OSError: pass
    fd = os.open(ROOT_CFG, os.O_RDONLY)
    t0 = time.monotonic(); ok = 0
    for _ in range(n):
        if len(os.pread(fd, 4, 0)) == 4: ok += 1
    dt = time.monotonic() - t0
    os.close(fd); os.close(sw)
    buf = b""
    while True:
        chunk = os.read(rr, 4096)
        if not chunk: break
        buf += chunk
    os.close(rr); os.waitpid(pid, 0)
    return {"reads": n, "ok": ok, "dur_s": round(dt, 4), "reads_per_s": round(n/dt, 1),
            "child": buf.decode().strip().splitlines()}

if __name__ == "__main__":
    n = int(os.environ.get("N", "200"))
    print(json.dumps({"snapshot": snapshot(), "handshake": handshake_observe(n)}, indent=1))
```

运行（主机侧，手机不落文件）：

```sh
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@192.168.42.2 \
  'N=200 python3 -' < /tmp/j_e1_probe.py | tee /tmp/j-e1-$(date -u +%H%M%S).json
```

本次输出（摘要）：`elbi.link=03444d11`、`dbi_devmem.*=ffffffff`（1.7–2.2 µs）、`cfgwin0=ffffffff`、`sysfs_root.*=ffffffff`、`sysfs_ep=ffffffff`、`handshake.reads=300 ok=300 dur_s=0.0017`、`child: tuple=(0,1,1) → (1,1,1)`。**预期判据**：健康基线 9 个 DBI 偏移应回 `a574144d/…/80000000` 等已知值；故障态全 `ffffffff` ⇒ 已确认。**耗时**：<1 s（N=200 时 ~10 ms 的 sysfs 读；加 300 s 内只多出瞬态 ELBI 写，不改变系统状态）。**回滚**：无设备侧改动。

### 5.2 J-E2（需另批写操作；健康 boot 上做）：模拟 link-down 的复位阶梯实验 — 区分 H-A / H-G，并找最小恢复集

**目的**：在**不动时钟/供电/PHY 配置**的前提下制造一次 link-down 再重训回 L0，检验"link-down 本身是否足以把 DBI 打成全 1"（H-A），以及"多深的复位能恢复 DBI"。

**变量**（按侵入度递增，逐级做，每级之间先确认恢复到基线或重启）：
- A. 只写 ELBI `0x02c APP_LTSSM_ENABLE`：1→0 保持 20–200 ms（`lnk` 应掉出 L0）→1；等 `lnk&0x1f` 回 `0x0d..0x15`（≤100 ms 轮询）。
- B. A + PERST# 脉冲：`gpiod_set_value(perst,1)`（gpiod 逻辑 assert=物理拉低断言，本驱动语义见 `remove`）20 ms → `gpiod_set_value(perst,0)`（释放）；不碰 PHY 配置/时钟/电源。
- C. 原厂 `exynos_pcie_reset()` 全流程：PERST 断言 + `0x02c=0` + `exynos7420_pcie_phy_config()`（或先 `phy_all_power_down(false)` 再 phy_config）+ `dw_pcie_setup_rc()` + `0x02c=1` + 等 link + 重配 ATU/MSI + 恢复端点 config（原厂 `pci_load_saved_state/pci_restore_state` 对应物）→ 重绑 brcmfmac / 触发 cfg80211 重连。
- 对照：0. 当前 #19 行为（link-down 只打印/清中断，不复位，不写 ELBI）。

**做法**：写一个一次性的内核 work（或用户态调试模块，最好在可控的测试 boot 上），每级完成后立即读：
- DBI 直读 `0x000`（期望 `a574144d`）、`0x908`（期望 `80000000`），连续 3 次、间隔 250 ms；sysfs 根口 0x000；sysfs 端点 0x000（期望 `43e914e4`）；ELBI `0x074/0x088/0x040/0x0f4/0x02c/0x0f0`；`/proc/interrupts` 的 IRQ58（发送一次 ping/scan 后应增长）。

**判据（可证伪）**：

| 观察 | 结论 |
|---|---|
| A 级（只关/开 LTSSM）后就 DBI 全 1；C 级恢复 DBI | 支持 **H-A**（link-down 本身足以挂死 DBI），且恢复需要比 A 更深；逐级记录 B 是否也失败 → 最小复位深度 |
| A/B 级后 DBI 仍健康（能读出 `a574144d`） | **反驳"任何 link-down 都会杀 DBI"** → 自然故障更可能是 H-G（共同诱因）或它需要特定时序/多事件；需回到 J-E3 + 供电监测找共因 |
| A/B/C 全都不恢复（DBI 一直 ffffffff） | "复位可清除"被反驳 → DBI 卡死不在 PERST/LTSSM 能触及的域（时钟/供电/硬损坏），或 C 漏了某个必要步骤（对照原厂 ref:251-416 补） |
| C 恢复 DBI，但端点/固件仍在超时 | 主机控制器恢复成功、端点固件/关联需要另走 wifi 重初始化（与 L 轴恢复路径合流） |

**耗时/样本量**：每级 <1 s（link 重训毫秒级）；全流程 2–5 min 含重启。**回滚**：任何一次失败后 `echo` unbind/bind 或直接重启；测试前记录 ELBI/DBI 基线，偏好只选 A 级先试。

**附加只读对照建议**：下一 boot 一上电就把 ELBI 整页（含 0x01c/0x070/0x07c/0x084）和 DBI 基线各采 1 次，用于回答 §1.2 新寄存器是否在 link-down 时变化（现在没有健康基线）。

### 5.3 J-E3（纯只读，无需写权限；下一自然故障）：高时间分辨率排序 — 判定 H-A vs H-G 的关键观测

**要证伪的问题**：DBI 是在 LTSSM **离开 L0 的瞬间**（支持 H-A）死，还是在 LTSSM **回到 L0 之后**才死（则"重训完成"这个步骤才是触发，仍属控制器状态但触发点不同），还是在 LTSSM 变化之前就死了（支持"共同诱因先行"，H-G）。

**变量**：时间（健康 vs 故障前后）；固定探针集合。**对照**：同一 boot 的健康段 + #19 已知边界（最后成功 2536.0977、link-down 2536.7934、首次全 1 2537.2599）。

**观测**（用户态即可，经 `python3 -` 运行，不落盘/不改设备；内存环形缓冲，触发后写主机的 stdout 或本地文件）：
- 不放手的紧循环、目标 50–200 Hz（每轮 2 个 MMIO 读约 4–8 µs，可做到 >10 kHz 的内核态间隔；用户态 1 kHz 也够）读：
  - DBI `0x000`（`/dev/mem` 直读，**不带 ELBI 握手**，避免自身写干扰）
  - ELBI `0x074`（LTSSM 低 5 位）
  - 可选：ELBI `0x008`（special）、`0x010/0x014`、config 窗口 `0x1c000000`（若 ATU 未被破坏）
- 每样本记录 `CLOCK_MONOTONIC`（可用 `time.monotonic_ns()`；与内核 `history` 同源）。
- 触发：首次 DBI=ffffffff（复测确认）→ 写最近 5 s 的全速率样本 + 后 2 s 的样本到主机（比如用 SSH 标准输出直接流式落盘）；同时读一次 `wifi_dbi_history`/`wifi_cfg_history`（内核精确边沿时间）做交叉校验。
- 全程 **1 kHz 级别只读**的额外负载可忽略；注意不要把 sysfs config 读放进高频循环（它会触发驱动的 ELBI 写，放进 1 Hz 已有即可）。

**判据（可证伪）**：记 `t_lnk_leave`=lnk 首次 ≠0x11、`t_dbi_bad`=DBI 首次 ffffffff、`t_lnk_l0`=lnk 回 0x11：
- `t_dbi_bad` 在 `t_lnk_leave` 与 `t_lnk_l0` 之间（LTSSM 非 L0 期间）→ 支持 **H-A（link-down 期间直接挂死）**；
- `t_dbi_bad` 晚于 `t_lnk_l0`（回 L0 后才死）→ "回 L0/重训完成"才是触发点，需查 DWC "link up" 内部动作或端点上电；
- `t_dbi_bad` 早于 `t_lnk_leave`（DBI 先死，链路后才掉）→ 强支持 **H-G（共同/先行诱因）**；
- 同一采样内两者同时 → 需要更高采样率；无法区分共因与时序，转向 J-E2 的模拟链路断。

**耗时**：常驻观察直至下一次自然故障（历史 7 次故障 uptime 30 s–19 h，中位 0.5–2 h；24 h 内大概率 1–3 次）；触发后自动保存。**回滚**：仅停止本地 SSH 循环进程，手机侧无残留文件/服务。

### 5.4 J-E4（代码修改建议，下一版内核 #20）：link-down 后的恢复 worker + DBI 状态标志

1. **恢复 worker（与 L 轴方案合流）**：把 `exynos7420_wifi_link_event()` 的"只清 IRQ + 打印"改成：
   - 清 `IRQ_EN_LEVEL` bit4（已有）、保留/不丢 `IRQ_SPECIAL` bit2 供上层识别；
   - `schedule_work(&ep->recover_work)`；work 内做原厂等价的重初始化：拉 PERST 断言（gpiod 逻辑 `1`，物理上拉低；按 `remove` 的语义，`pci-exynos7420.c:894`）`msleep(15–20)`；写 ELBI `0x02c=0`（stop link）；`exynos7420_pcie_phy_all_power_down(true)→(false)` + `exynos7420_pcie_phy_config()`（或直接重走 `host_init` 的 PHY 段）；`dw_pcie_setup_rc()`（重写 DBI 配置、ATU/RC）；写 `0x02c=1`；轮询 `link_up()` 且 `DSTATE!=D0_UNINIT`（原厂判据 ref:357-375）；成功后重配 MSI/ATU 并 `pci_restore_state`/重新 `pci_rescan_bus`、通知 brcmfmac 重连；失败则限次重试（原厂 10 次）。
   - 注意必须在 `dbi_lock` 之外做（且先屏蔽该控制器 IRQ 的并发 DBI 读），避免与 IRQ handler 的 DBI 读互锁。
   - **验证**：下次自然故障（或 J-E2 的模拟故障）里，恢复后 1 s 内 DBI 直读 `a574144d`、`0x908=80000000`、端点 config `43e914e4`、`brcmf_msgbuf_query_dcmd` 超时停止、IRQ58 随流量增长；若恢复失败，保持 `wifi_loss_seen` 与 ELBI 现场不重复打印风暴。
2. **DBI 不可达标志**：以 0006 已有边沿记录里 `id`（0x000）或 `atu`（ATU_REGION_CTRL2）命中 `ones` 作为判据（**不要**用任意 `U32_MAX` 读来判——MSI 状态 0x830 合法值可以是全 1），并做一次 250 ms 后的复读确认，置 `ep->dbi_wedged = true`；`exynos7420_pcie_link_up()` 在 `dbi_wedged` 时返回 **false**（避免 0005 之后还会继续往死 DBI 写 ATU 的路径，并让 `dw_pcie_wait_for_link`/map_bus 走失败分支），`rd_own_conf` 返回 `PCIBIOS_DEVICE_NOT_FOUND` 而不是 `PCIBIOS_SUCCESSFUL`+全 1（让上层能识别）；在恢复 worker 成功后再清标志。代价：会改变 0005/0007 已有的诊断语义（`cfg_id.status`/history 仍可保留），属于下一版方案，不在故障现场试用。
3. **不建议的做法**：在故障态只反复写 ELBI 0x040/0x0f4 或轮询 DBI 期望恢复——J-E1 已显示握手写正常工作且直读全 1，重复只增加对死从口的访问；J-E2 再验证是否有任何非复位路径能恢复。

---

## 6. 失败分支 / 回滚（本次及后续实验）

1. **SSH 断线/192.168.42.1 被 NM 清掉**：现有现场文件不受影响；重加地址 `sudo ip addr add 192.168.42.1/24 dev enp6s0f4u1i2` 后继续；采集结果在主机侧 `/tmp/j_e1_probe.out` 等。
2. **`/dev/mem` 打不开/策略拦截**：退回 sysfs `config` 路径（仍可判 DBI 存活）；握手可见性实验无法做时，H-B 的判定保留"未做"标签，不强行下结论。
3. **读操作本身引发异常/挂起**：本次所有读 ≤73 µs 干净返回、无 SError/Oops；后续若某次读 >10 ms 或出现异常，立即停止并保留已输出 JSONL，不重复该偏移。
4. **sysfs config 读会触发内核 ELBI 握手写**：这是驱动既定行为；J-E1 已把 N 限制到 200–2000、一次运行 <12 ms；高频 sentry 仍按 1 Hz 走（原有哨兵行为）。没有用户态写 `/dev/mem` 或 `/sys`。
5. **回滚**：本阶段无设备侧改动——Python 脚本经 stdin 运行，不落盘、不常驻、不改服务；主机 /tmp 脚本可删；手机仍在故障态，未被重启/刷机/unbind，保留现场供后续 J-E2/L 轴方案使用。

---

## 7. 引用的关键文件

- `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c`（主树，无 #19 补丁；行号见 §2）
- `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c`（#19 树，含 0002–0009；行号见 §2/§3）
- `src/g9209-inst/drivers/pci/controller/dwc/pcie-designware.c`（`dw_pcie_read`/`dw_pcie_read_dbi`/`dw_pcie_wait_for_link`/`dw_pcie_link_up`）
- `src/g9209-inst/drivers/pci/controller/dwc/pcie-designware.h`（LTSSM enum 376-407、`dw_pcie_get_ltssm` 849-860、`PORT_LINK_DEBUG0` 128）
- `src/g9209-inst/drivers/pci/controller/dwc/pcie-designware-host.c`（`dw_pcie_host_init` 570-702、`dw_pcie_setup_rc` 1123-1200）
- `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos.c`（Exynos5433 主线：ELBI core reset 0x1c/0x20/0x24/0x28）
- `patches/peripheral/0002-g9209-wifi-link-event.patch`、`0005-g9209-wifi-config-atu.patch`、`0006-g9209-wifi-dbi-history.patch`、`0007-g9209-wifi-cfg-waits.patch`、`0008-g9209-wifi-timeout-link.patch`、`0009-g9209-wifi19-link-event-snapshot.patch`
- `基带-modem/evidence/ref-TeamNexus-pci-exynos.c`（原厂 3.10，行号见 §2/§3）
- `docs/SM-G9209-WiFi失联-内核19现场捕捉-20261214.md`、`docs/wifi-load-investigation/H-dbi-axi.md`、`G-phy-power.md`、`D-clock-power.md`
- 现场：`/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/{dmesg.txt,samples2.log,meta.json,regs.txt,interrupts.txt}`；手机 `/var/lib/wifi-sentry/incident2-20261214-222947-DBI_ALL_ONES/`、`/sys/devices/platform/157b0000.pcie/wifi_dbi_history`、`wifi_cfg_history`
- 本次主机侧探针输出：`/tmp/j_e1_probe.out`、`/tmp/j_e1_probe.py`、`/tmp/j_probe2.out`、`/tmp/j_handshake_obs.py`

---

### 外部参考（仅作为 DWC 类控制器已知行为类比，不是 7420 文档）

- [1] Linux-Kernel 2026-09-22，Koichiro Den / Marek Vasut，`[PATCH 07/11] PCI: rcar-gen4: Recover the Root Port on link down`：https://marc.info/?l=linux-kernel&m=179011337629073&w=1
- [2] `[PATCH v2 7/8] PCI: cs7542: Add CS7542 PCIe host support`（含 "The DBI interface needs a controller reset after link loss"、"APP remains accessible after link loss, unlike the DBI port debug bank"）：https://patchwork.ozlabs.org/project/linux-pci/patch/20261123-b4-cs7542-pcie-v2-7-f589a9cd0bef@gmail.com/mbox/
- [3] `[PATCH v5 6/7] PCI: cs7542: Add CS7542 PCIe host support`（含 "A secondary bus reset can leave the CS7542 DBI aperture inaccessible until the controller is reset, even after APP reports Link Active"）：https://marc.info/?l=linux-kernel&m=179706360917815&w=1
- [4] `[PATCH v8 08/10] PCI: dwc: ep: Add a generic dw_pcie_ep_linkdown() API to handle LINK_DOWN event`：https://lore.kernel.org/linux-arm-kernel/20240224-pci-dbi-rework-v8-8-64c7fd0cfe64@linaro.org/
