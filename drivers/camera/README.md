# SM-G9209 前后摄适配与验收

2026-12-13 09:48 UTC 当前为 #17，已部署前摄自动曝光稳定补丁。[真机交接、实测边界和回退](../../docs/SM-G9209-后摄性能与外设网络复查-20261212.md#前摄曝光与实机交接) · [现用 98 项清单](../../src/linux-7.4-rc5-g9209-camera-build/wifi-diagnostic-20261213-0641/front-ae/phone.sha256)

更新于 2026-12-13。适用设备为 Galaxy S6 SM-G9209，板级内核为 `7.4.0-rc5-dirty-camera`。#16 已在真机完成前后摄 RAW10、libcamera 和 GNOME Snapshot 测试。桌面卡顿的复现、修复和剩余问题见 [Wayland 真机验收](#wayland-真机验收)。前摄基线构建与 GNOME 配置见 [src/README.md](../../src/README.md#sm-g9209-前后摄与-gnome-相机)。

12 月 13 日 00:06 UTC，双摄 1080p 在 PipeWire 均接近 30 帧/秒。只将两个相机节点的空闲挂起时间缩短到 250 毫秒。快速取消再重开后摄的 8 轮无界面测试均未额外重载固件。独立 Wayland 通过两轮，真实桌面流畅度、退出时出现过一次的崩溃及拍照停顿仍需复查。[分组实测](../../docs/SM-G9209-后摄性能与外设网络复查-20261212.md#快速取消后再次打开后摄) · [策略与回退](../../docs/SM-G9209-后摄性能与外设网络复查-20261212.md#12-月-13-日验收与回退)

12 月 12 日 12:29 UTC 更新了 #16 的后摄软件 ISP。1080p 原始采样周期仍约 33.3 ms，后摄直连预览从 14.0–14.2 提升到 22.2–22.4 帧/秒。实机通过 PipeWire 交替开流和方向、ICC 检查，更新后真实屏幕的切换流畅度待复核。[实测、网络状态与回退](../../docs/SM-G9209-后摄性能与外设网络复查-20261212.md)

18:29 UTC 后，后摄软件 ISP 会跳过实测异常行。全尺寸 RGB 改为 5324×2984，1080p 仍用原居中取景。18:46 UTC 同步了暗角采样位置。[暗场对照及验收](../../docs/SM-G9209-后摄性能与外设网络复查-20261212.md#后摄成片边缘与快速切换)

## 实机证据与当前阻碍

| 项目 | 已验证 | 尚待验证 |
| --- | --- | --- |
| 前摄 S5K4E6 | 两档红蓝实拍均为 GRBG。遮挡下的四个相位中位数为 64、65、64、64。修正后二进制以 BA10 出帧，SoftISP 通过 1300×980、1920×1080、2604×1960。同步两组曝光和增益后，六组中央绿色中位数相差至多 1 级 | 受控光照下的白平衡、镜头阴影与色卡校准 |
| 桌面 | Snapshot 48.0.1 在手机中文 GNOME Wayland 连续切换、加载中切回、再次拍照。两路均为 1920×1080 RGBA、全范围 sRGB。实测 JPEG 方向前 8、后 6。专用 JPEG 插件已在两路照片中嵌入 sRGB ICC | 现场持机观感、冷启动、偶发的 Panfrost 作业错误。远程启动时需确认窗口已激活 |
| 后摄 S5K2P2 | CSIS0 为 0x9000000d，4 组 CSI 帧起止无错误。2664×1500 和 5328×3000 通过 RAW10 DMA。libcamera 输出 1920×1080 和 5324×2984，停流状态均为 0 | 硬件遮光与 Bayer 实拍复核、自动对焦的成片效果和光学防抖 |
| 对焦与防抖 | AK7345 实机回读 16、32、0。两次后摄自动对焦均在第 75 帧报告合焦，位置指令均为 304。Rumba 伺服启动和停机均有应答，停机回读空闲 | 可重复目标下的合焦精度和防抖位移 |
| 色彩 | 实际签名 ARM64 IPA 与 sRGB SPA 覆盖两颗传感器的 GRBG 处理、六种 RGB 排列、亮度和频闪。24 张合成 JPEG 检查通过 | 日光与暖光下的逐机白平衡、颜色矩阵和实际 ΔE00 |

**恢复优先。** 12 月 11 日 00:55 UTC 左右，首次后摄 DMA 实验期间 SSH 超时，随后 Wi-Fi、USB 网卡及串口均未恢复响应。旧探针曾一起操作 TOP05、CSIS0、FLITE0 和 SYSMMU。日志没有保留最后执行到的寄存器，故障点未确定。禁止原样重跑该探针。

02:09 UTC，主机仍显示旧 USB 节点，但实时读取设备描述符返回协议错误。只重置了这台手机的 USB 连接，设备未响应地址分配，主机在多次重试后报告 `error -71` 和 `unable to enumerate USB device`，详见第一轮 `usb-recovery.log`。临时 USB 网络配置已清理。

**05:45 UTC 这一轮的恢复线索。** 主机记录到 02:40:40 的 uniLoader 和 02:40:51 的 Linux USB 设备、串口及网卡，02:43:46 USB 再次断开。此后主机没有发现这台手机的 USB 设备，192.168.5.34 的邻居解析失败。USB 产品字符串不代表实际内核版本。仍需接回 USB 并保持供电，尽量避免再次重启，以便取回前次故障记录。本轮没有访问手机寄存器、启动取流或刷写 BOOT。原始时间线在 `camera-acceptance-20261211-0545/recovery-host.log`。

**10:52 UTC 这一轮。** 主机仍未发现手机 USB、串口或可用的 Wi-Fi 连接。没有取得新的 pstore、内核版本或实拍证据，未重跑 DMA 探针、写入手机或更换 BOOT。本轮依据历史日志复现了前摄换档后的曝光上限错误，在 ARM64 模拟中另行复现了后摄对水平条纹无法合焦。候选代码已通过相应的离线回归。设备恢复后，先取回旧日志，核对是否仍为 #15 内核和下列 BOOT 散列。保留其他内核更新和已有固件，不要自动转入取流。

12:29 UTC 经 USB SSH 恢复连接。原始 pstore 与实测保存在内核构建目录的 `camera-usb-20261211-1229/`。后摄独立探针通过两档传感器计数和停流检查，AK7345 回读 16、32、0，Rumba 伺服启停有正确应答。libcamera 同时枚举两路摄像头。`rear_check=1` 于访问下游前返回 `-EHOSTDOWN`，TOP05 为 `0x66262200`，CSIS0 和 BNS A 的 CAM_PLL 使能和锁定位均为 0。记录见 `trial-check1-a.log`。

15:57 UTC 这一轮的日志在 `camera-usb-20261211-1557/`。候选前摄在 RG10 下取到连续 RAW10 帧。签名版 libcamera 的 1300×980、1920×1080、2604×1960 分别收到 12、12、5 个有效 RGB 缓冲。1080p 最后三帧固定 2032 行，报告 32964 µs。手机上的 GNOME Snapshot 48.0.1 在独立 Xvfb 中协商成功，链路为 1920×1080 RGBA、全范围 sRGB。5.57 秒内接收器交付 125 帧、丢弃 44 帧。JPEG 重开成功，EXIF 方向为 8，按方向显示为 1080×1920，未嵌入 ICC。样片留在私有临时目录至试验结束。试验完成后恢复原模块和 PipeWire 配置。

16:20 UTC 批量补读摄像头时钟寄存器时设备失去响应。脚本未能返回首行，具体偏移未定位。主机随后记录 USB CDC 发送超时。用户重启后仍是 #15，BOOT 散列一致，pstore 中未增加本次故障记录。后续应通过驱动按电源、时钟、CSIS、FLITE 和 SYSMMU 分步核对，避免用 `/dev/mem` 批量读取摄像头时钟或下游寄存器。

21:05 UTC 转为连接 `192.168.5.34` 的 Wi-Fi SSH，主机使用已存的主机密钥。#16 的 BOOT SHA-256 为 `699eb8d64f580c9b139915e8bab2eb9f691b8204cc08c7144090e39aa0c5287f`。本轮在继续运行的同一 boot ID 上完成测试。所有图像留在手机的临时目录或内存，留档包含帧与颜色统计。日志在 [21:05 实机记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-wifi-20261211-2105/)。

[后摄 CSIS 版本补丁](../../patches/camera/0005-g9209-csis-port-versions.patch) 分别核对 CSIS0 的 `0x9000000d` 和 CSIS1 的 `0x9000100d`。厂版使用同一套 v3.4 驱动控制两个端口，配置、复位、时钟和 D-PHY 寄存器布局一致。CSIS0 的版本校验通过后，FLITE0 空闲，SYSMMU 版本为 `0x60020014`，控制和状态为 `0x3`、`0x1`。接收包检查通过后才试 DMA。[厂版 v3.4 驱动](https://github.com/TeamNexus/android_kernel_samsung_exynos7420/blob/842f9428f951d69aaeac7b2c469afaa1bda81e6f/drivers/media/platform/exynos/fimc-is2/sensor/csi/fimc-is-hw-csi-v3_4.c)

后摄预览取到 5 张连续 RAW10，帧序号 0–4，单帧 7,992,000 字节。全尺寸取到 5 张 RAW10，单帧 31,968,000 字节。全尺寸使用一个 RAW 输入缓冲，转换和检验期间由驱动接住待丢弃的帧。两次停流均恢复显示、触控和基带。Snapshot JPEG 为 1920×1080，重新打开并应用 EXIF 后为 1080×1920。取得彩色实拍参考前继续使用现有 sRGB 配置和传感器黑电平。

重连时先核对机型、内核和 boot ID。新启动先读取 pstore 及前次内核日志，再接续实测。项目根目录的 `tools/camera/recovery-status.sh` 支持原始 DEFLATE pstore 和 ECC 尾注，也会查 systemd-pstore 与最多六次启动日志。

```sh
tr -d '\000' </proc/device-tree/model
uname -a
cat /proc/sys/kernel/random/boot_id
ls -l /sys/fs/pstore /var/lib/systemd/pstore
journalctl -k -b -1 --no-pager | grep -Ei 'g9209-rear|CSIS|FLITE|sysmmu|SError|watchdog|stall|panic' | tail -80
grep -aEi 'g9209-rear|CSIS|FLITE|sysmmu|SError|watchdog|stall|panic' \
    /sys/fs/pstore/* /var/lib/systemd/pstore/* 2>/dev/null | tail -80
grep -E 'Cma(Total|Free)' /proc/meminfo
```

原 BOOT 的本地备份为 `backups/camera-20261210/boot-before-camera.img`，SHA-256 为 `fab56bd57a4b6cceada0f2f184d54f3ea244c50b0a1a1ea041bd7ed9686879c6`。前摄 BOOT 验收后设备曾更新至 #15，后一次核对的 BOOT SHA-256 为 `26cd30394a5d45a0d8b22d372eb25a285835ca2e37b013f58b89c0a0e6a35369`。不要用旧备份覆盖后续的 Wi-Fi 等改动。若还留有临时 `/lib/firmware/samsung/g9209-73c2-probe.bin`，先核对其散列、引用和加载状态，保留原厂具名文件。

## 驱动与固件

- [前摄基线](../../patches/camera/0001-g9209-front-camera.patch) 提供 PMIC、3 条 I²C 总线、MCLK、前摄和接收器。现有设备树空间有限，后摄候选驱动复用这些资源，不扩大 BOOT。
- [接收器增量](../../patches/camera/0002-g9209-rear-receiver.patch) 基于前摄基线，前后各注册一个媒体设备。CAM0 和 SYSMMU 共用，两个流互斥。后摄只读检查显示共用的 M4S4，禁止复位、清零或切换其时钟。候选驱动也不直接改写 TOP05。只有显式启用后摄 DMA 才创建后摄 IRQ 映射。诊断模式不注册该 IRQ。
- 已从原厂内核 `8951a1cb423dbc64d565ce1d9e632bae8007777a` 的 `top0_group2` 核对选钟。TOP05 的 CSIS0 和 BNS A 在旧日志中均选择父时钟 6，即 CAM_PLL。新驱动在访问下游寄存器前核查 TOP0 的 CAM_PLL 使能及锁定位、分频忙位、TREX 和四条 RXBYTE 门控。若返回 `-EHOSTDOWN`，先核对本次打印的时钟值。旧探针写过父时钟 2，不能据此定位当时卡死的环节。后摄设置 D-PHY 时保留无关位。
- [后摄 TOP0 时钟补丁](../../patches/camera/0003-g9209-rear-top0-clocks.patch) 接在 0001、0002 后。它在 CCF 注册 CSIS0 和 BNS A 的独立 mux、divider、gate。设备树把两者接到前摄已使用的 CC PLL，后摄两路均为 532 MHz。驱动先核对电源域与共享 PHY，再持有时钟，并在失败和停流时释放。阶段 1 只核对 TOP0。真机 #16 使用这两个时钟完成了 CSI 包与 DMA 两档验收。
- [板级驱动](g9209-camera-board.c) 按机型与总线路径匹配，检查 PMIC、供电电压、两个 24 MHz 时钟和硬件标识。后摄 I²C 地址为 0x2d，73C2 为 0x3d。先设置 0x0008=1、0x6428=8、0x642a=0，再经 SPI 向 0x00080000 传入 200112 字节的 EVT1 固件，每块最多 256 字节。芯片计算的 CRC32 应为 0x1c5e8d18。启动后以 0x003a=1 旁路，暂不启用未经验证的逐机校准。
- [S5K2P2 驱动](s5k2p2.c) 提供曝光、模拟增益、消隐、9 位绝对焦距控制和可选 OIS。诊断字符串中的 Rev. 3 对应 0xf0、固件选择器 **4**。旧的选择器 3 属于 0xc7，本机用它时帧计数停在 0xff。正确模式为 6 和 0，HTS 均为 5880，原厂 VTS 分别为 1586 和 3168。预览取流的候选配置额外将 VTS 设为 3172，目标约 30 fps。独立传感器测试保留原厂时序。
- 5328×3000 每张未压缩 RAW10 占 31,968,000 字节。全尺寸 SoftISP 和验收工具现用一个 RAW 输入缓冲与一个独立的丢帧缓冲，合计约 61 MiB，先前为 91.5 MiB。两个 RGB 输出使用 udmabuf。16 MP 模式以降低连续内存压力为先，转换期间会有意丢帧，不能按预览帧率验收。96 MiB CMA 仍可能因占用或碎片而不足。
- 后摄接收器挂在 I²C 适配器下，避免仅因探测接收器就唤醒传感器。固件上传和模式设定在 V4L2 `pre_streamon` 中完成，随后再次核对实际格式、供电、时钟和 PHY。只有通过这些检查才允许进入接收阶段。准备失败、FLITE 复位超时或遇到未知 SYSMMU 模式时中止后摄取流。
- 后摄旁路使用物理地址。如果平台设备已关联 IOMMU 组或存在未核实的 DMA 地址转换表，检查 4 和后摄取流均返回 `-EOPNOTSUPP`。VB2 输入缓冲与丢帧缓冲都要通过非零、16 字节对齐和完整跨度处于 32 位地址范围的检查。仅检查地址起点不能排除尾部跨越 4 GiB 的情况。此保护不能证明旧实验的失联原因。
- 显式后摄 DMA 路径在检查电源时钟、准备传感器、确认 SYSMMU 旁路、启用 IRQ 与取流、停流时记录阶段信息。实际排障还需独立的实时日志通道。VB2 的停流回调没有返回值，`g9209_last_stop_status` 保存上一次停流过程中首次出现的错误码。即使排空超时，也继续关闭 IRQ、停传感器、还原 SYSMMU 和下电。模拟测试覆盖正常关停、排空超时、复位失败、MMU 恢复失败、传感器关闭失败、复合失败和启动回退。

在项目根目录执行。输入目录应包含来自本机的 `fimc_is_fw2_2p2.bin` 和 `companion_fw_2p2_evt1.bin`，对应 SHA-256 为 `4acdec69c0aba561ad7d3d1c08d70b1411485903f81d9a639dad1a697293b26f` 和 `80196df3922dc337f25407bdfc4aa1688f410e404b20afb2e8255079e2e7726f`。

```bash
out=$(mktemp -d)
KERNEL_SRC=/path/to/g9209-camera-source KERNEL_BUILD=/path/to/g9209-camera-build \
  tools/camera/build-candidate.sh /path/to/stock-camera "$out/dual"
(cd "$out/dual/stage" && sha256sum --check SHA256SUMS)
python3 tools/camera/check-firmware.py "$out/dual/stage/lib/firmware/samsung"
```

脚本从相机内核树复制传感器和接收器源码，在临时目录补齐 0002、0004、0005、[0006](../../patches/camera/0006-g9209-rear-early-stop.patch) 和 [0007](../../patches/camera/0007-g9209-front-linear-exposure.patch)。构建完整双摄时，内核与 DTS 需要先用 0003 的后摄 TOP0 时钟补丁构建。使用与手机内核版本对应的源码、含匹配 `Module.symvers` 的构建目录与相同工具链。可通过 `CROSS_COMPILE` 指定交叉编译器前缀。驱动包包含三个模块、四个模式文件、73C2 固件及加载和统计工具。

后摄模块的快速上传使用与运行内核匹配的 `drivers/pinctrl/samsung/pinctrl-samsung.h`。该头文件中的结构是内核私有接口，升级内核时须重新审查和构建。代码核对已申请的四条线、控制器、bank 和偏移，仅在 73C2 固件批量写入时复用 gpc3 的映射、时钟和自旋锁，每发一个字节就释放锁。控制器不匹配或以 `slow_upload=1` 加载时使用原来的 GPIO 路径。普通命令、片选时序和 SRAM CRC 检查均保留。

构建时运行 [接收器模拟测试](../../tools/camera/test-receiver.sh)，用实际候选函数配合模拟寄存器和 VB2 队列，检查各步骤访问范围、超时回退、单缓冲回收、CSI 错误与合并中断。检测到非法槽位后，即使有迟到的帧结束中断，也必须把缓冲留到停流时再回收。模拟的 100 对中断中返回了 33 个应用帧，另有 67 帧进丢帧缓冲。此数据仅说明模拟的队列行为。

## 分步验收

先备份目标上的同名文件，检查模块版本、当前设备占用和板级服务。按日志逐项决定是否继续，保持串口或另一条可观测通道。出错就停止该步并还原。在确认方向和取流前不要将候选模块加入开机自动加载。

1. 用原前摄核对基础功能。将校验过的后摄固件放到固件搜索路径，单独装入 `g9209-rear.ko sensor_only=1`。检查两档计数增长和停流 0xff。该路径不注册接收器，不访问 CSIS、FLITE 或 SYSMMU。模块需要手动卸载。
2. 重新装入时增加 `test_lens=1` 可单独检查 Rumba 状态与 AK7345 的 16、32、0 位置回读。寄存器回读无法证明光学合焦。默认防抖关闭。
3. 使用同一包的 `s5k4e6.ko` 和 `exynos7420-cam.ko`。先装接收器，再装不带 `sensor_only` 的后摄模块。完整绑定时 V4L2 会持有传感器模块引用，重载前先关闭两路相机的客户端，卸载接收器以释放引用，再卸载后摄模块。不要强制卸载。接收器的只读模块参数 `rear_check` 在后摄绑定时执行一次，下表各项互相独立。
4. 核对每项结果、重启前日志以及屏幕稳定性后，才能考虑单独试验 `rear_dma=1`。其默认值为 0，诊断模式要求关闭 DMA。先验证预览，随后测试全分辨率。实机已通过这两项。

对于步骤 1 和 2，先从主机用独立的 `packages.sha256` 核对压缩包，再在手机的私有临时目录解包。确认已取得历史故障记录后，在解包目录执行 `python3 bin/rear-sensor-check.py preflight`。这一步只读，校验机型、已加载的基线模块、包内文件及完整的 `uname -v`。21:05 候选目标为 `#16 SMP PREEMPT Fri Dec 11 16:34:35 GMT 2026`，该内核没有启用 CONFIG_MODVERSIONS。若版本不同，应先找到对应构建树并重建，保留设备上的更新。

预检后单独执行 `python3 bin/rear-sensor-check.py sensor`，查看新内核日志。两种模式的几何、HTS、VTS、四通道和初始化寄存器均应符合 F0 记录，计数要增长，停流读回 255，返回码为 0。确认屏幕和前摄正常后，才另行执行 `python3 bin/rear-sensor-check.py lens`。脚本在检查时占用空闲的前摄 VB2 队列，不采集前摄图像。固件同名文件有差异时停止。退出时卸载本次加载的模块，并仅删除本次新建且未被更换或修改的固件。

AK7345 斜坡移动结束后读取 9 位目标寄存器。Rumba 使能后等待 20 ms 回读，短传输、使能回读异常或写入应答丢失时尝试停机，未确认空闲时在断电前重试。镜头测试成功时还应看到 `Rumba servo disabled, idle confirmed`。镜头位置回读失败时仍尝试回到 0 并关闭伺服。参考原厂关断流程，关闭后每 10 ms 检查一次 0x0001，最多 20 次，读回 1 才确认空闲。模拟 I²C 已覆盖错误 ID、短传输、位置不符、超时和关断重试。CSI 包测试也会把传感器待机、73C2 停流或电源管理失败反馈给调用方。

| rear_check | 核查范围 |
| --- | --- |
| 0 | 只注册媒体设备，默认禁止后摄 STREAMON |
| 1 | 核对电源域、M4S4 和接收时钟门控。应用 0003 后只到 TOP0 |
| 2 | 在电源和时钟检查通过后读取 CSIS0 版本，#16 上为 0x9000000d |
| 4 | 确认无 DMA 地址转换后只读空闲 FLITE0 和 SYSMMU 版本、控制及状态。预期版本 0x60020014，仅接受控制字 3 且已阻塞，或控制字 0 且已解除阻塞 |
| 3 | 启动 2664×1500 CSI 接收，轮询 VC0 帧起止并记录错误位。无 FLITE 和 SYSMMU 寄存器访问，不打开 DMA |

### 模式与曝光时序

旧 GNOME 日志在前摄切到 1920×1080 时仍显示曝光范围 4–1052 行。两档前摄的垂直消隐同为 80 行。V4L2 可跳过没有变化的消隐控制，导致预览档的曝光上限沿用到全尺寸读出。候选驱动在每次 ACTIVE 模式切换时显式刷新上限，TRY 不改变当前配置。后摄也检查切换前手动设置过相同消隐值的情况。模拟测试覆盖 64 次 ACTIVE 切换。实机应先用新模块复核以下值。

| 读出模式 | HTS | VTS | 像素时钟 | 曝光行数 | 计算帧周期 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 前摄 1304×980 | 5650 | 1060 | 180 MHz | 4–1052 | 33272 µs |
| 前摄 2608×1960 | 2920 | 2040 | 180 MHz | 4–2032 | 33093 µs |
| 后摄 2664×1500 | 5880 | 3172 | 560 MHz | 4–3164 | 33306 µs |
| 后摄 5328×3000 | 5880 | 3168 | 560 MHz | 4–3160 | 33264 µs |

用 `media-ctl -p` 或 sysfs 配对节点，避免假设后摄是固定编号。安装匹配的一组模块并确认两路客户端均已关闭后，用下列命令检查预览、全尺寸、再回到预览的变化。后摄只在常规绑定、`rear_dma=0`、`rear_check=0` 下先检查。工具占用一个 DMABUF 导入槽，临时修改 ACTIVE 格式并还原，不传入缓冲、不排队、不启动取流。驱动会话空闲时无需唤醒传感器。检查报错后先确认恢复成功，再处理该档时序。

```sh
bin/g9209-camera-check front timing /dev/videoN /dev/v4l-subdevN
bin/g9209-camera-check rear timing /dev/videoM /dev/v4l-subdevM
```

libcamera 按实际 HTS、VTS 和像素时钟换算行时间，在配置阶段拒绝错误的曝光上限。取流起始读取当前控制值，批量写入出错时读回已接受的值。FLITE 的单调时钟记录帧起始中断。暂按控制写完一个帧周期后的首个帧起始点生效，丢帧不会让控制记录错位。元数据中的 `ExposureTime`、`AnalogueGain` 和 `FrameDuration` 是控制值与时序的估算。实际生效延迟要用分档照明或快门阶跃实测。

### RAW10 取流

验收工具每档依次设置曝光 4 和 256、模拟增益 32，分别检查五帧，统计四个 Bayer 相位、报告丢帧并恢复原配置。不会把图像写入文件。全分辨率后摄的丢帧会单独报告，仍需检查输出，不能只依据退出码。新工具在停流后核对关停状态和计数，即使故障只影响丢帧缓冲也会报错。后摄缺少这些属性时拒绝启动。旧前摄基线仍可单独取 RAW。

末尾可加 `4` 或 `256` 限定只启动一次取流。工具在修改传感器前先申请视频队列，保留到传感器配置恢复后再释放。收到挂断、终止或中断信号时尝试停流并恢复设置。不能指望它在强制结束进程、断电或内核失去响应时完成清理。

```sh
g9209-camera-check front preview /dev/videoN /dev/v4l-subdevN
g9209-camera-check front full /dev/videoN /dev/v4l-subdevN
# 后摄 DMA 具备试验条件后再用 rear 替换 front。
```

### 隔离验证 libcamera 预览和拍照

在手机私有目录解包已核验的新版用户态压缩包，进入其中的 `opt/g9209-camera`。使用包内 [capture_check.py](../../tools/camera/capture_check.py)，无需覆盖已安装的库或修改 GNOME 服务。相机参数可以是 `cam -l` 的编号或完整 ID。示例假定前摄编号为 1。前摄要先装有正确旋转属性的候选传感器模块，旧驱动可能在属性核对时停止。

```sh
python3 bin/capture_check.py front preview 1
python3 bin/capture_check.py front preview 1 --frames 24
python3 bin/capture_check.py front 1080p 1 --frames 12 --exposure-us 32964 --gain 1
python3 bin/capture_check.py front full 1 --frames 5
python3 bin/capture_check.py front preview 1 --frames 24 --mains 50
python3 bin/capture_check.py front full 1 --frames 12 --exposure-us 10000 --gain 2 --wb 1.6 2.0
```

省略 `--frames` 只核对型号、位置、安装角度、控制项和输出格式。显式取流时按已核对的完整 ID 打开相机。后摄取流还须通过上面的硬件验收，脚本会检查驱动已开启 DMA 且不在诊断模式，不会改变模块参数。只在需要时以 2 到 120 帧做短测。

先跑前摄小尺寸预览，再跑 `front 1080p`。后者请求与旧 GNOME 日志相同的 1920×1080 取景尺寸，使用 BGR888 以便读取 PPM。应当从 2608×1960 输入裁切，最后三帧均为 2032 行、增益码 32。若仍为 1052 行，检查传感器驱动与时序，不能以调高增益代替。后摄的 `preview` 本身就是 1920×1080。

工具核对帧号、时间戳、带行对齐的字节数、黑电平、增益和矩阵。显式取流前后还核对接收器空闲、交付帧数和最近的停流状态。需保留同目录下的 `receiver_status.py`。每帧覆盖同一匿名 memfd 中的 PPM，最后核验文件头、尺寸和总长度，只输出统计及中心区域 RGB 分位数。写 PPM 会影响吞吐量。这里的帧率不能直接当作 GNOME 预览性能。最后仍须在 GNOME Snapshot 实测切换、横竖方向、保存及重新打开文件。

`--mains 50` 或 `--mains 60` 分别请求 10000 和 8333 µs 的照明周期。默认关闭防频闪。自动测光在光量允许时选择整数周期，再按整行量化并补偿增益。灯具采用高频 PWM、快门短于一个周期或手动固定曝光时要单独核对条纹。四种模式各用两种频率做了合成滚动快门测试，稳定后 12 帧的 RAW 亮度跨度从 30–57 个码值降到 0。只对这组理想输入成立。

`--ev` 允许自动曝光补偿 ±2 EV。手动成对指定快门和 1–16 倍增益时至少采集 8 帧，并核对最后 3 帧的量化值。手动白平衡使用红、蓝相对绿色的增益。直接使用 libcamera 时，曝光微秒数和模拟增益也可以分别固定，设为 0 清除对应固定值，`AeEnable` 控制是否继续自动测光。报告列出逐帧行数、增益码、白平衡和后摄对焦信息。

### GNOME 预览与 sRGB

可选的 [PipeWire 补丁](../../patches/camera/pipewire-1.4.2-g9209-srgb.patch) 适配 [Debian 的 PipeWire 1.4.2 源码](https://deb.debian.org/debian/pool/main/p/pipewire/pipewire_1.4.2.orig.tar.bz2)。仅为两颗传感器的六种 RGB 输出在候选及活动格式中声明全范围、RGB 矩阵、sRGB 曲线和 BT.709 原色。拒绝冲突的格式和协商后静默变化的布局。数组和只读元数据不再通过仅支持标量的属性接口下发。损坏或长度不符的帧交还数据循环回收。

普通 eventfd 会合并多个完成事件，旧回调每次只取一帧。插件为双摄 RGB 流启用信号量模式，暂停后清除旧队列，并保留仍由客户端持有的槽位。ARM64 测试对双缓冲和四缓冲各模拟 64 轮合并通知，共识别 256 个可交付帧和 128 个需要回收的错误帧。

[第二个 PipeWire 补丁](../../patches/camera/pipewire-1.4.2-g9209-rgb-choices.patch) 由 `build-spa.py` 在 sRGB 补丁之后应用。Snapshot 的 Aperture 在 GTK 主线程逐项搜索格式。仅在两颗已知传感器、各 RGB 格式的尺寸列表完全相同且无 modifier 时，保留独立 RGBA 选项，把其余五种排列按相同尺寸合并。宽高保持成对。前后摄条目由 240、318 减少到 80、106，展开后的 234、312 种独立组合及色彩字段均未变化。试验中把 RGBA 也合并会触发额外的 RGBx 重协商，已弃用该版本。

在目标机核对 Debian 13 arm64、PipeWire 1.4.2、系统 SPA 目录和已有服务环境，保留原有的自定义路径。先在私有目录验证两份用户态包，再将它们装入同一前缀。插件只增加 `/opt/g9209-camera/lib/spa-0.2/libcamera/libspa-libcamera.so` 及许可证。保留系统模块和 [原有库路径](../../rootfs/camera/50-g9209-libcamera.conf)。将 [可选配置](../../rootfs/camera/60-g9209-camera-srgb.conf) 用于 PipeWire 和 WirePlumber 的用户服务，默认回退到 `/usr/lib/aarch64-linux-gnu/spa-0.2`。如原来已设置 `SPA_PLUGIN_DIR`，先合并路径。重载用户服务配置并重启这两个服务会中断当前音视频会话。回滚时撤销本次增加的配置，恢复原环境和配套版本。

在手机上以桌面用户打开 Snapshot 并保持预览。下面的检查只读 PipeWire 图和接收器计数，不开启摄像头，不保存图像或完整会话图。每次切换稳定后单独检查对应方向。无插件时省略 `--require-srgb` 可检查基础链路。

```sh
python3 /opt/g9209-camera/bin/snapshot_check.py front --seconds 3 --require-srgb
python3 /opt/g9209-camera/bin/snapshot_check.py rear --seconds 3 --require-srgb
```

检查要求活动的 RGB 视频链路能唯一追溯到目标传感器，拒绝混合源、格式冲突、计数停滞、会话更换和接收错误。严格模式只认可摄像头端当前协商的色彩字段。`g9209_side` 和 `g9209_frame_counts` 位于对应的 `/sys/class/video4linux/videoN/` 下。同目录的 `g9209_last_stop_status` 在未发生停流或最近一次停流正常时为 0。计数依次为会话起始纳秒值、交付帧、正常丢弃帧、错误帧和失同步标志，停流后第一项为 0。接收帧率只能说明 RAW 缓冲交付，不能证明桌面每帧都完成渲染。

按 [Snapshot 48.0.1 源码](https://deb.debian.org/debian/pool/main/g/gnome-snapshot/gnome-snapshot_48.0.1.orig.tar.bz2) 和 PipeWire 的变换映射，前后摄期望的 GStreamer 标签分别为 `rotate-270`、`rotate-90`。前摄预览允许自拍镜像，后摄应显示为 back 且不镜像。用带文字、顶边箭头和红蓝色块的靶标核对横竖屏、切换后预览、保存文件和重新打开的效果。SPA 色彩声明不能证明 GStreamer 已将全部字段带入 caps，也不能证明 JPEG 带有 ICC。成片需另测。

主机进一步用 PipeWire 1.4.2 自带的 GStreamer 格式转换和方向映射代码读取 ARM64 插件测试输出的 Format 数据。六种 RGB 格式均由主机 GStreamer 1.28.9 按 sRGB 解释。测试将 ARM64 SoftISP 的四张合成色卡送入与 Snapshot 对应的 `decodebin3`、`wrappercamerabinsrc`、`camerabin` 和 `videoconvert`，在每组第一帧前发送方向标签。每种格式交替前后摄和 D65、A 光源，保存并重开共 24 张 JPEG。预览端收到正确的方向标签，成片前摄 EXIF 为 8、后摄为 6，均无镜像，未嵌入 ICC。色块中心往返误差与下表一致。这项测试由 appsrc 供图，预览接到 fakesink，未运行手机上的 GTK 界面或真实 PipeWire 会话。

## 色彩与对焦

[libcamera v0.4.0 补丁](../../patches/camera/libcamera-0.4.0-exynos7420.patch) 同时改动 libcamera、SoftISP 和 IPA 的共享结构。请成套构建和安装，保留匹配的 `.sign` 和调校 YAML。原厂 `libexynoscamera3.so` 的 SHA-256 为 `d4e72be72488f25f70b4947906358cc1564dbba30760db8e01962230ccfc4885`。

- 原厂 Camera3 静态元数据给出前摄 RGGB、后摄 GRBG。两档前摄的 RAW10 红蓝样本均测得 GRBG，驱动已按实测格式修正。Android 顺时针角度为 270°、90°，V4L2 逆时针角度相应为 90°、270°。后摄仍需用红蓝色块实拍复核。
- 前摄使用实测黑电平 64。后摄在非受控暗场的短曝光下四相中位数也是 64，保留此值，仍需完全遮光验证。YAML 以 16 位数值 4096 表示。前摄现保留 10 位精度到 sRGB 查表，低光的 64、65、66 分别映射为 0、3、7。自动白平衡扣除黑电平并排除欠曝、过曝、明显偏色及跨越色块边界的样本。关闭 `AwbEnable` 可锁定白平衡或设置 `ColourGains`。输出 RGB 标为 sRGB，原始数据标为 RAW。
- 自动曝光在白平衡后的线性信号上以 18% 灰为目标，结合各 Bayer 单元最高通道的第 98 百分位保护高光。支持 `ExposureValue` ±2 EV 和 `AeEnable` 锁定。按请求保存对比度、曝光补偿、白平衡和对焦触发，保留 16 帧独立统计，防止后来的帧覆盖尚未处理的数据。用 `cam --metadata` 可核对每帧使用的黑电平、颜色增益、去除增益后的 3×3 矩阵及 AE/AWB 开关。实际快门时长、镜头屈光度仍需单独核验。
- 统计行号以输出裁剪区为原点。前摄 2608×1960 裁到 1920×1080 的合成回归测试中，原逻辑只统计了 76,800 个样本，修正后前后摄都得到 129,600 个。后摄 640×480 得到 19,200 个。去马赛克保留左右各两列边界。S5K2P2 的 5328×3000 RAW 最大输出 5324×2984 RGB，2664×1500 RAW 最大输出 2660×1496 RGB。两档分别从第 14 和第 2 行起算，编号从 0 开始。1080p 和 640×480 的居中取景位置不变。
- 后摄选取 S5K2P2 对应的 D65 与 A 光源矩阵，来自原厂 HAL 的 0x158cc0、0x158d08、0x158d50、0x158d98。将白平衡后的线性 RGB 经 D50 XYZ 转到 sRGB，按蓝红增益比的对数插值，再执行 sRGB 曲线。前摄原厂矩阵为单位矩阵。两者都需要日光和暖光下的实拍色卡，当前没有可报告的实测色差。
- 对焦从画面中央绿色像素的横向和纵向同相差分计算对比度，逐帧输出归一化的 `FocusFoM`，用粗扫和细扫选择 0–511 的 AK7345 位置。支持连续和单次触发，低照度和无纹理时保持或回退。连续模式在画面重新出现持续纹理后可再次合焦。当前没有镜头屈光度标定。
- 后摄元数据中的 `AfState` 为 0 空闲、1 扫描、2 算法判定合焦、3 失败。暗场单次扫描会超时。镜头移动后等待两帧，再核对延迟控制记录，最多另等四帧。写入未被接受时不会宣告成功。这个状态不能证明机构已经到位，需结合实拍清晰度与镜头回读。

### 前摄两组曝光和增益同步

12 月 12 日 07:47 UTC 已将 [0007 前摄修复](../../patches/camera/0007-g9209-front-linear-exposure.patch) 加载至 #16。此前前摄 768 行曝光时两组绿色响应比约为 1.33，1536 行时约为 0.67。两档 EVT1 模式表都把 `0x021e` 初始化为 1020 行。旧驱动只写 `0x0202` 和 `0x0204`，其中一组绿色几乎不随曝光行数变化。12 月 11 日的实拍色块仍能辨认 Bayer 顺序，请勿用作新驱动的白平衡或颜色矩阵。

**证据与边界**　[本机原厂 ISP 固件检查](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/regions-v3.json) 的 REA 记录为 `ev_cd702165da4c226307291a513b44da7369f294da8f9282cf8ec2d727d0a972e5`。Binwalk 3.1.0 仅用于辨认输入。单独用 Capstone 检查 Thumb 分支，并以 [Unicorn 回放程序](../../tools/camera/test-front-firmware.py) 验证线性模式的报文拼装。入口 `0x82bde`，构造数据后在 `0x82c50`、`0x82c90`、`0x82cc8`、`0x82d08` 跳过实际传输。五组模拟输入均在 `0x0202/0x0204` 和 `0x021e/0x0220` 产生相同曝光及模拟增益。该试验限定于所选分支，未在手机上执行原厂 ISP。复核命令为 `python3 -B tools/camera/test-front-firmware.py /path/to/fimc_is_fw2_2p2.bin`。[报文记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/stock-writes.log)

驱动在每次修改曝光或模拟增益时使用组保持，把同一个值发给相应的两个寄存器。传输失败也会尝试解除保持并返回首个错误。未改数字增益、曝光范围、帧长或白平衡值。[主机模拟](../../tools/camera/test-front-controls.c) 检查 4–2032 行、增益码 32–512、关闭状态、VBLANK 与四处模拟写失败。实机仅在音视频空闲时短暂停启用户媒体服务和双摄服务，BOOT 与启动 ID 未变化。

下表为同一现场、中心 128×128 的 RAW10 绿色相位中位数，未扣黑电平。每组采 5 帧，检查第 5 帧的数值。只保存统计。

| 模式 | 曝光行数 | 增益码 | 更新前 G0 / G3 | 更新后 G0 / G3 |
| --- | ---: | ---: | ---: | ---: |
| 1304×980 | 256 | 32 | 228 / 105 | 105 / 105 |
| 1304×980 | 768 | 32 | 229 / 189 | 188 / 188 |
| 1304×980 | 256 | 64 | 393 / 147 | 146 / 147 |
| 2608×1960 | 1536 | 32 | 148 / 192 | 192 / 192 |
| 2608×1960 | 768 | 64 | 未采 | 192 / 193 |
| 2608×1960 | 256 | 32 | 未采 | 85 / 85 |

六组全帧绿色均值相差至多 0.58 级。全部十组均无序号缺口、接收错误或停流异常。增益码 64 使用同一 RAW 检查工具的测试副本，仅调整设置、回读检查和输出标记。完整数据见 [升级记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/upgrade-front.log) 和 [复算程序](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/replay.py)。

[更新后的 libcamera 检查](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/check-front-4.log) 中，前摄预览、1080p 和全尺寸末帧的自动白平衡增益分别约为 2.41/1.41、2.37/1.50 和 2.32/1.52。手动 2 倍增益、白平衡 1.25/1.5 正常回读。前摄全尺寸 JPEG 旋转至 1960×2604，含 sRGB ICC，校验后即删除。后摄 1080p 交付 12 帧，停流正常。这些数据可验证相位响应和软件处理链路，实际色差仍需受控色卡。这次没有自动打开 GNOME 相机，保留桌面图标启动的单次观察。

### 后摄防抖对照

仅在前述分步验收、后摄短预览与可靠停流均通过后，才可在同一距离的固定靶上做单次对焦。示例假设 `cam -l` 中后摄编号为 2。使用防抖对照所需的曝光和增益，保持场景明亮、中心有清晰纹理。

```sh
python3 bin/capture_check.py rear preview 2 --frames 110 --af-once --exposure-us 2688 --gain 1
```

只向首帧发送一次触发。检查必须经历扫描、保持合焦至结束且最后三帧对比度得分有效。干净停流后，脚本核对唯一 S5K2P2 的设备号，以只读方式读取 `singleAF.cachedFocusCode`。该值是 V4L2 缓存的末次位置命令，关机停放后的实际位置可能不同。先在相同距离重复检查，结合实拍清晰度选择焦点码。工具不会启动防抖或改变驱动开关。

离线测试用 IPA 控制表代替相机对象，让 ARM64 版 `cam` 的原始 YAML 解析器读取检查脚本。单次对焦的两次 110 帧模拟均在序号 73 起保持合焦 37 帧，固定曝光 256 行、1 倍增益。两种条纹的目标码分别为 272、336。这些数值只用于模拟回归，不能代入实拍。

只有在镜头独立测试、后摄 DMA 预览和稳定停流都通过后，才能用 `bin/g9209-camera-check rear stability /dev/videoM /dev/v4l-subdevM 焦点码`。焦点码取 0–511，按测试距离实测选取。开始时要求防抖关闭。对准明亮、有二维细节的固定靶，固定对焦、曝光 256 行和 1× 增益，在同一次 2664×1500 取流中按关、开、开、关采集四段，共 164 帧。每段跳过 10 帧，随后测量 30 对相邻帧。程序尝试关停伺服并还原控制值，必须检查退出状态和驱动停流日志。

工具只输出中央绿色信号的位移统计。归一化相关峰经二维二次曲面插值，拒绝暗场、过曝、周期重复、边界峰、时序异常及丢帧。81 组已知合成位移的最大估计误差为 0.0335 像素。理想目标的位移设为关 2.5、开 0.6 像素时，测得 2.4841 和 0.5970 像素 RMS。该结果只验证估算算法。实测需固定靶距、光照和可重复的振动输入，重复多轮并核对清晰度。手持晃动和伺服使能位均不足以证明防抖效果。

### 逐帧调校与停启

直接调用 IPA 时，原先的测试没有覆盖实际代理队列。改用签名模块和 `IPAProxySoft` 后，重现了当前帧沿用旧白平衡参数的问题，失败记录见上一轮 `camera-acceptance-20261211-0545/proxy-before.log`。新版将请求、统计和参数计算串行放在管线线程，去马赛克留在工作线程。每帧的 RGB 处理和元数据使用同一份参数。停流时先等待已排队的处理结束，再释放缓冲。重新启动会清除手动设置及旧的传感器控制记录。

ARM64 回归中，两个传感器各重复启停 4 轮，每轮连续提交 4 帧交替红蓝增益请求，再一次性交付回调，核对顺序、通道值和缓冲回收。另将测试用黑电平设为 67，验证 YAML 的 4288 不会截成 4096，曝光统计、白平衡、曲线和元数据都保留 RAW10 精度。实机调校文件仍使用 4096。

### 用实拍色块核对原厂数据

每颗摄像头的每档读出模式单独测量。保持光源、距离和曝光一致，先遮光，再用哑光灰卡、红色块和蓝色块依次覆盖画面中心。分别把 `g9209-camera-check` 的标准输出存为 `dark.log`、`gray.log`、`red.log`、`blue.log`。工具只输出数值，JSON 行记录中心 128×128 区域在四个 Bayer 相位的 p10、p50、p90。

```bash
python3 tools/camera/calibrate.py matrices /path/to/libexynoscamera3.so
python3 tools/camera/calibrate.py patches dark.log gray.log red.log blue.log
```

第一条命令从匹配哈希的原厂库复算色彩矩阵。第二条命令默认选择曝光 256，可用 `--exposure 4` 分析短曝光。以灰卡各相减去暗场后的值归一化红蓝响应，辨认 Bayer 顺序并估算白平衡增益。退出码 2 表示实测排列与驱动声明不一致，退出码 1 表示样本不足或配置不一致。输出只供复核，不会改写设备和调校文件。四个色块不足以替代多色卡的色差测量。

### 镜头暗角和边角色偏

使用 18:46 UTC 更新的 `g9209-camera-check` 和匹配的 `calibrate.py`。9×7 网格保留内部位置，后摄首尾两排在预览和全尺寸分别内缩 2 行和 14 行，避开非图像数据。旧后摄网格会被拒绝。前摄位置不变。

先确认 Bayer 排列。每档单独在固定曝光和增益下采一份遮光、一份均匀漫射白板，再将手机在镜头轴线上旋转 180° 采第二份白板。白板应填满画幅，避开纹理、热点、阴影和频闪。只在明确指定 `flat` 时才记录 9×7 个 48×48 区域的四相分位数。每份使用不同文件，确认采集与还原成功。

```sh
bin/g9209-camera-check front preview /dev/videoN /dev/v4l-subdevN 256 flat > dark-grid.log
# 移除遮光物并对准白板
bin/g9209-camera-check front preview /dev/videoN /dev/v4l-subdevN 256 flat > white-grid.log
# 将手机绕光轴旋转 180°
bin/g9209-camera-check front preview /dev/videoN /dev/v4l-subdevN 256 flat > rotated-grid.log
python3 tools/camera/calibrate.py flat dark-grid.log white-grid.log rotated-grid.log
```

分析按传感器坐标逐格扣除黑电平，对两个方向的中心归一化响应取几何平均，输出绿色相对中心的 EV 和红蓝相对绿色的偏差。不旋转网格数据。两次照明的中心差超过 0.25 EV 或空间响应差超过 0.18 EV 时拒绝该组。四档模拟数据中，已知角落绿色衰减 1 EV、最大通道偏差 0.25 EV，测得 −1.00054 EV 与 0.25183 EV。`relativePhaseGains` 仅供分析，未写入 ISP。对称的照明不均仍可能被误判成镜头暗角。

### 成片色差与方向

主机的 [measure_chart.py](../../tools/camera/measure_chart.py) 可读取 `cam` 写出的 BGR888 PPM 或 GNOME Snapshot 保存的 RGB JPEG。需要 NumPy、Pillow 和 LittleCMS 2。按 EXIF 方向读图，优先使用嵌入的 ICC 配置，未带配置的照片按 sRGB 解释并在报告中注明。脚本只输出数值。

实测时使用与实体色卡、光源和参考白点匹配的数据。参考 JSON 需要 `rows`、`columns`、`space` 和 `patches`。每块按标准方向逐行录入唯一名称与三个通道值。`space` 取 `Lab-D50` 或 `sRGB`，后者是 0 到 255。下面的四块示例只说明格式，不适合作为实拍标准。

```json
{"rows":2,"columns":2,"space":"sRGB","patches":[
  ["red",196,42,40],["green",54,149,72],["blue",42,47,159],["grey",118,118,118]
]}
```

在 EXIF 校正后的照片上，按左上、右上、右下、左下顺序给出色块网格外沿的四个角，排除边框。省略坐标表示网格填满整张图。

```bash
python3 tools/camera/measure_chart.py photo.jpg reference.json \
  --corners 125 80 1105 94 1110 750 120 742
```

脚本采样每块中央 40% 的区域，在八种旋转和镜像排列中按平均 ΔE00 选出最匹配的方向。检查 `referenceCornersInPhoto`、`mirrored` 和 `ambiguousOrientation`。若最优与次优平均色差相差不到 1，方向判断需人工核对。逐块检查截幅比例、亮度和色度误差、p90 与 p10 差值。色卡曝光不均、反光或参考不匹配时，不宜据此修改矩阵。

### 前摄矩阵实测

先用默认单位矩阵，锁定曝光、增益和白平衡。拍摄两帧同一张实体色卡，匹配测量光源。显式使用 `capture_check.py ... --chart-ppm 新文件.ppm` 才保留最后一帧，文件权限为 0600。运行 `python3 tools/camera/fit_front_colour.py train.ppm verify.ppm reference.json`，需要时为两张图各指定四角坐标。拟合留出三分之一的彩色色块验算，并使每行系数和为 1，保持中性阶。

拿到实测结果后，在私有前摄 `s5k4e6.yaml` 的 `Lut` 下添加 `s5k4e6Matrix`，用 `capture_check.py front preview 1 --frames 12 --expect-front-ccm fit.json` 核对量化后的矩阵，再拍独立样张。若已用实测修改黑电平，另加 `--expect-black`。RAW 检查工具支持所选模式允许的整数曝光行数，做四块和均匀场对照时须保持行数一致。在合成测试中，第三组色块经签名 ARM64 IPA 后平均 ΔE00 从 4.571 降至 0.152。当前仍需要该台手机的实拍结果。

### 复现软件测试

可以直接用 [构建脚本](../../tools/camera/build-libcamera.sh) 从 libcamera v0.4.0 原始压缩包开始。脚本在新目录中应用补丁、签名、验签并运行回归测试，只打包安装树。不要分发 Meson 构建目录内的 IPA 私钥。

本机已保存本轮使用的交叉编译输入。项目路径变化后要同步修正 `trixie-arm64.ini` 中的绝对路径。GCC 16 交叉工具链配合 Debian 13 的 GCC 14 头文件时，针对标准库共享指针的推测去虚拟化会产生数组边界警告。该交叉文件关闭了这项优化，保留 `-Werror`。以下命令在项目根目录执行。

```bash
inputs="$PWD/src/linux-7.4-rc5-g9209-camera-build/camera-build-inputs"
out=$(mktemp -d)
python3 tools/camera/calibrate.py matrices /path/to/stock-camera/libexynoscamera3.so > "$out/matrices.json"
CAMERA_CHART_MATRICES="$out/matrices.json" \
PYTHONPATH="$inputs" LIBEVENT_DIR="$inputs/trixie-sysroot/usr/lib/aarch64-linux-gnu" \
  tools/camera/build-libcamera.sh "$inputs/libcamera-v0.4.0.tar.gz" \
    "$out/colour" "$inputs/trixie-arm64.ini"
python3 tools/camera/build-spa.py "$inputs/pipewire_1.4.2.orig.tar.bz2" \
    "$out/colour/stage/opt/g9209-camera" "$out/spa" --cross-file "$inputs/trixie-arm64.ini"
```

最后一步只编译独立 SPA 插件，要求原始 PipeWire 压缩包的 SHA-256 为 `aa9098001e1bc2f7742140727e19bcd57812b686840923afda2be6c227b88bf0`。测试在 QEMU 中加载实际的三个 SPA 工厂，并用同源 C++ 代码检查六种内存排列、色彩字段、方向、坏帧、合并事件和暂停时的槽位归属。

在主机复测 JPEG 时，另需 GStreamer 的开发头、PyGObject、Python GI 绑定、GStreamer Base/Good/Bad 插件、摄像头封装及 JPEG 元素。下列命令只读本机构建目录，使用临时合成图，不访问实际相机。

```bash
python3 -B tools/camera/test-libcamera.py "$out/colour/src" "$out/colour/build" \
    "$out/colour/stage/opt/g9209-camera" --cross-file "$inputs/trixie-arm64.ini" \
    --chart-matrices "$out/matrices.json" --desktop-spa "$out/spa"
```

也可在 Debian 13 arm64 环境准备 libcamera v0.4.0 源码和构建依赖，确保有 OpenSSL、libcrypto 或 GnuTLS、libevent、Meson 和 Ninja。手动构建时使用干净的源码目录。

```bash
src=/path/to/libcamera-v0.4.0
out=$(mktemp -d)
patch --batch --fuzz=0 -d "$src" -p1 < patches/camera/libcamera-0.4.0-exynos7420.patch
patch --batch --fuzz=0 -d "$src" -p1 < patches/camera/libcamera-0.4.0-g9209-neon.patch
patch --batch --fuzz=0 -d "$src" -p1 < patches/camera/libcamera-0.4.0-g9209-rows.patch
patch --batch --fuzz=0 -d "$src" -p1 < patches/camera/libcamera-0.4.0-g9209-preview.patch
patch --batch --fuzz=0 -d "$src" -p1 < patches/camera/libcamera-0.4.0-g9209-front-ae.patch
meson setup "$out/build" "$src" --buildtype=release --prefix=/opt/g9209-camera --libdir=lib \
    -Dpipelines=simple,uvcvideo -Dipas=simple -Dcam=enabled
ninja -C "$out/build"
DESTDIR="$out/stage" meson install -C "$out/build"
python3 tools/camera/test-libcamera.py "$src" "$out/build" "$out/stage/opt/g9209-camera"
```

交叉构建时在 Meson setup 和测试脚本中都加 `--cross-file /path/to/trixie-arm64.ini`。测试脚本支持使用字面量定义 `cpp`、`sys_root`、`cpp_args`、`cpp_link_args` 的 AArch64 文件。先在宿主验证两个算法测试，再以 QEMU 执行打包后的 IPA 和去马赛克代码。模拟用 memfd 代替 DMA-BUF，`DMA_BUF_IOCTL_SYNC` 预期返回 ENOTTY。真机缓存一致性需另测。

传入 `CAMERA_CHART_MATRICES` 时额外运行四组 24 色块成片测试。也可以为 `test-libcamera.py` 添加 `--chart-matrices /path/to/matrices.json`。测试通过原厂矩阵的逆变换生成 RAW10，以双路 GRBG 的模拟源运行实际 ARM64 软件 ISP 和 `cam` 的 PPM 写出代码，再对成片计算 ΔE00。前摄使用与后摄相同的模拟光源增益，前摄矩阵为单位阵。另测 JPEG、ICC、EXIF、八种方位、模糊方向和非法网格。

## 当前安装与全尺寸拍照

手机上的 `g9209-dual-camera.service` 已启动并设为开机启用。它核对机型、`uname -v` 与包内文件散列，再从 `/opt/g9209-camera/kernel` 加载两路模块。安装过程中已实测停用服务后恢复系统前摄模块，再启动服务恢复双摄。当前 #16 保持运行，下一次冷启动仍需验收。原 libcamera 安装保存在 `/opt/.g9209-camera-before-20261211-2120`。[开机服务](../../device-config/g9209-dual-camera.service) · [部署日志](../../src/linux-7.4-rc5-g9209-camera-build/camera-wifi-20261211-2105/deployment-active.log)

07:52 UTC 用 `phone.sha256` 从手机根目录校验 74 个文件，并复核现用和回退目录的完整散列。当前启动的临时目录 `/run/g9209-gnome.HPYIim87` 内匹配的新清单是 `phone-4.sha256`，早先的 `phone-final.sha256` 对应前摄更新前的版本。[实机复核](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/health-front-4.log)

从 GNOME 的「相机」图标启动，两路均协商 1920×1080 RGBA、30/1 并声明 sRGB。实测接收器约交付前摄 20–23、后摄 13–14 帧/秒。后摄每次启动时重新加载 73C2 固件，本轮上传约 0.82–0.97 秒。直接用 libcamera 测后摄时，1080p 平均每帧处理 66.7 ms，1280×720 平均每帧处理 30.0 ms，分别交付 14.9 和 29.2 帧/秒。传感器帧周期均为 33.3 ms。[libcamera 性能记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-wifi-20261211-2105/preview-performance.log)

全尺寸 JPEG 使用命令行。关闭占用摄像头的客户端，确认 `cam -l` 中的编号后，指定一个新的文件名。该命令依赖 Debian 的 GdkPixbuf Python 绑定和 colord 的 sRGB 配置文件，手机上已具备。

```sh
LD_LIBRARY_PATH=/opt/g9209-camera/lib /opt/g9209-camera/bin/cam -l
python3 /opt/g9209-camera/bin/capture_check.py front full 1 --frames 5 --jpeg "$PWD/front-full.jpg"
python3 /opt/g9209-camera/bin/capture_check.py rear full 2 --frames 5 --jpeg "$PWD/rear-full.jpg"
```

导出器核对 RAW 接收器停流结果、RGB 缓冲尺寸和元数据，再按相机安装方向旋转编码。前摄 2604×1960、后摄 5324×2984 对应输出 1960×2604 和 2984×5324。两路 JPEG 已在手机上重新解码并验证 sRGB ICC。已有文件会保留，临时文件权限为 0600。[后摄新版实拍](../../src/linux-7.4-rc5-g9209-camera-build/camera-incident-20261212-1812/installed-full.log) · [旧版全尺寸 JPEG 验证](../../src/linux-7.4-rc5-g9209-camera-build/camera-wifi-20261211-2105/full-size-jpeg.log)

### Wayland 真机验收

12 月 12 日 09:10（手机时间，UTC+8）用户报告切换到后摄无画面、界面卡住。09:10:46 开始准备后摄，09:10:55 完成固件校验。内核开流和开始停流的原始时间戳为 30584.624456 和 30584.626084 秒，间隔 **1.628 毫秒**。先前按日志入库时间计算的 406 微秒已更正。此时首帧尚未到达，FLITE0 等待排空超时，返回 `-110`。日志不能确定哪个客户端首先取消。此前的 Xvfb 验收未覆盖 Wayland。复测旧版点击到首个后摄缓冲需 12.751 秒，记录了 43 次 GTK 子表面断言。[内核原始时间](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/panel-0736.log) · [事件时间线](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/timeline.log) · [原版复现](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/wayland-original.log)

1. 后摄上传 200112 字节固件后仍需通过 SRAM CRC32 `1c5e8d18`。接收器在首帧前收到关闭请求时，保持 DMA 缓冲和中断有效，最多等待 120 毫秒的首个有效帧起始，再按原路径检查 LAST_CAPTURE。真机 3 次 STREAMON 后不取帧就 STREAMOFF 均正常，关闭耗时 44.7–44.9 毫秒。[立即停流测试](../../tools/camera/test-early-stop.c) · [实机结果](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/upgrade-v1.log)
2. [相机启动器](../../tools/camera/snapshot-wayland) 只在 Wayland 相机进程中禁用 GTK 子表面 offload 与 Vulkan，清除过时的 `GSK_RENDERER=gl` 强制设置。仅改 GTK 时后摄仍需 12.728 秒。叠加驱动修复后降至 4.164 秒，合并 SPA 格式选择后进一步降至约 2.1 秒。系统原始桌面文件保留，直接执行 `/usr/bin/snapshot` 会跳过启动器。
3. [中文前摄起步](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-front-zh.log) 连续切换 6 次，后摄首缓冲依次为 2.080、2.087、2.175 秒，前摄为 0.678、0.830、0.756 秒。切换期间 GTK 操作查询最大延迟 0.201 秒。[后摄起步](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-zh2.log) 连续切换 4 次。两轮两路均可解码 JPEG，停流状态均为 0。
4. [相隔 1.021 秒连点](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-rapid-zh.log) 触发了后摄刚开流就关闭的路径。[内核记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-repeat-kernel.log) 显示后摄停流返回 0，第二次点击后 1.406 秒前摄新会话交付首帧。再次切后摄为 2.089 秒。后摄照片亮度分位数为 25、89、127，排除了整张纯黑。计时到接收器首个缓冲，屏幕可见时延另需现场测量。Wayland 持续提交缓冲和收到回调可证明有刷新，无法判断屏幕每个像素。
5. [空缓存测试](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-cold-zh.log) 中两路拍照和切换成功，但启动期操作查询延迟达 3.577 秒，未通过 3 秒门槛。[单测 GStreamer](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/cold-gst.log) 发现 282 个插件首次扫描约 1.99 秒，复用注册表约 0.06 秒。新启动器仅在缺少注册表时先限时初始化 GStreamer。测试分开记录启动到首缓冲、注册后至首缓冲和切换耗时。启动前的扫描仍计入总耗时。
6. [GPU 日志](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/gpu-audit.log) 在 10:30 空缓存测试后摄预览期间记录 4 条 Panfrost `DATA_INVALID_FAULT`。该轮 JPEG 和接收器停流均正常，09:01 也曾有同类记录。10:36 两路 ICC 测试未再看到该错误。尚无证据将所有黑屏归因于传感器或 GPU。没有全局改动 GPU、显示或触控配置。

#### GNOME 成片的色彩标记

默认 GStreamer `jifmux` 写入 EXIF 方向，原版真机 JPEG 没有嵌入配置文件。[私有 JPEG 格式化插件](../../tools/camera/g9209jpeg.c) 包装系统 `jifmux`，保留原有 EXIF、XMP、压缩码流和时间戳。仅对 Snapshot、已知前后摄名称和方向匹配的图像，在写文件之前添加一个 APP2 段。已有 ICC、标记损坏、配置文件散列不符时保持原内容。插件的默认优先级为 0，仅相机启动器为本进程设置 257。不扫描或重写相册。

[真机试用](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-icc-trial.log) 使用与安装版相同的 ARM64 插件和临时启动脚本，在 GNOME Wayland 解码前后摄 1920×1080 JPEG 并逐字节核对 `/usr/share/color/icc/colord/sRGB.icc`。EXIF 为 8、6，亮度分位数分别为 35/62/220、27/96/136。[带 ICC 的 24 张合成色卡](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/colour-spa2-icc.log) 通过原有误差门槛。嵌入配置文件说明接收者应按 sRGB 解读。真实白平衡和色差仍需受控场景。

[全尺寸与手动控制](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/post-photo-0217.log) 验证了两路全尺寸旋转和 sRGB ICC。请求 10000 微秒、增益 2、白平衡 1.25/1.5，前后摄曝光回读分别为 9993、9996 微秒。[两轮 120 帧后摄对焦](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/af-uncontrolled.log) 均在下标 74 从扫描转到合焦，缓存位置指令均为 304，曝光 33222 微秒、模拟增益 16。场景未受控，不能由此推断实际焦面或光学防抖收益。

#### 安装、回退与复测

1. 模块与固件先核对 `modules4-front/stage/SHA256SUMS`，使用匹配 #16 的 `g9209-dual-camera.service`。当前安装目录为 `/opt/g9209-camera/kernel`。更换时先确保媒体客户端均已关闭，停用户音视频服务与套接字，再停双摄服务并留存原目录。文件替换完成后先启双摄服务，再恢复音视频服务与套接字。本轮未改动 BOOT，也未重启手机。
2. 配套使用 21:05 构建的 libcamera 与最新的 `spa2`，核对 `spa2/files.sha256`。前摄曝光修复前的 modules3 保存在 `/opt/.g9209-kernel-before-20261212-0746`，后摄快速上传修复前的版本保存在 `/opt/.g9209-kernel-before-20261212-0130`，原始 SPA 在 `/opt/.g9209-spa-before-20261212-0133.so`。回退前确认散列正确，按上述停启顺序恢复两者，保留现有版本的副本。不要选用中途试验的 RGBx 版本。
3. 在新的安装上，校验并解包 `snapshot-srgb-arm64.tar.zst`，在相机关闭时以 root 从解包目录执行 `python3 -IB install-snapshot.py --icc-plugin libgstg9209jpeg.so`。安装器验证板型、路径、系统 ICC、桌面入口和现有内容。不同的原文件会让安装中止。当前手机已安装。还原为只有 GTK 修正的版本，可恢复 `/opt/.g9209-snapshot-before-20261212-0238/snapshot-wayland`，再移出私有插件。完全撤销入口时先移出 `/usr/local/share/applications/org.gnome.Snapshot.desktop`，再移出专用启动器。保留发行版 `/usr/share/applications/org.gnome.Snapshot.desktop`。

当前使用的 GStreamer 为 Debian 13 arm64 1.26.2。交叉编译输入保留在本轮 `icc/sdk` 和 `icc/runtime`，分别为已按设备 apt 索引校验的 `libgstreamer1.0-dev`、`libgio-2.0-dev` 头文件和设备对应的三个运行库。复现时从仓库根目录执行以下命令，输出目录须不存在。

```bash
d="$PWD/src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122"
out=$(mktemp -d)
tools/camera/build-snapshot-icc.sh "$out/arm" "$d/icc/sdk" "$d/icc/runtime"
G9209_TEST_PROFILE="$d/icc/sRGB.icc" tools/camera/build-snapshot-icc.sh "$out/host"
cc -O2 -Wall -Wextra -Werror -DG9209_SRGB_PATH="\"$d/icc/sRGB.icc\"" \
  tools/camera/test-snapshot-icc.c $(pkg-config --cflags --libs gstreamer-1.0) -o "$out/markers"
"$out/markers"
```

主机复测上面的 `test-libcamera.py --desktop-spa` 时，给该命令设置 `GST_PLUGIN_PATH_1_0="$out/host"`、`GST_PLUGIN_FEATURE_RANK=g9209jpeg:257` 和 `GST_REGISTRY="$out/registry.bin"`。测试会核对 24 张照片的 ICC 散列、机型、方向和颜色。正常使用时不要全局导出这些环境变量。

在手机上，以运行 GNOME 的账户执行下面的 [Wayland 测试](../../tools/camera/test-wayland.py)。需要桌面未锁定、无人占用相机，且允许本次测试短暂打开相机。每轮只控制自己启动的 PID，用临时目录保存私有设置和测试图片，退出即清除。读取 Wayland 事件只计数，不写协议内容。测试不主动关闭用户的相机。

```sh
export XDG_RUNTIME_DIR=/run/user/0 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/0/bus
export PYTHONPATH=/opt/g9209-camera/bin
python3 -B test-wayland.py --chinese --warm-cache --camera-id '内置前摄像头' \
  --first front --switches 6 --seconds 3 --max-switch 3 --require-icc
python3 -B test-wayland.py --chinese --warm-cache --camera-id '内置前摄像头' \
  --first front --switches 3 --seconds 3 --switch-back-after 0.9 --max-switch 3 --require-icc
```

Snapshot 48.0.1 的 `src/widgets/window.rs` 在窗口首次激活后才调用 `camera.start()`。10:38 后部分远程启动只有一次窗口提交，AT-SPI 显示窗口可见但未激活，前后摄都没有新的会话。旧启动器也复现。[前台激活受阻记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-final-warm2.log) 和 [旧版对照](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/diag-old-wrapper-after.log)。应由现场点开 GNOME 相机复核，保留桌面的焦点和锁屏策略。

最终安装版本另用手机本地 Cage 嵌套 Wayland、Xvfb、原用户总线和相机门户验收。嵌套显示缺少 X11 窗口管理器，出现 ChangeProperty/Atom 警告。缓存已建立时，[快速切回再拍照](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/nested-portal-rapid.log) 通过，切回前摄 1.456 秒，重开后摄 2.401 秒，最大 GTK 查询延迟 1.537 秒，两张 ICC 正确。该环境首轮和 [新缓存后摄起步](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/nested-portal-cold.log) 均完成切换、JPEG、ICC 与停流检查，但最大操作查询延迟 4.355 和 4.240 秒，超过 3 秒门槛。嵌套显示的渲染耗时不能代表手机屏幕表现。

复测嵌套显示时使用现有桌面会话总线，传入 `--private-display`。不要在同一个 `XDG_RUNTIME_DIR` 再运行 `dbus-run-session`。首次试验时另起的辅助功能总线退出后清除了原 AT-SPI 套接字。已单独恢复 GNOME 的 AT-SPI 启动器，核对 AT-SPI 初始化返回 0、屏幕键盘仍启用、gnome-shell PID 未变化。[恢复记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/atspi-restored2.log)

#### 07:18 UTC 复查

再次经已知主机密钥的 Wi-Fi SSH 连接。仍是 #16、同一启动 ID。前一轮退出到本轮开始之间没有新开流记录和 Panfrost 报错。15:19 手机真实桌面显示应用窗口，但未激活，测试没有开始取帧，详见 [启动记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/desktop-real-0719.log)。原有的实际 GNOME 前后切换、ICC 试用及最终包嵌套测试是三组不同证据，最终版本仍需现场点开「相机」确认观感。

在同一嵌套 Wayland 环境以 Cairo 对照。前后摄 JPEG 都解码成功，但查找操作按钮耗时过长，进程占用约两个 CPU 核心，cluster0 升至 84°C，主动退出该测试。未将 Cairo 设为默认。新验收脚本在查找按钮时检查 6 秒时限，同时读取 cluster0 温度，测得 80°C 或以上就结束本次测试。该限制只影响验收程序，不改系统温控或应用设置。[退出路径实测](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/nested-guards-0726.log) 在 82°C 退出，两个接收器正常停流，未完成新一轮切换。随后[温度复核](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/idle-load-0727.log) 降至 38°C。不要把嵌套软件合成负载当作实机屏幕路径的温升数据。

#### 桌面图标启动的单次观察

2026 年 12 月 12 日 07:34 UTC 在 #16 启动 ID `0beefccc-f9db-4bb1-a0ca-71a186825d25` 上启用了临时用户服务 `g9209-snapshot-observe-0734.service`。它使用已有的 GNOME 总线，等到下一次 Snapshot 注册后采样，首次应用退出后再等 900 毫秒收集停流结果。最迟 12:23 UTC（手机 20:23）结束，不随开机启动。现场请从桌面图标启动，切到另一侧再切回，退出应用。等待时不要用自动验收程序启动 Snapshot。

[观察程序](../../tools/camera/observe-snapshot.py) 不启动应用、打开摄像头、读取输入或图像。仅在应用注册后读取两组 sysfs 计数。原来每 250 毫秒采样一次，18:40 UTC 开始改为每 100 毫秒一次，每秒最多向已注册的唯一实例发一次只读 GTK 操作列表查询，禁用自动激活。记录时间、计数变化、响应异常和汇总，不保存操作列表。[主机模拟](../../tools/camera/test-observe-snapshot.py) 覆盖切换、卡帧恢复、错误和应用退出后的停流。[手机短时验证](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/observer-dry.log) 和 [启动后复查](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/observer-status.log) 均未触发开流。

记录在手机 `/run/g9209-gnome.HPYIim87/physical.jsonl`，权限 0600，位于易失的 `/run`。需要在重启前留存。提前结束可在手机原 GNOME 会话运行 `systemctl --user stop g9209-snapshot-observe-0734`。使用 `t` 对齐同次开机 `journalctl -k -b -o short-monotonic`，并检查接收器停流状态、固件 CRC 和 Panfrost 错误。

* 只有 `waiting` 与 `deadline` 时，表示没有采集到会话。应用注册后 8 秒没有活动流且未见过帧时记录 `waiting-for-preview`，还需检查焦点与权限。
* `first-buffer-seen` 是首次采样到接收器交付计数，不能据此判断点击时刻或屏幕是否可见。短于采样间隔的会话可能漏记。
* 开流时计数连续 2 秒不变记录 `no-frame-progress`，恢复时记录 `resumed`。停流后间隔 4 秒仍无新流会记录 `idle-after-stream`，可能源于正常切至后台。
* `gtk-slow` 表示响应超过 500 毫秒。`gtk-no-reply` 包含超时或调用错误，需结合错误码、耗时和开流状态判断。开始注册时 GTK 接口可能还没有导出。

12 月 13 日 00:09:45 UTC 起，观察文件为 `/run/g9209-gnome.HPYIim87/rows-1812/preview-2315/physical-2315.jsonl`，服务为 `g9209-snapshot-observe-2315`。等待窗口内不自动打开相机。前一个窗口只有等待和到期记录。

12 月 12 日 18:40 UTC 开始的观察写入手机 `/run/g9209-gnome.HPYIim87/rows-1812/physical-1812.jsonl`，服务名为 `g9209-snapshot-observe-1812`。新记录在停流时加入 `maxProgressGapMs` 和 `maxPollMs`。前者从首次见到有效帧算到最后一次活跃采样，取两次观察到帧数增长之间的最长等待，包括尚未恢复的等待。后者衡量观察程序自身最大采样间隔。两者均无法直接测量屏幕刷新。

#### 按内核时间复核后摄

截至 07:37 UTC，[同一次启动的 46 次后摄 DMA 记录](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/stream-audit.jsonl) 包括命令行、桌面和嵌套显示测试。按上传标记分组，准备时间从 `preparing sensor` 算到 `sensor stream enabled`，不含界面等待或首帧传输。

| 路径 | 准备时间中位数 | CRC 正确 | 正常停流 | 开流后 10 毫秒内开始停流 | 排空超时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 更新前，无上传路径标记 | 9885.975 毫秒 | 15/15 | 14/15 | 1 | 1 |
| GPC3 快速上传 | 1270.464 毫秒 | 31/31 | 31/31 | 5 | 0 |

这 31 次快速上传耗时 815–972 毫秒。9 条 Panfrost 报错中，4 条落在 10:30 的后摄流内，另 5 条在后摄 DMA 周期外。10:38:01 的一次显示 `vblank wait timed out` 也在后摄周期外，比 10:38:35 的远程启动早约 34 秒。未发现 09:10 排空超时与上述两类显示故障同时出现，暂时无法推断因果关系。[时间复核](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/system-fault-times.log) · [显示告警](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/kernel-clock-audit.log)

[分析工具](../../tools/camera/stream-history.py) 仅用 `_SOURCE_MONOTONIC_TIMESTAMP` 计算驱动事件间隔，与 `dmesg --time-format raw` 对照。用 `__MONOTONIC_TIMESTAMP` 选择应用窗口附近的日志，允许前后 250 毫秒余量。以 `--observer physical.jsonl` 指定同次启动的单次观察记录时，只选择从应用注册至最后一次观察附近的事件。缺少应用注册时不统计任何周期。窗口内的流也可能来自其他客户端。正常停流不证明屏幕已显示图像。

```sh
# 手机端提取本次启动的相关条目，输出到受保护的新文件
umask 077
journalctl -k -b --no-pager -o json --output-fields=MESSAGE,_SOURCE_MONOTONIC_TIMESTAMP \
  --grep='rear DMA (preparing sensor|sensor stream enabled|stopping FLITE0|shutdown status)|73C2 (GPC3|GPIO) upload|companion SRAM CRC32|FLITE drain timed out|panfrost .*js fault|vblank wait timed out' > kernel-stream.jsonl

# 仓库根目录复核本次存档
d=src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122
python3 -IB tools/camera/stream-history.py "$d/kernel-stream-0737.jsonl" --details | diff -u "$d/stream-audit.jsonl" -
python3 -IB tools/camera/test-stream-history.py
/usr/bin/python3 -IB tools/camera/test-observe-snapshot.py
```

#### 复现模块构建

使用 #16 的构建目录和对应内核头文件。仓库中直接名为 `linux-7.4-rc5-g9209-camera-build` 的目录根部仍有 #15 产物，不能单凭目录名判断。核对 `include/generated/utsversion.h`、`.config` 和 `Module.symvers`。在旧前摄源码上复建时，发现只补接收器和版本号会漏掉 0003 的 CC PLL 时钟路径。该中间包未安装。构建脚本现在检查目标内核头文件是否有 CSIS0 时钟定义，必要时仅提取 0003 的接收器改动放进临时目录。仍需已支持该时钟的内核和设备树。

从前摄基线重走补丁后，[交叉编译和模拟测试](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/clock-chain.log) 通过。移除调试信息和 GNU build ID 后，重建的前摄、后摄和接收器三个模块均与当前安装包逐字节一致。[比对脚本](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/compare-chain.sh) · [比对结果](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/front-exposure/compare-chain.log)

## 本机产物

[#16 的 libcamera 及 IPA 签名](../../src/linux-7.4-rc5-g9209-camera-build/camera-field-20261212-2315/package/)与[暗角诊断工具](../../src/linux-7.4-rc5-g9209-camera-build/camera-incident-20261212-1812/flat/)已安装，核对该历史版本时使用[12 月 13 日 04:48 UTC 的 78 项清单](../../src/linux-7.4-rc5-g9209-camera-build/camera-field-20261213-0421/recovery/phone.sha256)。构建脚本按顺序应用主补丁、[AArch64 NEON 补丁](../../patches/camera/libcamera-0.4.0-g9209-neon.patch)、[后摄异常行修正](../../patches/camera/libcamera-0.4.0-g9209-rows.patch)和[1080p 分行处理](../../patches/camera/libcamera-0.4.0-g9209-preview.patch)，最后应用[前摄曝光稳定补丁](../../patches/camera/libcamera-0.4.0-g9209-front-ae.patch)。[逐字节回归](../../tools/camera/test-neon.cpp) 随 ARM64 构建运行。用 [PipeWire 真机拍照检查](../../tools/camera/test-pipewire-jpeg.py) 验证预览和 JPEG，测试图片只保留至单次检查结束。

12 月 12 日 01:22 UTC 基线的安装包、输入、验证脚本和证据位于 [camera-gnome-20261212-0122](../../src/linux-7.4-rc5-g9209-camera-build/camera-gnome-20261212-0122/)。在该目录运行 `sha256sum -c release.sha256` 和 `sha256sum -c evidence.sha256`。从仓库根目录用 `sha256sum -c 路径/sources.sha256` 复核源码。1 至 7 号相机补丁提供连续的构建顺序，`0003-g9209-kernel-20261211-session.patch` 是历史内核快照。

| 01:22 UTC 基线文件 | 用途 |
| --- | --- |
| `modules4-front/g9209-dual-camera-candidate.tar.zst` | #16 使用此包中的接收器、传感器模块和固件。RAW 统计工具已更新 |
| `phone.sha256`、`phone-pre-front.sha256` | 前摄更新后与更新前的 74 个手机文件散列 |
| `spa2/g9209-pipewire-1.4.2-srgb-arm64.tar.zst` | 分组后的格式列表和完整 sRGB 声明 |
| `snapshot-srgb-arm64.tar.zst` | GNOME 启动器、安装器、私有 GStreamer JPEG 插件和对应源码 |
| `test-wayland.py`、`test-early-stop`、`regression-front-final.log` | 当时的窗口激活检测、实机立即停流工具及主机回归 |
| `wifi-watch/`、`wifi-episodes.log` | 低开销记录器、测试、升级记录及本次启动的断开区间 |

下表为 [12 月 11 日 21:05 基线](../../src/linux-7.4-rc5-g9209-camera-build/camera-wifi-20261211-2105/)。仍使用其中的 IPA 模块、调校文件、服务及内核构建输入。模块、SPA 插件、libcamera 和 IPA 签名已由后续版本替换。

| 文件 | 内容 |
| --- | --- |
| `modules/g9209-dual-camera-candidate.tar.zst` | 前摄、后摄、双摄接收器、匹配 #16 的加载工具和固件 |
| `g9209-libcamera-0.4.0-colour-jpeg-arm64.tar.zst` | ARM64 libcamera、签名 IPA、两套调校与带 sRGB ICC 的全尺寸 JPEG 命令 |
| `g9209-pipewire-1.4.2-srgb-arm64.tar.zst` | GNOME 相机使用的 SPA 插件 |
| `g9209-dual-camera.service`、`60-g9209-camera-srgb.conf` | 加载服务及 PipeWire、WirePlumber 配置 |
| `trial-check*-csis21a.log`、`trial-rear-*.log` | 时钟、CSI 版本、接收包、DMA 与 SoftISP 真机记录 |
| `rear-lens.log`、`snapshot-installed.log`、`full-size-jpeg.log` | 镜头回读、安装后双摄切换与全尺寸 JPEG 重开结果 |
| `wifi-while-testing.log`、`wifi-observer-upgrade.log` | PCIe 健康采样与观察服务更新记录 |

历史模拟与签名回归仍可在 `camera-acceptance-20261211-1052/` 核对。前摄两档的实测 Bayer 和四相位原始统计见 [16:00 前摄样本](../../src/linux-7.4-rc5-g9209-camera-build/camera-usb-20261211-1557/front-bayer-measured.json)。

四档模拟亮度下的闭环测光最终灰阶为 116–120，最后 10 帧各档均无跳变。模拟日光和暖光下，灰卡位于大片红色背景中时两路中央均为 RGB (119,119,119)。竖纹和横纹目标的模拟峰位分别为 272 和 336，均准确返回，各用 17 条位置指令。所有 512 个理想峰位都通过了算法测试。

| 软件往返测试 | 平均 ΔE00 | 最大 ΔE00 |
| --- | ---: | ---: |
| 前摄 D65 | 0.124 | 2.020 |
| 前摄 A | 0.175 | 2.451 |
| 后摄 D65 | 0.200 | 1.664 |
| 后摄 A | 0.330 | 2.810 |

这些数值只量化已知输入经软件处理后的误差，不能代表手机实际拍摄色差。前摄黑电平实测和后摄独立计数等历史记录仍在 `../camera-acceptance-20261211/`。
