# Nikon Z30 实机硬件映射与 `z30-qemu` 优化依据

本文记录 2026-11-27 通过 `experimental` 分支主线 Linux 6.18.65（经原厂 EG 交接启动、保留原厂 RTOS 内存不覆盖）在 Z30 C 1.20 真机上只读采集到的 CPU、MMU L1 页表、NOR Bank 分区及核心外设硬件规格，用于指导 `z30-qemu` 模拟机向真机靠拢。

> 说明：仅记录抽象后的硬件地址、寄存器 ID/能力位与内存映射规格，不包含任何原厂固件内容、NVRAM 或机身校准数据。

---

## 1. CPU 与中断控制器

| 项目 | Z30 真机实测 | `z30-qemu` 现状 | 建议改造 |
| --- | --- | --- | --- |
| CPU 核心 | 双核 **ARM Cortex-A7 r0p5**（`implementer=0x41`, `variant=0x0`, `part=0xC07`, `rev=5`，即 `MIDR=0x410FC075`） | 双核 Cortex-A15 | 切换为 `cortex-a7`（保留 `idiva/idivt/lpae` 与双核） |
| `MPIDR` | `0x80000F00` / `0x80000F01`（Cluster 15, Core 0/1） | `0x80000000` / `0x80000001` | 按需对齐集群号 |
| 通用定时器 | `CNTFRQ = 48,000,000` Hz，原厂节拍中断 `[0xC18EB07C] = 29`（PPI 13） | 48 MHz | 已一致 |
| 中断控制器 | **ARM GIC-400 r0p1**，`CBAR = 0x04300000`<br>`GICD = 0x04301000`（`TYPER = 0x0000FC27`：**256 中断**、2 CPU、安全扩展；`IIDR = 0x0100143B`）<br>`GICC = 0x04302000`（`IIDR = 0x0102143B`） | `CBAR = 0x2C000000`<br>`GICD = 0x2C001000`<br>`GICC = 0x2C002000` | 将 GIC 基址迁至 `0x04300000`，`num-irq` 设为 256 |
| 看门狗 | **ARM SP805 r1p0** @ `0x0426C000`<br>`PID0..3 = 05 18 14 00`，`CID0..3 = 0D F0 05 B1` | 未建模 | 接入 QEMU 现有 `arm_sp805` 或实现 PrimeCell ID + 控制寄存器 |

---

## 2. 运行时 L1 页表与完整内存 / MMIO 分布

实机原厂运行时的 L1 页表位于 `TTBR0 = 0xC2AD4000`（16 KiB，4096 项）：
- **表项类型统计**：`Fault = 1469`、`L2 Page Table = 0`、`1 MiB Section = 2627`（全程纯 1 MiB Section，无二级页表）。
- **与原厂开机页表（`0x10030000`）的唯一差异**：仅 7 项变化——`VA 0x10000000–0x106FFFFF`（7 MiB）从 `PA 0x10000000` 重映射到 **`PA 0xCC400000–0xCCAFFFFF`**（`PrivRO`，`Normal(O:NC, I:WB-WA)`）。

### 2.1 全机 L1 映射表（19 个合并区间）

