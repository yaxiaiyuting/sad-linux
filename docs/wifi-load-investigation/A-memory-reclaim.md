# A · 内存回收 / zram / swap / 脏页回写 → WiFi 失联

调查时间：2026-12-14（UTC）。阶段一：只读调查，未改源码、未刷机、未重启、未写 `/sys`、未加载/卸载模块、未运行加压负载。
事故现场：内核 `7.4.0-rc5-dirty-camera #17`，boot_id `be39aa50-2331-4435-9c05-07f26c6ac220`，文件 `src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/`（下称"事故目录"）。内核源码取自 `src/g9209-inst/`（7.4-rc5 树），配置取自事故目录 `candidate/config`。
现实快照：手机 `root@192.168.5.34` 只读 SSH，2026-12-14 12:37–12:42 UTC，运行 `#18`，本次 boot uptime 约 2.5–8 分钟（仅作基线，不等同失败时刻）。

> 记号：**反驳** = 有证据削弱该子命题；**证实** = 有直接证据支持；**未定** = 现有证据无法判定（含"没有遥测"这种情况）。
> 时间一律用 `_SOURCE_MONOTONIC_TIMESTAMP`（秒，从 boot 起，systemd 字段）描述间隔；墙钟取自事故目录 `summary.json` / journal。该 boot 墙钟在启动早期被校正过（boot 首行墙钟 12:01:58.783 + 单调 6543.962s 对应墙钟 14:01:15.087，比"首行墙钟+单调"多 612.342s），所以墙钟间隔不可直接相减，单调值可靠。

---

## 0. 结论摘要

| 子命题 | 评级 | 一句话依据 |
|---|---|---|
| **H1** 失败时刻存在严重内存压力 / OOM / 直接回收风暴，导致 WiFi 掉链 | **反驳（严重压力），未定（温和回收）** | 整段失败 boot 的 kernel 日志与全量持久化 journal 里，`Out of memory`、`page allocation failure`、`oom`、`kswapd`、`blocked for more than` 等命中数 **0**；失败窗口内系统服务与定时器照常按秒/毫秒级节拍运行。故障时刻没有 PSI/vmstat 存档，无法排除温和回收。 |
| **H2** 内存回收在 CPU 2 上"饿死" brcmf MSI/IRQ 线程 → `MSGBUF_QUERY_DCMD` 超时 → 掉链 | **反驳** | brcmf 的硬中断 quick-check 走硬中断上下文；线程化处理函数 `irq/58-brcmf_pcie_intr` 是 `SCHED_FIFO 50`（实测 `ps` 为 `FF 50`），且允许 `0-7` 全部 CPU。直接回收/kswapd/写回/zram 都是 CFS 普通优先级，抢不过它；硬中断更不会被 CFS 饿死。 |
| **H3** 3 GiB zram 的 lz4hc 定时重压（每小时冷页）在失败时被触发 | **反驳** | zram 重压不是内核定时任务，是 systemd timer 在 `OnBootSec=10min`、`OnUnitActiveSec=1h` 触发后写 sysfs；`idle` 门槛是 86400 s 而失败时 uptime 仅 6544 s（内核 `idle_store()` 直接 no-op，无任何页可选），且触发相位与 6544 s 相隔 ≥1256 s。 |
| **H4** zram 压缩、swap、kswapd 的常规活动本身会通过 CPU/锁传导到 PCIe | **反驳（直接路径）** | zram 压缩在发起 I/O 的进程/kswapd 上下文同步执行；slot 锁是可睡眠锁；zsmalloc 延迟释放走 `system_wq`；kswapd/writeback 无 CPU2 绑定；回收路径不与 PCIe/brcmf 共享锁。它们只能贡献 CFS CPU 时间，而 CFS 抢不过 RT IRQ 线程。 |
| **H5** 内存回收 → swapfile/脏页回写 → UFS → CMU_FSYS1 共享时钟域 → PCIe0 失联 | **未定（转交 B/D）** | 8 GiB `/swapfile`(prio 10) 只在 zram 满溢时才用；zram 的 writeback 特性未编译（`CONFIG_ZRAM_WRITEBACK` is not set）。现场基线 swapfile 用量 0、`nr_writeback` 0。失败时刻无 I/O 计量，无法回溯；B 轴已从 UFS 侧基本排除运行期传导，D 轴未定于上游晶振/PLL/供电瞬态。 |
| **用户总猜想**"高 I/O 负载 + 内存回收压力 → 触发了 PCIe 失联" | **本轴不支持（直接链被否，间接链未证实）** | 失败时刻没有正向内存压力证据；失败签名（根口/端点配置 ID 全 1、IRQ 永久冻结、持续 2498 次超时 5 小时）不是"回收造成的短时调度延迟"能解释的。 |

**一句话结论**：**内存回收 / zram / swap / 脏页回写这条轴，找不到"失败时真的有压力"的证据，也找不到能解释"控制器配置域失灵（ID 全 1）"的机制；唯一能由回收造成的只是 brcmf 线程自身在某条 GFP_KERNEL 事件路径上的可睡眠延迟，且这条路径本次不具备触发证据。** 用户猜想在本轴的直接传导部分可以视为**被反驳**，间接经 UFS/时钟域的桥**仍未定**（证据重心在 B/D 轴）。

---

## 1. 失败时刻与关键时间线

来源：`src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/kernel.jsonl.gz`（8107 行，t=0–21288.539 s），行号为解压后的 JSONL 行号。

| 单调秒 | 墙钟 UTC | 内容 | 出处 |
|---|---|---|---|
| 0.000 | 首行 12:01:58.783（未校正） | boot，`#17` | kernel.jsonl.gz:1-2 |
| **6543.962** | **2026-12-13 14:01:15.087** | **第一条** `brcmf_msgbuf_query_dcmd: Timeout on response for query command`（前一行 6500.402 还是 `g9209-volte.service` 失败） | kernel.jsonl.gz:1285；summary.json `timeouts.first` |
| 6549.946 | 14:01:21.071 | 下一条超时，Δ=5.984 s；之后周期性 ≈6.000 s | kernel.jsonl.gz:1287；summary.json `medianAssocErrorPeriodSec=6.000015` |
| **6586.134** | **14:01:57.262/263** | `Wi-Fi loss ELBI ...` 与 `Wi-Fi root ID all ones ...` | kernel.jsonl.gz:1302-1303 |
| 6586.487 | 14:01:57.542 | `FAIL-PCIe: 两次配置 ID 为全 1，暂停自动重连，保留 USB` | near.jsonl.gz:24 |
| 21288.539 | 18:06:59 | 最后一条 timeout；整 boot 共 **2498** 次 `Timeout on response for query command`，**0** 次恢复 | kernel.jsonl.gz:8107；summary.json `timeouts.count=2498` |

失败窗口（约 6539–6590 s）内 kernel 行数 19 条（B 轴报告亦为 19 条）：
- 16 条 brcmf 超时/关联表错误（从 6543.962 起）；
- 1 条 `g9209-volte.service`（6551.871）；
- 2 条 PCIe `Wi-Fi loss` / `root ID all ones`（6586.134）。
**窗口内没有任何内存、块层、OOM、锁、hung-task、WARN/BUG 行。**

> 说明：事故目录 `summary.json` 还给出 `lastMSIReadNs=6539486153716`（6539.486 s，值 4）与 `firstRootOnesReadNs=6586200471522`（6586.200 s），即物理失效区间落在 6539.49–6586.20 s，第一条固件超时 6543.96 s 在区间内。这个区间内同样没有内存压力日志。

---

## 2. 证据一：失败前后有没有内存压力？

