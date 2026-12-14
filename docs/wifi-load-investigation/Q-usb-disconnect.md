# Wi-Fi 失联（阶段四）Q 轴：USB gadget 在 link-down 后 0.71 s 断开 —— 什么关系？

- 调查对象：2026-12-14 22:29:44 CST（UTC 14:29:44）`#19` 内核，手机 boot `62f90a47-97b9-4f16-b7ff-34f334e4572e`
- 现场：`/home/duanjb666/g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`（下称 `INC/`，行号 1-based）
- 主机：`cachyos-x8664`，kernel `7.3.8-1-cachyos`，时区 UTC；手机 `192.168.42.2`（`ssh` 只读），时区 CST
- 只读约束：未改源码、未写 `/sys`、未 unbind、未重启/刷机；手机 SSH 只用了 `dmesg/journalctl/cat/ps/systemctl` 等读命令
- 源码依据：`/tmp/g9209-net18.BwbPtwwZ/linux`（#19 树）与 `patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch`
- 时间基准沿用 K 轴：手机 `dmesg` monotonic 是主时钟；`dmesg 0.000 ↔ 真实墙钟 21:47:28.00 CST`；手机 journal 用 `-o short-precise`，主机 journal 用 `-o short-precise`（UTC）

## 0. 结论摘要

| 问题 | 结论 | 关键依据 |
| --- | --- | --- |
| USB 断开与 PCIe link-down 是什么关系？ | **不是 link-down 的软件后果**：从 PCIe 失联到 USB 没有任何内核代码路径。时间上 link-down 在先（22:29:44.793），手机 USB 断开处理在后（+0.711 s，22:29:45.507），主机记录再后（+0.950 s，14:29:45.743Z）。两者**只能保留「外部共因（VBUS/线缆/机械/供电）」的未定假说**；现有证据不能证共因，更不能说 link-down 引起 USB 断开。 | §1, §2, §3, §5 |
| `request ... was not queued to ep1in` 是什么意思？ | 是 **USB 断开处理路径的良性副产物**：UDC disconnect → `composite_disconnect` → `reset_config` → `acm_disable` → `gserial_disconnect` → `gs_console_disconnect` 对一个**已不在队列里**的 ACM 控制台 IN 请求做 `usb_ep_dequeue()`，dwc3 返回 `-EINVAL` 并打印。它不是诱因；别的 boot 的普通 USB 断开（与 Wi-Fi 无关）也出现同一行。 | §3.2 |
| dwc3 USB 与 PCIe 是否同属 CMU_FSYS1？ | **前提不成立。** `15400000.usb` 的时钟在 **CMU_FSYS0 (0x10e90000)**；Wi-Fi 的 `157b0000.pcie` 在 **CMU_FSYS1 (0x156e0000)**，两边没有共享的 gate 寄存器字。USB 的 200 MHz ACLK 父钟 `aclk_fsys0_200` 与 **modem PCIe0 (155c0000) + EHCI (15510000)** 共享；与 Wi-Fi PCIe 只共享被主线删掉、用 fixed-clock 桩替代的 **CMU_TOP1** 上游。 | §4 |
| 我们的 linkdown handler 写 EN_LEVEL/IRQ_* 会不会波及 USB？ | **不会。** `exynos7420_wifi_link_event()` 只读 ELBI/FSYS1，只写 ELBI 0x010 (`IRQ_EN_LEVEL`)；不碰 USB 控制器、FSYS0、PMU、SYSREG。 | §4.4 |
| 历史复核（#17、boot -5/-10） | **故障时刻均无 USB 事件**（K 的说法成立）。但这两 boot **更早**各有 USB 断开（-5：1448 s，-10：2933 s 与 137527 s），与各自故障时刻相差 1.4 h~19 h。历史上只有 12-10 的 `60b640a1` 一次 USB 拆除落在首次超时前 5.5 s（时间窗内、方向相反）。 | §6 |
| 24 min 后重新枚举是什么？ | 主机只看到一次干净的「new high-speed USB device number 15」（无 reset/错误），**不是**主机驱动的 reset；手机侧没有任何 configfs/UDC 重绑日志，`getty@ttyGS0` 是 `-a root` 自动登录（所以重新枚举后 2 s 就出现 `login[25709]`）。最可能是**人工插拔/端口/线缆恢复**，无软件自动重连证据；需向操作者确认 22:53:33 CST 是否手动插回。 | §1, §2 |
| 总评 | USB 断开 = **与 PCIe 失联共享 ±1 s 时间窗的并发事件**，机制独立、因果不定；倾向「外部物理/供电侧瞬时事件」或「巧合」。它不是 Wi-Fi 失联的必要条件（#17/#16 在 USB 正常时照掉）。 | 全文 |

### 0.1 对任务书前提的两处修正

