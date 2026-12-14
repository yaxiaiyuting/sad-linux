# Wi-Fi 失联（阶段三）K 轴：2536.79 s 掉链诱因挖掘

- 调查对象：2026-12-14 22:29:44 CST（UTC 14:29:44），#19 内核，boot `62f90a47-97b9-4f16-b7ff-34f334e4572e`
- 现场：`/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`
  （下称 `INC/`；行号均 1-based）
- 只读范围：未改源码、未写 `/sys`、未重启/刷机/跑负载。手机侧只用 `ssh root@192.168.42.2` 读 `journalctl`、`/proc/interrupts`、`/proc/uptime`、`/proc/loadavg`、`sysfs thermal`。
- 证据优先级：dmesg monotonic uptime（可靠）> 手机 journal 墙钟（boot 后 17 s 已与真实墙钟对齐）> samples2.log 墙钟（sentry `time.time()`）。

## 0. 结论先行

| 问题 | 结论 | 关键依据 |
| --- | --- | --- |
| 除已知实验窗口外，失败前有没有采样趋势/异常？ | **没有。** 最后一次字段级异常窗口结束于 **22:03:44.249**；之后约 26 分钟全部字段稳态。`i47/i58` 无加速；`lnk` 随机位统计无漂移；最后 15s 中断率反而低于静息基线。 | `samples2.log:1804–3406`；§2.3 |
| 所有非稳态帧都能对上我们做过的实验吗？ | **能，但任务书/阶段三文档的实验清单不完整**（见 §0.1 三处修正）。全部异常帧都能对上人工实验或 driver 自身的 ELBI 握手瞬态。 | `samples2.log:889–950, 1046–1101, 1187–1218, 1234, 1317–1406, 1790–1804`；journal SSH 会话时间 |
| `dmesg`/journal 有没有与 2536.79 s 对齐的事件（进程、定时器、网络、蓝牙、GPU、相机）？ | **没有。** 2520–2537 s 无任何非周期事件；最后一条非周期用户态日志在 22:29:29.706，距掉链 15.09 s。 | `INC/dmesg.txt:11344–11348`；手机 journal 22:29:29.706 |
| 之前“每 N 秒一次”的活动相位是否接近 2536.79？ | **均不对齐**：chatty 3.752s 相位 0.46、VoLTE 51.54s 相位 0.47、panfrost 15.03s 且最后一条早 174.72s、arris-probe 早 110.3s。 | §3.3 |
| 8 个（7 历史 + 本次）uptime 有无周期/同余规律？ | **没有。** 样本 SD CV≈2.07；排序差分 270.014–62636.992 s，无固定间隔；无共同模数。7 个历史“首次超时”小数位 0.016–0.032 s 是超时检测相位的量化伪影，不是触发相位。 | §4 |
| 这次 boot 的其它异常与失败对齐吗？ | **不对齐。** panfrost GPU fault 9519 行、chatty 重启循环、VoLTE/LTE 失败循环、arris 探针循环都在故障前长期存在且相位不匹配；journal 无 thermal 记录。 | §5 |
| 有没有新的、未解释的并发信号？ | **有一条：USB gadget 在 link event 后 0.71 s 断开**（host kernel `USB disconnect` + phone `dwc3 request was not queued` + `usb0` 撤销 + `login[746]` 关闭），24 min 后才重新枚举。历史两个可查 boot 的故障时刻没有该现象。方向在后（晚 0.71 s），因果未定。 | §3.4 |
| 总评 | **未找到可归因的触发源。** 0 条前兆证据；1 条未解释的同步并发。1 Hz 采样 + ELBI/DBI 可见性看不到亚秒级前兆，不能把“没看到”等同于“不存在”。 | 全文 |

### 0.1 与任务书 / 阶段三现场文档的三处口径修正

1. **`ex1=1` 120 帧并非全部在 21:48–21:50**：实际分成两段（加 1 个单帧）：`21:48:57.151–21:49:55.909` 53 帧、`21:54:32.839` 1 帧、`21:55:52.494–21:57:22.234` 66 帧。`exm=0` 51 帧分布为 23 + 28。两段都精确落在来自主机 `192.168.5.32` 的 SSH 实验会话期间（21:48:55.978–21:49:56.270、21:55:52.143–21:59:12.246）。
2. **多出一个 22:03:30–22:03:44 的 `op=dormant` 15 帧窗口**：NetworkManager `audit: op="device-disconnect" interface="wlp1s0" pid=13437 uid=0`（22:03:30.342）→ `radio wireless-enabled:on`（22:03:33.768）→ 重新激活（22:03:43.844–45.408）。这是人工/脚本断连重连实验，距故障 33 分钟，非自发前兆。
3. `lv=0x1a` 在 **21:48:13.779**（不是 DBI 风暴“期间”；风暴 21:48:57 才开始），距 boot 约 46 s，仅 1 帧；且“除实验窗口外完全稳态”严格说还要加上 `lnk` 读值的零散随机位翻转（最后一次 22:22:01.909，见 §2.2）。

