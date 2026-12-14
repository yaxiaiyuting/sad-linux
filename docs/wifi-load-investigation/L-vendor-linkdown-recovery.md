# L · 原厂 linkdown 处理 / 恢复路径对照 + 新恢复方案

- 日期：2026-12-14（阶段三）
- 约束：**只读调查**，未改源码、未刷机、未改手机；本文件只写方案与建议。
- 代码基线：
  - 原厂：`基带-modem/evidence/ref-TeamNexus-pci-exynos.c`（TeamNexus 3.10 参考驱动，2072 行）。
    常量语义核对自同一仓库的 `drivers/pci/host/pci-exynos.h`（只读抓取，下列行号按该文件；源：
    `https://raw.githubusercontent.com/TeamNexus/android_kernel_samsung_exynos7420/nx-8.1-new-3.10.108/drivers/pci/host/pci-exynos.h`）。
  - mainline #19 树：`/tmp/g9209-net18.BwbPtwwZ/linux/`（含 0002 + 0008 + 0009）。
    主文件：`drivers/pci/controller/dwc/pci-exynos7420.c`（1418 行，下称 **mainline**）。
    同树相关：`drivers/net/wireless/broadcom/brcm80211/brcmfmac/{msgbuf,cfg80211,pcie,core}.c`、
    `drivers/pci/controller/dwc/pcie-designware-host.c`、`pcie-designware.c`。
  - 行号均为上述文件当前行号；`mainline` 与 `src/g9209-inst/` 的旧树（不含 0009）行号略有差异。
- 现场数据：2026-12-14 22:29:44 CST，#19 内核（`7.4.0-rc5-dirty-camera #19`）。
  主机目录 `g9209-wifi-incidents/incident2-20261214-222947-DBI_ALL_ONES/`；2550 s 以后的日志
  为手机 `dmesg` 只读 SSH 抓取（主机 `dmesg.txt` 只截到 ≈2538 s）。

---

## 0. 结论先行

| # | 问题 | 结论 |
|---|---|---|
| 1 | 原厂有没有 `exynos_pcie_handle_linkdown`？ | **没有这个函数**。linkdown 的 IRQ 入口是 `exynos_pcie_clear_irq_pulse()`（`ref-TeamNexus-pci-exynos.c:698-723`）：清状态、ch1 打印寄存器快照、`queue_work(pcie_wq, &work)`。实际的 work 是 `exynos_pcie_work()`（`:441-501`）。 |
| 2 | 原厂 linkdown 后到底做什么恢复？ | ch1（WiFi）：只 `dhd_host_recover_link()`（`// wifi off and on`，`:496`，函数在本文件外）；**不在 linkdown 路径里复位 PCIe 控制器**。ch0（modem）：通知 `EXYNOS_PCIE_EVENT_LINKDOWN` + ESOC 强制 modem crash（`:478-488`）。`d0uninit_cnt` 只是计数/打印（`:472-473`），不控制重试。 |
| 3 | `exynos_pcie_reset()` 用在哪？ | 只在 (a) `exynos_pcie_establish_link()` 建链超时（`:679`）和 (b) `exynos_pcie_poweron()` 里 `probe_ok==1` 的断电后重上电 / PM resume 路径（`:1400`）。重试用局部 `try_cnt < 10`（`:363-375`），失败 ch1 返回 `-EPIPE`（`:386-387`）。 |
| 4 | mainline 缺什么？ | 没有 linkdown 后的任何恢复/通知动作；没有 workqueue、没有 `dev_pm_ops`、没有 deinit、没有复位函数、没有 RC/EP 配置保存恢复。`exynos7420_pcie_host_init()`（`:1003-1072`）**可以拆出来当复位下半截**，但单独调用不够：还须 `dw_pcie_setup_rc` → `dw_pcie_start_link` → `dw_pcie_wait_for_link` → `post_init`；**不能重调 `dw_pcie_host_init`**（会重新 alloc bridge / 扫总线）。 |
| 5 | 假连接副作用成立吗？ | **成立**，但比原描述多一层：special bit2 在 2536.793528 被 IRQ handler 的 W1C 清掉（`mainline:963`），`wifi_timeout()` 读的是**新快照** special（`:1404-1405`），因此 2555.98 的 GET_ASSOCLIST 超时明明 `pair` 已成立仍返回 false。另：2543.98 第一次 GET_ASSOCLIST 超时时 `pair_ns=0`（根 ID 双读确认尚未产生），即使不 W1C 也不会触发。修法：在事件结构里锁存 LINK_DOWN（或 timeout 判据兼容 `e.special`）。 |
| 6 | 下一步建议 | **P0（先做）**：锁存 linkdown → 让现有 0008 cfg80211 断开逻辑在下一个 GET_ASSOCLIST 超时生效（1-2 行）。**P1**：linkdown 延迟 workqueue 尝试控制器复位（镜像 vendor 的 reset 顺序，DBI 活性门控，≤3 次）。**P2**：仅当 P1 失败且需要兜底时才考虑自动重启，且必须防启动环。 |

---

## 1. 原厂 linkdown 处理流程（带行号）

### 1.1 关键常量（`pci-exynos.h`，TeamNexus 3.10 分支）

| 宏 | 值 | 用途/出处 |
|---|---|---|
| `MAX_TIMEOUT` | `1000` | `pci-exynos.h:16`；ch1 wait 循环 `udelay(10)` 每次 ⇒ 最长 ≈10 ms |
| `IRQ_LINKDOWN_ENABLE` | `(1 << 4)` | `:97`；IRQ_EN_LEVEL 的 bit4 |
| `PCIE_PM_DSTATE` | `0x88` | `:111` |
| `PCIE_D0_UNINIT_STATE` | `0x4` | `:112`；注意本次现场 `dstate=0x0`，不是这个值 |
| `PCIE_CORE_RESETN_DISABLE` | `0xF0` | `:113` |
| `PCIE_APP_REQ_EXIT_L1_MODE` | `0xF4` | `:114` |
| `PCIE_ELBI_LTSSM_ENABLE/DISABLE` | `1 / 0` | `:109-110` |

### 1.2 中断 → 延迟工作

`exynos_pcie_irq_handler()`（`ref…:745-758`）→ `exynos_pcie_clear_irq_pulse()`（`:698-723`）：

