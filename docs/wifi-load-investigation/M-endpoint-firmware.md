# M · 端侧嫌疑：BCM4358 / firmware / brcmfmac 会不会主动掉链

- 任务：task-13（M 轴）；代理：endpoint-firmware；日期：2026-12-14
- 约束：**只读**。未重启、未刷机、未写 `/sys`、未 unbind、未写 `/dev/mem`。手机保持故障态；实时证据全部来自只读 SSH（`dmesg`、sysfs、`/sys/module/brcmfmac/parameters`、`journalctl -k -b`、`sha256sum`）。
- 代码基线：
  - mainline（预 #19 树）：`src/g9209-inst/drivers/net/wireless/broadcom/brcm80211/brcmfmac/`
    下称 **mainline**，行号按该树文件。
    `#19` 树 `/tmp/g9209-net18.BwbPtwwZ/linux/drivers/net/wireless/broadcom/brcm80211/brcmfmac/` 用
    `diff -rq` 对比本树，**只有 `cfg80211.c` 与 `msgbuf.c` 不同**（都是 #19 的超时→断开/通知改动）；
    `pcie.c`、`core.c`、`chip.c`、`feature.c`、`debug.h` 等与预 #19 树逐字节一致，**行号通用**。
  - #19 构建配置：`/tmp/g9209-net18.BwbPtwwZ/build/.config`
    `CONFIG_BRCMFMAC=y`、`# CONFIG_BRCMDBG is not set`、`# CONFIG_CFG80211_DEBUGFS is not set`
    （**CONFIG_BRCMDBG=n 的直接后果：`brcmf_dbg()` 是 `no_printk`，`debug` 模块参数在本内核无效**，见 §1.6）。
  - 原厂参考：`基带-modem/evidence/ref-TeamNexus-pci-exynos.c`（2072 行，下称 **vendor**）。
  - 现场：`g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/dmesg.txt`（截到 ≈2540 s）、
    当前手机 `dmesg`（只读 SSH，抓取时 uptime ≈6000 s，同一 boot `62f90a47-…`）、
    历史 boot 由 `journalctl -k -b` 读出。

---

## 0. 结论先行

**一句话：端侧（BCM4358 芯片 / 固件 / brcmfmac）"主动把 link 拉掉"没有获得任何支持证据；mainline brcmfmac 驱动这条路径基本可排除（强）；固件通过标准故障通道上报或触发复位也没有发生（强）；唯一不能排除的是"固件/芯片内部自主异常（主机侧完全不可见）"，需要用下一轮带仪器化的启动验证。**

| # | 假设 | 判定 | 关键依据 |
|---|---|---|---|
| H-M1 | **mainline brcmfmac 驱动在 2536.79 执行了 firmware-crash reset / 重新加载固件，从而把链路搞掉** | **反驳（强）** | 该路径必然先打 `bphy_err("Firmware has halted or crashed")`（`core.c:1463` 无条件 wiphy_err，仅受 net_ratelimit 节流），且复位后 `brcmf_c_preinit_dcmds` 会再打一条 `brcmf_info("Firmware: …")`（`common.c:375`，pr_info 无条件）。现场 incident dmesg 里 brcmf 只有启动期的 6 行；全程 `Firmware:` 只出现 **1 次**；当前 uptime≈6000 s 仍为 1 次；`Firmware has halted / PSM's watchdog / Dongle setup failed / FW failed to initialize / Allocating ring buffers failed` 全部 0 条。驱动复位链**从未运行**。 |
| H-M2 | **brcmfmac 驱动代码里存在平时就能触发 endpoint 链路掉线/复位的调用** | **反驳（强）** | `pcie.c` 全文件对 `pci_*` 的调用里**没有** `pci_reset_function()/pci_reset_bus()/pci_try_reset_*/pci_set_power_state()`，也没有任何写 PERST / 写 LTSSM / 触发 FLR 的代码（全文 grep 为空）；唯一的 "reset" 是 Broadcom chip 内部的 `brcmf_pcie_reset_device()`（`pcie.c:656-712`），写的是 ChipCommon `watchdog=4` + endpoint 配置 0xBC 的 ASPM 位 + 重放 PCIE2 配置寄存器，**不是 PCIe 链路复位**，且只在 probe / 固件崩溃复位 / remove 时调用（`pcie.c:1567, 2618, 1887`）。 |
| H-M3 | **固件通过标准故障通道（D2H mailbox FWHALT、PSM watchdog 事件、启动失败）上报过崩溃/请求复位** | **反驳（强）** | D2H FWHALT → `brcmf_fw_crashed()`（`pcie.c:828-831` → `core.c:1448-1466`）必有上面的 bphy_err；PSM watchdog 事件 → `bphy_err("PSM's watchdog has fired!")`（`core.c:978-992`）。现场与当前 dmesg 均无。且首个 brcmf 报错是 2543.985 的 `Timeout on response for query command`——比 linkdown（2536.793）晚 7.2 s，由 2 s 超时反推该 GET_ASSOCLIST 命令是 2542.03 才发出的（晚于 linkdown 5.2 s），说明 **linkdown 当刻 brcmfmac 根本没有待完成的命令/固件事务**。 |
| H-M4 | **固件/芯片内部自主异常**（无 FWHALT 的内部 watchdog/复位、DS 深睡或 PHY/PCIe 核心被固件侧关掉）主动让链路进入 Polling.Active | **未定（不可证实也不可排除）** | 支持面很弱：固件字符串里确有 `wl%d: PSM microcode watchdog fired at %d (seconds)`（固件自身有看门狗概念），feature 串含 `dpm/lpc/pwropt`；主机侧唯一外部线索是 2536.793 前 0.79 s 还在收 endpoint 的 MSI（2536.003770），之后归零。反驳面：没有任何主机可见的固件告警、没有二次固件加载、没有 DS 路径被执行的条件（系统未 suspend）；且本内核 `CONFIG_BRCMDBG=n`，**固件 console 和所有 brcmf_dbg 级 mailbox 日志根本就没有编进去**，所以现有现场日志对"固件内部发生了什么"是盲的。需要 §6 的仪器化验证。 |
| H-M5 | **原厂把 linkdown 当"常态事件"处理** | **部分成立，但不证明端侧发起** | 原厂确实为 ch1 linkdown 写了完整恢复链（见 §3）：IRQ special bit2 → 打印 `!!!PCIE LINK DOWN!!!` → workqueue → `dhd_host_recover_link()` → `hang_reason=HANG_REASON_PCIE_LINK_DOWN_RC_DETECT` → `dhd_bus_set_linkdown(TRUE)` → `dhd_os_send_hang_message()`。这是**故障恢复**通道（hang 消息），不是正常 down/up 流程；其存在说明"该平台 ch1 linkdown 是会发生的已知故障"，但**不能推出"firmware 主动发起"**。 |
| H-M6 | **mainline 少了原厂 ch1 的某项初始化/配置，导致端侧更容易掉链** | **反驳（弱）** | 逐条对照（§4）：mainline 缺的是 **L1SS/L1.2 ASPM** 与 **CPU idle (LPA/LPC) notifier（tpoweron + 额外 wake IRQ）** 这两类**省电**集成；mainline 反而把 L1SS 明确隐藏（`l1ss_support=false`，`pcie-designware.c:1219-1240`）、时钟一直持有（`pci-exynos7420.c:795-809`）。方向是"mainline 更少做链路电源状态切换"，**没有找到 mainline 漏掉任何会主动把 endpoint 拉 reset 的配置**。 |
| H-M7 | **固件版本 7.112.53.12 本身有已知会引发 link-down 的 bug** | **未定 / 无公开命中** | 运行文件 = 原厂 3.10 厂包 `bcmdhd_sta.bin` 前 591,434 字节逐字节相同 + 尾部 6 个 0（sha256 `727d…a2`，591,440 B）；版本串、CRC、FWID 与 dmesg 一致。查了 kernel git、lore、Broadcom DHD 树，没有找到针对该 A3 固件 "主动 link down" 的公开 erratum/commit。同 SoC+同芯片的 zenlte mainline 6.6 参考移植在文档中记录为 WiFi 稳定（`docs/WiFi移植-20261019.md:15`）——弱旁证（固件/NVRAM 可能不同）。 |

