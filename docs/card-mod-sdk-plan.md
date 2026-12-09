# Z30 卡文件原子化与统一 Mod SDK 改造计划

> **状态：实验性，暂停开发（2026-12-08）。** 日常使用的是不带 Core 的全内置 `WL.PATCH`。Mod 相关代码和测试保留（测试只在完整回归里跑，`--fast` 不跑），GUI 默认不显示 Mod 选项（设 `WL_MODS=1` 才显示）。以后的方向见 `docs/feature-units-design.md`。

> 本计划建立在已封板的 **Loader v2.4**（`ab173c6`）之上，**常驻固件（`EG209020.BIN`）零改动、无需重刷**。所有改造均在 SD 卡侧与 PC 工具链完成。

---

## 1. 核心目标与三层架构

将目前 ~713 KiB 的单体 `Z30/WL.PATCH` 演进为 **“核心内核（Core API）+ 统一 Mod SDK + 独立原子模块（`.PAT`）”** 架构，使每一个子功能（含既有功能迁移与未来新功能如鸟眼识别）都可以用同一套 C 语言 SDK 编写、编译并独立打包：

```mermaid
flowchart TD
    subgraph L0["Layer 0: 常驻固件 Loader v2.4 (已封板，零改动)"]
        L["Boot Loader + INFO 表 (ABI v2)"]
        F["8,980字 Noto CJK + 10语言解锁"]
        D["常驻 USB PTP 救砖/调试 (WL.DEV)"]
    end

    subgraph L1["Layer 1: 核心卡文件 Z30/WL.PATCH (Core API)"]
        M["Mod 加载器 (Z30/MODS/*.PAT)"]
        B1["jpeg_pre_bus (0x10096EE6)"]
        B2["overlay_bus (0x103BC4D0)"]
        B3["tick_bus (0x1021C360)"]
        S1["统一配置 WL.CFG & 图像池租约"]
        S2["动态菜单注册 & CORE_API 表"]
    end

    subgraph L2["Layer 2: 统一 C Mod SDK 产出的原子包 Z30/MODS/*.PAT"]
        P1["m900.pat / mtp_fast.pat / wifi_5ghz.pat"]
        P2["photo_lut.pat / film_grain.pat / date_stamp.pat"]
        P3["birdeye.pat (C SDK 编译，模型权重独立放 SD 卡)"]
    end

    L -->|"开机加载 + 传入 INFO"| M
    M -->|"循环调用 INFO->load_file()"| P1
    M -->|"循环调用 INFO->load_file()"| P2
    M -->|"循环调用 INFO->load_file()"| P3
    P2 -->|"wl_mod_init(api) 注册回调"| B1
    P3 -->|"wl_mod_init(api) 注册回调 + 借图像池"| B2
    P3 -->|"wl_mod_init(api) 读写配置/菜单"| S1
```

---

## 2. 统一 C Mod SDK 设计（核心底座）

目标是让任何子功能开发者只需写标准 C 代码，彻底告别手写几百行内联 Thumb 汇编字符串：

### 2.1 SDK 目录结构
```text
sdk/
  include/
    wl_sdk.h        # 统一入口头文件：wl_loader_info_t / wl_core_api_t / 宏 / 错误码
    wl_types.h      # 基础类型与 Mod 元数据声明宏 WL_MOD_META(...)
    wl_hooks.h      # 图像管线 / Overlay / Tick / 图像池 / 菜单注册辅助内联函数
    wl_camera.h     # 经过实机验证的 Z30 C 1.20 原厂安全 API 声明（文件、属性、缓存等）
  linker/
    wl_mod.ld       # 位置无关（PIC）Thumb-2 链接脚本（64 KiB 对齐重定位）
  runtime/
    wl_entry.c      # 统一启动桩：解析 INFO/CORE_API 并调用用户的 wl_mod_init(api)
tools/
  build_mod.py      # 一键编译工具：C 源码 -> arm-none-eabi-gcc -> 双基址重定位 -> .PAT
```