时间口径另有一处：boot 后约 16.8 s 处手机时钟被 `arris-clock` 用 HTTP Date 向前校准，**用 dmesg uptime 换算墙钟时 `21:45:44 + 2536.79 ≠ 22:29:44`**；详见 §1。

---

## 1. 时间基准

- `dmesg` monotonic 是主时钟：link event `[2536.793447]` ↔ 手机 journal `22:29:44.793170`，两者对齐后 **dmesg 0.000 ↔ 真实墙钟 21:47:28.00 CST**（post-sync offset = 78447.9997 s）。
- 手机早期时钟偏慢约 103 s：journal 最早行 `21:45:44.751` 是 RTC 表观时间；逐条匹配 dmesg↔journal 的 kernel 消息可见 offset 在 **uptime 16.647→16.813 s 处跳变 +105.808 s**（同时段 `arris-clock[1129]: clock set from HTTP Date: Mon, 14 Dec 2026 13:47:44 GMT` 落在 journal 21:47:44.008729）。所以真正的 #19 启动时刻约 **21:47:28 CST**；samples2.log 的 sentry 时间戳都是 post-sync 墙钟，与 dmesg 对齐。
- 主机时区 GMT/UTC；主机日志 `14:29:45` = 手机 `22:29:45 CST`，不要混淆。
- 已核对 `INC/meta.json` 的 `uptime_s=2540.21`：触发样本 `22:29:45.212` 对应 uptime≈2537.22 s，meta 比它晚约 3.0 s（比 link event 晚 3.42 s）。`evidence()` 在 0.3 s + 2 s 确认后才读 `/proc/uptime` 并写盘（`tools/g9209-wifi-sentry2.py` 的 `main()` / `evidence()`），meta 里的 uptime 不是采样时刻的 uptime。

---

## 2. samples2.log 全量分析（3407 帧）

### 2.1 文件实际跨 4 个 boot 段

| 行号 | 帧数 | 时间（墙钟 CST） | 说明 | `enl` |
| ---: | ---: | --- | --- | --- |
| 1–830 | 830 | 21:23:38.606–21:36:54.302 | 旧 boot（i47 从 58338 到 80582；与 #19 无关） | `00000002` |
| 831–836 | 6 | 21:39:14.105–21:39:18.915 | 中间启动段 | `00000012` |
| 837–840 | 4 | 21:44:30.037–21:44:32.999 | 中间启动段 | `00000012` |
| 841–3407 | 2567 | 21:48:10.870–22:29:45.212 | **本次 #19 boot** | `00000012` → 末帧 `00000002` |

段间空隙 139.8 s / 311.1 s / 217.9 s，且 i47/i58 计数回卷到小值；前 3 段除 `enl` 差异外无任何非稳态帧。以下只分析第 4 段（当前 boot）。

### 2.2 当前 boot 全部非稳态帧（除末帧外）

| 类型 | 帧数 | 行号 | 墙钟时间 | 性质/佐证 |
| --- | ---: | --- | --- | --- |
| 触发帧 | 1 | 3407 | 22:29:45.212 | `ep=ffffffff sp=00020038 pl=00000100 enl=00000002 ens=00000001 lv=0x18 lnk=0339c511 i47=84242 i58=84241` |
| `ex1=1` | 120 | 889–950, 1234, 1317–1406 | 21:48:57.151–21:49:55.909（53）；21:54:32.839（1）；21:55:52.494–21:57:22.234（66） | DBI 读风暴/实验期间的 ELBI 握手瞬态；两段均与主机 SSH 会话对齐（21:48:55.978–21:49:56.270、21:55:52.143–21:59:12.246） |
| `exm=0` | 51 | 与两段 ex1 重叠 | 23 帧在第一段，28 帧在第二段 | 同上；21:54:32 单帧只有 `ex1=1`（`exm=1`） |
| `op=down` | 36 | 1046–1052, 1058–1064, 1070–1077, 1083–1089, 1095–1101 | 21:51:27.920–21:52:20.669（5 轮） | `nmcli radio wifi off/on` 实验（已知） |
| `op=dormant` | 15 | 1790–1804 | 22:03:30.824–22:03:44.249 | NM `device-disconnect` pid 13437（22:03:30.342）→ radio on → reassoc；任务书未列的额外实验窗口，距故障 33 min |
| `lnk` 低 5 位 `0x14` | 32 | 1187–1218 | 21:53:47.738–21:54:17.490 | ASPM L1 实验（已知）；该窗口 `lnk` 恒为 `0x00bf6d14` |
| `lv=0x1a` | 1 | 844 | 21:48:13.779 | 多出 bit1（MSI pending），早期 boot 单帧，无伴随 link-down 日志 |
| 其它字段变化 | 0 | — | — | `sp/lv/pl/enl/ens/enp/lts/dst/aw/ar/rn/pcs/pma/gac...lock/to` 除上述窗口外全部稳定 |

