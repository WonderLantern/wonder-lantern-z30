# Wonder Lantern Z30 离线构建指引

目前只支持 **Z30 原版 C 1.20 固件**。

功能从存储卡上的补丁文件加载：相机里只刷一次**加载器固件**（`EG209020.BIN`），所选功能打包成**卡文件**（`Z30/WL.PATCH`）放在存储卡上，开机约 0.5 秒后由加载器读入。以后换功能、更新版本都只换卡文件，不用再刷机；只有加载器本身有底层更新时，打包工具才会提示重刷一次。卡文件出问题时，拔卡或换文件重启即可恢复。原理见 [SD 卡加载说明](docs/card-loader.md)。

## 图形界面（推荐）

Windows 用户不需要安装 Python。带截图的完整步骤见 [图形界面打包教程](docs/gui-tutorial.md)，简要步骤如下：

1. 从 [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) 下载 `WonderLanternZ30-windows-x64.zip`，完整解压。
2. 把原版固件 **Z_30_0120.bin** 放进解压后的文件夹，程序会自动填入；也可以手动选择。
3. 打开 `WonderLanternZ30.exe`，等待显示校验通过。
4. **打包加载器 EG 固件（只需一次）**：点“打包加载器 EG”，到 `output/card` 取 **EG209020.BIN**，通过 设定菜单 → 固件版本 刷进相机。先不放卡文件，确认相机与原厂一致、固件版本页正常。
5. **打包功能卡文件**：“加载器文件夹”会自动指向刚才的文件夹；勾选功能，点“打包卡文件”，把生成的 `Z30` 文件夹复制到存储卡根目录，重启相机。约 0.5 秒后功能出现，取景上方会短暂显示一个小对勾。
6. **以后换功能或更新版本**：用新版程序、同一个加载器文件夹重新打包卡文件（先移走旧的 `Z30/WL.PATCH`），替换卡上的文件即可。程序提示需要更新加载器时，才重做第 4 步。

加载器文件夹里的 `EG209020.json` 记录了已刷加载器的身份和能力，打包卡文件时要用到，请和 `EG209020.BIN` 一起保留。

程序需要 Windows 10/11 自带的 Microsoft Edge WebView2 运行时。文件夹要整体保留，不能只复制 exe。需要命令行或其他系统时，继续看下面的步骤；安装依赖后也可以运行 `python patch_gui.py` 打开同一个界面。

## 命令行：准备文件

安装 Python 3.10 或更新版本，下载并解压本项目的完整源码。

把原版固件 **Z_30_0120.bin** 放进项目文件夹，与 `patch.py` 放在一起。不要只下载 patch.py，项目中的 `src` 文件夹也需要保留。

## 命令行：打包加载器和卡文件

在项目文件夹里打开 PowerShell，依次执行：

```powershell
python -m pip install '.[sound]'
python patch.py --card --source "Z_30_0120.bin" --output "output/card"
```

