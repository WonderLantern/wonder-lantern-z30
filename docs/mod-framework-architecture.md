# Wonder Lantern 跨机型 Mod 框架实现架构与移植指南（Z30 / Zfc / Z50）

> **状态：实验性，暂停开发（2026-12-08）。** 日常使用的是不带 Core 的全内置 `WL.PATCH`。Mod 相关代码和测试保留（测试只在完整回归里跑，`--fast` 不跑），GUI 默认不显示 Mod 选项（设 `WL_MODS=1` 才显示）。以后的方向见 `docs/feature-units-design.md`。

> 本文档完整描述基于 **Loader v2.4 + Core API v1 + 统一 C Mod SDK** 的三层扩展架构，并给出将其移植到 **Nikon Zfc / Z50**（及同代 EXPEED 6 机身）以实现 **Mod 跨设备代码复用（乃至 `.PAT` 二进制通用）** 的完整技术规范。

---

## 1. 总体三层架构与跨机型复用边界

核心设计思想：**将「机身固件地址差异」完全封锁在 Layer 0 与 Layer 1，让 Layer 2 的 Mod 业务代码与具体机身、固件版本彻底解耦。**

```mermaid
flowchart TD
    subgraph L0["Layer 0: 常驻固件底座 EG*.BIN (每机型适配一次，极少更新)"]
        L0A["Boot Loader (IMU 延迟触发 + WL.SKIP 安全模式)"]
        L0B["INFO 服务表 (ABI v2, 14 words)"]
        L0C["常驻 USB PTP 救砖/调试 (WL.DEV 门控)"]
        L0D["开机早期底座 (字体 / 语言解锁)"]
    end

    subgraph L1["Layer 1: 卡上核心运行时 Z30/WL.PATCH (机身 HAL + Core API)"]
        L1A["Mod 加载器 (读取 MODS/MODS.LST -> INFO->load_file)"]
        L1B["wl_core_api_t 导出表 (发布于 debug_state + 0x64)"]
        L1C["统一事件总线: tick_bus / overlay_bus / jpeg_pre_bus"]
        L1D["共享服务: WL.CFG 配置 / 图像池租约 / 动态菜单"]
    end

    subgraph L2["Layer 2: 跨机型原子 Mod (Z30/MODS/*.PAT, 100% 共享)"]
        M1["sdk/include/wl_sdk.h + wl_entry.c (统一 C SDK)"]
        M2["功能 Mod 源码 (demo / lut / grain / birdeye ...)"]
        M3["tools/build_mod.py (arm-none-eabi-gcc -> 通用 .PAT)"]
    end

    L0 -->|"传入 INFO*"| L1
    L1 -->|"循环调用 INFO->load_file()"| L2
    L2 -->|"通过 info->debug_cell + 0x64 发现 wl_core_api_t*"| L1
```

### 跨机型代码复用矩阵

| 层级 | 代码位置 | 跨 Z30 / Zfc / Z50 复用率 | 说明 |
| :--- | :--- | :---: | :--- |
| **二进制封装 & 重定位器** | `src/.../card.py`、`tools/build_mod.py` | **100%** | 文件格式 `WLCP`、三基址 `ABS32/MOVT` 算法完全机型无关 |
| **统一 C Mod SDK** | `sdk/include/*`、`sdk/linker/wl_mod.ld`、`sdk/runtime/wl_entry.c` | **100%** | 零硬编码机身地址，全部通过 `INFO` 与 `CORE_API` 发现 |
| **业务 Mod（`.c` / `.PAT`）** | `mods/*` | **源码与二进制通用，前提是目标机型导出所需名字** | 需要原厂代码或数据的 Mod 按名字引用（v5 `wl.stock`，见 3.5），地址与原厂字节由各机型 profile 的 `exports` 提供；不导出某个名字的机型在构建时和开机时都会拒载该 Mod。只用 Core 总线与服务的 Mod（`heavy_example`、`menu_example`）不需要任何导出名 |
| **Core API 运行时逻辑** | `features/card/core_api.py`、`core_rt/core_rt.c` | **~95%** | 总线分发、`MODS.LST` 解析完全共享，原厂地址全部从 `CameraProfile`（`platform/profile.py`）读取 |
| **常驻 Loader & USB 救砖** | `features/card/loader.py`、`debug_ptp.py` | **~90%** | 逻辑完全共享，地址从 `CameraProfile` 读取（约 30 个原厂函数与数据） |

**现状（2026-12-08）**：只有 Z30 C 1.20 的 profile；Zfc / Z50 还没有固件与逆向数据，跨机型尚未在第二台机身上验证过。

---

## 2. 二进制文件格式规范（`WLCP` Format 2）

所有卡上核心包（`WL.PATCH`）与原子模块（`MODS/*.PAT`）均使用同一套 `WLCP` Format 2 容器：

### 2.1 文件头（24 字节，小端）
```c
struct wlcp_header {
    char     magic[4];      // "WLCP" (0x50434C57)
    uint32_t format;        // 2
    uint32_t resident_id;   // 0 = 通用包 (任何 v2.4+ 常驻底座均可加载); 非 0 = 绑定特定常驻 CRC32
    uint32_t link_base;     // 64 KiB 对齐链接基址，默认 0x20000000
    uint32_t body_bytes;    // 后续所有 Section 的总字节数 (4 字节对齐, <= 8 MiB)
    uint32_t body_crc32;    // body 的标准 IEEE CRC-32 (poly 0xEDB88320)
};
```

### 2.2 Section 帧结构（8 字节头 + 4 字节对齐负载）
```c
struct wlcp_section {
    uint16_t type;          // 1=TAIL, 2=RELOCS, 3=EDITS, 4=INIT, 5=META
    uint16_t flags;         // bit0=1 表示 REQUIRED (不认识则拒载); 0 表示可选 (旧 Loader 自动跳过)
    uint32_t length;        // payload 字节数 (必须为 4 的倍数)
    uint8_t  payload[length];
};
```
- **Section 1 (`TAIL`, REQUIRED)**：必须位于第一个 Section。加载器为其分配 64 KiB 对齐的常驻堆内存并拷入；其余 Section 仅读入临时缓冲并在加载完成后立即 `POOL_FREE` 释放。
- **Section 2 (`RELOCS`, REQUIRED)**：`uint32_t` 数组，每项 `(kind << 28) | offset`：
  - `kind = 0` (`ABS32`)：将 `*(uint32_t *)(tail + offset)` 加上 `delta = actual_base - link_base`。
  - `kind = 1` (`MOVT`)：将 Thumb-2 `MOVT` 指令的 16 位立即数加上 `(delta >> 16)`。因为 `actual_base` 与 `link_base` 均按 64 KiB 对齐，所有 `MOVW` 低 16 位永远不变。