### 2.1 内核日志：整 boot 只有开机 11 条"内存类"关键词命中，之后全静默（**反驳"严重压力"**）

对 `kernel.jsonl.gz` 的 `MESSAGE` 用忽略大小写正则 `page allocation failure|Out of memory|oom|kswapd|zram|swap|writeback|blocked for more than|INFO: task|hung|schedule while atomic|WARNING|BUG|Call trace|reclaim|zsmalloc|Mem-Info|compact` 扫描：**8107 行中仅 11 行命中，全部在 t≤5 s 的 boot 阶段**：

| 行号 | 单调秒 | 原文（截断） |
|---|---|---|
| 4 | 0.000 | `printk: debug: skip boot console de-registration.` |
| 7 | 0.000 | `OF: reserved mem: ... nomap non-reusable sec-debug@40000000` |
| 38 | 0.000 | `Kernel command line: console=tty0 loglevel=8 panic=10 ... rcu_cpu_stall_suppress=1 ...` |
| 51 | 0.000 | `RCU CPU stall warnings suppressed (rcu_cpu_stall_suppress).` |
| 368/374 | 1.0 | `** WRITEABLE clk DebugFS SUPPORT HAS BEEN ENABLED IN THIS KERNEL **` |
| 513 | 3.3 | `Adding 8388604k swap on /swapfile.  Priority:10 extents:23 across:26714112k` |
| 563/568/570 | 3.8–3.9 | `zram: Added device: zram0` / `zram0: detected capacity change from 0 to 6291456` / `Adding 3145724k swap on /dev/zram0.  Priority:100 extents:1 across:3145724k SS` |
| 693 | 4.9 | `DSH-DISP te: EINT irq=79 ready (te_sync=1 te_debug=0)` |

**t>10 s 的命中数 = 0**，尤其 **t∈[6000,7000] 的命中数 = 0**。

注意 `zram0: capacity 0→6291456`（512 B sectors）= **3 GiB**，`/swapfile` 8 GiB(prio 10)、zram 3 GiB(prio 100)，与共享事实一致。

### 2.2 手机上的全量持久化 journal：整段失败 boot 22478 条，内存压力关键词 0 命中（**反驳"严重压力"**）

2026-12-14 12:38 UTC 在手机只读执行（boot `be39aa50…`，journal 持久化在 `/var/log/journal`）：

```
journalctl -b be39aa50233144359c0507f26c6ac220 --no-pager | wc -l
→ 22478
journalctl -b be39aa50... --no-pager | grep -icE "oom|out of memory|page allocation|kswapd|blocked for more"
→ 0
journalctl -b be39aa50... --no-pager | grep -icE "load average|MemAvailable|MemFree|pressure/memory|PSI:"
→ 0        # 没有任何内存遥测被记录过，也就无法回溯数量
systemctl is-active systemd-oomd → inactive（且该 unit 不存在）
```

失败前 21:50–22:02 CST（=13:50–14:02 UTC）的 journal 里只有：hsic-companion EFS 同步 #62/#63（1 MiB 到 RAM，周期任务）、`g9209-volte` 每 ~50 s 拉起一次 Python 并报 `LTE did not register in time`、`attach.sh` QQ 状态。**没有任何编译、dd、包管理、rsync、fstrim、updatedb 等大负载迹象**（整个 boot 的 journal 搜 `make[|gcc|cc1|ninja|dpkg|apt install|dd if=|rsync|git clone|pip install|cargo` 也无用户态重负载命中，只有 boot 的 gcc 版本串与 mcDriverDaemon 的构建时间戳）。

失败窗口 22:00:30–22:02:30 CST 共 87 条，全部是 python3/VoLTE、hsic、brcmf 超时、PCIe loss、wifi-recover；系统响应照常。

`post-window.jsonl.gz`（329 行，单调 21081.789–21678.519 s，约 18:03:33–18:13:33 UTC，含 18:04:33 NetworkManager 因 `new-activation` 开始 deactivating 的完整过程）同样 **0 条**内存/回收/写回关键词，只有持续超时、scan error 与 NM 状态迁移。`near.jsonl.gz`（45 行，6448.9–6654.x s）亦 0 条。

### 2.3 日志能证明什么、不能证明什么（**未定**）

- `kernel.jsonl.gz` 是 journal 的 `kernel` ident 全量（7408 条 kernel 源消息）+ systemd 源消息；**不是**只筛了 brcmf 的视图，OOM 消息若出现会在里面。
- 但**这些检测器在本次配置中未启用**（`candidate/config`）：
  - `# CONFIG_SOFTLOCKUP_DETECTOR is not set`（:8655）
  - `# CONFIG_HARDLOCKUP_DETECTOR is not set`（:8657）
  - `# CONFIG_DETECT_HUNG_TASK is not set`（:8658）
  - `# CONFIG_WQ_WATCHDOG is not set`（:8659）
  - 启动参数有 `rcu_cpu_stall_suppress=1`、`rcupdate.rcu_cpu_stall_suppress=1`（kernel.jsonl.gz:38、51）
  → **"没有 hung task / soft lockup / RCU stall 日志"不能作为"没有长时间卡顿"的证据**，因为这些日志根本不会产生。
- 反之，`Out of memory: Killed process` / `page allocation failure`（costly order）/ `BUG` / `WARNING` 若发生会打印；**没有出现**，说明没有到达 OOM 或高阶分配失败；但 order-0 的直接回收/kswapd 慢路径通常不打印任何东西。**因此："无严重压力"可以成立；"无温和直接回收"无法证明。**
- **没有 PSI/vmstat 存档**：失败 boot 全程没有这些计数器落盘（2.2 的 grep 为 0），所以"失败前 5 分钟 PSI 是多少 / allocstall 涨没涨 / swap 流量多大"在当前证据下**不可知**（未定）。事故目录 `wifi-diagnostic-20261213-0641/`、`/var/log/g9209-*` 也没有内存指标（已搜 `MemTotal|pgscan|pswpin|zram|kswapd|pressure/memory`）。
- **结论分层**：严重压力（OOM/costly alloc failure）→ **反驳**；温和回收（order-0 direct reclaim、kswapd 扫描、zram 交换）→ **未定（无遥测）**，需靠机制分析与实验判定。

### 2.4 失败时刻系统并没有"全局卡死"（**反驳"CPU 被回收占死"**）

- 第一条超时后，超时以 6.000 s 中位间隔持续 5 小时（2498 条），每次日志时间误差在毫秒级；`g9209-volte.service` 仍在 6551.871、6603.430、6655.850… 继续按 ~51 s 节拍报错；`arris-ddns` 在 6492.411、6807.937 继续。说明计时器、调度、日志写入都正常，没有多秒级的全局停顿。
- `summary.json` 显示失败后 MSI/GIC 计数冻结在 154900（`postFaultSideband`），而 modem 的 IRQ81/85 同期从 62539 涨到 64961（`power-irq.log`、`tune.log`）；中断子系统整体没坏，只是 WiFi 这一路不再来中断。
- 故障后 18:08:02 UTC 的 `watch.log` 记录 `load average: 1.81, 1.79, 1.12`（`up 5:55`），18:13:33 的 `power-irq.log` 显示 MSI 58 与父线 47 冻结在 `80 / 154820`、`/run/wifi-recover.state` 的 mtime 为 14:01:57.54 UTC（单调约 6586.49 s）、`/run/wifi-recover.msi=154900`；同期系统负载不高，与"失败由持续重负载引起"不符（仅为故障后观测）。

---

## 3. 证据二：源码里的传导路径分析

### 3.1 brcmf 中断/调度链：为什么"CPU 2 上被回收饿死"不成立