第一条命令安装依赖，只需首次执行。第二条会显示交互式预设菜单，选好后在 `output/card` 生成加载器固件 `EG209020.BIN`（和它的报告 `EG209020.json`）以及卡文件 `Z30/WL.PATCH`。预设可自由组合（完整功能列表见 [功能一览](docs/features.md#功能一览)）：

- **`full`**（默认，直接回车即可）：启用全部 31 项主力功能，包括：
  - `custom-disp`：自定义 DISP（每页独立设置水平仪含 Type A、曝光图表含原厂直方图 / 亮度波形图 / RGB 分量图 / RGB 叠加波形 / RGB 叠加直方图、详细/简洁信息；见[自定义 DISP 文档](docs/custom-disp.md)）
  - `shutter-sound`（自定义快门声音与 25%–200% 音量）、`m900`（M 档 900 秒）、`mtp-fast`（MTP 加速）、`video-rot`（视频自动方向）、`bitrate-slowmo-uncap`（高码率与 25 分钟慢动作）
  - `aspect-profiles`（自定义画幅与原生黑边取景）、`photo-zebra`（照片斑马纹与 Fn 一键开关）、`imenu-page2`（拍照 i 菜单两页 24 格）、`wifi-5ghz`（Wi-Fi 5 GHz 地区解锁）
  - `photo-lut`（DLTP v5 `.YF4` 完整表与 1 KiB Direct-ISP / 尼康 `.NP3` 导入、强度、Fn+拨盘切换）、`soft-focus`（柔焦）、`skin-soften`（美颜磨皮）、`film-grain`（胶片颗粒）、`date-stamp`（胶片风格日期水印）、`portrait-ui`（竖拍显示）
  - `gyro-evr`（陀螺仪电子防抖与可选 Gyroflow 元数据）、`3d-tracking`（3D 跟踪）、`af-frame-colour`（对焦框颜色）、`af-jump-confirm`（对焦跳变确认）、`af-tracker`（AF-C 跟踪）、`focus-lock`（对焦范围锁与距离标尺）、`iso-double-click`（双击 ISO 切换自动 ISO）、`focal-length`（CPU 镜头焦距显示）、`nef-menu`（NEF 压缩菜单）
  - `pre-capture`（预拍摄）、`live-photo`（实况照片）、`open-gate`（3:2 全画幅 3072×2048 录像）、`oversampled-1080p`（1080p 超采样），这四项只在卡加载版中；`starlight`（星光视图）
- **可选预设（不在 `full` 中）**：
  - `liveview-dual`、`level-type-a`：旧版独立预设，已在 `full` 中被 `custom-disp` 取代，不能与 `custom-disp` 同选。
  - `nef-uncompressed`、`nef-compressed`：构建时固定 NEF 压缩类型，无菜单；与 `full` 同选时替换其中的 `nef-menu`。
  - `battery-percent`、`net-priority`、`af-priority`、`subject-shield`、`track-recover`：实验性可选预设。
  - 旧别名 `modular`（同屏＋M900＋快门声音）、`imu-embedding`（现映射为 `gyro-evr`）仍可手动输入。

多个预设可用空格或逗号分隔（例如 `custom-disp m900 mtp-fast`），重复功能自动去重。

`full` 已包含 `video-rot`，旧别名 `modular` 不包含它。第二阶段读取原厂姿态，为每个新录像封装对象锁定方向；不改像素或已有文件，未知姿态回退横向。播放器需支持方向元数据；用户已反馈横拍、两侧竖拍及录制期间方向锁定实机正常。单独使用先安装 `python -m pip install '.[video]'`；原有 `.[sound]` 也包含所需汇编依赖。

选择 `full` 或菜单第 7 项也会改变录像行为：4K 30/25/24p 高画质平均码率提高到 168 Mbps（最大 200），1080p 60/50p 提高到 90 Mbps，30/25/24p 提高到 60 Mbps；4K 200 Mbps 需要持续写入 25 MB/s 以上的卡（V60 及以上）。慢动作录制上限从 3 分钟延长到 25 分钟，FAT32 最多生成 8 个文件，exFAT 使用单个大文件。码率菜单及设置保存需要 Keystone，可通过 `.[sound]` 安装。作者报告的实机测试使用包含该功能的 `full`；独立预设、普通模式 MP4、MP4/FAT32 分段、4K 码率行和其他码率尚未单独验证，详见[视频码率与慢动作限制](docs/bitrate-slowmo-uncap.md)。4K 50p/60p 帧率解锁的可行性结论见[专题分析](docs/uhd-4k60-feasibility.md)。

也可跳过菜单，在命令里写出所需组合：

```powershell
python patch.py full --card --source "Z_30_0120.bin" --output "output/card"
```

脚本调用或重定向输入时，省略预设默认 full；加 `--interactive` 可强制显示菜单。程序会检查原版固件哈希，原始文件不会被修改，也不会覆盖已有文件。

## 刷入加载器，放入卡文件

看到 `Built` 和文件路径，表示打包完成。打开 `output/card` 文件夹：

- **EG209020.BIN**：加载器固件，独立 EG 模块，不是完整 Nikon 更新包。通过 设定菜单 → 固件版本 刷进相机，只需一次。
- **EG209020.json**：加载器的构建信息，不用复制到相机，但以后打包卡文件要用到，请保留。
- **Z30/WL.PATCH**：功能卡文件。

1. 刷入 `EG209020.BIN`，先不插卡文件，确认固件版本页正常、相机与原厂一致。
2. 把 `Z30` 文件夹复制到存储卡根目录（即卡上有 `Z30/WL.PATCH`），重启。约 0.5 秒后功能出现。
3. 卡上的 `Z30/WL.LOG` 应为 `WL.PATCH S=01 …`；其他代码的含义见 [SD 卡加载说明](docs/card-loader.md)。

## 以后换功能：只换卡文件

加 `--patch-only` 只生成卡文件。输出到新的空目录时按本程序构建的加载器打包（同一版本程序每次构建的加载器完全相同，不用先打包加载器）；相机里刷的是更早版本的加载器时，输出到当时的 `output/card` 目录（先移走旧的 `Z30/WL.PATCH`），按那份加载器打包：

```powershell
python patch.py liveview-dual m900 mtp-fast --card --patch-only --source "Z_30_0120.bin" --output "output/card"
```

卡文件按这份已刷的加载器构建，复制到卡上替换旧文件即可，不用重刷。只有新卡文件用到这份加载器不具备的能力（例如新的卡文件格式）或它的字体里没有的字时，命令才会拒绝并提示更新加载器；这时去掉 `--patch-only`、换一个新目录重新打包，再刷一次新的加载器。

`tools/build_card.py --source "Z_30_0120.bin" --output "output/card"` 做同样的事（`--preset` 选功能，默认 `full`），另有 `--menu-tab`（扩展菜单放到菜单左侧第 8 个标签）和 `--no-banner`（去掉取景就绪提示）。

## 不用卡：整体刷入（开发者）

省略 `--card` 时，功能直接写进一个完整的 EG：

```powershell
New-Item -ItemType Directory -Force output | Out-Null
python patch.py full --source "Z_30_0120.bin" --output "output/EG209020.BIN"
```

这种方式每换一次功能都要重刷，出问题也不能拔卡恢复，只用于开发和对照测试；图形界面不提供。

## 常见问题

- **Windows 提示“已保护你的电脑”**：程序没有代码签名。请确认文件来自本项目 Releases 并核对 SHA-256，再决定是否运行。
- **程序打不开或提示缺少文件**：确认已完整解压，并且没有把 exe 单独移出文件夹。
- **找不到 python**：确认已安装 Python。Windows 下也可以把命令里的 `python` 换成 `py`。
- **SHA-256 mismatch**：固件不匹配，请使用未经修改的原版 Z30 C 1.20。
- **Already exists / Refusing to overwrite**：移走之前生成的文件（换功能时是旧的 `Z30/WL.PATCH`）再运行；程序不会覆盖旧文件。
- **提示需要新的加载器（build a new resident EG）**：新卡文件需要的东西，相机上的加载器没有。换一个新目录、不加 `--patch-only` 重新打包，刷入新的加载器固件。
- **放了卡文件但功能没出现**：看卡上的 `Z30/WL.LOG`；没有这个文件说明加载器没找到 `Z30/WL.PATCH`，其他代码见 [SD 卡加载说明](docs/card-loader.md)。

离线检查不保证所有相机行为，各功能的实机验证范围见[验证说明](docs/verification.md)。
