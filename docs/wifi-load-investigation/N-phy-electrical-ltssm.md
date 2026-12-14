# N · PHY / 电气 / 链路训练：为什么 LTSSM 掉到 Polling.Active

- 任务：task-14（阶段四 N 轴）
- 日期：2026-12-14（UTC）
- 对象：SM-G9209 / Exynos7420，WiFi = BCM4358 on `pcie@157b0000`（驱动 ch1）
- 事故：#19 内核，uptime 2536.793447 s link-down；现场保存在
  `/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`
- 约束：全程只读（未重启、未刷机、未 unbind、未写 `/sys`、未写 `/dev/mem`；仅 `O_RDONLY` mmap 读取）

代码基线：
- mainline 源树：`src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c`（919 行；下称 mainline）
- #19 树：`/tmp/g9209-net18.BwbPtwwZ/linux/drivers/pci/controller/dwc/pci-exynos7420.c`（1418 行；含 0009 快照）
- DWC 核心：#19 树的 `drivers/pci/controller/dwc/{pcie-designware.c,pcie-designware.h,pcie-designware-host.c}`
- 原厂 3.10 参考：`基带-modem/evidence/ref-TeamNexus-pci-exynos.c`（下称 vendor）
- 原厂 7420 拆分子文件：`/tmp/exynos7420-mm/drivers/pci/host/{pci-exynos7420.c,pci-exynos7420_cal.c,pci-exynos.h}`
  （与 `lineage-build/los/kernel/samsung/universal7420/drivers/pci/host/` 同源）
- 原厂 DTS/时钟：`lineage-build/los/kernel/samsung/universal7420/arch/arm64/boot/dts/exynos7420.dtsi`（pcie1@3366）
  与 `drivers/clk/samsung/clk-exynos7420.c`

---

## 0. 结论先行

**总判定：PHY/电气作为“故障后持续失效的根因”被反驳；作为“数小时运行中某次短时 link-down 的触发器”目前没有正证据、也未排除。**
现场能钉死的是一件事：故障当刻 LTSSM 已经在 **Polling.Active（0x02）**，即链路不是停留在 L0 的一次普通错误恢复，而是**从 Detect 重新走了一遍链路训练**；随后它自己训回 L0，但控制器 DBI 从口永久全 1。链路的 PHY/PIPE 侧在重训后是通的；没有恢复的是控制器/包装层的内部状态。

| # | 子问题 | 判定 | 一句话依据 |
|---|---|---|---|
| 1 | 哪些事件会让 DWC LTSSM 进 Polling.Active？ | 已回答 | 进入 Detect→Polling 的路径：PERST/热复位/关 LTSSM/链路伙伴电气空闲（sustained loss）；DWC 枚举 `0x02=POLL_ACTIVE`；surprise-down 从 L0 经 Recovery 超时到 Detect 约 96 ms（外部 DWC 平台文档/补丁），故 Polling 不是微秒级抖动能达到的 |
| 2 | mainline 是否漏了原厂 7420 PHY 初始化步骤？ | **未发现漏项** | 26+41 个 PHY 配置字与 vendor CAL **逐字一致**（程序比对 0 差异）；7420 专属的 SYSREG/PCS/PMA/CMN_RST、PMU、PHY power-down、L1_BUG_FIX、APP_REQ_EXIT_L1_MODE、LTSSM_ENABLE 全部在；`PCIE_L1SUB_CM_CON`/`PCIE_PHY_GLOBAL_RESET bit5` 是 **5433-only**，7420 不能套。唯一实质差异是 PHY TX/RX symbol clock 的使能顺序（vendor 在 PHY 配置之后开，mainline 提前开），无证据与随机掉链相关 |
| 3 | 未定义 ELBI 位能反推 PHY 状态吗？ | **不能命名，只能给约束** | `IRQ_SPECIAL[2]` 是唯一有公开定义的位（LINK_DOWN）；bit3/4/5/17/18、`PULSE[8]`、`EN_SPECIAL[0]` 在 vendor 头/DWC/mainline 均无定义。`bit18` 是唯一“故障后回 L0 仍不恢复”的健康位，支持“控制器内部状态未复位→DBI 卡死”（H-A），但它不专属 PHY。ELBI `0x070=0x08000410` 与 DWC `PORT_LINK_DEBUG1` 一致（LINK_UP=1、TRAINING=0），`0x074` 低 5 位=0x11(L0)，core 视角链路是活的 |
| 4 | 历史有没有“link 掉了又回 L0”？ | **有（间接）** | 12-11 #15/#16、12-12、12-13 #17 故障后的快照都是：`IRQ_SPECIAL=0x2003c`（含 bit2 LINK_DOWN）+ LTSSM=0x11(L0) + DBI 全 1；即“掉过链、又训回 L0、DBI 没回来”的终态。此前没有任何记录抓到 Polling.Active 瞬间（IRQ 没使能/没打日志）；#19 是第一次直接抓到 |
| 5 | Exynos7420 PCIe errata/已知问题 | **本地无“随机掉链”专属 errata；只找到 L1 workaround（两边都已开）** | 本地唯一有名的工作区是 `PCIE_L1_BUG_FIX_ENABLE(0x038)`；vendor 与 mainline 都写 1，故障态回读仍=1。外部同族 Exynos（GS101/Zuma，非 7420）有“PHY TX FIFO 的 PLL 时钟门控导致 WiFi link down”的修法（Zuma PHY `0x1350 bit0`），但 7420 PHY 映射不同，`0x1350` 超出 7420 的 4KiB PHY 窗口，vendor 7420 CAL 也无此寄存器；只能作为低置信类比线索 |

**给 lead 的净值：**
1. `Polling.Active` 说明需要一次 **reset 级事件或持续 ≥ 数十 ms 的链路失效**；mainline 运行期没有任何写 `APP_LTSSM_ENABLE=0` / 拉 PERST / core reset / runtime PM 的代码路径（只有 probe/remove 与 `dw_pcie_host_deinit`；无 `.driver.pm`），所以从软件侧看，“我们自己把 LTSSM 关掉”基本排除。触发源更可能来自 **端点掉线/复位**（M 轴）、**板级/PHY 供电或参考时钟瞬态**（D/F/Q 轴）、或 **控制器内部一次未复位干净的事件**（H-G 共同诱因）。
2. mainline 的 7420 PHY 初始化本身没有可比得上的缺口，不建议先改 PHY 配置；优先级应低于“端点侧”与“高时间分辨率 LTSSM 路径捕获”。
3. 唯一值得排进实验的低成本 PHY 项：全 PHY 页健康基线 + 故障瞬间 1 kHz 级 LTSSM 路径 + 可控 LTSSM/PERST 强制重训（验证 H-A 与签名）。

---

## 1. Polling.Active 的含义与候选来源

### 1.1 DWC 代码/寄存器里的 LTSSM

- 本树 DWC 枚举直接对齐 `PORT_LINK_DEBUG0` bits[5:0]，`0x02 = DW_PCIE_LTSSM_POLL_ACTIVE`：
  `#19 树 drivers/pci/controller/dwc/pcie-designware.h:378-407`（0x0d~0x10 为 Recovery.*，0x11 为 L0）。
