# SM-G9209 Wi-Fi 失联：阶段二 · TOP1 / PHY / DBI-AXI 调查

**2026-12-14** · 三路并行子代理（F CMU_TOP1 时钟 · G PHY 参考时钟与供电 · H 控制器 DBI/AXI）
**只读调查 + 技术报告。未改源码、未刷机、未重启、未写 `/sys`。**

> 子报告：[F-top1-clock.md](wifi-load-investigation/F-top1-clock.md) ·
> [G-phy-power.md](wifi-load-investigation/G-phy-power.md) ·
> [H-dbi-axi.md](wifi-load-investigation/H-dbi-axi.md)
> 阶段一：[SM-G9209-WiFi失联-负载-内存IO-传导路径调查-20261214.md](SM-G9209-WiFi失联-负载-内存IO-传导路径调查-20261214.md)

---

## 0. 结论先行

阶段一留下的三个未定方向，全部查完：

| 轴 | 假设 | 评级 | 一句话 |
|---|---|---|---|
| **F** | CMU_TOP1 共享上游时钟/PLL 异常 | **反驳** | UFS 走 TOP1 的同一批输出（aclk_fsys1_200 / sclk_ufsunipro20 / sclk_phy_fsys1_26m），故障后还工作数小时 |
| **F** | 仅 PCIe 专属的 `sclk_phy_fsys1` 输出支路掉了 | **未定（低先验）** | 同域旁证覆盖不到的唯一一支；无正面证据 |
| **G** | PHY 持续失压 / 失锁 | **缺支持**（短时瞬态未定） | 无锁存可证；故障后仍报 LTSSM L0、DSTATE D0，且根端口自己的 DBI 也读全 1，PHY 单点失效解释不了 |
| **G** | skip_phy_sysreg / skip_phy_pcs 留下不一致 / BUCK2 掉电 | **反驳** | 两个 skip 属性根本不在 DT 里；BUCK2 是后摄 rail，实时 disabled 而 WiFi 在线 |
| **H** | 控制器内部 DBI/AXI 先失效 | **现象层部分支持，因果未定** | DBI 从机很快返回全 1（2.08 µs）；但 DBI 失效区间收窄到 (6539.486, 6586.200] s，和断链的先后还没排出来 |
| **H** | ELBI 握手 → DBI 访问依赖失效 | **新增候选** | 驱动每次 DBI 读前都写 ELBI 0x040=1、0x0f4=0 —— ELBI 可读 ≠ DBI 一定能读 |

**阶段二把范围又收窄了一截**，同时修正了阶段一和共享事实里的 4 个错误（见 §4）。

---

## 1. F · CMU_TOP1 上游时钟与 PLL

### 结论

**共享上游「反驳」，只剩 PCIe 专属支路「未定（低先验）」。**

### 事实纠正（重要）

- **PLL 不在 TOP1，在 CMU_TOPC（0x10570000）**：`fout_bus0_pll / bus1_pll / cc_pll / mfc_pll / aud_pll`
  （`clk-exynos7.c:179-187`）。TOPc 节点在 #17 DTB 里是 `okay`，live `clk_summary` 直接给出
  **1600 / 668 / 532 / 468 MHz**。
- **只有 TOP1 被 delete-node**（`exynos7420-zeroflte.dts:2277`），TOP0 / TOPC 都活着。
  共享事实里「TOP1/TOP0/TOP 都被禁用」不对。
- **fixed-clock 桩的频率只有 1 个对**：用 S-Boot 反汇编的 TOP1 mux/div 写入 + live TOPc PLL 速率反推：
  - `sclk_phy_fsys1_26m` = 26 MHz ✓
  - `aclk_fsys1_200` = **100 MHz**（桩 200）
  - `sclk_phy_fsys1` = **100 MHz**（桩 26）
  - `sclk_ufsunipro20` = **167 MHz**（桩 200）
  （驱动不查 rate，WiFi 已工作 6500+ s —— 不是本次触发因素，但 DTS 注释「与 S-Boot 实际频率一致」对 2/3 不成立）

### 最强反驳（同域旁证）

UFS 的 `core_clk`、`sclk_unipro_main`、PHY `ref_clk` **正好分别走 TOP1 的
`aclk_fsys1_200`、`sclk_ufsunipro20`、`sclk_phy_fsys1_26m` 三支**（分别依赖 bus0/bus1/mfc PLL
+ TOP1 mux/div/gate）。**UFS 在故障后继续工作数小时、0 错误** ⇒ 共享上游持续性失效与证据矛盾。

### 仍未被覆盖的那一支

`ENABLE_SCLK_TOP1_FSYS1` bit0 + `mout_sclk_phy_fsys1` + div —— 只影响 PCIe 的
`sclk_phy_fsys1` 输出。Linux 从不写 TOP1，从 120 小时前 S-Boot 设定之后无任何软件记录。