**说明（为什么 ex1/exm 能证明是 DBI 风暴）**：`src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c:218-258` 的 `exynos7420_pcie_dbi_prepare()` 在每次 DBI 读/写前写 `APP_REQ_EXIT_L1=1, APP_REQ_EXIT_L1_MODE=0`，访问后恢复 `MODE=1, EXIT_L1=0`。sentry 自己每秒读 `/sys/.../config` 也会经过这条路径，但该瞬态远短于 1 s 采样周期（两次 MMIO 写之间到下一次写之间），只有外部高频 DBI 读风暴时 1 Hz 采样才频繁抓中。`21:57:22` 之后 1900+ 帧 `ex1` 全 0，说明没有持续 DBI 访问风暴。

### 2.3 失败前趋势统计（当前 boot，排除末帧）

**(a) `i47`/`i58` 增量速率（1 Hz 样本间差 / dt；`i47` = GIC 237 父中断，`i58` = brcmf MSI，和中均含 CPU0 的 80 次）**

| 窗口 | 样本 n | 增量合计 | 均值 /s | 中位 /s | 最大 /s |
| --- | ---: | ---: | ---: | ---: | ---: |
| 21:48:10–21:58:00（实验期） | 605 | 51857 | 87.71 | 16.82 | 758.4 |
| 21:58:00–22:10:00 | 750 | 18658 | 25.90 | 7.35 | 1455.9 |
| 22:10:00–22:20:00 | 619 | 5009 | 8.38 | 4.21 | 102.9 |
| 22:20:00–22:25:00 | 305 | 2166 | 7.24 | 3.15 | 44.2 |
| 22:25:00–22:29:44 | 286 | 5760 | 20.77 | 3.15 | 1207.8 |
| 22:28:44–22:29:44（最后 60 s） | 60 | 678 | 11.25 | 2.39 | 76.5 |
| **22:29:29–22:29:44（最后 15 s）** | 15 | **53** | **3.39** | **2.10** | **19.8** |

- 最后 15 s 共 53 次中断，均值 3.39/s、中位 2.10/s，**低于** 22:10–22:25 静息段（均值 8.38/7.24/s，中位 4.21/3.15/s）；无加速。最后 60 s 均值 11.25/s 被 22:29:19–29 的一次 425 次中断尖峰抬高（距掉链 15 s）。
- 更大的尖峰在 22:27:53–54（463+1151=1614 次/sample），时间与 journal `22:27:54.464` 的 arris 镜像/测速探针输出（`python3[23170]: ... site=2KB/s api=33844ms ... tuna=3097KB/s`）相邻；同类尖峰在 22:00、22:05、22:27 等反复出现（`delta>30` 的区间共 399 个，其中 21:58 后 156 个），属常规网络流量/探测，不是独有前兆。
- `i47 - i58`：2564/2567 帧为 0。两帧为 -1（`samples2.log:1009` 21:50:52.427；`:3249` 22:27:08.606）是读取 `/proc/interrupts` 时 IRQ47 行先于 IRQ58 行的**读竞争伪影**（中断落在这两行之间时 i58 多 1）。末帧 `+1`（84242 vs 84241）是真实事件：link-down 只让 GIC 父中断 +1，Wi-Fi MSI 未增长（与 `last_irq=0x100/0x0/0x14` 一致）。

**(b) `lnk`（ELBI `RDLH_LINKUP`，0x074）高位抖动统计（健康 L0 帧 n=2534）**

- 正常形态固定为 `0x03xxxx11`：低 5 位固定 0x11（L0）；bit8–23 近似均匀随机：每 bit 1 频率 0.480–0.547，熵 0.994–1.000；每帧 1 的个数均值 8.097/16（期望 8.0）；相邻帧汉明距离 8.043±2.017（期望 8.0±2.0）；相邻 16-bit 字段 lag-1 自相关 -0.020；相邻完全相同的只有 4/2533。**不是慢变量，也不是计数器；就是读回字段的随机抖动。**
- 分窗均值（字段值/平均 1 个数）：21:48–58: 32607.4 / 8.026（n=573）；21:58–22:10: 33321.0 / 8.185（750）；22:10–22:20: 33798.0 / 8.039（619）；22:20–22:25: 33024.6 / 8.252（305）；22:25–22:29:44: 32592.3 / 7.976（286）；最后 300 s: 32811.7 / 8.003（302）；最后 60 s: 33169.6 / 7.917（60）。全在 32768 附近。
- 安静期前后对比（21:58–22:20 n=1369 vs 22:20–22:29:44 n=591）逐 bit 卡方合计 13.67（df=16，p≈0.62），无差异。
- 稀有读值：`(lnk & 0xe0) != 0`（低位多 bit6/7）7 帧（最末 22:18:50.024，`0x031cbcd1/0x031c1cd1`）；`lnk>>24 != 0x03` 47 帧，其中 32 帧是 ASPM L1 实验（`0x00bf6d14`），散在 15 帧（最末 22:22:01.909，`0x01779111`）。这些同样散布在整个 boot，出现频率无故障前上升趋势；最后 7m43s 未再出现（最后 462 帧）。