1. **时钟域**：任务书写「dwc3 USB (15400000.usb) 与 PCIe (157b0000.pcie) 同属 CMU_FSYS1」——不对。`exynos7.dtsi` 里 `usbdrd: usb@15400000` 的 `clocks` 全部来自 `&clock_fsys0`（`exynos7.dtsi:1141-1153`）；`clock_fsys0` 基址 `0x10e90000`、`clock_fsys1` 基址 `0x156e0000`（`exynos7.dtsi:491-506`）。sentry 读的 `gac/gpc/gs11..` 是 `0x156e0000 + 0x800/0x900/0xa04/0xa08/0xa0c`（`tools/g9209-wifi-sentry2.py`），即 **FSYS1**，与 USB 无关；它们的「全 ffffffff」在健康样本里也一样（`samples2.log` 第 1 行起），不能作为 USB 时钟域的健康证据。
2. **历史复核的「boot -5/-10」号**：当前手机 journal 的 `-5 = be39aa50`（#17 那次）、`-10 = 0beefccc`（#16 那次），与 K 的指向一致。「没有」应理解为**故障时刻窗口内没有**；这两个 boot 更早都有 USB 断开事件（见 §6）。

---

## 1. 精确时间线（当前事件）

| UTC（主机 journal） | CST（手机 journal/dmesg） | 事件 | 出处 |
| --- | --- | --- | --- |
| 14:29:44.793 | 22:29:44.793170 | 手机 link event：`level=0x0 special=0x14 ... link=0xc4a4a02`，`dmesg [2536.793447]` | 手机 journal short-precise；`INC/dmesg.txt:11344` |
| — | 22:29:44.794564 | `Wi-Fi FSYS1: aclk=0xffffffff pclk=0xffffffff sclk=0xffffffff/...`（`[2536.793504]`） | `INC/dmesg.txt:11345` |
| — | 22:29:44.795619 | `PCIe link down event`（`[2536.793528]`） | `INC/dmesg.txt:11346` |
| — | 22:29:45.213182 | `Config iATU control read all ones, skipping access`（sentry 的 sysfs config 读触发；`[2537.217339]`） | 手机 journal；`INC/dmesg.txt:11347` |
| — | **22:29:45.506748** | **`dwc3 15400000.usb: request ... was not queued to ep1in`**（`[2537.504736]`；与 link event 差 **0.711289 s**） | 手机 journal；`INC/dmesg.txt:11348` |
| — | 22:29:45.514346~.514888 | avahi 撤销 `usb0` 的 192.168.42.2；`login[746]` root 会话 closed | `INC/journal.txt:3995–3998`；手机 journal short-precise |
| **14:29:45.743317** | 22:29:45.743 | **主机 `usb 3-1: USB disconnect, device number 14`**；.743772 `cdc_ether ... unregister`；NM ip-config→unmanaged | `journalctl -k -o short-precise --since "2026-12-14 14:29:38"`；`INC/meta.json` 触发时刻 22:29:45.212 |
| — | 22:53:33 | 手机 `usb0` 恢复：avahi Joining 192.168.42.2、NM `carrier: link connected`、`login[25709]` 自动登录 ttyGS0 | 手机 journal（22:53:33） |
| **14:53:33.199208** | 22:53:33.199 | 主机 `usb 3-1: new high-speed USB device number 15`；.323 `New USB device found` 1209:9210；.400 `cdc_acm ttyACM0`；.403 `cdc_ether usb0`；.423 改名 `enp6s0f4u1i2` | `journalctl -k -o short-precise --since "2026-12-14 14:53:25"` |

- 差值：`2537.504736 − 2536.793447 = 0.711289 s`（dmesg）；`22:29:45.506748 − 22:29:44.793170 = 0.713578 s`（journal）。主机 disconnect 在 link event 之后 **0.949 s**，在手机 dwc3 打印之后 **0.237 s**。
- 缺口：`14:29:45.743 → 14:53:33.199 = 1427.456 s = 23 min 47.5 s`。
- **口径提醒**：手机 `dwc3` 行的时间是 **UDC disconnect 中断被处理**的时间，不是 VBUS/连接物理断开的精确瞬间（dwc3 中断处理有调度延迟），主机端两个时钟也有 ms 级未知偏差。所以 0.71 s 是「软件可见时刻差」，不排除物理断开更早发生。**最先可观测的事件是 link-down。**

---

## 2. 主机侧证据

命令：`sudo dmesg -T`（本机 `dmesg` 对普通用户不可读，用 `sudo journalctl -k`/`sudo dmesg`）。全 boot 检索 `sudo dmesg | grep -icE "usb.*(error|fail|reset)"` → **0** 条；xhci 无 error/over-current/reset。

