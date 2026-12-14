# Wi-Fi 失联 E 轴：历史故障相关性、反证审计与控制变量实验设计

- 日期：2026-12-14 UTC
- 设备：Samsung SM-G9209（Exynos 7420，2.8 GiB RAM，3 GiB zram + 8 GiB UFS /swapfile，GNOME 48.7 Wayland）
- 范围：只读调查。未改源码、未刷机、未重启、未写 `/sys`；所有实验只写方案，本轮不执行。
- 在线只读复核：2026-12-14 12:39–12:41 UTC 经 `root@192.168.5.34` 读取 `journalctl`、`/proc/*`、`/sys/*`；当时为 #18 内核的一个新启动（`1dcd3743…`，约 12:34:29 UTC 起，查询时 uptime 约 310–373 s）。12:48 UTC 后补充只读核对 12-14 关联事件与历史 boot journal（§7）。

## 0. 结论先行

| 问题 | 评级 |
| --- | --- |
| 用户猜想（强形式）：**高 I/O 负载 + 内存回收压力是 Wi-Fi PCIe 失联的主因或必要条件** | **反驳**（历史证据不支持，见 §3 反证） |
| 用户猜想（弱形式）：**高负载/回收压力是提高失联概率的共因子之一** | **未定**（缺少故障时刻前的 PSI、vmstat、zram、diskstats 连续数据；只有 7 个故障样本） |
| CachyOS“拉源码到机械硬盘 → PCIe 网卡失联”类比 | **低可比性**，只能作为“PCIe 端点硬挂死”的现象类比，不足以作为负载因果证据（§4） |
| ASSOC-REJECT / station down 作为 PCIe 失联前兆 | **不支持作为可靠前兆**；可查的 6 个故障 boot 中仅 1 个在超时前 60 s 内有 ASSOC-REJECT，28 个关联事件簇中仅 2 个落在故障前 60 min；146 次中 87 次发生在无 PCIe 故障的 boot；12-14 事件再次给出反例（§7） |
| 故障 uptime 是否存在周期 | **未观察到固定周期**；7 个值跨 30 s–19.2 h，CV≈2.07（§2.5） |

一句话：现有记录中，**失联反复发生在启动早期、桌面空闲、相机测试结束 32 分钟后**；同时有多次**相机/SPlayer 重负载、多次触发热保护关机却 0 次 Wi-Fi 超时**。把这些放在一起，“高 I/O + 内存回收压力触发失联”的强版本站不住；但因为没有故障瞬间的内存/IO 遥测，弱版本尚待专门实验判定。

---

## 1. 方法与时间基准

### 1.1 证据来源

- 手机当前 journal（只读 SSH）：`journalctl --list-boots`、每个 boot 的 `journalctl -b N -k -o short-monotonic` 与全量用户态日志。
- `src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/`：`boots.log`、`summary.json`、`kernel.jsonl.gz`、`previous-kernel.jsonl.gz`、`prev-wireless.jsonl.gz`、`dbi.json`、`cfg.json`、`side.jsonl`。
- `src/linux-7.4-rc5-g9209-camera-build/wifi-diagnostic-20261213-0641/`：`after/health1.log`、`after/who.log`、`after/*`、`front-ae/*`。
- `src/linux-7.4-rc5-g9209-camera-build/camera-usb-20261211-1557/`、`camera-field-20261213-0421/`：`recorder-boots-check.log`、`wifi-state.log`、recovery 日志。
- 文档：
  - `docs/WiFi失步诊断-子代理报告-20261211.md`（boot 表、16 分钟周期分析）
  - `docs/WiFi第二次失联-静默断链取证-20261211.md`（12-11 ~ 12-13 全记录）
  - `docs/SM-G9209-WiFi失联与连接状态滞后-20261213.md`（#17 incident）
  - `docs/WiFi失联与IOMMU与基带三问题会诊报告-20261211.md`（2 小时浸泡测试）
  - `docs/SM-G9209-后摄性能与外设网络复查-20261212.md`（相机负载与热日志）
  - 更早的 `WiFi掉线根治-…-20261110.md`、`WiFi第二次故障-…-20261117.md`、`WiFi第三次故障-…-20261119.md`、`WiFi第四型-…-20261122.md`、`WiFi第五型-…-20261210.md`（不同故障型，未计入本型统计）

### 1.2 时间基准：必须区分 RTC 与 NTP 校时

手机没有可靠的跨重启 RTC；journal 中每个 boot 的“FIRST ENTRY”是**校时前的 RTC 时间**，经常滞后几分钟甚至数小时。kernel 的 monotonic uptime 可靠，故障时刻以 **monotonic 首次超时** 为准，UTC 取校时后的时间（各 boot 的 `clock set from HTTP Date` 或早期 NTP 步进）。典型例子：

| boot | RTC 首次记录 | 校时信息 | 校时后启动时刻 |
| --- | --- | --- | --- |
| `be39aa50`（#17 incident） | 12-13 12:01:58 UTC | mono 16.5 s 处 HTTP Date = 12:12:27 UTC，+614.8 s | 约 12:12:10 UTC |
| `347b39e4`（#15，30 s 故障） | 12-11 00:55:54 UTC（相当于 08:55 CST） | mono 16.4 s 处 HTTP Date = 12:28:26 UTC，+41538.6 s | 约 12:28:10 UTC |
| `f825e694`（#17 SPlayer/过热） | 12-13 10:27:04 UTC | HTTP Date 10:29:28 UTC，+126.7 s | 约 10:29:08 UTC |
| `1dcd3743`（当前 #18 新启动） | 12-14 07:48:56 UTC（15:48 CST） | HTTP Date 12:34:45 UTC，+17135.4 s | 约 12:34:29 UTC |

因此，文档中的“启动时间 12:01:58”“08:55:54”等是 RTC 值；本报告的 UTC 时刻已按上表校正。本地时间为 CST = UTC+8。

---

## 2. 完整故障时间线

### 2.1 本型（PCIe0 DBI/config 失联 / brcmf MSGBUF 超时）故障事件表

判定“本型”的公共特征：Wi-Fi 端点与根端口 DBI/config 读回 `0xffffffff`（部分早期事件仅保留连续 `Timeout on response` / MSI 冻结的日志）、IRQ47/IRQ58 冻结、modem PCIe1 正常、复位后需重启。7 次事件如下：

| # | UTC 时刻（本地 CST） | boot / 内核 | 首次超时 uptime | 当时设备在做什么 | 证据出处 |
| ---: | --- | --- | ---: | --- | --- |
| 1 | 约 12-10 14:20 UTC（22:20 CST） | boot ID 未留存 / pre-#15（`-dirty`） | 3444.03 s ≈ 57.4 min | 无日志留存，未知；只能确认是正常桌面使用期 | `WiFi失步诊断-子代理报告-20261211.md` §3.1 表（boot -4，Δ3428.3 s） |
| 2 | 12-10 15:12:37 UTC（23:12:37 CST） | `4ce26385…` / #11 | 1950.016 s = 32.5 min | GNOME 桌面；t=1918 出现 `vblank wait timed out` WARN；t=1960 调制解调器 EFS 同步日志；无相机/编译/大文件传输 | 手机 journal boot -15（`first timeout [1950.016047]`）；报告 §3.1 boot -3（Δ1933.7 s） |
| 3 | 12-10 16:32:58 UTC（12-11 00:32:58 CST） | `a45bf0bd…` / #15 | 3174.016 s = 52.9 min | GNOME 桌面；t≈3008–3014 BCM4358 蓝牙 HCI 下载/初始化；t=3011 打开 `gnome-control-center`；t=3005–3169 多个 SSH 会话；VoLTE 失败重试循环；无高 I/O | 手机 journal boot -13（`first timeout [3174.016072]`）；报告 §3.1 boot -1（Δ3157.7 s） |
| 4 | 12-10 17:16:26 UTC（12-11 01:16:26 CST） | `60b640a1…` / #15 | 981.024 s = 16.4 min | t=975.472 USB gadget 被拆（dwc3 `remote wakeup not configured`、usb0 地址撤销、SSH 登录会话关闭），5.5 s 后首次超时；t=982.6 灭屏；VoLTE 重试循环；无高 I/O | 手机 journal boot -12（`[981.024057]`）；报告 §3.1 boot 0（Δ965.5 s）及 §1.9 USB 事件时间线 |
| 5 | 12-11 12:28:40 UTC（20:28:40 CST） | `347b39e4…` / #15 | 30.030 s | 刚刚开机；t=12–15 GNOME 会话和桌面服务开始启动；无用户应用。属**启动极早期** | 手机 journal boot -9（`[30.030035]`）；`camera-field-20261213-0421/recorder-boots-check.log`；`camera-usb-20261211-1557/wifi-state.log`（两端 ID 全 1、IRQ58 冻结） |
| 6 | 12-12 11:54:16 UTC（19:54:16 CST） | `0beefccc…` / #16 | 69181.024 s = 19 h 13 min | 桌面空闲；最后一次相机基准 11:21:58 UTC 结束，距故障约 32 分钟；故障前后仅见 VoLTE 重试、Chatty 重启循环、attach.sh 状态日志；无相机/应用窗口 | 手机 journal boot -7（`[69181.024065]`）；`WiFi第二次失联…md` §“2026-12-12 首次捕获配置空间失联”（19:54:04 CST 端点 ID 先变全 1，19:54:11.059 内核首超时）；§“12 月 13 日…”第 779 行 |
| 7 | 12-13 14:01:15 UTC（22:01:15 CST） | `be39aa50…` / #17 | 6544.032 s = 1 h 49 min 04 s | 开机后桌面空闲；13:27:47–48 有一次 DPMS 灭屏再亮屏（距故障 33 分钟）；故障前窗口只有 `g9209-volte`、`arris-ddns` 后台失败循环；无相机、编译、文件传输或应用启动 | `wifi-incident-20261213-1806/summary.json`（first timeout receivedSec 6544.033，UTC 14:01:15.088）；`docs/SM-G9209-WiFi失联与连接状态滞后-20261213.md`；手机 journal boot -2；`kernel.jsonl.gz` |