**(c) `ex1=1` 瞬态频率**

- 120 帧全部落在实验会话窗口（§0.1 修正 1）；21:57:22 之后 0 帧。若“每次 driver DBI 访问都会在 1 Hz 采样中可见”，sentry 自己每秒的 config 读也应持续出现；实际没有，说明正常访问的 ELBI 握手太短，1 Hz 采样只在持续风暴时捕获。**不能据此说 driver 访问频率在故障前升高**——没有。

**(d) 最后 26 分钟**

- 最后一次字段级窗口 `op=dormant` 结束 22:03:44.249（`samples2.log:1804`）；之后到 `:3406`（22:29:44.050）所有监控字段恒定稳态。
- 最后一帧健康样本 22:29:44.050（`ep=43e914e4 ... lnk=03ba5011 i47=i58=84241`）；**0.743 s 后** link event 2536.793447。1 Hz 采样在 22:29:44.050 到 22:29:45.212 之间没有其他帧，触发发生在采样间隙内。

**阶段三 §3.4 的判断“除实验窗口外，故障前 35 分钟完全平稳”需要收紧为**：“除实验/操作窗口和 `lnk` 随机读值抖动外，故障前约 26 分钟（22:03:44.249→22:29:44.050，1559.80 s）全部字段稳态；最后一次稀有读值在 22:22:01”。不改结论（无前兆），但把口径写准。

---

## 3. dmesg / journal 在 2536.793 s 前后的活动

### 3.1 2520–2545 s 的非 chatty/非 panfrost 行（`INC/dmesg.txt`）

| dmesg 行 | uptime (s) | 内容 |
| ---: | ---: | --- |
| 11344 | 2536.793447 | `Wi-Fi link event: level=0x0 special=0x14 enable=0x12 link=0xc4a4a02 dstate=0x0 ltssm_en=0x1` |
| 11345 | 2536.793504 | `Wi-Fi FSYS1: aclk=0xffffffff pclk=0xffffffff sclk=0xffffffff/...` |
| 11346 | 2536.793528 | `PCIe link down event` |
| 11347 | 2537.217339 | `Config iATU control read all ones, skipping access` |
| 11348 | 2537.504736 | `dwc3 15400000.usb: request 0000000003da6d8a was not queued to ep1in` |

- 2400–2545 s 内其它非 chatty/非 panfrost 行只有 `g9209-volte.service: Failed with result 'exit-code'`，在 2410.073003、2461.437743、2512.976752（周期 ~51.5 s，见 §3.3）；下一次预计 2564.5 s 左右，本次掉链在两次之间。
- 整 boot 仅这 1 次 `Wi-Fi link event` / `PCIe link down event`；没有第二次掉链或 link train 记录。
- 2543.985367 的首个 `brcmf_msgbuf_query_dcmd: Timeout on response`（手机 journal 22:29:51.985）不在 `INC/dmesg.txt` 里——该文件在 2538.852506（`chatty-daemon` 最后一行）截断；后续行取手机 live journal。

### 3.2 journal 22:29:40–22:29:46 完整内容（手机 `journalctl -b -o short-precise`）

```
22:29:43.054828 chatty[25682]: Failed to register: Unable to acquire bus name 'sm.puri.Chatty'
22:29:43.073212 systemd[869]: chatty-daemon.service: Failed with result 'exit-code'.
22:29:44.793170 kernel: exynos7420-pcie 157b0000.pcie: Wi-Fi link event: level=0x0 special=0x14 enable=0x12 link=0xc4a4a02 dstate=0x0 ltssm_en=0x1
22:29:44.794564 kernel: ... Wi-Fi FSYS1: aclk=0xffffffff pclk=0xffffffff sclk=0xffffffff/0xffffffff/0xffffffff
22:29:44.795619 kernel: ... PCIe link down event
22:29:45.213182 kernel: ... Config iATU control read all ones, skipping access
22:29:45.506748 kernel: dwc3 15400000.usb: request 0000000003da6d8a was not queued to ep1in
22:29:45.514346 avahi-daemon[374]: Withdrawing address record for 192.168.42.2 on usb0.
22:29:45.514467 avahi-daemon[374]: Leaving mDNS multicast group on interface usb0.IPv4 with address 192.168.42.2.
22:29:45.514525 avahi-daemon[374]: Interface usb0.IPv4 no longer relevant for mDNS.
22:29:45.514888 login[746]: pam_unix(login:session): session closed for user root
22:29:46.830902 chatty[25711]: Failed to register: Unable to acquire bus name 'sm.puri.Chatty'
22:29:46.849027 systemd[869]: chatty-daemon.service: Failed with result 'exit-code'.
```

（主机 `INC/journal.txt:3988–4000` 是同样内容的秒级版本；`INC/journal.txt` 因 `-n 4000` 只覆盖 22:21:32–22:29:46，完整 boot 日志由手机 SSH 读出，>18k 行且仍在 post-failure 增长。）

### 3.3 周期性活动相位对比

