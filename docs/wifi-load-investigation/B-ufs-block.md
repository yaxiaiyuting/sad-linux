# B · UFS / 块设备 I/O / 脏页回写 / runtime PM → 共享时钟域（CMU_FSYS1）

调查时间：2026-12-14。阶段一：只读调查，不改源码、不刷机、不重启、不写 /sys。
本轴检查「UFS/块层/回写/runtime PM → CMU_FSYS1 → PCIe0(WiFi) 失联」这条传导链。
结论按「支持 / 反驳 / 未定」分级，并同时给出反证。

---

## 0. 结论摘要

| 子命题 | 评级 | 一句话依据 |
|---|---|---|
| **H1** UFS 侧出现错误/link 故障，直接拖累同域 PCIe | **反驳**（本次 boot） | 失败 boot（`be39aa50…`，uptime 0–21288s）**0 条** UFS/SCSI/块层/EXT4/JBD2/OOM 错误；全部 86 条 UFS 相关日志止于 32.81s；同 boot 的完整 journal 同样只有开机 UFS 初始化那几行。日志中无 EXT4/JBD2 错误或 Remounting 记录（无只读重挂迹象）。 |
| **H2** UFS 的 runtime PM / clock gating 在运行期关掉 PCIe 仍在用的 CMU_FSYS1 门控 | **反驳**（源码路径不存在 + 实测未触发） | WiFi PCIe 驱动**没有 runtime PM**，FSYS1 门控只在 probe/remove 写；当前门控掩码与 UFS 的 CCF 门控位**逐位互斥**；UFS 的“门控”只写自己 HCI 寄存器；UFS 的自动 runtime suspend 在本内核**未启用**（caps 未设；实测 `runtime_status=active`、`runtime_suspended_time=0`，LUN `power/control=on`）。且本次没有 unbind/remove。 |
| **H3** UFS PHY/suspend 的 PMU 隔离位或 PHY 时钟会碰到 PCIe | **反驳（MMIO 路径）；未定（SMC 黑盒）** | UFS PHY 隔离位是 PMU `+0x720 bit0`；PCIe ch1/ch0 PMU 控制是 `0x105c071c`/`0x105c0724 bit0`，不同寄存器；UFS PHY 的 4 个时钟门控位都是 UFS 专属位。7420 的 UFS FMP/SMU 走 SMC（不可审计），但只在 init/resume 调用，不在每笔 I/O 路径上。 |
| **H4** 失败时刻前后有密集的 UFS / swap 回写 | **未定（无支持证据）** | 失败 boot 没有存档 `vmstat`/`diskstats`/`zram mm_stat`，无法回溯 swap 流量本身；失败窗口内 journal 活动量正常（无 I/O 错误、无 OOM、无突发用户态服务）；历史上 uptime **30.03s / 981s** 的失败发生在 swap 刚挂载、系统尚未进入稳态的阶段，反证“必须有长期高压回写”。 |
| **H5** 用户总猜想「高 I/O + 内存回收压力 → PCIe 失联」 | **未定；B 轴证据不支持其中的 UFS/共享时钟机理链** | 本轴没有找到 UFS/块层可在运行期影响 PCIe 或 FSYS1 门控的代码路径。负载是否通过 CPU/内存/供电/温度等**间接**路径触发，留给 A/C/D/E 轴；需按 §4 做控制变量实验。 |

> 反证同样有价值：本轴把「UFS 共享时钟门控」这条具体传导路径基本排除了（除一个仅存在于 probe/remove 的理论 RMW 竞争，见 §2.6）。

---

## 1. 证据

### 1.1 失败 boot 内核日志：UFS 只在开机阶段出现，之后完全安静

来源：`src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/kernel.jsonl.gz`（boot `be39aa50-2331-4435-9c05-07f26c6ac220`，8107 行，`_SOURCE_MONOTONIC_TIMESTAMP` 0 → **21288.54s**）。统计方法：对 `MESSAGE` 忽略大小写做正则匹配。

| 项 | 数值 |
|---|---|
| 匹配 `ufs|ufshcd|scsi|hibern8` 的行数 | **86** |
| 这些行的最晚时间 | **32.81s** |
| t > 60s 的 UFS/SCSI 行数 | **0** |
| [6400s, 6650s] 内 UFS/SCSI 行数 | **0** |
| 全 boot 匹配 `I/O error|EXT4-fs error|Remounting|JBD2|buffer I/O|blocked for more|hung task|oom-kill|Out of memory|swapon|swapoff` | **0** |
| `brcmf_msgbuf_query_dcmd` 超时总数 / 首次 / 末次 | 2498 / **6543.962s** / 21288.539s |

开机段（全部 86 行的关键节点，行号为 kernel.jsonl.gz 顺序号）：

- 0.99s：`DSHUFS-PLT: probe enter`、`ufshcd_init enter irq=65`、`get_clk_info ret=0`（第 379–395 行）
- 1.00–1.01s：`link startup: issuing DME_LINKSTARTUP` → `ret=0`（第 412–413 行）
- 1.35s：`Power mode changed to : FAST series_B G_2 L_2`（第 416 行）
- 1.46–1.51s：`sda` / `sdb` / `sdc` Attached SCSI disk（第 455/459/460 行）
- 4.45–4.46s、32.1–32.81s：`60-ufs-queue.rules` 给分区写 `queue/rotational` 失败（udev 规则路径写错，**不是 I/O 错误**；第 637–662、964–983 行）
- ZRAM/swap 挂载：3.35s `Adding 8388604k swap on /swapfile. Priority:10 extents:23 across:26714112k`；3.92s `Adding 3145724k swap on /dev/zram0. Priority:100`（启动日志尾部）