- `PORT_LINK_DEBUG0(0x728)` 低 6 位 = LTSSM；`dw_pcie_get_ltssm()` 默认就是读 DBI `0x728`
  （`pcie-designware.h:849-874`）；`dw_pcie_wait_for_link()` 对 Detect/Polling 的解释：
  Detect.Quiet/Active = “Device not found”，Polling.Active/Compliance = “Device found, but not active”
  （`pcie-designware.c:769-819`）。→ DWC 把 Polling.Active 当作**已经检测到接收端、开始训练但尚未完成**的状态。
- `PORT_LINK_DEBUG1(0x72c)`：bit4 = `LINK_UP`（LTSSM reports PHY link up），bit29 = `LINK_IN_TRAINING`
  （`pcie-designware.h:129-135`）。
- 本次现场 ELBI 侧带 `0x070 = 0x08000410` 与健康 DBI `PORT_LINK_DEBUG1` 同值，原厂把 ELBI `0x074` 打印为
  `LTSSM`、`0x070` 打印为 `LTSSM_H`（vendor `ref-TeamNexus-pci-exynos.c:2013-2025`）。故障后/本次复核：
  `0x070=0x08000410`（LINK_UP=1、TRAINING=0），`0x074` 低 5 位 `0x11`(L0)。
  → **重训完成后，core 视角的 PHY/PIPE 链路是 up 的、不在训练中**。
- mainline 运行期没有 link-down 处理路径（无 linkdown workqueue/reset）；`start_link` 只在 probe/resume 调
  （`pcie-designware-host.c:655-667`），`stop_link` 只在 error/remove 调（`:683-686,716`）；
  `exynos7420_pcie_driver` 没有 `.driver.pm`（src `:908-916`），故通用 DWC resume 也不会跑。
  `exynos7420_pcie_stop_link()` 是唯一运行期可写 `0x02c=0` 的实现（src `:325-330`），#19 全树调用点只有 remove/出错路径。

### 1.2 为什么“Polling.Active”不是普通一次小毛刺

PCIe LTSSM 中，Polling.* 只能从 Detect.* 进入（或复位/关 LTSSM 后重新开始）；L0 遇到普通错误先走 Recovery.*，
训练成功直接回 L0，**不会经过 Polling**。只有：
- 基本复位（PERST#）、热复位、LTSSM disable/enable、core reset 一类**显式复位**；或
- 链路伙伴消失/持续收不到对端，Recovery 超时后跌回 Detect，再重新 Detect→Polling

