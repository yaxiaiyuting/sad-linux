# H · PCIe 控制器内部 DBI / AXI 访问路径调查

- 任务：task-8；代理：dbi-axi；日期：2026-12-14
- 对象：Wi-Fi 控制器 `157b0000.pcie`（DT label `pcie1`，`ch_num=1`），根端口 `0000:00:00.0`，端点 `0000:01:00.0`（BCM4358，`14e4:43e9`）
- 事故内核：`7.4.0-rc5-dirty-camera #17`，boot `be39aa50-2331-4435-9c05-07f26c6ac220`；含 0003–0007 补丁（见 `wifi-incident-20261213-1806/SM-G9209-WiFi失联与连接状态滞后-20261213.md:38`）
- 实时对照：`#18`，boot `1dcd3743-8f49-4ee1-8ba8-e7a8f5dbe9bd`，2026-12-14 13:03–13:08 UTC、uptime 约 1775–2025 s，仅做只读访问
- 约束：全程只读；源码保持原样；未刷机、未重启、未加载模块、未对任何 `/sys` 或 MMIO 寄存器执行写入。实时侧只用了 `open(..., "rb")`、`os.pread(config)`、`/dev/mem` 的 `mmap(..., MAP_SHARED, PROT_READ)` 读取；其中 `config` 读会触发内核驱动原有的 ELBI 握手写，这是内核现有行为。没有启动常驻采样服务。

---

## 0. 结论摘要

| 假设 | 评级 | 一句话依据 |
|---|---|---|
| 前提「根端口与端点 config 都读回 0xffffffff，同一个 DBI 窗口两条独立路径都死」 | **前提需修正** | 端点 config 不直接读 DBI 寄存器；它先经 DBI 写 ATU，再从 `config` 窗口 0x1c000000 读，二者共享 DBI 依赖。**#17 故障时没有端点 config 读值**：`cfg.json` 的 `bad` 为空，`order.json` 的 `ep` 状态为 `unobserved`，事故文档明确写「脚本在根口读取失败时跳过下游设备」。端点全 1 的旧证据来自 #16/12-11。 |
| 「控制器内部 DBI/AXI 先失效，IRQ 冻结是结果」 | **现象层部分支持，因果/先后未定** | 根口自己的 DBI（不经 PCIe 链路）读回全 1，同时 ELBI 侧带可读、门控字全 1，说明失效点位于控制器左近；但 DBI 最后一次成功读是 **6539.486 s**（`0x830` 读回 `0x00000004`），首条固件超时是 **6544.032 s**，首次根 ID 全 1 是 **6586.200 s**。6539.486–6586.200 之间没有任何 DBI 采样，尚待排出 DBI 失效与 Wi-Fi 断链/MSI 冻结的先后。 |
| 「整条 AXI 总线/PCIe 控制器整体死了」 | **不支持** | 同一时刻 ELBI、CMU_FSYS1 门控字、PMU、QCH 全部可读且为健康值；同 SoC 的 modem/UFS 继续工作（C 报告）。#17 故障时的 DBI 读延迟约 2.08 µs，与健康态 2.33 µs 同量级，读数迅速返回，不是总线挂死。 |
| 「`dbi_lock` 串行化/CPU 调度造成全 1」 | **不支持** | 持锁者卡死会让其他 CPU 在 `raw_spin_lock_irqsave` 自旋阻塞，不会返回 0xffffffff；故障读本身在 2 µs 内完成。注：cmdline 有 `rcu_cpu_stall_suppress=1`，日志里没有 lockup 只能作旁证。 |
| 「DBI 读全 1 是总线错误码或超时」 | **不支持** | 驱动读路径没有 ACK/超时/错误状态检查：`dw_pcie_read_dbi` 返回 `u32`，`exynos7420_pcie_rd_own_conf` 恒返回 `PCIBIOS_SUCCESSFUL`；全 1 是数据值，用户态错误响应也会被映射成全 1。故障读无 SError/Oops 日志且耗时正常。 |
| 「DBI 从机端口/核心时钟/L1-exit 握手哪一层坏」 | **未定，已缩小范围** | 现有源码没有 DBI/AXI 错误状态寄存器，只靠只读观察可区分「DBI 寄存器访问通路」与「已编程 ATU→config 窗口→链路/端点数据通路」，见 §4 实验；区分 DBI 从机本体与 ELBI L1-exit 握手需要额外写读回实验（另批，未执行）。 |

**三条给 lead 的新增要点**

1. **DBI 失效区间上界提前到 6539.486 s**：`dbi.json` 的 `msi` 记录显示 `PCIE_MSI_INTR0_STATUS(0x830)` 最后一次成功读为 `0x00000004`，结束于 `6539.486153716 s`；该值在健康 #18 的同一路径也出现（`msi ... 00000004`）。此前只凭根 ID 采样得到的 `(3375.15, 6586.20]` 宽区间可收窄为 **DBI 失效 ∈ (6539.486 s, 6586.200 s]**；首条固件超时（命令约 6542.03 s 发出，2 s 超时于 6544.032 s 报出）落在这个区间内。
2. **#17 故障瞬间只采样了 DBI 偏移 0x000**：`dbi.json` 的 `id` 边沿是唯一 `ones` 样本（`0x000` 读 `ffffffff`）。「ATU 选择器 0x900 / 控制字 0x908 也全 1」来自 #16 的直接读取（`camera-incident-20261212-1812/root-atu.log`），不是 #17。
3. **ELBI 侧带能读 ≠ DBI 一定能读**：驱动每次 DBI 读前都写 ELBI `0x040=1`、`0x0f4=0`（`pci-exynos7420.c:218-229`），说明软件上存在「ELBI 握手→DBI 可访问」的依赖；ELBI 读通路正常并不等于该握手在故障时仍生效。这一点把「DBI 访问握手失效」列为与「DBI 从机失效」并列的候选。

---

## 1. 源码中的访问路径

### 1.1 地址空间与角色

| 名称 | 物理地址 / 长度 | 来源 | 角色 |
|---|---|---|---|
| DBI | `0x157b0000` / `0x1000` | `exynos7420-zeroflte.dts:1525-1537`（`reg` 第 1 项，`reg-names` 首项 `dbi`）；`/proc/iomem` | DesignWare core 的 Data Bus Interface 寄存器窗口（配置头、端口逻辑、MSI、iATU 都在这里） |
| ELBI | `0x15660000` / `0x1000` | 同上（`elbi`） | Samsung/DW 侧带接口：中断状态/使能、LTSSM、L1 exit 握手、link 状态 |
| config 窗口 | `0x1c000000` / `0x1000` | 同上（`config`）；`/proc/iomem` 显示 `157b0000.pcie config` | 主机 CPU 侧用来发 CFG0/CFG1 TLP 的出站窗口（`pp->cfg0_base`，`pcie-designware-host.c:514-538`） |
| ranges 内存窗口 | `0x1c011000`..`0x1ffffffe` | DT `ranges`（`exynos7420-zeroflte.dts:1546`）；启动日志 `MEM 0x001c011000..0x001ffffffe -> 0x001c011000` | PCIe MEM 窗口，由 iATU 出站窗口 1 映射（`pcie-designware-host.c:868-962`，配置访问专用窗口 0 除外） |