**失败窗口**（[6539, 6590]s 共 19 条）：16 条 `brcmf_msgbuf_query_dcmd`/`brcmf_cfg80211_dump_station`（6543.96s 起）、1 条 `g9209-volte.service` 失败（6551.87s）、2 条 `exynos7420-pcie 157b0000.pcie: Wi-Fi loss …`（6586.13s）。**UFS/SCSI/块层行数 = 0**。首条超时前最近的几条非无线日志仅是 `g9209-volte.service`（6448.94s、6500.4s）和 `arris-ddns`（6492.41s）的周期性失败。

### 1.2 手机上的完整 journal（只读）：失败 boot 全量无 UFS / 块层错误

对在线手机（`root@192.168.5.34`，SSH 只读）执行 `journalctl -b be39aa50233144359c0507f26c6ac220 …`（该 boot 即失败 boot）：

- 整 boot 共 **22429** 条 journal 条目（ident 前几：python3 8336、kernel 7796、launcher.sh 2456、mcDriverDaemon 986、systemd 595、arris-ddns 483、NetworkManager 450 …）。
- 对该 boot **全量** grep `exynos-ufshc|ufshcd|hibern8|I/O error|EXT4-fs error|Remounting|JBD2|swapon|swapoff|out of memory|oom-kill|hung task|blocked for more`：只命中 **开机时那 10 行 UFS 初始化**（`ufshcd_populate_vreg ×4`、`ufshcd_init enter irq=65`、`scsi host0: ufshcd`、`link startup … ret=0`、`Power mode changed…`、`ufshcd_init ret=0`），之后到关机 **0 条**。
- 故障窗口（UTC 13:59:30–14:02:30）共 129 条：ident 以 python3 75（g9209-volte、g9209-modem hsic 脚本）、kernel 28、arris-ddns 18、systemd 6、attach.sh 1、wifi-recover 1 为主；没有任何 I/O 相关服务（无 tracker-miner、无 updatedb、无包管理、无 fstrim）。
- 每 5 分钟/每分钟的 journal 条目数在 13:20–14:10 区间为 **18–85 条/分**，14:00/14:01/14:02 = 42/37/46，与之前 40 分钟同一水平（中位数约 23，13:27 也有 85）→ 看不到用户态“负载突发”。（注意：journal 条数只反映日志量，不是 I/O 计量。）

### 1.3 跨 boot 对照（UFS 错误是否伴随 WiFi 失败）

| 日志 | boot id | 覆盖时长 | 超时数（首次时间） | UFS/块层错误（t>60s） |
|---|---|---|---|---|
| `wifi-incident-20261213-1806/kernel.jsonl.gz` | be39aa50… | 21288.5s | 2498（6543.96s） | **0** |
| `wifi-incident-20261213-1806/previous-kernel.jsonl.gz` | f825e694… | 5568.3s | 0 | **0** |
| `wifi-diagnostic-20261213-0641/before/kernel16.jsonl.gz` | 0beefccc… | 137061.3s | 1578（**69179.74s** 起） | **0** |
| `wifi-diagnostic-20261213-0641/after/boot-kernel.jsonl.gz` | d5482dac… | 9184.2s | 0 | **0** |

（正则：`ufshcd|exynos-ufshc|exynos-ufs|hibern8|link startup|I/O error|EXT4-fs error|Remounting`；早期一次搜索误匹配 max77843 的 `MUIC`，已用严格正则复核为 0。）

→ 多个 boot 的 WiFi 失联（含一次 uptime 69179.7s 才发生的）都**没有** UFS 侧错误。UFS 错误不是 WiFi 失联的可观测前提。

### 1.4 历史上的早发失败（反驳“必须先有长期高压 I/O”）

- `docs/WiFi第二次失联-静默断链取证-20261211.md:779`：`#15` 的两次启动分别在 **981.024s** 和 **30.030s** 就出现查询超时，且当时都没有任何采集服务日志。
- `docs/WiFi失步诊断-子代理报告-20261211.md:333-337`：四次真失败的“连上→首次超时”延迟为 **3428.3 / 1933.7 / 3157.7 / 965.5s**（同一内核族 `-dirty` 与 `-dirty-camera` 都中招）。
- 30s 那次：swapfile/zram 才刚在 3.35s/3.92s 挂上，GNOME/应用都没起来，不可能积累了大量脏页回写或 swap。→「高 I/O/回写是**必要**触发条件」被直接反驳。

### 1.5 现机只读状态（#18，仅作配置与待机状态对照，不是故障 boot）

SSH 只读采样，uptime **370.01s**，内核 `7.4.0-rc5-dirty-camera #18`：

```
== /proc/swaps
Filename        Type        Size        Used    Priority
/swapfile       file        8388604     0       10
/dev/zram0      partition   3145724     38380   100
== /sys/bus/platform/devices/15570000.ufs/power/
runtime_status       active
runtime_suspended_time 0
runtime_active_time  368661   (ms；uptime 370.01s)
control              auto
== /sys/class/scsi_device/0:0:0:{0,1,2}/device/power/
control on ; runtime_status active
== 0:0:0:49488 (WLUN) : control auto ; runtime_status active
```

`/sys/kernel/debug/clk/clk_summary` 中 FSYS1/UFS 相关行（只读）：

```
sclk_phy_fsys1                1 ... 157b0000.pcie        sclk_phy
sclk_phy_fsys1_26m            2 ... 157b0000.pcie        sclk_phy_26m
   └ mout_fsys1_phyclk_sel1   1 ...
       └ sclk_combo_phy_embedded_26m 1 ... 15571800.ufs-phy  ref_clk
aclk_fsys1_200                2 ... 157b0000.pcie        aclk
   └ dout_pclk_fsys1         1 ...
       └ aclk_ufs20_link      1 ... 15570000.ufs         core_clk
sclk_ufsunipro20_user         1 ... 15570000.ufs         sclk_unipro_main
phyclk_ufs20_rx1_symbol_user  1 ... 15571800.ufs-phy      rx1_symbol_clk
phyclk_ufs20_rx0_symbol_user  1 ... 15571800.ufs-phy      rx0_symbol_clk
phyclk_ufs20_tx0_symbol_user  1 ... 15571800.ufs-phy      tx0_symbol_clk
```