- brcmfmac 注册的是**线程化中断**：`request_threaded_irq(pdev->irq, brcmf_pcie_quick_check_isr, brcmf_pcie_isr_thread, IRQF_SHARED, "brcmf_pcie_intr", devinfo)` — `drivers/net/wireless/broadcom/brcm80211/brcmfmac/pcie.c:968-985`。
  - 硬中断侧 `brcmf_pcie_quick_check_isr`（`pcie.c:928-939`）只读 `mailboxint` MMIO 并返回 `IRQ_WAKE_THREAD`；它不睡眠、不做内存分配、不需要回收。
  - 线程侧 `brcmf_pcie_isr_thread`（`pcie.c:941-964`）读状态、清状态、调 `brcmf_proto_msgbuf_rx_trigger()` 处理 msgbuf 环。
- 线程化中断线程由 `kernel/irq/manage.c` 创建：`irq_thread()` 开头调用 `sched_set_fifo(current)`（`:1261-1263`）。`sched_set_fifo()` 把策略设成 `SCHED_FIFO`、优先级 `MAX_RT_PRIO / 2`（=50）（`kernel/sched/syscalls.c:816-821`，注释说明内核创建的 FIFO 线程统一为 MAX_RT_PRIO/2）。实测当前 `#18`：`ps -eo ... | grep irq/` 显示 `101 101 FF 50 irq/58-brcmf_pc`，`Cpus_allowed_list: 0-7`，快照时 `psr=6`。
- 中断投递点：调优脚本把父 GIC 中断 47 绑到 CPU 2（事故 `tune.log`：`g9209-wifi-pcie-tune: l1_aspm=0 irq=47 affinity=2`；当前实测 `/proc/irq/47/smp_affinity_list=2`、`effective=2`）。MSI 58 自身 `smp_affinity_list=0-7`，`/proc/interrupts` 中 47 与 58 计数逐列相同（当前 boot 155 s 时 47/58 都是 `80 0 2967 0 0 0 0 0`），即 **MSI 通过父线在 CPU 2 上被派发/处理**。
- CPU2 上还有 `migration/2`（SCHED_FIFO 99，只在 CPU 热插拔/亲和迁移时短暂运行）和 `psimon`（SCHED_FIFO 1，内核 PSI 线程，`kernel/sched/psi.c:737` 的 `sched_set_fifo_low`），它们要么极短、要么优先级低于 irq/58 的 50，不构成持续饿死。并且已知的 C 型故障「CPU 热插拔导致 MSI 亲和迁移失败（`IRQ57: set affinity failed(-22)`）」在本 boot 没有发生：熔断文件 `/var/lib/g9209/hotplug.bad` 存在（mtime 11-19）、`g9209-cpu-idle-v2.service` 运行、失败 boot 的 kernel/journal 里没有任何 CPU offline/online/hotplug 行。
- **关键结论**：即使 CPU 2 被 CFS 的回收任务 100% 占满，(a) 硬中断 quick-check 仍在硬中断上下文抢占执行；(b) `irq/58` 线程是 SCHED_FIFO 50 且允许 0-7，可以立刻抢占 CFS 或迁移到其他 CPU。**内存回收并不能"饿死"它。** 能饿死它的是 RT 级（prio ≥50）的 CPU 霸占或 RT throttling，而回收/kswapd/写回/zram 都不是 RT。
- 失败签名也对不上"调度延迟"：ID 全 1 是**配置域不可达**（D 轴已确认 0x800/0x900/0xa04–0x0a0c 门控全 1 是正常态，DBI/config 返回全 1 才是无响应）；调度延迟只会让查询晚答，不会让 DBI 读回 0xffffffff；而且 2498 次超时持续 5 小时，不是一次性压力事件。

**唯一一条"回收能在 brcmf 线程内造成延迟"的真实路径（支持，弱）**：
- 线程处理固件事件时，`brcmf_msgbuf_process_rx_complete()` → `brcmf_fweh_process_skb(ifp->drvr, skb, 0, GFP_KERNEL)`（`msgbuf.c:1168`）→ `brcmf_fweh_process_event()` → `event = kzalloc_flex(*event, data, datalen, gfp)`（`fweh.c:505`）。这是**在 irq/58 线程上下文里的 GFP_KERNEL 分配**，内存紧张时可进入直接回收并睡眠，从而推迟同一线程里后续 ring（包括 `MSGBUF_TYPE_IOCTL_CMPLT`，`msgbuf.c:1351`）的处理；若推迟 >2 s，`brcmf_msgbuf_ioctl_resp_wait()` 的 `wait_event_timeout(..., MSGBUF_IOCTL_RESP_TIMEOUT=2000ms)`（`msgbuf.c:28, 478-483`）就会超时。
- **但**：(1) 该分配只在固件**事件**帧（ETH_P_LINK_CTL + BCM 事件子类型，`fweh.h:365-390`）上发生，普通数据帧 `skb->protocol != ETH_P_LINK_CTL` 直接返回；失败时链路自 3438 s 起就没有关联变化/事件，没有证据显示当时有事件洪峰；(2) IOCTL 完成本身（`msgbuf.c:1351` → `:880-892`）不分配内存，只有线程被事件处理卡住才会连带延迟；(3) 该机制只能解释"固件超时"，不能解释 6586 s 的 DBI ID 全 1 和之后 5 小时的永久冻结；(4) 日志里没有 `dma_alloc_coherent failed` 等分配失败消息。
- 结论：**机制存在但本次不成立（触发条件不满足，且解释不了主症状）**，记为"支持（弱）/ 未定"。

### 3.2 direct reclaim（同步回收）：会占 CPU、会睡眠，但不持与 PCIe 共享的锁

- 分配慢路径在 `mm/page_alloc.c`：`__alloc_pages_slowpath()` 在 `pgalloc` 失败后调用 `__alloc_pages_direct_reclaim()`（`:4980`）；后者调 `__perform_reclaim()`（`:4448-4471`）→ `try_to_free_pages()`（`:6974-7010`）。
- `__perform_reclaim()`：`cond_resched()` → `fs_reclaim_acquire()`（lockdep 伪锁，配置未开 PROVE_LOCKING）→ `memalloc_noreclaim_save()` → `try_to_free_pages()` → `cond_resched()`（`:4454、4467`）。**全程在申请者进程上下文，可被抢占、可睡眠**。
- `try_to_free_pages()` → `do_try_to_free_pages()`（`mm/vmscan.c:6752-6820`）：优先级从 `DEF_PRIORITY` 递减循环 `shrink_zones()`，每轮 `sc->nr_reclaimed` 到 `SWAP_CLUSTER_MAX`（32 页）即停；`shrink_node`/`shrink_folio_list` 内多次 `cond_resched()`（`mm/vmscan.c:596、624、1177、1188、2218 等`）。
- 可能长时间睡眠的点：`throttle_direct_reclaim()` 在 `pfmemalloc_wait` 上 `wait_event_interruptible_timeout` / `wait_event_killable`（`mm/vmscan.c:6960-6964`），以及等 folio/锁/IO。它**不持有任何与 PCIe/brcmf 共享的锁**；锁域只是 zone lru lock、folio lock、zram slot lock，与 PCIe 配置访问、msgbuf 无关。
- 因此：回收**可以**把"正在申请内存的那个任务"拖在 CPU 上或 D 状态里很久（比如做 dump_station 的 NetworkManager/iw 自己），但：
  - 它不能抢占硬中断，也不能抢占 `SCHED_FIFO 50` 的 irq/58 线程；
  - 调用者若在发查询前被拖住，只会让**查询晚发**（日志里不会出现"2 s 超时"）；若查询已发出，`wait_event_timeout` 在条件满足时返回剩余时间，只有真没有完成才会超时；
  - 持续 5 小时的每 6 s 一次超时要求"持续 5 小时的极端回收"，与 2.2/2.4 的日志证据不符。