- 驱动 `dw_pcie_iatu_detect()`（`pcie-designware.c:936-980`）从 DBI `0x900` 读到非全 1，所以采用传统 viewport iATU：`atu_base = dbi_base + 0x904`，`iATU: unroll F, 3 ob, 5 ib, align 4K, limit 4G`（#17 启动日志 3.019 s）。DT 没有单独的 `atu` 资源，ATU 寄存器就嵌在 DBI 窗口里：选择器在 `dbi+0x900`，各窗口寄存器在 `dbi+0x904..0x92b`（`pcie-designware.h:202-223`）。
- `config` 资源起始 0x1c000000 只有 4 KiB 对齐、未达 256 MiB ECAM 对齐，`dw_pcie_ecam_enabled()` 返回 false（`pcie-designware-host.c:480-509`），所以**不走 ECAM**，走「每次配置访问重新编程 iATU 窗口 0 + 读 cfg0 窗口」的旧机制。

### 1.2 根端口 own config：直接读 DBI

调用链（#17 及当前源码一致）：

```
/sys/bus/pci/devices/0000:00:00.0/config  read
  → pci_read_config() / pci_user_read_config_dword()            (drivers/pci/pci-sysfs.c:707-780, drivers/pci/access.c:228-250)
  → pci_bus_read_config_dword() → bus->ops->read
  → exynos7420_pci_ops.read = exynos7420_pcie_rd_own_conf()     (pci-exynos7420.c:260-271)
  → dw_pcie_read_dbi()                                          (pcie-designware.c:389-403)
  → pci->ops->read_dbi = exynos7420_pcie_read_dbi()             (pci-exynos7420.c:231-245)
      raw_spin_lock_irqsave(&ep->dbi_lock)
      exynos7420_pcie_dbi_prepare(ep, true)  → 写 ELBI 0x040=1, 0x0f4=0
      dw_pcie_read(dbi_base + where, size, &val) → readl()/readw()/readb()
      exynos7420_pcie_dbi_prepare(ep, false) → 写 ELBI 0x0f4=1, 0x040=0
      raw_spin_unlock_irqrestore()
```

要点：

- **不经过 link_up 判断、不经过 ATU**，`exynos7420_pcie_rd_own_conf()` 只检查 `PCI_SLOT(devfn)==0`，然后无条件返回 `PCIBIOS_SUCCESSFUL`（`pci-exynos7420.c:265-270`）。所以根端口 config 的 0xffffffff 直接代表 DBI 窗口读值，与 PCIe 链路状态无关。
- **返回值语义**：`dw_pcie_read()` 只在大小非法或地址未对齐时返回错误（`pcie-designware.c:349-366`），`exynos7420_pcie_read_dbi()` 连它的返回值都没有接（`:240`）。`dw_pcie_read_dbi()` 的 ops 分支直接返回 `ops->read_dbi()` 的 `u32`，没有 `retval` 检查，也没有 ACK/超时/错误日志（`pcie-designware.c:389-403`）。只有非 ops 回落路径在 `dw_pcie_read()` 返回非 0 时才打印 `Read DBI address failed`（对齐错误才可能触发）。
- **用户态看到的全 1**：`pci_user_read_config_dword()` 先令 `data = -1`，总线操作返回错误时 `PCI_SET_ERROR_RESPONSE(val)` 置全 1（`access.c:228-250`）。所以「请求报错」和「成功读到 ffffffff」在 sysfs 字节里同形；0007 的 `cfg_id.status` 字段才能区分（见 §1.4）。
- **注意**：`/sys/bus/pci/devices/.../vendor`、`device` 等属性读的是 `pdev->vendor` 缓存，未发起配置访问（`pci-sysfs.c:41-57`），不足以充当 DBI 存活探针；必须读 `config` 文件。
- **`dbi_lock`**：raw spinlock 只在单次 DBI 事务的几微秒内持有，IRQ 上下文里 `exynos7420_pcie_irq_handler → dw_handle_msi_irq → dw_pcie_readl_dbi` 也走同一把锁（`pci-exynos7420.c:552-591`）。若有持锁者卡死，其他 CPU 会在锁上自旋、系统表现为挂起/lockup，而不会干净地返回全 1。故障 #17 的 DBI 读耗时 2.084 µs，说明当时锁是通的。

### 1.3 端点 config：先经 DBI 编程 ATU，再读 config 窗口

调用链：

```
/sys/bus/pci/devices/0000:01:00.0/config  read  (bus->number == 1)
  → pci_generic_config_read()
      addr = bus->ops->map_bus(bus, devfn, where) → dw_pcie_other_conf_map_bus()   (pcie-designware-host.c:730-768)
         ① if (!dw_pcie_link_up(pci)) return NULL;      ← 读 ELBI 0x074 低 5 位判定 0x0d..0x15（pci-exynos7420.c:295-303）
         ② dw_pcie_prog_outbound_atu()                  ← 经 DBI 写 ATU 控制字/地址，再轮询 DBI 读 ATU_REGION_CTRL2
         ③ return pp->va_cfg0_base + where (0x1c000000 映射)
      readl(addr)  ← AXI 读 config 窗口 → 控制器 iATU 转成 CFG TLP → PCIe 链路 → 端点
  → dw_pcie_rd_other_conf()（处理共享 I/O 窗口，pcie-designware-host.c:770-794）
```

- **ATU 窗口 0 是配置访问专用**，每次端点 config 访问都重新编程；MEM 窗口从索引 1 开始（`pcie-designware-host.c:892-962`）。`dw_pcie_prog_outbound_atu()` 先写 `LOWER_BASE/UPPER_BASE/LIMIT/LOWER_TARGET/UPPER_TARGET/CTRL1/CTRL2`，然后轮询 `CTRL2 & ATU_ENABLE`，最多 `LINK_WAIT_MAX_IATU_RETRIES=5` 次、每次 `mdelay(9)`（`pcie-designware.c:533-610`；`pcie-designware.h:70-71,202-223`）。
- **全 1 会伪装成 ATU 已使能**：轮询条件只看 `val & BIT(31)`，`0xffffffff` 直接满足，于是读 DBI 全 1 时旧代码会当作 ATU 就绪立刻返回，继续读 config 窗口。`0005` 补丁为 zeroflte ch1 设置 `CHECK_CFG_ATU`，在 CFG0/CFG1 类型下若 `ATU_REGION_CTRL2 == U32_MAX` 就打印一次 `Config iATU control read all ones, skipping access` 并返回 `-EIO`（`patches/peripheral/0005-g9209-wifi-config-atu.patch:8-10,17-33`）。#17 日志里没有这条打印（因为根口失败后已跳过下游访问）。
- **结论**：端点 config 全 1 至少包含两类不同来源：
  1. `map_bus` 返回 NULL（ELBI 判 link down，或 0005 判定 ATU 控制字全 1）→ `pci_generic_config_read` 返回 `PCIBIOS_DEVICE_NOT_FOUND`（134），用户态仍见全 1；
  2. `map_bus` 成功，但 `readl(va_cfg0_base+where)` 本身读回全 1（ATU 未正确配置、链路/端点无响应、config 窗口从机不响应等）。
  0007 的 `cfg_id.status` 正是用来区分这两种（§1.4）。
- **两条「路径」并不独立**：根口 config 依赖 DBI 读；端点 config 依赖 DBI 写/读 ATU + ELBI link_up + config 窗口 + PCIe 链路 + 端点。DBI 全 1 可以单独解释两者同时全 1，所以「同窗口两条路径都死 ⇒ 更宽的 AXI/ATU 也死」这个推理不成立。

### 1.4 0005 / 0006 / 0007 各自改了什么