- 断开（干净）：
  - `14:29:45.743317  kernel: usb 3-1: USB disconnect, device number 14`
  - `14:29:45.743772  kernel: cdc_ether 3-1:1.2 enp6s0f4u1i2: unregister 'cdc_ether' usb-0000:06:00.4-1, CDC Ethernet Device`
  - `14:29:45  NetworkManager: device (enp6s0f4u1i2): state change: ip-config -> unmanaged (reason 'unmanaged-link-not-init', managed-type: 'removed')`；`dhcp4 canceled`
  - 没有 `device descriptor read/64, error -71`、没有 `usb 3-1: reset`、没有 `xhci_hcd ... error`。
- 重新枚举（干净）：
  - `14:53:33.199208 usb 3-1: new high-speed USB device number 15 using xhci_hcd`
  - `14:53:33.323216 usb 3-1: New USB device found, idVendor=1209, idProduct=9210, bcdDevice= 1.00` … `Product: G9209 Linux 6.6 UFS + ACM`，`SerialNumber: G9209UFSUSB`
  - `14:53:33.400218 cdc_acm 3-1:1.0: ttyACM0: USB ACM device`
  - `14:53:33.403199 cdc_ether 3-1:1.2 usb0: register ... MAC 02:11:22:33:44:66`；`.423202 renamed from usb0`
- 主机 journal 在 14:29:38–14:29:50 之间除了上述 USB/NM/avahi 行没有任何用户命令、udev 触发、脚本操作（`modeswitch.service` 的 2 s 重启报错是长期存在的无关噪声）。
- `lsusb -v -d 1209:9210`：interface 1 (CDC ACM Data) 的 `bEndpointAddress 0x81` = **EP 1 IN**，即 `ep1in` = ACM 数据 IN 端点（CDC ECM 的 notify 在 EP 4 IN `0x84`，不是它）。

**判断**：主机看到的是「设备侧消失」型的干净断开（无 reset/无 error），23 min 47 s 后干净地重新枚举；既没有主机 USB 驱动 reset 的痕迹，也没有过流/枚举错误。物理断开（VBUS/线缆/端口）、设备侧自己掉线、或直连口瞬时失联都能产生这一签名，host 日志无法区分。

---

## 3. 手机侧证据

### 3.1 dmesg / journal 序列

- `INC/dmesg.txt:11344–11348`（与 §1 同）：link event → FSYS1 → link down event → iATU all ones → dwc3 not queued。当前 boot 全量 `dmesg | grep -inE "dwc3|udc|gadget|ep1in"` 只有 1 条 `2537.504736`（另有启动期 probe 的 `supply vdd33/vdd10 not found, using dummy regulator`），没有重枚举/重绑日志。
- 手机 journal 22:29:45.514：avahi `Withdrawing address record for 192.168.42.2 on usb0` / `Leaving mDNS` / `Interface usb0.IPv4 no longer relevant` / `login[746]: session closed`。`login[746]` 是 21:47:47 的 `ROOT LOGIN ON ttyGS0`（`/etc/systemd/system/serial-getty@ttyGS0.service.d/autologin.conf`：`ExecStart=-/sbin/agetty -a root -L 115200 ttyGS0 vt100`），tty hangup 是 `gserial_disconnect()` 里 `tty_hangup()` 的自然结果。
- 手机当前状态（故障态保留，只读）：`/sys/class/udc/15400000.usb/state = configured`；`/sys/kernel/config/usb_gadget/g9209/UDC = 15400000.usb`；functions 为 `acm.usb0` + `ecm.usb0`（configs/c.1 下）。手机里没有 systemd unit / udev 规则 / `/etc` 脚本写 UDC（`grep -rls ... /etc /usr/local /lib/systemd` 无命中；`/proc/cmdline` 无 ttyGS0 console，但 `CONFIG_U_SERIAL_CONSOLE=y`，`gserial_alloc_line()` 对 port 0 总会 `gs_console_init()`，`u_serial.c:1434-1443`）。
- 充电/MUIC：`max77843-charger` 自定义驱动只提供 sysfs 单发控制与 probe/apply 日志（`drivers/power/supply/max77843-charger.c` 无运行期 VBUS 中断日志）；本次 journal 22:29:40–50 没有 `max77843|VBUS|MUIC|extcon` 行。**无法从日志判断 VBUS 是否瞬时掉过。**
- 22:25–22:35 无 suspend/resume、无 thermal、无 reboot/watchdog 记录（journal 过滤后只有显示/IOMMU 的正常 pm_resume）。link-down 前后也没有 GPU/UFS/MMC 等其它异常行（`INC/dmesg.txt:11335–11349` 只有 chatty 循环 + 上述 5 行）。

### 3.2 `request ... was not queued to ep1in` 的完整机制（源码）

该消息来自 `dwc3_gadget_ep_dequeue()`：请求不在 `cancelled_list`/`pending_list`/`started_list` 里时 `dev_err(dwc->dev, "request %p was not queued to %s\n")` 并返回 `-EINVAL`（`drivers/usb/dwc3/gadget.c:2168-2232`，打印在 `:2227`）。

本次是谁调用 `usb_ep_dequeue` 的：