- PCIe 持有的是板级固定时钟桩 `fsys1_aclk200`/`fsys1_phy`/`fsys1_phy26m`（无硬件门控）；UFS 时钟消费者独立，没有和 PCIe 共用任何 CCF gate 引用。
- 唯一“名字上”的交叉：`sclk_combo_phy_embedded_26m` 的父 mux `mout_fsys1_phyclk_sel1` 的第 3 个父按名字解析到固定桩 `sclk_phy_fsys1_26m`（PCIe 也持有该固定桩，enable_cnt=2）。但它是 **fixed-clock，enable/disable 不改任何硬件门控**，纯 CCF 计数，无硬件依赖。

### 1.6 一个观测陷阱（对后续实验很重要）

`side.jsonl` 与健康基线 `wifi-diagnostic-20261213-0641/after/pcie-close.jsonl.gz` 里的 `gates` 五个寄存器读数**在健康态和故障态都是 `4294967295`（0xffffffff）**：

- 健康基线 pcie-close（boot d5482…，t=5.85s 起多个 checkpoint）：`gates:{"800":4294967295,"900":4294967295,"a04":4294967295,"a08":4294967295,"a0c":4294967295}`
- 故障后 side.jsonl（boot be39aa…，t=21345.09s）：同样五个全 0xffffffff。

→ 这条采样路径读 CMU_FSYS1 门控字**没有区分度**，不能用来证明“门控被改/没被改”。不过本次故障**过程**的 PCIe 门控是否变过，本来也没有逐秒采样（见 §6 局限）。后续实验不能依赖 `/dev/mem`/该采样器的 gates 字段，必须在**内核里**读（例如在测试补丁/驱动里读）或用 `clk_summary` 的 `enable_cnt/prepare_cnt`。

---

## 2. 源码级分析

源码树：`src/g9209-inst/`。以下行号均指该树当前文件。

### 2.1 CMU_FSYS1 门控归属：PCIe 与 UFS 逐位互斥

**寄存器偏移**（`drivers/clk/samsung/clk-exynos7.c:1107-1116`）：
`ENABLE_ACLK_FSYS1 0x0800`、`ENABLE_PCLK_FSYS1 0x0900`、`ENABLE_SCLK_FSYS11 0x0a04`、`ENABLE_SCLK_FSYS12 0x0a08`、`ENABLE_SCLK_FSYS13 0x0a0c`。

**UFS/UFS-PHY 在 CCF 里的 FSYS1 门控**（`clk-exynos7.c:1181-1219` `fsys1_gate_clks[]`）：

| 时钟 | 寄存器 | bit | 行号 | 消费者 |
|---|---|---|---|---|
| `sclk_ufsunipro20_user` | ENABLE_SCLK_FSYS11 | 20 | 1182-1184 | UFS `sclk_unipro_main` |
| `aclk_ufs20_link` | ENABLE_ACLK_FSYS1 | 31 | 1191-1192 | UFS `core_clk` |
| `phyclk_ufs20_rx1_symbol_user` | ENABLE_SCLK_FSYS12 | 16 | 1196-1198 | UFS-PHY rx1 |
| `phyclk_ufs20_rx0_symbol_user` | ENABLE_SCLK_FSYS12 | 24 | 1199-1201 | UFS-PHY rx0 |
| `phyclk_ufs20_tx0_symbol_user` | ENABLE_SCLK_FSYS12 | 28 | 1202-1204 | UFS-PHY tx0 |
| `oscclk_phy_clkout_embedded_combo_phy`（`CLK_IS_CRITICAL`） | ENABLE_SCLK_FSYS12 | 4 | 1206-1214 | UFS PHY 晶振参考（#15 修复） |
| `sclk_combo_phy_embedded_26m`（`CLK_IGNORE_UNUSED`） | ENABLE_SCLK_FSYS13 | 24 | 1216-1219 | UFS-PHY `ref_clk` |
| `pclk_gpio_fsys1` | ENABLE_PCLK_FSYS1 | 30 | 1193-1194 | pinctrl（非 UFS） |
| `aclk_mmc0/1` | ENABLE_ACLK_FSYS1 | 30/29 | 1186-1189 | MMC |

**WiFi PCIe(ch1) 直接写 SYSREG 的门控掩码**（`drivers/pci/controller/dwc/pci-exynos7420.c:88-103`，`gates_set()` 实现 336-444）：

| 寄存器 | PCIe 掩码位 | 与上表 UFS/CCF 位交集 |
|---|---|---|
| ENABLE_ACLK_FSYS1 (0x800) | 9,10,11,12,13,17,20,21,24 | **∅**（UFS 是 31；注释 92-94 明确剔除 UFS BTS 的 18，PCLK 的 27） |
| ENABLE_PCLK_FSYS1 (0x900) | 22,26,28,29,31 | **∅**（CCF 是 30） |
| ENABLE_SCLK_FSYS11 (0xa04) | 0,8,12,16 | **∅**（UFS 是 20） |
| ENABLE_SCLK_FSYS12 (0xa08) | 8,12 | **∅**（UFS 是 4/16/24/28） |
| ENABLE_SCLK_FSYS13 (0xa0c) | 28 | **∅**（UFS/PHY 是 24） |

（用脚本对上述集合求交，五个寄存器全部 `overlap: []`。）

→ **不存在一个门控位同时属于 PCIe 和 UFS**。UFS/I/O 的 CCF 时钟操作不可能“顺手关掉 PCIe 的时钟位”，反之亦然；最多只会同时改写同一个寄存器字节里的不同 bit（RMW 竞争另述，§2.6）。