1. `:704-708`：读 `PCIE_IRQ_PULSE`、`PCIE_IRQ_LEVEL` 并各自 W1C。
2. `:710` 读 `PCIE_IRQ_SPECIAL`；`:711` 条件 `7420 && state==STATE_LINK_UP && (val & BIT(2))`：
   - `:712` 打印 `!!!PCIE LINK DOWN!!!`；
   - `:713-714` ch0：`state = STATE_LINK_DOWN_TRY`；
   - `:715-716` ch1：`exynos_pcie_register_dump(ch_num)` —— **在 IRQ 上下文里**读 ELBI/PHY/RC config（`:84-131`），若 DBI 已死读回全 1 也只是打印；
   - `:717` `queue_work(exynos_pcie->pcie_wq, &exynos_pcie->work.work)`。
3. `:720` W1C `PCIE_IRQ_SPECIAL`（bit2 在这里被清掉）。

`pcie_wq` 是 vendor 在 `exynos_pcie_poweron()` 里 `create_freezable_workqueue("pcie_wq")`（`:1367`）+
`INIT_DELAYED_WORK(&work, exynos_pcie_work)`（`:1373`）建立的。

### 1.3 work 里做什么（`exynos_pcie_work`，`:441-501`）

```
441  extern void dhd_host_recover_link(void);
442  exynos_pcie_work(work):
449    if (state == STATE_LINK_DOWN) return;
452    mutex_lock(&exynos_pcie->lock);
454-470  仅 5433 的 D0 uninit/link 判断
472    exynos_pcie->d0uninit_cnt++;
473    dev_info("link down and recovery cnt: %d");
478-487  7420 ch0: notify_callback(EXYNOS_PCIE_EVENT_LINKDOWN)
                       + ESOC set_ap2mdm_errfatal() / 或检测 fatal
490-497  7420 ch1:
           #ifdef CONFIG_PCI_EXYNOS_TEST
             exynos_pcie_poweroff(ch_num);
             exynos_pcie_poweron(ch_num);
           #endif
           /* wifi off and on */
           dhd_host_recover_link();
500    mutex_unlock()
```

要点：
- **ch1 的常规恢复不在本驱动复位控制器**，而是调用 Broadcom 侧的 `dhd_host_recover_link()`（本文件只有 `extern` 声明 `:441`，无实现）——即“让 WiFi 端点驱动把 WiFi 关掉再打开”。这对应 mainline 的 `brcmf_bus_reset()/brcmf_pcie_reset()` 一类端点重载（见 §4.2）。
- `d0uninit_cnt` 只在 `:472-473` 自增/打印，**没有任何重试门限**；重试门限是 `exynos_pcie_reset()` 内的局部 `try_cnt`。
- 只有 `CONFIG_PCI_EXYNOS_TEST` 打开时，ch1 才额外做 `poweroff + poweron`（`:491-494`）。默认配置里这是关的，所以“原厂恢复”默认就是通知 WiFi 驱动。

### 1.4 控制器复位流程 `exynos_pcie_reset()`（`:251-416`）

| 步骤 | 行号 | 内容 |
|---|---|---|
| 重试标签 | `:261` | `retry:` |
| ch0 RxElecIdle 临时改值 | `:262-272` | 仅 7420 ch0：先保存 PHY `0x4a*4/0x5c*4`，写 `0xDF/0x54`，让 DBI 可访问（回滚在下方） |
| wake/pinctrl 复位脉冲 | `:275-292` | 7420：`devm_pinctrl_get_select(dev,"pcie_reset")` → `udelay(20)` → 切回 default |
| PERST 释放 + 等待 | `:294-301` | `gpio_set_value(perst_gpio, 1)`（注意 vendor 极性：0=assert/low、1=release/high）；7420 ch0 `msleep(15)`，否则 `usleep_range(18000,20000)`；然后 `exynos_pcie_assert_phy_reset(pp)`（`:301`） |
| PHY 重新配置 | `:535-618` | 7420 分支 `:609-612`：`exynos_pcie_phy_config(phy,pcs,block,elbi)` + `phy_clock_enable(pp,1)`；等价于 mainline 的 `exynos7420_pcie_phy_config()`（`mainline:847-895`）+ 时钟使能 |
| L1 workaround | `:303` | 写 `PCIE_L1_BUG_FIX_ENABLE=1` |
| 重建 RC（DBI 写） | `:310-311` | `dw_pcie_setup_rc(pp)` —— **需要 DBI 可访问** |
| 回滚 RxElecIdle | `:313-317` | 仅 ch0 |
| 打印状态 | `:324-326` | DSTATE & 0x7、ELBI_RDLH_LINKUP |
| 启动 LTSSM | `:329` | `APP_LTSSM_ENABLE = 1` |
| 等链路 | `:332-355` | 轮询 `IRQ_LEVEL & 0x10`：ch0 50×`usleep_range(1000,1001)`；ch1 `MAX_TIMEOUT(1000)`×`udelay(10)`（约 10 ms） |
| 重试条件 | `:357-375` | `count >= MAX_TIMEOUT` 或 `(PM_DSTATE & 7) == 0x4(D0_UNINIT)` ⇒ `try_cnt++`；`try_cnt < 10` 时：`gpio_set_value(perst,0)`（assert）、`APP_LTSSM_ENABLE=0`、ch0 `msleep(15)`、`goto retry` |
| 失败 | `:376-391` | ch0 ESOC fatal 检查/`panic("PCIE LINK UP FAIL - NEED CP DUMP")`；ch1 `return -EPIPE` |
| 成功 | `:392-406` | W1C `IRQ_SPECIAL`；7420：`IRQ_EN_LEVEL |= IRQ_LINKDOWN_ENABLE`；打印 `Link up` |
| ATU + L1SS | `:408-413` | `dw_pcie_prog_viewport_cfg0(pp,0x1000000)`、`dw_pcie_prog_viewport_mem_outbound(pp)`、`dw_pcie_config_l1ss(pp)` |

调用点只有两处：`:679`（`exynos_pcie_establish_link` 建链超时）与 `:1400`（`exynos_pcie_poweron` 在 `probe_ok==1` 时）。**linkdown work（`:441-501`）对 ch1 不调用它。**

### 1.5 原厂其它“完整重初始化”路径（可借鉴的顺序）