- **Section 3 (`EDITS`, REQUIRED)**：静态内存/代码补丁表（含 `expected` 字节校验，校验不通过则整包拒载、零写入）。纯 SDK Mod 通常为 0 条 `EDITS`，全部通过 `CORE_API` 注册回调。
- **Section 4 (`INIT`, REQUIRED)**：`uint32_t` 偏移数组，加载器在完成重定位、Cache 同步与 `EDITS` 写入后，依次以 Thumb 模式调用 `(tail_base + offset) | 1`，传入 `(info, tail_base, tail_size)`，返回 `1` 表示成功。
- **Section 5 (`META`, flags = 0, 可选)**：96 字节自描述 Mod 元数据（`WLMD`），对旧 Loader 完全透明，供 PC 工具与相机内 Mod 管理页读取：

```c
// sdk/include/wl_types.h (严格 96 字节, packed)
typedef struct __attribute__((packed)) wl_mod_meta {
    char     magic[4];      // "WLMD"
    uint16_t meta_version;  // 1
    uint16_t version;       // (major << 8) | minor
    uint16_t min_core_api;  // 最低要求的 wl_core_api_t.api_version
    uint8_t  priority;      // 0..255 (越小越先执行, 默认 50)
    uint8_t  flags;         // 保留, 0
    uint32_t required_caps; // 依赖的 WL_CORE_FLAG_* 能力位 (缺任一位即拒载)
    char     mod_id[24];    // ASCII 唯一标识, 如 "wl.demo"
    char     name[32];      // UTF-8 显示名称
    char     author[24];    // UTF-8 作者
} wl_mod_meta_t;
```

---

## 3. 双层 ABI 契约规范（零硬编码地址机制）

### 3.1 Layer 0 → Layer 1：`wl_loader_info_t`（ABI v2，14 words / 56 字节）

常驻 Loader 在调用任意 `.PAT` 的 `INIT` 函数时，通过 `r0` 传入只读 `INFO` 表：

| 偏移 | 字段 | 类型 | 说明 |
| :---: | :--- | :--- | :--- |
| `+0x00` | `abi` | `uint32_t` | `2` |
| `+0x04` | `size` | `uint32_t` | `56` |
| `+0x08` | `sync` | `int (*)(uint32_t addr, uint32_t len)` | 清理 D-Cache 并失效 I-Cache/BTB |
| `+0x0C` | `cell_addr` | `uint32_t` | 常驻 Loader 状态字地址（高 16 位为 `WL.PATCH` 基址） |
| `+0x10` | `pool_alloc` | `void *(*)(uint32_t size, uint32_t flags)` | 系统堆分配 |
| `+0x14` | `pool_free` | `int (*)(void *ptr)` | 系统堆释放 |
| `+0x18` | `version_code` | `uint32_t` | 如 `0x0204`（v2.4） |
| `+0x1C` | `resident_id` | `uint32_t` | 当前常驻固件 CRC32 |
| `+0x20` | `cjk_font_table` | `uint32_t` | 常驻统一字体表地址 |
| `+0x24` | `crc32` | `uint32_t (*)(const void *, uint32_t)` | 复用常驻 CRC32 表 |
| `+0x28` | `apply_edits` | `int (*)(const void *recs, uint32_t n, uint32_t delta)` | SMP 停核安全热修补函数 |
| `+0x2C` | `load_file` | `int (*)(const char *path, uint32_t diag[4])` | **核心递归加载原语（完全可重入、纯栈状态）** |
| `+0x30` | `symbols` | `const wl_sym_table_t *` | 常驻资产符号表（FNV-1a 32-bit hash → addr, size） |
| `+0x34` | `debug_cell_addr` | `uint32_t` | 指向 104 字节共享状态块指针的 RAM 锚点（`+0x60` PTP 扩展，`+0x64` Core API 指针） |

### 3.2 Layer 1 → Layer 2：`wl_core_api_t`（v6，19 words / 76 字节，与 v3 – v5 同；v2 为前 18 words / 72 字节，v1 为前 12 words / 48 字节）

`WL.PATCH` 初始化时将 `wl_core_api_t *` 写入 `*(uint32_t *)(*(uint32_t *)info->debug_cell_addr + 0x64)`。
所有 C Mod 的启动桩 `sdk/runtime/wl_entry.c` 均通过这条链自动发现 `api`，**Mod 二进制内不硬编码任何机身 RAM 地址**。

| 偏移 | 字段 | 说明 |
| :---: | :--- | :--- |
| `+0x00` | `magic` | `0x50414C57` (`"WLAP"`) |
| `+0x04` | `api_version` | 当前为 `5`（后续版本递增且严格向后兼容，只在尾部追加字段；v4 不加字段，只放宽 `register_menu` 的项数；v5 不加字段，新增 `wl.stock` 服务） |
| `+0x08` | `size` | v1 `48`，v2 `72`，v3 / v4 / v5 `76` |
| `+0x0C` | `loader_info` | 透传 `const wl_loader_info_t *` |
| `+0x10` | `cfg_read` | `int (*)(uint32_t tag, uint32_t out4[4])` — 读写共享 `WL.CFG` |
| `+0x14` | `cfg_write` | `int (*)(uint32_t tag, const uint32_t in4[4])` |
| `+0x18` | `register_tick` | `int (*)(uint32_t period_ms, wl_tick_fn_t fn, void *ctx)` — 周期节拍总线（最多 16 槽） |
| `+0x1C` | `register_overlay` | `int (*)(uint32_t priority, wl_overlay_fn_t fn, void *ctx)` — 取景绘制总线（按优先级升序，最多 16 槽） |
| `+0x20` | `ptp_register` | `int (*)(uint32_t opcode, wl_ptp_fn_t fn, void *ctx)` — 经常驻 `debug_ptp + 0x60` 分发 |
| `+0x24` | `mod_count` | 已成功加载的 Mod 计数 |
| `+0x28` | `core_flags` | 能力位图（只表示能力）：`bit0=CFG`, `bit1=TICK_BUS`, `bit2=OVERLAY`, `bit3=PTP_EXT`；`bit4` 曾为 Phase 2 的 `CRASH_SKIP`，已移出 |
| `+0x2C` | `core_status` | 运行状态（v1.1，原 `reserved`）：`bit0=CRASH_SKIP`（本次开机因 `.BOOTING` 跳过 `MODS/`），`bit1=SEALED`（注册已关闭、总线已发布） |
| `+0x30` | `register_jpeg_pre` | v2：`int (*)(uint32_t priority, wl_jpeg_pre_fn_t fn, void *ctx)` — 拍照 JPEG 编码前像素总线（`core_flags bit5=JPEG_PRE`） |
| `+0x34` | `get_service` | v2：`const void *(*)(uint32_t fnv1a(name), uint32_t min_version)` — 命名服务子表（`bit7=SERVICES`） |
| `+0x38` | `lease_create` | v2：`wl_lease_t *(*)(uint32_t bytes, wl_lease_release_fn_t on_release, void *ctx)`（`bit6=LEASE`） |
| `+0x3C` | `lease_acquire` | v2：`void *(*)(wl_lease_t *)` — 加锁并返回基址（未分配时自动从图像池分配），失败/忙返回 `NULL` |
| `+0x40` | `lease_release` | v2：`void (*)(wl_lease_t *)` — 解锁 |
| `+0x44` | `lease_free` | v2：`int (*)(wl_lease_t *)` — 立即把内存还给原厂图像池（记录保留，可再次 acquire） |
| `+0x48` | `register_menu` | v3：`int (*)(const wl_menu_page_t *)` — 声明式设置页（`bit9=MENU`；构建无 Mods 页时为 `NULL` 且不置位） |
| `+0x4C` | `hook_add` | v7：`int (*)(const wl_hook_t *, wl_hook_fn_t, void *ctx, uint32_t priority)` — 共享挂点（见 3.5.1） |
| `+0x50` | `service_add` | v8：`int (*)(uint32_t name_hash, const void *table)` — Mod 发布服务（见 3.5.3） |

