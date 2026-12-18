# 云创色彩 / Cloud Color（基于 `z30-direct-isp-tool` 的 `.NP3` 1 KiB 硬件直出独立入口）

日期：2026-12-14。固件：Z30 C1.20。**已在 Z30 实机验证通过**（扩展菜单选择、`i` 菜单原生横向拨盘条快速切换、小灯笼第 8 标签页共存、0 ms 硬件直出）。

本功能的 1 KiB Direct-ISP 硬件色彩管线方案与 `.NP3` 编译流程来源于 **[z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool)**（MIT）；如需查看详细的实拍对比图、色差（ΔE）评测数据与转换效果，请移步 **[z30-direct-isp-tool 仓库](https://github.com/Miku-Z/z30-direct-isp-tool)**。在机身侧，本功能将其与原有的 **照片 LUT（64 MiB / NU20 CPU 3D LUT）** 完全解耦，提供独立的 SD 卡目录、独立配置文件、独立扩展菜单页面以及 `i` 菜单原生横向拨盘条，两套色彩管线互不抢占槽位。

---

## 一、使用前准备：先用 `z30-direct-isp-tool` 转换 `.NP3`

> **注意**：尼康云创 / 灵活色彩的原始 `.NP3`（`0300` 格式）**不能直接放入 `Z30\NP3\` 目录**，必须先在电脑端转换为 1 KiB Direct-ISP `.YF4` 硬件表文件。

1. 前往 **[z30-direct-isp-tool Releases](https://github.com/Miku-Z/z30-direct-isp-tool/releases)** 下载最新版本。
2. 将你的 `.NP3` 预设放入工具的 `input_np3\` 目录，双击运行 `run.bat`（配合本机已安装的 Nikon NX Studio 自动无头渲染 Hald 色卡并编译拟合，输出 1,024 字节的 1 KiB `.YF4` 硬件表，包含 `MP01 + HS01 + RG01` 完整标定参数）。
3. 在相机 SD 卡的 `Z30\` 下新建目录 `Z30\NP3\`，将转换得到的 1 KiB `.YF4` 文件重命名后放进去：
   - 推荐命名：`B01.YF4` ~ `B16.YF4`（共 16 个槽位）
   - 同时兼容：`B1.YF4` ~ `B9.YF4`、`C1.YF4` ~ `C9.YF4`
4. 原有的 64 MiB / NU20 `.cube` 3D LUT 仍放在 `Z30\LUT\LUT01..16.YF4`，两套文件完全独立、互不干扰。

---

## 二、机内用法

### 1. 扩展菜单入口
进入 **扩展菜单 → 图像效果 → 云创色彩**（繁体「雲創色彩」，英文 `Cloud Color`）：
- 自动扫描 `Z30\NP3\`，仅列出 `OFF` 与卡上实际存在的有效 1 KiB `.YF4`，每行显示 `B01 <YF4 文件头预设名>`。
- 选择后立即保存到卡根目录的独立配置 **`WL-NP3.CFG`**（tag `WNP1`），并通过安全的 `0x0526` 优化校准轻推实时刷新 60fps 硬件取景预览。
- 卡文件构建（`WL.PATCH`）开机时会自动扫描 `Z30\NP3\` 并恢复上次选中的槽位。

### 2. `i` 菜单原生横向拨盘条
1. 进入相机 **自定义设定 f1 → 自定义 i 菜单**，将 **云创色彩** 分配到第 1 页或第 2 页任意格子。
2. 在拍摄界面按 `i` 键点开「云创色彩」，即弹出与原厂优化校准同款的底部横向拨盘条：
   - 支持方向键、前后指令拨盘与触摸快速切换；
   - 顶部标题栏实时显示 `NP3: OFF` 或 `B01 <预设名>`；
   - 切换时仅更新内存状态与安全预览刷新，离开拨盘条时统一写一次 `WL-NP3.CFG`，避免快速切换卡顿。

### 3. 标准基底自动保护
- `z30-direct-isp-tool` 拟合出的 1 KiB 硬件表以尼康原厂 **「标准（Standard）」** 优化校准为基准。
- 当云创色彩开启（`B01..B16`）且相机处于空闲取景态时，后台守护任务会自动确保原厂优化校准（`0x0526`）保持在 **标准 (`1`)**，防止在「黑炭 / 单色 / 鲜艳」等创意校准上重复叠加造成偏色。
- 关闭云创色彩（设为 `OFF`）后，原厂优化校准恢复完全自由切换。

---

## 三、与「照片 LUT（64 MiB / NU20）」对照

| 项目 | 云创色彩（Cloud Color） | 照片 LUT（Photo LUT） |
| --- | --- | --- |
| 预设来源 | 经 [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool) 转换的 `.NP3`（1 KiB `.YF4`） | `.cube` 3D LUT（64 MiB / NU20 `.YF4`） |
| SD 卡目录 | `Z30\NP3\B01..16.YF4` | `Z30\LUT\LUT01..16.YF4` |
| 配置文件 | `WL-NP3.CFG`（`WNP1`） | `WL-PLUT.CFG`（`WPL2`） |
| 执行管线 | EXPEED 6 MIPU 硬件直出（0 ms） | ARM 双核零拷贝 3D LUT（JPEG 编码前） |

- 单独使用云创色彩时，保持「照片 LUT」为 `OFF`，取景、拍照与录像均走 0 ms 硬件直出。
- 单独使用照片 LUT 时，保持「云创色彩」为 `OFF`，行为与原版 100% 一致。
- 两者同时开启时，静态拍照会先在 MIPU 硬件层应用云创色彩，再于 JPEG 编码前叠加照片 3D LUT。

---

## 四、模块结构与底层实现详解

### 1. 整体架构与数据流

```mermaid
flowchart LR
    SD["SD 卡 Z30\\NP3\\B01..16.YF4\n(1 KiB: MP01 + HS01 + RG01)"] -->|"开机 / 打开菜单扫描\nDMA 64B 对齐读取"| CACHE["np3_cache (13,508 B)\n16 槽 × (标志 + 标题 + 808 B 表)"]
    CACHE --> UI["cloud_np3_ui.py\n扩展菜单页 (PAGE 992)\nWL-NP3.CFG (WNP1)"]
    CACHE --> IMENU["imenu_page2.py\ni 菜单第 7 项 (0x56)\nState-2 单行横向拨盘条"]
    UI -->|"np3_apply_preview\n(安全 0x0526 轻推)"| BUF["np3_mipu_buf (808 B)\n独立硬件直出缓冲"]
    IMENU -->|"imenu_strip_cb0\n(退出时延迟写盘)"| BUF
    GUARD["_np3_std_guard_tick_asm\n(IMU 守护: 锁 0x0526=1 标准)"] -.->|"防黑炭/创意基底污染"| BUF
    BUF -->|"r3 bit 1 = 1\nPhoto LUT 关闭或拍照非 Direct-ISP"| GATE["photo_lut.py mipu_gate\n0x100C93B6 (LV + Still)"]
    GATE --> HW["EXPEED 6 MIPU 硬件直出\n(CMAT + RGB65 + HS01 + Y2C)"]
```

### 2. 各模块职责与接口细节

#### （1）独立核心：`src/z30_extensions/features/photo/cloud_np3.py`（267 行）
完全独立于原有 64 MiB / NU20 Photo LUT 查表代码，通过 `cloud_np3_control['core_cell']` 暴露 4 个 Thumb-2 入口表：

| 入口偏移 | 函数 | 说明 |
| --- | --- | --- |
| `+0` | `np3_scan_slots(force)` | 带原子 CAS 锁（`ldrex/strex`）扫描 `Z30\NP3\`，按 `B01..16.YF4` → `B1..9.YF4` → `C1..9.YF4` 顺序打开；`FS_READ` 前后执行 `CACHE_CLEAN_INVALIDATE` 保证 DMA 缓存一致性；校验 `YF4_MAGIC` + `MIPU_MAGIC` + `MIPU_FLAG_DIRECT_ISP`，缓存预设标题（`+48..+79`）与完整 `MP01+HS01+RG01`（808 B）到 `np3_cache` |
| `+4` | `np3_apply_preview(state, slot, flags)` | 槽位为 `0` 时清空 `np3_mipu_buf`；槽位 `1..16` 时从 `np3_cache` 零 SD I/O 拷贝至 `np3_mipu_buf` 并递增双实例 `stock_snap` 的 `SNAP_GEN`。**绝不在 UI 线程调用 `LV_REFRESH`/`LV_COMMIT`**（避免与 LiveView 竞争死锁），复用 `plut_apply_preview` 同款 `0x0526` 轻推（开启时自动落回 `1 = Standard`） |
| `+8` | `np3_slot_name(slot)` | 返回缓存的 ASCII 预设标题指针（`0` 返回 `"OFF"`，空槽返回 `"(Empty)"`），供菜单与 `i` 菜单标题栏零 I/O 读取 |
| `+12` | `np3_next_slot(cur_slot, delta)` | 在 `0..16` 之间跳过空槽步进，供列表组装与循环切换使用 |

- **开机恢复（`_np3_boot_asm`）**：卡文件构建挂入 `plan.on_load`，开机扫描 `Z30\NP3\`、读取 `WL-NP3.CFG` 并将上次选中的 `B01..B16` 装入 `np3_mipu_buf`。
- **标准基底守护（`_np3_std_guard_tick_asm`）**：挂入 `plan.imu_extras`，仅在开机 2 s 后、空闲取景态（`VG_UI_PHASE ∈ {1,2}`, `VG_VIEW_KIND == 0`, `AF_WORKING == 0`）且 `np3_mipu_buf` 有效时检查 `PROP_GET(0x0526)`，若非 `1`（标准）则切回 `1` 并递增 `SNAP_GEN`。整机 Flash 构建（`ram_offset is not None`）额外在入口校验 `MENU_BLOCK_CELL != 0`，防止早期空指针访问。

#### （2）扩展菜单页面：`src/z30_extensions/features/photo/cloud_np3_ui.py`（166 行）
- **页面与持久化**：独立页面编号 `PAGE_INDEX = 992`，挂载于 `扩展菜单 → 图像效果 → 云创色彩`；设置持久化至 `A:\WL-NP3.CFG`（魔数 `WNP1 = 0x31504E57`），与 `WL-PLUT.CFG` 完全隔离。
- **文字槽与滚动机制**：
  - 根标签与当前值占用 2 个独占高位文字槽（`np3_root = 282`, `np3_value = 283`，全部通过 `movw` 加载）；
  - 列表 8 行显示槽（标签 + 选中 `*` 标记）仅在打开/绘制/滚动时复用共享池 `plut_rows`（`289..299`）与 `choice6`（`263, 274..277`），不与全局刷新冲突；
  - `np3_header` 按卡上实际有效数量动态改写页头副本，并接入 `menu/framework.py` 的统一 `rows_build_hook`（`0x1045C99C`），支持按键、拨盘与触摸滚动。

#### （3）`i` 菜单原生横向拨盘条：`src/z30_extensions/features/photo/imenu_page2.py`
- 注册第 7 个扩展项 `np3`（`code = 0x56`, `vkey = 0xFE07`），从 12 槽动态载波池 `CARRIER_POOL` 借用空闲载波（不与同页原厂项冲突）。
- 进入 State-2 时通过 `STRIP_SET_TYPE(4)` + `STRIP_SET_ITEMS` 构造单行横向拨盘条，仅列出 `OFF` 与卡上实际存在的有效槽位；复用 `PLUT_TITLE_SLOT`（287）与 `STRIP_TW` 居中空格补齐机制，切换 `B01 <name>` 时不留尾像素残影。
- 拨盘/方向键/触摸实时走 `imenu_strip_cb0` 刷新内存预览并置位 `STRIP_DIRTY` bit 5（`32`），退出拨盘条时由 `imenu_strip_exit` 一次性写入 `WL-NP3.CFG`。

#### （4）`photo_lut.py` 极薄桥接与菜单注册（`framework.py` / `slots.py` / `text.py`）
- **独立 RAM 缓冲**：在 `photo_lut.ram_layout()`（Flash 构建经 `ramify` 寻址，Card 构建直接 `plan.alloc`）增加 3 块独立 64-byte 对齐缓冲：`np3_mipu_buf`（808 B）、`np3_cache`（13,508 B）、`np3_hdr_buf`（512 B）。
- **零侵入 `mipu_gate` 桥接**：
  - 原有 64 MiB / NU20 照片 LUT 的加载、零拷贝 WBWA 通道、Thumb-2 查表内核与取景预览代码**一行未改**；
  - 仅在 `mipu_still_chk` / `mipu_still_hit` / `mipu_lv_hit` 中当原 Photo LUT 关闭（或拍照非 Direct-ISP）时检查 `np3_mipu_buf`，并通过 `plut_mipu_overlay` 的 `r3 bit 1` 选择读取 `np3_mipu_buf`（`r3 = 2` 取景，`r3 = 3` 拍照）。
- **`menu/slots.py`、`menu/text.py`、`menu/framework.py`**：分配高位槽 `282`/`283`、添加简繁词条「云创色彩 / 雲創色彩」、将 `np3` 挂入「图像效果」分类、滚动页集合及 `imenu_page2` 扩展列表。

---

## 五、后续展望

- **转换功能合入图形化构建器（GUI Builder）**：当前阶段需要借助独立的 [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool) 完成 `.NP3` → 1 KiB `.YF4` 转换；后续计划将这套转换管线直接整合进 WonderLantern Z30 图形化构建器的独立「云创 / `.NP3` 导入」入口，实现在构建器内一站式导入 `.NP3` 并直接写入 SD 卡 `Z30\NP3\`，彻底省去跨工具操作。
- **专属视觉图标与快捷键**：后续可为 `i` 菜单补充云创专属 `B01..B16` 图标，并评估在 Fn+拨盘快捷条中提供云创切换支持。