- `exynos_pcie_establish_link()`（`:620-696`）：PERST 高（release）+ 18-20ms；7420 写 `APP_REQ_EXIT_L1_MODE=1`、`CORE_RESETN_DISABLE=1`、`cmu_base |= 0x1`（`:645-650`）；`assert_phy_reset`；`dw_pcie_setup_rc`；`LTSSM_ENABLE=1`；轮询 `RDLH_LINKUP & 0x1f ∈ [0x0d,0x15]`；失败 → `exynos_pcie_reset`；成功 → W1C special + 打开 linkdown IRQ（`:681-691`）。
- `exynos_pcie_poweroff()`（`:1438-1494`）：`IRQ_EN_LEVEL=0`（`:1461`）、状态置 `LINK_DOWN`、PERST low（assert）、LTSSM disable（`:1468`）、PHY all power down（`:1477-1480`）、phy/ref 时钟关（`:1485-1486`）、PMU PHY_CONTROL=0（`:1488`）、总时钟关（`:1489`）。
- `exynos_pcie_poweron()`（`:1313-1436`）：时钟/参考时钟/PMU 上电（`:1329-1333`）、清 PHY power down（`:1342-1347`）；`probe_ok==1` 时就是 `exynos_pcie_reset()` + `pci_load_saved_state()` / `pci_restore_state()`（`:1399-1412`）。**原厂在 reset 后会恢复 PCI（RC/EP）配置状态**。
- PM：`exynos_pcie_pm_suspend/resume`（`:1570-1596`）；`exynos_pcie_dev_pm_ops`（`:1664-1667`，名字不是 `host_pm_ops`）。`resume_noirq`（`:1613-1657`）是完整重初始化：pinctrl reset 脉冲（`:1633-1641`）→ `enable_interrupts`（`:1644`）→ PMU PHY control=1（`:1646`）→ `exynos_pcie_establish_link`（`:1647`）→ ATU（`:1650-1651`）→ L1SS（`:1654`）。
- `CORE_RESETN_DISABLE`：原厂只在 `:648`、`:1219` 写 **1**，从不写 0；`exynos_pcie_reset` 也没有显式翻转它。**“写 0 再写 1 做 DWC core reset”在参考驱动里没有先例，语义未验证**（见 §6）。

---

## 2. mainline #19 的现状与缺口

### 2.1 代码定位（#19 树）

| 功能 | 位置 | 内容 |
|---|---|---|
| linkdown 处理 | `mainline:906-936` | 只打印 + 清 `IRQ_EN_LEVEL` bit4；无锁存、无恢复、无通知 |
| IRQ handler | `mainline:938-997` | 读 pulse/level/special；调用 `wifi_link_event`（`:950`）；`:963` W1C special；`:964-967` 无 MSI 时提前返回避免再进 MSI drain；MSI 路径里 `:988` 再调 `wifi_link_event` |
| DBI 访问握手 | `mainline:261-272` | 每次 DBI 读/写前写 `APP_REQ_EXIT_L1=1, APP_REQ_EXIT_L1_MODE=0`，之后写回 `1/0`（`read_dbi`:458-484、`write_dbi`:486-497，`dbi_lock` raw spinlock） |
| 根 ID 快照 | `mainline:600-604`、`:505-598` | 第一次读到 U32_MAX 时做一次寄存器快照；`wifi_snapshot()` 只读 ELBI/CMU/PHY，不发 DBI |
| `host_init` | `mainline:1003-1072` | `.init` 回调：仅 ch0 pinctrl reset 脉冲；PERST 释放（gpiod 0）+ 20ms；写 `APP_REQ_EXIT_L1_MODE=1`、`CORE_RESETN_DISABLE=1`、CMU QCH force-on；`exynos7420_pcie_phy_config`（PCS/PMA reset、26+41 字、PCS=2、CMN_RST 脉冲）；`L1_BUG_FIX=1`；清 SW_WAKE BUS_EN；`IRQ_EN_PULSE=0`、`IRQ_EN_LEVEL=MSI_ENABLE(2)`、`IRQ_EN_SPECIAL=0`；绑定 `pp->bridge->ops` |
| `post_init` | `mainline:1074-1098` | ch1：清挂起 linkdown 位后 `IRQ_EN_LEVEL |= LINKDOWN_ENABLE`（初始日志 `enabled=0x12`） |
| DWC 核心流程 | `pcie-designware-host.c:571-703`（`dw_pcie_host_init`） | 顺序：alloc bridge → get resources → `pp->ops->init`（`:597`）→ MSI host init → version/iatu detect → `dw_pcie_setup_rc`（`:654`）→ `!link_up` 时 `dw_pcie_start_link`（`:659`）→ `dw_pcie_wait_for_link`（`:668`）→ `pci_host_probe`（`:672`）→ `pp->ops->post_init`（`:676`） |
| 通用 DWC resume 模板 | `pcie-designware-host.c:1344-1384` | `ops->init` → `dw_pcie_setup_rc` → `dw_pcie_start_link` → `dw_pcie_wait_for_link` → `ops->post_init`；**这正是恢复路径应照抄的顺序** |
| probe/remove | `mainline:1185-1331` / `:1333-1346` | 时钟由 `devm_clk_bulk_get_optional_enable` 永久持有（含 `sclk_phy`/`sclk_phy_26m`）；无 runtime PM；remove 才 stop_link / PERST assert / 关 PHY/PMU/gates |
| 驱动声明 | `mainline:1354-1362` | `platform_driver` 只有 `.probe/.remove`，**没有 `.driver.pm`**；全文无 workqueue/mutex/恢复函数（grep 已核对） |
| 超时观测 | `mainline:1364-1415` | 注释明确“no PCI transactions, no firmware calls, no reset and no IRQ changes”；`:1405` 是假连接的关键判据 |

### 2.2 为什么现在 linkdown 后什么都回不来

- 2536.79：`special=0x14`（bit2 LINK_DOWN + bit4），`link=0xc4a4a02` 低 5 位 `0x02`（Polling.Active），`ltssm_en=1`，`dstate=0`。
- 2537.217：Config iATU 读全 1；≈2538：端点 config 读 `ffffffff`。
- 2543.98 起：同一时刻 ELBI/PHY/门控/PMU/QCH/TOPC PLL lock(`0x1f`) 全部健康，`link` 已回到 `0x11`(L0)，`ex1/exm=0/1`（DBI 握手稳态），但 `special=0x20038` **没有 bit2**，DBI 永远全 1。