**给 lead 的三条要点**

1. **驱动层可排除**：brcmfmac 没有运行任何 reset / firmware reload；它也没有把链路切掉的代码路径。如果要继续怀疑端侧，只能是"固件自主行为"。
2. **标准固件故障通道无痕迹**：FWHALT、PSM watchdog、Dongle setup failed、二次 `Firmware:` 加载都没有；历史 6 个持久化 boot 也同样没有。
3. **可观测性缺口**：`CONFIG_BRCMDBG=n` 让固件 console（`BRCMF_FWCON_ON()`）与 PCIE/MSGBUF 调试输出全部编译掉；`debug` 参数写了也没用。要判定 M-H4，必须在 #20 打开 `CONFIG_BRCMDBG`（或加无条件日志/kprobe）后才能下结论。

---

## 1. brcmfmac 的 PCIe 复位 / 崩溃 / 断电路径逐条核对

### 1.1 唯一的固件崩溃处理链（只由 endpoint 主动上报触发）

```
pcie.c:828-831   brcmf_pcie_handle_mb_data(): dtoh_mb_data & BRCMF_D2H_DEV_FWHALT(0x10000000)
                   → brcmf_fw_crashed(&devinfo->pdev->dev)
core.c:1448-1466 brcmf_fw_crashed(): bphy_err("Firmware has halted or crashed")
                   → brcmf_dev_coredump(dev)  (TCM 回读 → dev_coredumpv)
                   → brcmf_bus_schedule_reset(bus_if)       (core.c:1173-1183，schedule_work)
core.c:1201-1207 brcmf_core_bus_reset(): brcmf_bus_reset(bus_if)
bus.h:277-282     brcmf_bus_reset(): bus->ops->reset(dev)
pcie.c:1594       .reset = brcmf_pcie_reset
pcie.c:1550-1582 brcmf_pcie_reset():
                    disable intr → console read(error=true) → brcmf_detach
                    → release_irq / release_scratchbuffers / release_ringbuffers
                    → brcmf_pcie_reset_device()   (pcie.c:656-712)
                    → brcmf_pcie_prepare_fw_request + brcmf_fw_get_firmwares(..., brcmf_pcie_setup)
```

要点：

- 这是**被动响应**：必须先收到 endpoint 的 D2H mailbox `FW_HALT` 位（`pcie.c:262`）。
- 它不是"复位 PCIe 链路"：`brcmf_pcie_reset_device()`（`pcie.c:656-712`）做的事情是：
  1. 在 endpoint 配置空间偏移 `0xBC` 读 `lsc`，清 bit0-1（`BRCMF_PCIE_LINK_STATUS_CTRL_ASPM_ENAB=3`），写回（`:679-685`）；
  2. `brcmf_pcie_select_core(BCMA_CORE_CHIPCOMMON)`，`WRITECC32(devinfo, watchdog, 4)`，`msleep(100)`（`:687-690`）；
  3. 把 `lsc` 原样写回（`:692-695`）；
  4. 对 PCIE2 core `rev <= 13`，把 `cfg_offset[]` 这 11 个 PCIE2 核心配置寄存器经 `CONFIGADDR/CONFIGDATA` 逐个读一遍再写回（`:697-711`），因为 watchdog reset 会把 chip 内部 PCIE2 core 寄存器清掉。
  它**不写** PERST GPIO（那是主机驱动的事，只在 probe/remove：`pci-exynos7420.c:611, 894`）、**不写** LTSSM、**不触发** FLR。
- 这条链的每一步都需要 endpoint 的配置空间/BAR 仍然可达（`brcmf_pcie_select_core()` 用 `pci_write_config_dword(pdev, 0x80, …)` 切 BAR0 窗口，`:630-652`；读 PCIE2 寄存器走 BAR0）。所以如果 linkdown 已经把 DBI/config 打坏，这条恢复链自己也会失败——**方向只能是"固件先崩→主机再复位 chip"，不能反过来用"驱动复位"解释 linkdown**。
- 上游对这条链的正式语义就是 "reset PCIe bus on a firmware crash"（commit `4684997d9eea`，2019，Rafał Miłecki）：**in-place 重载固件**，不做链路级 reset；上游代码里也是直接复用同一个 pdev、同一对 BAR 映射。

### 1.2 下载态（`enter/exit_download_state`）对 BCM4358 是 no-op

- `brcmf_pcie_enter_download_state()`（`pcie.c:729-743`）：只有 `BRCM_CC_43602_CHIP_ID` 才去操作 ARMCR4 的 BANKIDX/BANKPDA；**4358 直接 `return 0`**。
- `brcmf_pcie_exit_download_state()`（`pcie.c:746-759`）：同样只有 43602 才 `brcmf_chip_resetcore(INTERNAL_MEM)`；随后统一 `brcmf_chip_set_active(devinfo->ci, resetintr)` 让 ARM 跑起来。这个函数只在 `brcmf_pcie_download_fw_nvram()`（`pcie.c:1693-1789`，从 `brcmf_pcie_setup` 调用，即 probe 或 reset 的固件下载时）执行。
- `brcmf_chip_resetcore()`（`chip.c:1271-1290`）是 chip 内部 ARM/backplane core 复位，**不是** PCIe link reset；调用点（`chip.c:608, 666, 1090` 及 43602 的 download 流程）都属于 chip attach / firmware download / probe，不在接口 up 后的运行期路径。

### 1.3 probe / setup / remove / 系统 PM