| 补丁 | 内容 | 对 #17 的可用信息 |
|---|---|---|
| `0005-g9209-wifi-config-atu.patch` | 在 probe 里对 zeroflte ch1 置 `CHECK_CFG_ATU`；`dw_pcie_prog_outbound_atu()` 读 CFG0/CFG1 的 `ATU_REGION_CTRL2` 遇到全 1 时返回 `-EIO`，避免把死 DBI 当作 ATU 已使能继续下游读 | #17 含此补丁；日志无 `Config iATU control read all ones`，因为故障后未再访问端点。 |
| `0006-g9209-wifi-dbi-history.patch` | `exynos7420_pcie_read_dbi()` 在持 `dbi_lock` 期间对 3 个被监视读采样：`dbi_base` 的 `PCI_VENDOR_ID`（0x000）、`PCIE_MSI_INTR0_STATUS`（0x830），以及传统 viewport 的 `ATU_REGION_CTRL2`（仅 `size==4`、`!IATU_UNROLL`、`base==atu_base==dbi+0x904`）。每个监视点只保存 3 个采样：**最后一个非全 1 的 before、第一次全 1 的 ones、ones 之后的第一个非全 1 的 after**；`ones` 一旦记录不再覆盖。sysfs 属性 `wifi_dbi_history` 在锁内复制缓存，**不发起任何硬件事务**（`:55-73,84-94,114-124,164-173`）。 | 它**不是完整时间序列**，只是 3 个寄存器的边沿缓存。`dbi.json` 是启动后 21344.639 s 对该 sysfs 缓存的一次转储，内含：`id` before `a574144d`（end 3375.154576636 s）、ones `ffffffff`（start 6586.200469438, end 6586.200471522 s）；`atu` before `80000000`（end 3375.154720013 s）、无 ones；`msi` before `00000004`（end 6539.486153716 s）、无 ones；三个 after 全空。 |
| `0007-g9209-wifi-cfg-waits.patch` | `dw_pcie_prog_outbound_atu()` 每次 mdelay 后对 CFG0 类型递增 `pci->cfg0_waits`；`dw_pcie_rd_other_conf()` 外包一层 `dw_pcie_read_cfg_id()`，只对 bus 1、devfn 0、where=0、size=4 的读取记录 `start/end/waits/status/value`。`pci_generic_config_read` 返回非 0 时 `value` 记为 `U32_MAX`。每个控制点保存：`prev`（最后一次成功且非全 1）、`wait`（最后一次 waits>0）、`bad`（第一次 status≠0 或 value==U32_MAX），`bad` 记录后冻结（`patches/peripheral/0007-...patch:41-49,72-91,122-138,161-164`）。 | `cfg.json`：`prev 3375154679596 3375154722554 0 0 43e914e4`（start 3375.154679596 s → end 3375.154722554 s，waits=0，status=0，端点 ID 正常）；`wait`、`bad` 全空。说明最后一次端点 config 读发生在 3375.154723 s，当时 ATU 立即就绪、无等待、读值正常。**#17 故障期间没有端点 config 采样**，所以 `bad` 为空不代表端点正常，只代表脚本在根口失败后跳过了端点。 |

---

## 2. 证据列表（带出处）

### E1. #17 启动健康、故障窗口日志

- 启动（`wifi-incident-20261213-1806/kernel.jsonl.gz`）：
  - t=3.014–3.036 s：`exynos7420-pcie 157b0000.pcie: iATU: unroll F, 3 ob, 5 ib...`、`ch1 starting LTSSM`、`PCIe Gen.1 x1 link up`、`pci 0000:00:00.0: [144d:a574] ... Root Port`、`pci 0000:01:00.0: [14e4:43e9] ... Endpoint`、`exynos7420 PCIe host ready`。
  - t=6544.032 s：首条 `brcmf_msgbuf_query_dcmd: Timeout on response for query command`；t=6544.033 s：`BRCMF_C_GET_ASSOCLIST failed, err=-5`；之后每 6 s 重复至 6600 s 之后。
  - t=6586.208 s：`exynos7420-pcie 157b0000.pcie: Wi-Fi loss ELBI special=0x2003c en_special=0x1 pulse=0x100 level=0x18 link=0x3b01f11 dstate=0x0`
  - t=6586.209 s：`Wi-Fi root ID all ones pmu=0x1 qch=0x1 ac=0xffffffff pc=0xffffffff sclk=0xffffffff/0xffffffff/0xffffffff`
  - 6543–6600 s 窗口内没有 `DBI`/`ATU`/`Config iATU` 相关打印，没有显式 `0xffffffff` 的 root 日志（全 1 是驱动判断后打印的 `all ones` 文案）。
- 故障窗与上一启动 `previous-kernel.jsonl.gz` 中 `SError|external abort|synchronous external|Unhandled fault|Internal error|Oops|kernel BUG|Unable to handle|Call trace|hung task|soft lockup` 匹配仅 8 条，全部是启动期命令行的 `rcu_cpu_stall_suppress`/`ramoops` 文本；没有总线异常/Oops。注意 cmdline 带 `rcu_cpu_stall_suppress=1`，RCU stall 检测被抑制。

### E2. #17 的 DBI 边沿缓存（`dbi.json`）

`wifi-incident-20261213-1806/dbi.json`（启动后 `startNs=21344639145571` 读取，`boot=be39aa50...`）：

```
data:
id  3375154574469 3375154576636 a574144d 6586200469438 6586200471522 0 0 00000000
atu 3375154718013 3375154720013 80000000 0 0 0 0 00000000
msi 6539486151549 6539486153716 00000004 0 0 0 0 00000000
```

- 字段顺序（按 0006 `exynos7420_dbi_emit()`：`name before.start before.end before.value ones.start ones.end after.start after.end after.value`）。
- 含义：根口`0x000` 最后一次正常读 `0xa574144d` 结束于 **3375.154576636 s**，首次全 1 读 `0xffffffff` 起止 **6586.200469438–6586.200471522 s**（耗时 **2084 ns**），此后再无恢复正常（after 全空）。
- **`msi` 记录是本次新发现的关键**：`0x830` 最后一次成功读 `0x00000004` 起止 **6539.486151549–6539.486153716 s**（耗时 2167 ns）；这是 DBI 读路径在 6539.486 s 仍然可用的直接证据。此前 `3375.154577 s` 的「根 ID 最后成功」只是根口 ID 被采样的最后时刻，并不是 DBI 最后可用时刻。
- `atu` 记录：`ATU_REGION_CTRL2` 最后一次成功读 `0x80000000` 结束于 3375.154720013 s（耗时 2000 ns）；没有全 1 样本（因为其后没有经过 ATU 的读取发生）。
- 对比健康 #18（同一 sysfs 属性，见 E8）：`id` before `a574144d` 结束 1779.687533795 s（2334 ns）；`atu` `80000000` 结束 1779.692517770 s；`msi` `00000004` 结束 1779.716628306 s（2084 ns）；无 ones。故障前的三类值与健康完全相同。

### E3. #17 的端点 CFG 缓存与「故障时无端点读值」

- `wifi-incident-20261213-1806/cfg.json`：`prev 3375154679596 3375154722554 0 0 43e914e4`；`wait 0 0 0 0 00000000`；`bad 0 0 0 0 00000000`。即最后一次 bus1/dev0 的 4 字节 ID 读发生在 3375.154679596–3375.154722554 s（waits=0, status=0, 值 `43e914e4`），之后就再没有端点 ID 读。
- `wifi-incident-20261213-1806/SM-G9209-WiFi失联与连接状态滞后-20261213.md:29`：「脚本在根口读取失败时跳过下游设备，本次没有故障时端点 ID 读值，也没有证据表明配置窗口等待触发了这次故障。」
- `order.json`：`"ep": {"state": "unobserved"}`、`"rp": {"state": "unobserved"}`；`"dbi-id": {"state": "observed-ones"}`，`"dbi-msi": {"state": "no-ones"}`，`"dbi-atu": {"state": "no-ones"}`，`"cfg-id": {"state": "no-bad-sample"}`。
- 结论：#17 的端点 config 在故障态没有被读取；不可把「根口与端点都全 1」当作 #17 的事实。