1. `dwc3_gadget_disconnect_interrupt()`（`gadget.c:4194-4222`，`:4209`）在 UDC 收到 disconnect 事件后调用 `dwc3_disconnect_gadget()`；
2. `dwc3_disconnect_gadget()`（`gadget.c:4045-4056`）调用 `driver->disconnect(gadget)`，即 composite 的 `composite_disconnect()`（`composite.c:2305`）；
3. `composite_disconnect()` → `__composite_disconnect()`（`composite.c:2288-2303`）→ `reset_config()`（`composite.c:928-943`）对每个 function 调 `f->disable()`；
4. `acm_disable()`（`f_acm.c:470-479`）→ `gserial_disconnect()`（`u_serial.c:1542-1588`）→ `gs_console_disconnect()`（`u_serial.c:1124-1146`）；
5. `gs_console_disconnect()` 里若 `cons->req` 非空就 `usb_ep_dequeue(ep, req)`（`u_serial.c:1144`）；`ep` 是 `port->port_usb->in`（`u_serial.c:1104`），port 0 的 ACM in 端点就是主机看到的 **EP 1 IN (0x81)** = `ep1in`。当该控制台请求此刻不在队列（已传输完成、length=0 等待下次写，或已在别的路径出队），`dwc3_gadget_ep_dequeue()` 就打印这一行。

**结论**：它是 **UDC 断开 → ACM function disable → 控制台请求 dequeue** 链条中的一次无害 EINVAL，出现在「断开处理」里，不是「USB 出故障的原因」。`CONFIG_U_SERIAL_CONSOLE=y` 保证 ttyGS0 的控制台请求总被分配（`u_serial.c:1434-1443`），所以只要断开瞬间该请求正好空闲，就会打印这行（若正在传输则不打印）。

---

## 4. 共享资源：时钟 / 复位 / PMU / SYSREG

### 4.1 时钟控制器划分（源码）

| 设备 | 时钟控制器 | 基址 | DTS/驱动依据 |
| --- | --- | --- | --- |
| dwc3 `15400000.usb` | **CMU_FSYS0** | `0x10e90000` | `exynos7.dtsi:491-506, 1141-1153`：`clocks = <&clock_fsys0 ACLK_USBDRD300>, <&clock_fsys0 SCLK_USBDRD300_SUSPENDCLK>, <&clock_fsys0 ACLK_AXIUS_USBDRD30X_FSYS0X>` |
| Wi-Fi PCIe `157b0000.pcie` | **CMU_FSYS1** | `0x156e0000` | `exynos7420-zeroflte.dts:1525-1580`：`gates` 资源 = `0x156e0000 0xd00`；`clocks = <&fsys1_aclk200>, <&fsys1_phy>, <&fsys1_phy26m>` |
| modem PCIe `155c0000.pcie` | CMU_FSYS0 | `0x10e90000` | `exynos7420-zeroflte.dts:2216-2255`：`gates` = `0x10e90000 0xb00`；`clocks = <&fsys0_aclk200> ...` |
| HSIC EHCI `15510000.usb` | CMU_FSYS0 | `0x10e90000` | `exynos7420-zeroflte.dts:2207-2214` |

USB 用到的 FSYS0 门控位（`drivers/clk/samsung/clk-exynos7.c:1011-1015, 1066-1098`）：

| 寄存器偏移 | 名称 | 位 | 用途 |
| --- | --- | --- | --- |
| `0x0800` ENABLE_ACLK_FSYS00 | bit19 | `ACLK_AXIUS_USBDRD30X_FSYS0X` |
| `0x0804` ENABLE_ACLK_FSYS01 | bit29 / bit31 | `ACLK_USBDRD300` / `ACLK_MMC2` |
| `0x0a04` ENABLE_SCLK_FSYS01 | bit4 / bit8 | `SCLK_USBDRD300_SUSPENDCLK` / `SCLK_USBDRD300_REFCLK` |
| `0x0a08` ENABLE_SCLK_FSYS02 | bit24 / bit28 | `PHYCLK_USBDRD300_UDRD30_PIPE_PCLK_USER` / `..._PHYCLK_USER` |
| `0x0a10` ENABLE_SCLK_FSYS04 | bit28 | `OSCCLK_PHY_CLKOUT_USB30_PHY` |

而 sentry 读的是 **FSYS1** 的 `0x156e0000 + {0x800, 0x900, 0xa04, 0xa08, 0xa0c}`（`clk-exynos7.c:1120-1126`），**与 USB 无任何位交集，甚至不是同一寄存器字**。

### 4.2 当前实际时钟树（手机只读 `clk_summary`，2026-12-14 23:2x CST）