### 2.2 最小 Mod 编写体验示例
```c
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.demo",
    .version = WL_VER(1, 0),
    .min_core_api = 1,
    .priority = 50,
    .name = "Demo Mod"
);

static void on_tick(void *ctx) {
    // 50ms 周期回调
}

int wl_mod_init(const wl_core_api_t *api) {
    api->register_tick(50, on_tick, NULL);
    return 1; // 1 = 初始化成功
}
```
编译命令：
```bash
python tools/build_mod.py mods/demo/demo.c --out output/mods/DEMO.PAT
```

### 2.3 统一编译与重定位机制（复用 Loader v2.4）
- 使用 `arm-none-eabi-gcc -mthumb -mcpu=cortex-a7 -Os -ffreestanding -fno-builtin` 编译；
- `tools/build_mod.py` 自动在 `LINK_BASE` 与 `CHECK_BASES`（复用 `card.py` 的三基址校验逻辑）链接并提取 `ABS32 / MOVT` 重定位；
- 默认以 **`universal=True`（`resident_id = 0`）** 打包，并附带 `SECTION_META = 5`（`flags = 0`，Loader v2.4 自动兼容）；
- 支持可选的静态 `EDITS` 声明（用于独占型原厂挂点），而共享挂点全部通过 `wl_core_api_t` 运行时注册。

---

## 3. `CORE_API`（`Z30/WL.PATCH` 核心总线）设计

`Z30/WL.PATCH` 导出版本化的 `wl_core_api_t`（带 `api_version` 与 `size` 字段，向后兼容）：

| 服务域 | 核心接口 | 说明 |
|---|---|---|
| **基础信息与能力** | `api_version`, `size`, `core_flags`, `loader_info` | 透传常驻 `INFO` 并提供能力位图；缺能力明确拒载，不用空实现（no-op）敷衍 |
| **命名服务 / 状态** | `get_service(hash, ver)`, `get_camera_state()` | 屏蔽机身 ROM/RAM 地址差异（含时间戳、LiveView 状态），实现单 `.PAT` 跨 Z30 / Zfc / Z50 通吃 |
| **图像管线总线** | `register_jpeg_pre(prio, fn, ctx)` | 统一接管 `0x10096EE6`，按优先级串行调用 LUT(10) → 柔焦/磨皮(20) → 颗粒(30) → 水印(40) |
| **取景绘制总线** | `register_overlay(prio, fn, ctx)` | 统一接管 `0x103BC4D0`，共存遮幅、竖拍 UI、Ready Banner、鸟眼检测框 |
| **周期任务总线** | `register_tick(ms, fn, ctx)` | 统一接管 `0x1021C360`（IMU 50 ms 节拍），服务 Gyro、AF 跟踪、后台任务 |
| **统一配置** | `cfg_read(tag, out4)` / `cfg_write(tag, in4)` | 共享 `Z30/WL.CFG`，零碎片配置文件 |
| **图像池租约** | `pool_lease_alloc(owner, bytes, on_release, ctx)` | 统一接管 `0x100CC710` 模式切换回收，绑定 `owner` 所有权，安全共享 845 MiB 图像池 |
| **声明式菜单** | `menu_register_controls(owner, controls, n)` | Mod 只提交声明式控件表（`PAGE`/`ACTION`/`SWITCH`/`CHOICE`），Core 统一渲染与路由输入，不向原厂对象挂裸指针 |
| **PTP 扩展** | `ptp_register_opcode(op, handler)` | 基于常驻 `debug_ptp` 的 `ptp_ext_handler` 槽，Mod 可注册自定义 USB 调试命令 |

---

## 4. 五阶段渐进落地路线

每阶段均可独立在 Unicorn 仿真与真机上验证，过渡期内现有 `full` 单体构建保持 100% 可用：