> 事件 1 的 boot 已滚出 journal 保留窗口，时刻按 12-11 报告中的 Δ 值与相邻启动反推，误差可达分钟级；其 boot ID 与 config 读值不可考。事件 5/6/7 有 DBI/config 全 1 的现场证据；事件 2/3/4 的现场证据主要是连续 MSGBUF 超时与 MSI 冻结。事件 2 的 config ID 具体读值未留存（当时无完整观测通道）。

### 2.2 同日 08:00–13:00 UTC（#17 相关）到底在做什么

用户特别问到 12-13 14:01 失联之前的 08:00–13:00 UTC。按 journal 与文档：

| UTC 时段 | boot / 内核 | 活动 | Wi-Fi 结果 |
| --- | --- | --- | --- |
| 06:56–09:54 | `d5482dac…` / #17 | GNOME 桌面；约 09:45–09:52 进行前摄 AE/ISP 测试（`wifi-diagnostic-20261213-0641/front-ae/finaltest.log`、`after/ae-observer.log`，boot 为 d5482，t≈10362 s）；期间 6 次 LINK 断开（event=16/status=0/reason=1，短时 beacon 丢失）均自动重连 | **0 次 PCIe 超时**；健康复核 `after/health1.log`（09:30:41）：端点 `43e914e4`、根口 `a574144d`、NM 100、MSI 增长 |
| 09:56–09:57 | `43239e57…` / #17 | 开机 49.7 s 即报 `cluster0-thermal: critical temperature reached`，随后热保护关机；相机模块已加载 | **0 次 Wi-Fi 超时** |
| 09:59–10:27 | `a665f89b…` / #17 | GNOME 桌面、相机模块已加载；t=1624 s 报热保护关机（日志未保留前台应用名，未能确认是相机还是其他重负载） | **0 次 Wi-Fi 超时** |
| 10:29–12:01 | `f825e694…` / #17 | Electron `SPlayer` 在运行（`app-splayer-27832.scope`）；t=5475 s 起 cluster0-thermal critical 重复刷屏，12:01:57 热保护关机 | **0 次 Wi-Fi 超时**；`prev-wireless.jsonl.gz` 无 Timeout、无 scan error，Wi-Fi 曾正常关联 |
| 12:12–14:01 | `be39aa50…` / #17 | 桌面空闲；13:27:47 一次 DPMS 熄灭/点亮；无相机/应用；14:01:15 首次 MSGBUF 超时（uptime 6544 s） | **第 7 次本型故障** |

因此 08:00–13:00 的主要活动是：**前摄 AE/相机调试（09:45 附近）→ 相机/桌面热负载导致多次热保护关机（10:29–12:01 的 SPlayer 最明确）→ 12:12 重新启动后桌面空闲，1 h 49 min 后失联**。故障并非发生在相机测试或 SPlayer 播放当时。

### 2.3 无故障/长时间健康暴露（对照组）

| 时段（UTC） | boot / 内核 | 持续 | 期间的负载/活动 | 结果与出处 |
| --- | --- | --- | --- | --- |
| 约 12-09 05:12 → 12-10 14:40（反推） | boot -5（报告时编号），pre-#15 `-dirty` | **115,849 s ≈ 32 h 11 min** | 未记录具体负载（报告只给出时间） | **0 次超时**；`WiFi失步诊断-子代理报告-20261211.md` §3.1/§3.2 |
| 12-10 17:38:17 → 12-11 00:53:41 | `59fb4282…` / #15 | **26,128 s = 7 h 15 min**，0 次超时 | 含连续 2 小时 `g9209-wifi-soak` 浸泡测试（7207 s，真实 rx/tx 各 +1.7 MB，PASS）；之后继续运行 5 小时+ | `WiFi失联与IOMMU与基带三问题会诊报告-20261211.md` §6；手机 journal boot -11 |
| 12-11 16:41 → 12-12 11:54 | `0beefccc…` / #16 | 故障前 19 h 13 min（该 boot 总计 38 h 13 min） | 该 boot 内有后摄/前摄测试、GNOME 桌面、多次 rebuild/测试；故障前 32 分钟相机基准已结束，处于空闲 | 故障前 19 h 无 PCIe 事件；最后一次相机基准 19:21:58 CST；手机 journal boot -7；`WiFi第二次失联…md` |
| 12-13 06:56 → 09:54 | `d5482dac…` / #17 | 2 h 58 min | 前摄 AE/ISP 测试 + GNOME；6 次短时关联断开（非 PCIe 故障） | **0 次 PCIe 超时**；`after/health1.log`、`after/wifi-0945.jsonl.gz` |
| 12-13 10:29 → 12:01 | `f825e694…` / #17 | 1 h 32 min 49 s | **SPlayer Electron 重负载**，SoC 达到 critical 温度并硬件保护关机 | **0 次 Wi-Fi 超时**；`previous-kernel.jsonl.gz`、`prev-wireless.jsonl.gz` |
| 12-13 18:36 → 12-14 07:49 | `934f0326…` / #18 | **13 h 12 min** | 常规桌面/后台服务（前一次 #18 启动；之后约 4 h 45 min 未运行） | **0 次超时**；手机 journal boot -1 |
| 12-14 12:34 → 查询时 | `1dcd3743…` / #18 | ≥6 min（查询时 310–373 s） | 新启动；Wi-Fi 已关联（`100 connected`），端点/根口 `43e914e4`/`a574144d`，IRQ58 在增长 | **0 次超时**；手机 journal boot 0 与 `/proc` 只读检查 |
| 12-13 09:56–10:27 | `43239e57…`、`a665f89b…` / #17 | 65.6 s、1640 s | 两次均因热保护关机（t=49.7 s、1624 s） | 均 **0 次 Wi-Fi 超时** |

短于 15 分钟的零故障 boot（`58ff7ec7…` 881 s、`8c85d…` 151 s、`2f64…` 938 s）未单列，但都 0 次超时（附录 A）。

> 重要更正：共享事实里的“#18 从 12-13 18:18 到 12-14 15:49 共约 21.5 h”把本地 CST 的 `15:49` 当成了 UTC。实际 #18 第一次启动是 12-13 18:36 UTC → 12-14 07:49 UTC，**13 h 12 min**；07:49–12:34 UTC 之间手机未运行（约 4 h 45 min）；12-14 12:34 UTC 是新的 #18 启动（当前在线）。#18 的已确认无故障暴露是 **13.2 h + 当前 ~6 min**，不是 21.5 h。

### 2.4 更早的、不同故障型的历史（不计入上面 7 次）

这些大多运行在 6.6/p4xx 内核，表现和触发机制与当前 `7.4-rc5` 的 PCIe0 DBI 全 1 不同型，只作为背景：

| 日期 | 内核 | 现象/定性 | 是否本型 |
| --- | --- | --- | --- |
| 11-10 前 | p409（6.6.0-dirty #18） | 开机约 21.5 h 后固件 hang、PCIe link death、MMIO `0xffffffff`；当时归因于“PHY 参考时钟未被驱动持有”（A 型） | 症状相近，代际不同；当时无本型 DBI/CLK 证据链 |
| 11-17 | p411（#22） | 运行 4 天 1 h（首超时 346,365 s）后固件 MSGBUF 环失步；PCIe 设备仍在、可读；unbind/bind 可恢复（B 型） | 否 |
| 11-19 | p412（#22） | CPU 热插拔打断 PCI-MSI 亲和性，`IRQ48/57: set affinity failed(-22)`；msgbuf 超时=0（C 型） | 否 |
| 11-22 | p412（#22） | NetworkManager MAC 随机化造成自我断连循环，所有 DISCONNECTED 均 `locally_generated=1`（D 型） | 否 |
| 12-10 | — | “第五型”：固件失步 + 看门狗判断缺陷 + 共享时钟事故（诊断过程中造成） | 否 |

出处：`docs/WiFi掉线根治-时钟与MSI双修复-20261110.md`、`docs/WiFi第二次故障-B型固件挂死与自动恢复-20261117.md`、`docs/WiFi第三次故障-CPU热插拔打断MSI-Three故障型总结-20261119.md`、`docs/WiFi第四型-NM的MAC随机化导致自我断连-20261122.md`、`docs/WiFi第五型-固件失步叠加看门狗缺陷与共享时钟事故-20261210.md`。

### 2.5 故障 uptime 分布：是否有周期？

7 个首次超时 uptime（秒）：
`30.030, 981.024, 1950.016, 3174.016, 3444.03, 6544.032, 69181.024`

- 均值 12,186 s = **3.39 h**；中位数 3,174 s = **52.9 min**；样本标准差 25,219 s；CV = **2.07**；四分位约 981 / 3174 / 6544 s。
- 相邻差：951、969、1224、270、3100、62637 s，没有任何常数间隔。
- 除以 960 s：0.031、1.022、2.031、3.306、3.588、6.817、72.064 倍——`981` 和 `1950` 接近 1×/2× 只是巧合；其余完全不对称。
- 12-11 报告中的四个“关联后 Δ”：965.5、1933.7、3157.7、3428.3 s；相邻差 968.2、1224.0、270.6 s，也无周期。
- 32 小时零故障 boot 若存在 960 s 周期，应有约 120 次复发，实际为 **0**。
- 已知无故障暴露合计约 **58.29 h**（11 个 boot，含 32 h boot），有故障暴露合计 **23.70 h**（7 个 boot 的故障前时间），总计 **81.98 h**。若粗略按平稳过程估计，事件率约 **0.085 次/h**，平均间隔 11.7 h；但 30 s 与 69,181 s 同处一个分布，说明过程**不是恒定速率泊松**，或至少受 boot/启动状态强烈影响。样本只有 7 个，不足以断言具体分布，只能明确否定“固定 16 分钟周期”。