- `brcmf_pcie_setup()`（`pcie.c:2139-2235`）只作为 `brcmf_fw_get_firmwares(..., brcmf_pcie_setup)` 的回调，在 probe（`:2557`）或 `brcmf_pcie_reset()`（`:1575`）时运行；运行时会打印新一次 `Firmware: …`。现场没有。
- `brcmf_pcie_remove()`（`pcie.c:2582-2630`）：只在解绑/remove 时调用 `brcmf_pcie_reset_device()`（`:2618`），会先 `brcmf_pcie_intr_disable` + `synchronize_irq` + `brcmf_detach`。本次没有 unbind/remove 证据；且 remove 后 `Firmware:` 会因下次 probe 再出现，也没有。
- PM：`brcmf_pciedrvr_pm`（`pcie.c:2712-2717`）只有 `.suspend/.resume/.freeze/.restore` = 系统 suspend/resume 路径（`brcmf_pcie_pm_enter_D3`/`pm_leave_D3`，`:2636-2709`），**没有 runtime PM**。本次 incident dmesg/journal 里没有任何系统 suspend 记录（`grep -c suspend journal.txt = 0`；dmesg 里只有各驱动 `sysmmu_resume` 之类的 probe 期消息）。因此 D3/主机向端点发 D3_INFORM 的路径没有执行。
- "host awake"：mainline brcmfmac 里**没有**这种状态机/函数。与 host 唤醒有关的只有：
  - `brcmf_pcie_hostready()`（`pcie.c:921-926`）：若 `SHARED_HOSTRDY_DB1` 置位，向 `h2d_mailbox_1` 写 1；只在 `brcmf_pcie_preinit()`（`:1459-1470`，bus 启动）和 `pm_leave_D3` 热恢复时调用；只是 host→dongle 的 doorbell，不影响链路。
  - D2H mailbox `BRCMF_D2H_DEV_DS_ENTER_REQ` 处理（`pcie.c:816-820`）：固件发"深睡请求"，驱动回 `BRCMF_H2D_HOST_DS_ACK`。该路径**只有 `brcmf_dbg(PCIE)` 打印**（本内核被编译掉），现场无观测。`BRCMF_D2H_DEV_DS_EXIT_NOTE` 同样只 debug 打印（`:821-822`）。
  - 主机侧 `wlan_host_wake` pin：DTS 只有 pinctrl (`exynos7420-zeroflte.dts:1517-1522, 1551-1552`)，mainline 驱动**没有 request wake IRQ**；NVRAM 里 `host_wake_opt=0`（`firmware/brcm/brcmfmac4358-pcie.txt:156`）。所以固件的 OOB wake 路径本来也没启用。
- D2H `FWHALT` 处理时写的 `brcmf_dbg` 行（`:829`）看不到，但其下游的 `bphy_err`（`core.c:1463`）是无条件可见的；缺失 → 未收到 FWHALT。

### 1.4 quirks：没有 `brcmf_pcie_quirk`，4358 无任何芯片 quirk

- `brcmfmac/pcie.c` 全文没有 `quirk` 字样（`grep quirk pcie.c` 为空）；本驱动没有 `brcmf_pcie_quirk()`/`brcmf_pciedev_info.quirk` 这类东西。
- 唯一的 "chip quirks" 在 `feature.c:358-369`：`BRCM_CC_43236_CHIP_ID → BRCMF_FEAT_QUIRK_AUTO_AUTH`、`BRCM_CC_4329_CHIP_ID → BRCMF_FEAT_QUIRK_NEED_MPC`，其余 `default: /* no quirks */`。**BCM4358 没有 quirk**。
- 4358 的静态数据只有：
  - 固件表 `BRCMF_FW_ENTRY(BRCM_CC_4358_CHIP_ID, 0xFFFFFFFF, 4358)`（`pcie.c:98`），文件名 `brcmfmac4358-pcie`（`:59`）；
  - PCI id 表 `BRCMF_PCIE_DEVICE(BRCM_PCIE_4358_DEVICE_ID, WCC)`（`pcie.c:2748`，`0x43e9`，DMI/uevent 实测 `14E4:43E9`）；
  - `chip.c` 中 4358 的芯片族信息（`chip.c:724-726` 等）。
  → **不存在"4358 专属的 PCIe 复位/省电 quirk 把链路切掉"这种代码**。

### 1.5 运行期驱动对 PCIe 的全部写入（清单）

全 `pcie.c` 的 `pci_*` 调用（grep 全量）：

| 调用 | 位置 | 说明 |
|---|---|---|
| `pci_write/read_config_dword(BAR0_WINDOW=0x80)` | `:640-648`（select_core）、`:1850`（buscore_prep_addr） | 只切 BAR0 窗口 |
| 配置偏移 `0xBC`（LINK_STATUS_CTRL）读/写 | `:681-695` | 只在 `brcmf_pcie_reset_device()`（probe/reset/remove）里临时关、恢复 ASPM 使能位 |
| `pci_write_config_dword(0x98 = SBMBX, 1)` | `:789, 794` | mailbox 中断门铃（发 H2D MB 用） |
| `pci_enable_msi()` / `pci_disable_msi()` | `:977, 981, 1002` | 中断注册/释放（probe/remove） |
| `pci_enable_device()` / `pci_set_master()` | `:1795, 1801` | 只在 probe（`brcmf_pcie_get_resource`） |
| `pci_disable_device()` | `:1840` | 只在 `brcmf_pcie_release_resource()`（remove / probe 失败） |
| `pci_pme_capable(D3hot)` | `:2522` | probe 时读 WOWL 能力 |
| `pci_register/unregister_driver` | `:2791, 2798` | 模块初始化/退出 |

**没有** `pci_reset_function`、`pci_reset_bus`、`pci_try_reset_*`、`pci_set_power_state`、`pci_save/restore_state`、写 PERST、写 LTSSM、FLR、secondary bus reset。
运行期（接口 up 之后）驱动写 endpoint 的只有 BAR0 的 mailbox/ring doorbell、MSI 相关寄存器，以及 `dtoh_mb_data` 清零和 `h2d_mb_data_addr` 写入（TCM，BAR1）——全部是消息通路，不触及链路控制。

### 1.6 可观测性说明（非常重要）

- `CONFIG_BRCMDBG is not set`（`/tmp/g9209-net18.BwbPtwwZ/build/.config`），而 `drivers/net/wireless/broadcom/brcm80211/Makefile` 只有
  `subdir-ccflags-$(CONFIG_BRCMDBG) += -DDEBUG`，`CONFIG_BRCM_TRACING` 也未设。
  → `debug.h:85-95` 的 `#else` 分支生效：`brcmf_dbg(level, …)` 被编译成 `no_printk`，`BRCMF_FWCON_ON()` 恒为 0。
  → **`/sys/module/brcmfmac/parameters/debug=0` 在本内核里写了也不会让 PCIE/FWCON/MSGBUF 日志出现**（参数存在，但 `brcmf_dbg` 已被编译掉）。
  → 因此本次现场**没有** firmware console（`brcmf_pcie_bus_console_read` 只在 `BRCMF_FWCON_ON()` 或 error=true 时读）、没有 `D2H_MB_DATA: FW HALT`/`DEEP SLEEP REQ` 行、没有 `PCIE protocol` 调试行，**不能**用"没看到这些 debug 行"证明固件没发生内部事件；能用的只有无条件路径：
  - `bphy_err()`（`debug.h:54-60`：`CONFIG_BRCMDBG || CONFIG_BRCM_TRACING || net_ratelimit()` 时 `wiphy_err`）；
  - `brcmf_info()`（`debug.h:91-94`：非 DEBUG 分支就是 `pr_info`，所以 `common.c:375` 的 `Firmware: %s %s` 每次都打）。

---

## 2. 现场日志与固件身份

### 2.1 incident boot 的 brcmf 日志（全量）

`dmesg.txt` 中匹配 `brcmf|brcm` 的只有 6 行，全在启动期：

| 行号 | 时间 (s) | 内容 |
|---|---|---|
| 310 | 0.584169 | `brcmfmac 0000:01:00.0: enabling device (0000 -> 0002)` |
| 311 | 0.693994 | `brcmf_fw_alloc_request: using brcm/brcmfmac4358-pcie for chip BCM4358/3` |
| 317 | 0.863270 | `brcmf_c_process_clm_blob: no clm_blob available (err=-2)…` |
| 318 | 0.863334 | `brcmf_c_process_txcap_blob: no txcap_blob available (err=-2)` |
| 319 | 0.863908 | `brcmf_c_preinit_dcmds: Firmware: BCM4358/3 wl0: Mar 27 2018 14:50:52 version 7.112.53.12 (A3 Station/P2P feature) FWID 01-b80c68af` |
| 580 | 4.480552 | `brcmfmac 0000:01:00.0 wlp1s0: renamed from wlan0` |