```
aclk_fsys0_200 (200000000)
  ├─ mout_aclk_fsys0_200_user → aclk_usbdrd300        → soc@0:usb@15400000  usbdrd30
  │                            → aclk_axius_usbdrd30x_fsys0x → soc@0:usb@15400000 usbdrd30_axius_clk
  ├─ 15510000.usb         usbhost   (EHCI HSIC)
  └─ 155c0000.pcie        aclk      (modem PCIe0)
sclk_usbdrd300 (200000000) → sclk_usbdrd300_suspendclk → soc@0:usb@15400000
aclk_fsys1_200 (200000000) → 157b0000.pcie aclk
sclk_phy_fsys1 / sclk_phy_fsys1_26m → 157b0000.pcie
```

即：USB 的 200 MHz ACLK 与 **modem PCIe0、EHCI** 共享；与 Wi-Fi PCIe **不共享任何门控**。

### 4.3 唯一的上游共享：CMU_TOP1（被主线删除 / fixed-clock 桩）

- 硬件上 `aclk_fsys0_200` 与 `aclk_fsys1_200` 都由 CMU_TOP1（`0x105e0000`）的 mux 选出：`mout_aclk_fsys0_200` / `mout_aclk_fsys1_200` 用同一个父组 `mout_top1_group1 = {bus0_pll/2, bus1_pll/2, cc_pll/2, mfc_pll/2}`（`clk-exynos7.c:524-541, 560-580`），mux 位在 `MUX_SEL_TOP13` bit28-29 / bit24-25（两个独立 mux，可选同一 PLL）。所以「同一上游 PLL 抖动同时影响 FSYS0 和 FSYS1」在硬件上**理论上存在**。
- 但本板 DTS 把 TOP1 节点整个删掉（`exynos7420-zeroflte.dts:2277 /delete-node/ &clock_top1`），FSYS0/FSYS1 的父钟换成了 fixed-clock 桩 `fsys0_aclk200` / `fsys1_aclk200`（`exynos7420-zeroflte.dts:43-47, 79-84, 660-675`）。**软件既看不到 TOP1 的真实 mux/门控，也控制不了它**；这属于 F 轴已列的「TOP1/TOPc 盲区」，不是新发现。
- TOPC PLL lock 位：故障瞬间和 2550.86 s 快照都是 `topc_lock=0x1f`（5 个 PLL 全锁；`samples2.log` 全量 `lock=1f`），**没有 PLL 失锁证据**。

### 4.4 各种写路径会不会碰到 USB

- **Wi-Fi linkdown handler**（`patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch`）：`exynos7420_wifi_link_event()` 只 `readl()` ELBI（link/dstate/ltssm_en）和 FSYS1 gates，然后 `writel(enable & ~LINKDOWN_ENABLE, elbi+0x010)`。**没有 USB、FSYS0、PMU、SYSREG、GPIO、regulator 的任何写。** 其后的快照代码（0009）也只读 PHY/ELBI/TOPC。
- **PCIe 驱动运行期**：`exynos7420_pcie_gates_set()` 的 ch1 分支只写 **FSYS1** 门控；ch0（modem）分支写 FSYS0 门控（`pci-exynos7420.c:685-...`），但 `gates_set` 只在 probe/err/remove 调用（`:1284, :1329, :1345`），**运行期没有第二次写入**；且 ch0 的 mask（`:121-126`：ACLK0 bit24、ACLK1 bits18/25/26/27、PCLK bit23、SCLK1 bits12/16、SCLK3 bits8/12、SCLK4 bit8）与 USB 门控位（ACLK0 bit19、ACLK1 bit29/31、SCLK1 bits4/8、SCLK2 bits24/28、SCLK4 bit28）**互不重叠**，且是 read-modify-write 的 OR，不会清掉 USB 位。
- **PMU/SYSREG**：Wi-Fi PCIe 的 `0x105c071c` bit0 (`PCIE_PHY_CONTROL`) 和 modem 的 `0x105c0724` 相互独立；SYSREG `0x1005265c` 是 PCIe PHY refclk/CTRL。全树只有 pci-exynos7420 驱动碰这些窗口，且只在 probe/power on/PHY config（G 轴已核，`G-phy-power.md` §98-104）。与 USB 无关。
- **USB 侧**：本板 `&usbdrd` 删了 `phys/phy-names`，`&usbdrd_phy` `status="disabled"`，dwc3 glue 的 `vdd33/vdd10` 在 DTS 里没有 regulator（启动日志 `supply vdd33 not found, using dummy regulator`）。**主线 Linux 根本不管理 USB PHY 的供电/时钟切换**，也无法从软件侧产生本次 disconnect。
- **其它服务/脚本**：`wifi-recover.sh`（`/usr/local/bin`）只在 `wifi_timeout` 后跑（本次 22:29:59 才运行，日志 `FAIL-PCIe: 两次配置 ID 为全 1，暂停自动重连，保留 USB`），只操作 `wlp1s0`/brcmf，不碰 USB；`wifi-guard.sh` 只 ping/重连 NM；sentry2.py 只读 MMIO/sysfs 并在触发后落盘；没有 systemd unit / udev 规则 / 脚本写 UDC 或 unbind USB。

---