### Phase 1：统一 C Mod SDK + `CORE_API` v1 最小闭环
- [x] 建立 `sdk/`（`wl_sdk.h`、`wl_mod.ld`、`wl_entry.c`）与 `tools/build_mod.py`（C → `.PAT` 一键构建）。
- [x] 在 `card.py` 中新增 `SECTION_META = 5`（`flags = 0`）打包与解析。
- [x] 在 `WL.PATCH` 中新增 `core_api`（v1：`loader_info`、`WL.CFG`、`tick_bus`、`overlay_bus`）与 `Z30/MODS/` 加载器（调用常驻 `INFO->load_file()`）。
- [x] Unicorn 端到端测试：C 编译的 2 个独立 `.PAT` 被 `WL.PATCH` 自动加载并成功触发总线回调。

### Phase 2：首批天然独占功能迁至 C SDK + 安全护栏加固
- [x] 在 `core_api_init()` 增加**自动防死机循环保护（Crash-Loop Guard）**：加载 `MODS.LST` 前写 `.BOOTING` 标记，平稳启动后自动清除；若上次崩溃残留则自动跳过 `MODS/`。
- [x] 在 `wl_mod_meta_t` 启用 `required_caps` 能力位图预检（与 `api->core_flags` 比对，缺能力明确跳过）。
- [x] 将独占挂点、逻辑清晰的功能作为首批标准 C Mod 迁移示例：`m900`、`mtp_fast`、`wifi_5ghz`、`video_rot`、`focal_length`。
- [x] 通过 `ptp_ext_handler` 扩展 USB `z30_ptp_xfer.py` 支持直接推送/删除 `Z30/MODS/*.PAT`。

### Phase 2.5（v1.1 加固）：ABI 前向兼容 + 生命周期护栏
- [x] `wl_entry.c` 按 `min_core_api` 校验表大小（`wl_core_api_size_for()`），新增 `WL_API_HAS(api, field)`，所有 `wl_*` 辅助函数按字段存在性判断。
- [x] 拒载或 `wl_mod_init()` 失败时自动撤销静态 `EDITS`（`build_mod.py` 生成 undo 记录 + `wl_undo_desc_t`，复用常驻 `apply_edits`）。
- [x] Core 隐式 owner（当前加载槽位）+ 失败回滚；暂存表 + `seal` 发布并关闭注册；48 字节 Mod 注册表（名称、结果码、diag）。
- [x] Crash-Loop Guard 清除条件加入取景绘制轮数（无取景时 5 s 兜底）；`core_status` 从 `core_flags` 中拆出（`CRASH_SKIP`、`SEALED`）。