- 16 s → 2536.79 s 之间**没有任何** brcmf 消息（正常，因为 debug 编译掉，且无错误）。
- 2536.793 之后 incident dmesg 只有：
  `2536.793447 Wi-Fi link event … link=0xc4a4a02 (LTSSM 0x02 Polling.Active) → 2536.793528 PCIe link down event → 2537.217339 Config iATU … all ones → 2537.504736 dwc3 request … not queued → 2538.852506 chatty …`（`dmesg.txt:11344-11349`）。
- 与 brcmf 相关的第一条失败消息在手机当前 dmesg 里是 2543.985367（`brcmf_msgbuf_query_dcmd: Timeout on response for query command`）。
  由 `msgbuf.c:28` 的 `MSGBUF_IOCTL_RESP_TIMEOUT = msecs_to_jiffies(2000)` 和该行 `now_ns=2544028120386` 反推：该命令等待开始于约 **2542.03 s**，比 linkdown 晚 **5.24 s**；命令号 159 = `BRCMF_C_GET_ASSOCLIST`（`fwil.h:69`，调用点 `cfg80211.c:3316`）→ 是 **linkdown 之后**由上层（站点查询）新发出的命令，不是 linkdown 时在途的命令。
  超时打印里的 `last_irq=0x100/0x0/0x14`、`msi_ns=2536003770244`、`irq_ns=2536836106953` 表明最后一次 endpoint MSI 在 2536.003770（linkdown 前 0.79 s），最后一次 ELBI IRQ 在 2536.836（linkdown 后 0.043 s）；之后 IRQ47/58 冻结在 84242/84241。
- 当前手机（uptime≈6000 s，同 boot）统计（只读 SSH）：

| 字符串 | 次数 |
|---|---|
| `Firmware:` | **1** |
| `Firmware has halted` | 0 |
| `PSM's watchdog` | 0 |
| `Dongle setup failed` | 0 |
| `FW failed to initialize` | 0 |
| `Allocating ring buffers failed` | 0 |
| `Failed to request IRQ` | 0 |
| `Wi-Fi link event` | 1 |
| `PCIe link down event` | 1 |
| `Wi-Fi timeout` | 35 |

- 接口状态：`wlp1s0` 仍存在（`/sys/class/net/wlp1s0/operstate=up`, `carrier=1`），驱动仍绑定（`/sys/bus/pci/drivers/brcmfmac/0000:01:00.0`），`/sys/module/brcmfmac/parameters/debug=0`，`/sys/kernel/debug/ieee80211/phy0/` 为空（无 brcmf debugfs 节点）。
- 历史 boot（`journalctl -k -b -1,-2,-3,-4,-5,-10`）：每个 boot 的 `brcmf_c_preinit_dcmds: Firmware:` 都是 **1** 次；`Firmware has halted|PSM's watchdog|Dongle setup failed` 都是 0 次。唯一看到的是 `brcmf_bss_connect_done: connect failed`（boot -3/-4/-5/-10，属正常关联失败重试，非固件崩溃）。
  → 这个"固件崩溃→主机复位"路径在任何有日志的 boot 里都没有留下过痕迹。

### 2.2 固件身份 = 原厂 A3 固件（仅尾部多 6 个零字节）

- 手机 `/lib/firmware/brcm/brcmfmac4358-pcie.bin` 与内核树
  `.../brcmfmac/firmware/brcm/brcmfmac4358-pcie.bin` 相同：
  **591,440 B，sha256 `727d4956314436b153942dfd591d5c8fd5b887e3a3372c533f141f70b9b702a2`**。
- 厂包 `bcmdhd_sta.bin`（`/home/duanjb666/deepseek/.stock-g9209/stockcfg/bcmdhd_sta.bin`，591,434 B，sha256 `886d08c0…a8f8`，与 `patchzip/system/vendor/firmware/brcm/brcmfmac4358-pcie.bin`、`zipwork/patch/fw/brcmfmac4358-pcie.bin` 一致）与运行文件用 `cmp -l` 比较：**前 591,434 字节完全一致，运行文件只多了尾部 6 个 0x00 字节**（`cmp` 报 EOF at 591434，无差异字节）。
- 固件内嵌串（两文件相同）：
  `4358a3-roml/pcie-ag-p2p-pno-aoe-pktfilter-keepalive-sr-mchan-pktctx-hostpp-lpc-pwropt-txbf-wl11u-mfp-wnm-betdls-amsdutx5g-okc-ccx-ve-clm_ss_mimo-txpwr-rcc-fmc-wepso-noccxaka-sarctrl-btcdyn-xorcsum-dpm-shif-idsup-ndoe-fpl2g-hthrot-apf Version: 7.112.53.12 (A3 Station/P2P feature) CRC: 4ecae58a Date: Tue 2018-03-27 14:51:54 KST Ucode Ver: 963.323 FWID: 01-b80c68af`
  与 dmesg 的 `Mar 27 2018 14:50:52 version 7.112.53.12 (A3 Station/P2P feature) FWID 01-b80c68af` 对得上。
- 备用的 linux-firmware 版本（`/lib/firmware/brcm/brcmfmac4358-pcie.bin.zst` 解压）：634,361 B，sha256 `f04d8fdc…337c`，是另一份 build，本次未加载。
- 固件二进制里存在字符串 `wl%d: PSM microcode watchdog fired at %d (seconds)`（firmware 侧具备看门狗/自恢复打印的代码面）；但驱动侧对应的 `BRCMF_E_PSM_WATCHDOG` 事件处理只做 `bphy_err("PSM's watchdog has fired!") + brcmf_dev_coredump()`（`core.c:978-992`，注册在 `core.c:1399-1400`），**不触发任何 link 级动作**。
- NVRAM（`firmware/brcm/brcmfmac4358-pcie.txt`）：`host_wake_opt=0`（`:156`）、`xtalfreq=37400`（`:31`）；没有任何 PCIe/ASPM/低功耗配置项。
- 公开资料检索：未找到这个 firmware 版本（7.112.53.12 / FWID 01-b80c68af）"主动引发 PCIe link down"的已知 issue/erratum/commit。

### 2.3 时间线小结（M 视角）

```
0.58–4.48 s   brcmfmac probe / fw 下载 / 固件版本打印 / wlp1s0 注册   (dmesg 310-319,580)
…
2536.003770   最后一次 endpoint MSI（linkdown 前 0.79 s）
2536.793447   RC link event：special bit2 + LTSSM 0x02 Polling.Active   (dmesg 11344)
2536.793528   "PCIe link down event"
2536.836      最后一次 ELBI irq（linkdown 后 43 ms）
2537.217      Config iATU 读全 1                                         (dmesg 11347)
2542.03       brcmfmac 在 linkdown 之后发出第一条 GET_ASSOCLIST（推算）
2543.985      brcmf_msgbuf_query_dcmd Timeout（+7.19 s）                  (live dmesg)
```

`brcmfmac` 在 linkdown 时**没有在途命令**，也没有任何崩溃/复位/重载日志；下一条超时命令是 linkdown 后 5.2 s 才由主机的周期查询发起。