⇒ 时钟/门控/PHY 配置字/锁相环没有留下任何异常（与 G/F/D 轴结论一致）；失效的是**控制器内部 DBI/状态机在 link-down 之后的状态**（或握手对 DBI 从机失效）。无论具体是哪一层，恢复动作必须让控制器/PHY 重新走一遍初始化，而不是只等链路回到 L0。

**要重新让 DBI 可用，按冷启动顺序逆向看，需要：**

1. 把当前 IRQ/链路停住：`IRQ_EN_LEVEL=0`、`APP_LTSSM_ENABLE=0`；
2. 走一遍类似 `exynos7420_pcie_host_init()` 的硬复位序列：PERST 释放（首轮）/必要时先 assert 15-20ms；`APP_REQ_EXIT_L1_MODE=1`、`CORE_RESETN_DISABLE=1`、QCH force-on；`exynos7420_pcie_phy_config()`（含 PCS/PMA reset 与 CMN_RST 脉冲）—— 这一步是**最可能让内部 DBI 从机/握手状态重新一致**的部分；
3. **在调用 `dw_pcie_setup_rc()` 之前先做 DBI 活性确认**（读根口 `0x000` 应得到 `0xa574144d`，不能是 `U32_MAX`；若还是全 1，`setup_rc` 的若干 DBI 写全是无效写，应该直接进入下一次重试而不是继续）；
4. `dw_pcie_setup_rc(pp)`（重写 RC 配置、MSI、iATU 等，等价于 vendor `:311`）；
5. `dw_pcie_start_link(pci)`（写 LTSSM enable）→ `dw_pcie_wait_for_link(pci)`（读 ELBI `0x074` 低 5 位；约 100ms 轮询，见 `pcie-designware.c:784-835`）；
6. `exynos7420_pcie_post_init(pp)` 重新武装 linkdown 中断（`enabled=0x12`）；
7. **恢复 RC/EP 的 PCI 配置状态**：mainline 没有保存/恢复（vendor 在 `:1396-1397` save、`:1410-1411` restore，并用 `:1772-1842`/`:1907-1997` 做 RC/EP config shadow）；如果复位期间 assert 过 PERST，端点（BCM4358）配置和固件都要重来，必须再触发 brcmfmac 的重载（见 §4.2 第 7 步）；
8. 清掉本次的“失联历史”锁存（`wifi_loss_seen` 等）与快照，以便下一次独立故障还能被记录/通知。

**不能直接做**的事：
- 不能重调 `dw_pcie_host_init()`：它会再次 `devm_pci_alloc_host_bridge`（泄漏一个 bridge）并重新 `pci_host_probe`（`pcie-designware-host.c:571-703`）。
- 不能调 `dw_pcie_host_deinit()`：会 `pci_stop_root_bus/remove_root_bus` 把整条根总线拆掉（`pcie-designware-host.c:705-729`），除非目标是完整重新枚举。
- `CORE_RESETN_DISABLE` 清零：vendor 从未这样做，且该寄存器在 ELBI `0xF0` 的确切行为没有文档；仅作为后续对照实验项，不进第一版恢复补丁。
- 时钟/门控不要动：`clk_bulk` 已永久持有（`mainline:1250-1254`，打印 `PHY refclk must never be gated`），故障时 gates/PMU/QCH 也是健康值；动 `exynos7420_pcie_gates_set(ep,false)` 会把共享 CMU_FSYS1 域的 PCIe 专属门控关掉，恢复失败时风险更大。

### 2.3 上下文安全（原子 vs 工作队列）

| 只能在工作队列（可睡眠）里做 | 中断上下文可以做 |
|---|---|
| `gpiand_set_value_cansleep()`（PERST）；`msleep()/usleep_range()`；`exynos7420_pcie_host_init()` 整段；`dw_pcie_setup_rc()`；`dw_pcie_start_link()`；`dw_pcie_wait_for_link()`（内含 `msleep`）；`post_init`；`mutex_lock`；`pci_restore_state`；`disable_irq` | 读 ELBI 寄存器；W1C（PULSE/LEVEL/SPECIAL）；清 `IRQ_EN_LEVEL` bit4；置一个锁存标志；`schedule_work()` / `queue_delayed_work()`（IRQ-safe）；`ktime_get_ns` |

- DBI 读/写的 `dbi_lock` 是 raw spinlock（`mainline:467`、`:492`）；**不要**在持该锁时睡眠/等待 PERST，也不要让恢复 work 整段持它。单个 DBI 事务已经由 `exynos7420_pcie_read_dbi/write_dbi` 自动串行化。
- 需要新增一个进程上下文互斥（如 `struct mutex recover_lock`）+ `recovering/removing` 标志：防止 probe/remove 与恢复 work 并发；`remove` 里 `cancel_work_sync()`；`wifi_timeout()` 在 `recovering` 时不要做复位或清状态。
- 原厂先例完全同型：workqueue（`:1367`）+ delayed work（`:1373`）+ IRQ 中 `queue_work`（`:717`）+ work 内 `mutex_lock`（`:452`）/`mutex_unlock`（`:500`）。

---

## 3. 假连接副作用：确认与修法

### 3.1 代码链条

1. `mainline` IRQ handler 在 2536.793447 读到 `special=0x14`，`:950` 调 `wifi_link_event()`；该函数（`:906-936`）只做两件事：清 `IRQ_EN_LEVEL` bit4（`:920-921`）、打印（含读 `link/dstate/ltssm`、gates）。**它不写 W1C**。
2. 随后 `:947-959` 把 `pulse/level/special` 记进 `history.wifi`（`e.special = 0x14`）；`:960-963` 写 `IRQ_LEVEL` 和 `IRQ_SPECIAL`（W1C）——**special bit2 在这一步被清掉**。
3. `exynos7420_wifi_timeout()`（`:1369-1415`）在每次 MSGBUF 超时被调用（`msgbuf.c:511-516`）；它先从锁内取 `e = history.wifi`、`pair = exynos7420_wifi_pair(&e, now)`，然后在 `:1404` **重新读取当前 ELBI** `special = exynos7420_wifi_snapshot(ep,true)`，`:1405` 要求：
   ```c
   if (!pair || special == U32_MAX || !(special & EXYNOS7420_PCIE_IRQ_LINK_DOWN))
           return false;
   ```
   这个 `special` 是 **W1C 之后**的新值（`0x20038`），bit2 已不在。