| 活动 | 周期/统计 | 掉链前最近一次 | 与 link event（2536.793447 / 22:29:44.793）关系 | 结论 |
| --- | --- | --- | --- | --- |
| chatty-daemon 重启失败循环 | 3.752 s（min 3.527, max 19.165，其中大间隙是早期启动） | 22:29:43.073212（uptime ≈2535.07） | 早 1.720 s，相位 0.458；下一次 22:29:46.849 晚 2.056 s | 不对齐 |
| g9209-volte / LTE 失败循环 | ~51.54 s（boot 内 91 次） | 22:29:20.703568（失败），22:29:29.707 触发下一次 LTE 重试 | 早 24.09 s，相位 0.467；下个失败约 22:30:12（晚 ~27.5 s） | 不对齐 |
| panfrost GPU js fault 爆发 | ~15.03 s 一簇（5–10 s 密集） | 最后单条 22:26:50.061（uptime 2362.070） | 早 174.72 s；15.03 s 取模余量 9.39 s；之后无 fault | 不对齐，且早已停止 |
| arris-probe / 镜像测速输出 | 约 5 min 一次失败/输出 | 22:27:54.464 输出（早 110.33 s）；上一失败 22:24:01.25（早 343.5 s） | 不对齐；其网络流量对应 22:27:53–54 的 IRQ 尖峰（早 110 s） | 不对齐 |
| arris-ddns.timer | 5 min | 22:28:38.769（早 66.0 s） | 不对齐 | — |
| snowluma attach / attach.sh | 5 min 级 | 22:29:01.909（早 42.9 s） | 不对齐 | — |
| wifi-recover.timer | 60 s | 22:29:59.147 才报 `FAIL-PCIe`（晚 14.4 s） | 是故障后检测，不是触发 | — |
| systemd-tmpfiles-clean / fwupd / zram 等 | 分/小时/天 | 22:02:27 / 22:03:26 / 22:57:28 等 | 距故障均 >30 min 或有小时级间隔 | 不对齐 |

**失败前最近的非周期用户态活动**（手机 journal）：
- 22:29:01.909 `attach.sh`: `[状态] uin=... status=online`
- 22:29:18.071–418 `[hsic-companion]` EFS Sahara sync #24 complete（RAM-only, 1 MiB）
- 22:29:20.704–973 `g9209-volte.py` Initial VoLTE bring-up failed（周期失败之一）
- 22:29:29.706–788 触发 LTE mode preference / ctnet initial bearer（周期重试）
- 之后 15.09 s 内 **无任何非周期用户态日志**，直到 22:29:44.793 kernel link event。

没有发现蓝牙、相机、GPU、网络管理、定时器服务在 22:29:44 同一秒有“新出现”的活动；`rfkill` 现态 WLAN/Bluetooth 均未 block（live 读取）。

### 3.4 新线索：同秒 USB gadget 断开（未解释）

时间：**link event 后 0.71 s**（不是之前）。

- 手机：`22:29:45.506748 kernel: dwc3 15400000.usb: request 0000000003da6d8a was not queued to ep1in`（`INC/dmesg.txt:11348`）；`22:29:45.514` avahi 撤销 `192.168.42.2 on usb0`，`login[746]` ttyGS0 会话关闭（`INC/journal.txt:3994–3998`）。
- 主机：`journalctl -k` 在 **14:29:45 UTC** 记录 `usb 3-1: USB disconnect, device number 14` 和 `cdc_ether 3-1:1.2 enp6s0f4u1i2: unregister`。下一次枚举在 **14:53:33 UTC**（`usb 3-1: new high-speed USB device number 15`，cdc_ether 重新注册），即 USB gadget 网络中断了约 23m48s。手机侧 `usb0` 重建时间同为 `22:53:33`。
- 历史对照：手机保留的旧 boot 中，boot -5（`be39aa50…`，12-13 22:01:15 首次超时那次）和 boot -10（`0beefccc…`，12-12 19:54:11 首次超时那次）在故障时刻窗口内都没有 `dwc3 ... not queued` / `login` 关闭 / USB disconnect；boot -5 的同类 dwc3 消息出现在 20:36:19（远早于其 22:01 故障），与故障不相关。
- 评估：本次 USB 断开发生在 PCIe link event 之后 0.7 s，**不能当作触发因**（除非 host 时间分辨率把顺序掩盖到同一秒；手机侧是精确到微秒的 45.506）。但它提示可能是同一系统级瞬态（FSYS1/USB/PCIe 共享域、PMIC/供电、或 host 侧动作）的下游表现。历史不全复现 ⇒ 不是该类故障的必要条件，但本次值得单独验证。`wifi-recover.sh` 的 FAIL 分支说“保留 USB”，未触碰 USB；不是看门狗造成的断开。
- 另：主机 `modeswitch.service` 在本秒附近高频重启崩溃（端口 8099 占用），但它在 14:29:41–48 一直每 2–3 s 重启（counter 35764/35765），与故障不特异；不视为触发。

---

## 4. 历史 uptime 与 kernel 编译/启动时间