---

## 3. 反证与支持证据审计

### 3.1 反证 A：低负载/空闲/启动早期发生的故障

1. **#5（`347b39e4`, #15）在开机 30.03 s 首次超时**。journal 显示此时 GNOME 会话刚开始（gdm-autologin 约 t=13 s，gnome-session 约 t=15 s），没有任何用户应用、没有编译、没有大文件传输、没有内存回收告警。这是“高负载→失联”最强的反例：**刚加电 30 秒就死**。同 boot 后续在 t=13628 s 仍有超时，持续到 boot 结束，证明是同一持续型故障。
2. **#4（`60b640a1`, #15）在 981 s（16 分钟）首次超时**。之前只有桌面启动；距首次超时 5.5 s 的事件是 USB gadget 拆除，之后 1.6 s 灭屏。无高 I/O、无内存压力迹象。
3. **#6（`0beefccc`, #16）在 69,181 s（19 h 13 min）首次超时**。文档确认前一段相机基准在 19:21:58 CST（11:21:58 UTC）结束，距 11:54:04 UTC 的端点全 1 约 **32 分钟**；故障窗口内只有 VoLTE/Chatty/attach 后台循环，无相机或应用窗口（手机 journal boot -7，t=68,900–69,200）。
4. **#7（`be39aa50`, #17）在 6544 s 首次超时**。故障前 33 分钟只有一次 DPMS 开关；窗口内无新应用、无相机、无编译；只有后台 VoLTE/arris 失败循环（手机 journal boot -2，t=6300–6600）。  
5. **事件 2/3**（`4ce26385`, `a45bf0bd`）的同一窗口也只是 GNOME 桌面、蓝牙初始化、SSH 会话与后台 VoLTE 重试，没有编译/大文件/相机高负载。
6. 手机当前空闲态实测（12-14 12:39 UTC）：`free -h` 2.8 GiB 总内存中 used 1.8 GiB、available 1.0 GiB；`/proc/swaps` 显示 `/swapfile` used **0**、`/dev/zram0` used **38,364 KiB / 3,145,724 KiB**；`/proc/pressure/memory` avg10=0.00、avg60=0.00、avg300=0.02。也就是说“GNOME 常驻压力”在空闲时并没有造成持续回收；7 GiB swap 余量、3 GiB zram 基本空闲。

### 3.2 反证 B：长时间高负载/热压力却没有故障

1. **`f825e694`（#17）**：Electron SPlayer 运行，从 10:29:08 UTC 跑到 12:01:57 UTC（**1 h 32 min**），并在 12:00:24 起达到 `cluster0-thermal: critical temperature reached`，反复触发硬保护（`reboot: HARDWARE PROTECTION shutdown (Temperature too high)`）；`prev-wireless.jsonl.gz` 中 **0 次 Timeout、0 次 scan error**，Wi-Fi 曾正常 CONNECTED；在该持续视频播放、SoC 达到 critical 温度的时段里 PCIe0 没有失联。
2. **`43239e57`、`a665f89b`（#17）**：两次都在 49.7 s / 1624 s 触发热保护关机；Wi-Fi 0 次超时。
3. **`d5482dac`（#17）**：约 09:45 还在做前摄 AE/ISP 测试（RAW10、IPA 等），boot 持续 2 h 58 min；PCIe 0 次超时，只有 6 次短时 beacon 丢失（event 16/status 0/reason 1），每次配置 ID 正常、MSI 继续增长。
4. **`59fb4282`（#15）**：**7 h 15 min 零超时**，包含 2 h soak PASS 与真实 1.7 MB 上下行流量；同一 #15 内核的其他 boot 可在 30 s、981 s、1933.7 s、3157.7 s 失联——说明结果不是内核版本或“必然触发”能解释的。
5. **32 h boot（pre-#15）**：115,849 s 零超时。
6. **`0beefccc`（#16）**：失联前已在该 boot 内运行 19 h 13 min，期间做过相机测试与桌面使用；不是“开机后一有负载就死”。（该 boot 的后续 19 h 处于 Wi-Fi 已死状态。）
7. **`934f0326`（#18）**：13 h 12 min 零超时；#18 目前累计无故障暴露约 13.3 h。

### 3.3 反证 C：故障签名与“瞬时回收压力”不符

- 故障后 **PCIe config/DBI 全部读回 `0xffffffff`**，根端口与端点同时；`IRQ_SPECIAL` 的断链状态位（bit 2）置位，MSI/IRQ58 计数冻结；modem PCIe1 正常、无 AER 错误。这个状态在内存压力消失后仍持续数小时（#16 12-12 11:54 → 12-13 06:54 约 19 h；#17 be39aa50 14:01 → 18:35 约 4.5 h），直到重启。若是 Linux 页面回收造成的短暂 CPU/锁/调度停顿，在压力释放后应恢复；与“一次性进入不可逆坏状态”不一致。
- 在手机可见的 16 个 boot 的全部内核日志中检索 `out of memory|oom-kill|Killed process|page allocation failure|hung_task|blocked for more than|self-detected stall|soft lockup|hard LOCKUP`，**命中数全部为 0**（检索脚本见附录 B）。这只说明没有达到 OOM/完全挂死的程度，尚不足以排除温和压力；但至少没有一次故障伴随 OOM 或回收失败风暴。
- 故障时刻与 zram 重压服务没有对齐证据：`g9209-zram-recompress.service` 只处理 `huge_idle`、`max_pages=8192`、Nice=19、IO 调度 idle；在 boot -7/-2/-1 的 journal 中无该服务的触发记录（定时器当前存在，约每小时一次），尚无证据与任何一次故障建立时间关联。需要在实验里显式记录该定时器触发时刻。
- 当前 swap 使用极低（zram 38 MiB、swapfile 0），说明 11 GiB 的“容量”并未被日常桌面真正用满；纯粹因为“配置了 8 GiB swapfile”就推断持续回收压力，缺乏实测支持。

### 3.4 支持证据到底有什么？（弱证据/待验证）

- **没有**任何一次故障能对应到“高 I/O + 内存回收压力”的时间段；没有 PSI、vmstat、zram `mm_stat`、diskstats 的故障前记录，因此**正相关也没有被建立**。
- 可观察到的少量邻近事件，性质是**系统状态切换**而不是高负载：
  - 事件 4：首次超时前 5.5 s 有 USB gadget 拆除（dwc3，与 PCIe0/1、UFS 同属 CMU_FSYS1 域）；
  - 事件 3：故障前约 2.5 分钟有 BCM4358 蓝牙 HCI 初始化、`gnome-control-center` 启动、多个 SSH 会话；
  - 事件 2：故障前 32 s 出现显示 vblank 等待超时 WARN；故障后 10 s 有 modem EFS 同步日志（RAM-only）；
  - 事件 6/7：只有后台 VoLTE/arris/Chatty 循环；
  - 事件 1/5：无任何前兆记录。
- 这些事件在其他失联 boot 中并不重复出现（例如 dwc3 拆除只在事件 4 前 5.5 s 出现），所以均不足以作为主因，只能作为“触发更像偶发状态切换/竞态”的线索。它们也提示需要把**时钟域/共享门控/电源状态**作为独立假设（由 D 轴/C 轴负责）与负载假设并行验证。
- 早期 #11（`4ce26385`）已经失联（1950 s），说明问题**不始于 #15 的 pcie1 fixed-clock 桩**；但也不足以因此排除时钟/CCF 路径——只是“#15 引入”这个因果说法不成立。

### 3.5 最终评级（对用户猜想）

| 层级 | 评级 | 理由 |
| --- | --- | --- |
| 强版本：高 I/O + 回收压力是主因/必要条件 | **反驳** | 启动 30 s、相机测试结束 32 min 后、无应用窗口期间的多次失联；长时间相机/SPlayer/热保护负载下 0 次 PCIe 超时；无 OOM/alloc failure 签名；故障不可逆并持续数小时，与瞬时压力释放不符 |
| 弱版本：可能作为概率共因子之一 | **未定** | 缺少故障瞬间的 PSI/vmstat/zram/diskstats；样本仅 7 次；尚不足以排除“压力增大某些状态切换概率”的小效应。需 §5 实验专门证伪 |
| 替代方向 | 至少有同等甚至更高优先级 | 共享 CMU_FSYS1 时钟门控/电源状态、PCIe 根端口/端点 PHY、固件/brcmf 驱动路径、USB/显示/蓝牙等状态切换。历史上已有 A/B/C/D/I/OMMU 多类机制线索 |

---

## 4. CachyOS 主力机类比的可比性评估