### 2.2 PCIe 驱动的门控写入只发生在 probe / remove，没有 runtime PM

- `pci-exynos7420.c:839`：probe 末尾 `exynos7420_pcie_gates_set(ep, true)`。
- `pci-exynos7420.c:883`（remove）、`:899`（probe error path）：`exynos7420_pcie_gates_set(ep, false)`。
- `pci-exynos7420.c:908-916`：`platform_driver exynos7420_pcie_driver` 只有 `.probe` / `.remove` / `.driver`，**没有 `dev_pm_ops`，没有任何 `pm_runtime_*` 调用**（全文件 grep `pm_runtime|runtime_suspend|runtime_resume|dev_pm_ops` 无命中）。
- `gates_set()` 内部（336-444）只对上述 5 个 ENABLE 寄存器做 `readl → 置/清掩码 → writel`，不碰 MUX/DIV。
- 失效 boot 里实际时间：`exynos7420-pcie 157b0000.pcie: held 3 PCIe clocks` / `powering on PCIe ch1` / `PCIe clock gates enabled` 都在 **0.14s**，host ready 0.38s；`PCIe ch0 (FSYS0)` 在 10.42s。之后直到 6586.13s 的 “Wi-Fi loss” 诊断打印，**再没有任何 gates 写操作**（该打印是中断/检查路径，不是 gates_set）。
- 本次故障 boot 从未 unbind/remove 过 WiFi PCIe（前提事实 + 日志无 remove 相关打印）。→ **运行期 PCIe 的 FSYS1 门控位只会保持 probe 时设置的值；UFS 的 suspend/resume/I/O 没有机会经 `gates_set` 影响它。**

### 2.3 UFS 的“clock gating”写的是自己的 HCI 寄存器，不是 CMU_FSYS1

- `drivers/ufs/host/ufs-exynos.c:215-221`：`exynos_ufs_gate_clks/ungate_clks` → `exynos_ufs_ctrl_clkstop()`。
- `ufs-exynos.c:538-550`：`exynos_ufs_ctrl_clkstop()` 只写 **`HCI_MISC` 和 `HCI_CLKSTOP_CTRL`**（UFS HCI 自己的 register，位于 `0x15570000+…`），与 `0x156e0000` 的 CMU_FSYS1 无关。
- `ufs-exynos.c:1166-1190`：`exynos_ufs_setup_clocks()` 在 `POST_CHANGE` 调 ungate、`PRE_CHANGE` 调 gate（同样只是上述 HCI 写）；真正的 `clk_prepare_enable/clk_disable_unprepare` 在核心 `ufshcd_setup_clocks()`（`drivers/ufs/core/ufshcd.c:9920-9965`）里，只遍历 UFS 自己 clk_list（DTS 的 `core_clk`、`sclk_unipro_main`）。
- `ufs-exynos.c:1727-1784`（pre/post_hibern8）也只经 `hci_writel`；`ufs-exynos.c:1898-1934`（suspend/resume）在链接不 active 时才 `phy_power_off/on`。

### 2.4 UFS 在本内核上根本没有启用自动 runtime suspend

- `drivers/ufs/host/ufshcd-pltfrm.c:708-709` 只做了 `pm_runtime_set_active(dev); pm_runtime_enable(dev)`（所以 sysfs 里 `control=auto` 看起来“允许”）。
- 但 `drivers/ufs/host/ufs-exynos.c:2299-2319` 的 `exynos_ufs_drvs`（`samsung,exynos7-ufs` 匹配数据，板级 compatible 覆写为 `"samsung,exynos7420-ufs","samsung,exynos7-ufs"`，见 `exynos7420-zeroflte.dts:855-858`）**没有 `.drv_init`**，因此不会执行 `gs101_ufs_drv_init()` 里的 `UFSHCD_CAP_CLK_GATING | UFSHCD_CAP_HIBERN8_WITH_CLK_GATING`（`ufs-exynos.c:243-246`）；全树 `UFSHCD_CAP_RPM_AUTOSUSPEND` 只有 `ufshcd-pci.c:366` / `ufs-mediatek.c:1278` / `ufs-qcom.c:1447` 设置（`grep` 结果；exynos 无）。
- 后果 1：`ufshcd_sdev_configure()` 只在 `ufshcd_is_rpm_autosuspend_allowed(hba)` 为真时置 `sdev->rpm_autosuspend = 1`（`ufshcd.c:5707-5709`，宏定义 `include/ufs/ufshcd.h:1409-1412`）；本站实测 3 个 LUN 的 `power/control` 全是 `on`，没有 SCSI 设备会自动挂起。
- 后果 2：`ufshcd_hold()` 在 `!ufshcd_is_clkgating_allowed(hba)` 时直接 return（`ufshcd.c:1994-2001`），不存在“门控延迟工作”路径。
- 实测辅助证据：当前 #18 上 UFS HBA `runtime_status=active`、`runtime_suspended_time=0`、`runtime_active_time=368661ms`（总 uptime 370.01s）；即使 `control=auto` 也从未 runtime suspend。（历史 boot 无 runtime_suspended_time 存档，无法回溯。）
- 唯一可能调用 `ufshcd_setup_clocks(false)`（会 `clk_disable_unprepare` UFS 的 core_clk/sclk_unipro_main）的地方是 `ufshcd_suspend()`（`ufshcd.c:10795-10813`，runtime/system suspend 共用）。系统未 suspend（日志 4536.7s 只有 `DSH-DPMS` / `decon` 的显示关屏，没有整机 suspend 的 sysmmu/suspend 流程），且即使 suspend，那两个时钟也是 UFS 专属位。

### 2.5 UFS-PHY / PMU / SYSREG / SMC