才会看到 Polling.Active。外部同族 DWC 平台（Tegra194）的补丁给出了 surprise-down 的量级：
“L0 -> Recovery.RcvrLock -> Recovery.RcvrSpeed -> Gen1 Recovery.RcvrLock -> Detect；Recovery.RcvrLock /
RcvrSpeed 超时分别为 24 ms / 48 ms，L0 到 Detect 约 96 ms”（[LKML V5,02/13](https://lore.kernel.org/linux-devicetree/20260208180746.2024338-3-mmaddireddy@nvidia.com/)）。
这个 96 ms 是 Tegra 平台的恢复时间常数，不是 7420 的寄存器值；但它说明**能掉到 Detect/Polling 的失效至少是几十毫秒级或一次复位，而不是纳秒/微秒级信号抖动**。

### 1.3 候选事件矩阵（7420 WiFi ch1）

| 候选 | 机制 | 本平台路径/证据 | 判定 |
|---|---|---|---|
| PERST# 被拉低 | 外部基本复位→Detect→Polling | mainline 只在 probe/host_init 释放一次（`gpiod_set_value(perst,0)`，src `:611`）和 remove 拉低（`:894`）；运行期无调用；PERST 是 `gpg2-0` GPIO（DTS `:1548`），由驱动独占。vendor ch1 还有 `pcie_reset` pinctrl（`gpg2-2`，`lineage-build/.../exynos7420-pinctrl.dtsi:832`）仅在 `exynos_pcie_reset()` 里打 20 µs 脉冲，mainline ch1 未定义该 state、也没执行——但那是**恢复路径**差异，不是稳态初始化 | 无软件路径；GPIO/pinctrl 被别处改写的证据为零。**低概率**（需查是否有外部硬件或 pinctrl 误配） |
| APP_LTSSM_ENABLE 0→1 | 关 LTSSM 再开 | mainline 只有 `start_link/stop_link`，运行期不调 stop_link；sentry 是只读；#19 link_event 只清 EN_LEVEL bit4 + 打日志 | **反驳**（软件） |
| PERST/热复位/core reset 由硬件/未知写引起 | 同上 | ELBI 0x01c/0x020/0x024/0x028 等在 7420 vendor 头里不是 5433 的 core-reset 语义，vendor 7420 从不写；mainline 也不写；无写监视数据 | **未定但无证据** |
| 端点失联：BCM4358 内部复位/掉电/固件复位/时钟丢失 | EP 发端消失→RC 侧 receiver 检测电气空闲→Recovery 超时→Detect→Polling；EP 恢复后重新训练回 L0 | 本平台停机后 DBI 全 1 而 LTSSM 回 L0、端点没有重新枚举（brcmf 仍以为连着）。若 EP 只是短暂掉链/复位，可符合“掉→Polling→回 L0”。**M 轴（endpoint-firmware）负责**；本次无 EP 侧日志 | **最合理的候选之一，未定** |
| 主机 PHY 参考时钟/PLL/供电瞬态（数 ms~数十 ms） | PIPE/symbol clock 丢失→LTSSM 败退到 Detect→恢复后重训回 L0 | 故障后 PHY 67/67 配置字与 CAL 一致、PWR_CTRL bits[6:3]=0、block=4、pmu=1、phy_pcs=2、gates 全 f、TOPC PLL lock=1f、LTSSM 自回 L0。**没有可读的 PHY PLL-lock/ready 位/锁存**（vendor 7420 CAL/ELBI 均无；`PCIE_PHY_PLL_LOCKED` 是“PCIe Purple” 5433 寄存器，7420 phy+0x10 是配置字 0x90）。若确为短暂失锁，事后快照必然全正常 | **未定；无正证据** |
| 主机 PHY 模拟/信号完整性劣化（TX FIFO/PLL 时序、抖动、压降） | 同上；或只造成 Recovery 但仍可能超时落 Detect | 外部 GS101（非 7420）有 WiFi link-down 的 PHY `0x1350 bit0` TX FIFO/PLL 门控修法；7420 vendor CAL 未触及该地址且超出 4KiB PHY 窗口，无法直接对应 | **未定；低置信类比** |
| ASPM L1/L1SS 进出失败 | 进入 L1→退出超时→Recovery→Detect→Polling | 健康配置 `LnkCtl ASPM Disabled`、ClockPM-、L1SubCtl1 全关（G 文档 §5）；mainline 不实现 L1SS，vendor 只是额外在低吞吐时启用 L1SS；`L1_BUG_FIX_ENABLE` 两边都=1，故障回读 0x038=1 | **基本排除**（软件未使能 L1/L1SS） |
| 共享 CMU_FSYS1 / 24 MHz 参考 / 电源域瞬态 | 同时打掉 PCIe 与 USB 的 PHY/时钟 | Q 轴新线索：link-down 后 0.71 s USB gadget 断开（手机 dmesg 2537.504736 `dwc3 ... not queued to ep1in`），两者同属 CMU_FSYS1；但方向/因果未定，且若是公共 fin_pll 丢失，范围会更大 | **未定，交 Q/D/F 轴交叉验证**；不能据此断言 PHY 根因 |

### 1.4 本次能定位到的时间窗

- 最后一次 DBI 成功读结束于 uptime 2536.097674 s（J 轴）；sentry 最后一条健康帧
  22:29:44.050（host 墙钟）`ep=43e914e4`、`lnk=...0x11`、`phy0..3=90/1/e0/0`。
- 2536.793447 s link event：`link=0xc4a4a02`→低 5 位 0x02；`special=0x14`（bit2+bit4）；`level=0x0`；
  `dstate=0`；`ltssm_en=1`（`INC/dmesg.txt:11344`）。
- 2537.2599 s 第一次 DBI 全 1（ATU 读 2083 ns 返回 ffffffff，J 轴）；2537.5047 s USB gadget 报错；
  2550.86 s 快照 LTSSM 已回 L0、DBI 仍全 1。
- 结论：**“最后健康 DBI（2536.10）→ 首次全 1（2537.26）”之间有 1.16 s 的观察空白，事件当时只抓到 Polling.Active 一个瞬间**；
  无法从现有 1 Hz 采样区分“先 DBI 死再 link-down”还是“先 link-down 再 DBI 死”（H-G 未定）。

---

## 2. mainline vs 原厂 7420 PHY 初始化逐条对照

### 2.1 先分清 5433-only 与 7420 专属

任务里点名的几个“可能漏掉”的项，原厂代码里实际是 `if (soc_is_exynos5433())` 分支，**不适用于 7420**：

| 原厂项 | 原厂位置 | 适用 SoC | 7420 上的实际对应 |
|---|---|---|---|
| `PCIE_L1SUB_CM_CON` bit0（refclk gating） | `ref-TeamNexus-pci-exynos.c:641-644`、`1212-1215` | **仅 5433**（在 `if (soc_is_exynos5433())` 内） | 7420 的 `block` 是 4 字节 SYSREG 寄存器 `0x1005265c`（DTS `:1529`），没有 `0x1010` 映射；7420 用 ELBI `0x0f4`(APP_REQ_EXIT_L1_MODE) 控制 L1 exit 模式 |
| `PCIE_PHY_GLOBAL_RESET` bit5（APP_REQ_EXIT_L1_MODE） | `ref:636-639`、`1207-1210` | **仅 5433** | 7420 对应 ELBI `0x0f4=1`，原厂在 `:645-650` 的 7420 分支写的就是它；mainline `:619` 同样写 1 |
| `PCIE_PHY_COMMON_RESET` / `PCIE_PHY_MAC_RESET` | `ref:544-608` | **仅 5433**（`#if defined(CONFIG_SOC_EXYNOS5433)`） | 7420 改用 ELBI `0x130/0x134`（PCS_G_RST/PMA_INIT_RST）+ SYSREG `block` bit7 CMN_RST；两边一致 |
| `PCIE_PHY_PLL_LOCKED 0x010` | vendor 头 `pci-exynos.h:125`（“PCIe Purple registers”） | 5433/通用 PHY 头，**7420 未使用** | 7420 `phy+0x10` 是 CAL cmn[4]=0x90 配置字；7420 无 PLL-lock 状态位 |
| `PCIE_ELBI_SLV_AWMISC/ARMISC` bit21 侧带 DBI 模式 | `ref:305-322`、`503-533` | **仅 5433** 的 DBI 访问方式 | 7420 用 APP_REQ_EXIT_L1/EXIT_L1_MODE 握手（`ref:845-851`、`:865-871`）；mainline `:218-258` 同样 |
| `PCIE_L1_BUG_FIX_ENABLE 0x038` | vendor `ref:303`、`:654` | **7420（及 5433）** | mainline `:649` 写 1；故障态回读 0x038=1 |
| `PCIE_APP_REQ_EXIT_L1_MODE 0x0f4` | vendor `ref:647`（7420） | **7420** | mainline `:619` 写 1；DBI 握手 `:218-229` 与原厂 `:845-851` 一致 |
| `CORE_RESETN_DISABLE 0x0f0` | vendor `ref:648`（7420） | **7420** | mainline `:620` 写 1；故障态回读 0x0f0=1 |
| ch0 PHY RxElecIdle（PHY `0x4a/0x5c`） | `ref:262-272`、`:313-317` | **仅 7420 ch0（modem）**；ch1 不适用 | mainline `:309-316`/`:639-647` 也只对 ch0 做；WiFi ch1 不涉及 |

### 2.2 逐条对照表（7420 专属 PHY 初始化，ch1）

| 步骤/寄存器 | 原厂 7420（vendor） | mainline | 判定 |
|---|---|---|---|
| 参考时钟/门控 | `exynos_pcie_clock_enable` 准备 10 个 pcie_clks；`ref_clock_enable` 持第 10 个（ch1 只 `clk_prepare_enable`）；另有 2 个 phy_clks（tx0/rx0）在 PHY 配置之后开 | `devm_clk_bulk_get_optional_enable` 持 3 个 fixed-clock 桩（aclk/sclk_phy/sclk_phy_26m）；`gates_set(true)` 直接写 5 个 CMU 门寄存器，掩码覆盖全部 ch1 时钟 | 等价（固定桩+直接门控，D 轴已核）；见 §2.3 |
| SYSREG `0x1005265c` bits[5:4] 清 0（refclk 选源） | CAL `:26` | `:507-508` | 一致 |
| SYSREG bits[3:2]=01（PHY_CTRL） | CAL `:27` | `:509-511` | 一致 |
| ELBI `0x130` PCS_G_RST 1→0（10+10 µs） | CAL `:29-33` | `:514-518` | 一致 |
| ELBI `0x134` PMA_INIT_RST 1→0（10+10 µs） | CAL `:35-39` | `:520-523` | 一致 |
| PHY common 26 字 | CAL `:17-19,41-43` | `:485-489,525-527` | **逐字一致（程序比对 0 差异）** |
| PHY trsv 41 字（0xc0..0x160） | CAL `:20-23,45-47` | `:491-496,529-531` | **逐字一致** |
| PHY PCS `0x156f00e4=2` | CAL `:49` | `:533-534` | 一致 |
| SYSREG bit7 CMN_RST 0→1→0（20 µs） | CAL `:51-55` | `:536-545` | 一致 |
| PHY PWR_CTRL `0x15*4` bits[6:3] 清、PMA 0x4e=0、0x4f=0 | 上电 `ref:1342-1347` | `:464-479` 的 `all_power_down(false)` | 一致 |
| PMU `0x105c071c` bit0=1 | `ref:1333` | `:449-462` 上电调用 `:844` | 一致 |
| PHY 全页掉电（power-down 反向） | `ref:1476-1480` | `:464-479` 的 `true`（remove/错误路径） | 一致 |
| WL_EN / PERST 时序 | 驱动外 dhd 先拉 WL_EN，再 `exynos_pcie_poweron`；PERST 释放后 18-20 ms | `wl-en` 高+`msleep(100)`，`perst` 释放后 `usleep_range(20000,22000)`（`:840-843,611-616`） | 等价（WL_EN 时序略有余量） |
| ELBI `0x038` L1_BUG_FIX=1 | `ref:303,654` | `:649` | 一致 |
| ELBI `0x02c` LTSSM_ENABLE=1 | `ref:668` | start_link `:318-320` | 一致 |
| ELBI `0x0f4`=1 / `0x0f0`=1 / CMU QCH bit0=1 | `ref:647-649` | `:619-623` | 一致 |
| DBI 访问握手 `0x040=1,0x0f4=0`→访问→`0x0f4=1,0x040=0` | `ref:845-851,865-871` | `:218-258` | 一致 |
| PHY TX/RX symbol clock 使能时机 | `assert_phy_reset()` 内：先 `phy_config()`，后 `phy_clock_enable(pp,1)`（`ref:610-611` + `pci-exynos7420.c:97-111`） | `gates_set(true)` 在 probe 一开始就开了 SCLK12 bit8/12（`:430-444`、SCLK12 mask `:102`），PHY 配置时这些时钟已在跑 | **顺序差异（非缺失）**；见 §2.3 |
| 运行期 PM / PME turn-off / suspend-resume | 有 `exynos_pcie_send_pme_turn_off`（改 PHY 0x15/0x4e/0x4f/0x3f/0x5c/0x4a）、`poweroff/poweron`、`.pm`（`ref:1195-1241,1313-1494,1496-1596`） | **完全没有** `.pm`/PME/resume；运行期从不改 PHY/PERST/LTSSM | 功能缺失但不会被调用；不是这些随机掉链的触发（若采用恢复方案需另做，L 轴） |
| 运行期 L1SS 动态开关（吞吐阈值 notifier） | `ref:140-182`、`dw_pcie_config_l1ss` | mainline 不配置 L1SS；健康态 ASPM/L1SS 全关（G 文档） | 差异；mainline 更保守（少进入 L1），不是掉链原因 |
| ch1 `pcie_reset` pinctrl（`gpg2-2`，func2，20 µs 脉冲） | vendor `exynos_pcie_reset()` 对 7420 两款 ch 都做（`ref:282-292`）；vendor DTS pcie1 pinctrl-names `"default","pcie_reset"`（`exynos7420.dtsi:3366` 起） | mainline DTS ch1 只有 `pinctrl-0`/default，无 `pcie_reset`；host_init 仅 ch0 做 pinctrl 脉冲（`:603-608`） | **仅恢复路径缺失**；初次 bring-up/稳态不调；非本次初始化缺口 |

### 2.3 时钟映射核对（证明 mainline 没漏 ch1 PHY 时钟）

原厂 7420 ch1 的 12 个命名时钟（`pci-exynos7420.c:30-43`）→ CMU_FSYS1 门位（`clk-exynos7420.c:2733-2800`）。mainline 的 5 个掩码（src `:95-103`）逐项覆盖：

| vendor 时钟名 | 门寄存器/位 | mainline 掩码 |
|---|---|---|
| `aclk_xiu_wifi1x` | ACLK bit24 | ✔ |
| `aclk_ahb2axi_pcie_wifi1` | ACLK bit13 | ✔ |
| `aclk_pcie_wifi1_mstr_aclk` | ACLK bit12 | ✔ |
| `aclk_pcie_wifi1_slv_aclk` | ACLK bit11 | ✔ |
| `aclk_pcie_wifi1_dbi_aclk` | ACLK bit10 | ✔ |
| `aclk_combo_phy_pcs_pclk_wifi1` | ACLK bit9 | ✔ |
| `pclk_async_combo_phy_wifi1` | PCLK bit22 | ✔ |
| `sclk_pcie_link_wifi1_gated` | SCLK11 bit0 | ✔ |
| `sclk_combo_phy_wifi1_26m_gated` | SCLK13 bit28 | ✔ |
| `sclk_phy_fsys1_gated`（refclk） | SCLK11 bit16 | ✔ |
| `phyclk_pcie_wifi1_tx0_gated` | SCLK12 bit12 | ✔ |
| `phyclk_pcie_wifi1_rx0_gated` | SCLK12 bit8 | ✔ |

mainline 掩码还额外打开了 vendor 未列入 pcie_clks 的 TLX400/BTS 内部门（ACLK bits 17/20/21、PCLK bits 26/28/29/31、SCLK11 bits 8/12），全部属于 wifi1（`clk-exynos7420.c:2735-2742,2754-2763,2774-2777`）；
明确排除 UFS embedded 的 ACLK bit18 / PCLK bit27（src `:91-94` 注释）。**没有缺门控位。**

**唯一实质时序差异**：vendor 的 TX/RX symbol clocks（`phyclk_pcie_wifi1_tx0/rx0`）在 `exynos_pcie_phy_config()` **之后**才开；mainline 在 probe 开始就由 `gates_set(true)` 开了（`SCLK12 bits 12/8`）。该差异在之后几小时都稳定工作、故障态回读门控全 1、CAL 回读全对，**不足以解释随机 link-down**。可作为低优先级对照实验（§6-E5）验证“先配 PHY 后放 symbol clock”是否影响稳定性。

### 2.4 本次故障态只读复核（uptime 6214.97 s）

- PHY 窗口 `0x15630000` 的 26+41=67 个 CAL 配置字逐字回读：**mismatch = 0**（健康时 G 文档也是 0）。
- `phy+0x054(PWR_CTRL)=0x1`（bits[6:3]=0，非全掉电）；`phy+0x138(PMA_CTRL0)=0xe0`；`phy+0x13c(PMA_CTRL1)=0x0`。
- `phy_pcs(0x156f00e4)=0x2`；`block(0x1005265c)=0x4`；`pmu(0x105c071c)=0x1`。
- ELBI：`0x000=0x100`、`0x004=0x18`、`0x008=0x20038`、`0x010=0x2`、`0x014=0x1`、`0x02c=1`、`0x038=1`、`0x040=0`、`0x070=0x08000410`、`0x074=0x03b52c11`（低5位 0x11=L0）、`0x088=0`、`0x0f0=1`、`0x0f4=1`、`0x11c=0`、`0x120=0`、`0x130=0`、`0x134=0`、`0x01c=0x00100101`、`0x07c=1`、`0x084=0x00c00080`。
- 另发现 PHY 页未配置区非零：`0x68-0xbc` 多为 `0xff`（`0x78=0x3a,0x7c=0xb`），`0x164=0xf,0x168=0xe,0x16c=0x3,0x170=0x4,0x174=0xe8,0x178=0x1a`，其后多为 `0xff`。这些不在 vendor CAL 表内、无任何定义；**没有健康基线不能解读**（见 §3.3/§6-E1）。

### 2.5 第 2 节结论

**没有发现任何“原厂 7420 PHY 初始化有、mainline 漏掉”的寄存器/步骤。** 26+41 配置字逐字相同；所有 7420 专属控制（SYSREG/PCS/PMA/CMN_RST、PMU、power-down、L1_BUG_FIX、EXIT_L1_MODE、LTSSM enable）齐全；`L1SUB_CM_CON`/`PHY_GLOBAL_RESET bit5` 属于 5433，被正确排除。唯一初始化顺序差异是 PHY symbol clock 使能时机；其余差异是运行期 PM/L1SS/恢复路径（vendor 有、mainline 无），不影响“为什么某时刻 link 会掉”的上游触发，但影响“掉了之后能不能恢复”（L 轴）。

---

## 3. 未定义 ELBI 位/新寄存器能不能反推 PHY 状态

### 3.1 `IRQ_SPECIAL` / `IRQ_PULSE` / `IRQ_EN_SPECIAL`

观察（来自 I 轴 + 本次复核）：
- `IRQ_SPECIAL`：健康 `0x60000`（bit17/18）；2536.793 掉链瞬间 `0x14`（bit2+bit4）；约 1 s 后 `0x20038`（bit3/4/5/17，**bit18=0**）。
- `IRQ_PULSE`：健康 0→故障 `0x100`（bit8）；`IRQ_EN_SPECIAL`：0→1（bit0）。
- `bit2`：唯一有公开定义的位——vendor/mainline 均用 `IRQ_SPECIAL bit2 = LINK_DOWN`（mainline `:72`、`:565`；vendor `:711`）。
- 其余位在以下四处均**无定义**：TeamNexus 7420 `pci-exynos.h`（只有 IRQ_INTA..D、RADM_PM_TO_ACK、MSI_ENABLE、LINKDOWN_ENABLE）、DWC `pcie-designware.h`（不含 ELBI）、mainline Exynos5433 `pci-exynos.c`（ELBI 布局不同）、本树 `pci-exynos7420.c`。后者的 SPECIAL 只定义了 bit2。
- `bit17`：健康 1 → 掉链瞬间 0 → 重训回 L0 后回 1，表现像**电平状态**。
- `bit18`：健康 1 → 掉链瞬间 0 → **回 L0 后仍 0**（40 min 后、本次 uptime 6214 仍 0）。它是全指纹里**唯一持续缺失的健康位**。这只说明“存在某个控制器/包装层状态，链路重训(L0)不能把它复位”，**不能命名，也不能从它判 PHY**；反而与 H-A（控制器内部状态未复位、DBI 卡死）更自洽。
- `bit3/4/5`：都是 link-down/重训序列中出现的事件/状态位，非 PHY 专属；`PULSE[8]`、`EN_SPECIAL[0]` 同理。I 轴已证明 `EN_SPECIAL[0]` 没有软件写 1 路径（要视为硬件置位的工作假设）。

### 3.2 新发现 ELBI 寄存器

- **`0x070 = 0x08000410`**：与健康 DBI `PORT_LINK_DEBUG1(0x72c)` 同值；bit4 `LINK_UP=1`、bit29 `LINK_IN_TRAINING=0`；vendor 称 `LTSSM_H`（`ref:2013-2025`）。**这是“重训后 PHY/PIPE 侧链路已 up”的最强证据之一。**
- **`0x074 = ...11`**：低 5 位 L0（LTSSM）；vendor 直接称 `LTSSM`。
- **`0x01c = 0x00100101`**：mainline Exynos5433 驱动把 `0x01c` 定义为 `PCIE_CORE_RESET`，bit0=`CORE_RESET_ENABLE`（`pci-exynos.c:40-41`，reset 流程 `:96-120`）；但 7420 vendor 头把它定义为 `PCIE_BUS_NUM 0x01c`（`pci-exynos.h:100`），vendor 7420 代码**从不使用**。因此**不能直接把 5433 语义套到 7420**。若按 5433 语义读，bit0=1 是“未复位/正常”（deassert），bit8/bit20 仍未知。记为未定，留健康基线。
- **`0x07c = 1`、`0x084 = 0x00c00080`**：在 vendor 头、mainline 5433/7420、DWC 头里都无定义；不能命名。注意不要和 PHY 偏移 0x084（`phy+0x84=0xffffffff`）混淆。
- **`0x020/0x024/0x028` = 0**：vendor 7420 头里分别是 `PCIE_RADM_MSG_LTR`、`PCIE_APP_LTR_LATENCY`、`PCIE_APP_INIT_RESET`，vendor 7420 也未写；不能套 5433 的 STICKY/NONSTICKY 复位语义。

**结论**：这些位能证明“硬件确实经历了一次 link-down 并留下结构化状态”，但对“PHY/PLL/供电 vs 端点 vs 控制器内部”的区分力为零；唯一有区分力的是 `0x070/0x074` 显示重训后链路已 up，以及 `bit18` 持续缺失提示控制器内部状态未恢复。

### 3.3 PHY 页未配置区的非零字（线索，不是结论）

本次只读扫描 PHY `0x000-0x1fc`（256 字），除 67 个 CAL 字外还有非零：
`0x68-0xbc` 多数 `0xff`（例外 `0x78=0x3a,0x7c=0xb`）；`0x164=0xf,0x168=0xe,0x16c=0x3,0x170=0x4,0x174=0xe8,0x178=0x1a`；其余 `0xff`。
- 这些可能包含 PLL/PHY 状态、保留位或未文档化校准结果；vendor 7420 CAL 不写它们，也没有名字。
- **没有健康基线，无法判断异常与否**。下一步必须抓健康 boot 的同一区间（§6-E1）。若其中存在随 link 状态变化的位，可作为后续的 PHY 状态监测候选；现在不能命名，也不能拿它做根因判断。

---

## 4. 历史故障记录

### 4.1 “link 掉了又回 L0”的历史证据（终态层面）

| 时间/内核 | 故障后快照 | 出处 | 说明 |
|---|---|---|---|
| 2026-12-11 #15/#16 | `IRQ_SPECIAL=0x2003c`（含 bit2）、LTSSM=0x11(L0)、DSTATE=0、PMU/QCH=1、DBI/根端口全 1 | `docs/WiFi第二次失联-静默断链取证-20261211.md:303,528,570,613,686,791` | 报告四.7 已更正：“不是没有信号，是 IRQ_LEVEL[4] 确实锁存 link-down，但驱动没读；IRQ_SPECIAL[2] 可区分”；**快照已回到 L0** |
| 2026-12-12 | `pulse=0x200100`、`special=0x2003c`、`en_special=1`、`level=0x18` | `src/linux-7.4-rc5-g9209-camera-build/camera-incident-20261212-1812/observers.log:12`（I 轴引用） | 同样 LINK_DOWN 已锁存、链路状态位在健康值；未抓到瞬间 |
| 2026-12-13 #17 | `special=0x2003c`、`en_special=1`、`pulse=0x100`、`level=0x18`、`link=0x3b01f11`（低5位 L0）、`dstate=0` | `kernel.jsonl.gz` t≈6586.208 s（I/G 轴引用） | **无 link-event 日志**：`IRQ_EN_LEVEL=2`（bit4 linkdown 未使能），驱动也不读；但快照已是 L0 + LINK_DOWN 锁存 |
| 2026-12-14 #19 | 2536.793447 link event `special=0x14`、`link=0xc4a4a02`（0x02 Polling.Active）；约 1 s 后 L0；DBI 全 1 | `INC/dmesg.txt:11344-11348`；`samples2.log:3405-3407` | **唯一抓到 Polling.Active 瞬间**；终态与历次一致 |

### 4.2 其他历史相关结论

- 历史上第一次“时钟 enable_count=0 → No clock → LTSSM 训练失败”的故障型（见 `docs/WiFi掉线根治-时钟与MSI双修复-20261110.md:15`）与本次不同：那次是 **link 起不来/持续坏**，本次是 **link 起来过几小时、掉到 Polling、又自回 L0**。不要把“refclk 被门控”旧故障型直接套到本次。
- K/E 轴已统计历史 uptime 无周期/无负载相关；本轴从“Polling 必须来自 Detect/复位路径”补充：若每次故障都是这种签名，那么每次都至少是一次“几十 ms 级的链路失效或复位”，不是短时毛刺。

---

## 5. Exynos 7420 PCIe errata / 已知问题

### 5.1 本地能找到的

1. **`PCIE_L1_BUG_FIX_ENABLE (0x038)`**：vendor 在 init/reset 写 1（`ref:303,654`），mainline 写 1（src `:649`），故障态回读 `0x038=1`。这是唯一有“BUG_FIX”字样的硅工作区，但代码没有注释它具体修什么；两边都已启用，**不是 mainline 漏项**。
2. **ch0 RxElecIdle 工作区**（PHY `0x4a*4/0x5c*4`，写 0xDF/0x54 后回滚）：vendor 仅 7420 ch0（modem），`ref:262-272,313-317`；mainline 仅在 ch0 做（src `:309-316,639-647`）。**不适用于 WiFi ch1**，不是漏项。
3. 本地 docs/`git log`/vendor 源里没有找到“Exynos7420 PCIe 随机 link-down”的专属 errata；vendor `pci-exynos.h` 里那批 `PCIE_PHY_*` 通用 PHY 宏（PLL_LOCKED 等）未被 7420 驱动使用。

### 5.2 外部同族 Exynos（不同 PHY，不可直接套）

- Google `kernel/google-modules/soc/gs`（Zuma/GS101 等，非 7420）提交 **`pcie: exynos: improve the TX stability`**
  `cbf9e1a0b31b41dd668839c98d7e2d0e41e2e3fc`（2023-07，作者 Kyounghye Yun/Samsung）：
  “This fixes the PCIe link down issues seen on the WIFI interface... By setting **0x1350** to high, the analog (PLL) clock to TX FIFO can be gated, until the PLL becomes stable... default setting is low... could cause instabilities in the TX data, which could result in PCIe link down.”
  Diff 改的是 `pcie-exynos-zuma-rc-cal.c`：`val = readl(phy_base_regs + 0x1350); val |= 0x1; writel(...)`。
  - **与本板的差距**：这是 Zuma 的 PHY 映射；7420 PHY 窗口只有 4 KiB（`0x15630000` 长度 `0x1000`），`0x1350` 超出本板 `phy` 资源范围；7420 vendor CAL（26+41 字）也不写它。**不能直接给 7420 加这个写**。
  - 价值：说明“Exynos PCIe 的 PHY TX FIFO/ PLL 时钟门控时序可导致 WiFi 接口 link-down”是**同族器件的真实故障类别**；若 7420 combo PHY 存在同类未文档化控制位，理论上也可能表现为随机掉链，但目前**没有 7420 证据**，优先级低。
- 其他同族提交（仅作背景）：`pcie: exynos: reset ATU flag as CPL timeout and dislink`（28b146d6）、`remove completion timeout recovery`（94df6780）、`enable DBI L1 exit disable option`（6376ff3b）——都针对更新 Exynos 的 link-down/CPL 恢复和 DBI-L1 行为，不能套 7420 寄存器；仅说明 Exynos PCIe 的 link-down 恢复是已知需要专门处理的路径。

---

## 6. 实验建议（只写方案，未执行）

### E1（只读；需重启，另批）：健康 boot 全 PHY/ELBI 基线对照

- **目的**：给 §3.2/§3.3 的未知位/未配置 PHY 字建立健康基线，判断 `bit18`、`0x01c`、`0x07c`、`0x084`、PHY `0x68-0xbc/0x164-0x178` 是否正常值可命名。
- **变量/对照**：变量 = boot（故障态 vs 新健康 boot）；对照 = 同一块板、同一内核/DTB、同一只读脚本。
- **方法（零写入）**：重启后（在 WiFi link up、空闲 ≥10 s 时）用 root `python3` + `/dev/mem O_RDONLY|O_SYNC` + `mmap(PROT_READ)`：
  1. dump ELBI `0x000-0x1fc` 全 256 字（重点 0x000/0x004/0x008/0x00c/0x010/0x014/0x01c/0x020/0x024/0x028/0x02c/0x038/0x070/0x074/0x07c/0x084/0x0f0/0x0f4/0x130/0x134）；
  2. dump PHY 页 `0x15630000+0x000..0x1fc` 全 256 字；
  3. 读 `block=0x1005265c`、`pmu=0x105c071c`、`phy_pcs=0x156f00e4`、`gates` 5 字；
  4. 重复 3 次、间隔 1 s，落盘 JSON，标注 uptime/负载。
- **成功/判据**：
  - `phy` 页 67 个 CAL 字应 0 差异；未配置区若与故障态不同→ 该字是随 link/状态变化的候选（再结合状态变化归因）；若完全相同→这些字不提供额外信息，故障态 PHY 与健康在页内无可观测差异。
  - ELBI `bit18` 健康应为 1，`0x01c/0x07c/0x084` 有稳定基线；若健康 `0x07c` 也是 1、`0x084` 也是 0x00c00080，则它们只是静态配置/保留位。
- **耗时**：重启 + 10 min；需单独批准（当前禁止重启）。
- **回滚**：纯只读，无。

### E2（只读；无需新内核，可在下一 boot 直接跑）：1 kHz 级 LTSSM 路径 + 候选状态捕获

- **目的**：抓住下一次 link-down 的**状态序列**，区分“L0→Recovery→Detect→Polling”（surprise down，支持端点/PHY 瞬时失联）与“L0 直接跳 Detect/Polling”（复位/LTSSM 禁用类）；并看候选 PHY 状态字是否同步变化。
- **变量/对照**：变量 = 是否发生故障；对照 = 同一 boot 的故障前基线；与 O 轴协调采样副作用（只读 `/dev/mem`，无 sysfs config 读取，避免驱动 DBI 握手）。
- **方法**：用户态线程（CPU 绑核、`SCHED_FIFO` 可选）：
  - 1 kHz 读 `ELBI 0x074`（取低 5 位）和 `0x008`（bit2）、`0x004`；读 `0x070`；
  - 100 Hz 读候选 PHY 字 `phy+0x78/0x7c/0x164..0x178` 以及 `ELBI 0x01c/0x07c/0x084/0x014`；
  - 环形缓冲最近 10 s（10k 帧）；触发条件：`0x074 & 0x1f != 0x11` 或 `0x008 & BIT(2)`；触发后继续记录 2 s 再落盘（目标：下一故障）。
  - 预计每帧 5-8 次 MMIO 读（~几 µs），总 CPU 占比极小；但仍需 O 轴评估。
- **成功/判据**：
  - 看到 `0x11 → 0x0d..0x10（Recovery）` 并持续数十 ms → 普通 error recovery/失联；再看到 `0x00..0x06（Detect）→0x02..（Polling）` → 证实是超时跌落到 Detect 再重训（不是一次单纯 Recovery），支持“链路伙伴/PHY 信号中断 ≥~100 ms”或复位；
  - 直接从 `0x11` 在 ≤1 ms 内变成 Detect/Polling 且在 `0x02c`、GPIO(PERST) 无变化 → 像内部 reset/LTSSM 被关（查 core/PERST 侧）；若同时 `0x02c` 读回 0 → 有未审计的软件/硬件写；
  - 候选 PHY 字在 onset 前后若同步变化 → 找到 PHY 状态观测点；若无变化 → 这些字对本次无区分力；
  - 若 1 kHz 仍只看到单个 Polling 帧（跳变在 1 ms 内），说明更接近复位而非 96 ms 超时。
- **耗时**：需一次 boot 并长跑（小时~天，等故障）；不影响正常使用。
- **风险/回滚**：只读；不需回滚。注意 1 kHz 采样本身是否影响故障由 O 轴评估；若不允许高频率，降至 100 Hz。

### E3（需单独批准；破坏性但可恢复，仅健康 boot）：可控强制重训测试（验证 H-A 与签名）

- **目的**：在健康 boot 上人为制造一次 LTSSM 重训/复位，观察是否复现 `DBI 全 1`、`special=0x20038`、`bit18=0`，以及链路是否能自回 L0；从而判断“仅 link-down 是否足以卡死 DBI”，并给下次故障签名提供正例。
- **变量/对照**：变量 = 复位方式：A) ELBI `0x02c` 1→0→1（关/开 LTSSM）；B) PERST 脉冲（gpiod/ GPIO）；C) 仅 ELBI `0x040=1/0x0f4=0` 握手（对照，不应掉链）；对照 = 健康基线。每项在独立 boot/恢复后单次执行。
- **观测**：操作前后每 10 ms 读 `ELBI 0x074/0x070/0x008/0x014/0x02c`、DBI vendor ID（`/dev/mem` 直读 `0x157b0000`）、PHY 4 词/全页关键字、`block/pmu/phy_pcs/gates`；记录是否 L0 自回、DBI 是否恢复、是否需要整机复位/重新初始化 PHY。
- **成功/判据**：
  - 若 A 或 B 触发 `LTSSM=0x02`（Polling.Active）或 `L0→Polling→L0`，并且 DBI 变全 1、`special` 变为 0x2003c/0x20038、bit18 保持 0 → **link-down/复位本身足以造成本次的 DBI 卡死**（强支持 H-A），同时证明“PHY 配置本身没坏”；
  - 若强制重训后 DBI 仍可读、bit18 恢复 1 → 本次故障不是单纯 link-down 造成，需找共同诱因（H-G）；
  - 若 B（PERST）后端点配置丢失/无法恢复，记录恢复所需步骤供恢复方案（L 轴）。