### 另一个盲点

`clk_summary` 的 rate 是**按 PLL CON 寄存器重算**的，unlock 不会从 summary 看出来；
锁位只在 `enable` / `set_rate` 时 poll（`clk-pll.c:73-95, 1635-1644`）。
⇒ 「TOPc PLL 瞬时失锁但无人看见」不能证伪。

---

## 2. G · PHY 参考时钟与供电瞬态

### 结论

**没有找到正证据；「持续失压/失锁」与快照冲突，「短时瞬态」仍是未定。**

### 关键事实

- **7420 combo PHY 没有文档化的 PLL-lock / PHY-ready 位**，驱动也不轮询。
  （`PCIE_PHY_PLL_LOCKED 0x010` 是 5440 IP 的；本板 `phy+0x010=0x90` 正是 CAL `cmn[4]` 配置字）
- 唯一判据是 **ELBI 0x74 低 5 位 LTSSM**（只在启动探测时轮询，运行期无监测）。
  故障后 `LTSSM=0x11 (L0)`、`DSTATE=D0` —— 与「持续失锁」不符。
- `skip_phy_sysreg` / `skip_phy_pcs` **都没生效**：#17/#18 DTB、当前 DTS、
  #18 `/proc/device-tree` 均无此属性；实时 `block=0x4, phy_pcs=0x2`，
  **PHY 67/67 配置字与 CAL 表完全一致**。
- DTS/驱动**没有 PCIe 的 regulator**；`BUCK2` 是 S2MPB02 后摄 rail（实时 disabled 而 WiFi 在线）；
  S2MPS15 的同名 BUCK2 是 `vdd_atlas`。
- 开机 3.02 s link up 成功 ⇒ 排除开机起振/时序不足；运行期无任何重检机制。
- **最大可观测性缺口**：0004 快照只读 ELBI/PMU/CMU，**没读 `block`、`phy_pcs`、PHY 窗口**。
- 频率小矛盾：BSP CAL 注释 24 MHz、DTS 桩 26 MHz，实时 `mout_fsys1_phyclk_sel0` 实际选 24 MHz
  （与 F 轴重叠）。

### 一个支持 H 的旁证

「PHY 单点失效」解释不了 **根端口自己的 DBI 也读全 1** —— PHY 时钟/模拟域只影响串行链路，
而根端口配置空间走的是控制器 DBI/APB-AXI（CMU_FSYS1），不是同一个 PHY PLL。

---

## 3. H · 控制器内部 DBI / AXI 访问路径

### 结论

**现象层部分支持（失效点在控制器左近），因果/先后未定。**

### 三条重要修正

1. **#17 故障时端点 config 根本没读过。**
   `cfg.json` 的 `bad` 为空，`order.json` 的 `ep` 状态是 `unobserved` —— 事故文档明确写
   「脚本在根口读取失败时跳过下游设备」。
   端点 config 也不是直接读 DBI：要先经 DBI 写 ATU，再从 `config` 窗口 0x1C000000 读 ——
   **共享 DBI 依赖**。⇒ 「同一个 DBI 窗口两条独立路径都死」这个前提不成立。
   （三偏移 0x000/0x900/0x908 全 1 的直接证据来自 **#16** 的 `root-atu.log`，不是 #17。）
2. **DBI 失效区间收窄**：
   - DBI 最后一次成功读：`0x830` → `0x00000004`，时间 **6539.486151–6539.486153 s**
   - 首个固件超时（命令约 6542.03 s 发出，2 s 超时）报出于 **6544.032 s**
   - 首次根口 ID 全 1：**6586.200469 s**
   - ⇒ **DBI 失效 ∈ (6539.486, 6586.200] 秒**（此前只能界定到 (3375.15, 6586.20]）
   - 期间没有任何 DBI 采样 —— 和断链/MSI 冻结的先后**还没排出来**
3. **全 1 是数据值，不是错误码**：`dw_pcie_read_dbi` 返回 `u32`，
   `exynos7420_pcie_rd_own_conf` 恒返回 `PCIBIOS_SUCCESSFUL`；驱动读路径没有 ACK/超时/错误状态检查。
   故障读耗时 **2.084 µs**，健康态 2.33 µs 同量级 ⇒ 不是总线挂死，也不是 `dbi_lock` 卡死
   （持锁者卡死会让别的 CPU 在 raw_spinlock 上自旋，不会返回全 1）。

### 新候选：ELBI 握手依赖

驱动每次 DBI 读前都写 **ELBI `0x040=1`、`0x0f4=0`**（`pci-exynos7420.c:218-229`）——
软件上存在「ELBI 握手 → DBI 可访问」的依赖。
**ELBI 读通路正常 ≠ 该握手在故障时仍生效** ⇒ 「DBI 访问握手失效」与「DBI 从机失效」并列候选。