| 维度 | SM-G9209（当前对象） | 用户 CachyOS x86 主机 | 可比性 |
| --- | --- | --- | --- |
| 存储 | UFS 2.0（`15570000.ufs`）在 SoC 内部；与 PCIe0/1、dwc3 同属 CMU_FSYS1 时钟域 | 机械硬盘（SATA/AHCI 或 USB-SATA），经 x86 PCH/根复合体；与 PCIe 网卡无“共享时钟门”关系（通常共享 PCH PCIe/link power 管理） | 低 |
| Wi-Fi 网卡 | BCM4358，PCIe0（Exynos DesignWare 控制器），内建 brcmfmac | 未知厂商 PCIe 网卡；x86 根复合体/驱动不同 | 低 |
| I/O 负载来源 | RAM 小、zram+UFS swap、GNOME/相机；历史故障时均无高 I/O 证据 | 拉 LineageOS 源码：网络下载 + 机械硬盘大量顺序/随机写入；内存通常充足，未必有内存回收压力 | 低（而且“回收压力”在桌面机上未必成立） |
| 故障表现 | 端点+根端口 config/DBI `0xffffffff`，IRQ 冻结，modem PCIe1 正常；软件复位无效 | “PCIe 网卡失联，必须彻底断电才恢复”（无 `lspci/dmesg/AER/时钟` 记录） | 仅现象层相似（PCIe 端点硬挂死、需冷启动），因果层不可比 |
| “彻底断电才恢复”的含义 | 可能是端点/PHY/控制器/相关电源域卡死；当前证据不区分 | 同样可能是 ASPM/电源轨/IOMMU/驱动/网卡固件挂死；机械硬盘启停导致的电源纹波/12V 跌落同样可能 | 只能提示排查 PCIe/电源/时钟/端点方向，不足以推出“高 I/O+回收压力” |
| 可能的共同点 | 都是 PCIe 相关硬挂死；都需 power cycle | 同左 | 仅作为“可疑故障类”参考 |

**结论**：这个类比**不足以作为支持用户猜想的证据**。如果 CachyOS 事件可复现，建议单独收集该机发生时的 `dmesg`、`journalctl -k`、`lspci -vv`、`/sys/bus/pci/devices/*/aer_dev_*`、`power/runtime_status`、ASPM 状态与硬盘/电源日志；不要把“x86 上拉源码到 HDD”直接外推为 Exynos UFS + BCM4358 的机制。

---

## 5. 控制变量实验设计（本轮只设计，不执行）

### 5.1 设计原则

1. **保留容量与重负载能力**：所有 arm 都保持 8 GiB `/swapfile` + 3 GiB zram 的总容量不降低，也不通过关闭 swap/zram、压低应用负载、限频来“消除”故障。干预只改变“负载类别/内存回收策略/内核时钟电源配置”，并且每臂校验容量、可用内存和负载指标等价。
2. **单一变量**：一次只改一个维度（压力有无、I/O 类型、回收策略、内核配置）；同一实验内其他条件（内核构建、AP、GNOME、屏幕策略、充电状态、环境温度）保持一致。随机/交替安排 ABBA 或 coin-flip，减少时间趋势与热历史偏倚。
3. **测量本身不成为变量**：高采样率指标写入 `/run`（tmpfs）环形缓冲，不写 UFS（避免给 UFS I/O 和回写增加噪声）；只在故障触发时一次性落盘事件窗口（建议 ≤数 MB）。对比各 arm 时观测器版本、采样频率、配置读取频率保持一致；观测器 CPU 开销目标 <2% 单核，并显式测量。
4. **故障判据预先固定并自动判定**：
   - 主判据（PCIe0 失联）：根端口 `0000:00:00.0` 与端点 `0000:01:00.0` 的 vendor/device ID 以 ≥200 ms 间隔连续两次读回 `0xffffffff`；或 DBI 读值全 1；或既有 ELBI 侧带显示断链状态位（`IRQ_SPECIAL[2]=1` / `IRQ_EN_SPECIAL[0]=1`）且 MSI 计数冻结。首次故障时刻以**首次 `brcmf_msgbuf_query_dcmd: Timeout` 的 monotonic 时间**为准（同时记录 config 首次坏的时间）。
   - 次判据（仅关联层）：`CTRL-EVENT-DISCONNECTED`/carrier down 但双端 ID 正常、MSI 继续增长——单独分类，不计入主判据。
   - 删失：热保护关机、用户重启、供电中断等未发生主判据前的事件按 competing event 处理并记录。
5. **统计功效先算清**：历史 7 次 / 81.98 h ≈ **0.085 次/h**（粗略基线）。按泊松近似，要在 α=0.05（单侧）下以 80% 功效检测 **HR=3**，约需 **80 h/臂（160 h 总暴露）**；HR=4 约需 40–50 h/臂；HR=2 需要数百 h/臂，短期内不现实。6 h/臂×3 对（36 h 总量）对 HR=3 的功效仅约 18%，只能作为**筛选/抓现场**，不足以当作“证伪成功”。因此建议先做筛选，再累计暴露；分析用事件发生时刻的 case-crossover（故障前 1/5/30 min 与同 boot 其余时间的 PSI/reclaim 对比）补充二值结局的信息量。

### 5.2 必做前置：E0 低开销自然史抓取（72 h）

- **目的**：拿到任何自然故障前 1–30 min 的完整遥测；同时建立各指标基线分布和观察器开销。
- **变量**：无（被动观察）；按日常使用，不强制高负载。
- **对照**：每个 boot 自身作为对照；任何故障窗口 vs boot 内其它时间。
- **指标**（采集频率见 5.3）：PSI、vmstat、meminfo、swaps、zram、diskstats、interrupts、thermal、CPU freq、clk_summary、PCIe 侧带、low-rate config ID。
- **判据**：若 72 h 内发生故障，检查首次超时前 5/30 min 的 PSI memory/io、direct reclaim、swap-in/out、UFS await 是否处于历史高分位；若没有故障，得到基线。
- **时长**：72 h 连续（可分 3×24 h 日间重连）；观察器目标 CPU <2% 单核、稳态磁盘写入 0（只在事件时落盘）。

### 5.3 指标清单与采集方式

| 类别 | 指标/文件 | 采样 | 用途 |
| --- | --- | --- | --- |
| PSI | `/proc/pressure/memory`, `/proc/pressure/io`, `/proc/pressure/cpu`（some/full avg10/60/300/total） | 1 s | 直接量化内存/IO 回收停顿压力；实验 1 的操纵检查 |
| 内存/回收 | `/proc/vmstat`：`pgscan_direct*`, `pgscan_kswapd*`, `pgsteal_*`, `allocstall_*`, `compact_*`, `pgmajfault`, `workingset_refault`, `nr_free_pages`, `nr_dirty`, `nr_writeback`, `nr_anon`, `nr_file`, `nr_slab`, `zswpin/zswpout`, `pswpin/pswpout` | 1–5 s | 证明是否真的发生直接回收、kswapd、压缩、换页 |
| 内存 | `/proc/meminfo`（MemAvailable/SwapCached/SwapFree/Dirty/Writeback） | 1–5 s | 内存余量、脏页、回写 |
| swap | `/proc/swaps`；`/sys/block/zram0/comp_algorithm`, `disksize`, `mm_stat`, `stat`, `io_stat` | 1–5 s | zram vs swapfile 使用率、压缩率、越界换出（`orig_data_size`、`compr_data_size`、`mem_used_total`、`pages_compacted`、`huge_pages`） |
| 块 I/O | `/proc/diskstats`（sda、sda20），`/sys/block/sda/stat`；UFS 错误计数（可读时） | 1 s | UFS 吞吐/延迟/队列、是否有写回尖峰或错误 |
| 中断 | `/proc/interrupts` 行 47、58、81、85、65（UFS）；IRQ58 各 CPU 求和、增量、最后增长时间 | 1 s | 主判据：IRQ58 冻结；对照 PCIe1/UFS |
| PCIe 健康 | 被动 ELBI 侧带（经既有 `g9209-pcie-trace.py --sideband-only`：IRQ_SPECIAL/EN_SPECIAL/IRQ_LEVEL/IRQ_PULSE、LTSSM、DSTATE、PMU、Q-channel）；`/sys/bus/platform/devices/157b0000.pcie/wifi_dbi_history`、`wifi_cfg_history`（仅在事件后读） | 侧带 1 s；config ID 只在健康时低频（≤1/min）或事件触发 | 识别物理断链前的变化，避免高频 config 读的观察者效应 |
| PCIe 配置/AER | `/sys/bus/pci/devices/0000:00:00.0|01:00.0/{config,vendor,device,current_link_speed,current_link_width,power/runtime_status,power/runtime_suspended_time,aer_dev_*}`；modem `0001:*` 对照 | 30 s 或仅事件时 | 端点/根口是否消失、是否 AER、是否 runtime PM |
| 时钟/电源 | `/sys/kernel/debug/clk/clk_summary` 过滤 `sclk_phy_fsys1`, `sclk_phy_fsys1_26m`, `aclk_fsys1_200`, UFS/PCIe1 对应时钟；`/sys/kernel/debug/regulator/regulator_summary`（只读）；WL_EN/PERST 侧带 | 30–60 s | 观察 CMU_FSYS1 共享时钟/稳压器状态（注意 fixed-clock 账本局限） |
| 温度/CPU | `/sys/class/thermal/thermal_zone*/temp`、cooling devices、`/proc/stat`、`/proc/loadavg`、cpufreq `scaling_cur_freq`、`/sys/class/power_supply/*`（充电/电流/电池温度） | 1–5 s | 识别热删失、CPU 频率/负载与功率混淆 |
| 无线/网络 | `/sys/class/net/wlp1s0/{carrier,operstate,statistics/*}`、`iw dev wlp1s0 link`（低频）、`/proc/net/wireless` | 5–10 s | 区分离线是关联层还是 PCIe 层；RSSI 对照 |
| 文件/日志 | kernel+userspace journal、`dmesg`；ftrace（若启用）irq 事件、`sched_switch` 仅限短时诊断 | 持续低开销环形；事件时冻结 | 保留首次超时、watchdog、USB/显示/蓝牙等状态切换前因 |

> 指标读取均须只读；`wifi_dbi_history` 等 sysfs 历史文件在 #17/#18 诊断构建中存在，若实验内核缺少该文件则记录“缺失”，不要为了采样额外增加 config 读取。

### 5.4 实验 E1：内存回收压力 vs 同条件空闲（直接证伪“高回收压力→失联”）