- 评分：**反驳**（作为"导致 PCIe 掉链"的机制）。

### 3.3 kswapd / writeback 的 CPU 亲和性

- `kswapd`：每 node 一个，`kthread_create_on_node(kswapd, pgdat, nid, "kswapd%d", nid)`（`mm/vmscan.c:7855`）；后面只 `wake_up_process`，**没有 `sched_setscheduler`、没有 `set_cpus_allowed_ptr` 绑定** → 普通 CFS、可跑任意 CPU。当前 `#18` 快照 `kswapd0` 在 `psr=3`、`kcompactd0` 在 `psr=5`，也说明会迁移。
- 写回：`bdi_wq = alloc_workqueue("writeback", WQ_MEM_RECLAIM | WQ_UNBOUND | ...)`（`mm/backing-dev.c:494`）；`wb_workfn`（`fs/fs-writeback.c:2501`）跑在 unbound 的 kworker 里，CFS 普通优先级，**没有绑 CPU 2**。脏页限流由 `balance_dirty_pages()` 在**弄脏页面的进程**里睡眠节流（`mm/page-writeback.c:1793`；头部注释 `:46` 明确"Sleep at most 200ms at a time"），不是忙等。
- 结论：它们会和 CPU 2 上的 CFS 任务争时间，但**不会**抢 RT irq 线程。它们真正的下游影响是 **UFS/块层 I/O**，属 B 轴；B 轴结论是 UFS 运行期不会 gate 到 PCIe 的 FSYS1 门控、失败 boot 无 UFS 错误。

### 3.4 zram / zsmalloc：压缩在哪跑、锁是什么

- zram 设备特性含 `BLK_FEAT_SYNCHRONOUS`（`drivers/block/zram/zram_drv.c:3084-3085`），`swapon` 时 `bdev_synchronous()` 让 swap 打上 `SWP_SYNCHRONOUS_IO`（`mm/swapfile.c:3889-3891`）。
- swap-out 路径：`shrink_folio_list()`（`mm/vmscan.c:1162`）→ `pageout()` → `swap_writeout()`（`mm/vmscan.c:733`，`mm/page_io.c:204/376`）→ 同步块设备路径 `submit_bio_wait(bio)`（`mm/page_io.c:607-609`）→ `zram_submit_bio()`（`zram_drv.c:2802-2819`）→ `zram_bio_write()` → `zram_bvec_write()`（`:2380+`）→ `zcomp_compress()`（`:2314`；`zcomp.c:144-155` 里 `might_sleep()`）→ lz4 在**当前上下文**压缩。**zram 压缩没有自己的 workqueue/kthread**；它在直接回收任务或 kswapd 的上下文里同步发生。
- slot 锁：`slot_lock()` 是 `wait_on_bit_lock(lock, ZRAM_ENTRY_LOCK_BIT, TASK_UNINTERRUPTIBLE)`（`zram_drv.c:87-94`），是**可睡眠锁**，不是自旋锁；`slot_unlock` 唤醒等待者（`:96-102`）。压缩期间只持有当前 slot 的锁（`zram_write_page` 等）。
- zsmalloc 延迟释放：`free_zspage()` 在 `trylock_zspage()` 失败时 `kick_deferred_free()`（`mm/zsmalloc.c:920-937`）→ `schedule_work(&pool->free_work)`（`:1907`，`system_wq`）→ `async_free_zspage()`（`:1873-1907`）。这也是普通 CFS kworker，只在页锁竞争时触发。
- **zram 不会写 UFS**：`CONFIG_ZRAM_WRITEBACK is not set`（`candidate/config:2052`）；手机 `/sys/block/zram0/` 也没有 backing_dev / writeback 属性。
- **结论**：zram/swap 的 CPU 开销是"回收路径上的同步 CFS 工作"；没有向 PCIe 传导的锁/回调/电源路径。能传导的只有 CPU 时间（被 RT 抢占）和（若用 swapfile）UFS I/O（B 轴）。

### 3.5 每次都"每小时重压冷页"是怎么回事，和失败时刻对得上吗？

- 手机上的 systemd 单元（只读查看，`stat` 修改时间 2026-12-06，故失败 boot 时已存在）：
  - `/etc/systemd/system/g9209-zram-recompress.timer`：`OnBootSec=10min`，`OnUnitActiveSec=1h`，`AccuracySec=5min`；
  - `/etc/systemd/system/g9209-zram-recompress.service`：`Type=oneshot`，`Nice=19`，`IOSchedulingClass=idle`，`ExecStart=/bin/sh -c "echo 86400 > /sys/block/zram0/idle; echo \"type=huge_idle priority=1 max_pages=8192\" > /sys/block/zram0/recompress"`。
  - `zram-setup.sh`：`echo lz4 > comp_algorithm`，`echo "algo=lz4hc priority=1" > recomp_algorithm`，`disksize=3221225472`，`swapon -p 100`。
- 内核侧：`recompress_store()`（`zram_drv.c:2556-2704`）解析参数；`guard(rwsem_write)(&zram->dev_lock)`（`:2629`）；`scan_slots_for_recompress()`（`:2665`，定义在 `:2402-2437`，遍历 `disksize>>PAGE_SHIFT = 786432` 个 slot，每个 `slot_lock`）；`max_pages` 限制尝试页数（`:2562/2595/2671`，`:2496-2497` 每页递减）；逐页 `cond_resched()`（`:2689`）。**同步在写 sysfs 的进程（sh，nice 19，idle IO）里跑完，内核不自己定时重压。**
- 关键的 `idle` 门槛：`idle_store()`（`zram_drv.c:453-477`）：
  ```
  uptime = ktime_get_boottime_seconds();
  if (age_sec >= uptime)
      return len;       // 直接返回，不标记任何 slot
  ```
  服务写的是 `86400` 秒（24 小时）。失败 boot 的 uptime 只有 **6544 s**，因此这两次定时运行（约 600 s、4200 s）写 `idle` 都是 no-op → 没有任何 slot 带 `ZRAM_IDLE` 标志 → `type=huge_idle` 的 recompress 一页都不会重压（只留下扫描 786432 个 slot 的空转，且是 nice 19 的 CFS 进程）。
- 相位：定时器在单调时间 600 s（+AccuracySec 最多 300 s）、4200 s、7800 s 触发。失败在 6544 s，**距上一次 ≥2044 s，距下一次 ≥1256 s**；即使考虑 5 min 精度也对不上。
- 现实 `#18`：uptime 5 分钟时 `recomp_algorithm` 读出 `#1: lzo-rle lzo lz4 [lz4hc] zstd`，`comp_algorithm` 为 `lzo-rle lzo [lz4] lz4hc zstd`，与脚本一致；定时器下次运行在 boot+10 min。
- 结论：**"zram 二次压缩定时任务触发失败"被反驳**（时间相位不对 + uptime<24h 时根本没有可压缩页 + 进程是 nice 19/idle）。

### 3.6 memcg / cgroup 压力