### Phase 3：图像管线总线 + 图像池租约共享 + 跨机身状态抽象
- [x] `CORE_API` v2（72 字节）：Core 独占 `0x10096EE6` 的 `jpeg_pre_bus`（规范化 `wl_jpeg_frame_t` + 逐行 Cache 维护）、独占 `0x100CC6F6/0x100CC710` 的带 `owner` 租约（`lease_create/acquire/release/free`，`generation` + 忙锁）、`get_service()` 命名服务（`wl.camera` / `wl.file` / `wl.draw`），取代 Mod 对 `wl_camera.h` 固定地址的依赖。
- [x] `skin_soften`(10)、`soft_focus`(20)、`photo_lut`(30)、`film_grain`(40)、`date_stamp`(50) 在 `core_api` 构建中不再各自安装 gate，改为总线静态客户端；`photo_lut` 的 64 MiB 释放逻辑改为 Core 池监听者；外部 `.PAT` 可按优先级插入其间（`full` 预设三基址构建通过）。
- [x] 新运行时部分用 C 实现（`features/card/core_rt/core_rt.c`，gcc 按尾部地址链接、三基址校验）；重型 Mod 范例 `mods/heavy_example/heavy_example.c`（租约存 SD 权重 + tick 加载 + JPEG 总线推理 + `wl.draw` 结果框）。
- [ ] 真机验证：JPEG 总线顺序与像素/Cache、租约在模式切换时的回收、`wl.file` 读入图像池内存、`wl.draw` 坐标与颜色字节序（目前仅 Unicorn 覆盖）。
- [x] `mods/photo_fx`（`PHOTO_FX.PAT`，「照片效果」，Core API v6）：肌肤柔化、柔焦、胶片颗粒合并为一个 Mod，像素代码直接编译内置功能的 `modules/skin_soften`、`modules/soft_focus`、`modules/film_grain`；肌肤柔化和柔焦挂 JPEG 总线优先级 20（照片 LUT 之前），胶片颗粒挂 40；颗粒数据表在 `wl_mod_init` 里按 `host.film_grain` 算出；人脸框由 50 ms tick 锁存（不占 `0x101944B0`）；5 项设置用三语 `CHOICE`，存 `WL.CFG` 标签 `WLFX`。`mod_set.check` 拒绝与内置的同名功能一起打包（`BUILTIN_TWINS`）。Unicorn 测试覆盖加载、数据表逐字节一致、总线顺序。
- [ ] 真机验证：`docs/device-test-checklist.md` 第 10 节。
- [x] `CORE_API` v7（80 字节）：通用共享挂点 `hook_add` / `WL_HOOK`（前置与后置回调、构建时重定位原厂指令、Core 8 槽位），内置画幅比例裁切与胶片颗粒「写入 NEF」改为同一挂点的客户端；`photo_fx` 1.0 起带「写入 NEF」（`min_core_api = 7`）。Unicorn 测试覆盖 Mod + 内置混合链的顺序、寄存器修改、重放、原厂字节不符被拒、Mod 自己安装槽位。
- [ ] 真机验证：NEF 的 XMP 同时带颗粒参数与画幅裁切（第 10 节 10.9）。
- [x] 3D 追踪的人脸检测挂点（`0x101944B0`）在 Core 构建里改为共享挂点：内置肌肤柔化锁存（前置，10）和 3D 追踪（前置，20）为静态客户端，Mod 可用 `WL_HOOK` 加入。Unicorn 测试覆盖 Mod + 两个内置的顺序与原厂序言重放。
- [ ] 后续：`photo_fx` 的肌肤柔化改为挂 `0x101944B0` 在检测时锁存（目前是 50 ms tick）。
- [x] `CORE_API` v8（84 字节）：`service_add` / `wl_service_add`，Mod 发布服务给其他 Mod（最多 16 个，按 `MODS.LST` 顺序可见，失败回滚）。Unicorn 测试覆盖发布、查找、版本、重名与 Core 名字被拒、失败 Mod 的服务回滚。
- [x] 模块化基础：共享挂点 16 槽位 / 32 个客户端；`build_mod` 接受 `.S` 和 `.py`（`mod_asm()`，复用内置功能的汇编，Mod 符号按名字重定位）。
- [ ] 真机验证：Core 卡构建同时开 3D 追踪与肌肤柔化，半按转主体与人像柔化都正常。
- [x] 修复：`sdk/linker/wl_mod.ld` 让 `.bss` 进入 `.PAT` 文件（此前只有 `.bss` 的 Mod 变量落在加载块之外）。