| VA 范围 | PA 范围 | 大小 | 权限 / 属性 | 用途 |
| --- | --- | ---: | --- | --- |
| `04000000–043FFFFF` | 恒等 | 4 MiB | `PrivRW XN=1` Strongly-ordered | **[MMIO]** 启动 SRAM、SP805 (`0x0426C000`)、GPIO (`0x04282000`)、GIC-400 (`0x04300000`) |
| `10000000–106FFFFF` | `CC400000–CCAFFFFF`* | 7 MiB | `PrivRO XN=0` Normal(O:NC,I:WB-WA) | EG 代码区（开机搬入 DRAM，可经 `0xCC400000` 别名改写） |
| `10700000–13FFFFFF` | 恒等 | 57 MiB | `PrivRO XN=0` Normal(O:NC,I:WB-WA) | EG 其余区及 NOR Flash（实机只读，写入丢弃） |
| `14000000–189FFFFF` | `C7A00000–CC3FFFFF`* | 74 MiB | `PrivRW XN=0 S=1` Cacheable | `C7A00000` 非缓存 DRAM 的缓存别名 |
| `18A00000–19AFFFFF` | `CD900000–CE9FFFFF`* | 17 MiB | `PrivRW XN=0 S=1` Cacheable | `CD900000` 非缓存 DRAM 的缓存别名 |
| `20000000–2FFFFFFF` | 恒等 | 256 MiB | `PrivRW XN=1` Strongly-ordered | **[MMIO]** 主外设区（显示、SD0/SD1、DWC3 USB 等） |
| `30000000–321FFFFF` | `80400000–825FFFFF`* | 34 MiB | `PrivRW XN=0 S=1` Cacheable | `80400000` 非缓存 DRAM 的缓存别名 |
| `32200000–33FFFFFF` | `88800000–8A5FFFFF`* | 30 MiB | `PrivRW XN=0 S=1` Cacheable | `88800000` 非缓存 DRAM 的缓存别名 |
| `34000000–3A3FFFFF` | `CEA00000–D4DFFFFF`* | 100 MiB | `PrivRW XN=0 S=1` Cacheable | `CEA00000` 非缓存 DRAM 的缓存别名 |
| `80000000–800FFFFF` | 恒等 | 1 MiB | `PrivRW XN=1` Strongly-ordered | **[MMIO]** 协处理器 / IPC 窗口 |
| `80100000–825FFFFF` | 恒等 | 37 MiB | `PrivRW` Non-cacheable | 协处理器 / DMA DRAM |
| `82600000–887FFFFF` | 恒等 | 98 MiB | `PrivRW` Cacheable | DRAM |
| `88800000–8A5FFFFF` | 恒等 | 30 MiB | `PrivRW` Non-cacheable | DMA DRAM |
| `8A600000–BF2FFFFF` | 恒等 | 845 MiB | `PrivRW` Cacheable | 图像缓冲 DRAM |
| `BF300000–C17FFFFF` | 恒等 | 37 MiB | `PrivRW` Non-cacheable | DMA DRAM |
| `C1800000–C79FFFFF` | 恒等 | 98 MiB | `PrivRW` Cacheable | 原厂 RTOS 主 RAM（scatter / bss / 堆 / 页表） |
| `C7A00000–CC3FFFFF` | 恒等 | 74 MiB | `PrivRW` Non-cacheable | DMA DRAM |
| `CC400000–CD8FFFFF` | 恒等 | 21 MiB | `PrivRW` Cacheable | EG 7 MiB 副本可写别名 + 扩展区 |
| `CD900000–FFFFFFFF` | 恒等 | 807 MiB | `PrivRW` Non-cacheable | 显示叠加层等 DMA 缓冲 |

### 2.2 64 MiB NOR Flash Bank 分区（来自 `0xC1880888`）

- Bank 0 / 1：`0x10000000`，大小 `0x00020000`（128 KiB 引导区）
- Bank 2：**`0x10020000`，大小 `0x02940000`**（约 41.25 MiB，EG 主固件区；`z30-qemu` ROM 区已扩至该尺寸）
- Bank 3 – 26：`0x12960000–0x13FFFFFF`（含 Bank 11–16 的 A/B 双副本区、Bank 24 `0x00900000` 及 Bank 25/26 `0x13E80000` 尺寸 `0x00180000`）

---

## 3. 核心外设真机寄存器快照

### 3.1 显示控制器 LCD 实例（`0x20144000`）
- `+0x0204`（分辨率）：`0x01E002D0`（720 × 480）
- `+0x2110`（叠加层使能）：`0x00000001`（**`z30-qemu` 此前未建模**）
- `+0x2200`（叠加层格式）：`0x00030016`
- `+0x2440` / `+0x24C0`（颜色 / Alpha 平面）：`0xED127000` / `0xED1CFC00`
- `+0x2500` / `+0x2540`（行距）：`0x5A0`（1440）/ `0x2D0`（720）
- 另见 [ready-banner.md](ready-banner.md) 与 [3d-tracking.md](3d-tracking.md)：真机 GPU 对像素缓冲有对齐要求（未对齐直接不画），且取景层按脏区局部重绘（不会每帧清整屏）。

### 3.2 SDHCI 控制器与 Milbeaut 桥接寄存器（SD0 / SD1）
- **SD0（SD 卡槽）**：基址 `0x2A100000`，GIC IRQ **230**（SPI 198）
  - `PRESENT (+0x24) = 0x01FF0000`
  - `CAPS (+0x40) = 0x21EA328C`，`CAPS2 (+0x44) = 0x00002003`
  - `HOST_VER (+0xFC) = 0x01020000`（SDHCI Spec v3.00）
  - 桥接寄存器（`+0x200` 起）：`+0x200 = 0x1`、`+0x208 = 0x8`、`+0x210 = 0x6`、`+0x220 = 0x010C3200`、`+0x230 = 0x1`
- **SD1（BCM43455 SDIO Wi-Fi）**：基址 `0x2A200000`，GIC IRQ **233**（SPI 201）
  - `PRESENT (+0x24) = 0x01DF0000`，`CAPS/CAPS2/HOST_VER` 与 SD0 相同
  - 桥接寄存器（`+0x200` 起）：`+0x200 = 0x1`、`+0x208 = 0x8`、`+0x210 = 0x00030204`、`+0x220 = 0x010C3200`、`+0x230 = 0x1`