| 项 | 内容 |
| --- | --- |
| 问题 | 在 swap 容量、GNOME、AP、内核完全相同的条件下，持续直接回收 + zram/UFS 换页是否提高 PCIe0 失联率？ |
| 自变量 | 压力 arm：专用 cgroup（如 `/sys/fs/cgroup/wifi-exp`）内运行内存压力负载，使 PSI memory some avg10 持续处于高分位（目标 ≥20%，以 pilot 校准），并实际触发 direct reclaim 和 zram 压缩/换出；不降低 swap 容量、不限制系统总体可分配内存。空闲 arm：无额外负载。其余全部固定。 |
| 负载校准 | 2.8 GiB RAM/3 GiB zram/8 GiB swapfile 下，anonymous 分配从约 3–4 GiB 虚存起步，cgroup `memory.max` 约 2.5 GiB、`memory.swap.max` 保留 ≥10 GiB；以 `stress-ng --vm` 或等价小程序持续 touch/recycle，使 SwapFree/swapfile 与 zram 指标都有可观测变化，同时 ssh/观察器不在该 cgroup 内，避免 OOM 杀会话。Pilot 以 PSI、直接回收、swap I/O 校准（未校准前不要进入正式块）。 |
| 对照 | 同一手机/内核/boot 或随机 boot 序列；空闲 arm 使用相同的观察器、相同屏幕策略/亮度、相同充电状态、同一 AP；ABBA 顺序或随机 6 h 块。 |
| 操纵检查 | 压力 arm：PSI memory some avg10 ≥20% 覆盖 ≥80% 块时长，且 vmstat 直接回收/换页计数与 zram 压缩活动显著高于 idle；idle arm：PSI memory avg10 <1% 覆盖 ≥95%。不满足则块作废/记为“未暴露”。 |
| 主判据 | 预先定义的 PCIe0 主事件（§5.1）。比较两臂事件率/时间到事件；记录首次超时与事件前 5/30 min PSI/reclaim/IO 指标。 |
| 次判据 | IRQ58 最大采样间隔、dcmd 超时计数、swap 读写量、PSI 积分、温度、观察器开销。 |
| 决策 | 压力 arm 事件率显著更高（如 95% CI 下界 >1）且事件前确有高 PSI → 支持弱/强猜想；两臂无差异或压力 arm 0 事件、idle arm 有事件 → 反驳强版本；压力 arm 的故障发生在低 PSI 间隙 → 反对急性压力触发（需考虑延时）。 |
| 时长与样本量 | 筛选：每块 6 h，随机 3 对（36 h 总）；之后若需要判定 HR=3，将累计暴露扩至约 80 h/臂（160 h 总，跨 2–3 周，与 E0 共用观察器）。 |

### 5.5 实验 E2：I/O 类型隔离（UFS 写压力 / zram 回收 / CPU-热 / 空闲 四臂）

| arm | 变量 | 关键控制/校准 | 验证的假设路径 |
| --- | --- | --- | --- |
| A（UFS-I/O） | 对 rootfs 上独立的 2 GiB 测试文件做受控 4K/1M 随机/顺序读写并 `fsync`/`O_DIRECT`，使 `/proc/diskstats` 的 UFS 吞吐/await 明显升高；不制造大 anonymous 压力 | 使用 O_DIRECT+fdatasync 减少 page cache 回收混淆；测试文件独立于 `/swapfile`；监控 PSI io 与 vmstat 脏页；磁盘空间留足（当前 root 约 5.9 GB 空闲，文件 ≤2 GiB） | UFS 写回/块层 → 共享时钟/PCIe |
| B（zram/回收） | cgroup 内 anonymous 分配/回收，使 zram 压缩/解压与直接回收显著升高，同时尽量让 swapfile 增量 ≈0（监控 `/proc/swaps`；若未能做到，则改按“实际发生的 zram vs swapfile I/O”分层分析） | 不写大文件；将 zram 活动与 UFS 活动分开记录；PSI memory 校准 | 内存回收/zram 压缩 → CPU/锁/IRQ 饥饿 |
| C（CPU/热） | `stress-ng --cpu` 等产生与 A/B 相同 CPU 利用率/功率量级的纯计算负载，使温度轨迹尽量匹配 A/B；不额外产生块 I/O 或大 anonymous 分配 | 温度作为协变量；若 C 比 A/B 更热，加一个纯热 pad/播放等对照；不超过硬件热保护线（提前设 80–85 °C 停机阈值，仅用于设备保护，不作为最终限制负载的手段） | CPU 抢占/热/电源 → PCIe |
| D（空闲） | 无额外负载 | 与其他 arm 相同屏幕/AP/观察器 | 基线 |

- **对照与顺序**：每臂 4 h，拉丁方/随机顺序，先做 2 轮（4 臂 ×4 h ×2 = 32 h 筛选）；每臂前后留 30 min 稳定期，同一 AP、同一充电状态、同环境温度。不同 arm 间若温度不可匹配，则在分析中把温度作为协变量并报告不可匹配。
- **主判据**：同 §5.1 的 PCIe0 事件；**次判据**：中间机制指标——IRQ58 冻结前最大间隔、dmesg 超时计数、UFS await/util、PSI memory/io 曲线、zram 压缩/换出率、温度、brcmf dcmd 错误率。
- **决策矩阵**：仅 A 事件 → 支持 UFS 块 I/O 路径；仅 B → 支持回收/zram 路径；C 也有 → 支持“任意高应力/热”泛化机制；A/B/C/D 都无 → 当前证据更反对负载/回收假说（但功效有限，需延长或看中间指标变化）；A/B 失败而 C/D 正常 → 可把范围缩小到 I/O 或回收，而不是 CPU/热。若中间指标在所有 arm 都无变化，可作为机制不成立的强证据，避免仅靠稀疏二值事件空等数周。
- **时长**：筛选 32 h；若某一 arm 出现中间信号，再以 80 h/臂目标扩展（HR=3 功效约 0.8；见 §5.1）。

### 5.6 实验 E3：保持 swap 容量不变的内存管理策略 A/B（同重负载）

| 项 | 内容 |
| --- | --- |
| 目的 | **不限制负载、不缩小 swap**，只改变内存回收实现路径，看失联率是否随策略变化；若变化，说明回收路径确有贡献，并可能找到“保留容量/重负载”的根治方向；若不变，进一步反驳内存假说。 |
| 固定负载 | 所有臂使用完全相同的高压力负载（建议 E1 的压力负载 + E2-A 的 UFS 同步写组合，持续时间、cgroup 参数、文件操作逐项相同）；每隔固定时间记录 PSI、vmstat、zram、diskstats，确保两臂实际回收/IO 工作量等价。 |
| 策略 P0（当前） | zram 3 GiB（lz4 + lz4hc）、`/swapfile` 8 GiB、swappiness 150、`g9209-zram-recompress.service/timer` 开启（Nice=19、`type=huge_idle max_pages=8192`）。 |
| 策略 P1（只停 hourly recompress） | 保持 3 GiB zram + 8 GiB swapfile 容量、swappiness 150、负载完全不变；仅停止/屏蔽 `g9209-zram-recompress.timer`。 |
| 策略 P2（可选，需另行构建/部署） | 保持总 swap 容量不降，改变 zram 压缩算法或优先级（例如 zstd 或 lzo-rle，3 GiB zram + 8 GiB swapfile 不动）；如选扩大 zram 到 4 GiB，则总容量增加、swapfile 仍保留 8 GiB。P2 涉及配置/重启，只在第二阶段、经授权并有 BOOT 备份后实施。 |
| 对照 | P0 vs P1（以及可选的 P2）；6 h 块，2 对起步（24 h 筛选），ABBA 交叉；相同 AP/内核/温度/观察器。 |
| 判据 | 在压力指标等价（PSI/reclaim/swap 工作量差异在预设容差内）的条件下，若 P1/P2 的事件率或中间指标显著低于 P0 → 支持“zram/reclaim 策略”路径，且得到容量保持的候选修复；若三臂相同或 P1 反而更差 → 反驳 zram 策略作为主因。 |
| 时长 | 筛选 24 h；若有必要按 HR=3 扩展到约 40–80 h/臂（同 §5.1 功效说明）。 |

### 5.7 实验 E4：正交归因控制（同一重负载下只改非内存变量）

- **目的**：若负载假说为真，失联率应主要由负载决定，而不应由内核时钟/PCIe 电源配置决定。反之，在相同高负载下改变 pcie1/CMU_FSYS1 时钟或 ASPM/PMU 配置（例如恢复真实 CCF 门控 vs #15 的 fixed-clock 桩；或 #16/#17/#18 内核之一），若失联率显著变化，则内存假说被边缘化。此项与 D 轴/C 轴共享，实验方案需由他们提供可回滚的候选构建。
- **变量**：内核构建/时钟门控/PCIe PM 配置（单变量）；**对照**：同一压力负载、同一手机、同一 AP、同一观察器；容量/swap 配置不变。
- **设计**：至少 2 个内核配置 × 6 h × 3 对（36 h 筛选）；若发生故障，比较首次超时前侧带 IRQ_SPECIAL/EN_SPECIAL、clk_summary、PMU/Q-channel 与 DBI 读值。需要第二阶段的构建、BOOT 备份与授权；本轮不执行。
- **判据**：负载指标（PSI/vmstat/diskstats/温度）两臂等价的前提下，事件率随内核配置改变 → 支持时钟/电源/驱动路径，反对“纯负载”解释；两臂事件率相同且只随负载变化 → 支持负载路径。若两臂都无事件，样本不足，延长暴露或只报告中间指标。
- **时长**：36 h 筛选；按 HR=3 需累计 ≥80 h/臂（与 E3 可部分复用同一内核构建）。