## 5. 因果关系判断（候选逐条）

| 候选 | 判断 | 依据 |
| --- | --- | --- |
| A. link-down handler / 我们补丁波及 USB | **证伪** | §4.4：handler 只写 ELBI 0x010；0009 patch 无 USB/FSYS0/PMU/SYSREG 写 |
| B. link-down → USB 断开（结构/机制因果） | **无通路** | 两控制器、两时钟域、两 PHY/供电域；主线不管理 USB PHY；dwc3 打印来自 UDC disconnect 中断路径（§3.2），而 PCIe handler 不触发任何 gadget 动作 |
| C. USB 断开 → PCIe link-down（反方向） | **证伪（至少本次）** | 最早可观测事件是 22:29:44.793 link-down；USB 处理在 +0.711 s。主机侧 disconnect 在 phone dwc3 之后 0.237 s（虽有时钟/处理延迟，物理先后不确定，但所有日志方向一致） |
| D. 同因：外部瞬时事件（VBUS/线缆/机械/供电/PMIC） | **未定（不能排除，也无直接证据）** | host 干净 disconnect + 无 reset/error（§2）；phone UDC disconnect（§3.2）；0.7 s 同窗；历史 `60b640a1` 也有 USB 拆除与首超时同窗（反向 5.5 s，§6）。但没有 VBUS/供电/机械/PMIC 的瞬间记录，无法定性哪个外部事件 |
| E. 巧合（USB 断开独立发生） | **未定（不能排除）** | USB 断开在本机并不罕见：当前 boot 1 次，boot -5 1 次，boot -10 2 次；0.7 s 窗口很窄，但样本极少、USB 事件分布不均，不能只凭频率判定 |
| F. 主机 USB 端口错误 / reset / 过流 | **证伪** | 全 boot host USB error/reset 0 条；只有 clean disconnect + 24 min 后 clean 重枚举（§2） |
| G. 共享 CMU_FSYS1 gate 被误写 / 掉电 | **证伪（前提错误）** | USB 在 CMU_FSYS0；sentry 的 FSYS1 读数与 USB 无关；ch0 驱动对 FSYS0 的写只在 probe 且 mask 不重叠（§4） |
| H. 看门狗 / wifi-recover / 脚本 / udev 动的 | **证伪** | 相关脚本在故障后才跑或只操作 wl；无 UDC/unbind 写路径（§4.4） |
| I. `request was not queued` 是 USB 故障源 | **证伪** | 是 disconnect 处理路径的 EINVAL 副产物；其它 boot 普通断开也打印（§3.2, §6） |
| J. 同因：共享 TOP1 上游 PLL（FSYS0/FSYS1 共源） | **未定但无支持** | TOP1 被删/fixed-clock 桩、软件读不到；TOPc lock 始终 1f；若 PLL 抖动应波及更多域，但无其它域异常日志。仅保留为不可证伪的盲区 |

**总评**：把「USB 断开」当作 link-down 的**结果**没有机制依据；把它当作 **link-down 的共因**只有时间上的弱证据；最稳妥的表述是「两件在同 ~1 s 窗内先后发生、机制上各自独立的事件」。要区分 D 与 E，需要下一次故障时同步抓 USB 侧（VBUS/端口状态/PHY 寄存器）——见 §8。

---

## 6. 历史复核

在当前手机 journal 的全部 boot 中检索 `dwc3 ... not queued` / `login[` / `usb0`（`journalctl -b <idx> -o short-monotonic`）：

| boot / 事件 | USB 事件（monotonic） | 首次 Wi-Fi 超时 | 结论 |
| --- | --- | --- | --- |
| `-5 / be39aa50`（#17，12-13） | `[1448.088076]` dwc3 not queued；`[1448.089395]` login[749] session closed；`[21208.712783]` usb0 重新加入、`[21209.070048]` login[8216] 打开 | `[6544.032065]` | **故障时刻 ± 无 USB 事件**。该 boot 的 USB 断开发生在 1448 s（≈20:36:18 CST），故障 6544 s 时 USB 仍处于「断开未重连」状态（21208 s 才回来）。K 所说「20:36:19 同类消息，远早于故障」复现成立 |
| `-10 / 0beefccc`（#16，12-12 → 12-13） | `[2933.393340]` dwc3 not queued + `[2933.399968]` login[730] closed；`[66667.740468]` usb0 carrier link connected + `[66668.140997]` login[152925] opened；`[137527.212054]` dwc3 not queued | `[69181.024065]` | **故障时刻 ± 无 USB 事件**；故障前 USB 已重连（66667 s），且全程无非期望 reset。K 的说法成立 |
| `-12 / 60b640a1`（12-10 boot，事件 #4，**已滚出手机 journal**） | `[975.472]` dwc3 `remote wakeup not configured`；`[975.490]` dwc3 not queued to ep1in；avahi 撤销 usb0；SSH 会话关闭 | `[981.024057]`（超时检测周期 ~6 s） | **唯一同窗历史样本**：USB 拆除在首超时前 5.5 s（落在 6 s 检测窗的最前端）；方向与本次相反（USB 先、Wi-Fi 检测后）。出处：`docs/WiFi失步诊断-子代理报告-20261211.md:246`、`docs/wifi-load-investigation/E-history-and-experiments.md:64` |