### 4.1 8 个点（7 次历史“首次超时” + 本次 link event）

| 值 (s) | 说明 | 与下一个排序值差分 (s) |
| ---: | --- | ---: |
| 30.030 | 历史 #5 首超时 | 950.994 |
| 981.024 | 历史 #4 | 968.992 |
| 1950.016 | 历史 #2 | 586.777 |
| **2536.793447** | **本次 link event**（不是首超时；本次首超时 2543.985367） | 637.223 |
| 3174.016 | 历史 #3 | 270.014 |
| 3444.030 | 历史 #1 | 3100.002 |
| 6544.032 | 历史 #7 | 62636.992 |
| 69181.024 | 历史 #6 | — |

- 7 个历史值：均值 12186.31 s，样本 SD 23348.29 s，**样本 CV≈2.07**（E 轴口径）；总体 CV≈1.92；含本次总体 CV≈2.01。无固定间隔（差分 950.994 / 968.992 / 1224.000 / 270.014 / 3100.002 / 62636.992，含本次混排亦同）。
- 模数检验：mod 1 / 2 / 3 / 6 / 10 / 15 / 30 / 60 / 300 / 900 / 1800 / 3600 均无共同余数类（例如 mod 60 = 30.03, 21.02, 30.02, 16.79, 54.02, 24.03, 4.03, 1.02）。没有可用的“每 N 秒 / 同余类”规律。
- **但 7 个历史“首次超时”的小数部分异常集中**：0.030, 0.024, 0.016, 0.016, 0.030, 0.032, 0.024（均值 0.0246，SD 0.0061）。这强烈说明它来自**固定的超时检测相位**（msgbuf dcmd 检测/打印的周期相位），不是硬件触发时刻。反证：本次新的 **link event** 小数部分是 0.793（不在此相位），本次首次超时是 2543.985367（小数 0.985），也与历史首超时不同——因为 #19 多了 linkdown 中断直接触发观察。所以历史那 7 个大数不能拿来直接找“触发时刻的相位”。
- 与 kernel 编译时间/系统启动时间：
  - `INC/dmesg.txt:2`：`#19 SMP PREEMPT Mon Dec 14 21:30:00 GMT 2026`。但构建产物 mtime：`/tmp/g9209-net18.BwbPtwwZ/build/vmlinux` = **13:36:00 UTC**（IMG 13:36:01 UTC），即 kernel 时间戳里的“21:30 GMT”实际对应 CST 21:30（UTC 13:30）；若按字面 GMT 读会得到比事故晚 7 小时的荒谬值——这是 **时区标签伪影**，不能按 GMT 用。
  - 本次：编译 ~21:30–21:36 CST（13:30–13:36 UTC）→ 真实启动 ~21:47:28 CST（校正后；主机 USB 枚举 13:47:30 UTC）→ 故障 22:29:44.793 CST。编译到故障约 59m44.8s（按 21:30 时间戳）/ 53m43.8s（按 vmlinux mtime）；启动到故障 2536.79s。没有“启动后固定时长”“编译后固定时长”或模数关系。
  - 历史 7 次是不同 boot/内核、跨度 30 s–19.2 h，更不可能与某次编译时间构成统一关系。

**结论**：历史/本次 uptime 无周期、无同余类；不要把 0.02 小数位当成线索。

---

## 5. 这一 boot 的其它异常（均不对齐）

- **panfrost GPU js fault**：`dmesg.txt` 共 9519 行 panfrost（`INSTR_TYPE_MISMATCH` / `DATA_INVALID_FAULT`，js=1）。主爆发从 uptime 1234.235 到 2249.097（间隔 ~15.03 s，每簇 55–268 条，共约 67 簇），另有 0.567、940.184 各 4–8 条和 2362.069785 单条（全 boot 70 簇）。最后一条对应 `journal.txt:3829` 22:26:50.061。距 22:29:44.793 有 **174.72 s**，无任何 panfrost 行出现在故障前 ±175 s；不对齐。它更像某个用户态 GPU 任务每 15 s 重复提交坏 job 的循环，不是 Wi-Fi 根因。
- **chatty-daemon 失败循环**：boot 至今 1236 次（其中故障前 648 次），周期中位 3.752 s；一直持续到故障后 23:06，相位不匹配（§3.3）。
- **VoLTE / LTE bring-up 失败循环**：boot 内 91 次，~51.54 s 周期；故障前后都继续；与链路无关。
- **arris 网络探针**：arris-probe 5 min 级超时/输出、arris-ddns 5 min、attach 5 min 级；其中 22:27:53–54 的 1614 次/sample Wi-Fi IRQ 尖峰与 22:27:54.464 探针日志同刻，是正常周期流量（早 110 s）。
- **早期 i2c/touch**：`exynos5-hsi2c ... tx timeout` / `stmfts ... -110` 集中在 1.2 s、36.85–38.41 s，启动后 38 s 后不再出现；与故障无关。
- **wakeup-test.timer**：仅在 22:00:04.989 失败（resources），早 9m40s；不对齐。
- **温度/负载**：`dmesg`/journal 中没有 thermal trip 或温度记录（仅 `thermal_sys: Registered thermal governor` 启动行）；不能给出故障时刻温度。故障后 live 读：`cluster0-thermal` 52–57 °C、`max77843-fuelgauge` 29.4–29.9 °C；`/proc/loadavg` 首次读 1.63/1.22/1.07（uptime 4633.96）、第二次读 1.84/1.61/1.26（uptime 4849.57）。这只是故障后背景态，不能证明故障时负载；如需温度/负载需下一轮把观测加入哨兵（见 §8）。