**版本与大小校验规则（v1.1）**：Mod 按自己**要求的**版本校验表大小（`api->size >= wl_core_api_size_for(meta.min_core_api)`），而不是按编译所用 SDK 的 `sizeof(wl_core_api_t)`；访问比 `min_core_api` 新的字段前必须用 `WL_API_HAS(api, field)` 判断。这样用新 SDK 编译、只依赖 v1 的 Mod 仍可在 v1 Core 上加载。

### 3.3 v2 总线、租约与命名服务（Phase 3）

**pre-JPEG 像素总线**：Core 独占原厂编码网关 `0x10096EE6`，只对 5 个拍摄上下文调用点（主图、第二主图、3 个派生编码）分发。内置功能不再各自安装 gate，而是以固定优先级作为静态客户端登记（`skin_soften 10`、`soft_focus 20`、`photo_lut 30`、`film_grain 40`、`date_stamp 50`）；Mod 用 `register_jpeg_pre(priority, fn, ctx)` 插入任意位置（同优先级按注册顺序）。Mod 回调收到规范化的 `wl_jpeg_frame_t`（`format` NV16/NV12、`width/height`、`y/c` 平面与步长、`site`），Core 在每个 Mod 回调前对所有平面行做 clean+invalidate、回调后做 clean（逐行调用，保持在原厂行维护分支内），Mod 直接用 CPU 读写像素即可。

**图像池租约**：Core 独占原厂 `0x100CC6F6`（is-empty）与 `0x100CC710`（teardown）入口，先通知内置监听者（`photo_lut` 的 64 MiB LUT 释放逻辑），再处理 Mod 租约。规则：
- `lease_create` 只建记录（必须在 `wl_mod_init` 内，绑定 owner；Mod 加载失败时随 owner 回滚）；
- `lease_acquire` 加锁并按需分配（扫描 80 个原厂池，校验 DRAM 范围与 64 字节对齐），`generation` 每次重新分配 +1，Mod 据此判断内容是否需要重载；
- 原厂回收时只回收**未加锁**的租约（被 JPEG/tick 回调持有的跳过，与 `photo_lut` 一致），回收后调用 `on_release`（原厂 teardown 上下文，禁止阻塞）。

**命名服务**（`get_service(wl_fnv1a_32(name), min_version)`，每张子表以 `{version, size}` 开头、只在尾部追加）：
- `"wl.camera"` v1：`ms()`、`ui_phase()`、`view_kind()`、`is_photo_liveview()`；
- `"wl.file"` v1：`read(path, buf, max, &got)`（按 256 KiB 分块维护 Cache，可直接读入租约内存；阻塞，只在 init/tick 中调用）；
- `"wl.draw"` v1（仅有 overlay 总线时，`bit8=DRAW`）：`fill_rect`、`clear_rect`、`draw_image`（y 向下，仅在 overlay 回调中使用）。

**C 运行时**：上述 JPEG 分发、租约管理与服务由 `features/card/core_rt/core_rt.c` 实现，用 `arm-none-eabi-gcc` 按 Core 分配的尾部地址分别链接到三个基址（原厂函数用绝对地址常量，与汇编共享的表用 `--defsym`），因此与其余尾部代码一样通过三基址重定位校验。启用 `core_api` 的卡构建因此需要 Arm GNU Toolchain。

### 3.4 v3 – v6 声明式菜单与 Mods 管理页（Phase 4）

**入口**：`扩展 > 实验 > Mods`（`features/card/mods_ui.py`，页 986/987；启用 `core_api` 的卡构建自动带上菜单框架与该页）。菜单代码只是薄胶水，文本与逻辑全部在 C 运行时（`core_rt.c` "Mods page"），经 `MODS_OPS` 表调用。

**列表页（986）**：每次打开重读 `MODS.LST`，每行显示 `[状态] 名称`（名称取自 Mod 尾部 META，未加载时为文件名）；一屏 8 行，放不下时由原厂列表滚动并显示滚动条（`menu/scroll.py`）：菜单代码按屏幕上的行号向 Core 要文字（`core_mods_text`、`core_mods_count`）。根菜单值显示「已加载数 on」或 `Safe mode`（`.BOOTING` 跳过）。状态：
| 状态 | 含义 |
| :--- | :--- |
| `On` / `Off` | 已加载且启用 / 已停用 |
| `On*` | 已启用，下次开机加载 |
| `Off*` | 已停用，但本次开机仍在运行（不热卸载，保守回收） |
| `Missing` / `Old Core` / `No caps` / `Failed` / `Err n` | 文件不存在 / `min_core_api` 高于本 Core / 缺 `required_caps` / `wl_mod_init` 失败 / 其他 `load_file` 结果码 |
| `Skipped` | 本次开机因 Crash-Loop Guard 跳过 |