- 小结：可查的 3 个失效 boot 里，2 个故障时刻完全没有 USB 事件；1 个在检测窗前 5.5 s 有 USB 拆除。加上本次 1 个在 link-down 后 0.71 s 的 USB 断开。**USB 断开不是 Wi-Fi 失联的必要条件，也不是它的固定前兆**；它更像是「偶发地出现在同一时间窗内」的独立事件（或同源的外部事件）。
- 附带：手机 `/root/g9209/dmesg-*.log` 是各 boot 的 dmesg 快照，全部不含 `was not queued`（因为它们是启动期转储，不覆盖 runtime 事件），不能用来否定上述结论。

---

## 7. 关键证据清单

1. **主机断开/重枚举（精确到 ms）**：`journalctl -k -o short-precise --since "2026-12-14 14:29:38" --until "2026-12-14 14:29:50"` → `14:29:45.743317 usb 3-1: USB disconnect, device number 14` + `cdc_ether unregister`；`--since "2026-12-14 14:53:25"` → `14:53:33.199208 new high-speed USB device number 15`（1209:9210，无 reset/错误）。全 boot `sudo dmesg | grep -icE "usb.*(error|fail|reset)"` = 0。
2. **手机端时间线**：手机 `journalctl -o short-precise --since "2026-12-14 22:29:40" --until "2026-12-14 22:29:50"`：22:29:44.793170 link event → 22:29:45.213182 iATU all ones → **22:29:45.506748 dwc3 not queued** → 22:29:45.514346 avahi withdraw usb0 → 22:29:45.514888 login[746] closed；`INC/dmesg.txt:11344-11348`；`INC/journal.txt:3990-3998`。
3. **`request not queued` 的代码链条**：`drivers/usb/dwc3/gadget.c:4194-4222`（disconnect irq）→ `:4045-4056`（`driver->disconnect`）→ `drivers/usb/gadget/composite.c:2288-2311, 928-943`（`reset_config` → `f->disable`）→ `drivers/usb/gadget/function/f_acm.c:470-479`（`acm_disable` → `gserial_disconnect`）→ `drivers/usb/gadget/function/u_serial.c:1542-1588, 1124-1146, 1104`（`usb_ep_dequeue` on ACM console IN）→ `drivers/usb/dwc3/gadget.c:2227`（`dev_err`）。
4. **`ep1in` = ACM data IN**：主机 `lsusb -v -d 1209:9210`：interface 1 CDC ACM Data，`bEndpointAddress 0x81 EP 1 IN`；configfs `acm.usb0` + `ecm.usb0`。
5. **时钟域（USB=FSYS0，WiFi PCIe=FSYS1）**：`exynos7.dtsi:491-506, 1141-1153`；`exynos7420-zeroflte.dts:43-47, 79-84, 655-675, 1525-1580, 2207-2255`；`clk-exynos7.c:1011-1015, 1066-1098, 1120-1126`；手机 `clk_summary`：`aclk_fsys0_200` 的子树含 `usb@15400000`（usbdrd30 / usbdrd30_axius_clk，经 `mout_aclk_fsys0_200_user`）、`15510000.usb usbhost`、`155c0000.pcie aclk`；`aclk_fsys1_200` 下是 `157b0000.pcie`。
6. **TOP1 被删 / 桩**：`exynos7420-zeroflte.dts:2277 /delete-node/ &clock_top1`；`clk-exynos7.c:524-541, 560-580` 的 TOP1 mux 定义；`samples2.log` 全量 `lock=1f`。
7. **handler 无 USB 影响**：`patches/peripheral/0009-g9209-wifi19-link-event-snapshot.patch`（`exynos7420_wifi_link_event` 全文：只读 ELBI/FSYS1，只写 ELBI 0x010）。
8. **PCIe ch0 写 FSYS0 只在 probe、mask 不重叠**：`drivers/pci/controller/dwc/pci-exynos7420.c:121-126, 685-755, 1284, 1329, 1345`。
9. **历史复核**：手机 `journalctl -b -5/-10 -o short-monotonic` 行（§6 表）；`docs/WiFi失步诊断-子代理报告-20261211.md:246`；`docs/wifi-load-investigation/E-history-and-experiments.md:64, 135, 167`。
10. **重枚举后的自动登录是 getty 行为**：`/etc/systemd/system/serial-getty@ttyGS0.service.d/autologin.conf`（`agetty -a root ... ttyGS0`）；手机 journal 22:53:33 `login[25709]`；`systemctl list-units` 显示该 getty running。

---