---

## 6. 手机只读复核（故障态保留）

- 2026-12-14 23:04:41 CST（uptime 4633.96 s，故障后 ~35 min）：
  - `/proc/interrupts`：IRQ47 sum = 84242（CPU0 80 + CPU2 84162）；IRQ58 sum = 84241（CPU0 80 + CPU2 84161），与 `INC/interrupts.txt:21,31` 及触发样本 `samples2.log:3407` 完全一致 ⇒ **IRQ 计数器自故障后冻结**（第二次复核 uptime 4849.57 s 仍不变）。
  - `wlp1s0`：`operstate=up`、`carrier=1`（假连接仍维持）；`rfkill` 无线/蓝牙均 soft/hard unblocked。
  - `systemctl list-timers`：wifi-recover 每 60s、arris-ddns/snowluma-attach 5min、arris-mirror-budget 10min、fwupd-refresh/zram-recompress 等；无任何在 22:29:44 触发的 timer。
  - `/proc/uptime` 4633.96、loadavg 1.63/1.22/1.07、thermals 见 §5。只读，无写操作。
- 该复核确认：故障不是“手机重启/掉电/看门狗动作”，系统仍同一 boot 存活，只是 PCIe/Wi-Fi 子系统与 IRQ 计数器冻结。

---

## 7. 关键证据清单（带出处）

1. **链路先掉**：`INC/dmesg.txt:11344–11346`（2536.793447 link event，special=0x14，link 低 5 位 0x02；0.4 s 后 iATU 全 1：`:11347`）；`INC/samples2.log:3406` 末健康样本在 22:29:44.050，`:3407` 触发样本 22:29:45.212。
2. **无前兆（采样）**：`INC/samples2.log:1804` 之后至 `:3406` 全部字段稳态（约 26 分钟）；`:1009`、`:3249` 的 i47-i58=-1 是 `/proc/interrupts` 读竞争；lnk 高位统计见 §2.3。
3. **实验窗口 vs 新校验**：`INC/samples2.log:889–950` / `:1317–1406`（ex1），journal 主机 SSH 会话 21:48:55.978–21:49:56.270、21:55:52.143–21:59:12.246；`INC/samples2.log:1790–1804`（dormant）与 journal NM audit `22:03:30.342 device-disconnect pid=13437`。
4. **无对齐日志活动**：`INC/dmesg.txt` 2400–2545 s 非噪声行只有 2410.073/2461.438/2512.977 的周期 VoLTE 失败 + 11344–11348；手机 journal 22:29:29.706 之后无非周期用户态日志；chatty 周期 3.752 s 相位 0.458（22:29:43.073 前一条）。
5. **同秒 USB 断开**：`INC/journal.txt:3994–3998`（22:29:45 dwc3/avahi/login 关闭）与主机 `journalctl -k` 14:29:45 UTC `usb 3-1: USB disconnect, device number 14`；22:53:33 重新枚举（手机/主机双端一致）；历史 boot -5/-10 故障时刻无同类行。
6. **uptime 无规律**：E 轴表（12-10～12-13 七个值）+ 本次 2536.793；差分/CV/模数见 §4.1；历史首超时 0.016–0.032 小数相位与本次 link event 0.793 不同。
7. **只读冻结复核**：手机 live `/proc/interrupts` 合计 84242/84241（IRQ47/IRQ58）与 `INC/interrupts.txt:21,31` 一致，至第二次复核（uptime 4849.57 s）未变。

---

## 8. 下一步实验建议（只写方案，本轮未执行）

### 实验 K1（最高优先级）：USB gadget 断开与 PCIe link-down 的共因/因果验证

