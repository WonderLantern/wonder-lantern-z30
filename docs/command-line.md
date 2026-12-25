# 命令行打包

**简体中文** · [English](command-line.en.md)

一般用户请用[图形界面](gui-tutorial.md)。先按 [README](../README.md#准备原厂固件) 准备原厂固件。

## 构建

需要 Python **3.10+** 和完整源码。以下命令在项目根目录运行（PowerShell）：

```powershell
python -m pip install '.[sound]'
python patch.py full --card --source "Z_30_0120.bin" --output "output/card"
```

- 生成 `output/card/EG209020.BIN`（加载器固件，刷一次）和 `output/card/Z30/WL.PATCH`（复制到卡上）。
- 以后换功能，加 `--patch-only` 只生成卡文件。输出到一个新的空目录时，按本程序构建的加载器打包（同一版本每次相同）；输出到含已刷 `EG209020.BIN`/`.json` 的目录时，按那份加载器打包（先移走旧的 `Z30/WL.PATCH`）：

```powershell
python patch.py liveview-dual m900 mtp-fast --card --patch-only --source "Z_30_0120.bin" --output "output/card-2"
```

- `.[sound]` 安装 Keystone 汇编器。
- 省略预设时会显示交互式多选菜单，包含 `full`、[功能一览](features.md#功能一览)中的各项功能及可选预设；直接回车选 `full`。多个预设用空格分隔，重复的功能只应用一次。
- GUI 打包程序打出的卡文件总是带第 8 个标签。即使所选功能都没有菜单页，第 8 个标签里也有“状态”页。
- 要得到和 GUI 一样的完整 `full`（扩展菜单在第 8 个标签，含预拍摄、实况照片、Open Gate 和 1080p 超采样），改用 `python tools/build_card.py --preset full --menu-tab --source "Z_30_0120.bin" --output "output/card"`。`--no-banner` 可去掉取景就绪提示，但预拍摄、实况照片、Open Gate 和 1080p 超采样也会一起去掉。
- **macOS：** 如果安装后报 `fail to load the dynamic library`，在构建用的 Python 环境里执行：

```bash
brew install keystone
ln -s "$(brew --prefix keystone)/lib/libkeystone.dylib" "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/keystone/libkeystone.dylib"
```

更详细的从源码构建步骤（含 `resident_id` 匹配、`--patch-only`、第 8 菜单标签、`WL.LOG` 排错与 `.YF4` LUT 兼容性说明）见 **[从源码构建卡文件教程](source-build-tutorial.md)**；其他常见错误见[离线构建指引](../PATCH_GUIDE.md)。

## 打包结果

| 文件 | 用途 |
| --- | --- |
| `EG209020.BIN` | 加载器固件，独立 EG 模块（不是重新封装的 `Z_30_0120.bin`），刷进相机一次 |
| `EG209020.json` | 加载器的构建报告：摘要、加载器身份和能力；以后用 `--patch-only` 打包卡文件时要用到，和 BIN 放在一起 |
| `Z30/WL.PATCH` | 功能卡文件，复制到存储卡根目录的 `Z30` 文件夹 |

- 打包工具会先校验原厂包的大小和 SHA-256，内部解码并检查各级 CRC，再逐项核对原字节、边界和不重叠条件。
- 它不修改输入，也拒绝覆盖已有输出。
- 打包完成只表示本地构建成功，不代表所有机身行为都已验证。

实现细节见[构建说明](build.md)。

## 不用卡：整体刷入（开发者）

命令行省略 `--card` 时，功能直接写进一个完整的 EG（`python patch.py full --source "Z_30_0120.bin" --output "output/EG209020.BIN"`）。这种方式每换一次功能都要重刷，出问题也不能拔卡恢复，只保留给开发和对照测试；图形界面不提供。