### 5.8 实验执行顺序与总时长

| 阶段 | 内容 | 目的 | 最短时长 |
| --- | --- | --- | --- |
| 0 | E0 自然史遥测 | 拿到故障前数据/基线，并校准观察器开销 | 72 h（可与日常使用并行） |
| 1 | E1 压力 vs 空闲筛选 | 直接检验强负载假说；先看中间指标与事件前 PSI | 36 h（3×6 h×2） |
| 2 | E2 四臂隔离筛选 | 区分 UFS I/O / zram 回收 / CPU 热 | 32 h（4 h×4×2） |
| 3 | E3 容量保持策略 A/B 筛选 | 若回收路径有贡献，找不牺牲容量的候选策略 | 24 h（6 h×2 对） |
| 4 | E4 正交内核/时钟控制（条件执行） | 排除纯负载解释、与 D/C 轴对照 | 36 h 筛选 |
| 扩展 | E1/E2/E3 任一有信号时，按 80 h/臂补足功效（目标 HR=3，80% 功效），或累积 ≥2 次故障后做 case-crossover | 统计判定 | 数周，按可用性排程 |

> 以上均为**方案**；阶段 0 也需要先获得用户授权，并保持现有恢复脚本、BOOT 备份、观察器版本不变。任何单次“没有复现”都不足以证明根除；报告时同时给出暴露小时数、事件计数和功效。

---

## 6. 关键结论（给 lead 的要点）

1. **历史本型故障共 7 次**，不是 4 次：uptime 30.03 / 981.02 / 1950.02 / 3174.02 / 3444.03 / 6544.03 / 69181.02 s；7 次 / 约 81.98 h 观察量；中位 52.9 min、均值 3.39 h、CV 2.07；无固定周期。
2. **最强的反证**：`347b39e4`（#15）在开机 **30.03 s**、GNOME 刚启动时首次超时；`be39aa50`（#17）在桌面空闲窗口（故障前 33 min 内仅一次 DPMS）于 6544 s 失联；`0beefccc`（#16）首次超时发生在最后一次相机基准结束 **32 min 后**、无应用窗口。
3. **最强的“高负载无故障”反证**：`f825e694`（#17）SPlayer 播放 1 h 32 min 到热保护关机，Wi-Fi **0 次超时**；`d5482dac` 前摄 AE 测试 2 h 58 min，**0 次 PCIe 超时**；`43239e57`/`a665f89b` 两次热保护关机同样 0 次超时；#15 的 7 h 15 min 运行（含 2 h soak PASS）和 32 h boot 也 0 次超时。
4. **故障签名**是 PCIe0 端点+根口 config/DBI 全 1、IRQ58/MSI 冻结、modem PCIe1 正常、无 AER；这种不可逆状态在压力消失后仍持续数小时（#16 约 19 h；#17 现场约 4.5 h），不像短暂页面回收/调度停顿。所有 16 个 boot 的内核日志中 OOM/alloc failure/hung task/soft lockup 命中数为 0。
5. **评级**：对“高 I/O + 回收压力是主因/必要条件”给 **反驳**；对“只是概率共因子之一”给 **未定**（缺少故障时刻前遥测，且只有 7 个样本）。CachyOS 类比 **低可比性**，不足以作为支撑。
6. **实验**：E0 自然史 72 h；E1 回收压力 vs 空闲（36 h 筛选，HR=3 需约 80 h/臂）；E2 UFS I/O vs zram 回收 vs CPU/热 vs 空闲（32 h 筛选）；E3 保持 3 GiB zram + 8 GiB swapfile 不变的 recompress/策略 A/B（24 h 筛选）；E4 同负载下内核/时钟正交控制（36 h 筛选，需与 D/C 轴协作）。所有 arm 均保持或提高 swap 容量、不限制系统重负载能力。
7. **ASSOC-REJECT 前兆审计（补充）**：146 次 ASSOC-REJECT 中仅 7 次（4.8%）落在某个故障前 60 min 内；28 个 AR/SD 事件簇中只 2 个（7.1%）距同 boot 的 PCIe 失联 ≤60 min（一个 37 s，另一个 51.8 min）；故障 boot 的事件率 2.59/h，无故障 boot 3.31/h（RR 0.78）。`status_code=16` 与全零 BSSID 是 brcmf 主机侧失败映射，不是 AP 回绝证据。适合做哨兵的“观察触发器”，不适合单独做“PCIe 即将失联”的报警（§7）。


---

## 7. 补充（2026-12-14 20:46–20:47 CST / 12:46–12:47 UTC）：ASSOC-REJECT 与 station down 能否做前兆？

> 数据：手机 `/var/lib/wifi-sentry/assoc-incident-20261214-204805/`（`journal.txt`、`dmesg-tail.txt`、`samples.log`、`meta.txt`）以及 2026-12-14 12:48 UTC 后对全部 16 个 boot journal 的只读重放。`samples.log` 共 200 行：1 行 `# sentry start interval=20s` 注释 + 199 条有效样本，事件前后 20 s 间隔连续；有效样本均为 `ep=43e914e4 rp=a574144d`、`to=0`，无坏值；IRQ58 从 15599（20:45:58）单调升到 16458（20:47:39），再到 16787（20:47:59）。

### 7.1 本次事件的精确序列

| 本地 CST / UTC | 事件（kernel / wpa_supplicant） | uptime（kernel） |
| --- | --- | ---: |
| 20:46:12 / 12:46:12 | `net wlp1s0: Wi-Fi station down: event=16 status=0 reason=1 flags=0x0`；wpa `DISCONNECTED reason=0 locally_generated=1` | 703.50 s |
| 20:46:17 / 12:46:17 | `CTRL-EVENT-ASSOC-REJECT bssid=00:00:00:00:00:00 status_code=16`；kernel 同时 `brcmf_bss_connect_done: connect failed: event 0 status 1 reason 0` | 708.69 s |
| 20:46:21 / 12:46:21 | `Associated with cc:29:bd:dd:47:0c`，`CTRL-EVENT-CONNECTED`（短暂恢复） | — |
| 20:46:34 / 12:46:34 | 第二次 `Wi-Fi station down: event=16 status=0 reason=1 flags=0x0` | 726.06 s |
| 20:46:40 / 12:46:40 | ASSOC-REJECT（第 2 次） | 731.23 s |
| 20:46:48 / 12:46:48 | ASSOC-REJECT（第 3 次） | 739.80 s |
| 20:46:55 / 12:46:55 | ASSOC-REJECT（第 4 次） | 746.92 s |
| 20:47:07 / 12:47:07 | ASSOC-REJECT（第 5 次） | 759.04 s |
| 20:47:20 / 12:47:20 | 最终 `Associated with cc:29:bd:dd:47:0c`，`CTRL-EVENT-CONNECTED` | — |

整个事件期间 PCIe 健康：`samples.log` 中 `ep/rp` 始终为 `43e914e4`/`a574144d`，`to=0`，IRQ58 持续增长（即使关联失败/重试期间也增长）。`dmesg-tail.txt` 中仅有触屏 I2C 超时、VoLTE 重试和上述 station down / connect failed，没有 `Timeout on response`、`brcmf_msgbuf_query_dcmd` 或 config 全 1 记录。`meta.txt` 的 `ep/rp/irq58/to` 与之相同。结论：这是一次**关联层/射频层事件，没有演变为 PCIe0 失联**。

### 7.2 问题 1：其它故障前是否也有 ASSOC-REJECT / station down 聚集？

用 `journalctl -b N -o short-monotonic` 对 boot `-15..0` 统计 `ASSOC-REJECT` 与 `Wi-Fi station down`，以每个 boot 的**首次 `Timeout on response`** 为故障时刻；计数窗口为故障前 1 / 5 / 30 / 60 分钟。事件 1（12-11 报告的 pre-#15 boot -4）已滚出 journal，无关联日志可查，未列入。

| 故障 boot | 首次超时 uptime | 超时前 AR（1m/5m/30m/60m） | 超时前 SD（1m/5m/30m/60m） | 最后一个 AR/SD 距超时 | 整 boot AR/SD |
| --- | ---: | --- | --- | --- | --- |
| `-15` 4ce26385（#2, #11） | 1950.016 s | **2 / 2 / 2 / 2** | 0 / 0 / 0 / 0 | **AR 37.0 s 前** | 2 / 0 |
| `-13` a45bf0bd（#3, #15） | 3174.016 s | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 无 | 0 / 0 |
| `-12` 60b640a1（#4, #15） | 981.024 s | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 无 | 0 / 0 |
| `-9` 347b39e4（#5, #15） | 30.030 s | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 无 | 0 / 0 |
| `-7` 0beefccc（#6, #16） | 69181.024 s | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | 最后一个 AR 在 10548.8 s（2.93 h）前 | 45 / 0 |
| `-2` be39aa50（#7, #17） | 6544.032 s | **0 / 0 / 0 / 5** | **0 / 0 / 0 / 2** | 最后一个 AR/SD 在 3109.4 s（51.8 min）前 | 12 / 8 |