---

## 3. 原厂：`dhd_host_recover_link()` 到底做什么

原厂 3.10 PCIe 驱动（TeamNexus 参考，`ref-TeamNexus-pci-exynos.c`）：

- 中断路径 `exynos_pcie_clear_irq_pulse()`（`:698-723`）：
  - `:710` 读 `PCIE_IRQ_SPECIAL`；`:711` 条件 `soc_is_exynos7420() && state == STATE_LINK_UP && (val & (1<<2))`；
  - `:712` 打印 `!!!PCIE LINK DOWN!!!`；
  - `:713-714` ch0 → `state = STATE_LINK_DOWN_TRY`；`:715-716` ch1 → `exynos_pcie_register_dump(1)`；
  - `:717` `queue_work(exynos_pcie->pcie_wq, &exynos_pcie->work.work)`；
  - `:720` 清 `PCIE_IRQ_SPECIAL`。
- 工作项 `exynos_pcie_work()`（`:441-501`）：
  - `:472-473` `d0uninit_cnt++`；打印 `link down and recovery cnt: %d`（只是计数/日志）；
  - `:478-488` ch0：`exynos_pcie_notify_callback(…LINK_DOWN)` + ESOC `set_ap2mdm_errfatal()`（modem 侧）；
  - `:490-497` ch1：`#ifdef CONFIG_PCI_EXYNOS_TEST` 下 `poweroff/poweron`；然后 **`/* wifi off and on */ dhd_host_recover_link();`**。

`dhd_host_recover_link()` 的实现不在 `pci-exynos.c` 里（只有 `extern` 声明 `:441`）；它由 Broadcom DHD 提供（Android/Exynos 版 DHD 源码同款）：

```c
#if defined(CONFIG_ARCH_EXYNOS) && defined(BCMPCIE)
extern dhd_pub_t *link_recovery;
void dhd_host_recover_link(void)
{
    DHD_ERROR(("****** %s ******\n", __FUNCTION__));
    link_recovery->hang_reason = HANG_REASON_PCIE_LINK_DOWN_RC_DETECT;
    dhd_bus_set_linkdown(link_recovery, TRUE);
    dhd_os_send_hang_message(link_recovery);
}
EXPORT_SYMBOL(dhd_host_recover_link);
#endif
```

（出处：Broadcom DHD `dhd_linux.c`，如 https://github.com/tbalden/google-modules-bcm4389/blob/cleanslate-s/dhd_linux.c#L17283-L17293 ；同款代码亦见
https://android.xilinx.googlesource.com/kernel/amlogic-tv-modules/dhd-driver/+/refs/heads/android-tv-deadpool-4.9-android12/bcmdhd.101.10.240.x/dhd_linux.c 、
https://android.googleid.googlesource.com/kernel/exynos-modules/drivers/+/refs/tags/android-wear-15.0.0_r0.11/net/wireless/bcmdhd/dhd_linux.c 。）

`dhd_os_send_hang_message()` 走 DHD 的 hang 上报/恢复机制（`hang_report` 开着才发送；对应 `HANG_REASON_PCIE_LINK_DOWN_RC_DETECT` / `…_EP_DETECT` 两个原因），把"PCIe 链路掉了"作为 **hang** 通知上层/Android 框架做 WiFi off/on 恢复。

**这说明了什么 / 不能说明什么**