### Phase 4：声明式菜单注册 + 相机内 Mod 管理页
- [x] `CORE_API` v3（76 字节）：`register_menu(const wl_menu_page_t *)` 声明式控件模型（`PAGE` = 页本身，项 `ACTION` / `SWITCH` / `CHOICE`，每页最多 4 项，`sdk/include/wl_menu.h`），`core_flags bit9=MENU`；只在 `wl_mod_init` 内注册、按 owner 存放、失败回滚、封存后关闭，非法描述整页拒绝；嵌套 `PAGE` 留待后续。
- [x] `扩展 > 实验 > Mods`（`features/card/mods_ui.py` 页 986/987，C 逻辑在 `core_rt.c`）：列表显示 `MODS.LST` 每项的 META 名称与状态（On / Off / On* / Off* / Missing / Old Core / No caps / Failed / Skipped），6 项一屏、上下滚动翻页；单 Mod 页标题固定，行 0「名称 版本」是 Core 的开关（注释 / 取消注释该行，下次开机生效，不热卸载）和 Mod 声明的控件。
- [x] `tools/build_mod.py` 校验运行时 META 扫描能找到真正的 `WL_MOD_META`；范例 `mods/menu_example/menu_example.c`；Unicorn 测试覆盖列表/状态/翻页、开关写回 `MODS.LST`（逐字节保留其余内容）、写失败、控件 get/set、非法与重复注册、菜单胶水写入的文本槽。
- [ ] 真机验证：两页的绘制与返回、共享文本槽在 Focus limit / Enhanced AF-C / 肌肤柔化等页之间切换后的显示、`MODS.LST` 写回。
- [x] `CORE_API` v4（大小不变，76 字节）：`register_menu` 每页最多 16 项（`WL_MENU_MAX_ITEMS`）；多于 4 项时单 Mod 页每次显示 3 项，行 4 为 `More (p/n)` 循环翻页（仍是 5 行，文本槽和菜单胶水不变）；`menu_example` 在 v4 上注册 5 项、在 v3 上退回 3 项；Unicorn 测试覆盖翻页、空行、`Enabled` 与翻页的关系、多于 16 项被拒。
- [x] 翻页改为和照片 LUT 页相同的上下滚动（列表页与单 Mod 页都去掉 `More (p/n)` 行）；标题栏不再写 Mod 名称（固定「插件」），名称与版本移到行 0。
- [ ] 真机验证：两页的上下滚动翻页、光标位置和各屏文本正确，返回角标正常。
- [x] `CORE_API` v6（大小不变，76 字节）：`WL_TEXT(en, hans, hant)` 三语标签与选项（按相机界面语言选段，缺段回退），`build_mod.py` 编译时按卡上字库检查缺字、要求 `min_core_api >= 6`；`CHOICE` 行按 OK 进入调值（`< 值 >`），上下键 / 拨盘逐项切换，再按 OK 退出；Core 自己的字符串也有简繁中文；`menu_example` 1.2 改为三语。Unicorn 测试覆盖简 / 繁 / 英三种界面与调值状态。
- [ ] 真机验证：中文标签显示、拨盘调值与退出（`docs/device-test-checklist.md` 第 9 节）。
- [ ] 后续：嵌套 `PAGE`。

