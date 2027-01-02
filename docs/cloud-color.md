# 云创色彩 / Cloud Color（基于 `z30-direct-isp-tool` 的 `.NP3` 1 KiB 硬件直出独立入口）

日期：2026-12-18。固件：Z30 C1.20。**已在 Z30 实机验证通过**：扩展菜单选择、`i` 菜单原生横向拨盘条快速切换、与小灯笼第 8 标签页共存；旧引擎转换的预设在取景和拍照下均正常。白盒引擎（2026-12-22 起）的输出还没有在本项目里实机验证，文件格式与之前相同。

> 本次新增的统一配置、历史定位、灰显、优化校准恢复和加载失败回退只做了离线验证。上面的实机记录对应旧版。

本功能的 1 KiB Direct-ISP 硬件色彩管线方案与 `.NP3` 编译流程来源于 **[z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool)**（本仓库引入的历史版本沿用原 MIT / MIT-NC 授权；原仓库自 `3643d75` 起已切换为对齐 WLCL 2.0 条款的 Z30 Direct-ISP Community License 2.0，详见 `THIRD_PARTY_NOTICES.md`）；详细的实拍对比图与色差（ΔE）评测请看该仓库。现在转换已经内置在 WonderLantern Z30 打包器的「云创色彩」页签里。在机身侧，本功能与 **照片 LUT（DLTP v5 / 64 MiB CPU 3D LUT）** 分开实现，有独立的 SD 卡目录、扩展菜单页面和 `i` 菜单横向拨盘条。两者**互斥**：任何入口选了其中一个，另一个会自动变成 `OFF`（见第三节）。

---

## 一、使用前准备：用打包器把 `.NP3` 转换写卡