- UFS PHY 的 4 个时钟（`arch/arm64/boot/dts/exynos/exynos7.dtsi:1113-1127`）：`sclk_combo_phy_embedded_26m` + `phyclk_ufs20_rx1/rx0/tx0_symbol_user`，全部是 §2.1 表里的 UFS 专属门控位。
- UFS PHY 电源：`drivers/phy/samsung/phy-samsung-ufs.c:174-216`（`power_on` 打开 4 个时钟+校准；`power_off` 关 4 个时钟）→ `samsung_ufs_phy_ctrl_isol()`（`phy-samsung-ufs.h:145-150`）对 PHY 的 `reg_pmu` 做 `regmap_update_bits`。exynos7 的隔离定义 `phy-exynos7-ufs.c:10-12, 83-92`：**offset `0x720`，mask `0x1`，bit0**。
- PCIe 的 PMU 控制：`pci-exynos7420.c:138` `EXYNOS7420_PCIE_PMU_PHY_CONTROL = BIT(0)`，`pci-exynos7420.c:449-461` 写到 `ep->pmu_base`；DTS 里 WiFi pcie（`157b0000`）`pmu` 资源是 **`0x105c071c`**（`exynos7420-zeroflte.dts:1531`），modem（`155c0000`，`samsung,ch-num=<0>`）是 **`0x105c0724`**（`exynos7420-zeroflte.dts:2224`）。**与 UFS 的 `+0x720` 不是同一寄存器**。
- UFS `samsung,sysreg`：DTS 的 ufs 节点没有该属性（`exynos7.dtsi:1088-1110`），`ufs-exynos.c:1339-1345` `syscon_regmap_lookup_by_phandle` 失败后 `ufs->sysreg = NULL` → `exynos_ufs_shareability()`（226-236）直接返回 0；`exynos_ufs_drvs` 也没设 `iocc_mask`。→ UFS 驱动不写任何 SYSREG。
- 7420 的 FMP/SMU 配置走 SMC（`ufs-exynos.c:870-885`，`EXYNOS7420_SMC_FMP`/`EXYNOS7420_SMC_SMU`），不裸写 UFSP。只在 probe/link startup、`exynos_ufs_resume()`（1930）调用，不在每笔读写路径上。**SMC 固件内部是否碰 PMU/FSYS1 不可从源码审计，列为未定**；但其调用频度与本次“失败前无任何 UFS 恢复事件”不符。
- UFS 中断：日志 `ufshcd_init enter irq=65`（GIC SPI 200）；WiFi 用 IRQ47/58（GIC SPI 237）。无共享中断。UFS 无任何 regulator（开机日志 0.99s：`Unable to find vdd-hba-supply/vcc-supply/vccq-supply/vccq2-supply regulator, assuming enabled`）→ 与 PCIe 无共享 regulator。

### 2.6 残留风险点（仅理论，非本次触发；记录备查）

1. **门控寄存器 RMW 未共享锁**：CCF 的 FSYS1 gate 通过 `clk_hw_register_gate(..., &ctx->lock)` 注册（`drivers/clk/samsung/clk.c:356-359`），使能/关闭时持 `ctx->lock` 做 RMW；而 PCIe 的 `exynos7420_pcie_gates_set()`（336-444）是**裸 `readl/writel` 的 RMW，不取该锁**。两者写同一组 ENABLE 寄存器（不同 bit）。若某时刻 PCIe `gates_set()` 与 UFS（或 MMC/GPIO）的 `clk_enable/disable` 并发，可能丢更新（丢失对方刚写的 bit）。但 `gates_set()` 只在 probe/remove 调：本 boot WiFi PCIe probe 源时间 0.14s，UFS probe 0.99s（早于 UFS），无并发；故障期间没有 unbind。→ 与 12-13 故障无关，但属于将来 unbind/重建链时的隐患（修复方向：PCIe 改用 CCF gate 或至少共用锁/regmap；不在本阶段修改）。
2. **#15 修复把 PCIe 的硬件门控从 CCF 视野里摘掉**：pcie1 DTS 改用板级 fixed-clock 桩（`exynos7420-zeroflte.dts:1565-1567`；桩定义 43-77），PCIe 的真实门控位只由驱动裸写。现在的 clk_summary 看不到这些位的真实计数（固定桩不反映硬件），因此**不要用 CCF 计数证明 PCIe 门控“开着”**（D 轴已讨论）。这也是 §1.6 实验必须在内核态读寄存器的原因。
3. **Sclk/PHY 时钟挂名到固定桩**：如 §1.5 所述，名字层面 UFS combo PHY 26M 的父 mux 指向被 PCIe 持有的 fixed-clock 桩；只作 CCF 计数，无硬件效果，但读 clk_summary 时不要误判成“UFS 依赖 PCIe 时钟”。
4. **块层/UFS I/O 到 PCIe 的其它间接路径**（调度延迟/CPU 饥饿、内存带宽、DMA/IOMMU、温度/供电）不属于 B 轴的时钟门控机制；在 A/C/D/E 轴评估。B 轴只确认：没有寄存器/时钟/PMU 所有权层面的 UFS→PCIe 耦合。

---

## 3. 对用户猜想的证据分级汇总

| 预测（若“高 I/O + 回收压力 → 失联”成立） | 观察 | 判定 |
|---|---|---|
| 失联前应能观察到 swap/UFS 回写、io PSI 或 dirty/writeback 峰值 | 失败 boot **没有** vmstat/diskstats/PSI 存档；journal 窗口 129 条、每分钟 18–85 条，无 I/O/UFS/OOM 日志 | **未定**（无数据） |
| 失败前应有 UFS 错误/恢复/link 启动失败/EXT4 只读 | 0 条（kernel + 手机完整 journal 双查） | **反驳** |
| 必须有长期高压才能积累到触发点 | 历史失败在 uptime 30.03s、981s 就出现；swap 3.35s/3.92s 才挂上 | **反驳**（作为必要条件） |
| UFS 的 runtime suspend / 门控会关掉 PCIe 时钟 | 源码无此路径；门控位互斥；UFS 未启用自动 runtime suspend，实测 suspended_time=0；无 unbind | **反驳** |
| UFS PHY 隔离位 / 时钟与 PCIe 共享 | PMU 0x720 bit0 ≠ 0x105c071c/0x105c0724 bit0；UFS PHY 时钟位专属 | **反驳**（SMC 内部未定） |