- 内核配置 `CONFIG_MEMCG=y`；当前 `#18` 实测：`/sys/fs/cgroup/cgroup.controllers` = `cpuset cpu io memory hugetlb pids`，根 `cgroup.subtree_control` = `cpu memory pids`；`system.slice`、`user.slice`、`init.scope` 的 `memory.max` 都是 `max`，在 `/sys/fs/cgroup` 深度 4 内也没找到数值型 `memory.max`；`systemd-oomd` 不存在/未激活。
- 根 `memory.pressure`：`some avg10=0.00 avg60=0.00 avg300=0.02 total=368567`；`full ... avg300=0.01 total=285207`（微秒），即本次 uptime ~300–400 s 内累计约 0.37 s，基本为零。
- 事故 boot 没有 memcg 遥测；但既然没有设置任何限额、没有 oomd，**不存在 cgroup 内存限额触发的强制回收**。`CONFIG_RT_GROUP_SCHED` 未开（`candidate/config:223`），所以 CPU 侧也没有 RT 带宽分区。
- 结论：**memcg 压力来源不在 cgroup**（反驳"cgroup 压力"）。

---

## 4. 证据三：手机上现在是什么状态（只读基线）

采集时间 2026-12-14 12:39–12:42 UTC，手机 `#18`，本 boot uptime 约 300–500 s（刚启动，只能作基线）。

### 4.1 内存与 PSI

```
/proc/meminfo:
MemTotal 2939432 kB  MemFree 228300 kB  MemAvailable 1058668 kB
Cached 994260 kB  Buffers 13572 kB  Dirty 220 kB  Writeback 0 kB
AnonPages 1350020 kB  Mapped 682848 kB  Shmem 68696 kB
KReclaimable 45532 kB  Slab 108964 kB  SUnreclaim 63432 kB
CommitLimit 13004044 kB  Committed_AS 9133024 kB  CmaTotal 98304 kB  CmaFree 16064 kB
/proc/pressure/memory:
some avg10=0.00 avg60=0.00 avg300=0.03 total=368567
full avg10=0.00 avg60=0.00 avg300=0.02 total=285207
/proc/pressure/cpu: some avg300=0.51 total≈7.3s ; /proc/pressure/io: some avg300=0.05
```

### 4.2 回收/交换计数（首次快照与随后 30 s 采样）

| 计数器 | 首次快照（12:38–12:39 UTC） | 30 s 采样（12:41:07 → 12:41:37） | 说明 |
|---|---|---|---|
| `allocstall_normal` | 1 | 1 → 1 | 直接回收只触发过 1 次 |
| `pgscan_direct` / `pgsteal_direct` | 152 / 34 | 152 / 34 → 152 / 34 | 30 s 内 0 增长，直接回收未发生 |
| `pgscan_kswapd` / `pgsteal_kswapd` | 443225 / 142833 | 446106 / 143722 → 480736 / 151529 | 30 s 内扫描 **+34630** 页、回收 **+7807** 页；kswapd 常规工作 |
| `pswpin` / `pswpout` | 2085 / 12952 | 2104 / 13504 → 2293 / 16127 | 30 s 内换入 +189 页、换出 +2623 页（≈10 MB）；zram 在正常工作 |
| `nr_dirty` / `nr_writeback` | 60 / 0 | 232 / 0 → 167 / 0 | 脏页 0.2–1 MB，没有回写积压 |
| `oom_kill`、`compact_stall` | 0、0 | 0 → 0、0 → 0 | |
| zram `mm_stat` | （未取） | `36454400 10727036 14647296 0 17891328 766 0 127 203` → `46161920 16597695 19546112 0 19546112 833 0 1304 1407` | 字段顺序 `orig compr mem_used mem_limit mem_used_max same_pages pages_compacted huge_pages huge_pages_since`（`zram_drv.c:1951-1966`）；orig≈36.5→46.2 MB，compr≈10.7→16.6 MB，压缩比 ≈2.8:1；mem_limit=0（无上限） |
| `/proc/swaps` | `/swapfile 8388604 0 10`；`/dev/zram0 3145724 38440 100` | zram 用量随负载涨 | **swapfile 用量 0**，全靠 zram |

解读：即使在"普通桌面 + QQ 多实例"下，zram 每秒都在换入换出、kswapd 持续扫描（这是 swappiness=150 的设计效果），**direct reclaim 计数几乎不动、内存 PSI 为 0**；这属于日常背景活动。装置 `#18` 在更早的 13 小时 boot 中同样带着这套内存配置长时间运行而未失联（见 E 轴历史与 `boots.log`），不支持"zram 常规交换本身 ⇒ 失联"。

### 4.3 CPU / IRQ / 线程

```
cpu capacity / maxfreq:
 cpu0 341 / 1.4GHz   cpu1..4 1024 / 2.1GHz   cpu5..7 341 / 1.4GHz
 → CPU2 是 Cortex-A57 大核（不是小核）；小核是 0,5,6,7
/proc/interrupts:
 47: 80 0 5867 0 0 0 0 0  GIC-0 237 Level exynos7420-pcie
 58: 80 0 5867 0 0 0 0 0  DW-PCI-MSI-0000:01:00.0 0 Edge brcmf_pcie_intr
 81/85（modem）: 1041/1041，主要在 CPU0
/proc/irq/47: smp_affinity_list=2, effective_affinity_list=2
/proc/irq/58: smp_affinity_list=0-7, effective_affinity_list=0-7
ps: 101 101 FF 50 irq/58-brcmf_pc  allowed=0-7, psr=6
    kswapd0 TS psr=3; kcompactd0 TS psr=5; psimon FF 1（allowed 0-7）psr=2
```

- 父线 47 明确绑 CPU2；MSI 58 名义 affinity 是 0-7 但计数与 47 完全相同且全落在 CPU2 列 → 通过父子链在 CPU2 派发。**线程本体 FF 50 可迁移（实际在 CPU6 跑）**。所以"CPU2 被 CFS 回收占满 → WiFi 中断线程没得跑"这一假说的两个前提都不成立。

### 4.4 全量 cgroup 与实时设置

- `memory.max=max`（system.slice/user.slice/init.scope），无任何数值限额；无 systemd-oomd。
- `/proc/sys/vm/swappiness=150`，`dirty_ratio=10`、`dirty_background_ratio=5`、`dirty_writeback_centisecs=500`、`watermark_scale_factor=10`、`min_free_kbytes=45056`。
- 设计意图（`device-config/60-g9209-server.conf:3-9`、`device-config/README.md:38-52`）就是让匿名页先压进 zram（prio 100）避免挤占 page cache，并用 10%/5% 的脏页阈值把 2.8 GiB 设备上的回写停顿压到"秒级"以下；`/swapfile`(prio 10) 只是溢出层。

---

## 5. 综合判断：支持 / 反驳 / 未定

### 5.0 证据速查表（方向 / 出处 / 原文要点）