> **注意**：`.NP3` **不能直接放进 `Z30\NP3\`**，必须先转换成 1,024 字节的 Direct-ISP `.YF4`（`MP01 + HS01 + RG01`）。

1. 打开 WonderLantern Z30 打包器，切到 **「云创色彩」** 页签。转换用内置的白盒引擎，不需要 NX Studio，也不用下载别的文件。
2. 只支持 **`0310` Flexible Color** 配方。`0300` 经典优化校准、其他基底，以及改过旧版「色相」滑块的配方会提示不支持。
3. 点选「内置配方」（16 个，来自尼康云创，注明创作者），或「选择 .NP3 文件…」添加自己的，两种可以混选，合计最多 16 个，可逐个修改名称（ASCII，最多 31 字符）。
4. 在「写入 SD 卡 Z30\NP3\（B01 ~ B16）」一栏选存储卡或输出目录，点起始槽位，再点「写入」。文件依次写成 `B01.YF4` ~ `B16.YF4`；覆盖已有槽位前会提示。macOS 上会先申请读卡权限。
5. 写到本地目录时，把其中的 `Z30/NP3` 文件夹复制到存储卡根目录。

相机同时兼容旧命名 `B1.YF4` ~ `B9.YF4`、`C1.YF4` ~ `C9.YF4`。照片 LUT 的 `.cube` 表仍放在 `Z30\LUT\LUT01..16.YF4`，两套文件互不干扰。

### 引擎精度（2026-12-22，离线）

以 NX Studio 渲染的 Hald 色卡为真值，按硬件模型预测 1 KiB 表的输出，统计 3,292 个未裁切色块的平均 ΔE2000。这不是相机实拍数据：

| 预设 | 白盒（现用） | NX Studio 渲染再拟合 | 60 控制量基函数 | 65³ 数学网格 |
| --- | ---: | ---: | ---: | ---: |
| Filmic Fabio | 1.36 | 1.28 | 9.02 | 8.54 |
| Hidamari_Haruka | 1.47 | 1.52 | 5.33 | 5.60 |
| Japanesque_Arashida | 1.60 | 1.39 | 6.47 | 6.88 |
| sunkissedcool（强清晰度） | 2.17 | 1.93 | 5.68 | 7.35 |
| VitalityFilm Pmango | 1.64 | 2.64 | 6.21 | 9.17 |

后三种是已移除的旧引擎。清晰度和锐化是空间滤波，1 KiB 表装不下，不会还原。`0310` 配方里旧版的对比度、亮度、饱和度滑块在 NX Studio 中对结果没有影响，引擎同样忽略。

`.NP3` 只在云创色彩页签导入，照片 LUT 页签只接受 `.cube`。引擎来自 z30-direct-isp-tool 的 `whitebox/`，本仓库随包版本许可为 MIT-NC（仅限非商业用途；原仓库自 `3643d75` 起的新版本已统一切换为 Z30 Direct-ISP Community License 2.0）。

---

## 二、机内用法

### 1. 扩展菜单入口
进入 **扩展菜单 → 图像效果 → 云创色彩**（繁体「雲創色彩」，英文 `Cloud Color`）：
- 自动扫描 `Z30\NP3\`，仅列出 `OFF` 与卡上实际存在的有效 1 KiB `.YF4`，每行显示 `B01 <YF4 文件头预设名>`。
- 选择后立即保存到 **`Z30/WL.CFG`** 的 `WCL1` 记录，并通过安全的 `0x0526` 优化校准轻推实时刷新 60fps 硬件取景预览。
- 卡文件构建（`WL.PATCH`）开机时会自动扫描 `Z30\NP3\` 并恢复上次选中的槽位。

### 2. `i` 菜单原生横向拨盘条
1. 进入相机 **自定义设定 f1 → 自定义 i 菜单**，将 **云创色彩** 分配到第 1 页或第 2 页任意格子。
2. 在拍摄界面按 `i` 键点开「云创色彩」，即弹出与原厂优化校准同款的底部横向拨盘条：
   - 支持方向键、前后指令拨盘与触摸快速切换；
   - 顶部标题栏实时显示 `NP3: OFF` 或 `B01 <预设名>`；
   - 切换时仅更新内存状态与安全预览刷新，离开拨盘条时统一写一次 `Z30/WL.CFG`，避免快速切换卡顿。

### 取景页图标
SD 卡版在照片取景页左侧边缘（横拍 x 0、y 232，防抖图标下方；预拍摄图标在它右边同一行）显示当前色彩引擎：开启云创色彩时为云朵，开启照片 LUT 时为叠框，都关闭时不显示。`i` 菜单使用同样的两种图标。实现在 `features/photo/color_badge.py`，随原厂图标重画更新。实机已确认正常（2026-12-22）。

### 3. 标准基底自动保护
- `z30-direct-isp-tool` 拟合出的 1 KiB 硬件表以尼康原厂 **「标准（Standard）」** 优化校准为基准。
- 当云创色彩开启（`B01..B16`）且相机处于空闲取景态时，后台守护任务会自动确保原厂优化校准（`0x0526`）保持在 **标准 (`1`)**，防止在「黑炭 / 单色 / 鲜艳」等创意校准上重复叠加造成偏色。
- 关闭云创色彩或切换到照片 LUT 后，恢复开启云创前的优化校准。在云创预设间切换会保留最初的值。旧版本从未保存的原厂设置无法追溯。

---

## 三、与「照片 LUT」对照

| 项目 | 云创色彩（Cloud Color） | 照片 LUT（Photo LUT） |
| --- | --- | --- |
| 预设来源 | 打包器「云创色彩」页签转换的 `.NP3`（1 KiB `.YF4`） | `.cube` 3D LUT（DLTP v5 `.YF4`，载入后为 64 MiB 表） |
| SD 卡目录 | `Z30\NP3\B01..16.YF4` | `Z30\LUT\LUT01..16.YF4` |
| 配置文件 | `Z30/WL.CFG`（共用 `WCL1`） | `Z30/WL.CFG`（共用 `WCL1`） |
| 执行管线 | EXPEED 6 MIPU 硬件直出（0 ms） | ARM 双核零拷贝 3D LUT（JPEG 编码前） |

**两者互斥，后选的生效。** 云创色彩按「标准」优化校准拟合，再叠一层 3D LUT 的结果既不是 NP3 也不是 LUT；以前同时开启时拍照会叠加、取景却只显示 LUT，取景和成片不一致，所以现在只允许开一个：

- 在任何入口（扩展菜单、`i` 菜单拨盘条、Fn LUT 快捷条）选了照片 LUT 的某个槽位，云创色彩自动变成 `OFF`；反过来选了云创色彩的 `B01..B16`，照片 LUT 自动变成 `OFF`。选 `OFF` 不影响另一个。
- 扩展菜单会分别记住上次使用的槽位。重新打开时，光标定位到上次使用的预设，星号仍指示当前值。预设已从卡中移除时，光标回到 `OFF`。
- 照片 LUT 关闭时，扩展菜单的「LUT 强度」灰显，保留原值。切回照片 LUT 后可继续调节。
- 扩展菜单和 Fn 快捷条在确认切换时保存。`i` 菜单滚动时预览，退出拨盘条时只保存一次。如果写卡失败，相机会恢复进入拨盘条前的照片 LUT、强度、云创色彩和预览。若原预设的缓存也已失效，两个效果都会关闭。此时请检查存储卡，重新选择预设。
- 开机优先读取 `WCL1`。没有新记录时导入旧的 `WPL2`、`WNP1` 或独立文件。旧配置同时开启两项时保留照片 LUT，两个槽位都记住。旧固件不会读取新记录。
- 无效槽位不能启用。完整 LUT 在拍照时加载，如果这一步失败，相机回到空闲取景时尝试恢复上一项。上一项也不可用时回到原厂。触发失败的照片不会重新处理。
- 云创色彩用于照片和 SDR 视频。普通 3D LUT 仅用于照片，开启[快速 LUT](lut-tutorial.md#快速-lut) 后可将 MIPU 模拟效果带入 SDR 视频。HLG 和 N-Log 视频不叠加任何扩展 LUT，包括云创色彩。

---

## 四、模块结构与底层实现详解

### 1. 整体架构与数据流

```mermaid
flowchart LR
    SD["SD 卡 Z30\\NP3\\B01..16.YF4\n(1 KiB: MP01 + HS01 + RG01)"] -->|"开机 / 打开菜单扫描\nDMA 64B 对齐读取"| CACHE["np3_cache (14,148 B)\n16 槽 × (标志 + 标题 + 848 B 表)"]
    CACHE --> UI["cloud_np3_ui.py\n扩展菜单页 (PAGE 992)\nWL.CFG (WCL1)"]
    CACHE --> IMENU["imenu_page2.py\ni 菜单第 7 项 (0x56)\nState-2 单行横向拨盘条"]
    UI -->|"np3_apply_preview\n(安全 0x0526 轻推)"| BUF["np3_mipu_buf (848 B)\n独立硬件直出缓冲"]
    IMENU -->|"imenu_strip_cb0\n(退出时延迟写盘)"| BUF
    GUARD["_np3_std_guard_tick_asm\n(IMU 守护: 锁 0x0526=1 标准)"] -.->|"防黑炭/创意基底污染"| BUF
    BUF -->|"r3 = np3_mipu_buf (拍照再置 bit 0)\n仅当照片 LUT 槽位为 OFF"| GATE["photo_lut.py mipu_gate\n0x100C93B6 (LV + Still)"]
    GATE --> HW["EXPEED 6 MIPU 硬件直出\n(CMAT + RGB65 + HS01 + Y2C)"]