**综合**：B 轴对「UFS 共享时钟门控 → PCIe 失联」给出**否定**；对「UFS/块层自身出错拖累」给出**否定**；对「失败瞬间存在 swap/UFS 回写突发」只能给**未定**（无历史计量），但历史上 30s/981s 的失败使“长期高压回写是必要条件”不成立。若仍怀疑负载，需要 §4 的实验，尤其是 B3（交换后端 A/B）与 B1（失败前 60 秒取证）。

---

## 4. 可复现、可证伪的控制变量实验

> 以下均为**方案**，本阶段未执行任何写操作。除 B1 为纯观测外，B2/B3 涉及写设备（需另行授权，在手机可承受重启时进行）；B4 需要测试内核分支（需授权）。
> 共同原则：两臂/多臂用**同一观测器**、**同一固件/内核/DTB**、**同一充电与温度状态**；把采样写到 **tmpfs（/run）或经 USB 网口送到主机**，绝不写 /var/log（UFS），避免观测器自己制造 UFS 写负载；记录每臂的**暴露秒数**而不是只记“失败/未失败”。

### 4.0 共同观测器（B1–B3 共用）

1 Hz 采样，一行 JSON/CSV 写到 `/run/ufs-exp/`（tmpfs），每 60s 经 `usb0` 上传主机（WiFi 挂了也能取）；采集项：

- `/proc/uptime`、`/proc/vmstat`：`pswpin pswpout pgpgin pgpgout nr_dirty nr_writeback pgscan_direct pgsteal_direct pgscan_kswapd pgsteal_kswapd`
- `/proc/diskstats` 的 `sda`（读/写完成数、合并数、扇区数、耗时）以及 `/sys/block/zram0/mm_stat`
- `/proc/pressure/io`、`/proc/pressure/memory`、`/proc/pressure/cpu` 的 total 与 `some avg10/avg60/avg300`
- `/proc/interrupts` 中 IRQ 47、58（WiFi/GIC）和 UFS 的 GIC SPI 200（irq 65）计数
- 低频（10s）：`grep -E 'sclk_phy_fsys1|aclk_fsys1_200|aclk_ufs20_link|sclk_ufsunipro20|phyclk_ufs20|combo_phy' /sys/kernel/debug/clk/clk_summary`（记 enable_cnt/prepare_cnt）
- 低扰动 WiFi 健康判据：IRQ58 计数 + `/sys/bus/pci/devices/0000:00:00.0/{vendor,device}` 1Hz 读取（与现有只读采样器同量级；`vendor=device=ffffffff` 视为失败；同一观测器两边都用，避免 observer 偏差）；`journalctl -k -o cat` 游标只增量抓 `brcmf_msgbuf_query_dcmd` 时间戳。
- 失败定义（与事故一致）：`brcmf_msgbuf_query_dcmd` 首次超时，且随后根口/端点 ID 读回 0xffffffff（或 IRQ58 冻结）；单纯一次关联掉线不算。
- 禁止：用 `/dev/mem` 读 `gates` 字段（§1.6 已证无区分度）；把实验日志写进 UFS。

```bash
# 观测器骨架（伪代码级，实际部署为 systemd transient service；仅写入 /run）
while :; do
  TS=$(date +%s.%N); UP=$(cut -d' ' -f1 /proc/uptime)
  ps=$(grep -E '^(pswpin|pswpout|pgpgin|pgpgout|nr_dirty|nr_writeback|pgscan_direct|pgsteal_direct)' /proc/vmstat | tr '\n' ' ')
  dd=$(grep ' sda ' /proc/diskstats)
  irq=$(grep -E '^\s*(47|58|65):' /proc/interrupts | tr '\n' '|')
  pio=$(tr '\n' ' ' < /proc/pressure/io)
  pmem=$(tr '\n' ' ' < /proc/pressure/memory)
  ids=$(cat /sys/bus/pci/devices/0000:00:00.0/vendor 2>&1)/$(cat /sys/bus/pci/devices/0000:00:00.0/device 2>&1)
  echo "$TS $UP | $ps | $dd | $irq | $pio | $pmem | $ids" >> /run/ufs-exp/samples.log
  sleep 1
done
# （每 10s 追加一次 clk_summary 过滤行；每 60s 从 /run/ufs-exp 经 usb0 scp 到主机）
```

---

### 实验 B1 · 「带内失败前 60 秒」案例交叉取证（纯观测，无干预）

