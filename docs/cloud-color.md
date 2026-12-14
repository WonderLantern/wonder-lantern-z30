# 云创色彩 / Cloud Color（1 KiB Direct-ISP `.NP3` 独立入口）

日期：2026-12-14。固件：Z30 C1.20。**已在 Z30 实机验证通过**（扩展菜单选择、`i` 菜单原生横向拨盘条快速切换、小灯笼第 8 标签页共存、0 ms 硬件直出）。

本功能将 **1 KiB Direct-ISP 硬件直出预设**（由 `.NP3` 灵活色彩 / 尼康云创配方编译生成的 1,024 字节 `.YF4`）从原有的 **照片 LUT（64 MiB / NU20 CPU 3D LUT）** 中完全分离出来，提供独立的 SD 卡目录、独立的配置文件、独立的扩展菜单页面以及独立的 `i` 菜单横向拨盘条，两套色彩系统互不抢占槽位。

---

## 一、SD 卡文件准备

1. 在 SD 卡的 `Z30\` 下新建目录 `Z30\NP3\`。
2. 将编译好的 1 KiB Direct-ISP `.YF4` 文件放入 `Z30\NP3\`，按槽位命名：
   - 推荐命名：`B01.YF4` ~ `B16.YF4`（共 16 个槽位）
   - 同时兼容：`B1.YF4` ~ `B9.YF4`、`C1.YF4` ~ `C9.YF4`
3. 校验要求：文件头需包含有效的 `YF4` + `MP01` 块并置位 `MIPU_FLAG_DIRECT_ISP`（支持附带 `HS01` 32 扇区色相表与 `RG01` 3×65 点 12-bit 曲线，共 1,024 字节）。普通 64 MiB / NU20 `.cube` LUT 仍放在 `Z30\LUT\LUT01..16.YF4`，不会被云创目录误加载。

> 可使用外部 `.NP3` 编译工具（如 [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool)）将 `.NP3` 灵活色彩 / 云创配方直接转换为 1 KiB Direct-ISP `.YF4`。

---

## 二、机内用法

### 1. 扩展菜单入口
进入 **扩展菜单 → 图像效果 → 云创色彩**（繁体「雲創色彩」，英文 `Cloud Color`）：
- 列表自动扫描 `Z30\NP3\`，仅显示 `OFF` 与卡上实际存在的有效槽位，每行显示 `B01 <YF4 文件头中的预设名>`。
- 选择后立即写入卡根目录的独立配置 **`WL-NP3.CFG`**（tag `WNP1`），并通过安全的 `0x0526` 优化校准轻推实时刷新 60fps 硬件取景预览。
- 卡文件构建（`WL.PATCH`）开机时会自动扫描 `Z30\NP3\` 并恢复上次选中的槽位，无需每次开机重新进入菜单。

### 2. `i` 菜单原生横向拨盘条
1. 进入相机 **自定义设定 f1 → 自定义 i 菜单**，将 **云创色彩** 分配到第 1 页或第 2 页的任意格子。
2. 在拍摄界面按 `i` 键点开「云创色彩」，即弹出与原厂优化校准同款的底部横向拨盘条：
   - 支持方向键、前后指令拨盘与触摸快速切换；
   - 顶部标题栏实时显示 `NP3: OFF` 或 `B01 <预设名>`；
   - 切换过程中仅修改内存状态并触发安全预览刷新，离开拨盘条时统一写一次 `WL-NP3.CFG`，避免高频切换卡顿。

### 3. 标准基底自动保护
- 1 KiB Direct-ISP 硬件表是基于尼康原厂 **「标准（Standard）」** 优化校准基底标定拟合的。
- 当云创色彩处于开启状态（`B01..B16`）且相机处于空闲取景态时，后台守护任务（`_np3_std_guard_tick_asm`）会自动确保原厂优化校准（`0x0526`）保持在 **标准 (`1`)**，防止用户在「黑炭 / 单色 / 鲜艳」等创意校准下叠加云创造成偏色。
- 将云创色彩设为 **`OFF`** 后，原厂优化校准完全恢复自由切换。

---

## 三、与「照片 LUT（64 MiB / NU20）」的关系

| 项目 | 云创色彩（Cloud Color） | 照片 LUT（Photo LUT） |
| --- | --- | --- |
| SD 卡目录 | `Z30\NP3\B01..16.YF4` | `Z30\LUT\LUT01..16.YF4` |
| 配置文件 | `WL-NP3.CFG`（`WNP1`） | `WL-PLUT.CFG`（`WPL2`） |
| 执行管线 | EXPEED 6 MIPU 硬件直出（0 ms） | ARM 双核零拷贝 3D LUT（JPEG 编码前） |
| 适用场景 | `.NP3` 灵活色彩 / 云创日常零延迟连拍 | 任意 `.cube` 3D 电影 LUT 无损查表 |

- **单独使用云创色彩时**：保持「照片 LUT」为 `OFF`，取景、拍照与录像均走 0 ms 硬件直出。
- **单独使用照片 LUT 时**：保持「云创色彩」为 `OFF`，与原版 Photo LUT 行为 100% 一致。
- **同时开启时**：静态拍照会先在 MIPU 硬件层应用云创色彩，随后在 JPEG 编码前再叠加 64 MiB / NU20 照片 LUT（取景优先显示照片 LUT 预览）。

---

## 四、模块结构与实现摘要

- **`src/z30_extensions/features/photo/cloud_np3.py`**：独立核心逻辑，负责 `Z30\NP3\` 扫描与缓存（`np3_cache`）、1 KiB 硬件表加载与安全 `0x0526` 预览刷新（`np3_apply_preview`）、开机恢复（`_np3_boot_asm`）及标准基底守护（`_np3_std_guard_tick_asm`，整机 Flash 构建带 `MENU_BLOCK_CELL` 空指针保护）。
- **`src/z30_extensions/features/photo/cloud_np3_ui.py`**：扩展菜单滚动列表页（`PAGE_INDEX = 992`），占用高位空闲文字槽 `282`/`283`，打开页面时复用共享池 `plut_rows` 与 `choice6`。
- **`src/z30_extensions/features/photo/imenu_page2.py`**：注册第 7 个 `i` 菜单扩展项（`code=0x56`, `vkey=0xFE07`），复用 State-2 单行横向拨盘条与动态标题槽 `287`。
- **`src/z30_extensions/features/photo/photo_lut.py`**：仅保留极薄桥接（在 `ram_layout()` 分配独立缓冲、在 `mipu_gate` / `plut_mipu_overlay` 通过 `r3 bit 1` 切换读取 `np3_mipu_buf` 并调用 `cloud_np3.install(...)`），不改动原有 64 MiB / NU20 查表与零拷贝流水线。