```

### 2. 各模块职责与接口细节

#### （1）独立核心：`src/z30_extensions/features/photo/cloud_np3.py`
完全独立于照片 LUT 的 DLTP 查表代码，通过 `cloud_np3_control['core_cell']` 暴露 4 个 Thumb-2 入口表：

| 入口偏移 | 函数 | 说明 |
| --- | --- | --- |
| `+0` | `np3_scan_slots(force)` | 带原子 CAS 锁（`ldrex/strex`）扫描 `Z30\NP3\`，按 `B01..16.YF4` → `B1..9.YF4` → `C1..9.YF4` 顺序打开；`FS_READ` 前后执行 `CACHE_CLEAN_INVALIDATE` 保证 DMA 缓存一致性；校验 `YF4_MAGIC` + `MIPU_MAGIC` + `MIPU_FLAG_DIRECT_ISP`，缓存预设标题（`+48..+79`）与完整 `MP01+HS01+RG01`（808 B，后面 40 B 的 YS01 区留空）到 `np3_cache` |
| `+4` | `np3_apply_preview(state, slot, flags)` | 槽位为 `0` 时清空 `np3_mipu_buf`；槽位 `1..16` 时从 `np3_cache` 零 SD I/O 拷贝至 `np3_mipu_buf` 并递增双实例 `stock_snap` 的 `SNAP_GEN`。**绝不在 UI 线程调用 `LV_REFRESH`/`LV_COMMIT`**（避免与 LiveView 竞争死锁），复用 `plut_apply_preview` 同款 `0x0526` 轻推（开启时自动落回 `1 = Standard`） |
| `+8` | `np3_slot_name(slot)` | 返回缓存的 ASCII 预设标题指针（`0` 返回 `"OFF"`，空槽返回 `"(Empty)"`），供菜单与 `i` 菜单标题栏零 I/O 读取 |
| `+12` | `np3_next_slot(cur_slot, delta)` | 在 `0..16` 之间跳过空槽步进，供列表组装与循环切换使用 |

- **开机恢复（`_np3_boot_asm`）**：卡文件构建挂入 `plan.on_load`，开机扫描 `Z30\NP3\`、读取 `Z30/WL.CFG` 并将上次选中的 `B01..B16` 装入 `np3_mipu_buf`。
- **标准基底守护（`_np3_std_guard_tick_asm`）**：挂入 `plan.imu_extras`，仅在开机 2 s 后、空闲取景态（`VG_UI_PHASE ∈ {1,2}`, `VG_VIEW_KIND == 0`, `AF_WORKING == 0`）且 `np3_mipu_buf` 有效时检查 `PROP_GET(0x0526)`，若非 `1`（标准）则切回 `1` 并递增 `SNAP_GEN`。整机 Flash 构建（`ram_offset is not None`）额外在入口校验 `MENU_BLOCK_CELL != 0`，防止早期空指针访问。

#### （2）扩展菜单页面：`src/z30_extensions/features/photo/cloud_np3_ui.py`
- **页面与持久化**：独立页面编号 `PAGE_INDEX = 992`，挂载于 `扩展菜单 → 图像效果 → 云创色彩`。模式、历史槽位、强度和优化校准由 `color_mode.py` 统一管理。
- **文字槽与滚动机制**：
  - 根标签与当前值占用 2 个独占高位文字槽（`np3_root = 282`, `np3_value = 283`，全部通过 `movw` 加载）；
  - 列表 8 行显示槽（标签 + 选中 `*` 标记）仅在打开/绘制/滚动时复用共享池 `plut_rows`（`289..299`）与 `choice6`（`263, 274..277`），不与全局刷新冲突；
  - `np3_header` 按卡上实际有效数量动态改写页头副本，并接入 `menu/framework.py` 的统一 `rows_build_hook`（`0x1045C99C`），支持按键、拨盘与触摸滚动。

#### （3）`i` 菜单原生横向拨盘条：`src/z30_extensions/features/photo/imenu_page2.py`
- 注册第 7 个扩展项 `np3`（`code = 0x56`, `vkey = 0xFE07`），从 12 槽动态载波池 `CARRIER_POOL` 借用空闲载波（不与同页原厂项冲突）。
- 进入 State-2 时通过 `STRIP_SET_TYPE(4)` + `STRIP_SET_ITEMS` 构造单行横向拨盘条，仅列出 `OFF` 与卡上实际存在的有效槽位；复用 `PLUT_TITLE_SLOT`（287）与 `STRIP_TW` 居中空格补齐机制，切换 `B01 <name>` 时不留尾像素残影。
- 拨盘/方向键/触摸实时走 `imenu_strip_cb0` 刷新内存预览并置位 `STRIP_DIRTY` bit 5（`32`），退出拨盘条时由 `imenu_strip_exit` 一次性写入 `Z30/WL.CFG`。

#### （4）`photo_lut.py` 极薄桥接与菜单注册（`framework.py` / `slots.py` / `text.py`）
- **独立 RAM 缓冲**：在 `photo_lut.ram_layout()`（Flash 构建经 `ramify` 寻址，Card 构建直接 `plan.alloc`）增加 3 块独立 64-byte 对齐缓冲：`np3_mipu_buf`（848 B，与 `mipu_buf` 同样含 YS01 区）、`np3_cache`（14,148 B）、`np3_hdr_buf`（512 B）。
- **`mipu_gate` 桥接**：
  - 照片 LUT 的 DLTP 加载、零拷贝 WBWA 通道、查表内核与取景预览代码不受影响。
  - `plut_mipu_overlay` 的 `r3` 是参数指针，bit 0 表示拍照：照片 LUT 传入 `plut_take` 生成的私有副本（#93），云创色彩直接传入 `np3_mipu_buf`。
  - 取景：照片 LUT 没有可用参数时进入 `mipu_chk_off`；只有照片 LUT 槽位为 `0` 且 `np3_mipu_buf` 有效，才以 `r3 = np3_mipu_buf` 套用，否则恢复原厂参数（`mipu_chk_restore`）。
  - 拍照：照片 LUT 没有可用的 Direct-ISP 参数时进入 `still_try_np3`；同样只在照片 LUT 槽位为 `0` 时以 `r3 = np3_mipu_buf | 1` 套用云创色彩，不再叠加在 DLTP 表上。
- **互斥**：
  - 内存：`plut_apply_preview` 选中有效槽位时把云创色彩的槽位清零并清空 `np3_mipu_buf`；`np3_apply_preview` 反过来把照片 LUT 的槽位和结果码清零，并在一对 `SNAP_SEQ` 递增之间清空 `mipu_buf`。
  - 写卡时，`plut_save` 和 `np3_save` 共用一次 `cfg_write`。记录中的模式决定开机时恢复哪一项。历史槽位只用于定位。
  - 完整 LUT 加载失败时，JPEG 处理函数只标记失败槽位。空闲取景任务检查当前槽位后再回退，避免覆盖后续选择。
- **`menu/slots.py`、`menu/text.py`、`menu/framework.py`**：分配高位槽 `282`/`283`、添加简繁词条「云创色彩 / 雲創色彩」、将 `np3` 挂入「图像效果」分类、滚动页集合及 `imenu_page2` 扩展列表。

---

## 五、后续展望

- **专属视觉图标与快捷键**：可为 `i` 菜单补充云创专属 `B01..B16` 图标，并评估在 Fn+拨盘快捷条中提供云创切换。