### E4. #16 的 DBI 多偏移全 1 直接证据（`camera-incident-20261212-1812/root-atu.log`）

#16（boot `0beefccc-f9db-4bb1-a0ca-71a186825d25`）在 Wi-Fi 故障稳态下，用 sysfs `pread` 直接读根端口 config 的 3 个 DBI 偏移（脚本 `dbi-read.py`，只读，未触碰选择器、未发起下游事务）：

| 根端口 config 偏移 | 对应 DBI 寄存器 | 读值 | 耗时 |
|---|---|---|---|
| 0x000 | 厂商/设备 ID | `ffffffff` | 56 µs |
| 0x900 | IATU 选择器 | `ffffffff` | 18 µs |
| 0x908 | 当前窗口控制字 2 | `ffffffff` | 14 µs |

同一时刻侧带：`link=55328529 (0x034c5f11, 低5位=0x11)`、`special=0x2003c`、`enSpecial=1`、`pulse=0x100`、`level=0x18`、`enLevel=2`、`pmu=1`、`qch=1`、5 个门控字全 `ffffffff`、`dstate=0`、`start=1`、`exitL1=0`、`l1Mode=1`、`resetDisable=1`、`awMisc=0`、`arMisc=0`（同文件 JSON sideband 行）。

- 这组三偏移同时全 1，且它们在健康 #18 上的值分别是 `a574144d`、`00000000`、`80000000`（E8），说明全 1 是 DBI 从机整体无响应/默认响应，而非各真实寄存器内容。
- 端点 config 全 1 的旧证据（`docs/WiFi第二次失联-静默断链取证-20261211.md:421,600-625`；`docs/WiFi失步诊断-子代理报告-20261211.md:299`）与根 DBI 全 1 同时出现，但按 §1.3 的分析，端点全 1 可由 DBI 失效直接解释，不足以独立证明 ATU/链路/端点数据通路。

### E5. 读延迟与无异常响应

- #17 故障态 DBI 读（`dbi.json`）：`0x000` 2084 ns；`msi 0x830` 最后一次正常读 2167 ns。
- 健康 #18（本次 200 次循环只读）：sysfs `config` 读 0x000 中位 5 µs（min 5, max 27）；`/dev/mem` 直接读 DBI 中位 1 µs（min 1, max 7）。
- #16 故障态 sysfs 读：14–56 µs；与健康同路径同量级。所有故障读都迅速完成，没有 `SError`/hang 迹象。
- 注意：#17 的 2084 ns 与健康 #18 的 2334 ns 是驱动内 `ktime_get_ns` 包围的耗时，可公平比较；#16 的 µs 级数值包含用户态 sysfs 开销，仅作数量级参考。

### E6. ELBI 寄存器全表（故障 #17 vs 健康 #18）

来源：故障值来自 `0004` 的 `Wi-Fi loss ELBI ...` 日志（`side.jsonl`/`tune.log` 为同一现场）；健康值来自 2026-12-14 13:03–13:08 UTC 对 #18 的 `/dev/mem` 只读采样，以及 #17 同内核更早健康启动的 `side-comparison.json`（special=0x60000, enSpecial=0, pulse=0, level=0x18, enLevel=2, ltssm=0x11）。

| 偏移 | 名称（驱动宏） | 用途 | 故障 #17 | 健康 #18 |
|---|---|---|---|---|
| 0x000 | IRQ_PULSE | 边沿中断状态（W1C） | `0x00000100` | `0x00000000` |
| 0x004 | IRQ_LEVEL | 电平中断状态（W1C）；bit1=MSI pending | `0x00000018` | `0x00000018` |
| 0x008 | IRQ_SPECIAL | 特殊中断状态；bit2=link down | `0x0002003c` | `0x00060000` |
| 0x00c | IRQ_EN_PULSE | 边沿中断使能 | `0x00000000` | `0x00000000` |
| 0x010 | IRQ_EN_LEVEL | 电平中断使能（bit1=MSI, bit4=linkdown） | `0x00000002` | `0x00000002` |
| 0x014 | IRQ_EN_SPECIAL | 特殊中断使能 | `0x00000001` | `0x00000000` |
| 0x018 | SW_WAKE | bit1=BUS_EN | `0x00000004` | `0x00000004` |
| 0x02c | APP_LTSSM_ENABLE | LTSSM 使能 | `0x00000001` | `0x00000001` |
| 0x038 | L1_BUG_FIX_ENABLE | L1 workaround 使能 | `0x00000001` | `0x00000001` |
| 0x040 | APP_REQ_EXIT_L1 | DBI 前 L1 退出请求（软件写） | `0x00000000` | `0x00000000` |
| 0x074 | ELBI_RDLH_LINKUP | link 状态；驱动取低 5 位 | `0x03b01f11`（0004）/`0x03e8fe11`（side） | `0x03d09611` |
| 0x088 | DSTATE | 补丁 0004 加的读值 | `0x00000000` | `0x00000000` |
| 0x0f0 | CORE_RESETN_DISABLE | core reset 控制 | `0x00000001` | `0x00000001` |
| 0x0f4 | APP_REQ_EXIT_L1_MODE | L1 退出模式（软件写） | `0x00000001` | `0x00000001` |
| 0x11c | SLV_AWMISC | sideband misc | `0x00000000` | `0x00000000` |
| 0x120 | SLV_ARMISC | sideband misc | `0x00000000` | `0x00000000` |
| 0x130 | PCS_G_RST | PHY PCS 复位（仅初始化写） | 未采样 | `0x00000000` |
| 0x134 | PMA_INIT_RST | PHY PMA 复位（仅初始化写） | 未采样 | `0x00000000` |

解读：

- 故障时 ELBI 读通路确实活着：`special=0x2003c`、`pulse=0x100`、`link=0x3b01f11`（低 5 位 0x11）、`enLevel=2` 都是非全 1 且有具体含义的值；#16 更是连续 4 次侧带采样稳定。
- `IRQ_LEVEL=0x18`：bit1（MSI pending，驱动 handler 的循环条件 `pending & BIT(1)`，`pci-exynos7420.c:583-586`）为 0；bit3/4 在健康与故障态都置位（未知/固定状态），不足以判为故障位。`IRQ_EN_LEVEL=2` 只使能了 MSI，未使能 bit4 linkdown 通知；`IRQ_SPECIAL` 的 bit2（LINK_DOWN，`pci-exynos7420.c:71-72`）已置位却未产生 IRQ，这与 bit4 没开一致。故障日志中无 `Wi-Fi link monitor`/`PCIe link down event` 打印，也与 #17 未含 0002 补丁、未开 linkdown 通知一致。
- `link=0x03b01f11` 低 5 位 `0x11`（L0），但 `IRQ_SPECIAL` bit2 置位；单次 L0 与「之前曾 link down 且状态被锁存」可以并存，仅凭这两个值尚待排出先后。`link` 高位在不同样本/启动间变化（#16 曾 `0x034c5f11`，#18 `0x03d09611`），其字段含义本树未定义，只用低 5 位。
- `IRQ_EN_SPECIAL` 从启动时驱动写入的 0 变成故障态的 1（`pci-exynos7420.c:660` 写 0，运行期本树无写 0x014 的代码）；来源未知，可能是硬件自更新或采样语义差异。这个异常提醒：ELBI 寄存器读值不完全等于软件最后一次写入值，不足以用「读回健康值」强证明写通路正常。
- 故障态 `awMisc=arMisc=0` 与健康相同；`SLV_*_DBI_ENABLE BIT(21)` 在 7420 的健康态本来就没置位，因此它不是 7420 的 DBI 使能位（该位是 5433 移植注释里的机制，见 `docs/WiFi移植-20261019.md:32`）。