- **耗时/风险**：30-60 min；会断 WiFi/可能需重启；**不在当前故障现场执行**，需新 boot/测试机窗口和备份。
- **回滚**：断电/重启；或按 L 轴控制器重初始化；执行前备份 DTB/Image/配置。

### E4（需外部仪器；另批）：PHY 参考时钟/供电/PERST 示波器测量

- **目的**：直接回答“故障瞬间 PHY 参考时钟（FSYS1 mux 实际 24 MHz）是否停/抖、PHY/PMU 供电轨是否跌落、PERST/WL_EN 是否毛刺”。这是软件寄存器无 lock 位、1 Hz 采样漏掉的模拟域。
- **变量/对照**：变量 = 故障复现 vs 健康空闲/打流；测量点：`mout_fsys1_phyclk_sel0`/PHY 参考时钟测试点（24/26 MHz）、`PMU 0x105c071c`/PHY 电源轨（原理图确认）、`gpg2-0` PERST、`gpf4-6` WL_EN、USB 参考/复位（与 Q 轴共享时）。
- **方法**：示波器高带宽探头，AC 耦合测供电轨纹波/跌落，设欠压/时钟丢失触发；逻辑分析仪测时钟频率/占空比/停振；同步记录 `ELBI 0x074`（用 GPIO/串口时间戳）或同时抓 1 kHz 采样日志（E2）；故障可用长跑/压力诱发。
- **成功/判据**：
  - 故障时参考时钟停/频偏或供电跌落/PERST 毛刺，且出现在 LTSSM 变化之前/同时 → **支持相应 PHY/电气/板级触发**；
  - 故障时 24 MHz、供电、PERST、WL_EN 全部稳定合规，而 ELBI 仍掉到 Polling/DBI 死 → **反驳主机 PHY/电气/PERST 触发**，把根因推向端点侧（M）或控制器内部（H-G）；
  - 同时证明 USB 断开是否与同一电压/时钟事件对齐（Q 轴）。