- 说明：原厂把 **ch1 的 PCIe linkdown 当作一种已知会发生的故障**，并且做了专门恢复入口（否则不会把 `dhd_host_recover_link` `EXPORT_SYMBOL` 给 PCIe 驱动调用）。`dhd_host_recover_link` 里显式设置 `HANG_REASON_PCIE_LINK_DOWN_RC_DETECT`，说明在三星/Broadcom 的术语里这是"RC 侧检测到 PCIe link down"的 hang。
- 不能说明"端侧主动发起"：这是 **linkdown 之后**的恢复反应（由 host PCIe 驱动的 linkdown 中断触发），恢复动作是"让 WiFi 驱动走 hang 恢复（wifi off/on）"，并不复位 PCIe 链路的物理层；也没有周期性触发或正常关机流程会调它。
- 也不能说明原厂"预期会频繁掉"：`d0uninit_cnt` 只是计数。原厂在 `exynos_pcie_establish_link()` 之后才开 `IRQ_LINKDOWN_ENABLE`（`:400-402, 689-691`），说明 linkdown 只在 link up 后作为异常被监听。
- 另外，原厂在 linkdown 路径里 ch1 **没有**直接调用 `exynos_pcie_reset()`（只有 `CONFIG_PCI_EXYNOS_TEST` 打开时才 poweroff/poweron，`:491-493）；`exynos_pcie_reset()` 只在建链超时（`:679`）或 `poweron` 且 `probe_ok` 的重新上电路径（`:1400`）里用。恢复 intf 的 off/on 最终是把控制器重新初始化（L 轴已详述）。

---

## 4. 原厂 vs mainline：ch1（WiFi）初始化配置差异

| 项目 | 原厂 3.10（ref） | mainline（pci-exynos7420.c / DWC） | 判断 |
|---|---|---|---|
| PERST、WL_EN GPIO、pinctrl | 有（`store_pcie`/`poweron`，ref: 200-220, 1320-1340；`gpio_set_value(perst)` 等） | 有：`perst-gpios`、`wl-en-gpios`（DTS `:1548-1549`）；probe `:834-845` 拉 WL_EN、host_init `:610-616` 放 PERST；remove `:894-898` 拉回 | 等价 |
| 组合 PHY 初始化（CMN/TRSV 表、PCS/PMA 复位、SYSREG refclk） | 有（`exynos_pcie_phy_config`） | 有（`phy_cmn_cfg[26]`、`phy_trsv_cfg[41]`、`pcie_phy_config()` `:485-546`） | 等价 |
| `APP_REQ_EXIT_L1_MODE=1`、`CORE_RESETN_DISABLE=1`、QCH force on | 有（ref:641-646） | 有（`:619-623`） | 等价 |
| `PCIE_L1_BUG_FIX_ENABLE=1` | 有（ref:303, 654） | 有（`:649`） | 等价 |
| **L1.2 / L1SS ASPM** | 原厂 link up 后调用 `dw_pcie_config_l1ss(pp)`（ref:413, 1654），并注册 argos 吞吐量 notifier **动态开/关 L1SS**（ref:76-81, 167-178） | **不做**：DWC 新代码 `dw_pcie_hide_unsupported_l1ss()`（`pcie-designware.c:1219-1240`）在 `l1ss_support=false` 时把 L1SS 能力位**清掉**；`exynos7420_dw_pcie_ops` 没有设 `l1ss_support` | mainline 更"保守"，**少**了 L1.2 切换，不是多做了危险动作 |
| **CPU idle（LPA/LPC）notifier** | ch1 注册 `exynos_pm_register_notifier(&lpa_nb)`（ref:1349-1365）；`LPC_PREPARE` 时 `dw_pcie_set_tpoweron(pp,1)`、延时 40 µs、检查 ELBI 0xEC、按需使能外部 wake IRQ（ref:1680-1715）；`LPA_EXIT` 时 `exynos_pcie_resumed_phydown()` | **无**：主机驱动没有 `dev_pm_ops`、没有 CPU idle notifier、没有 runtime PM；时钟 `devm_clk_bulk_get_optional_enable` 一直持有（`:795-809`） | mainline 少了原厂的低功耗握手；方向是链路更不容易被切换；**不构成掉链原因证据** |
| `host_wake` EINT | ch1 LPC 路径里用 `eint_irq`（ref:1691-1704） | 未 request wake IRQ（只有 DTS pinctrl `:1517-1522, 1551-1552`；NVRAM `host_wake_opt=0`） | 少 OOB 唤醒支持，非掉链路径 |
| DBI 侧带访问方式 | 5433 用 `exynos_pcie_sideband_dbi_r/w_mode()`（SLV_ARMISC/AWMISC）；7420 走 `exynos_pcie_rd_own_conf()` 等 | 7420 用 ELBI `APP_REQ_EXIT_L1`/`EXIT_L1_MODE` 握手（`:218-256`）+ ELBI 派发 MSI（`:569-588`） | 平台差异；mainline #19 功能已实测可用（J/L 轴） |
| linkdown 后恢复 | `dhd_host_recover_link()` + 控制器复位链（off/on 时） | 无（#19 只打印 + 清中断） | 恢复能力差异，L 轴已覆盖 |
| root port L1SS/L1 配置读数（现场） | — | incident `pcie.txt`（抓取时）：`link/l1_aspm: 0`、`link/clkpm: 0`；当前故障态该 sysfs 文件已不可读 | incident 抓取值显示 root port 未使能 ASPM L1；端侧无法以此触发 L1 |

**结论**：原厂 ch1 相比 mainline 多出来的是省电和 OOB 唤醒集成（L1SS、CPU idle notifier、host_wake EINT），mainline 缺这些**并不产生**"端侧发起 linkdown"的路径；同时 mainline 与掉链直接相关的 init 项（PERST/WL_EN/PHY/L1 bug fix/APP_REQ_EXIT_L1/CORE_RESETN/QCH）都在。

---

## 5. "端侧触发 link-drop" 的全部候选机制与核查

| 候选机制 | 代码/路径是否存在 | 现场证据 | 判定 |
|---|---|---|---|
| 固件 FWHALT → 驱动 bus reset → chip watchdog 复位 → 重下固件 | 存在：`pcie.c:828-831 → core.c:1448-1466 → core.c:1201-1207 → pcie.c:1550-1582 → pcie.c:656-712` | 无 `Firmware has halted`；`Firmware:` 仅 1 次；无 `Dongle setup failed` | **未执行**；不能作为本次原因。且它本身不切 PCIe 链路 |
| 固件 PSM watchdog（event 41） | 存在：`core.c:978-992` + `core.c:1399-1400` | 无 `PSM's watchdog has fired!` | **未发生**；其处理也不 reset |
| 固件下载态 enter/exit 复位 core | `pcie.c:729-759` | 只在 probe/reset 链中；4358 是 no-op | 不在运行期路径 |
| ChipCommon watchdog 复位（`WRITECC32(watchdog,4)`） | `pcie.c:687-690`（reset_device） | 仅 probe / fw crash / remove 时；无上述事件 | **未执行** |
| 主机向 endpoint 写 D3hot / 调 `pci_set_power_state` | 无（pcie.c 无此调用；系统 PM `pcie.c:2636-2717` 仅 suspend/resume） | 无系统 suspend 记录；手机运行中 | 未发生 |
| 固件 D2H 深睡请求（DS_ENTER_REQ）→ 主机 ACK | `pcie.c:816-820` | 只有 `brcmf_dbg` 打印（编译掉）；无观测；系统未 suspend；host_wake_opt=0 | **未定**（需 E1/E2 仪器化） |
| ASPM / L1 / L1.2 链路电源状态 | mainline 不做 L1SS；root port `l1_aspm=0 clkpm=0`；endpoint 配置 0xBC 的 ASPM 位只在 reset_device 临时关再恢复 | 现场无 endpoint 链路电源事件记录 | 不像是端侧主动；若为 L1 exit 失败属 N 轴 PHY/电气 |
| 固件/芯片内部自主复位（无 FWHALT，PCIe 核心随之复位 → LTSSM Polling） | 无主机代码路径；固件串含 PSM watchdog 字样，固件功能含 dpm/pwropt | 无 FWHALT/PSM 事件；linkdown 前 0.79 s 还在收 endpoint MSI；linkdown 后 MSI 断，固件没有机会发出告警；无二次 fw 加载 | **未定、现有证据无法证实/排除** |
| BME 清除 | `pci_disable_device()` 只在 `brcmf_pcie_release_resource()`（`:1840`：remove / probe 失败） | 无 remove/失败 | 不在运行期 |
| FLR / F0 reset / 写 PERST / 写 LTSSM | brcmfmac 里**没有**这些调用（grep 空） | PERST 由 host 驱动仅在 probe/remove 写（`pci-exynos7420.c:611, 894`） | 无 |
| driver 写 BAR0 邮箱/门铃 / MSI 寄存器把链路搞掉 | 运行期写 `h2d_mailbox_0/1`、`mailboxint`、`sbmbx(0x98)`（`pcie.c:789, 794, 925, 1005-1067`） | 都在健康态长期使用的常规消息路径；故障前后无异常 | 无证据 |
| "host awake" 状态机 | brcmfmac 中不存在（只有 hostready doorbell `pcie.c:921-926`） | — | 不适用 |
| endpoint 侧触发的标准 `function reset` | PCIe 规范中 FLR 只能由 host 软件发起；brcmfmac 未调用 | — | 不适用 |

**端侧候选里，唯一有理论资格、且没被现有日志否定的，是"固件/芯片内部自主重置或深睡电源状态切换导致 PCIe 链路重训"（H-M4）。** 它没有留下任何主机可见告警——不是因为"没有异常"，而是因为本内核 `CONFIG_BRCMDBG=n` 把所有 `brcmf_dbg`（含 FW console、mailbox 值）都编译掉了；只能靠下一轮仪器化启动区分。

---

## 6. 下一步实验（判据导向）

> 约束提醒：以下实验都**超出本轮只读**范围（需写 debugfs/改 .config/重新构建/下次 boot），只写方案，待 lead 另批。所有实验都应在**保留当前故障现场**的前提下另行进行（下一次 boot 前先确认现场证据已归档）。

### E1（首选，高判别力）：在 #20 内核打开 brcmf 可观测性，复现一次

- 改动（二选一/都做）：
  1. 构建 `CONFIG_BRCMDBG=y`（`drivers/net/wireless/broadcom/brcm80211/Makefile` 会加 `-DDEBUG`），启动参数或运行时 `echo 0x1c0000 > /sys/module/brcmfmac/parameters/debug`（`BRCMF_PCIE_VAL 0x80000 | BRCMF_FWCON_VAL 0x100000 | BRCMF_MSGBUF_VAL 0x40000`；要更多可加 `EVENT 0x400`/`INTR 0x100` ⇒ `0x1c0500`）。注意：`debug` 参数是 0600，只在 `#ifdef DEBUG`/`CONFIG_BRCM_TRACING` 路径下有输出；**只在 #20 上有效**。
  2. 或不改全局 debug，在 `brcmf_pcie_handle_mb_data()`（`pcie.c:800-832`）开头加一条无条件 `pr_info("dtoh_mb=%08x\n", dtoh_mb_data)`，并打 `BRCMF_D2H_DEV_DS_ENTER_REQ/EXIT/FWHALT` 分支；在 `brcmf_fw_crashed()` / `brcmf_pcie_reset()` 入口加 `pr_info` 时间戳。