4. 只有当 `exynos7420_wifi_timeout()` 返回 true **且** `cmd == BRCMF_C_GET_ASSOCLIST(159)` 时，`msgbuf.c:514-516` 才返回 `-ENOLINK`；`cfg80211.c:3332-3341` 只有在 `err == -ENOLINK` 时才走 `Wi-Fi PCIe loss confirmed...` → `__brcmf_link_down(..., true, true)` → `cfg80211_disconnected()`（`cfg80211.c:1768-1770`）→ NM 收到断开。

### 3.2 现场数据（手机 `dmesg`，只读 SSH）

```
[ 2536.793447] ... Wi-Fi link event: level=0x0 special=0x14 enable=0x12 link=0xc4a4a02 dstate=0x0 ltssm_en=0x1
[ 2536.793504] ... Wi-Fi FSYS1: aclk=0xffffffff pclk=0xffffffff ...
[ 2536.793528] ... PCIe link down event
[ 2537.217339] ... Config iATU control read all ones, skipping access
[ 2543.985367] ieee80211 phy0: brcmf_msgbuf_query_dcmd: Timeout on response for query command
[ 2543.985425] brcmfmac 0000:01:00.0: Wi-Fi timeout cmd=159 now_ns=2544028120386 irq_ns=2536836106953
               msi_ns=2536003770244 pair_ns=0 last_irq=0x100/0x0/0x14
[ 2543.985465] ... Wi-Fi timeout ELBI special=0x20038 en_special=0x1 pulse=0x100 level=0x18 link=0x3788611 dstate=0x0
[ 2543.985575] ... brcmf_cfg80211_dump_station: BRCMF_C_GET_ASSOCLIST failed, err=-5
...
[ 2550.861498] ... Wi-Fi loss ELBI special=0x20038 ...（首次根 ID 全 1 快照）
...
[ 2553.553246] ieee80211 phy0: brcmf_msgbuf_query_dcmd: Timeout on response for query command
[ 2553.553304] brcmfmac 0000:01:00.0: Wi-Fi timeout cmd=263 ... pair_ns=2551154742885 last_irq=0x100/0x0/0x14
[ 2553.553343] ... Wi-Fi timeout ELBI special=0x20038 ...（无 bit2）
...
[ 2555.985273] brcmfmac 0000:01:00.0: Wi-Fi timeout cmd=159 ... pair_ns=2551154742885 last_irq=0x100/0x0/0x14
[ 2555.985314] ... Wi-Fi timeout ELBI special=0x20038 ...（无 bit2）
[ 2555.985422] ... brcmf_cfg80211_dump_station: BRCMF_C_GET_ASSOCLIST failed, err=-5
（之后每 ~6 s 一次 GET_ASSOCLIST 超时，全部 err=-5，未见 "PCIe loss confirmed"；net.txt: GENERAL.STATE:100 (connected)）
```

（复现命令：`ssh ... root@192.168.42.2 'dmesg'`；主机 `dmesg.txt` 只到 ~2538 s。）

### 3.3 结论核实

- **成立**：`wifi_link_event` 之后的 W1C（`mainline:963`）把 `IRQ_SPECIAL` bit2 清掉；timeout 判据 `:1405` 只看新快照 special，不见 `e.special`（`0x14`）或任何锁存位，因此永远 false。
- **补充一层**：2543.985 的第一次 GET_ASSOCLIST 超时 `pair_ns=0`（根 ID 双读确认尚未出现，`wifi_pair()` 要求 `confirmed_ns` 且 `irq_ns < first_bad_ns` 等，见 `:451-456`、`:1398`），**那一次即使不 W1C 也会因 pair=false 返回 false**。所以真正“只差 bit2”的触发点是 2555.985（以及 2561.969 等，pair 有效窗口内约 6 秒一次）。
- 另一条链路检查：`cmd=263`（`BRCMF_C_SET_VAR`）的 2553.55 超时按 `msgbuf.c:514-516` 只可能返回 `-EIO`，与 GET_ASSOCLIST 无关；但 2555.985 的 cmd=159 是实打实的 GET_ASSOCLIST 超时，若 `wifi_timeout()` 返回 true 就会进入 0008 的断开分支。
- `history.wifi.special=0x14` 说明了“证据其实还在内存里”（`last_irq=0x100/0x0/0x14`），只是 timeout 没看它。

### 3.4 修法（建议，未应用）

**首选（改 3 处，语义清晰）**：

```diff
--- a/drivers/pci/controller/dwc/pci-exynos7420.c
+++ b/drivers/pci/controller/dwc/pci-exynos7420.c
@@ struct exynos7420_wifi_event {
 	u32 pulse;
 	u32 level;
 	u32 special;
+	bool link_down;
 };
@@ exynos7420_record_irq()
 	e->special = special;
+	e->link_down = !!(special & EXYNOS7420_PCIE_IRQ_LINK_DOWN);
@@ exynos7420_wifi_timeout()
-	if (!pair || special == U32_MAX || !(special & EXYNOS7420_PCIE_IRQ_LINK_DOWN))
+	if (!pair || special == U32_MAX ||
+	    (!(special & EXYNOS7420_PCIE_IRQ_LINK_DOWN) && !e.link_down))
 		return false;
```

理由：
- `record_irq()` 在 IRQ 里、W1C **之前**调用（`mainline:956-958`），保存的是 2536.79 那一帧的 `special=0x14`；
- 任何后续中断都会重写 `e`（`record_irq`），`pair` 也依赖 `e.irq_ns/confirmed_ns`，因此不存在“永久粘住”的假断开；成功根 ID 读会让 `pair` 失效（`record_id` `:427-438`）；
- 效果：2555.985 的 GET_ASSOCLIST 超时 → `wifi_timeout()` 返回 true → `-ENOLINK` → `cfg80211.c:3332-3341` 本地断开 → `cfg80211_disconnected`（`:1768-1770`）→ NM 离开 connected。**修的是状态通知，不是链路/DBI 恢复。**