### Phase 5：CLI / GUI 完整整合、多机型 Profile 与独立构建校验
- [x] Mod 集合构建（`src/z30_extensions/mod_set.py`）：Mod 可用仓库 `mods/` 目录名、`.c` 源文件或预编译 `.PAT` 指定，统一为 8.3 文件名；写盘前按本次 `WL.PATCH` 的 Core 报告检查 `min_core_api`、`required_caps`、重名 / 重复 `mod_id`、`MAX_MODS`，以及 `WL.PATCH` 与各 Mod、Mod 与 Mod 之间的 Edit 重叠（会在相机上被拒载的组合在构建时就失败，不写任何文件）；`MODS.LST` 按 META `priority` 排序。
- [x] CLI：`--mod NAME|FILE[=8.3名]`（可重复，自动带 `--core-api`）、`--core-api`、`--list-mods`；GUI：卡文件面板下的「卡上 Mod」勾选区（`gui.available_mods`：程序目录 `mods/*.PAT` 免工具链；有 `arm-none-eabi-gcc` 时再列出仓库 `mods/` 目录），只接受页面提供过的 Mod。
- [x] USB 增量同步：PTP `0x9FFA` 新增 `op 3 = CHECK`（第 5 参数为 CRC-32，Core 运行时 `core_mod_check` 1 KiB 分块流式计算；一致回 OK，不一致或不存在回 GeneralError，旧 Core 回 InvalidParameter）；`tools/z30_ptp_xfer.py check-mod` / `sync-mods [--keep-list] [--dry-run]` 只推送有差异的文件，`MODS.LST` 最后推送（`--keep-list` 保留相机 Mods 页上的开关）。卡上多余的旧 `.PAT` 不删除（无害，`MODS.LST` 决定加载）。
- [x] 独立反向还原校验（`src/z30_extensions/restore_check.py`，`tools/verify_restore.py`）：对每一层（原厂 EG → `EG209020.BIN`；常驻内存 → 加载 `WL.PATCH` + 各 `.PAT` 之后）检查 ① 每个声明 Edit 的 expected 字节就是下层此处的字节、② 所有与下层不同的字节都落在声明 Edit 内（无未声明写入）、③ 写回全部 expected 字节逐字节得到下层；同时核对 Mod 尾部的撤销记录恰好恢复它的 Edit。`write_kit` 每次构建都自动运行（失败即不写盘），Unicorn 测试用真实常驻加载器的结果内存再验一遍。
- [x] `CameraProfile`（`src/z30_extensions/platform/profile.py`）：内存映射、DRAM 别名、卡目录、常驻 EG 名、原生函数与挂点原厂字节；`verify()` 对原厂 EG 校验（`write_kit` 构建前运行）。目前只有 Z30 C 1.20；Zfc / Z50 作为“未移植”条目存在，`get('zfc')` 明确报错（需按架构文档第 5 节从各自固件填写 profile 并通过 `verify()`）。
- [x] 回归：新增 `tests/test_mod_set.py`（Mod 集合、还原校验规则、撤销记录、同步、Profile、`write_kit`）、`tests/test_mod_sdk.py` 的 CHECK 操作与真实加载器还原校验、`tests/test_gui.py` 的 Mod 选择；全量回归与基线失败集合一致（均为既有失败）。
- [ ] 真机验证：`sync-mods` 走 USB 的 CHECK / 推送、GUI 勾选 Mod 后的卡文件。
- [x] `loader.py` / `core_api.py` 的原厂地址全部从 `CameraProfile` 读取（O3）。
- [x] `CORE_API` v5（大小不变，76 字节）：`wl.stock` 服务按名字提供原厂地址与挂点原厂字节（`CameraProfile.exports`）；SDK 的 `WL_IMPORT` / `WL_MOD_SITE_JUMP` / `WL_MOD_SITE_PTR32` 在开机时由 `wl_entry` 解析、核对、写入（常驻 Loader 不变）；`m900`、`mtp_fast`、`wifi_5ghz`、`video_rot`、`focal_length` 改为按名字引用，源码中不再有 Z30 地址；构建侧 `card.mod_links` / `link_problems` / `site_edits`、`mod_set.check`、`build_mod --check`、反向还原校验同步支持。Unicorn 测试确认五个 Mod 解析出的地址与原先写死的一致。
- [ ] 真机验证：五个按名字引用的 Mod 的功能，与 `WL.PATCH` 内置同一功能时被拒载（`docs/device-test-checklist.md` 第 8 节）。
- [ ] 后续：Zfc / Z50 的 profile（含 `exports`）需要它们的固件与逆向数据。

---

## 5. 风险控制与验证
- **零常驻风险 + 防死机循环**：全程不改动常驻固件 `EG209020.BIN`，任意 Mod 异常可由 `.BOOTING` 自动跳过、放 `WL.SKIP`、删单个 `.PAT` 或 USB `ptp_xfer` 秒级恢复。
- **ABI 与能力强校验**：`wl_core_api_t` 严格校验版本号 + 字节长度 + 能力位图，缺能力直接拒载，不用空函数敷衍。
- **保守生命周期管理**：所有回调、租约与菜单项绑定 `owner`；无法证明原厂代码/DMA 已停止引用时保留至重启，杜绝热卸载野指针。
- **全自动测试**：所有 SDK 产出 `.PAT` 均接入 [test_mod_sdk.py](file:///e:/nikonz30/z30-firmware-extensions/tests/test_mod_sdk.py) 与 [test_card_loader.py](file:///e:/nikonz30/z30-firmware-extensions/tests/test_card_loader.py) 的 Unicorn ARM 仿真回归。