**单 Mod 页（987）**：标题固定为「插件 / Mods」（不往标题栏写动态文字，否则原厂返回角标绘制出错，`wl_menu_page_t.title` 不再显示）；行 0 是 Core 自己的行「名称 版本」，值为状态，OK 是开关：停用时在该行行首插入 `#`，启用时删去名字前的注释前缀（其余行逐字节保留），整文件 `0x301` 截断重写；写失败时弹出「设置未保存」并重读卡上实际内容。之后是 Mod 通过 `register_menu` 声明的控件。整页是一个列表，一屏 8 行，滚动和列表页相同。每次从列表进入都从第一行开始。只有正在调节 `CHOICE` 时，上下键才由 Core 处理（`core_mods_step`）。

**控件模型**（`sdk/include/wl_menu.h`）：一个 `wl_menu_page_t`（即 `PAGE`：标题 + 项 + `get/set/ctx`；v3 Core 1..4 项，v4 Core 1..16 项 `WL_MENU_MAX_ITEMS`），项为 `ACTION`（OK → `set(id, 0)`）、`SWITCH`（显示 On/Off，OK 取反）、`CHOICE`（2..8 个选项，OK 循环到下一项）。不支持嵌套 `PAGE`（注册即拒绝）。规则：
- 多于 4 项的页需要 v4：要么 `min_core_api = 4`，要么像范例那样先注册长页、返回 `0` 时改注册 4 项以内的短页（v3 Core 会整页拒绝多于 4 项的页）；
- 只能在 `wl_mod_init()` 内注册，每个 Mod 一页，按隐式 owner 存放；Mod 加载失败随 owner 回滚（`core_lease_drop_owner` 一并清除）；封存后一律返回 `0`；
- 注册时校验大小、项数、种类、标签与选项指针，任何一项不合法整页拒绝；
- `get/set` 在相机 UI 任务中、该页显示时调用，不得阻塞；数值持久化由 Mod 自己负责（如 `cfg_write`）；
- v5 及以下 Core 字符串为 ASCII（标签 ≤ 24 字符、选项 ≤ 10 字符，超出截断），中文界面下按 UTF-16 显示同一 ASCII 文本；v6 起见 3.4.1。

**META 发现**：Core 在注册表记录的尾部基址（`diag[0]`、大小 `diag[1]`，加载成功或 `INIT` 拒载时尾部保留）中找第一个 4 字节对齐、`meta_version = 1` 的 `"WLMD"`；`tools/build_mod.py` 在编译时保证这个位置就是 `WL_MOD_META`。

**文本槽**：没有空闲块，列表根标签/值与 6 行占用研究用 SD 模块宿主的 `modules` 块（216..223，两者不会同时构建）；其余的行和两页标题用共享池（263、289、290；256、258..261、266..277），只在打开、绘制和滚动时写。

参考实现：`mods/menu_example/menu_example.c`（v1.2，`min_core_api = 6`：SWITCH + CHOICE + ACTION 共 5 项，标签与选项都是三语 `WL_TEXT`，值存 `WL.CFG` 标签 `WLME`）。

#### 3.4.1 v6 中文标签与拨盘调值

`CORE_API` v6 表大小不变（76 字节），只改 Core 对菜单字符串和按键的解释：
- **三语字符串**：`WL_TEXT(en, hans, hant)` 展开为 `en "\x1f" hans "\x1f" hant`（UTF-8）。Core 打开页面时经原厂设置读取（`setting_read`，键 `0x1400`：简体 26、繁体 27）取界面语言，繁体取第 3 段，缺则退简体，再缺退英文；其他语言显示英文段。不含 `0x1F` 的普通 ASCII 字符串照旧。按整字符截断（标签缓冲 48 字节、选项 32 字节），残缺或 4 字节 UTF-8 显示为 `?`；菜单胶水的 `text_ascii` 把 UTF-8 解码为 UTF-16（≤ 24 字）。
- **字库**：只有卡上常驻 CJK 字库（GB2312 一级 + Big5 一级）里的字能显示；`tools/build_mod.py` 在编译时取出所有 `WL_TEXT`，缺字直接报错，含 `WL_TEXT` 却 `min_core_api < 6` 也报错（旧 Core 会把整串当 ASCII 显示）。`build_mod --check` 列出这些字符串。
- **拨盘调 `CHOICE`**：拨盘和上下键平时移动光标；在 `CHOICE` 行按 OK 进入调值状态，值显示为 `< 值 >`，此时上/下键和拨盘逐项切换（首尾循环，每次切换都立即调用 `set`），再按 OK 退出；返回或离开页面后再进入时也不在调值状态。`SWITCH` 与 `ACTION` 的 OK 行为不变。
- Core 自己的字符串（On/Off、无设置、`MODS.LST` 为空）同样按界面语言显示。

### 3.5 v5 按名字引用原厂地址（`wl.stock`）

需要挂原厂代码、调原厂函数或读原厂数据的 Mod 不写地址，只写名字；名字到地址的解析在开机加载 Mod 时完成，所以同一个 `.PAT` 能放到任何导出了这些名字的机型上。

**导出名**：每个机型的 `CameraProfile.exports`（`platform/profile.py`）列出 Mod 可用的名字。挂点是 `Anchor`（地址 + 原厂字节，最多 16 字节，`verify()` 对原厂 EG 校验）；函数（Thumb 位已置）、数据地址和数值是整数。构建 `WL.PATCH` 时，这张表（`u32 count` + 每项 `{fnv1a(name), address, length, stock[16]}`）放进 Core，由 `get_service("wl.stock", 1)` 提供 `find(hash)` 和 `is_stock(entry, length)`。Z30 C 1.20 目前导出 `mods/` 里五个 Mod 用到的 18 个名字（`prop.read_flag`、`mtp.prop_list_object`、`video.mux_configure`、`lv.focal_gate_call`、`wifi.country_table_ref` 等）。

**Mod 侧**（`sdk/include/wl_types.h`）：
- `WL_IMPORT(var, "name", addend)`：开机时 `var.value = 地址 + addend`；汇编里 `ldr r12, =var; ldr r12, [r12]`。跳回原厂代码用挂点名加偏移（如 `"prop.read_flag", 8 + 1`）。
- `WL_MOD_SITE_JUMP(uid, "site", length, fn)`：把挂点前 `length` 字节换成跳到 `fn` 的 Thumb-2 `ldr.w pc`（字对齐 8 字节，否则 10 字节，余下补 NOP）。
- `WL_MOD_SITE_PTR32(uid, "site", symbol)`：把挂点处的 4 字节（如代码里的字面量）换成 `&symbol`。
- 用到这些的 Mod 必须声明 `.min_core_api = 5` 和 `WL_CORE_FLAG_SERVICES`（`tools/build_mod.py` 强制）。

