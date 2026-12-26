# 云创色彩与照片 LUT 五图预览

适用于 Z30 C 1.20 的 SD 卡补丁功能。无需改动常驻加载器。

- **图形构建器（自动集成）**：在「写入 / 更新功能」勾选照片 LUT（含云创色彩）或选择 `full` 时，生成的 `Z30/WL.PATCH` 自动包含五图预览，并自动扫描目标卡已有配方（含旧命名 `B1..9`、`C1..9`、`LUT1..9`）补齐缺失的规范化花朵 PNG（`B01..16.PNG` / `LUT01..16.PNG`），不增加额外界面开关。后续导入自定义或内置 LUT / 云创色彩配方时，自动根据最终 `YF4` 的 RGB65 预览头生成对应花朵 PNG 并成对写入，不重建 `WL.PATCH`；删除云创槽位时同步清理对应 `Bxx.PNG`。运行时仅依赖 NumPy 与 Python 标准库 `zlib`，无需安装 Pillow，兼容旧版打包构建器（v1.0.0）加载新源码。
- **命令行（显式选用）**：预设 `color-five-ui` 自动带入 `photo-lut`，保留单页 i 菜单。第二页由 `imenu-page2` 或 `full` 启用；命令行单独的 `full` 仍不含五图。

## 命令行构建

只需常规构建依赖（Keystone 与 NumPy，不依赖 Pillow）。`--color-five-dir` 可选。指定它时，工具从该 Z30 目录内的 `NP3/B01.YF4` 至 `B16.YF4`、`LUT/LUT01.YF4` 至 `LUT16.YF4` 生成独立 PNG，跳过未安装的槽位。每个 YF4 只读取前 1024 字节的 RGB65 预览信息（兼容黑白配方的全零 `HS01` 块）。只构建补丁时无需配方目录。

按[卡加载器说明](card-loader.md)准备独立工作目录 `out`，放入与机身已刷版本对应的 EG209020.BIN 和 EG209020.json，保留原卡文件，不要将输出目录指向 SD 卡。

```sh
python tools/build_card.py --source Z_30_0120.bin --output out --patch-only --menu-tab \
  --preset full color-five-ui --color-five-dir /path/to/local/Z30
```

输出为 `out/Z30/WL.PATCH`。仅用 `patch.py` 的 `--card --patch-only` 在空目录构建时，工具会按当前源码推算加载器，不能证明与已刷版本匹配。

## 命令行单独同步预览图

图形构建器导入配方时已自动生成同槽 PNG。如果通过外部工具手动拷贝了 `YF4`，也可以用以下命令单独同步卡上 `Z30` 目录中的花朵 PNG（仅更新有配方且图片内容变化的槽位，不写 `WL.PATCH`、加载器、配置或 YF4）：

```sh
python -m z30_extensions.host.color_previews /Volumes/SD_Card/Z30
```

从源码目录直接运行时，macOS 和 Linux 可在命令前加 `PYTHONPATH=src`。如已在本地生成配对文件，直接将同名 YF4 和 PNG 一起放入卡内对应目录即可。例如 `Z30/NP3/B01.PNG` 和 `Z30/LUT/LUT01.PNG`。安全弹出后装回相机并开机。请避免新配方搭配过期 PNG，机内不会比较配方内容是否改变。

预览使用由 `wl_builder/samples/flower.jpg` 裁切缩放的内置 102×76 RGB 样图（`host/color_preview_flower.rgb`）和 RGB65 模型生成，展示静态风格，不随强度变化。仅支持工具生成的 102×76、8 位 RGBA、单 IDAT 且小于 20 KiB 的 PNG。开机在两组 YF4 缓存扫描后逐槽读取，验证头部、长度、IDAT 校验值及结尾。32 个固定缓冲区共 640 KiB，菜单和拨轮操作不读卡。名称来自配方缓存。未安装的槽位不会读取残留 PNG，缺图或校验失败时显示内置原色花朵。

## 交互和实现

- 在拍照 i 菜单添加云创色彩或照片 LUT。网格直接转拨轮沿用原有条带。按 OK 借用原厂优化校准事件和五图页面，四页分别容纳 5、5、5、2 项，含 OFF。
- 左右移动预览，实体或屏幕 OK 保存，取消或半按退出应恢复进入前状态。照片 LUT 开启时，前拨轮或上下键调节 100%、75%、50%、25%，标题显示强度。
- `features/photo/imenu_page2.py` 仅在启用时分配 OK 回调。`features/photo/color_five_ui.py` 的 SITE_* 常量记录十处 C 1.20 指令窗口及预期字节，覆盖图像描述、两个标签入口、标题、分页、焦点、优化校准预览、输入、清理与退出。会话标志为 0 时走原厂分支。共用 `features/menu/images.py` 注册资源，仅五图的连续 33 个 ID 跳过原厂范围检查。
- 预览和保存复用两套颜色控制器。页面退出时对未确认的改动执行恢复。带启动提示的卡补丁复用现有叠加层画前拨轮图标。

## 验证边界

运行 `python tools/lint.py` 和 `python tools/run_tests.py test_color_five_ui test_presets test_gui test_imenu_page2 test_photo_lut_menu test_card`。本地完整运行五图指令测试需要根目录下的 C 1.20 更新包和 Unicorn。测试使用真实链接的 Thumb 代码，模拟控件、预览和保存回调，无法验证显示效果、真实文件写入和取景器颜色。

### 真机记录

2026-12-26，Nikon Z30 C 1.20，常驻加载器 2.5，`full color-five-ui`，构建标识 `SD-flower-1`。WL.PATCH SHA-256 为 `23584715617370ed16f06c3b946165cd7582f4879a459f0eb28195b56b59487f`。

- 开机日志 `S=01`。通过 USB 读取两个目录共 32 个图片缓冲区，逐字节匹配各自的 PNG。画面中 B01–B09、L05–L14 的 19 张缩略图与文件解码后的 RGB 像素完全一致。
- 从 i 菜单按 OK 进入两种五图页，云创从 OFF 浏览至 B05，取消回到 OFF。L09 切换至 L10 后取消回到 L09。副拨轮将 100% 调到 75%，取消后重新进入为 100%。原厂优化校准仍显示原厂素材和 NL 选中状态。
- 本轮未实测触屏确认、半按退出、重启保存、全部强度档、网格直接转拨轮、拔卡恢复及取景器颜色准确性。
- 图形构建器集成已在本地通过 8 模块单元测试（174 项）及打包版 `WonderLanternZ30.app` v1.0.0（无 Pillow 环境）worker 端到端模拟卡验收（空卡安装、云创/彩色 LUT/黑白精确 LUT 导入、覆写拒绝、PNG 失败回滚、删除清理、旧卡与旧命名补图、`WL.PATCH` 哈希不变）；通过图形构建器实卡换配方并重启的真机闭环待后续实卡验证。