- **变量**：相对失败时刻的时间窗（自身对照）：`W1 = [首次超时-60s, 首次超时]` vs `W0 = [首次超时-600s, 首次超时-60s]`（同 boot 内），外部对照为健康 boot(#18) 随机取同样长度的窗口。
- **对照**：同 boot 自身基线 + 健康 boot 基线。
- **要验证的预测**：若「高 I/O / swap 回写 → 失联」成立，W1 的 `pswpout/pswpin` 增量、`pgpgout`、sda 写扇区/写耗时、`io PSI` 积分、`nr_dirty/nr_writeback` 峰值应显著高于 W0（以及健康 boot 同长度窗口的 P95）。
- **判据（可证伪）**：
  - 支持信号：捕获 ≥2 次自然失败，且至少 1 次在 W1 中上述任一指标 > 同 boot 5 分钟滚动窗口分布的 P95（或 > 3× 中位）；即使如此也只算“伴随”，不是因果。
  - 反驳信号（针对“回写突发”）：捕获 ≥2 次自然失败，W1 的所有上述指标都在基线分布内（≤P95），且 clk_summary 中 PCIe/UFS 门控 enable_cnt 无跳变 → “失败前有 UFS/swap 回写突发”不成立。
  - 注意功效：失败稀发，2 次自然失败也可能只是样本不足 → 如实报「未定」。
- **耗时**：连续观测至捕获 2 次自然失败或 7 天；观测器开销目标 <2% 单核（参考现有 watch 服务 51.6%→2.34% 的教训：不要高频读 DBI，不要写盘）。
- **副作用/回滚**：只写 /run（tmpfs）+ 经 USB 外传；停服务后 `rm -rf /run/ufs-exp`。不影响 UFS。

### 实验 B2 · UFS 直接 I/O vs CPU 负载 vs 空闲（隔离「UFS I/O」本身）

- **变量**：B2-A = 持续的 UFS 随机直写 I/O（避开 page cache/swap，单独制造块设备负载）；B2-B = 与 A 同等 CPU 时间的纯 CPU 负载（不产生 UFS I/O）；B2-C = 空闲。
- **对照**：B2-C 为空白对照，B2-B 为“同等功耗/CPU 但不打 UFS”的安慰剂对照。
- **操作（需授权，阶段二）**：
  - A：在根分区（或专门的测试分区）预分配 1–2 GiB 的独立测试文件（如 `/root/ufs-io-test.bin`，不用 /swapfile），用 `fio --name=u --filename=/root/ufs-io-test.bin --direct=1 --rw=randwrite --bs=4k --iodepth=32 --size=1G --time_based --runtime=1800 --group_reporting`；每块 30 分钟，中间冷却 15 分钟；A/B/C 各 6 块，顺序随机平衡（如 ABC/CBA/BCA/…）。
  - B：`stress-ng --cpu 4 --taskset 0-3`（或按 A 块实测 CPU 时间校准的 duty-cycle busy loop），同样 30 分钟。
  - 每块期间用 §4.0 观测器，确认：A 块 sda 写扇区/s 与 io PSI 显著高于 C，B 块 CPU 利用率与 A 相近但 sda 写≈0；三臂 MemAvailable 都不降（A 用 direct=1，页缓存/回收压力最小）。
- **判据**：
  - 支持：A 臂出现 ≥2 次与事故同型的 WiFi 失联，B/C 臂在**相同累计暴露**下 0 次，且 A 的 UFS 负载确实成立。
  - 反驳/削弱：A 臂在每臂 ≥48h 总暴露（12 块×30min 只是一个单元，需按失败率决定是否延长）仍 0 次，而历史同期自然失败率更高 → 不支持“UFS I/O 是充分/主要触发”；或 A 与 B/C 同现失败 → 不支持 UFS I/O 特异性（更像总功率/温度/负载）。
  - 预声明：单块无失败**不能**证伪，因为历史 MTTF 从 30s 到 19h+ 不等，本实验只测“负载对失败率的提升”。
- **耗时**：每臂 6×45min = 4.5h，三臂约 13.5h；若延长到每臂 48h 暴露则约 6 天，需分时段做。
- **回滚/清理**：停 fio/stress，删除 `/root/ufs-io-test.bin`（释放 UFS 空间）；确认 `df` 恢复。

### 实验 B3 · 交换后端 A/B：UFS swapfile vs 仅 zram（直击用户猜想）

- **变量**：在**完全相同的内存压力工作负载**下，A = 启用 /swapfile（pri 10）+ zram(100)（现配置）；B = `swapoff /swapfile` 只用 zram（pri 100）。
- **对照**：B 臂（把 UFS 回写去掉，保留内存回收压力）；A 臂维持现状。顺序随机/平衡（ABBA…）。
- **操作（需授权，阶段二）**：
  - 内存压力：例如 `stress-ng --vm 1 --vm-bytes 2.4G --vm-keep`（或自写 C：mmap 2.2–2.6 GiB、顺序 touch 并周期写，4 线程），每块 40 分钟，冷却 10 分钟；A/B 各 6 块（约 10h）。
  - 每块前确认：`swapon --show` 状态正确、MemAvailable > 200MiB 但 < 800MiB（让回收/换页真实发生而不 OOM）、zram 有容量；观测器记录 `pswpout/pswpin`、sda 写、io/memory PSI。OOM kill 出现则该块作废并记录。
  - 结束立即 `swapon /swapfile` 恢复现配置（A 臂本来就是现状；B 臂在每块后立即恢复）。
- **判据**：
  - 支持：A 臂在回收压力下出现 ≥2 次 WiFi 失联，B 臂 0 次（暴露与 memory PSI 可比）→ UFS 作为交换后端的 I/O 是**特异**因素（而不是内存回收本身）。
  - 反驳特异性：A、B 失败率无差异 → UFS swap 不是关键（若 B 也失败 → 回收压力本身足够，与 UFS 写入无关）。
  - 反驳“必要性”：B 臂可正常承受压力且不失败、A 臂也不失败，而自然失败仍频发 → swap 路径非主因。
- **耗时**：约 10h 设备时间（6×(40+10)×2）。
- **回滚**：`swapon /swapfile`；核对 `/proc/swaps` 与原始一致；不改 sysctl（无需写 sysctl，swappiness 保持 150）；若 block 中出现 OOM，立即停止压力进程并确认系统完好。

### 实验 B4 · UFS runtime suspend 强制遍历的机制证伪（需授权 + 测试内核，阶段三）

当前内核里 UFS 自动 runtime suspend 未启用（§2.4），这条机制路径处于“休眠”状态，只能靠测试内核把它**强制走起来**，直接观察是否碰到 PCIe 门控。

- **改动（独立分支，不混入主线）**：
  1) `exynos_ufs_drvs` 临时加 `.drv_init`，设置 `UFSHCD_CAP_RPM_AUTOSUSPEND | CLK_GATING | HIBERN8_WITH_CLK_GATING`；
  2) 在 `exynos_ufs_suspend/resume`、`ufshcd_setup_clocks` 加限速打印/快照：直接 `readl` CMU_FSYS1 五个 ENABLE 寄存器（内核态可正常访问总线；不要走 /dev/mem）、PCIe 根口 ID、IRQ58 计数。