**开机流程**（`sdk/runtime/wl_entry.c`，常驻 Loader 不变）：版本与能力检查之后，入口桩先解析全部名字，再用 `is_stock` 确认每个挂点仍是原厂字节（Core 按 Loader 写入的位置读：代码走可写 DRAM 别名），任何一项不满足就拒载、不写任何字节；然后每个挂点调用一次 `info->apply_edits()`（与静态 Edit 相同的停核写入）；`wl_mod_init()` 失败时先恢复挂点，再撤销静态 Edit。Mods 页显示 `Failed`（结果码 14）。

**构建侧检查**：`card.mod_links()` 从任何 `.PAT` 的 TAIL 读出挂点与导入（`wl_link_desc_t`，魔数 `WLLKSI01`）；`build_mod.py --check` 列出它们并按本程序的 profile 检查；`mod_set.check()` 按本次 `WL.PATCH` 的导出表（Core 报告 `stock`，也记进 kit 的 `EG209020.json`）检查名字、长度，以及与 `WL.PATCH` 和其他 Mod 的挂点重叠；反向还原校验（`restore_check`）把解析出的挂点算作该 Mod 的声明 Edit，参考加载器也按入口桩的方式写入。

**开机开销**：每个名字一次哈希比较，每个挂点十几字节比较和一次停核写入；与从 SD 卡读取 `.PAT` 相比可以忽略。

### 3.5.1 v7 共享挂点（`hook_add`）

任何原厂 Thumb 代码位置都可以由多个客户端共享，不再为每个新需求加一条专用总线。
- **声明**：Mod 用 `WL_HOOK(name, 地址, 8 或 10, 原厂字节...)` 声明挂点，在 `wl_mod_init` 里 `wl_hook_add(api, &name, fn, ctx, 优先级)` 加入；优先级或上 `WL_HOOK_AFTER` 表示在被替换的原厂指令执行**之后**调用。回调签名 `fn(uint32_t *regs, void *ctx)`，`regs[0..12]` 为 r0–r12、`regs[13]` 为 lr，可读可改，返回后按 `regs` 恢复。
- **重放**：`tools/build_mod.py` 用 capstone 把被替换的原厂指令重定位为位置无关代码（`bl` → `blx r12`，`adr` / `ldr` 字面量 → `movw/movt`），写进 `wl_hook_t.replay`；窗口内有跳转、IT 块或其他 PC 用法时编译失败（该位置不能共享）。
- **Core**：16 个槽位（共最多 32 个客户端），每个槽位有前置 / 后置两个跳板。某地址的第一个客户端触发安装：重放代码拷进 Core 槽位（Mod 卸载不影响），挂点经 `apply_edits` 写成跳往前置跳板的跳转（核对原厂字节）。之后的客户端只加入链表，并且必须声明与槽位相同的长度和原厂字节。前置链 → 重放 → 后置链 → 回到原处。链表随其他总线一起在封存时发布，Mod 失败按 owner 回滚。
- **`WL.PATCH` 内置功能**：`core_api.shared_hook(plan, 地址, 原厂字节, 函数, 优先级, 名称, after)` 把内置钩子登记为静态客户端（适配器从 `regs` 载入 r0–r11 再调用原有汇编钩子）。目前胶片颗粒的「写入 NEF」（前置，40）和画幅比例的 crs 裁切（后置，50）共享 `0x101B86B4`；肌肤柔化的人脸框锁存（前置，10）和 3D 追踪（前置，20）共享检测结果写入函数 `0x101944B0`；非 Core 构建仍用旧的独占写法。
- API 表 v7 为 20 words / 80 字节（新增 `hook_add`）。

### 3.5.2 Mod 里的汇编源文件

`tools/build_mod.py` 除 C 外还接受 `.S` 文件，以及 `.py` 文件：其中 `mod_asm()` 返回 `{函数名: 汇编}`，每个函数生成一个 `.S`（`.thumb_func`、全局符号，局部标签互不冲突），由 gcc 汇编后与 C 一起链接。汇编用 `z30_extensions.assembly` 的写法，所以内置功能的 `cave_source()` 这类函数可以原样复用：原厂地址照旧写数字（`movw/movt`），Mod 自己的符号写名字（`constant('r0', 'g_state')`、`invoke('my_fn')`），生成字面量池载入，由三基址比对重定位。示例见 `tests/test_mod_sdk.py`（内置 3D 追踪的检测缓存代码编进 Mod 并运行）。

### 3.5.3 v8 Mod 服务（`service_add`）

Mod 之间的接口不再经过 Core：一个 Mod 在 `wl_mod_init` 里 `wl_service_add(api, "名字", &表)` 发布一张函数 / 数据表（第一个字是版本号，和 Core 服务的约定一样），其他 Mod 用现有的 `wl_get_service(api, "名字", 最低版本)` 取得。
- **查找**：`get_service` 先查 Core 自己的服务（`wl.camera` / `wl.file` / `wl.draw` / `wl.stock`），再查 Mod 服务。Mod 服务直接从暂存表读，所以按 `MODS.LST` 顺序，后加载的 Mod 在自己的 `wl_mod_init` 里就能看到先加载的；封存之后所有 Mod 都能看到，暂存表不再变化。
- **限制**：只能在加载期间（封存前）注册；名字已被占用（包括 Core 的名字）、表为空或满 16 个时返回 0。Mod 初始化失败，它注册的服务按 owner 回滚，和总线一样。
- **命名**：建议用 Mod 自己的前缀（如 `fx.faces`）；`wl.` 留给 Core。
- API 表 v8 为 21 words / 84 字节。

### 3.6 单 `.PAT` 二进制跨 Z30 / Zfc / Z50 通吃的约束
1. **不使用 `wl_camera.h` 的固定机身地址**：相机状态、文件读取与 OSD 绘制一律经 `get_service()` 获取（见 3.3；`wl_camera.h` 仅保留给 Z30 专用调试 Mod）。
2. **原厂代码与数据按名字引用**（`WL_IMPORT` / `WL_MOD_SITE_*`，见 3.5）；静态 `WL_MOD_EDIT_*` 写的是固定地址，只用于单机型调试 Mod。
3. 名字的含义必须跨机型一致：挂点处被替换的指令、跳回位置的寄存器约定都由导出它的机型保证。原厂代码结构不同的机型不导出该名字，Mod 就会被拒载，而不是写错代码。
4. 参考实现：`mods/heavy_example/heavy_example.c`（只用总线与服务，不含任何机身地址）；`mods/m900`、`mtp_fast`、`wifi_5ghz`、`video_rot`、`focal_length`（按名字挂原厂代码）。