- **变量**：host 侧 USB 连接保持/操作方式（A：保持原样；B：只让 ttyGS0 串口会话开/关；C：host 对 `usb 3-1` 做 authorize/ reset 切换（需另批写操作）；D：更换 host 端口/线缆）。
- **观测**：每次运行同时记录 host `journalctl -k -f` 的 `usb 3-1|xhci|cdc_ether` 与手机 `journalctl -b -k -f` 的 `dwc3|usb0|login[`；记录 Wi-Fi link event 与 DBI vendor ID；两者时间差（目标精度 ≤1 ms，可用文件时间或串口日志）。
- **对照**：A 组（不碰 USB）作为基线；历史 boot -5/-10 的“无 USB 断开也发生 Wi-Fi 失联”作为反证对照。
- **成功率判据**：若未来 ≥3 次失联中 USB disconnect 与 link event 的 |Δt| 都在 ±2 s 内且总是 link event 先发生 → 支持“同源下游/共因”；若 C 组 host USB reset 能在无 Wi-Fi 负载下于 ±2 s 内复现 link event/DBI 全 1 → 需重排因果（host/供电/共享域）；若 A 组失联时 USB 不总是断开 → USB 断开是本次偶发，不解释为根因。
- **预计耗时**：仅观察 A 组等到复现（historic 间隔 30 s–19 h，中位 ~1 h，建议 ≥24 h 或 10 次启动）；C 组 10 次 × 2 min。
- 附：先检查主机端是否有对 `/dev/ttyGS0`/`usb0` 做 unbind/authorize 的 udev、systemd、脚本或人工操作记录（宿主 shell 历史/审计）；本次 host journal 除 `USB disconnect` 外没有任何用户命令记录。

### 实验 K2：亚秒级前兆抓取（把 1 Hz 盲区补掉）

- **变量**：采样频率/触发环（目标：故障前 10 s、1–10 kHz 的 ELBI/DBI/PHY/PLL/dwc3/PMIC 快照环；当前只有 1 Hz）。
- **实现建议（只写方案）**：
  - 驱动 link-event handler 里读并保存每次 `IRQ_SPECIAL/LEVEL/PULSE`、完整 `lnk`、`dstate/LTSSM_EN`、`ex1/exm`、gates、SYSREG/PMU、TOPC PLL lock，以及 `ktime_get_ns` 时间戳；或增加一个只读 10 kHz 轮询线程，环形缓存最后 10 s，触发时落盘。
  - 加测 `dwc3` 寄存器/中断（本次唯一并发信号）与 USB gadget 状态，和 host xHCI 事件；
  - 加测温度（thermal_zone 多路）、`/proc/loadavg`、CPU 频率/DCVS、PMIC IRQ/充电状态，每次 1 Hz 写入同一日志（现在 journal 完全没有温度）。
  - 记录 `IRQ_LEVEL bit1(MSI pending)` 解码（本次 21:48:13.779 的 `lv=0x1a` 只出现 1 次，早 boot，意义待定，属低先验）。
- **成功判据**：触发时若在 linkdown 前 0–100 ms 看到任何寄存器/PHY/PLL/USB/温度/IRQ 的异常跳变 → 定位前兆；若 ±10 s 内仍全部稳态 → 把“无前兆”提升到亚秒级（强结论），转向“外部瞬态/硬件/固件内部状态机”。
- **预计耗时**：代码 + 一轮重启验证 ≤ 半天；下一次故障复现等待另计。

### 实验 K3：加大样本量的“无负载”长期观测（验证偶发随机性/共性）

- **变量**：启用 K1/K2 后，连续 idle 启动多轮（例如 10–20 个 boot，每轮等到 > 40 min 或 link event；不跑相机/编译/重负载）。
- **对照/判据**：记录 uptime 分布是否仍无周期（样本 CV、无同余）、每次是否伴随 USB 断开、每次触发时 `lnk`/ELBI/DBI 的完整快照；若 ≥5 个新样本仍无任何前兆且 USB 并发率 <100%，则接受“硬件级亚秒瞬态/不可观测”为当前结论，不再猜测周期假设。
- **预计耗时**：多天（按 8 个历史点平均 ~2.4 h/次且 CV 大，需 ≥24 h 累计或 10 次启动）。

### 实验 K4（低优先级，若 K1–K3 仍无果）：把“同秒 USB 断开”作为驱动级问题单独立项

- 查 `pci-exynos7420` 与 `dwc3` 在 FSYS1 的 clock/reset/PMU 共享关系（B 轴已有共享域图）；在 K2 的寄存器环里同时录 USB 域门控/时钟状态，判断是否是共享 SCLK/复位瞬态；同时核对 host 侧 xHCI 端口电源管理（`power/control`、autosuspend）和线缆供电。
- 判据：共享域寄存器/门控在 linkdown 前后是否先变化；host xHCI 是否先发起 disconnect（若 host 侧先动，则属于 host 触发的事件，需要和实验操作记录对账）。

---

## 9. 未决与限制

- **没有找到触发诱因**：在已观测的 1 Hz 寄存器、dmesg、journal、系统定时器、温度（无记录）、GPU/蓝牙/相机活动里，故障前均无与 2536.79 s 对齐的事件或趋势。不能排除亚秒级瞬态（采样间隙 0.74 s 前最后健康样本、下一帧已掉链）。
- 唯一未解释并发是 USB gadget 断开（§3.4），需 K1 判定；它不是历史故障的必要条件。
- ELBI 高位字段读值（`lnk` bit8–23 等）语义未完全解码；本文只能做统计（均匀随机、无趋势），不能赋予物理含义。
- 历史 7 次为“首次 msgbuf 超时”而非 linkdown 事件，与本次 2536.79 不是同一事件类型；本报告已在统计时分开说明。
- 手机故障态保持不变，未做任何写操作/重启。