- 同时采集：把 fw console 每次读取（`brcmf_pcie_bus_console_read(..., false)`，受 `BRCMF_FWCON_ON()` 控制）通过 fwcon 定时器（`pcie.c:2309-2348`，每 `console_interval`）输出；有 fw console 文本时与 linkdown 时间对齐。
- 期望判据：
  - linkdown 前有 `dtoh_mb_data & BRCMF_D2H_DEV_FWHALT(0x10000000)` 或 `brcmf_psm_watchdog_notify()` 或 firmware console 文本（如 `wl%d: PSM microcode watchdog fired`）→ **支持端侧固件自主/主动**；
  - linkdown 前 1 s 内 `dtoh_mb_data == 0`、无任何 mailbox/console 事件，随后 linkdown 发生 → **进一步排除端侧标准通道**（H-M4 大幅降级，转 N/P 轴）；
  - linkdown 前出现 `D2H_MB_DATA: DEEP SLEEP REQ` 且主机 ACK → 锁定固件 DS 路径，下一步把 `host_wake_opt`/wowl/runtime PM 关掉做 A/B。
- 预计成本：一次内核构建 + 一次 boot 内复现（历史从 boot 到故障约 30 min–19 h；等下一次自然复现或加可控负载，只读观测本身无副作用）。

### E2（无需重编译，下一个健康 boot，kprobe/ftrace 最小扰动）

- 在 tracing 目录（`/sys/kernel/tracing`）挂 kprobe：
  - `brcmf_pcie_handle_mb_data`（entry，带 `devinfo` 指针偏移读出 `shared.dtoh_mb_data_addr` 与 TCM 值比较难；可只记调用次数/时间，配合 `brcmf_pcie_isr_thread` 入口时间）；
  - `brcmf_fw_crashed`、`brcmf_pcie_reset`、`brcmf_psm_watchdog_notify`（entry + 时间戳，kretprobe 记返回值）；
  - `brcmf_pcie_bus_console_read`（entry 时 `error` 参数；看 error=1 何时被调用）。
- 判据：linkdown 之前若发生 `brcmf_pcie_handle_mb_data` 调用或 `brcmf_fw_crashed`/`brcmf_psm_watchdog_notify`，即有端侧事件；若这些符号在 linkdown 前 10 s 内无调用（仅常规 msgbuf rx 除外），则支持"主机侧无端侧事件"。
- 另在健康 boot 下做一次 **端点 config 快照**（读 `/sys/bus/pci/devices/0000:01:00.0/config` 前 256 B，只在 boot 后一次，不做 1 Hz 轮询以免 O 轴那种扰动）：记录 `0xBC` 值与 PCIe 能力（LNKCTL/L1SS）中 ASPM enable 位，确认端点侧是否本来就有 ASPM 使能（与 RC `l1_aspm=0/clkpm=0` 对照）。

### E3（故障态只读探针，需 lead 批准，风险：可能触发 SError）

- 目的：拿固件 crash 前最后的 console/ring 内容。端点 BAR 窗口在 PCI 资源里是 `0x1c300000-0x1c307fff`（BAR0，regs）与 `0x1c400000-0x1c7fffff`（BAR2/TCM）——见当前手机 `cat /sys/bus/pci/devices/0000:01:00.0/resource`。若主机 iATU/outbound 路径还活着，`/dev/mem` 以 `O_RDONLY` 读 `0x1c400000` 处可尝试读到 TCM 头（firmware console 指针/RAM 内容）；如底层已死会返回 SError/全 1。
- 建议只在有 pstore/串口兜底、且 lead 同意的前提下做一次 8 字节读；**本轮未执行任何 `/dev/mem` 读取**（避免把故障现场打坏/触发总线异常）。这是 P 轴故障态读实验的候选，不是 M 轴已做证据。

### E4（固件 A/B，需刷机/写固件分区，另批）

- 恢复后把固件换成 linux-firmware 构建（`f04d8fdc…`，634,361 B，经 `alternative_fw_path` 参数指向临时目录或重新 `CONFIG_EXTRA_FIRMWARE`），跑同等条件观察是否仍出现 link-down。
- 判据：换固件后不复现 → 支持"该 A3 固件版本相关"；仍复现 → 对固件 bug 假设不支持（但 A/B 有版本/配置混杂，只算弱证据）。需要同时保持 NVRAM 不变（当前 `SEMCO B85B`，与固件匹配）。

### E5（对照，成本高）：原厂 DHD 路径观测

- 若能以原厂 3.10 内核/DHD 启动同板，在 ch1 linkdown 时原厂会打 `!!!PCIE LINK DOWN!!!` 与 `link down and recovery cnt: N`，并能看到 DHD hang 日志/`dhd_host_recover_link`。若原厂也周期性出现 linkdown 并自行恢复，说明这是平台级既有现象（并给"端侧 vs 主机"问题提供对照事件率）；若原厂长期无 linkdown，则更指向 mainline 的控制器/环境差异（N/P 轴）。

---

## 7. 回滚与现场保护

- 本轮未改任何源码、未改手机状态；仅只读查询与文档写入。
- 若后续做 E1/E2：保留 `git diff` 备份；实验完成后 `git checkout` 还原 `CONFIG_BRCMDBG`（或仅在调试内核上使用）；恢复手机原启动参数；`debug` 参数回到 0；tracefs 上的 kprobe 用 `echo > kprobe_events` 清除并关闭 tracing。
- 现故障态（boot `62f90a47-…`，其日志/样本在主机 `g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`）在任何下一次重启前已由阶段三与分析文档保存；本报告未消耗该现场。

---

## 8. 证据清单（≥3，含出处）