- **变量**：UFS suspend/resume 循环次数（0 次对照 vs 10^3 次，autosuspend delay 设 100ms，周期性触发 I/O 让 UFS 进出 suspend）；两臂同一内核同一 boot。
- **对照**：同内核关闭测试开关（不启用 autosuspend caps）的 boot 作为对照，排除补丁本身影响。
- **判据**：
  - 若测试循环中任一次快照出现：PCIe 掩码位被清（对照 §2.1 PCIe 掩码）、根口/端点 ID 变 0xffffffff、IRQ58 停 → 「UFS suspend 关 PCIe 时钟」机制成立，需进一步定位；
  - 若 1000 次循环后 PCIe 掩码位保持、链路/IRQ58 正常、只有 UFS 自己的位在按预期翻转 → 该机制被**证伪**（预期结果：因为位集合互斥且不影响 PMU `0x71c/0x724`）。
- **耗时**：编译+刷测试内核约 1–2h；设备上 1000 次循环 0.5–1h（100ms 延迟 + 恢复开销）。
- **回滚**：恢复原内核/DTB（备份已有），不保留测试补丁；记录所有快照。若出现 PCIe 掉链则该 boot 必须重启恢复（与其他 PCIe 故障同）。

---

## 5. 局限与未决

1. 失败 boot **没有** `vmstat`/`diskstats`/`zram mm_stat`/PSI 的历史样本；journal 只覆盖用户态日志，不能量化 swap 流量。因此“失败时刻是否恰有密集 swap 写”在现有证据下**无法证实也无法完全证伪**，只能由 B1/B3 实验回答。
2. 失败物理起点只在 **[3375.15s（最后一次有效根口 ID）, 6543.96s（首次固件超时）]** 的宽区间内；最后一次 DBI/MSI 缓存读取到 6539.49s，根口全 1 在 6586.20s（见 `docs/SM-G9209-WiFi失联与连接状态滞后-20261213.md:28`）。任何“失败前 N 秒”的分析都受此不确定性限制。
3. 内核日志默认不打印 UFS 的 runtime suspend/resume（除非出错），所以历史 boot 不能仅凭“没有 UFS 日志”证明没发生 suspend；但源码（caps 未设）与现机 sysfs（suspended_time=0）共同说明本内核基本不会自动 suspend UFS，且即便发生也只动 UFS 专属门控位。
4. 7420 的 UFS SMU/FMP 走 SMC 固件（`ufs-exynos.c:870-885`），固件内部对 PMU/FSYS1 寄存器的操作不可审计；它只在初始化/恢复时调用，未在本次故障时刻的 UFS 日志中出现任何恢复事件。
5. `side.jsonl`/`pcie-close` 的 `gates` 读数是 0xffffffff（健康与故障相同），**不可用**；未来若要看门控真实状态，必须在内核态或经可信 clk 框架读取，并注意不要把这类读取本身加入高频循环（见 observer effect）。
6. 历史 boot 的 `runtime_suspended_time` 等 sysfs 状态没有存档；现机状态来自 #18 的 370s 观测，仅能作为“当前配置下 UFS 不 runtime suspend”的旁证。

---

## 6. 附：本报告只读分析的可复现命令（摘录）

```bash
# 1) 内核日志统计
python3 - <<'EOF'
import gzip,json,re
rows=[json.loads(l) for l in gzip.open('kernel.jsonl.gz','rt')]
t=lambda d:int(d.get('_SOURCE_MONOTONIC_TIMESTAMP',0))/1e6
ufs=re.compile(r'ufs|ufshcd|scsi|hibern8',re.I)
hits=[(t(d),d['MESSAGE']) for d in rows if ufs.search(d['MESSAGE'])]
print(len(hits), max(x[0] for x in hits), sum(1 for x in hits if x[0]>60))
print('window 6539-6590 ufs:', sum(1 for x in hits if 6539<=x[0]<=6590))
EOF

# 2) 手机只读：失败 boot 的 UFS/块层错误检查
ssh root@192.168.5.34 "journalctl -b be39aa50233144359c0507f26c6ac220 --no-pager -o short-unix | \
  grep -iE 'exynos-ufshc|ufshcd|hibern8|I/O error|EXT4-fs error|Remounting|JBD2' | grep -v '20:01:5'"

# 3) 手机只读：运行时电源与时钟状态
ssh root@192.168.5.34 'cat /proc/swaps; cat /sys/bus/platform/devices/15570000.ufs/power/runtime_status;
  cat /sys/bus/platform/devices/15570000.ufs/power/runtime_suspended_time;
  for d in /sys/class/scsi_device/0:0:0:{0,1,2}/device; do echo $d $(cat $d/power/control); done;
  grep -E "fsys1|ufs" /sys/kernel/debug/clk/clk_summary'

# 4) 源码门控位互斥性验证
python3 - <<'EOF'
pcie={'ACLK':{9,10,11,12,13,17,20,21,24},'PCLK':{22,26,28,29,31},
      'SCLK11':{0,8,12,16},'SCLK12':{8,12},'SCLK13':{28}}
ufs={'ACLK':{31},'PCLK':{30},'SCLK11':{20},'SCLK12':{4,16,24,28},'SCLK13':{24}}
for k in pcie: print(k, pcie[k]&ufs[k])
EOF
```
