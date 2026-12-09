# 内置功能拆成 Mod 组：方案（2026-12-08）

> **状态：实验性，暂停开发（2026-12-08）。** 日常使用的是不带 Core 的全内置 `WL.PATCH`。Mod 相关代码和测试保留（测试只在完整回归里跑，`--fast` 不跑），GUI 默认不显示 Mod 选项（设 `WL_MODS=1` 才显示）。以后的方向见 `docs/feature-units-design.md`。

目标：`WL.PATCH` 只留 Core、加载器和少数必须开机早期改的东西，其余功能按相近程度合成几个 `.PAT`。只做 Z30（不跨机型），原厂地址直接写数字。

## 可用的框架（Core API v8）

| 需要 | 用什么 |
|---|---|
| 改原厂行为、和别的功能共用一处 | 共享挂点 `WL_HOOK` / `wl_hook_add`（16 槽位、32 客户端） |
| 只自己用的地址 | 静态编辑 `WL_MOD_EDIT_*`（`mod_set` 检查重叠） |
| 周期任务（原 IMU tick / `on_load`） | tick 总线 |
| 取景绘制（原 `overlay_draw_extras`、`0x103BC4D0`） | overlay 总线 + `wl.draw` |
| JPEG 像素处理（原 `0x10096EE6` 链） | JPEG 总线（优先级：柔化 10、柔焦 20、LUT 30、颗粒 40、日期 50） |
| 设置页、设置保存 | `register_menu` + `WL.CFG`（取代 `WL-xxx.CFG`） |
| 两组 Mod 之间的接口（Fn 列表、i 菜单项、人脸框） | v8 Mod 服务 `wl_service_add` / `wl_get_service` |
| 现有汇编 | `build_mod` 的 `.py` 源文件（`mod_asm()`，复用 `cave_source()`） |

## 分组

| Mod（建议文件名） | 包含的功能 | 现状 | 主要工作 | 难度 |
|---|---|---|---|---|
| `CONNECT.PAT` 连接 | MTP 加速、Wi-Fi 5 GHz、网络优先 | 前两个已是 Mod | 合并两个 Mod；网络优先（C 348 B）改用 tick + overlay 总线 | 低 |
| `CONTROLS.PAT` 操作 | M900 长曝光、ISO 双击、快门音 | M900 已是 Mod | ISO 双击一个挂点；快门音要菜单的文件选择页 | 低–中 |
| `NEF.PAT` NEF 压缩 | NEF 压缩菜单 | — | 5 个挂点 + 一页设置；固定压缩的两个预设留作内置 | 低–中 |
| `LV_HUD.PAT` 取景信息 | 对焦锁定、水平仪、电池百分比、焦距 | 焦距已是 Mod | 三者原来争 `0x103BC4D0`，改为都挂 overlay 总线，冲突自然消失；对焦锁定 C 8.7 KB；水平仪依赖对焦锁定的绘制，放同一个 Mod | 中 |
| `PHOTO_FX.PAT` 照片效果 | 肌肤柔化、柔焦、颗粒 | ✅ 已完成 | 后续：人脸框改挂 `0x101944B0` | — |
| `PHOTO_LOOK.PAT` 照片风格 | 照片 LUT、日期水印、高光显示（斑马纹） | — | LUT 约 1900 行汇编（`.py` 复用）；JPEG 总线 30 / 50；Fn 列表由本 Mod 发布服务 `look.fn`，以后别的 Mod 也能往 Fn 列表加项 | 中–高 |
| `AF.PAT` 对焦追踪 | 3D 追踪、AF 框颜色、AF 追踪器 | — | 3D 追踪已是共享挂点客户端；AF 追踪器 C 15.9 KB + 28 KB 工作区（租约）；原 IMU tick 改 tick 总线 | 高 |
| `VIDEO.PAT` 视频 | 视频旋转、码率 / 慢动作解锁 | 旋转已是 Mod | 码率是数据表（卡构建已是 RAM 副本 + 字面量重定向，可照搬） | 中 |
| `GYRO.PAT` 陀螺仪 | 陀螺仪 e-VR（含 Gyroflow 子开关） | — | C 36 KB，IMU 挂点；等 gyro/IMU 合并计划落地后再拆 | 高 |
| `ASPECT.PAT` 画幅 | 画幅比例（裁切、遮罩、XMP） | — | 约 20 个挂点；XMP 已是共享挂点客户端 | 高 |
| `IMENU.PAT` i 菜单第 2 页 | i 菜单第 2 页 | — | 发布服务 `imenu.items`，画幅、颗粒、LUT、日期、柔化等 Mod 各自登记自己的项（取代现在写死的列表） | 高 |
| `PORTRAIT.PAT` 竖拍界面 | 竖拍界面 | — | 依赖双取景的页面；放最后 | 高 |

## 留在 `WL.PATCH`

- 双取景（`liveview-dual`）：闪存构建走独立路径，竖拍界面也依赖它。
- AF 优先（`af-priority`）：改开机任务表，只能闪存构建。
- 语言裁剪、CJK 字体、菜单框架（还有内置页时）、Core 和加载器。

## 每组迁移的统一做法

1. 新建 `mods/<组>/`，C 写胶水（菜单、设置、总线注册），已验证的汇编用 `.py` 源文件原样复用，C 模块直接编译（同 `photo_fx`）。
2. 组里每个功能在 Mod 自己的设置页上都有单独的开关（`SWITCH`，或带「关」的 `CHOICE`），即时生效、默认关；关着的功能挂点照装，但回调直接返回。整个 Mod 的开关仍在 Mods 列表里，下次开机生效。
3. 设置存 `WL.CFG` 的标签；第一次启动读一次旧的 `WL-xxx.CFG`，避免用户设置丢失。
4. 在 `mod_set.BUILTIN_TWINS` 登记，拒绝和内置同名功能一起打包。
5. Unicorn 测试：加载、挂点 / 总线顺序、与内置版本行为一致（参考 `tests/test_tracking3d.py` 的输入输出用例）。
6. 真机清单加一节；真机验证通过后，再把内置版本从 `full` 预设里拿掉。

## 顺序

1. 低难度：`CONNECT`、`CONTROLS`、`NEF`，用来跑通「合并已有 Mod + 设置迁移 + 孪生检查」的流程。
2. 中：`LV_HUD`、`VIDEO`、`PHOTO_LOOK`（同时落地第一个 Mod 服务 `look.fn`）。
3. 高：`AF`、`ASPECT`、`IMENU`（`imenu.items` 服务）、`GYRO`、`PORTRAIT`。
