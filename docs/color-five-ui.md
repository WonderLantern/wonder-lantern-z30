# 云创色彩与照片 LUT 五图预览（实验）

适用于 Z30 C 1.20 的命令行卡补丁。预设 `color-five-ui` 自动带入 `imenu-page2` 和 `photo-lut`。单独的 `full` 不含五图。无需改动常驻加载器。图形构建器尚无配方目录入口。

## 本地构建

安装项目的 GUI 和验证依赖（包括 NumPy 和 Pillow）。`--color-five-dir` 可选。指定它时，工具从该 Z30 目录内的 `NP3/B01.YF4` 至 `B16.YF4`、`LUT/LUT01.YF4` 至 `LUT16.YF4` 生成独立 PNG，跳过未安装的槽位。每个 YF4 只读取前 1024 字节的 RGB65 预览信息。只构建补丁时无需配方目录。

按[卡加载器说明](card-loader.md)准备独立工作目录 `out`，放入与机身已刷版本对应的 EG209020.BIN 和 EG209020.json，保留原卡文件，不要将输出目录指向 SD 卡。

```sh
python tools/build_card.py --source Z_30_0120.bin --output out --patch-only --menu-tab \
  --preset full color-five-ui --color-five-dir /path/to/local/Z30
```

输出为 `out/Z30/WL.PATCH`。仅用 `patch.py` 的 `--card --patch-only` 在空目录构建时，工具会按当前源码推算加载器，不能证明与已刷版本匹配。

## 以后只更新预览图

图形构建器写好或替换滤镜后，当前还需单独同步 PNG。在安装了项目的 Python 环境中执行以下命令，将路径改为卡上的 Z30 目录。同步只更新有配方且图片内容变化的槽位，不写 `WL.PATCH`、加载器、配置或 YF4。

```sh
python -m z30_extensions.host.color_previews /Volumes/SD_Card/Z30
```

从源码目录直接运行时，macOS 和 Linux 可在命令前加 `PYTHONPATH=src`。如已在本地生成配对文件，直接将同名 YF4 和 PNG 一起放入卡内对应目录即可。例如 `Z30/NP3/B01.PNG` 和 `Z30/LUT/LUT01.PNG`。安全弹出后装回相机并开机。请避免新配方搭配过期 PNG，机内不会比较配方内容是否改变。

预览使用 `wl_builder/samples/flower.jpg` 和 RGB65 模型生成，展示静态风格，不随强度变化。仅支持工具生成的 102×76、8 位 RGBA、单 IDAT 且小于 20 KiB 的 PNG。开机在两组 YF4 缓存扫描后逐槽读取，验证头部、长度、IDAT 校验值及结尾。32 个固定缓冲区共 640 KiB，菜单和拨轮操作不读卡。名称来自配方缓存。未安装的槽位不会读取残留 PNG，缺图或校验失败时显示内置原色花朵。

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
- 本轮未实测触屏确认、半按退出、重启保存、全部强度档、网格直接转拨轮、拔卡恢复及取景器颜色准确性。未修改图形构建器，导入配方时自动同步 PNG 尚未接入。