---

## 4. 统一 C Mod SDK 与三基址编译链

### 4.1 关键设计细节
- **编译参数**：`arm-none-eabi-gcc -mthumb -mcpu=cortex-a7 -Os -ffreestanding -fno-builtin -fno-common -fomit-frame-pointer -ffunction-sections -fdata-sections`
- **入口固定在偏移 0**：`sdk/linker/wl_mod.ld` 将 `KEEP(*(.text.wl_entry))` 固定在段首，因此 `INIT` 偏移永远是 `0`。
- **`.bss` 折叠进 `TAIL`**：链接脚本将 `*(.bss .bss.* COMMON)` 放入 `.data`，并在段尾放一个 `LONG(0)`，强制 `.data` 为 `PROGBITS`，使扁平 `.bin` 携带零初始化静态变量的空间（常驻 Loader 只读入文件本身，没有清零步骤）。此前没有这个字时，只有 `.bss` 的 Mod 的 `.data` 是 `NOBITS`，`objcopy` 不输出它，这些变量落在 Mod 块之外；`menu_example` 等小变量没出过问题，`photo_fx` 的 152 KiB 表暴露了它。代价是 `.bss` 按原大小占文件空间。
- **多文件 Mod**：仓库 `mods/<name>/` 下除 `<name>.c` 外的其他 `.c` 一起编译（`mod_set.catalog_sources`），例如 `photo_fx` 用三个包装文件把内置功能的 `modules/*/*.c` 原样编进来。
- **三基址重定位验证**：`tools/build_mod.py` 将同一组 `.o` 分别链接到 `0x20000000`、`0x31230000`、`0x42460000`：
  1. 对比基址 0 与基址 1，提取全部 `ABS32` 与 `MOVT` 重定位表；
  2. 用重定位表把基址 0 搬移到基址 2，要求与独立链接的基址 2 **逐字节完全一致**（否则编译失败），从源头杜绝漏重定位。

### 4.2 Mod 启动与故障隔离流程
1. 开机后约 0.5 s，常驻 Loader 加载 `A:\Z30\WL.PATCH`（在 Zfc/Z50 上可统一使用 `A:\WL\WL.PATCH` 或按机身目录约定）。
2. `WL.PATCH` 的 `core_api_init()` 分配/复用 `debug_state`，写入 `api_table` 指针至 `+0x64`。
3. `load_mods()` 打开 `MODS\MODS.LST`（纯 ASCII 文本，每行一个 `.PAT` 文件名，支持 `#` / `;` 注释与空行），逐行调用 `info->load_file()`。
4. **故障隔离**：单个 `.PAT` 缺失、CRC 错误、ABI 版本不匹配或 `wl_mod_init()` 返回 `0`，只跳过该 Mod，不影响后续 Mod 与相机正常启动。
5. **按名字的挂点（v5）**：Mod 若声明了 `WL_IMPORT` / `WL_MOD_SITE_*`，`wl_entry` 在 `wl_mod_init()` 之前经 `wl.stock` 解析、核对原厂字节并写入（见 3.5），失败时不写任何字节。
6. **EDITS 撤销（v1.1）**：常驻 Loader 先写 `EDITS` 再调 `INIT`，因此 `tools/build_mod.py` 会把每条静态 Edit 的「写回原厂字节」记录追加到 TAIL 末尾，并填入 `wl_entry.c` 的 `wl_undo_desc_t`。`wl_entry` 在任何拒载（Core 版本/大小、`required_caps`）或 `wl_mod_init() != 1` 时调用 `info->apply_edits()` 撤销，原厂挂点不会残留指向未初始化 Mod 的跳转。
7. **Owner 绑定与回滚（v1.1）**：Core 在每次 `load_file()` 前把当前注册表槽位（从 1 开始，0 = Core 自身）设为隐式 owner，`register_tick/overlay/ptp_register` 自动打上该 owner；`load_file()` 结果不为 `1` 时回滚该 owner 的全部注册。Mod 侧 ABI 不变。
8. **暂存 + 封存（v1.1）**：注册只写入暂存表；`MODS.LST` 处理完后 `seal` 一次性把暂存表发布到分发器读取的活动表（先写表项、屏障后写计数），并关闭注册（之后注册一律返回 `0`），避免分发器在另一任务中读到正在移动或回滚的表项。
9. **Mod 注册表（v1.1）**：每个 `MODS.LST` 条目一条 48 字节记录（`name[28]`、`load_file` 结果码、`diag[4]`），供诊断与 Phase 4 插件管理页使用（结果码：`1` 成功，`2` 文件不存在，`14` `INIT` 拒载/失败，其余同 `WL.LOG`）。

---

## 5. 移植到 Nikon Zfc / Z50 的完整 BSP 适配清单

Z30、Zfc、Z50 同属 **EXPEED 6（双核 ARM Cortex-A7，Thumb-2 + ARM 混合）** 平台，RT-OS、文件系统对象、SMP IPI、图形渲染器与内存布局高度相似。移植到一台新机身（如 Zfc 1.70 或 Z50 2.51），只需完成以下 **BSP 配置文件**（建议独立为 `platform/zfc_xxx.py` / `platform/z50_xxx.py`）：

### 5.1 Layer 0（常驻 Loader）必需符号清单（共 ~20 项）

| 类别 | 符号 / 参数 | Z30 C 1.20 参考值 | 在新机身固件中的定位方法 |
| :--- | :--- | :--- | :--- |
| **内存映射** | `BASE`、`CODE_LO..CODE_HI` | `0x10020000..0x10700000` | 检查启动 Scatter 表与 DRAM 镜像区 |
| **可写别名** | `ALIAS`（DRAM 代码写窗口） | `0xCC400000 - 0x10000000` | 查 MMU 页表（L1 section 表）中映射同一物理 DRAM 的可写 RW 别名 |
| **主内存区** | `RAM_LO..RAM_HI` | `0xC1800000..0xC7A00000` | 查 Scatter 目标段与堆区边界 |
| **空闲锚点** | `CELL`、`DEBUG_STATE_CELL` | `0xC1832D30`、`0xC1832D40` | 找未使用的静态零初始化 RAM 字（如菜单 page-0 空记录） |
| **IMU 触发点** | `IMU_SITE`、`ACCEL_READ`、`SUCCESS`、`FAILURE` | `0x1021C360` | 搜索加速度计轮询循环（约 50 ms 周期，失败跳转停机分支） |
| **UI 就绪标志** | `UI_SERVICE_PHASE` | `0xC181F6FC` | 查开机早期 0 → liveview 后 1/2 的状态字节 |
| **标准库** | `MEMSET`、`MEMCPY` | `0x10199C40`、`0x10199BDC` | 字符串/初始化调用交叉引用 |
| **文件 I/O** | `SET_PATH`、`OPEN`、`READ`、`CLOSE`、`FD_CLOSE`、`FD_WRITE`、`SUCCESS` | `0x1033829E` 等 | 搜索 `"A:\\"` 路径字符串交叉引用 |
| **堆管理** | `POOL_ALLOC`、`POOL_FREE` | `0x10211F4C`、`0x10211F5E` | 查带 2 参数 `(size, flags)` 的主堆分配器 |
| **SMP 停核** | `SMP_REGISTRY`、`CPU_COUNT`、`IPI_SLOT`、`IPI_HANDLER`、`IPI_LOCK/UNLOCK/CALL/WAIT_DONE` | `0x10051978` 等 | 搜索 SGI/IPI 分发器（`mcr p15` / GIC ICDI 操作附近） |