### E7. #17 侧带样本（`side.jsonl` 第 2 行）

`t=21345.092898 s`、`intervalMs=250`、24 个样本、`transitions=0`：
`gic=154900, msi=154900, pmu=1, qch=1, gates 五个字均 4294967295, pulse=256, level=24, special=131132, enPulse=0, enLevel=2, enSpecial=1, wake=4, start=1, l1Fix=1, exitL1=0, link=65601041, dstate=0, resetDisable=1, l1Mode=1, awMisc=0, arMisc=0, ltssm=17, state=sideband`。

### E8. 健康 #18 实时只读基线（方法验证）

时间：2026-12-14 13:03–13:08 UTC；`uname -v = #18 SMP PREEMPT Sun Dec 13 18:18:24 GMT 2026`；`uptime 1775–2025 s`；`/sys/kernel/debug/pci` 不存在（`CONFIG_PCIE_DW_DEBUGFS is not set`，`candidate/config:1711`）。

同一组 DBI 偏移在两条路径上的健康值（sysfs `config` 走驱动的 DBI 舞蹈；`/dev/mem` 直接读 0x157b0000，不触发驱动握手）：

| DBI 偏移 | 含义/备注 | sysfs `config` | `/dev/mem` 直接读 |
|---|---|---|---|
| 0x000 | VID/DID（根端口） | `0xa574144d` | `0xa574144d` |
| 0x004 | 命令/状态 | `0x00100107` | `0x00100107` |
| 0x008 | class/revision | `0x06040001` | `0x06040001` |
| 0x072c | PORT_LINK_DEBUG1，bit4=LINK_UP | `0x08000410` | `0x08000410` |
| 0x0830 | PCIE_MSI_INTR0_STATUS | `0x00000000`（空闲时） | `0x00000000` |
| 0x08f8 | PCIE_VERSION_NUMBER | `0x00000000` | `0x00000000` |
| 0x08fc | PCIE_VERSION_TYPE | `0x00000000` | `0x00000000` |
| 0x0900 | IATU_VIEWPORT | `0x00000000` | `0x00000000` |
| 0x0904 | ATU_REGION_CTRL1（当前窗口 0） | `0x00000104` | `0x00000104` |
| 0x0908 | ATU_REGION_CTRL2（窗口 0） | `0x80000000` | `0x80000000` |
| 0x090c | ATU_LOWER_BASE | `0x1c000000` | `0x1c000000` |
| 0x0914 | ATU_LIMIT | `0x1c000fff` | `0x1c000fff` |
| 0x0918 | ATU_LOWER_TARGET | 未读 | `0x01000000` |
| 0x091c | ATU_UPPER_TARGET | 未读 | `0x00000000` |

另外：

- 直接读 `/dev/mem` 的 `0x1c000000`（使用已编程的 ATU 窗口 0，**不再写 ATU**）得到 16 字节 `e4 14 e9 43 ...`，与 `/sys/bus/pci/devices/0000:01:00.0/config` 前 16 字节、以及 ATU target `0x01000000`（bus 1 / dev 0 / fn 0）一致；即 `0x43e914e4`（BCM4358 端点 ID）。这证明「已编程 ATU→config 窗口→链路→端点」数据通路可用，也验证了 §4 探针的可行性。
- 健康 #18 的 sysfs 属性 `/sys/devices/platform/157b0000.pcie/wifi_dbi_history` 与 `wifi_cfg_history` 存在且可读，内容格式与 #17 的 `dbi.json`/`cfg.json` 一致（见 E2/E3），读取这些属性本身不发起硬件事务。
- 健康 #18 的 `wifi_dbi_history` 转储：`id 1779687531461 1779687533795 a574144d`、`atu 1779692515854 1779692517770 80000000`、`msi 1779716626222 1779716628306 00000004`，无边沿 ones。

---

## 3. 时间线与「哪一层坏了」

### 3.1 可确定的时间线（#17）

| 时刻（monotonic s） | 事件 | 出处 |
|---|---|---|
| 3.014–3.036 | 控制器 probe：iATU 传统 viewport、link up、根口 `144d:a574`、端点 `14e4:43e9` 枚举成功 | `kernel.jsonl.gz`；(sysfs 驱动日志) |
| 3375.154576 | 根口 DBI `0x000` 最后一次有记录的读值 `a574144d`（此前/此后根 ID 采样并非连续，看门狗在健康分支不看 config） | `dbi.json`；`g9209-pcie-samples.py:65-73`（仅在非健康状态调用 `link_state`） |
| 3375.154680–3375.154723 | 最后一次端点 config 读：ATU `CTRL2=0x80000000`、waits=0、读回 `43e914e4` | `cfg.json` + `dbi.json` `atu` 行 |
| **6539.486151–6539.486154** | **最后一次有记录的 DBI 读：`0x830=0x00000004`**（最后一次 MSI 状态读取） | `dbi.json` `msi` 行 |
| 约 6542.03（6544.032 − 2 s） | 首个超时的 `brcmf_msgbuf_query_dcmd` 命令发出时点（`MSGBUF_IOCTL_RESP_TIMEOUT=2000 ms`，`msgbuf.c:28,478-512`） | 推算 |
| 6544.032 | 首条 `Timeout on response for query command` 打印 | `kernel.jsonl.gz` |
| 6586.200469–6586.200472 | 首次读到根口 DBI `0x000=ffffffff`，耗时 2084 ns | `dbi.json` `id` 行 |
| 6586.208–6586.209 | 同一次故障检测里驱动读 ELBI/门控并打印 `Wi-Fi loss ELBI ...`、`Wi-Fi root ID all ones ...` | `kernel.jsonl.gz` |
| 21344.639 | 事后转储 `wifi_dbi_history`（只读缓存，无硬件事务） | `dbi.json` `startNs/doneNs` |
| 21345.09+ | 侧带采样：`gic=msi=154900`、ELBI 稳定、24 个样本 0 跳变 | `side.jsonl` |

### 3.2 新结论：DBI 失效时间窗

- 直接观测把 DBI 窗口失效时间限制为：**最后一次成功 DBI 读（6539.486153716 s）之后，首次全 1 读（6586.200469438 s）之时或之前**，即 `(6539.486154, 6586.200469]`。
- 首次固件超时的命令发出时刻约 6542.03 s，落在该区间内；因此 **DBI 失效可以早于、同时于或晚于 Wi-Fi 命令/中断失效**，现有数据尚待排出先后。
- 之前报告里「根 ID 最后成功 3375.15 s」只是根 ID 被读取的最后时刻：恢复看门狗在 `carrier=1/NM=100/有 IP/无错误增长` 的健康分支提前退出，根本不读 `config`（`device-config/wifi-recover.sh:118-124`），所以 3375→6586 的空白不是「DBI 坏了」。`msi` 记录补上了 6539.486 s 的 DBI 活体证据。
- **对 lead 假设的支持**：DBI 是控制器本地寄存器接口，不经 PCIe 链路；它在 ELBI 可读的同时读回全 1，说明故障至少发生在控制器核心/包装层内部，不是「CPU 调度慢」或「外设整体掉电」。在 2 µs 内返回全 1 又排除了总线被锁死/超时挂起。
- **对 lead 假设的反驳/限定**：①「端点 config 也全 1」在 #17 未发生，不足以作为第二独立证据；②即使端点全 1 来自 #16，端点 config 依赖 DBI，尚不足以把故障外推到 AXI/ATU 数据面；③EBLI 能读说明 Samsung 侧带块/其访问时钟活着，但不保证 DWC core 的 DBI slave 时钟、复位或 L1-exit 握手活着；④「DBI 先失效导致 IRQ 冻结」没有被时序数据证实，只能确认两者都发生在 6539.49–6586.20 s 这个区间附近。