**备选（改动最小）**：直接兼容历史 `e.special`：
```diff
-	if (!pair || special == U32_MAX || !(special & EXYNOS7420_PCIE_IRQ_LINK_DOWN))
+	if (!pair || special == U32_MAX ||
+	    !((special | e.special) & EXYNOS7420_PCIE_IRQ_LINK_DOWN))
 		return false;
```
同样有效（e.special 就是 W1C 前的值）；缺点是不如显式字段自解释，且依赖“最后一个 IRQ 的 special”这一隐式语义。
**不建议**：把 `writel(special, IRQ_SPECIAL)` 改成永远不清 bit2 —— 会让硬件状态位长期悬挂，且其他路径可能误读；显式锁存更干净。

---

## 4. 建议的下一步代码修改（只写方案，未改源码）

### 4.1 P0 · 先做：锁存 LINK_DOWN，让断开通知恢复（低风险）

- 改动：仅 `mainline` 的 `exynos7420_wifi_event` + `record_irq` + `wifi_timeout`（§3.4 diff）。
- 验证：编译通过；下一次故障时 dmesg 应出现 `Wi-Fi timeout cmd=159 ... pair_ns=...` 紧接 `Wi-Fi PCIe loss confirmed, dropping stale association`（`cfg80211.c:3336`），NM 状态从 100 变为 disconnected；后续 `GET_ASSOCLIST` 返回 `-EOPNOTSUPP` 而非 `-5`。
- 边界：若 30 秒 `pair` 窗口内没有 GET_ASSOCLIST 超时（实际每 ~6 s 一次，见现场），断开仍不触发；这是 0008 的既有设计，属于已知边界。之后可以再考虑更即时的通知（如由 PCIe 驱动通知一个 workqueue 调用导出给 brcmfmac 的 helper，但需要跨驱动接口，暂不做）。

### 4.2 P1 · linkdown 延迟 workqueue：尝试控制器复位/重新初始化（候选，需下一轮测试）

**触发**：`exynos7420_wifi_link_event()`（IRQ 上下文）在清 `IRQ_EN_LEVEL` bit4 后，置位锁存并 `queue_delayed_work(system_wq, &ep->wifi_recover_work, msecs_to_jiffies(500))`（`system_wq` 或独立有序 wq 均可；vendor 用专用 `pcie_wq`，mainline 无 PM 需求时可先用 `system_wq`）。用 `test_and_set_bit` 保证同一时刻只有一个恢复请求，避免每个 MSI/中断重复排队。**不要在 IRQ 里做任何复位动作。**

**新增字段（示意）**：
```c
struct exynos7420_pcie {
	...
	struct work_struct wifi_recover_work;
	struct mutex wifi_recover_lock;
	bool wifi_recovering;
	unsigned int wifi_recover_attempts;
	/* 可选：保存 RC/EP 的 pci_saved_state，供恢复后 restore */
};
```

**worker（进程上下文）步骤**：

1. `container_of` 取 ep；`mutex_lock(&ep->wifi_recover_lock)`；若 `ep->wifi_recovering` 或设备已 remove 直接退出；`ep->wifi_recovering = true`。
2. **复检**：读 ELBI 统计/或 `dw_pcie_readl_dbi(&ep->pci, PCI_VENDOR_ID)`。若当前 link 已是 L0 且 DBI 可正常读（!= `U32_MAX`）——说明只是瞬时链路抖动，不做复位，直接清锁存、返回（可重新 `IRQ_EN_LEVEL |= LINKDOWN_ENABLE`）。
3. 确认失联：根 ID 读 `0xa574144d` 是否仍为 `U32_MAX`（或 `wifi_loss_seen` 已置位）。否则不动硬件。
4. 停链路并静默：`writel(0, elbi + IRQ_EN_LEVEL)`；`exynos7420_pcie_stop_link(&ep->pci)`（写 `APP_LTSSM_ENABLE=0`，`mainline:674-679`）。可选 `disable_irq(pp->irq)` 但要记得恢复（IRQF_SHARED，谨慎）。
5. **重试循环** `for (attempt = 0; attempt < 3; attempt++)`（参 vendor `try_cnt < 10`，但 mainline 首次实验建议 3 次以限制停机时间）：
   - 若 `attempt > 0`：assert PERST（**mainline 语义**：`gpiod_set_value_cansleep(ep->perst_gpio, 1)`；注意 DT 为 `GPIO_ACTIVE_LOW`，见 `exynos7420-zeroflte.dts:1548`；vendor 数值相反），`msleep(15)`。
   - 调 `exynos7420_pcie_host_init(&ep->pci.pp)`：释放 PERST（gpiod 0）+ `usleep_range(20000,22000)`；写 `APP_REQ_EXIT_L1_MODE=1`、`CORE_RESETN_DISABLE=1`、QCH force-on；`exynos7420_pcie_phy_config()`（PCS/PMA 复位 + 26+41 字 + CMN_RST）；L1 bug fix；清 BUS_EN；`IRQ_EN_LEVEL=MSI` 等。函数自身没有 PERST assert，故首轮不会复位端点（blast radius 小）；重试轮才 assert。
   - **DBI 活性门**：`dw_pcie_readl_dbi(&ep->pci, PCI_VENDOR_ID)`；期望 `0xa574144d`（根口 144d:a574，见 `dmesg.txt:245`；`H-dbi-axi.md` 记录健康值 `a574144d`）。若仍为 `U32_MAX`：**不要**调 `dw_pcie_setup_rc`，直接 `continue` 下一次尝试（此时 `setup_rc` 的所有 DBI 写都会落到死窗口）。日志记录 attempt。
   - `ret = dw_pcie_setup_rc(&ep->pci.pp)`（`pcie-designware-host.c:1150-1227`；重写 RC 配置、RC BAR、bus number、command、MSI、iATU 等，等价 vendor `:311`）。失败则下一次。
   - `exynos7420_pcie_start_link(&ep->pci)`（写 LTSSM enable；`mainline:654-672`）。
   - `ret = dw_pcie_wait_for_link(&ep->pci)`（`pcie-designware.c:784-835`，检查 ELBI `0x074 & 0x1f ∈ [0x0d,0x15]`，内部 `msleep`，约 100ms 轮询）。若失败 → 下一次尝试。**成功判据不能只看 link_up**：现场已经证明 L0 时 DBI 仍可全 1（2550.86 的 `link=0x3c7bd11` 低 5 位 0x11），所以通过后再读一次 DBI ID 和（可选）`PCIE_MSI_INTR0_STATUS`，都不能是 `U32_MAX`。
   - 全部通过 → 记录成功并跳出。