| # | 方向 | 证据（出处） | 原文或数值 |
|---|---|---|---|
| E1 | **反驳**（严重压力） | 事故目录 `kernel.jsonl.gz`（8107 行）全量正则扫描；11 条命中全部 ≤5 s，t>10 s 为 0 | 开机 `zram: Added device: zram0`（行 563）、`Adding 3145724k swap on /dev/zram0.  Priority:100`（行 570）、`Adding 8388604k swap on /swapfile.  Priority:10`（行 513）；失败窗口行 1284-1305 无内存行 |
| E2 | **反驳**（严重压力） | 手机只读 `journalctl -b be39aa50233144359c0507f26c6ac220`（2026-12-14 12:38 UTC） | 22478 条；`grep -icE "oom\|out of memory\|page allocation\|kswapd\|blocked for more"` = **0**；`systemd-oomd` inactive/无此 unit |
| E3 | **未定**（无遥测） | 同上 journal；事故目录与 `wifi-diagnostic-20261213-0641/`；`/var/log/g9209-*` | 搜 `load average\|MemAvailable\|MemFree\|pressure/memory\|PSI:`、`MemTotal\|pgscan\|pswpin\|zram\|kswapd` 均 **0**；失败时刻的内存计数器未存档 |
| E4 | **未定**（日志不能证明无卡顿） | `candidate/config:8655-8659`；`kernel.jsonl.gz:38,51` | `# CONFIG_SOFTLOCKUP_DETECTOR is not set`、`# CONFIG_HARDLOCKUP_DETECTOR is not set`、`# CONFIG_DETECT_HUNG_TASK is not set`、`# CONFIG_WQ_WATCHDOG is not set`；`rcu_cpu_stall_suppress=1` |
| E5 | **反驳**（回收饿死 IRQ 线程） | `kernel/irq/manage.c:1251-1263`；`kernel/sched/syscalls.c:816-821`；`pcie.c:928-985`；手机 `ps`/`/proc/irq` | irq_thread → `sched_set_fifo()` → `SCHED_FIFO` prio `MAX_RT_PRIO/2`（50）；实测 `FF 50 irq/58-brcmf_pc`、`allowed 0-7`、`psr=6`；IRQ47 affinity=2，MSI 58 计数全在 CPU2 列 |
| E6 | **反驳**（短时调度延迟解释不了） | `kernel.jsonl.gz:1285,1302-1303`；`summary.json`；`near.jsonl.gz:24` | 首次超时 6543.962 s（14:01:15.087 UTC）；`timeouts.count=2498`、`medianAssocErrorPeriodSec=6.000015`；6586.134 s `Wi-Fi root ID all ones`；`FAIL-PCIe`（6586.487 s） |
| E7 | **支持（弱）**（回收可延迟 brcmf 线程的机制） | `msgbuf.c:1168`；`fweh.c:505`；`msgbuf.c:478-483` | IRQ 线程里 `brcmf_fweh_process_skb(..., GFP_KERNEL)` → `kzalloc_flex(..., gfp)` 可睡眠；等待 `wait_event_timeout(..., 2000 ms)`。仅在固件事件帧触发，本次无事件证据，也解释不了 ID 全 1 |
| E8 | **反驳**（direct reclaim 共享锁） | `mm/page_alloc.c:4448-4471,4474,4980`；`mm/vmscan.c:6752-6820,6894-6964` | 申请者上下文同步回收、`cond_resched()`、可睡眠与节流；只碰 zone/folio/可睡眠 zram slot 锁，与 PCIe/msgbuf 无共享锁 |
| E9 | **反驳**（kswapd/writeback 占死 CPU2） | `mm/vmscan.c:7855`；`mm/backing-dev.c:494`；`fs/fs-writeback.c:2501`；`mm/page-writeback.c:46,1793` | kswapd `kthread_create_on_node` 无亲和设置；`bdi_wq` 为 `WQ_UNBOUND`；`balance_dirty_pages` 睡眠节流（单次 ≤200 ms） |
| E10 | **反驳**（zram 定时重压） | 手机 `/etc/systemd/system/g9209-zram-recompress.{timer,service}`；`zram_drv.c:453-477,2556-2690` | `OnBootSec=10min`/`OnUnitActiveSec=1h`/`AccuracySec=5min`；`idle_store()` 对 `86400 ≥ uptime` 直接 no-op；触发点 600/4200/7800 s vs 失败 6544 s。服务 `Nice=19` + `IOSchedulingClass=idle`，`max_pages=8192` |
| E11 | **反驳**（zram 压缩/回收经 workqueue 或锁传导） | `zram_drv.c:87-94,2314,2380,3084-3085`；`zcomp.c:144-155`；`mm/page_io.c:607-609`；`mm/swapfile.c:3889-3891`；`candidate/config:2052-2055` | `BLK_FEAT_SYNCHRONOUS` + `SWP_SYNCHRONOUS_IO`，压缩在提交者/kswapd 上下文同步执行；slot 锁 `wait_on_bit_lock` 可睡眠；`CONFIG_ZRAM_WRITEBACK is not set`、`CONFIG_ZRAM_MULTI_COMP=y`、`CONFIG_ZRAM_TRACK_ENTRY_ACTIME=y` |
| E12 | **反驳**（zram/回收常规活动为充分条件） | 手机 `#18` 只读采样（12:39–12:42 UTC，见 §4.2） | 30 s 内 `pswpout +2623`、`pgscan_kswapd +34630`，而 `pgscan_direct/pgsteal_direct` 不变（152/34）、`allocstall_normal=1`、PSI memory 全 0；swapfile 用量 0 |
| E13 | **未定**（内存→UFS→时钟/供电间接桥） | `device-config/60-g9209-server.conf:3-9`；`device-config/README.md:38-52`；B、D 轴报告 | 8 GiB UFS swapfile(prio 10) 是物理通道；现场 swapfile 用量 0；B 排除 UFS 运行期门控传导、D 未定于上游 PLL/晶振/供电瞬态 |

### 5.1 反驳（现有证据对用户猜想中"内存回收传导"部分不利）

1. **失败时刻与整段 boot 无 OOM / 无 page allocation failure / 无 reclaim 告警**（kernel.jsonl.gz 8107 行 + 手机全量 journal 22478 行）。
2. **机制否定**：brcmf 中断前半段在硬中断上下文；线程半段 `SCHED_FIFO 50`、可跨 CPU；回收/kswapd/写回/zram 全是 CFS。CPU2 上 CFS 回收无法饿死它。
3. **锁域隔离**：回收只碰 zone lru lock / folio lock / zram 可睡眠 slot lock；与 PCIe 配置访问、msgbuf 环、dma 映射没有共享锁。
4. **失败签名不符**：根口/端点配置 ID 全 1、IRQ58 永久冻结、持续 2498 次超时 5 小时；短时调度延迟不能把 DBI 读值变成 0xffffffff，也不会连续 5 小时每 6 s 准时超时。
5. **zram 定时重压在失败时不可能实际重压**：`idle` 要求页龄 ≥86400 s，而失败 uptime 6544 s；相位也差至少 1256 s。
6. **日志里没有高负载用户态活动**：失败窗口及整个 boot 没有编译、dd、包管理、备份类进程；只有周期性的 VoLTE Python（每 ~50 s）、hsic EFS 同步、NetworkManager。

### 5.2 支持（对猜想有利的弱证据 / 机制存在）

1. **brcmf 线程内有 GFP_KERNEL 分配路径**（`msgbuf.c:1168` → `fweh.c:505`，`kzalloc_flex`），理论上可因直接回收睡眠而延迟固件事件/IOCTL 完成，造成 2 s 超时；这是本轴找到的唯一直接机制。但需要"当时有固件事件 + 严重回收"，本次无证据，且解释不了 ID 全 1。
2. **系统确实存在持续内存回收/交换活动**：swappiness=150、2.8 GiB RAM、3 GiB zram；现场基线 30 s 内换出 ~10 MB、kswapd 扫描约 3.5 万页。也就是说"回收/交换一直在发生"这个前提是真的——只是没有证据表明它和失联有因果关系。
3. **/swapfile 8 GiB 在 UFS 上(prio 10)** 提供了"内存→UFS I/O"的物理通道；如果 UFS 与 PCIe 共享时钟域存在未发现的耦合（B 轴已基本排除已知门控路径，D 轴未定于上游 PLL/供电），它仍是理论上的桥。但失败 boot 中 zram 远未满（现场起机 5 min 用 38 MB/3 GiB），且 swapfile 用量 0。

### 5.3 未定（证据缺口）