### 3.3 USB 3.0 DRD（Synopsys DWC3 + Socionext Glue）
- **DWC3**：基址 `0x2AA00000`，GIC IRQ **236**（SPI 204）
  - `GSNPSID (+0xC120) = 0x5533290A`（DWC3 v2.90a）
  - `GHWPARAMS0..7 (+0xC140..+0xC15C)`：`0x40204048`、`0x0160C93B`、`0x00000001`、`0x028C5085`、`0x47822004`、`0x04202088`、`0x00DE8020`、`0x0485054E`
  - `GHWPARAMS8 (+0xC600) = 0x000000DE`
  - `GUSB2PHYCFG0 (+0xC200) = 0x00102500`，`GUSB3PIPECTL0 (+0xC2C0) = 0x11080002`
- **Socionext USB Glue (`0x2AA20000`)**：`+0x00 = 0x00000408`、`+0x04 = 0x1C1C7F05`、`+0x08 = 0x00000010`、`+0x0C = 0x00000000`

### 3.4 CRG 时钟/复位（`0x04281000`）、GPIO（`0x04282000`）与 RTOS 中断分发
- **CRG (`0x04281000–0x04281068`)**：21 个非零控制字（`0x0428105C = 0x1` 保持 ARM926 复位），完整快照见本地 `build/z30-hw-capture/round3_irq_crg_gpio.json`。
- **GPIO (`0x04282004–0x04282038`)**：12 个非零端口字（`0x04282014 = 0x00004601`，bit 14 为 `WL_REG_ON`）。
- **原厂 GIC 一级中断表 (`0xC2A1C7EC`, 256 项)**：
  - `IRQ 29`（PPI 13，通用定时器）→ `0x100395DC`
  - `IRQ 0 / 2` 与全部 `SPI 1–223`（`IRQ 33–255`）统一指向 RTOS 二级分发器 `0x10038CFC`
  - `IRQ 1`（SGI 1，核间 IPI）原厂为 `0x100527A8`（交接后被 `linuxboot` 替换为停车循环）
- **原厂 RTOS 二级中断表 (`0xC2ABC458`, 256 项)**：共 151 个非默认外设 ISR（默认桩 `0x1019DFA5` 占 74 项），完整列表见本地 `build/z30-hw-capture/round4_irq2_disp0_rtos.json`，其中已确认/成组的外设中断包括：
  - `IRQ 0 / 2`（SGI）：`0x10051868` / `0x1005186C`
  - `IRQ 45–48`（SPI 13–16）：4 通道组（`0x1007EE0F–0x1007EF5B`）
  - `IRQ 49–64`（SPI 17–32）：16 通道组（`0x101FFB21–0x101FFAC7`）
  - `IRQ 65–80`（SPI 33–48）：16 通道组（`0x101D45CD–0x101D4627`）
  - `IRQ 142–157`（SPI 110–125）：16 通道组（`0x10068551–0x1006854B`）
  - `IRQ 169–183`（SPI 137–151）：15 通道组（`0x1005B903–0x1005B821`）
  - `IRQ 192–211`（SPI 160–179）：成对 TX/RX 通道组（`0x1006801D–0x10068013`）
  - `IRQ 230`（SPI 198）：`0x102AA12B`（**SD0 Milbeaut SDHCI**）
  - `IRQ 236`（SPI 204）：`0x1031AD7F`（**DWC3 USB 3.0**）
- **交接瞬间原厂 RTOS 关键状态字**：`IMG_SURFACE (0xC18200C0) = 0xD0959600`（与 `z30-qemu` 一致）、`DRAW_TARGET (0xC1808758) = 2`、`DISP_SRC_FLAG (0xC18200DC) = 1`、`CARD_LOADER_CELL (0xC1832D30) = 0xC2C88100`。

---

## 4. `z30-qemu` 优化优先级建议

1. **MMU / DRAM 7 MiB 拷贝映射 + 高区只读丢弃**：让 `0x10000000..0x106FFFFF` 映射到 `0xCC400000` 可写 DRAM，`0x10700000+` 写入静默丢弃，从而在 `z30-qemu` 中直接运行 `WL.PATCH` 卡加载器。
2. **SD0 标准 SDHCI 3.00 虚拟卡**：在 `0x2A100000`（IRQ 230）挂 QEMU 内置 `generic-sdhci` 并填入实测 `CAPS/CAPS2`，让原厂文件系统和 Linux 都能直接读虚拟 SD 镜像。
3. **CPU / GIC / SP805 对齐真机**：CPU 改 `cortex-a7`、GIC-400 迁至 `0x04300000`（256 中断）、在 `0x0426C000` 补 SP805 看门狗。
4. **显示与 GPU 行为贴近真机**：补上 `0x20146110` 叠加层使能位；在渲染器里增加像素缓冲对齐检查告警/拒绝，并提供“不每帧全清屏”的局部重绘模式以复现残影与刷新类问题。
