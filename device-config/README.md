# 设备运行时配置（从设备取回，防清理丢失）

这些是设备上**实际生效**的配置。2026-11-02 那次清理丢掉 WiFi 固件就是因为
归档过滤规则不含 `.bin`/无扩展名文件 —— 所以重要的东西必须回仓库。

## 目录
```
zram-setup.sh                                 /usr/local/bin/zram-setup.sh
60-g9209-server.conf                          /etc/sysctl.d/60-g9209-server.conf
wifi-recover.sh                               /usr/local/bin/wifi-recover.sh  (v6)
wifi-guard.sh                                 /usr/local/bin/wifi-guard.sh
../tools/g9209-pcie-samples.py                /usr/local/bin/g9209-pcie-samples.py
../tools/g9209-pcie-watch.sh                  /usr/local/bin/g9209-pcie-watch.sh
g9209-pcie-watch.service                      /etc/systemd/system/g9209-pcie-watch.service
20-usb0-static.network                        /etc/systemd/network/10-g9209-usb0.network
wifi-recover.service / .timer                 /etc/systemd/system/
NetworkManager-conf.d/99-wifi-no-rand-mac.conf   ★ 修 D 型（MAC 随机化）
NetworkManager-conf.d/99-wifi-powersave-off.conf
NetworkManager-CMCC-YKPt-5G.nmconnection        含 cloned-mac-address=permanent
```

## 关键取值与理由

### USB 与无线恢复

12 月 13 日 #17 再次失联。USB 出网已核验。仓库里的 g9209-wifi-pcie-tune.sh 现通过 PCI 核心接口调节链路，按设备拓扑和中断号识别 Wi-Fi，遇到 P 告警直接跳过。它与 #18 内核候选分别测试，两者均未装机。详见[本次证据与离线测试](../docs/SM-G9209-WiFi失联与连接状态滞后-20261213.md)。

#17 启动时 20 文件会被重建，部署仓库中的 20-usb0-static.network 时用上表的 10 文件名，让 networkd 优先匹配。原 20 文件保留。#17 的额外 PCIe 诊断采样已按用户要求停用。[部署、验证与回退](../docs/WiFi第二次失联-静默断链取证-20261211.md#诊断内核与收尾)

USB 的直连地址保持为 `192.168.42.2/24`。手机默认路由按 Wi-Fi 600、USB 700、蜂窝 800 的顺序选择。在电脑支持 USB 转发时，Wi-Fi 路由撤销后可经 USB 出网。仅有 USB 链路并不保证电脑提供转发。