### 5.2 Layer 1（`WL.PATCH` Core API）必需挂点清单

| 总线 / 服务 | Z30 C 1.20 参考挂点 | 作用 |
| :--- | :--- | :--- |
| **`tick_bus`** | `0x1021C360`（复用 `IMU_SITE`） | 接管 50 ms 周期回调，分发 `register_tick()` |
| **`overlay_bus`** | `0x103BC4D0`（OSD 图像渲染调用点） | 在 liveview OSD 绘制后分发 `register_overlay()` |
| **`WL.CFG` 存储** | `CACHE_CLEAN_INVALIDATE` (`0x10204B7C`) + 文件 I/O | 统一 24 字节键值配置读写 |
| **`jpeg_pre_bus`（Phase 3）** | `0x10096EE6`（gate）+ 5 个调用点 `0x100A6198` 等；`CACHE_CLEAN` `0x10204B0C` | 拍照 JPEG 编码前 NV16/NV12 像素管线 |
| **`pool_lease`（Phase 3）** | `0x100CC4F2/512/588/63C`（池查询/分配/释放/可用）；gate `0x100CC6F6`、`0x100CC710` | 图像池借用与模式切换回收 |
| **服务（Phase 3）** | `MS_CLOCK`、`UI_SERVICE_PHASE`、`VIEW_KIND`、OSD target/busy、OpenVG `RECT`/`IMAGE`/`vgGeti/Seti` | `wl.camera` / `wl.draw` |

### 5.3 Mod 导出名（v5，`CameraProfile.exports`）

不是移植的必需项：缺少某个名字只影响用到它的 Mod（构建时 `mod_set.check` 报错，开机时被拒载）。为新机身补一个名字时：
- 挂点要和 Z30 上语义相同：被替换的原厂指令做同样的事（Mod 会原样重放它们），跳回点紧接在被替换字节之后；对不上就不要导出，而是给该机型写单独的 Mod 或新名字。
- `Anchor` 的原厂字节由 `CameraProfile.verify()` 对该机型的原厂 EG 校验；函数地址带 Thumb 位，ARM 函数不带。
- 名字的 FNV-1a 哈希不能重复（`core_api.stock_table()` 检查）。

### 5.4 推荐的多机型仓库结构
当同时维护 Z30 / Zfc / Z50 时，建议采用「**单内核 + 多 BSP + 共享 SDK/Mods**」结构：

```text
wonder-lantern/
  platform/
    base.py            # CameraProfile 数据类（定义上述全部 BSP 符号接口；本仓库为 src/z30_extensions/platform/profile.py）
    z30_120.py         # Nikon Z30 C 1.20 profile
    zfc_170.py         # Nikon Zfc profile
    z50_251.py         # Nikon Z50 profile
  core/
    card.py            # WLCP Format 2 打包/解析/三基址重定位 (100% 共享)
    loader.py          # 常驻 Loader v2.4 生成器 (按 CameraProfile 参数化)
    core_api.py        # Core API 总线 + MODS.LST 加载器 (按 CameraProfile 参数化)
  sdk/                 # 100% 跨机型共享 C Mod SDK
    include/wl_sdk.h
    linker/wl_mod.ld
    runtime/wl_entry.c
  mods/                # 100% 跨机型共享的原子 Mod C 源码
    demo/
    m900/
    birdeye/
  tools/
    build_mod.py       # 统一编译工具 (100% 共享)
  tests/
    test_mod_sdk.py    # Unicorn 全自动端到端仿真验证 (可针对每个 profile 运行)
```

---

## 6. 验证标准（Unicorn 端到端回归）

任何新机型移植完成后，只需把新机型的 `CameraProfile` 接入 `tests/test_mod_sdk.py`，在 PC 上 5 秒内即可离线验证以下全部关键路径（无需先冒风险刷真机）：
1. 常驻 Loader v2.4 在 Unicorn 中正确触发并加载 `WL.PATCH`（含 CRC32、三基址重定位、SMP 停核同步、临时缓冲释放）；
2. `WL.PATCH` 正确发布 `wl_core_api_t` 到 `debug_state + 0x64`；
3. `WL.PATCH` 正确解析 `MODS.LST`，加载多个由 `arm-none-eabi-gcc` 编译的独立 `.PAT` 并验证故障隔离；
4. Mod 成功通过 `wl_lookup_symbol()` 发现常驻资产，并经 `wl.stock` 解析导出名（解析值与原先写死的地址一致、挂点写入与构建侧预测一致、未导出名 / 已被改动的挂点 / `wl_mod_init` 失败都保持原厂字节）；
5. `tick_bus` 按设定周期分频触发，`overlay_bus` 严格按优先级升序执行。

---

## 7. 安全与演进规范（后续阶段设计约束）

为兼顾 EXPEED 6（Z30 / Zfc / Z50）的轻量同步特性与长期多机身稳定性，后续 Phase 2–4 遵循以下工程规范（全部在现有 Loader v2.4 上纯靠卡侧实现，无需重刷常驻固件）：