6. **成功**：`exynos7420_pcie_post_init(&ep->pci.pp)`（重新 `IRQ_EN_LEVEL |= LINK_DOWN_ENABLE`，`mainline:1093-1094`）——注意 `host_init` 把 `IRQ_EN_LEVEL` 重置为 0x2，必须靠 `post_init` 重新打开 linkdown 监控；清 `wifi_loss_seen` 两个 bit 和 `history.wifi`（便于下次独立故障仍能记录）；置 `recovered = true`。恢复 PCI 配置状态（需新增：probe 时对根口/端点 `pci_save_state()`，成功后 `pci_restore_state()`；参考 vendor `:1396-1397, 1410-1411`；mainline 当前没有）——否则 BCM4358 的 BAR/command/MSI 状态可能丢失。
7. **端点（WiFi 固件）恢复**：复位控制器/PERST 并不能让 brcmfmac 的固件状态自动恢复。原厂在 ch1 用 `dhd_host_recover_link()`（`ref…:441,496`）。mainline 已有等价物：`brcmf_bus_reset()`（`bus.h:277-282`）→ `brcmf_pcie_reset()`（`pcie.c:1550-1582`：停中断、detach、释放 irq/scratch/ring、reset_device、重新 request_firmware），由 `core.c:1201-1207` 的 work 调用，用户侧入口是 brcmfmac wiphy debugfs 的 `reset` 节点（`core.c:1307`，写 `1` 触发，0600）。建议：P1 控制器恢复成功后，由恢复 work 或用户态服务触发 brcmfmac 重置（在自定义驱动里可按设备找到 brcmf_pub 或加导出 helper；否则由现成的 wifi-recover 服务写 debugfs reset / unbind-bind）。**若不做这一步，WiFi 仍然不能上网**。
8. **失败回退（3 次都失败）**：保持链路停住（LTSSM=0）、IRQ masked、必要时 PERST 保持 assert；打印一次明确错误；**不要 panic/BUG**（vendor 对 ch7420 ch1 也是 `return -EPIPE`，`:386-387`；panic 只在 ch0 的 ESOC 分支）；保留失联锁存，P0 的断开通知仍能工作；置 `recovery_failed=true` 供用户态/下一层策略读取。释放互斥。
9. **并发/清理**：`remove()` 里 `cancel_work_sync(&ep->wifi_recover_work)`，并置 `removing` 防重入；`wifi_recovering` 期间不要让其他路径做 DBI/复位；不要在持 `dbi_lock` 时睡眠。

**为什么不是直接调 `dw_pcie_host_init` / 用 DWC 的 suspend-resume**：
- `dw_pcie_host_init()` 会重新分配 host bridge、探测资源、`pci_host_probe`（`pcie-designware-host.c:571-703`），不适合在一个活的 root bus 上重入；
- mainline 驱动没有实现 `.driver.pm`（`mainline:1354-1362`），也没有 `.deinit`；但通用 `dw_pcie_resume_noirq()`（`pcie-designware-host.c:1344-1384`）给出了完全一样的序列（init → setup_rc → start_link → wait_for_link → post_init），可直接照抄这一个序列，而不必注册 suspend 回调。

**风险清单**：
- **端点被 PERST 复位**：首轮 host_init 不 assert PERST（只 release）；失败重试的 assert 会复位 BCM4358 → 必须执行第 7 步固件重载；否则 WiFi 永久不可用直到重启。
- **PCI 配置/驱动状态不一致**：mainline 未保存 RC/EP 配置；需要补 `pci_save_state/restore_state` 或接受用户态 rebind；`brcmfmac` 持有旧的 ring/irq/固件状态，必须走它的 reset 路径。
- **时钟域**：不要调用 `exynos7420_pcie_gates_set(ep,false)` 或关 `clk_bulk`；保留时钟；否则可能影响共享 CMU_FSYS1/PHY 参考时钟（D 轴已论证门控是正常态；probe 明确要求 PHY refclk 不能关，`mainline:1253`）。
- **唤醒后重入**：多个 linkdown/超时并发 → 用 bit + mutex + `cancel_work_sync` 防重入；`remove` 与 work 并发用 `removing` 标志。
- **失败后的设备状态**：比原来更糟的可能性（PERST assert 后未恢复）存在；因此 P1 应默认关闭（module_param，如 `wifi_auto_recover=0`），先用一次手动 sysfs/debugfs 触发在健康启动上演练，再在真实故障上启用。
- **DBI 仍全 1 时继续 setup_rc**：会产生大量无效 DBI 写（甚至不确定写是否会被当作正常事务）；DBI 门控必须先做。

### 4.3 P2 · 最激进：自动重启兜底（最后手段）

- 触发条件：P1 恢复 3 次失败 + 已通知断开（或用户态 watchdog 确认失联超过阈值）。
- 实现建议：优先**用户态**（现有 wifi-recover / systemd 服务，或新 unit）在检测到“Wi-Fi 断开 + PCIe 失联标记”后执行 `systemctl reboot`；若要内核里做，在进程上下文的 work 中调用 `kernel_restart("wifi-pcie-recovery")`（不要从 IRQ），并做防启动环：例如同一 boot 只允许一次、或持久化计数/uptime 门槛，避免硬件损坏时无限重启。vendor 对 ch0 也是 panic 兜底（`:382`），对 ch1 则只返回错误——**原厂并没有 ch1 自动重启**。
- 风险：丢数据、可能进入重启循环、掩盖根因；收益：本机 7 次历史故障都是长 uptime 后偶发（E 轴），重启通常能恢复 WiFi。**不建议默认开启**，作为 P1 的 fallback 开关。

### 4.4 建议顺序

1. 先合 P0（1-3 行锁存），下一次故障验证 NM 能及时断开（无风险、可回滚）。
2. 再做 P1（默认 `wifi_auto_recover=0`；先离线编译 + 健康启动下人工触发一次，检查 DBI ID/链路/`post_init` 的 IRQ 武装；确认 `brcmfmac reset` 能被用户态服务触发）。
3. P2 只在 P1 验证失败后启用，且带防启动环。

---

## 5. 证据表（≥3 条，均带出处）