### ELBI 侧带（故障时仍可读，值基本健康）

```
special=0x2003C (bit2 = LINK_DOWN 已锁存)
en_special=0x1   ← 从 0 变成 1，原因未知（新增悬念）
pulse=0x100
level=0x18       (bit1 = MSI pending = 0)
link=0x3B01F11   (低 5 位 0x11 = L0)
dstate=0x0
```

另外：**#17 只采样了 DBI 偏移 0x000**（`dbi.json` 的 `id` 边沿是唯一的 `ones` 样本）。

---

## 4. 对阶段一 / 共享事实的更正

| # | 之前 | 现在 |
|---|---|---|
| 1 | 「TOP1/TOP0/TOP 都被禁用」 | 只有 TOP1 被 delete-node；TOP0/TOPC 是 okay；**PLL 在 CMU_TOPC，不在 TOP1** |
| 2 | 「#17 故障时根端口和端点两条路都读全 1」 | #17 端点根本没读；端点读共享 DBI 依赖；三偏移全 1 来自 #16 |
| 3 | 「DBI 失效 ∈ (3375.15, 6586.20]」 | 收窄到 **(6539.486, 6586.200]** |
| 4 | 「fixed-clock 桩频率与 S-Boot 一致」 | 只有 26 MHz 对；另三个实际是 100/100/167 MHz |

---

## 5. 现在的嫌疑人名单（按优先级）

| # | 候选 | 依据 | 缺什么 |
|---|---|---|---|
| 1 | **DBI 访问握手（ELBI 0x040/0x0f4 gating）失效** | 驱动每次读 DBI 前都写 ELBI；ELBI 可读而 DBI 全 1 | 故障瞬间的握手寄存器值 |
| 2 | **控制器内部 DBI 从机 / 内部时钟域失效** | 2.08 µs 快速返回全 1；ELBI 同块可读；门控字全 1 | DBI 错误状态寄存器（源码里没有）、故障瞬间的 PHY/SYSREG/PCS |
| 3 | **TOP1 的 `sclk_phy_fsys1` 专属输出支路掉了** | 同域旁证覆盖不到的唯一一支 | 需故障瞬间读 TOP1（但 +0x000 SEA 不可读） |
| 4 | **TOPc PLL 瞬时失锁** | clk_summary 重算看不到 unlock；锁位只在 enable 时 poll | 故障瞬间读 LOCK 位（同样不可读） |

**注意**：第 3、4 项虽然在名单上，但都有同一个问题 —— **Linux 根本读不到那些寄存器**。
要么找到别的可观测路径（SMC/TrustZone、PHY/PCS 侧带），要么承认现有手段定不了案。

---

## 6. 实验（阶段二新增，均未执行）

| 编号 | 做什么 | 判据 | 需要 |
|---|---|---|---|
| **F-E1** | 只读 1 Hz 同步采 TOPC PLL / FSYS1 / UFS 活跃度 | 找相关性 | 只读，可立即 |
| **F-E2** | 故障瞬间只读探针：TOP1 非 +0x000 寄存器 + TOPC LOCK 位 | 抓瞬时失锁 | 另批 |
| **F-E3** | 与 G/H 联测：PHY lock / LTSSM 同步快照 | 三轴合眼看 | 另批 |
| **G-E1** | 用户态只读 `/dev/mem` 250 ms 扩样（PHY/SYSREG/PCS 窗口） | 补上 0004 没读的量 | 立即可做（只读） |
| **G-E2** | #19 故障瞬间 PHY/SYSREG/PCS 快照扩展 | 同 G-E1 | 另批（改补丁） |
| **G-E3** | 受控切 26m 门控正例 + 示波器量 refclk / 供电轨 | 定 PHY 瞬态 | 另批（破坏性） |
| **H-E1** | DBI 双路径存活判定（sysfs config vs `/dev/mem`） | 区分通路 | 只读，可立即 |
| **H-E2** | 故障瞬间扩展抓取 + 先后排序（含 ATU/握手寄存器） | 排 DBI 失效 vs 断链先后 | 另批 |
| **H-E3** | ELBI 写读回判别实验 | 区分 DBI 从机本体 vs ELBI 握手 | 另批（写寄存器） |

---

## 7. 一句话总结

**阶段二把「控制器左近」的失效缩到了「DBI 访问通路」这一层，但还没定出是握手、从机本体、还是上游时钟。**
真正的瓶颈已经从「假设不对」变成了「可观测性不足」——
Linux 看不到 TOP1、看不到 PLL lock、看不到 PHY ready、看不到 DBI 错误状态。
下一步该投的是 **观测**，不是修。