- 与用户给的 #17 数字核对：boot `-2` 的 12 条 ASSOC-REJECT 在 2684.8、2712.3、2717.9、2727.2、2740.3、2859.1、2888.6、3369.2、3374.7、3384.1、3431.2、3434.6 s；8 条 station down 在 2679.6、2698.2、2707.2、2853.9、2872.5、2883.4、3364.0、3426.0 s。首簇起于 2679.6 s，末次 AR 为 3434.6 s，关联在 3438.77 s 恢复，随后**安静 3105 s（51.8 min）**才在 6544.032 s 出现首次固件超时。即：**关联事件簇在时间上早于故障，但两者之间没有持续的事件活动**。
- 唯一在超时前 60 s 内有 AR 的例子是 boot `-15`：AR 在 1907.38 s 和 1912.97 s，1916.95 s 关联成功，33.1 s 后（1950.016 s）首次超时；最后 AR 距超时 37.0 s。这是“可能前兆”的唯一强时间巧合。其余 5 个可查故障 boot 在超时前 60 s 内均无 AR；按 60 min 窗口看，boot `-2` 另有 5 AR + 2 SD（最后一簇在 51.8 min 前），其余 4 个仍为 0。
- 反而，多个**没有 PCIe 故障**的 boot 有大量 AR/SD：`-11`（#15，7 h 15 min）22 AR；`-6`（#17，前摄 AE，2 h 58 min）10 AR + 6 SD；`-3`（#17，SPlayer）1 AR；`-1`（#18，13 h 12 min）**49 AR + 21 SD**；`-14/-10/-8/-5/-4` 全为 0；`0`（当前 #18）5 AR + 2 SD（即 §7.1 事件）。总计：**146 条 ASSOC-REJECT（与 `journalctl | grep -c` 一致）、37 条 station down**，其中 87 条 AR（59.6%）和 29 条 SD（78.4%）发生在无 PCIe 故障的 boot。

把相邻事件（AR/SD 间隔 ≤120 s）合并成 28 个“关联事件簇”：

- **只有 2/28 个簇（7.1%）**落在同一 boot 的 PCIe 失联前 60 min 内：boot `-15` 的 1 簇（距故障 37.0 s）和 boot `-2` 的最后一簇（距故障 51.8 min）。
- 其余 **26/28（92.9%）** 与故障前 60 min 无关；其中大量在无故障 boot（如 `-1` 的 8 簇、`-6` 2 簇、`-11` 3 簇、当前 boot 1 簇）。
- 事件率（journal 可查的 16 个 boot）：故障 boot 的故障前暴露 22.74 h，59 条 AR → **2.59 次/h**；无 PCIe 故障 boot 暴露 26.26 h，87 条 AR → **3.31 次/h**；率比 0.78（方向反而是故障 boot 更低；Poisson 单侧 p≈0.94）。若去掉仅暴露 916 s 的当前 boot，健康 boot 为 82 条/25.13 h = 3.26/h，结论不变。32 h pre-#15 boot 没有保留 journal，未纳入 AR 统计。
- 灵敏度：6 个有 journal 的故障 boot 中，只有 1/6 在故障前 60 s 内有 AR，2/6 在故障前 60 min 内有 AR；4/6 完全没有。阳性预测粗估：146 条 AR 中只有 7 条（4.8%）位于某个故障前 60 min，28 个簇中只有 2 个（7.1%）——**无论按事件还是按簇，都更像低精度、低灵敏度的偶然事件，而不是可靠前兆**。

### 7.3 问题 2：ASSOC-REJECT 大量不带后续 PCIe 失联吗？

是，且数量占多数：

- 146 条 AR 中 87 条在**从未出现 PCIe 失联的 boot**；`-1`（#18）单 boot 就有 49 AR + 21 SD 且在 13 h 12 min 内 PCIe 一直健康；`-11` 22 AR、`-6` 10 AR/6 SD、`-3` 1 AR 也无 PCIe 故障。
- 28 个 AR/SD 簇中 26 个在后续 60 min 内没有 PCIe 故障（其余 2 个也只是“时间上可能相关”）。
- 2026-12-14 的本次事件是最新反例：5 AR + 2 SD，期间配置 ID 正常、`to=0`、IRQ58 持续增长，关联最终恢复。
- 因此“出现 ASSOC-REJECT → 后面会 PCIe 失联”不成立；它最多是**无线关联层状态不稳的一个弱观察指标**，不足以单独作 PCIe 故障前兆。

### 7.4 问题 3：`status_code=16` / 全零 BSSID 的语义与归因

源码证据（本地 `src/g9209-inst`，`7.4-rc5` 树）：

1. `include/linux/ieee80211.h:1467`：`WLAN_STATUS_AUTH_TIMEOUT = 16`。在 IEEE 802.11 表里，它确有“Authentication rejected due to timeout waiting for next frame in sequence”的语义；但这里的值是 **cfg80211 状态字**，要看它由谁、在什么条件下写入。
2. `drivers/net/wireless/broadcom/brcm80211/brcmfmac/cfg80211.c:6684-6721` 的 `brcmf_bss_connect_done()`：当 `completed == false`（任何连接未完成）时，无条件执行 `conn_params.status = WLAN_STATUS_AUTH_TIMEOUT;`（6710 行），并打印 `connect failed: event %u status %u reason %u`（6711-6712 行），随后调用 `cfg80211_connect_done()`。也就是说 **`ASSOC-REJECT ... status_code=16` 是主机驱动对“连接失败”的通用映射，不是从 AP 收到 Authentication 响应帧后才能有的状态**。
3. `bssid=00:00:00:00:00:00`：同函数用 `conn_params.links[0].bssid = profile->bssid`；`profile->bssid` 只在成功的 `BRCMF_E_SET_SSID` 分支由固件事件地址复制（`cfg80211.c:6255-6257`）。在连接失败、尚未成功拿到该事件地址时它保持全零，所以全零 BSSID 恰好说明这是**本地失败路径的占位值**，不是 AP 发来的回绝帧。
4. 同步的内核日志是 `brcmf_bss_connect_done: connect failed: event 0 status 1 reason 0`：按本树 `fweh.h:119`，`event 0 = SET_SSID`、`status 1 = BRCMF_E_STATUS_FAIL`；能确认的是固件 `SET_SSID` 连接过程失败，**具体失败原因没有体现在这个事件里**。
5. `Wi-Fi station down: event=16 status=0 reason=1 flags=0x0` 由补丁 `patches/peripheral/0003-g9209-wifi-association-reason.patch` 打印；按本树事件表 `event 16 = BRCMF_E_LINK`，`flags=0` 表示 LINK 位未置（link down）；`reason=1` 是固件链路原因字段（本树 `fweh.h:147` 名为 `BRCMF_E_REASON_LOW_RSSI`；旧文档也把它写作信标丢失类事件）。它是无线链路层事件，不是 PCIe 配置空间/时钟寄存器事件。

**归因判断**：

- 这组日志只能说明“**无线链路/关联过程失败并重试**”，作用在 Wi-Fi 固件的 802.11 连接管理层；尚未能区分 AP/射频（弱信号、丢信标、干扰、AP 忙/回绝）、驱动/固件状态机，还是更早的供电/时钟异常。特别是 `status_code=16` 和全零 BSSID 属于**主机侧合成值**，不足以据此说“AP 明确回绝了认证”，也不足以说“一定是 PCIe 前端已经坏了”。
- 从相关性数据看，它更像**关联层/射频层的常见现象**：无故障 boot 中 87 条 AR；当前 12-14 事件中 PCIe 全程健康；故障前大多没有 AR。boot `-15` 的 37 s 前 AR 是唯一紧凑巧合，可能代表那一次故障前固件/无线电确实先出现不稳（或只是同一次偶然事件），但证据不足以把它推广为**特异前兆**。
- 因此：**“固件/链路早期征兆”与“纯 AP/射频问题”两种解释都尚未被日志区分；可以确定的是它不是 PCIe0 失败的充分条件，也不是可靠前置指标。** 后续若要区分，需同时记录 AP 侧关联日志、RSSI/重试/信标统计，以及事件当时的 PCIe/时钟侧带数据。

### 7.5 问题 4：能否做成哨兵的提前报警？

结论：**适合做“事件触发器 / 证据收集器”，不适合仅凭 AR 做“PCIe 即将失联”的告警**。理由和改造方案：

**为什么不足以直接当报警**：

- 灵敏度低：有 journal 的 6 个故障 boot 中只有 1 个在超时前 60 s 内有 AR（2/6 在 60 min 内）；4/6 完全没有。
- 特异性低：10 个无故障 boot 中 AR 簇大量存在；若规则是“任一 AR 簇出现 → 报警”，28 个簇中只有 2 个（7%）与 60 min 内的 PCIe 故障有关；当前 12-14 事件就会是误报；`-1`（49 AR）会反复误报。
- `status_code=16` 是通用失败映射，不带故障层级信息。若把它当“PCIe 告警”会混淆关联层和 PCIe 层。

**建议的三级哨兵策略**（第二阶段实现，第一阶段只写方案）：

| 级别 | 触发条件（建议阈值，需用 16 个 boot 离线回放校准） | 动作 | 是否通知用户 |
| --- | --- | --- | --- |
| `WATCH`（观察） | 任意 120 s 内 `ASSOC-REJECT` ≥2，或 `station down` ≥2，或两者混合 ≥2；或单条 AR/station down 且此前 5 min 内已有握手失败 | 立即抓取：`journalctl` 当前 boot 末尾、`dmesg`、既有 `g9209-pcie-trace --sideband-only` 侧带快照、`/proc/interrupts`（IRQ58/47/81/85）、PCIe 配置 ID（只读，低频/按事件）、`/sys/.../wifi_dbi_history`、`wifi_cfg_history`、`clk_summary`、`/proc/pressure/*`、`/proc/vmstat`、`/proc/swaps`、`/sys/block/zram0/mm_stat`、RSSI/无线状态；把采样切到 1 s（或事件驱动）保留环形缓冲 | 仅记录，不报故障 |
| `SUSPECTED_PCIE`（疑似） | `WATCH` 且出现至少 1 条 PCIe 证据：双端配置 ID 读失败/全 1 一次、ELBI `IRQ_SPECIAL[2]` 置位或 `IRQ_EN_SPECIAL[0]` 变化、IRQ58 与 GIC47 停止增长而 modem IRQ80/84 增长、或 `Timeout on response` 计数新增 | 立即保存完整事件包；继续只读监测；首次确认 `P` 前不改网络/PCIe | 可以发“疑似 PCIe 异常”的低级别通知 |
| `CONFIRMED_PCIE`（确认） | 根口+端点 ID 连续两次（间隔 ≥200 ms）全 1，或被 `wifi-recover` 判为 P；侧带与 MSI 同时支持 | 沿用现有 P 状态：暂停配置轮询、保存证据，等待人工处理；不自行 unbind/复位 | 告警 |