## 8. 下一步建议（本轮只写方案；写操作一律另批）

1. **Q-exp1（最优先、最低成本）验证 `not queued` 是断开的副产物 + 基线**：在**健康 boot**（不碰任何 PCIe/寄存器）请操作者手动拔/插一次 USB 线，同时抓：手机 `dmesg -w`、`journalctl -f -k`、主机 `journalctl -k -f`。预期：手机会出现同一行 `dwc3 ... was not queued to ep1in`（或只有 avahi/login 关闭，取决于控制台请求是否恰在队列）、`login[...] closed`，**但不会出现 `Wi-Fi link event`/`Config iATU all ones`**。成功判据：拔插复现同一 USB 序列且 PCIe link event 计数不增；若拔插不产生 `not queued`，该错误的具体触发条件需进一步缩小（例如仅当 console 请求空闲时打印）。
2. **Q-exp2（下一次故障的捕获）扩展快照到 USB/FSYS0 域**：在下一次内核/哨兵中（只读）增加：
   - `CMU_FSYS0` 门控：`0x10e90000 + 0x800/0x804/0x900/0xa04/0xa08/0xa0c/0xa10`（USB 门控位所在字）；
   - USB PHY `0x15500000` 的只读寄存器（型号对应 PMA/UTMI 状态；至少读现状做基线）；
   - dwc3 `0x15400000` 的 `DCTL`/`DSTS`/`DCTL` 等状态（只读）；
   - `/sys/class/udc/15400000.usb/state`、`/sys/kernel/config/usb_gadget/g9209/UDC`；
   - `max77843` MUIC/CHG 的 VBUS/CHG_TYPE 寄存器（I2C 读，需确认无副作用）；与 link event 同一时间戳（`ktime_get_ns` 与采集时刻同源）。
   - 判据：若 USB 断开与 link-down 共现时 FSYS0 门控/USB PHY 状态也异常跳变 → 支持共享时钟/PHY/供电（D 或 J）；若 FSYS0 正常、外部 VBUS 状态无变化 → 偏向独立/巧合（E）或 VBUS 瞬时无法观测。
3. **Q-exp3（主机/VBUS 侧排除）**：给主机该口禁用 USB autosuspend 并换一根线/一个主机端口复测（不改手机）；若条件允许，串联 USB 电流/电压表记录 VBUS 波动，或用 host `usbmon`/xhci trace 记录端口状态。目的：把「主机端口电源管理/线缆」这一类外部原因分离出来。判据：换线/换口后下一次 Wi-Fi 失联时 USB 不再断开 → 外部物理因果较强；仍共现 → 回到手机/SoC 侧。
4. **Q-exp4（共因的供电线）**：max77843 驱动目前运行期不记录 VBUS 状态；在哨兵里以 1–5 Hz 轮询充电 IC 的 MUIC STATUS/VBUS 位（只读 I2C），或启用其 IRQ 日志（另批）。若故障瞬间 VBUS/CHG_TYPE 发生变化或出现瞬间 VIOLATION，则「外接线缆/供电」成为共同因候选；若全程 VBUS=valid 不变，外部 VBUS 假说降级。
5. **Q-exp5（操作记录核对）**：向操作者确认 2026-12-14 22:53:31–33 CST（UTC 14:53:33）是否**手动拔插了 USB 线**或动过端口/主机；主机只记录到新枚举、手机无任何 configfs/UDC 重绑日志，故这次恢复大概率是物理动作。如果确认是手动插回，说明该窗口内 USB 线确实被物理动过，22:29:45 的断开也应优先按物理侧（线/口/VBUS）排查。
6. **Q-exp6（长样本判共现率）**：在后续 5–10 次失联中统计「USB 断开与本机 link-down 的 |Δt| ≤ 2 s」的比例。若 ≥3 次共现且总是 link event 在前 → 倾向于把 USB 断开当作共享上游/外部瞬态的第二个探针，重点复查 TOP1/PMIC；若 <1/3 → 判为偶发并发，不再投入。

---

## 9. 未决与限制

- 主机/手机时钟没有共同参考，ms 级先后只能按各自 journal 时间比；且手机 `dwc3` 行是 **disconnect 中断处理时间**，物理 VBUS 断开时刻可能更早几十~几百 ms。
- 无法读 CMU_TOP1（节点被删除、fixed-clock 桩），无法区分「TOP1 上游共源」与「无关巧合」。
- 手机侧的 USB 域（FSYS0 门控、USB PHY、dwc3 寄存器）在本 boot 只有当前可读状态，`INC/` 现场包里没有故障瞬间的 USB 域读数（sentry2 只读 ELBI/FSYS1/PHY/TOPC/PMU/SYSREG）；历史上 12-10 的 USB 拆除只有报告文字证据（boot 已不在手机 journal 保留窗内）。
- 没有 VBUS/充电 IC/PMIC 的瞬时记录，故「外部供电/线缆/机械」只能列为候选，不能定性。