| # | 证据 | 出处（文件:行号 / 查询） | 指向 |
|---|---|---|---|
| M-E1 | 现场 brcmf 只有启动期 6 行；2536.79 linkdown；第一个 brcmf 报错是 2543.985 的 `Timeout on response for query command`（cmd=159） | `incident2-20261214-222947-DBI_ALL_ONES/dmesg.txt:310-319, 580, 11344-11349`；当前手机 `dmesg`（只读 SSH）；`fwil.h:69`；`msgbuf.c:28, 508-511` | 驱动在 linkdown 当刻无 pending 命令、无崩溃日志；支持反驳 H-M1/H-M3 |
| M-E2 | FWHALT→reset 链存在但**只被动**，且其 reset 是 chip 内部 watchdog+配置重放，不是链路复位；主机所有 `pci_*` 调用无 FLR/PERST/LTSSM/PM 状态切换 | `pcie.c:656-712, 800-832, 1550-1582, 1880-1901, 2636-2717, 1795-1840, 921-926`；`core.c:1173-1226, 1448-1466` | 反驳 H-M2；说明 M-H1 路径必须先有 FWHALT |
| M-E3 | 固件崩溃/PSM watchdog/二次固件加载全无：当前（uptime≈6000 s）`Firmware:`=1、`Firmware has halted`=0、`PSM's watchdog`=0、`Dongle setup failed`=0；历史 boot -1/-2/-3/-4/-5/-10 各 `Firmware:`=1、崩溃串 0 | 只读 SSH `dmesg` 计数；`journalctl -k -b -N`（N=1..5,10）；`common.c:375`（`Firmware:` 为 pr_info 无条件）；`core.c:1463`（`Firmware has halted or crashed` 为 bphy_err） | 强反驳 H-M1/H-M3 |
| M-E4 | brcmfmac 无 quirk：pcie.c 无 `quirk`；feature.c 仅 43236/4329 两个 quirk，4358 default no quirks；4358 只作为普通 PCI id/fw entry | `grep quirk` 结果；`feature.c:358-369`；`pcie.c:59, 98, 2748`；`chip.c:724-737` | 反驳 H-M2/“quirks 项导致掉链” |
| M-E5 | 固件 = 原厂 A3 7.112.53.12：运行文件 591,440 B sha256 `727d…` = 厂包 `bcmdhd_sta.bin`（591,434 B, `886d…`）前 591,434 字节相同 + 尾部 6 个 0；FWID 01-b80c68af、CRC 4ecae58a 一致；固件含 `wl%d: PSM microcode watchdog fired at %d (seconds)` | `sha256sum`（手机 + `/home/duanjb666/g9209-mainline-port/firmware/brcm/brcmfmac4358-pcie.bin` + `.stock-g9209/stockcfg/bcmdhd_sta.bin`）；`cmp -l`；`strings`；`dmesg.txt:319` | H-M7 未定/无公共命中；固件有自身看门狗代码面 |
| M-E6 | 原厂 ch1 linkdown 恢复：IRQ special bit2 → `!!!PCIE LINK DOWN!!!` → work → `dhd_host_recover_link()`；DHD 实现为设置 `HANG_REASON_PCIE_LINK_DOWN_RC_DETECT` + `dhd_bus_set_linkdown(TRUE)` + `dhd_os_send_hang_message()` | `ref-TeamNexus-pci-exynos.c:441-501(472-473, 490-497), 698-723, 400-402, 689-691`；DHD `dhd_linux.c`（tbalden/google-modules-bcm4389 / android.xilinx.googlesource.com 链接见 §3） | 原厂把 linkdown 当"可发生但需恢复的故障"，不是正常流程（H-M5） |
| M-E7 | 原厂 vs mainline ch1：mainline 缺 L1SS/L1.2（`l1ss_support=false`→DWC `dw_pcie_hide_unsupported_l1ss`）与 CPU idle LPA/LPC notifier；共有的 PERST/WL_EN/PHY/L1_BUG_FIX/APP_REQ_EXIT_L1_MODE/CORE_RESETN/QCH 都在 | `pci-exynos7420.c:597-666, 795-845, 890-900`；`pcie-designware.c:1219-1240`；`pci-exynos7420.c:218-256, 485-546, 618-623, 649`；vendor `:303, 413, 641-646, 654, 1349-1365, 1654, 1680-1715` | H-M6 反驳（缺的是省电集成，不是 init 漏项） |
| M-E8 | 可观测性缺口：`CONFIG_BRCMDBG` 未设、`CONFIG_BRCM_TRACING` 未设、`CONFIG_CFG80211_DEBUGFS` 未设；`brcmf_dbg`→`no_printk`、`BRCMF_FWCON_ON()`=0；`debug` 参数文件 0600 存在=0 但本内核无效 | `/tmp/g9209-net18.BwbPtwwZ/build/.config`；`drivers/net/wireless/broadcom/brcm80211/Makefile`；`debug.h:12-31, 85-95`；`common.c:41-42`；手机 `cat /sys/module/brcmfmac/parameters/debug`（=0） | 说明 M-E3 的"无日志"对固件内部事件不可观测（H-M4 未定） |
| M-E9 | 运行期主机/端点侧状态：linkdown 前最后一次 endpoint MSI 2536.003770（早 0.79 s）；linkdown 后 IRQ47/58 冻结 84242/84241；首个超时 cmd=159 的等待起点 ≈2542.03（晚 5.24 s）；当前 wlp1s0 up、driver 绑定、debug=0；incident `l1_aspm=0 clkpm=0` | live dmesg `Wi-Fi timeout … now_ns=2544028120386 … msi_ns=2536003770244 irq_ns=2536836106953`；`samples2.log:3406-3407`；手机 `/sys/class/net/wlp1s0/{operstate,carrier}`、`/sys/bus/pci/drivers/brcmfmac/`；`pcie.txt`；`core.c:1305-1308`、`pcie.c:2636-2717`（无 runtime PM） | 支持 H-M2/M3；H-M4 未定 |
| M-E10 | 历史 boot 无系统 suspend、无固件崩溃；boot -3/-4/-5/-10 只有 `brcmf_bss_connect_done: connect failed`（关联失败重试）；boot 0 及历史 boot 的 `PM: suspend entry` / `Suspended for` / `Freezing user space` 计数均为 0（历史里的 suspend 命中全是 `sysmmu_suspend` 设备 PM 行） | `journalctl -k -b N`（N=0,-1,-2,-3,-4,-5,-10）；`journal.txt` | 系统 PM/固件崩溃路径未运行 |

### 复核用的只读命令（本人实际执行）

```bash
# 现场 dmesg 统计（手机只读 SSH，IP 192.168.42.2）
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@192.168.42.2 \
  'dmesg | grep -c -E "Firmware:"; dmesg | grep -c -E "Firmware has halted"; \
   dmesg | grep -c -E "PSM.s watchdog"; dmesg | grep -c -E "Dongle setup failed"; \
   cat /sys/module/brcmfmac/parameters/debug; cat /sys/class/net/wlp1s0/carrier'

# 固件与厂包对比（主机）
sha256sum /home/duanjb666/g9209-mainline-port/firmware/brcm/brcmfmac4358-pcie.bin \
          /home/duanjb666/deepseek/.stock-g9209/stockcfg/bcmdhd_sta.bin
cmp -l /home/duanjb666/deepseek/.stock-g9209/stockcfg/bcmdhd_sta.bin \
       /home/duanjb666/g9209-mainline-port/firmware/brcm/brcmfmac4358-pcie.bin | head

# 驱动源码定位
grep -n "pci_reset_function\|pci_reset_bus\|pci_set_power_state\|pci_disable_device" \
  src/g9209-inst/drivers/net/wireless/broadcom/brcm80211/brcmfmac/pcie.c
grep -n "quirk" src/g9209-inst/drivers/net/wireless/broadcom/brcm80211/brcmfmac/feature.c
```

---

## 9. 明确区分：证实 / 证伪 / 未定

- **已证实**：linkdown 发生在 2536.793447（LTSSM 0x02）；此前后主机 brcmfmac 无错误/崩溃/复位/重载日志；驱动 no-FLR/no-PERST/no-LTSSM/no-PM 调用的代码事实；固件版本=原厂 A3 7.112.53.12（+6 零字节）；原厂 ch1 linkdown 走 `dhd_host_recover_link()` hang 恢复；mainline 缺的 ch1 配置是 L1SS 与 CPU idle 集成；本内核 brcmf debug 被编译掉。
- **已证伪**：H-M1（mainline brcmfmac 在本次执行了 reset）；H-M2（驱动代码有平时切链路的调用）；H-M3（固件通过 FWHALT/PSM watchdog/初始化失败上报或触发复位）；H-M6 的强形式（mainline 漏了与掉链直接相关的 ch1 init）。
- **未定**：H-M4（固件内部自主 watchdog/DS/PHY 状态切换，主机不可见）；H-M7（固件版本特异性 bug，无公开记录且未做 A/B）；端侧是否曾是任何历史 boot 的触发源（历史日志只有 6 个 boot 且同样无崩溃记录）。