两个恢复脚本依赖同版本的 `g9209-pcie-samples.py --link-state`。确认配置 ID 连续两次全 1 后记录 P。v6 遇到 P 时只看无线端点的 MSI 计数，计数增长才复查 ID。基带中断、计数回退、缺行或字段异常都不会触发复查。只有 ID 恢复正常才撤销告警，等下一次检查重新建立错误计数。网关监测也尊重 P。若设备恢复后没有新的无线中断，P 会保留。NetworkManager 自己的周期扫描仍可发生。[实测和回退](../docs/WiFi第二次失联-静默断链取证-20261211.md#保留告警时停止配置轮询)

取证服务在配置 ID 异常时保留已有读值，省去对端点链路状态的额外访问。根端口和端点读完时分别记时。旧日志按实际字段重放。[现场对照与回退](../docs/WiFi第二次失联-静默断链取证-20261211.md#失联瞬间的额外访问)

[g9209-pcie-trace.service](g9209-pcie-trace.service) 是供后续对照使用的可选单元，#16 未安装。它使用同版本的 [g9209-pcie-trace.py](../tools/g9209-pcie-trace.py)，放在 `/usr/local/sbin/`。每 250 毫秒采一次侧带，5 分钟记录一次检查点，最长 12 小时，不查询 PCI 配置。若要对照去掉高频配置读取后的表现，须另外确认原 g9209-pcie-watch.service 在目标启动没有运行。两者各自独立。[读取路径与实测边界](../docs/WiFi第二次失联-静默断链取证-20261211.md#配置读取的实际开销)

### zram 3 GiB + swapfile 8 GiB = 11 GiB
```
disksize = 3221225472 (3 GiB), comp = lz4, prio = 100
/swapfile 8 GiB, prio = 10（只吃溢出）
```
物理只有 2.8 GiB。lz4 实测压缩比约 3:1，3 GiB zram 实际只占 ~1 GiB 物理内存，
等效提供约 9 GiB 交换空间。QQ（Electron）峰值会涨到 1.5~2.1 GB，靠这个兜住。

### swappiness = 150（故意调高）
swap 第一层是 zram（内存里的压缩块设备），换出成本远低于换到 UFS。
让匿名页早点进 zram，比让它挤占 page cache 更划算。

### dirty_ratio = 10 / dirty_background_ratio = 5
默认 20%/10% 在 2.8G 上意味着最多 560 MB 脏页，一次 writeback 会造成秒级停顿。

### /var/lib/g9209/hotplug.bad（熔断文件，不在本目录）
存在 → g9209-cpu-idle-v2.sh 只保留 cpuidle 联锁，不再热插拔 CPU。
**理由：** CPU 上下线会让内核迁移 PCI-MSI 亲和性，实测 `IRQ57: set affinity failed(-22)`
→ brcmf_pcie_intr 中断投递失效 → WiFi 收发全停（C 型故障）。

### NetworkManager 的 MAC 随机化关闭
**理由：** NM 默认 `wifi.scan-rand-mac-address=yes`，每次扫描换随机 MAC →
必须 down/up 接口 → 必然断连 → AP 回 status_code=16 → 雪崩。
实测一天改 55 次 MAC、70 次 ASSOC-REJECT。关掉后 12 天 0 次改 MAC。

## 恢复方法

在本目录通过 USB 恢复。若仅更新网络重试逻辑，保留已有 NetworkManager 连接和服务配置，成组恢复以下三个文件即可。

```bash
phone=root@192.168.42.2
scp wifi-recover.sh wifi-guard.sh ../tools/g9209-pcie-samples.py "$phone:/usr/local/bin/"
ssh "$phone" 'chmod 755 /usr/local/bin/wifi-recover.sh /usr/local/bin/wifi-guard.sh /usr/local/bin/g9209-pcie-samples.py && systemctl restart wifi-guard.service wifi-recover.timer'
```

以下是原系统其他配置项的恢复示例。

```bash
phone=root@192.168.42.2
scp zram-setup.sh "$phone:/usr/local/bin/"
scp 60-g9209-server.conf "$phone:/etc/sysctl.d/"
scp NetworkManager-conf.d/*.conf "$phone:/etc/NetworkManager/conf.d/"
scp NetworkManager-CMCC-YKPt-5G.nmconnection "$phone:/etc/NetworkManager/system-connections/"
scp wifi-recover.service wifi-recover.timer "$phone:/etc/systemd/system/"
ssh "$phone" 'chmod 755 /usr/local/bin/zram-setup.sh &&
    chmod 600 /etc/NetworkManager/system-connections/NetworkManager-CMCC-YKPt-5G.nmconnection &&
    systemctl daemon-reload &&
    systemctl restart zram-setup wifi-recover.timer NetworkManager &&
    sysctl --system'
# 需要熔断 CPU 热插拔时才执行以下命令
# ssh "$phone" 'touch /var/lib/g9209/hotplug.bad'
```

### SM-G9209 双摄空闲释放

12 月 13 日 00:06 UTC 在 #16 上启用 [65-g9209-camera-idle.conf](65-g9209-camera-idle.conf)，安装到 `/etc/wireplumber/wireplumber.conf.d/`。仅在两个指定的 libcamera 视频源进入空闲后，WirePlumber 等待 250 毫秒再请求挂起。取流期间不缩短等待时间。登录会话和音视频空闲时重载用户 WirePlumber 服务，核对两个视频源的 `session.suspend-timeout-seconds` 均为 0.25。其他设备保留原设置。参见[前后对照与回退](../docs/SM-G9209-后摄性能与外设网络复查-20261212.md#快速取消后再次打开后摄)。