### 3.3 「ELBI 活、DBI 全 1」对应哪一层

本树没有 SoC AXI 互联矩阵或 DBI 错误响应寄存器资料，以下按可证伪程度分层：

1. **已排除**：整个 157b0000 控制器电源域掉电、CMU_FSYS1 的 5 个门控字对应位被清（D 轴已证）、AP→0x15660000 窗口访问失败（实际 ELBI 可读）、DBI 读因 `dbi_lock` 阻塞。依据：E6/E7/E5 与 D 报告。
2. **仍在候选**：
   - (a) DWC core 的 DBI 从机端口本身不响应：其 AXI/APB 从口被隔离、其时钟（与 ELBI 不同的 core/ACLK 分支）停了、或 core 处于内部复位态；此时从机/桥返回全 1。
   - (b) ELBI 到 DBI 的 L1-exit 握手失效：`exynos7420_pcie_dbi_prepare()` 写的 ELBI `0x040/0x0f4` 未生效、core 停在低功耗状态，导致后续 DBI 访问无响应。ELBI 读正常、写回值看似正常，都不足以证明写生效（且 `IRQ_EN_SPECIAL` 从 0 变 1 显示 ELBI 状态读值并不完全由软件写决定）。
   - (c) 控制器内部更深的数据通路（ATU/链接）同时失效：ELBI 报告低 5 位 L0，但单点读数尚不足以证明整条 ATU→PCIe 数据通路仍好；#17 没有读 `0x1c000000` 窗口，尚待判断。
3. **只读手段可区分 (a)/(b)/(c) 的部分**：
   - 直接 `/dev/mem` 读 DBI（绕过驱动的 ELBI 握手写）vs sysfs `config` 读（带握手写）对比：若前者正常、后者全 1 → 指向握手路径；若两者都全 1 → DBI 从机或其时钟/复位（而不仅是软件握手写）更可疑，但仍与「core 必须退出 L1 才能读 DBI」不可区分。
   - 读 `0x1c000000` 已编程 config 窗口（不再写 ATU）：若它仍返回端点 ID `43e914e4`（同时 DBI `0x918=0x01000000`），则 ATU/链路/端点数据通路仍活，故障只在 DBI 寄存器访问/从机侧；若它也全 1，则 ATU 数据通路/链路/端点/ATU 内容至少有一项坏，需结合 ELBI 状态进一步分。
   - 多偏移一致性：若 0x000/0x008/0x72c/0x8f8/0x900/0x908 等所有 DBI 偏移都精确读回 `ffffffff`，是「整条 DBI 端口无响应/默认从机」的签名，而不是各寄存器真实值（它们健康值两两不同，不可能同时为全 1）。
   - 读时延：若仍 ~2 µs，说明返回是即时的默认响应，不是总线挂起。
   - (a) 与 (b) 的彻底区分需要写读回实验（见 §4.3，本阶段未执行）或 SoC 数据手册中的 DBI/AXI 错误状态位；本树源码没有这种状态寄存器。

### 3.4 对「哪一层坏」的最终表述

现有证据能支持的最强结论是：**在 6539.49–6586.20 s 之间，控制器 157b0000 的 DBI 寄存器窗口进入了「快速返回全 1」状态，而同一控制器的 ELBI 侧带、CMU_FSYS1 门控字和 qch/pmu 仍可读且为健康值。** 这把范围缩小到 DWC 控制器核心的 DBI 访问从口/其时钟复位/L1-exit 握手（或者由上游时钟瞬态导致的同一效果），但现有数据尚待判断 DBI 失效是否早于 Wi-Fi 中断冻结，也尚待判断 ATU/PCIe 数据面是否同时失效。F/G 轴的控制器核心上游时钟或 PHY 参考时钟异常也能产生这一签名，H 轴不独立排除它们。

---

## 4. 只读控制变量实验方案

### 4.1 H-E1：DBI 窗口存活的双路径判定（只读）

- **要证伪的假设**：故障时「DBI 从机无响应」与「已编程的 ATU/config 窗口数据通路也坏」是同一层失效；或者「只是驱动 ELBI 握手写失效」。
- **变量**：访问路径 `path` = `sysfs-config`（内核 `exynos7420_pcie_read_dbi`：写 ELBI 0x040/0x0f4 + 读 DBI） vs `devmem`（用户态 `/dev/mem` 的 `PROT_READ` 直接读 DBI，不触发任何写）；`state` = 健康（#18 现状/故障前） vs 自然故障态。其余变量（CPU、频率、间隔、偏移集合）固定。
- **对照**：健康 #18 单次采样先做基线；再在健康运行期做 10 次单次采样确认稳定（已完成一次等价采样，见 E8）。
- **观测**：14 个 DBI 偏移（0x000,0x004,0x008,0x72c,0x830,0x8f8,0x8fc,0x900,0x904,0x908,0x90c,0x914,0x918,0x91c）在两条路径的 32 位值、每次耗时；`0x1c000000` config 窗口 dword（不再写 ATU）；ELBI 0x000/0x004/0x008/0x014/0x010/0x074/0x088/0x02c/0x040/0x0f4；`/proc/interrupts` 的 IRQ47/58 计数。
- **执行时机**：故障何时复现尚无控制手段，所以作为「故障时一次性人工只读快照」+ 可选低频循环（见 H-E2）执行；不增加压力。每次只做只读访问，默认单次采样；循环模式间隔 ≥1 s。
- **判据表**：

| `sysfs-config` 读 DBI | `devmem` 读 DBI | `0x1c000000` config 窗口 | 结论（可证伪） |
|---|---|---|---|
| 已知健康常量（如 0x000=a574144d、0x908=80000000） | 同左 | 43e914e4 | DBI 与 ATU/链路/端点全活 → 故障不在 H 轴（或不在此时刻） |
| 全 1 | 全 1 | 43e914e4 | **DBI 寄存器访问通路失效，而 ATU→链路→端点数据通路仍活**：支持 (a)/(b)，反驳「core 数据面整体死」 |
| 全 1 | 全 1 | 全 1（且 0x918=0x01000000） | DBI 与 config 数据通路都不可读：ATU 未配置/被破坏、链路/端点或 core 数据面也坏；H 轴结论保持未定，需结合 ELBI 与 F/G |
| 全 1 | 健康常量 | 任意 | 仅驱动侧带握手路径异常（软件写 ELBI 后 core 反而读不到），指向 `dbi_prepare`/ELBI 写通路 |
| 健康常量 | 全 1 | 任意 | 与故障模式不符（或需要握手才能读），记录异常 |
| 所有偏移统一全 1 且耗时 ~2 µs | 同左 | 全 1 | 「整条 DBI 端口无响应/默认从机」签名，非真实寄存器值，排除 dbi_lock 阻塞与总线挂死 |

  判据成立要求：故障时 DBI 读不是阻塞/超时；若某次读出现异常返回/挂起，立即停止该路径并记录，不重复。
- **可复现脚本**（保存为宿主机 `~/h_dbi_probe.py`，通过 `ssh ... 'python3 -' < h_dbi_probe.py` 运行；在手机上不落文件；全脚本只有 `open(..., "rb")`、`os.pread`、`mmap(PROT_READ)`）：