**可落地改造点**：

1. **事件驱动而非 20 s 轮询**：boot `-15` 的唯一紧凑巧合只有 **37 s** 提前量，20 s 采样可能只抓到 1–2 个点；用 journald/kmsg 的只读跟随（记录 monotonic 时间）在首个 AR/station down 时立刻触发快照。注意不要改内核、不要写 `/sys`，也不要增加高频 PCIe config 事务（观察者效应仍需控制；可在 `WATCH` 时用侧带 + 极低频只读 ID）。
2. **补充无线层上下文**：给哨兵加 RSSI/qual、AP BSSID、重试计数、`brcmf_bss_connect_done` 的 `event/status/reason`（现有 `journal.txt` 已含）、以及事件前后 60 s 是否出现多次重试/关联成功。这样才能区分“纯 RF/AP 弱信号”与“固件连接状态机异常”。
3. **用现有 16 个 boot 离线回放校准**：任何阈值都先在这 146 条 AR / 37 条 SD 上测 TP/FP；在当前数据上，单靠 AR 簇的 60 min 阳性预测约 2/28≈7%，不足以直接通知用户。加上 PCIe 证据（配置 ID/IRQ58/侧带）之后，才把“疑似”升级为“确认”。
4. **同时保留负载/内存指标**：建议哨兵顺带记录 PSI、vmstat、zram `mm_stat`、diskstats（或至少事件时的快照），这样后续若再出现 AR 事件，可用来检验它是否与高回收压力共现；当前 12-14 事件可作为第一个“AR 事件 + PCIe 健康”的对照样本。
5. **不要把这个事件当成负载假说的支持**：12-14 事件期间 `to=0`、配置 ID 正常、IRQ 增长；它是关联层事件，与 PCIe0 失联是两条不同的故障树。

**一句话给 lead**：ASSOC-REJECT/station-down 簇有时出现在 PCIe 失联之前（最紧凑的一次 37 s，另一次 51.8 min 前），但大多数 PCIe 失联前没有它，且大量 AR/簇发生在 PCIe 完全健康的 boot；`status_code=16`/全零 BSSID 是 brcmf 主机的通用失败映射。它适合做哨兵的观察触发器来提前抓现场，不适合单独做 PCIe 失联的提前报警。

---

## 附录 A：手机 journal 逐 boot 摘要（只读 SSH，2026-12-14 12:39–12:41 UTC）

时间列为 NTP 校正后的近似 UTC（boot 起始处可能有 ±1 min 误差，长时运行后的结束时间按日志；uptime 来自 kernel monotonic）。`timeouts` 为 journal 中 `Timeout on response` 条数（受日志保留/速率限制影响，仅作参考）；`thermal` 为 `cluster0-thermal: critical temperature reached` 次数/时刻。

| idx | boot ID（前 8） | 内核 | 实际起始 (UTC) | 末次日志/持续时间 | 首次 timeout (s) | timeouts | thermal / 备注 |
| ---: | --- | --- | --- | --- | ---: | ---: | --- |
| -15 | 4ce26385 | #11 `-dirty` | 12-10 14:40:07 | 15:21:48 / 2502.7 s | 1950.016 | 196 | 无；本型故障 #2 |
| -14 | 58ff7ec7 | #14 `-dirty-camera` | 12-10 15:23:56 | 15:38:27 / 881.4 s | — | 0 | 无；太短 |
| -13 | a45bf0bd | #15 | 12-10 15:40:07 | 16:58:25 / 4701.6 s | 3174.016 | 580 | 无；本型故障 #3 |
| -12 | 60b640a1 | #15 | 12-10 17:00:05 | 17:38:34 / 2312.4 s | 981.024 | 496 | 无；本型故障 #4；前 5.5 s 有 dwc3 拆除 |
| -11 | 59fb4282 | #15 | 12-10 17:38:17 | 12-11 00:53:41 / 26128.0 s | — | 0 | 无；含 2 h soak PASS，7 h 15 min 零超时 |
| -10 | 8c859e2c | #15 | 12-11 00:53:30 | 00:55:58 / 151.0 s | — | 0 | 无；短启动 |
| -9 | 347b39e4 | #15 | 12-11 12:28:10 | 16:19:39 / 13890 s | **30.030** | 4909 | 无；本型故障 #5；RTC 曾滞后 11.5 h，HTTP 校时 |
| -8 | 2f64097a | #15 | 约 12-11 16:23:56 | 16:39:34 / 938.3 s | — | 0 | 无；短启动 |
| -7 | 0beefccc | #16 | 约 12-11 16:41:15 | 12-13 06:54:48 / 137618 s | **69181.024** | 1597 | 无；本型故障 #6；Wi-Fi 失联后持续死到重启 |
| -6 | d5482dac | #17 | 约 12-13 06:56:27 | 09:54:59 / 10714 s | — | 0 | 无；前摄 AE 测试；6 次关联断开（非 PCIe） |
| -5 | 43239e57 | #17 | 约 09:56:36 | 09:57:40 / 65.6 s | — | 0 | **critical @ 49.7 s，热保护关机** |
| -4 | a665f89b | #17 | 约 09:59:44 | 10:27:04 / 1640 s | — | 0 | **critical @ 1624 s，热保护关机** |
| -3 | f825e694 | #17 | 约 10:29:08 | 12:01:57 / 5569 s | — | 0 | **critical @ 5475 s，热保护关机；SPlayer 运行** |
| -2 | be39aa50 | #17 | 约 12:12:10 | 18:35:19 / 22988 s | **6544.032** | 2627 | 无；本型故障 #7；现场保留到 18:07+ |
| -1 | 934f0326 | #18 | 约 12-13 18:36:58 | 12-14 07:48:58 / 47519.9 s | — | 0 | 无；13 h 12 min 零故障 |
| 0 | 1dcd3743 | #18 | 约 12-14 12:34:29 | 查询时仍在运行（后一次查询 uptime ~916 s） | — | 0 | 12:46–12:47 UTC 出现 5 AR + 2 SD 关联事件簇，12:47:20 关联恢复，PCIe 健康（§7） |

> 事件 1（约 12-10 14:20 UTC，pre-#15 boot -4，uptime 3444.03 s）已滚出 journal 列表，未在上表；来源为 `WiFi失步诊断-子代理报告-20261211.md` §3.1。

## 附录 B：只读复核命令（已执行，均为只读）

```bash
# 只读 SSH；不重启、不写 sysfs、不加载模块
ssh root@192.168.5.34 'date -u; cat /proc/uptime; uname -a; journalctl --list-boots --no-pager | tail -25'
ssh root@192.168.5.34 'for n in -15 -14 -13 -12 -11 -10 -9 -8 -7 -6 -5 -4 -3 -2 -1 0; do
  echo "== $n"; journalctl -b $n -k -o short-monotonic --no-pager | grep -m1 "Timeout on response";
  journalctl -b $n -k -o short-monotonic --no-pager | grep -c "Timeout on response";
done'
ssh root@192.168.5.34 'for n in -15 -14 -13 -12 -11 -10 -9 -8 -7 -6 -5 -4 -3 -2 -1 0; do
  printf "%s " "$n"; journalctl -b $n -k -o short-monotonic --no-pager | grep -i -c -E "out of memory|oom-kill|Killed process|page allocation failure|hung_task|blocked for more than|self-detected stall|soft lockup|hard LOCKUP";
done'
ssh root@192.168.5.34 'journalctl -b -7 -u g9209-zram-recompress.service --no-pager -o short-monotonic | tail -5; systemctl cat g9209-zram-recompress.service | head -20'
ssh root@192.168.5.34 'free -h; cat /proc/swaps; cat /proc/pressure/memory; cat /proc/pressure/io; grep -E "^ *(47|58|81|85):" /proc/interrupts; setpci -s 0000:00:00.0 00.l; setpci -s 0000:01:00.0 00.l; setpci -s 0001:01:00.0 00.l'
```

关键只读结果（2026-12-14 12:39–12:41 UTC 查询时）：

- 当前 boot `1dcd3743…`，内核 `7.4.0-rc5-dirty-camera #18`，`date -u` = 12:40 UTC，`/proc/uptime` = 373 s（后续查询增长中）。
- `setpci 0000:01:00.0 00.l` = `43e914e4`；`0000:00:00.0` = `a574144d`；`0001:01:00.0` = `030017cb`（modem 对照正常）。
- `wlp1s0 operstate=up`，NM `GENERAL.STATE:100 (connected)`；IRQ58 与 GIC IRQ47 均随采样增长（查询时 5619）。
- `free -h`：总 2.8 GiB，used 1.8 GiB，free 228 MiB，available 1.0 GiB；`/proc/swaps`：/swapfile 8,388,604 KiB used 0，/dev/zram0 3,145,724 KiB used 38,364 KiB。
- PSI memory：avg10=0.00、avg60=0.00、avg300=0.02；PSI io：avg10=0.00、avg60=0.00、avg300=0.10。

> 备注：本次报告生成时手机已经切换到新的 #18 启动；此前一轮 #18 的 boots.log（12-13 18:07 抓取）只看到 RTC 时间，不代表实际启动时刻。没有对手机执行任何写操作。