1. **失败时刻的 PSI / vmstat / swap 计数 / /proc/pressure 没有存档**，无法判断 6544 s 前后是否存在一次中等强度的直接回收或写回抖动。这是最大的证据缺口，必须靠后续仪表（实验 E-0）补上。
2. **CPU2 在 6544 s 当时在跑什么**：没有 per-CPU/调度器历史；内核也没有 schedstats（`candidate/config:8667`）。日志只能证明"系统整体没有卡死、定时器准点"。
3. **内存回收→UFS→共享时钟域/供电** 的间接桥：本轴数据不足，转 B/D 轴（B 的结论：UFS 运行期门控路径不存在、失败 boot 无 UFS 错误、内存→UFS 间接链路未定；D 的结论：软件门控/ASPM/regulator 排除，上游 PLL/晶振瞬态未定）。
4. **用户提到的 CachyOS 类比**（拉源码到机械硬盘时 PCIe 网卡失联）：本轴没有评估，属 E 轴历史类比；但本次设备失败时并无源码编译/大量回写日志。

### 5.4 对猜想的评级

**对"设备只有 2.8 GiB 物理内存，用 3 GiB zram + 8 GiB UFS swap；怀疑高 I/O 负载 + 内存回收压力 → 触发了 PCIe 失联"这个总猜想：本轴给 2★ / 5★ 支持度，直接传导部分评级"反驳（中强）"，间接传导部分"未定"。"** 目前更符合证据的描述是：这次失联是**控制器/链路/配置域一侧的硬件/时钟/供电类事件**（D 轴 H3、H6），而不是内存回收侧的压力事件；若要保留"负载/内存"作为远因，需要后续带仪表的复现来证明时间相关性。

---

## 6. 可复现、可证伪的控制变量实验（只写方案，本次未执行）

前提：以下实验均在**阶段二、获得单独批准后**进行；需 USB/串口控制台与可回退的运维窗口。每次实验只改一个变量；失败判据定义为（任一）：`brcmf_msgbuf_query_dcmd: Timeout on response` 出现、`/proc/interrupts` 的 IRQ58 在 >2 s 内不增长且 root/endpoint vendor/device 读回 `0xffffffff`、或 journal 里 `Wi-Fi loss ELBI`。每次实验结束都恢复 swap/timer 到原状并核对 `mm_stat`。

### E-0 先决：低开销内存/回收/中断仪表（不加新 PCIe 配置访问）

目的：填上"失败时无遥测"的缺口。用只读 `/proc`、`/sys` 读取 + 每 5 s 落盘（写普通文件，不写 `/sys`），不新增 PCIe 配置读取（沿用现有 `g9209-pcie-watch`/wifi-recover 的 ID 采样）。

建议脚本（放 `/usr/local/sbin/g9209-mem-watch.sh`，运行在 screen/systemd 临时单元中；输出到 `/run/g9209-mem-watch.log`，重启丢失，避免写磨损）：

```sh
#!/bin/sh
# 只读采样；每 5 s 一行；不写任何 /sys 参数、不发起 PCIe 配置访问
while :; do
  ts=$(date -u +%s.%N)
  vm=$(awk '/^(allocstall_normal|pgscan_direct|pgsteal_direct|pgscan_kswapd|pgsteal_kswapd|pswpin|pswpout|nr_dirty|nr_writeback|nr_written|pgpgout|oom_kill) /{printf "%s=%s,",$1,$2}' /proc/vmstat)
  zs=$(cat /sys/block/zram0/mm_stat 2>/dev/null | tr -s ' ' ',')
  mem=$(awk '/^(MemFree|MemAvailable|Cached|Dirty|Writeback|AnonPages|SwapCached):/{printf "%s=%s,",$1,$2}' /proc/meminfo)
  psi=$(tr '\n' ' ' < /proc/pressure/memory)
  io=$(tr '\n' ' ' < /proc/pressure/io)
  cpu=$(cut -d' ' -f1-3 /proc/loadavg)
  irq=$(awk 'NR==1||/brcmf_pcie_intr|exynos7420-pcie/ {printf "%s ",$0}' /proc/interrupts | tr '\n' ';' | tr -s ' ')
  printf '%s|load=%s|mem=%s|psi_mem=%s|psi_io=%s|vm=%s|zram=%s|irq=%s\n' "$ts" "$cpu" "$mem" "$psi" "$io" "$vm" "$zs" "$irq"
  sleep 5
done
```

- 变量：无（观测）；对照：不需要。
- 判据：下次自然失效后 30 s 内，能回答"failure 前 5 min 的 PSI memory some/full、allocstall_normal 增量、直接 pgscan、zram 换出、nr_writeback、IRQ58 增量"各是多少；若 failure 前 5 min 全部为 0/平坦，则判定"失败时刻没有内存压力"（证伪），若显著升高则重新开启 A 轴假设。
- 耗时：常驻，开销 <0.1% CPU；每 5 s 一条 ~600 B，约 10 MB/天（写到 tmpfs 不掉盘）。

### E-1 纯内存回收压力（zram-only，隔离 UFS swap）vs 空闲 vs 纯 CPU 负载

| 项 | 内容 |
|---|---|
| **变量** | 持续匿名内存压力（直接回收 + kswapd + zram 压缩/解压），**强制全部由 zram 承受**：实验前 `swapoff /swapfile`（记录原状，实验后 `swapon -p 10 /swapfile`），只保留 `/dev/zram0`；用 `stress-ng --vm 4 --vm-bytes ALLOC_GB --vm-keep --timeout DURATION` 分档 `ALLOC_GB=2.0/2.5/3.0/3.5`（每档 30 min），目标：`/proc/pressure/memory some` 持续 >20%、`allocstall_normal` 与 `pgscan_direct*` 明显上升、zram `orig_data_size` 持续增长。 |
| **对照 1** | 同内核、同环境、同时长**空闲**（无压）2 h。 |
| **对照 2** | 同量 CFS CPU 负载、无内存压力：8 个 `taskset -c N yes > /dev/null`（或 `stress-ng --cpu 8`）2 h（`/proc/pressure/memory ≈ 0`）；用于把"CPU 时间竞争"与"回收路径"分开。 |
| **观测** | E-0 仪表 + 现有 watchdog：IRQ58 计数、root/endpoint ID、brcmf 超时时间戳、PSI、zram/WB 计数。 |
| **判据** | **支持** = 在 `some>20%` 持续 ≥10 min 的窗口内或其后 60 s 内首次出现 brcmf 超时，且对照 1/2 不出现；并且能重复 2 次。**反驳** = 完成 2 次试验（≥4 h 的充分压力）期间无任何 brcmf 超时、ID 始终 `0x144d:0xa574` / `0x14e4:0x43e9`。**签名区分**：若出现"仅固件超时、root/endpoint ID 正常"，说明是调度/线程路径（支持 §3.1 的 GFP_KERNEL 机制）；若出现 ID 全 1，则需再判定是压力间接引起还是共因。 |
| **预计耗时** | 每次试验 4 h（4 档×30 min + 观察 2 h）+ 空闲对照 2 h + CPU 对照 2 h；两次重复共 ~12 h。 |
| **风险/回滚** | 3.5 GiB 级匿名分配（zram 容量已满时）会触发 OOM-kill 风险，实验前确认 `MemAvailable`、设置 `vm.overcommit_memory` 不变、串口能登录；`swapoff /swapfile` 可能因空闲页不足失败，失败即中止并恢复；实验结束 `swapon -p 10 /swapfile` 并 `cat /proc/swaps` 核对；不改 `/sys` 时钟/电源。 |

### E-2 内存压力→UFS swapfile / 脏页回写 →（B/D 的）共享时钟域桥