```python
#!/usr/bin/env python3
# 只读：未对 PCI config 或任何 MMIO 寄存器执行写入。--interval 0 为单次采样。
import argparse, json, mmap, os, struct, time
from pathlib import Path
DBI, ELBI, CFGW = 0x157b0000, 0x15660000, 0x1c000000
DBI_OFFS = [0x000,0x004,0x008,0x72c,0x830,0x8f8,0x8fc,0x900,0x904,0x908,0x90c,0x914,0x918,0x91c]
ELBI_OFFS = {"pulse":0x000,"level":0x004,"special":0x008,"enPulse":0x00c,"enLevel":0x010,
             "enSpecial":0x014,"wake":0x018,"start":0x02c,"l1Fix":0x038,"exitL1":0x040,
             "link":0x074,"dstate":0x088,"resetDisable":0x0f0,"l1Mode":0x0f4,
             "awMisc":0x11c,"arMisc":0x120}
def rd32(page, off):
    t = time.monotonic_ns()
    v = struct.unpack_from("<I", page, off)[0]
    return v, time.monotonic_ns() - t
def irqcounts():
    out = {}
    rows = Path("/proc/interrupts").read_text().splitlines()
    if not rows:
        return out
    cpus = len(rows[0].split())
    for line in rows[1:]:
        f = line.split()
        if len(f) < cpus + 3:
            continue
        total = sum(int(x) for x in f[1:1 + cpus])
        rest = " ".join(f[1 + cpus:])
        if "DW-PCI-MSI-0000:01:00.0" in rest and "brcmf" in rest:
            out["irq58"] = total
        if "exynos7420-pcie" in rest and "237" in rest:
            out["irq47"] = total
    return out
def sample(cfgfd, pages):
    row = {"t": round(time.monotonic(), 9), **irqcounts()}
    d, dl = {}, {}
    for off in DBI_OFFS:
        v, dt = rd32(pages["dbi"], off)
        d[f"{off:03x}"] = f"{v:08x}"; dl[f"{off:03x}"] = dt
    row["dbi_devmem"] = d; row["dbi_devmem_ns"] = dl
    s, sl = {}, {}
    for off in DBI_OFFS:
        t = time.monotonic_ns()
        try:
            b = os.pread(cfgfd.fileno(), 4, off)
            v = f"{struct.unpack('<I', b)[0]:08x}" if len(b) == 4 else "short"
        except OSError as e:
            v = f"errno-{e.errno}"
        s[f"{off:03x}"] = v; sl[f"{off:03x}"] = time.monotonic_ns() - t
    row["dbi_sysfs"] = s; row["dbi_sysfs_ns"] = sl
    v, dt = rd32(pages["cfg"], 0)
    row["cfgwin0"] = f"{v:08x}"; row["cfgwin0_ns"] = dt
    row["elbi"] = {k: f"{rd32(pages['elbi'], o)[0]:08x}" for k, o in ELBI_OFFS.items()}
    return row
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=0.0)
    ap.add_argument("--seconds", type=float, default=0.0)
    a = ap.parse_args()
    mem = open("/dev/mem", "rb", buffering=0)
    pages = {n: mmap.mmap(mem.fileno(), 4096, flags=mmap.MAP_SHARED,
                          prot=mmap.PROT_READ, offset=base)
             for n, base in (("dbi", DBI), ("elbi", ELBI), ("cfg", CFGW))}
    cfgfd = open("/sys/bus/pci/devices/0000:00:00.0/config", "rb", buffering=0)
    start = time.monotonic()
    while True:
        print(json.dumps(sample(cfgfd, pages), separators=(",", ":")), flush=True)
        if not a.interval:
            break
        if a.seconds and time.monotonic() - start >= a.seconds:
            break
        time.sleep(a.interval)
main()
```

  运行示例（宿主机侧只落日志，不在手机落文件）：
  ```sh
  ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@192.168.5.34 \
    'python3 -' < h_dbi_probe.py | tee h-dbi-proof-$(date -u +%Y%m%dT%H%M%SZ).jsonl
  ```
  注意：`config` 路径按设计会触发驱动写 ELBI（每次读 4 次写：prepare on/off）；若担心增加活动，优先在故障确认后的单次快照使用，不要以毫秒级频率循环。
- **耗时/样本量**：单次 <1 s；若故障复现，至少取故障瞬间 1 次 + 故障确认后 1 次，共 2 次一致的快照即可判定；健康基线 10 次。无需改变任何系统设置，无需回滚。

### 4.2 H-E2：自然故障瞬间的扩展抓取与先后排序（只读）

- **目标**：补上 #17 缺少的 DBI 多偏移、config 窗口、ELBI、IRQ 时序证据，并判定「DBI 全 1」与「首条 brcmf 超时 / IRQ47+58 冻结」的先后。
- **变量**：时间（健康段 vs 故障发生前后）；固定同一组只读探针（§4.1 脚本的 `--interval 1 --seconds 86400` 输出 + 现有缓存属性），不加任何写操作。对照：同一 boot 的健康段（启动后至故障前）作为自身对照；以及 #17/#18 历史数据作为跨启动对照。
- **观测/执行**：
  1. 用 H-E1 脚本以 `--interval 1 --seconds 86400` 经 SSH 运行，stdout 重定向到宿主机文件（手机侧无日志文件、服务保持原样）。
  2. 同时每分钟只读抓 `/sys/devices/platform/157b0000.pcie/wifi_dbi_history` 与 `wifi_cfg_history`（这两个属性在锁内拷贝缓存，无硬件事务；见 0006 注释 `:114-117`）。
  3. 故障发生（`/proc/interrupts` 的 IRQ47/58 在 >2 s 不增长，或 `brcmf_msgbuf_query_dcmd: Timeout on response` 首次出现）时，立即执行 H-E1 单次快照，并记录 journal/kmsg 接收时间、`summary.json` 风格字段、dmesg 尾部、`/proc/irq/47,58/spurious`。
  4. 若脚本循环模式因断线中止，保留已有 stdout 文件即可；手机重启后重新以单次快照记录基线。
- **故障瞬间扩展抓取清单（全部只读）**：
  - **DBI（`/dev/mem` 直接与 sysfs config 双路径）**：0x000 VID/DID、0x004 CMD/ST、0x008 class/rev、0x72c PORT_LINK_DEBUG1（bit4 link up、bit29 training）、0x728 PORT_LINK_DEBUG0（低 6 位 DBI LTSSM）、0x80c LINK_WIDTH_SPEED_CTRL、0x820/0x824 MSI addr lo/hi、0x828 MSI enable、0x82c MSI mask、0x830 MSI status、0x8bc MISC_CONTROL_1、0x8f8/0x8fc version、0x900 IATU viewport、0x904..0x920 当前窗口的 CTRL1/CTRL2/LOWER_BASE/UPPER_BASE/LIMIT/LOWER_TARGET/UPPER_TARGET/UPPER_LIMIT。
  - **对应 config 偏移**（根口 config 头 + AER/PME/PM 能力状态，读 DBI 的 config 区域）：0x000、0x008、0x070（PM cap）、0x0b0/0x0c0 附近 PM/AER 位置以 `lspci -vv` 的 caps 为准；重点记录 `LnkCtl/LnkSta`（ASPM 和 link training 状态）。若 DBI 全 1，这些值也全 1，标记为不可读。
  - **已编程 config 窗口**：`/dev/mem` 读 0x1c000000 的 dword（以及同页 0x1c000000+0..0xf）——只发起一次 CFG TLP，未对 ATU 写入；配合 0x918 的 BDF 记录解释。若 0005/0007 已把 ATU 配置破坏，这次读会返回全 1，需在判定中注明。
  - **ELBI 18 个偏移**（§E6 表）+ 记录每次读的起止时间。
  - **旁证**：`/proc/interrupts`（47/48/58/81/85）、`/proc/irq/47,58/spurious`、`/sys/bus/pci/devices/0000:01:00.0/power_state`、两设备 `power/runtime_status`、`/proc/iomem` 摘录、`/proc/cmdline`；`wifi_dbi_history`/`wifi_cfg_history`（被动）；`dmesg`/journal 尾部。
  - 明确**不新增**：对 `/sys` 的写入、PCI config 写入、ATU 选择器写入（会破坏已编程窗口）、unbind/bind、模块加载、服务重启。