| # | 结论 | 出处 |
|---|---|---|
| 1 | 原厂 IRQ 里 linkdown = 清 PULSE/LEVEL → 读 SPECIAL → ch1 打印 dump → `queue_work(pcie_wq)` → W1C SPECIAL | `ref-TeamNexus-pci-exynos.c:698-723`（具体 `:710-718`, `:720`）；IRQ handler `:745-758` |
| 2 | 原厂 ch1 linkdown 的恢复动作是 `dhd_host_recover_link()`；ch0 是 notify LINKDOWN + ESOC；`d0uninit_cnt` 只打印不控制重试 | `ref…:441-501`（`:472-473`, `:478-497`） |
| 3 | 原厂控制器 reset：PERST/PHY 配置 → `dw_pcie_setup_rc` → LTSSM → 轮询 → `try_cnt < 10` 重试；失败 ch1 `-EPIPE`；只在 establish_link/poweron 调用 | `ref…:251-416`（`:294-301`, `:310-311`, `:329-375`, `:386-387`）；调用点 `:679`, `:1400` |
| 4 | 原厂 reset 后恢复 PCI 保存状态；PM resume/断电重上电走完整 establish_link/poweron | `ref…:1396-1397`, `:1410-1411`, `:1438-1494`, `:1613-1657`, `:1664-1667` |
| 5 | mainline linkdown handler 只打印+清 EN bit4，没有任何恢复/锁存/通知；驱动无 workqueue 与 PM ops | `mainline:906-936`, `:1354-1362`；全文 grep 无 `INIT_WORK/queue_work/.pm` |
| 6 | mainline timeout 只看新快照 special 的 bit2，而 bit2 已被 `:963` 的 W1C 清掉 → 返回 false → 不进入 0008 的 cfg80211 断开 | `mainline:1369-1415`（判据 `:1404-1405`）、`:960-963`；`msgbuf.c:511-516`；`cfg80211.c:3332-3341` |
| 7 | 现场：2536.793447 special=0x14；2536.793528 link down event；2543.985 cmd=159 `pair_ns=0`；2553.553 cmd=263 pair 成立但快照 `special=0x20038`；2555.985 cmd=159 仍 `-5`；之后每 ~6 s `GET_ASSOCLIST failed, err=-5`，NM 仍 100 connected | 手机 `dmesg`（只读 ssh，2026-12-14 抓取；上引时间戳）；主机 `incident2-…/net.txt:3`；`docs/SM-G9209-WiFi失联-内核19现场捕捉-20261214.md:52-56`；`/tmp/wifi-phase3-facts.md:14-22` |
| 8 | 假连接链路：`-ENOLINK` 才触发 `__brcmf_link_down(...,local_only=true)` → `cfg80211_disconnected` → carrier off | `cfg80211.c:3332-3341`, `:1768-1770`（`__brcmf_link_down` `:1746-1783`） |
| 9 | mainline 没有恢复所需的保存状态/端点恢复接线；brcmfmac 已有 `brcmf_bus_reset`→`brcmf_pcie_reset` 和 debugfs reset 入口，但未被 linkdown 调用 | mainline 全文无 `pci_save_state`；`brcmf_bus.h:277-282`；`pcie.c:1550-1582`, `:1594`；`core.c:1177-1207`, `:1307-1308` |
| 10 | DWC 通用重初始化顺序（恢复路径模板）：`ops->init` → `setup_rc` → `start_link` → `wait_for_link` → `post_init`；`dw_pcie_host_init` 会重新 alloc bridge/probe，不能重入 | `pcie-designware-host.c:571-703`, `:1344-1384`, `:1150-1227`；`pcie-designware.c:784-835` |
| 11 | 门控/PHY/PLL/PMU/时钟在现场故障时全部正常，故恢复不应先动时钟/门控 | `docs/wifi-load-investigation/D-clock-power.md`（D 摘要表）、`G-phy-power.md`、`docs/SM-G9209-WiFi失联-内核19现场捕捉-20261214.md:89-103`；现场 `samples2.log` 最后帧/meta.json |
| 12 | 根口 ID 健康值 `a574144d`，端点 `43e914e4`（14e4:43e9）；DBI 全 1 即应视为 DBI 不可用 | `dmesg.txt:245,251`；`H-dbi-axi.md` 的 DBI 缓存记录（before `a574144d`） |

---

## 6. 未决 / 需要下一轮验证的点

1. **`CORE_RESETN_DISABLE`（ELBI 0xF0）**：vendor 与 mainline 都只写 1（init/resume）；写 0 是否为 DWC core reset、是否能修 DBI 从机，**没有参考驱动证据**。可作为 P1 失败后的单独实验，不要混入首版恢复。
2. **`dstate` 语义**：vendor 的重试条件用 `PCIE_D0_UNINIT_STATE=0x4`（`pci-exynos.h:112`），而本次现场始终 `dstate=0x0`；因此 vendor 的 reset 判据搬到本现场也不会把 0x0 当异常。恢复成功判据应以 DBI ID 可读 + link up + 后续 msgbuf 命令有响应为准。
3. **vendor 的 `IRQ_LEVEL bit4` 等链**：原厂 reset 用 `IRQ_LEVEL & 0x10` 判链路（`:332-355`），mainline 用 `RDLH_LINKUP` 低 5 位（`mainline:644-652`）——两者在本现场的故障态都可“通过”（L0 时 DBI 仍死），再次说明**不能单以链路状态判成功**。
4. **端点恢复的归属**：mainline 目前没有把 PCIe linkdown 通知传给 brcmfmac 的通路（vendor 用 `dhd_host_recover_link()`）。是否在 kernel 内新增导出 helper，还是沿用用户态（systemd 服务 + brcmfmac debugfs `reset` / unbind-bind），需要与现有 userspace 恢复脚本（wifi-recover/wifi-guard）协调后决定。
5. **上机验证方式**：本轮禁止改源码/刷机/重启；上述 P0/P1/P2 均为**待在下一轮构建后验证**的候选。P0 可在下一次故障时直接观察 dmesg `Wi-Fi PCIe loss confirmed...` 与 NM 状态；P1 建议先在健康启动上用临时 sysfs/debugfs 触发一次恢复序列，确认 DBI 可读、link up、`post_init` IRQ 重新武装、brcmfmac reset 成功，再考虑在 linkdown 时自动执行。