| 项 | 内容 |
|---|---|
| **变量** | 让**`/swapfile` 真正被读写**的匿名内存压力：保留 zram（先填满 zram 的 3 GiB 未压缩容量）或用 `swapoff /dev/zram0` 单独用 `/swapfile`；总量 `ALLOC_GB=9–12`（分块触碰，避免一次性 OOM），使 `pswpout`/`pswpin` 明确落到 `/swapfile` 所在块设备（`sda20`/sda）。 |
| **对照 1** | E-1 的 zram-only 组（UFS 上没有 swap 流量）。 |
| **对照 2** | **纯 I/O、无内存回收**：先确认根文件系统可用空间，`dd if=/dev/zero of=/var/tmp/exp.bin bs=1M count=2048 conv=fdatasync`（或 `fio`）循环写/读同一文件 2 h，保持 `memory pressure ≈ 0`；再叠加 `sync` 与读回。 |
| **观测** | `pswpin/pswpout` 差分、`/proc/diskstats` sda 的写/读扇区差分、`/proc/pressure/io`、UFS runtime status、E-0、IRQ58/root ID。 |
| **判据** | 若**只有**"UFS swap 真实读写"组在内存压力期间失联，而对照 1（zram-only）与对照 2（纯文件 I/O）都不失联 → 支持"内存回收通过 UFS/共享资源间接传导"（请 B/D 轴按 UFS/clock 直查）；若对照组 2 也失联 → 与内存回收无关，是 I/O/共享资源问题；若所有组都不失联 → 间接桥不成立。 |
| **预计耗时** | 每组 ≥3 h ×2 次重复；准备/恢复 1 h。 |
| **风险/回滚** | 12 GB 匿名分配 + 8 GB swapfile 可能长时抖动，必须在有串口且接近现场的条件下做；`swapon/swapoff` 恢复原优先级（zram 100、swapfile 10）；绝不写时钟/门控/PMU；失败即停压并恢复 swap。 |

### E-3 zram 重压相位对齐（直接检验"每小时冷页重压"假说）

| 项 | 内容 |
|---|---|
| **变量** | 在 zram 已有 ≥1 GiB 数据且部分页龄 >86400 s（需要系统 uptime >24 h；或临时把 `/sys/block/zram0/idle` 的值改成 0——**这属于写 `/sys`，仅在批准后的实验窗口**）时，手动执行与 timer 完全相同的 `echo "type=huge_idle priority=1 max_pages=8192" > /sys/block/zram0/recompress`，连续 10 次、间隔 10 min；记录每次 sysfs 写入的耗时（`time`）、期间 PSI/zram/IRQ58/ID。 |
| **对照** | 同长时段**不触发** recompress（timer 暂停/相位错开）；以及 10 次触发但 zram 为空（无页可压）的对照。 |
| **判据** | 支持 = 某次触发后 ≤60 s 内首次出现 brcmf 超时，且重复 ≥2 次；反驳 = 10 次（乃至 3 轮）触发后 30 min 内均无任何 WiFi 事件。 |
| **预计耗时** | 2–4 h（依赖已有 24 h uptime 或获批改 idle 阈值）。 |
| **备注** | 在失败 boot 的 uptime 6544 s 条件下，`idle_store` 对 `86400` 直接 no-op（`zram_drv.c:471-474`），所以**原封不动的失败时刻根本不可能发生冷页重压**；本实验只用于验证"即使真的重压也不会触发"。 |

### E-4（可选，正对照）什么才算"能饿死 irq 线程"

若想验证"IRQ 线程被饿死会造成同样的超时"，需要在实验窗口用 `chrt -f 60` 在 **全部 8 个 CPU** 上放忙循环（高于 irq 线程 prio 50），并临时允许 RT throttling 或把带宽调高；这会对系统造成秒级卡顿和其他副作用，**只建议在无 SSH 依赖的串口会话下做一次 10 s 级验证**，且必须先确认 `brcmf` 线程在该窗口超时但 **ID 仍为 0x144d/0x14e4**（说明只是调度延迟，而不是本故障的 ID 全 1）。这不是本轴的主实验，且本次未执行。

---

## 7. 未决问题与交接

1. **给 B 轴**：E-1/E-2 已覆盖"内存→UFS"耦合的验证；B 已报告 UFS 运行期不 gate PCIe、失败 boot 0 UFS 错误；若后续 E-2 有正结果，请按 UFS runtime PM / CMU_FSYS1 / 上游 PLL 路径重开。
2. **给 D 轴**：本轴没有发现运行时软件清时钟/改供电路径；失败签名（ID 全 1、ELBI LINK_DOWN=1）与本轴所有机制不符，D 的"上游晶振/PLL/供电瞬态未定"仍是主要候选。
3. **给 E 轴**：本轴只审计了 12-13 这次失败 boot；历史 boot 的内存/负载相关性（尤其 12-11 的四次失败、boot -5 的 32 小时）请用同样的 `journalctl -b <id>` 方式判读（注意 systemd 无 info 日志、无内存遥测）。
4. **给 lead / 用户**：建议下一步先部署 E-0 仪表（不改内核、不写 `/sys`、只读 `/proc`+`/sys` 采样落 tmpfs），等下一次自然复现，用数据一次性回答"失败时有没有压力"；在此之前，不建议把"内存回收"列为修复方向（B/D 轴证据也指向控制器/链路/上游时钟）。用户猜想可保留为"远因待验"，但**直接的内存回收→IRQ 饿死机制应视为已排除**。

---

## 附录：本次复现用到的只读命令

```bash
# 1) 事故内核日志按记忆关键词过滤（t>10s 为 0 命中）
python3 - <<'PY'
import gzip,json,re
kw=re.compile(r'page allocation failure|Out of memory|oom|kswapd|zram|swap|writeback|blocked for more than|INFO: task|hung|schedule while atomic|WARNING|BUG|Call trace|reclaim|zsmalloc|Mem-Info|compact',re.I)
for i,l in enumerate(gzip.open('src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/kernel.jsonl.gz','rt',errors='replace'),1):
    d=json.loads(l); m=d.get('MESSAGE','')
    t=int(d.get('_SOURCE_MONOTONIC_TIMESTAMP',0))/1e6
    if kw.search(m): print(i, round(t,3), m[:120])
PY

# 2) 失败窗口（单调 6539..6590）
awk -F'\t' '$2>=6539 && $2<=6590' /tmp/A-kernel-dump.txt

# 3) 手机全量 journal（失败 boot）内存关键词
ssh root@192.168.5.34 'journalctl -b be39aa50233144359c0507f26c6ac220 --no-pager | grep -icE "oom|out of memory|page allocation|kswapd|blocked for more"'

# 4) 现场基线快照
ssh root@192.168.5.34 'cat /proc/meminfo /proc/pressure/memory /proc/swaps /sys/block/zram0/mm_stat; grep -E "^(allocstall_|pgscan_|pgsteal_|pswpin|pswpout|nr_dirty|nr_writeback|compaction|compact_stall)" /proc/vmstat; for i in 47 58; do echo irq$i $(cat /proc/irq/$i/smp_affinity_list) $(cat /proc/irq/$i/effective_affinity_list); done; awk "NR==1||/brcmf_pcie_intr|exynos7420-pcie/" /proc/interrupts; ps -eo pid,tid,cls,rtprio,comm,psr | grep -E "irq/58|kswapd|kcompactd"; cat /sys/fs/cgroup/cgroup.controllers /sys/fs/cgroup/cgroup.subtree_control'

# 5) zram recompress timer 与 idle 语义
ssh root@192.168.5.34 'systemctl cat g9209-zram-recompress.timer g9209-zram-recompress.service; cat /usr/local/bin/zram-setup.sh'
```