- **判据（可证伪）**：
  - 若记录到「首条 `Timeout` 或 IRQ 最后一次增长」早于「首次 DBI 全 1」，并且 DBI 在两者之间仍能读出健康常量 → 「DBI/AXI 先失效导致 IRQ 冻结」被反驳（IRQ 冻结先于 DBI 异常）。
  - 若首次 DBI 全 1 早于首条 `Timeout` 且 DBI 在故障前最后一次成功采样距首次全 1 很近 → 支持 DBI 先失效（仍需排除两者由同一上游事件在同一采样间隙同时触发）。
  - 若 `cfgwin0` 在 DBI 全 1 时仍返回 `43e914e4`，而 DBI 全 1 → 支持「DBI 寄存器访问从口/握手失效，ATU+链路+端点仍活」；若 `cfgwin0` 也全 1 → 「core 数据通路与 DBI 一起失效」，支持更广的控制器核心/上游问题。
  - 若所有 DBI 偏移统一全 1 且每次耗时 ≤ 10 µs → 排除总线挂起、锁阻塞；若某次读阻塞或产生异常，改记「总线无响应」分支，不重复触发。
- **样本/时长**：一次自然故障即可给出时序；要统计可重复性，建议记录至少 2 次自然故障（按历史中位故障时间 0.5–2 h 估计，观察 24 h 可不加压捕获 1–3 次）。仅被动观察，不主动制造负载。
- **回滚**：无设备侧改动；结束 SSH 会话即可，宿主机保留日志文件；手机侧无常驻进程、无临时文件。

### 4.3 需另批的写读回判别实验（本轮不执行）

仅当 H-E1/H-E2 显示「DBI 全 1 + config 窗口仍返回端点 ID」、需要区分 (a) DBI 从机本体与 (b) ELBI L1-exit 握手失效时，才值得申请写入权限：

- 对 `157b0000.pcie` 的 ELBI `0x040`/`0x0f4` 做一次受控写读回（例如写 `0x040=1, 0x0f4=0` 后立即读回并读 DBI 0x000），再恢复 `0x0f4=1, 0x040=0`；若写读回成功且 DBI 恢复可读 → 握手路径失效；若写读回成功但 DBI 仍全 1 → DBI 从机/其时钟复位层；若写读回失败/值不变 → ELBI 写通路异常。该实验会短暂改动 ELBI 控制位，需单独审批、备份寄存器值并在故障现场之外先验证回滚。
- 同批可加读 DBI 0x8bc 尝试 `DBI_RO_WR_EN` 写读回、检查时钟门控状态（F/G 轴）。

---

## 5. 失败分支与回滚

1. **手机断线/SSH 失败**：故障现场数据回退到 #17 已有的 `dbi.json`、`cfg.json`、`side.jsonl`、`kernel.jsonl.gz` 和 pstore；H-E1 脚本在宿主机保存即可，下次重连后以单次快照补基线。SSH 超时设置为 5–8 s，避免长时间挂起。
2. **`/dev/mem` 不可读/被策略拦截**：保留 sysfs `config` 路径；该路径仍能判断 DBI 存活（E8 已验证与 `/dev/mem` 一致）。若只有 sysfs 路径且全 1，则尚待区分握手写失效与从机失效，报告中标 `devmem` 分支未取得，结论按未定处理。
3. **读操作本身触发异常/系统异常**：立即停止采样并保留已输出的 JSONL；不再重复该偏移。只读脚本没有清理问题，但循环模式需要 Ctrl-C/杀本地 SSH；不在手机上启动任何后台服务，因此无需停服务或恢复系统文件。
4. **故障期间 `config` 读引发的内核 ELBI 写**：这是内核驱动既有行为，每次 4 次写（`0x040/0x0f4`），H-E1 默认单次、循环模式 ≥1 s 间隔；若发现采样间隔内故障时序被干扰（如首次全 1 与采样时间重合），以被动 `wifi_dbi_history`/`wifi_cfg_history` 缓存时间戳（由内核在真实 DBI 读时记录）为准。被动读缓存的属性不触发硬件访问。

---

## 6. 对阶段二总判断的输入

- H 轴对「控制器内部 DBI/AXI 先失效」的贡献：**支持「失效点位于控制器 DBI 寄存器访问层（不经 PCIe 链路），且不是整体掉电/门控/GIC/调度问题」；未定「先失效」和「AXI/ATU 数据面同坏」**。
- 需要 F/G 轴注意：如果 DBI 的 core/ACLK 上游时钟（CMU_TOP1 实际 PLL/mux）或 PHY 参考时钟/供电瞬态在 6539–6586 s 间停止，也可能产生「ELBI（可能是另一时钟分支）可读、DBI 全 1」的签名；H 轴现有寄存器尚不足以独立排除。
- 需要 C/E 轴注意：端点 config 故障读值在 #17 不存在；后续实验若按旧判据要求「根口+端点都全 1」同时在 #17 现场验证，会在根口失败时被脚本跳过而永远采不到端点值，需改用 `cfgwin0` 只读窗口读或明确接受「端点全 1 只是 DBI 失效的推论」。

---

### 本报告引用的关键文件

- `src/g9209-inst/drivers/pci/controller/dwc/pci-exynos7420.c`（DBI/ELBI/中断/初始化，919 行）
- `src/g9209-inst/drivers/pci/controller/dwc/pcie-designware.c`（`dw_pcie_read`/`dw_pcie_read_dbi`/ATU）
- `src/g9209-inst/drivers/pci/controller/dwc/pcie-designware-host.c`（config 窗口、iATU setup、host config 路径）
- `src/g9209-inst/drivers/pci/controller/dwc/pcie-designware.h`（ATU/MSI/端口逻辑偏移）
- `src/g9209-inst/drivers/pci/pci-sysfs.c`、`src/g9209-inst/drivers/pci/access.c`（sysfs config 与错误响应映射）
- `patches/peripheral/0004-g9209-wifi-first-bad-id.patch`、`0005-g9209-wifi-config-atu.patch`、`0006-g9209-wifi-dbi-history.patch`、`0007-g9209-wifi-cfg-waits.patch`、`0008-g9209-wifi-timeout-link.patch`
- `src/linux-7.4-rc5-g9209-camera-build/wifi-incident-20261213-1806/{dbi.json,cfg.json,summary.json,order.json,side.jsonl,kernel.jsonl.gz,side-comparison.json,SM-G9209-WiFi失联与连接状态滞后-20261213.md}`
- `src/linux-7.4-rc5-g9209-camera-build/camera-incident-20261212-1812/{root-atu.log,dbi-read.py}`（#16 DBI 多偏移全 1 直接证据）
- `docs/wifi-load-investigation/C-pcie-iommu-irq.md`、`D-clock-power.md`（阶段一 C/D 结论与命名约定）
- 实时只读快照：2026-12-14 13:03–13:08 UTC，`#18`，boot `1dcd3743-8f49-4ee1-8ba8-e7a8f5dbe9bd`（命令输出已在会话中留存，未修改设备）