1. **自动防死机循环保护（Crash-Loop Guard）**
   - `core_api_init()` 在加载 `MODS.LST` 前写入临时启动标记（如 `Z30/MODS/.BOOTING`），所有 Mod 初始化完成并稳定运行数秒后自动清除；
   - v1.1 清除条件：至少 `BOOT_CLEAR_TICKS`（40 × 50 ms）个 IMU 节拍，**且**（存在 overlay 总线时）已完成 `BOOT_CLEAR_OVERLAY_ROUNDS`（30）次取景绘制，从而覆盖「进入取景后才崩溃」的 Mod；若一直没有取景绘制（回放/菜单开机），在 `BOOT_CLEAR_MAX_TICKS`（100 ≈ 5 s）后清除；
   - 残留标记会让之后每次开机都跳过 `MODS/`，直到删除 `Z30/MODS/.BOOTING`（读卡器，或 USB `0x9FFA` 删除 `.BOOTING`）；
   - 若上次开机因某个 Mod 异常死机或扣电池导致标记残留，下次开机自动跳过 `MODS/`，直接安全启动，减少手动放置 `WL.SKIP` 的频率。
2. **能力位图预检（`required_caps`）与严格拒载原则**
   - Mod 在 `wl_mod_meta_t` 中声明依赖的 `core_flags` 能力位图（如 `WL_CORE_FLAG_OVERLAY`、`WL_CORE_FLAG_CFG`、`JPEG_PRE` 等）；
   - 加载器在调用 `wl_mod_init()` 前自动比对当前机身能力，缺能力直接跳过并记录原因；**不支持的能力必须明确返回失败或置 `NULL`，绝不提供返回成功的空函数（no-op）敷衍**。
3. **声明式菜单控件模型（Phase 4，已实现，见 3.4）**
   - Mod 不直接向原厂菜单/触控对象注册裸函数指针，而是向 Core 提交声明式控件表（`PAGE` / `ACTION` / `SWITCH` / `CHOICE`）与局部 ID；
   - 由各机型的 Core 统一负责原生菜单槽位分配、绘制与输入路由，使同一份 Mod 菜单代码在 Z30 / Zfc / Z50 上 100% 复用。
4. **命名服务绑定与单 `.PAT` 二进制通吃**
   - 在 `CORE_API` v2 中将相机只读状态查询（时间戳、LiveView 状态、OSD 基础绘制）封装进函数表，彻底移除 Mod 中对 `wl_camera.h` 固定地址的依赖，使**同一份 `.PAT` 二进制文件无需重编即可跨 Z30 / Zfc / Z50 运行**。
5. **资源所有权（Owner）与保守回收原则**
   - 所有回调槽、图像池租约（`pool_lease`）与配置项均绑定所属 `mod_id`；
   - 若无法证明原厂固件或 DMA 已完全停止引用某回调或缓冲区，宁可保留到关机重启，绝不贸然释放。
6. **独立反向还原校验（多机型移植 CI，Phase 5 已实现）**
   - 新机型（Zfc / Z50）构建完成后运行独立校验器：将所有声明的 `Edit` 反向撤销必须能**逐字节还原出原厂固件**，杜绝未声明的意外改写。
   - 实现：`src/z30_extensions/restore_check.py`（命令行 `tools/verify_restore.py --source Z_30_0120.bin <套件目录>`）。分两层检查：原厂 EG → `EG209020.BIN`（常驻报告中的 edits / reclaimed_writes / zeroed_ranges），常驻内存 → 加载 `WL.PATCH` 与 `MODS.LST` 中启用的 `.PAT` 之后的代码（经 DRAM 别名）与 scatter RAM。每层三条规则：Edit 的 expected 等于下层字节；与下层不同的字节全部在声明 Edit 内；写回 expected 后逐字节等于下层。另核对每个 Mod 尾部 `WLUNDO01` 撤销记录恰好写回它全部 Edit 的原厂字节。
   - `card.write_kit()` 每次构建都运行（失败则不写任何文件，CLI/GUI 显示每层结果）；`tests/test_mod_sdk.py` 用 Unicorn 中真实常驻加载器加载后的内存再跑代码层校验，并验证能抓到人为的未声明写入。
7. **Mod 集合与 USB 增量同步（Phase 5）**
   - `mod_set.py`：Mod 以 `mods/` 目录名、`.c` 或 `.PAT` 指定，8.3 文件名；构建前按 Core 报告检查 `min_core_api` / `required_caps` / 重复 / 数量上限 / Edit 重叠，`MODS.LST` 按 META `priority` 排序；CLI `--mod`，GUI「卡上 Mod」勾选区。
   - PTP `0x9FFA` `op 3 = CHECK(name, crc32)`：Core 端流式计算卡上 `Z30/MODS/<name>` 的 CRC-32；`z30_ptp_xfer.py sync-mods` 只推送不一致的文件，`MODS.LST` 最后推送，`--keep-list` 保留相机端开关。
8. **`CameraProfile`（Phase 5）**
   - `src/z30_extensions/platform/profile.py` 定义 5.1 节所列 BSP 数据（内存映射、别名、RAM、卡目录、原生函数、带原厂字节的挂点），`verify(stock)` 校验 SHA-256、CRC、scatter 表与每个挂点；目前仅 `z30-c1.20`，`zfc` / `z50` 为未移植占位，调用时明确报错。
   - O3 起，profile 是这些地址的唯一来源：`Plan` 带 `profile`（默认 Z30），`features/card/loader.py` 经 `addresses(plan.profile)`、`core_api.py` 经 `plan.profile` 取地址，不再自带字面量。两文件里保留的大写名字（`CELL`、`OPEN`、`CACHE_CLEAN` 等）只是 Z30 值的别名，供只针对 Z30 的工具和测试使用。
   - 新机型必须填写的字段见 `profile.REQUIRED`（`natives` / `data` / `anchors` 三组）；`profile.missing()` 列出未填项，`verify()` 会把它们作为问题报告。
   - 仍未进 profile 的 Z30 专属部分：`imu_hook`、`date_stamp`、`ready_banner`、`debug_ptp` 等功能模块自带同值常量（`tests/test_mod_set.py` 核对它们与 profile 一致）；`StockImage` / `Plan` 仍按 Z30 的 SHA-256 和 scatter 校验源固件；`core_api` 的 JPEG gate 里复制的原厂序言指令也只对 Z30 成立。
9. **`WL.LOG` Mod 报告（O5）**
   - 加载器在 Core 初始化返回之后才写（截断）`WL.LOG`，写完置 cell 的 DONE 位。Core 在此后的第一个 tick 把 `WL.LOG` 重写为：加载器那一行 + `CORE A= N= L= X=` + 每个 `MODS.LST` 条目一行 `MOD <文件> S= B= T= E= F=`（`core_rt.c` `core_write_log`）。只有列出了 Mod 或被防死机跳过时才写。
   - 主机端：`card.parse_wl_log()`、`tools/read_wl_log.py`；真机步骤见 `docs/device-test-checklist.md`，其中护栏用调试 Mod `mods/guard_test`（`GUARD.CFG` 选择回滚或挂起）。