- **耗时/风险**：需拆机/接测试点，另批硬件工时；测量本身不改机。
- **回滚**：无（只测量）。

### E5（低优先级；需另批构建/重启）：对齐 vendor 的 PHY symbol clock 使能顺序

- **目的**：验证 §2.3 的顺序差异是否影响稳定性：在 `host_init` PHY 配置期间暂时清 `SCLK12 bit8/12`（tx0/rx0 symbol clocks），PHY 配置完成后再置 1；其余不变。
- **变量/对照**：变量 = 顺序对齐 vs 现 mainline；同内核/负载/时长对比。
- **观测/判据**：若对齐后长时间浸泡不再掉链 → 该时序差异有影响（但需多次复现统计）；若照样在相同随机分布掉链 → 与 PHY 初始化顺序无关。
- **风险/回滚**：需改驱动/刷机；仅在有故障复现能力时做；保留原镜像。
- **耗时**：构建+刷机+浸泡 ≥ 历史最长无故障间隔。

*(跨轴建议：M 轴查 BCM4358 固件/主机驱动是否能触发内部复位/掉链；Q 轴核 USB 断开与 PCIe 的时序方向；P 轴把 `0x01c/0x07c/0x084` 与全 PHY 页基线纳入 #20 的 linkdown 快照。)*

---

## 7. 证据清单（带出处）

| ID | 证据 | 出处 |
|---|---|---|
| N-E1 | 掉链瞬间 LTSSM = Polling.Active；4 个 PHY 字/门控/PMU 值 | `incident2.../dmesg.txt:11344-11348`；`samples2.log:3407`；`docs/.../I-elbi-bits.md` |
| N-E2 | DWC LTSSM 枚举/调试寄存器语义；Polling=检测到设备但未激活 | `#19 树 .../pcie-designware.h:378-407,129-135,849-874`；`pcie-designware.c:769-819` |
| N-E3 | mainline 无运行期 stop_link/PERST/reset/PM；runtime 仅 probe/remove | `src/.../pci-exynos7420.c:305-330,611,894,908-916`；`#19 树 pcie-designware-host.c:655-716`；vendor `ref-TeamNexus-pci-exynos.c:442-501,698-723`（linkdown 只通知/恢复） |
| N-E4 | mainline 7420 PHY CAL 与 vendor 逐字相同（26+41） | `src/.../pci-exynos7420.c:485-546`；`/tmp/exynos7420-mm/.../pci-exynos7420_cal.c:14-56`；本机程序比对 0 差异；故障态 67/67 回读（uptime 6214.97） |
| N-E5 | 5433-only 的 L1SUB_CM_CON / PHY_GLOBAL_RESET / COMMON/MAC reset / sideband DBI | vendor `ref-TeamNexus-pci-exynos.c:544-608,635-650,1206-1221`；vendor 头 `pci-exynos.h:119-127` |
| N-E6 | 7420 PHY/clock/power 初始化完整清单 | vendor `ref:251-416,1313-1494`；`pci-exynos7420.c:14-111`；vendor DTS `exynos7420.dtsi:3366`；mainline src `:449-546,610-660,799-845` |
| N-E7 | mainline 门控掩码覆盖 vendor ch1 全部 12 个时钟 | src `:90-103,405-444`；`lineage-build/.../clk-exynos7420.c:2733-2800` |
| N-E8 | PHY symbol clock 顺序差异（vendor 配 PHY 后开，mainline 开门控时已开） | vendor `ref:609-612` + `pci-exynos7420.c:97-111`；mainline src `:430-444,514-545` |
| N-E9 | ELBI `0x070=PORT_LINK_DEBUG1`（LINK_UP=1/TRAINING=0）；`0x074`=LTSSM；`0x070/0x074` 故障态/健康态同 | vendor `ref:2013-2025`；`#19` dmesg/`samples2.log`；本次只读复核 uptime 6214.97 |
| N-E10 | ELBI 未定义位/无 PHY PLL-lock 位；`bit18` 持续缺失 | `I-elbi-bits.md`（I 轴）；vendor `pci-exynos.h:86-117`；src `:42-72`；`G-phy-power.md:§1.2`；本次复核 `0x20038`、`0x01c/0x07c/0x084` |
| N-E11 | 历史故障均为 LTSSM=L0 + IRQ_SPECIAL bit2 锁存 + DBI 全 1 的终态 | `docs/WiFi第二次失联-静默断链取证-20261211.md:143-162,303,528,570,613,686,791`；`SM-G9209-WiFi失联-内核19现场捕捉-20261214.md:53`；`I-elbi-bits.md` 引 #17/#12-12 快照 |
| N-E12 | surprise-down 的 L0→Detect 约 96 ms（24/48 ms Recovery 超时） | [LKML V5,02/13 pcie-tegra194](https://lore.kernel.org/linux-devicetree/20260208180746.2024338-3-mmaddireddy@nvidia.com/) |
| N-E13 | 外部 Exynos（Zuma/GS101）PHY TX FIFO/PLL `0x1350 bit0` 修 WiFi link-down；7420 不可直接套 | [Google commit cbf9e1a0](https://android.googlesource.com/kernel/google-modules/soc/gs/+/cbf9e1a0b31b41dd668839c98d7e2d0e41e2e3fc)；Zuma CAL diff；7420 DTS `phy` 资源 0x1000 字节 |
| N-E14 | 故障态 `0x01c=0x00100101,0x07c=1,0x084=0x00c00080`；`0x070/0x074` 同 | 本次只读复核（uptime 6214.97）；J 轴 `J-ltssm-dbi.md` §1.2 |
| N-E15 | 本次只读复核 PHY 页未配置区非零字 | 本次只读复核（uptime 6214.97，`/dev/mem O_RDONLY`，`phy 0x000-0x1fc`） |

---

## 8. 未决点与给 lead 的优先级

1. **PHY/电气不是“持续故障态”的原因**：PHY 配置 67/67、PWR/PMA 控制、block/pmu/phy_pcs、门控、TOPC PLL、LTSSM 回 L0、`0x070` LINK_UP=1/TRAINING=0，全部指向重训后 PHY/PIPE 正常；DBI 全 1 与 `bit18` 持续缺失属于控制器/包装层内部状态（H-A 方向）。
2. **PHY/电气作为“触发”无法证实/证伪**：无 PHY PLL-lock/ready 位或锁存，故障窗口只有 1 kHz 级都不到的采样（实际 1 Hz）；若真有短暂失锁，事后快照必然正常。但 Polling.Active 需要复位或几十 ms 级失效，微秒级抖动难以解释；因此概率上不如“端点掉线/复位（M）”或“板级/共享电源时钟瞬态（Q/D/F）”，但不应完全排除。
3. **mainline PHY 初始化没有发现可补的 7420 步骤**，因此不建议把“问什么 LTSSM 掉”转化为“改 PHY CAL/门控”。`L1SUB_CM_CON`/`PHY_GLOBAL_RESET bit5` 不是 7420。
4. 下一步最有信息量的两个动作：**E2（下次故障高分辨率 LTSSM 序列 + 候选 PHY 字）** 与 **M/Q 轴交叉**；E3（强制重训）是验证 H-A 的因果实验，但需另批破坏性窗口；E1 基线成本最低但需重启。
5. `0x01c/0x07c/0x084`、PHY 页未配置字、`special bit18` 的正式语义仍需 7420 TRM 或健康基线；目前只能作为观测点，不能作为命名结论。

---

## 9. 本次只读复核记录（无写入）

- 时间：2026-12-14（UTC），手机 uptime 6214.97 s（故障后约 1 h）；SSH `root@192.168.42.2`。
- 方法：`python3` 在手机内存执行；`os.open('/dev/mem', O_RDONLY|O_SYNC)` + `mmap(..., MAP_SHARED, PROT_READ, offset=page)`；只读 PHY `0x15630000` 页/ELBI `0x15660000`/`block 0x1005265c`/`pmu 0x105c071c`/`phy_pcs 0x156f00e4`；未写任何 MMIO/寄存器、未动 sysfs。
- 结果：PHY 67/67 与 CAL 表相同；`block=4 pmu=1 ppc=2`；`phy 0x010=0x90 0x054=0x1 0x138=0xe0 0x13c=0x0`；
  ELBI 全表关键值见 §2.4；`0x070=0x08000410`、`0x074` 低 5 位 0x11；`0x01c=0x00100101`、`0x07c=1`、`0x084=0x00c00080`。
- 另：先前 `dmesg` 2537.504736 的 USB `request ... was not queued to ep1in`、`samples2.log` 3405（22:29:44.050 健康）→3407（22:29:45.212 全 1）与阶段三/四记录一致。
