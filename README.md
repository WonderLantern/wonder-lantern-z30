<p align="center">
  <img src="docs/assets/header.svg" alt="Wonder Lantern Z30" width="100%">
</p>

<p align="center">
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/releases"><img src="https://img.shields.io/github/v/release/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=builder-v*&label=release" alt="Latest builder release"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/tags"><img src="https://img.shields.io/github/v/tag/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=v*&sort=semver&label=firmware" alt="Latest firmware version"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/WonderLantern/wonder-lantern-z30/ci.yml?style=for-the-badge&labelColor=0b3f46&branch=main&label=CI" alt="CI"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/stargazers"><img src="https://img.shields.io/github/stars/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=177a7c" alt="Stars"></a>
  <a href="NOTICE"><img src="https://img.shields.io/badge/license-MIT%20and%20others-177a7c?style=for-the-badge&labelColor=0b3f46" alt="License: MIT and others, see NOTICE"></a>
</p>

# Wonder Lantern Z30

**简体中文** · [English](README.en.md)

Wonder Lantern Z30 是 WonderLantern 组织面向 **Nikon Z30 C 1.20** 的固件扩展项目，探索类似 Magic Lantern 的机身端扩展能力。它是 Z30 专用项目，不是通用的跨机型框架，也不代表 Nikon 支持或认可。

**新功能从存储卡上的补丁文件加载。** 相机里只需刷一次**加载器固件**；之后添加、去掉或更新功能，都只是换卡上的 `Z30/WL.PATCH`，不用再刷机。只有加载器本身有底层更新时，才需要再刷一次加载器（打包工具会明确提示）。

> [!TIP]
> ### 📖 [图形界面打包教程 →](docs/gui-tutorial.md) · 🛠️ [从源码构建卡文件教程 →](docs/source-build-tutorial.md) · 🎨 [照片 LUT 教程 →](docs/lut-tutorial.md) · 🌈 [云创色彩（.NP3）教程 →](docs/cloud-color.md) · 🔊 [自定义快门声音教程 →](docs/shutter-sound-tutorial.md)
> 第一次使用？跟着教程一步步完成：下载打包程序 → 选择 SD 卡盘符自动校验加载器 → 打包并刷入加载器 / 写入功能卡文件。打包程序同时内置 **「照片 LUT」**（34 款精选 3D LUT 预设，也可导入 `.cube`）、**「云创色彩」**（16 个尼康云创配方，也可导入 `.NP3`）与 **「快门声音」**（支持 MP3/WAV/M4A 拖拽裁剪、8 kHz 试听与一键写卡），前两项都能先在照片上预览效果。

> [!IMPORTANT]
> ### 💾 SD 卡文件系统说明（exFAT / FAT32）
> - **加载器 v2.3+**：已兼容 **FAT32**（在原厂仅支持 8.3 短文件名的 FAT32 驱动下自动回退查找 `Z30/WL~1.PAT` 和 `Z30/WL.PAT`）与 **exFAT**。
> - **旧版加载器（v2.2 及更早）**：仅支持 **exFAT**，FAT32 卡无法加载 `Z30/WL.PATCH`；升级到 v2.3 加载器或在电脑上将 SD 卡格为 exFAT 即可解决。

> [!WARNING]
> 修改固件有风险。刷入加载器前请确认：
> - 保留未经修改的 `Z_30_0120.bin`；
> - 知道如何通过 **设定菜单 → 固件版本** 重新升级。
>
> 只要能进入升级页面，就能刷回原厂固件；项目交付的每个加载器固件都会先检查这一点。卡文件出问题时，拔卡或换文件重启即可恢复，不需要重刷。打包程序本身不连接相机。

## 工作方式

| 部分 | 放在哪里 | 内容 |
| --- | --- | --- |
| 加载器固件 `EG209020.BIN` | 刷进相机，**只需一次** | 原厂固件、带常用字的中文字体（GB2312 一级字、Big5 常用字）和一个加载器。不插卡时与原厂一致 |
| 功能卡文件 `Z30/WL.PATCH` | 存储卡 | 所选功能的代码和补丁。开机约 0.5 秒后由加载器读入内存，功能随即出现 |
| 加载日志 `Z30/WL.LOG` | 存储卡（加载器写入） | 一行结果，`S=01` 表示加载成功 |
| 诊断日志 `Z30/WL-DIAG.LOG`、`Z30/WL-EXC.LOG` | 存储卡（“状态”页的“导出日志”写入） | 相机状态、错误，以及原厂固件保存的上一次异常记录，见 [诊断日志](docs/diagnostic-log.md) |

- **换功能只换卡文件：** 在打包工具里重新勾选功能，生成新的 `WL.PATCH` 复制到卡上，重启即可。
- **什么时候要重刷加载器：** 卡文件按相机上那份加载器构建。只有新的卡文件用到这份加载器不具备的能力（例如新的卡文件格式），或用到它的字体里没有的字时，打包工具才会拒绝生成并提示更新加载器。平常添加功能或更新版本都不需要。
- **安全检查：** 加载器写入前会检查卡文件的 CRC、加载器身份和每处原字节，任何一项不符都不改动相机内存，相机保持原厂行为。
- **加载提示：** 加载成功后，照片取景上方显示约 1.2 秒一个对勾（48×48，白色对勾加深色描边，尺寸和原厂取景图标同档，没有底板），扩展菜单的“状态”页显示卡文件是否加载、版本和功能数。

原理、日志代码和实机记录见 [SD 卡加载说明](docs/card-loader.md)。

## 功能一览

`full` 包含下表全部二十九项功能，也可以单独选择或任意组合。带菜单页的功能会自动带上扩展菜单框架；菜单框架不再依赖快门声音，不选 `shutter-sound` 时不包含声音功能。

| 预设 | 功能 | 说明 |
| --- | --- | --- |
| `custom-disp` | 自定义 DISP 与实时曝光示波器：在 对焦与显示 → 自定义 DISP 中为 `DISP 0–3` 每页单独设置水平仪（关闭 / 原厂 / Type A）、曝光图表（关闭 / 原厂直方图 / 亮度波形图 Luma Wave / RGB 分量图 RGB Parade / RGB 叠加波形 RGB Wave / RGB 叠加直方图 RGB Hist）和详细 / 简洁信息；`DISP 4` 保持关闭显示屏；总开关关闭时与原厂完全一致；在 `full` 中取代 `liveview-dual` 与 `level-type-a` | [文档](docs/custom-disp.md) |
| `red-night` | 星空红光模式：整块屏幕变红，或只让菜单和取景信息变红，保护夜间视力；只改屏幕，不影响照片、视频和 HDMI。对焦与显示 → 星空红光模式 | — |
| `shutter-sound` | 从 SD 卡读取自定义电子快门声音，可开关、选择文件、调节音量（25%–200%）、预听、重新加载 | [图文制作教程](docs/shutter-sound-tutorial.md) · [技术文档](docs/shutter-sound.md) |
| `m900` | 启用原厂已有的 M 档长曝光路径，最长 900 秒 | — |
| `mtp-fast` | 加速 MTP 属性列表查询，返回数据不变 | [验证](docs/verification.md) |
| `video-rot` | 为新录像写入方向元数据，锁定开始录制时的方向 | [文档](docs/video-rotation.md) |
| `bitrate-slowmo-uncap` | 机内三档码率并记忆，提高 4K/1080p 高画质码率；慢动作录制上限延长到 25 分钟 | [文档](docs/bitrate-slowmo-uncap.md) |
| `aspect-profiles` | 六种照片比例，由相机原生裁切取景并显示原厂黑边（同原厂 1:1 / 16:9），保留原厂内部网格 | [文档](docs/aspect-profiles.md) |
| `photo-zebra` | 把原厂斑马纹扩展到照片取景，开关、样式和强度独立于视频，并在自定义设定 f2 的 Fn1/Fn2 列表中增加“加亮显示”一键切换 | [文档](docs/photo-zebra.md) |
| `wifi-5ghz` | 全部有效无线配置请求 US/-1 国家码，解锁 5 GHz 连接 | 见注¹ |
| `date-stamp` | JPEG 右下角的胶片风格日期水印，五种格式、四种颜色、可选光晕，随竖拍转向 | [文档](docs/date-stamp.md) |
| `film-grain` | 机内 JPEG 加胶片颗粒，FUJI400 / HP5 两种风格、强度 1–6，移植自 Wonder Lantern Z5；可选“NEF 写入”，把对应的 Lightroom 颗粒写进 NEF 自带的 XMP；机内菜单默认关闭 | [文档](docs/film-grain.md)，已有实机确认（NEF 写入在 Lightroom Classic 和 Adobe Camera Raw 中确认） |
| `soft-focus` | 机内柔焦（白柔 / 黑柔，弱 / 中 / 强，移植自 Wonder Lantern Z5），在 3D LUT 与颗粒之前作用于 JPEG 亮度平面，支持 i 菜单快捷项，默认关闭 | — |
| `skin-soften` | 机内人像美颜磨皮（关闭 / 弱 / 中 / 强，移植自 Wonder Lantern Z5），基于原厂人脸框做保边平滑与羽化椭圆融合，支持 i 菜单快捷项，默认关闭 | — |
| `portrait-ui` | 竖拿时照片取景信息和 i 菜单改为竖版，转动后自动补全，默认关闭；触摸跟着竖版位置，i 菜单设置页按 2/3 竖版显示；快门、光圈、ISO 滑条页竖版；直方图页竖拿时显示竖版直方图 | [文档](docs/portrait-ui.md) |
| `nef-menu` | 在扩展菜单里选择 NEF 压缩类型（无失真压缩／压缩／未压缩），保存到 `Z30/WL.CFG` | [文档](docs/nef-compression.md)，12/14 位下三个选项已有实机确认 |
| `gyro-evr` | 陀螺仪电子防抖与 Gyroflow 元数据：录像时打开电子减震即生效，修正偏航、俯仰、滚转，与镜头 VR 协同，对焦框/主体识别框跟随裁切缩放；自定义菜单可选标准 / 增强 / 原厂裁切 / 关闭，并独立开关 Gyroflow 元数据写入（200 Hz 陀螺仪、加速度计及逐帧焦距/曝光） | [防抖文档](docs/gyro-evr.md) · [Gyroflow 元数据](docs/imu-embedding.md) |
| `3d-tracking` | 3D 跟踪：照片 AF-C + 自动区域 AF 下，起始框自动出现，半按跟踪框里的主体，松开后框回来；自动区域 AF（人物）/（动物）下转为眼睛 / 人脸对焦，识别丢失时改用物体跟踪继续跟；物体跟丢后在原位置重新开始，被挡住时框不跳走；照片拍摄菜单里选关闭 / 开启，默认关闭；开启时 AF-C 增强停用 | [文档](docs/3d-tracking.md)，已有实机确认 |
| `af-frame-colour` | 对焦框颜色改为类似尼康 EXPEED 7 机型（Z9、Z8、Z6III 等）的风格：跟踪框和人物 / 动物框平时白色，半按对上绿色、没对上红色，AF-S 和 AF-C 相同；录像模式的人物 / 动物框为白色；AF-C 普通自动区域框对上时绿色；其他框不变；照片拍摄菜单里可选开启 / 关闭（默认开启） | [文档](docs/af-frame-colour.md)，已上机使用，AF-A 下的框颜色待确认 |
| `af-tracker` | AF-C 增强：仿 EXPEED 7 机型的无主体跟踪对焦。照片模式自动区域 AF-C 半按时，图像跟踪器锁定相机最先对上的区域并跟住它，把对焦点、搜索窗口和绿格引到主体上，画面里更近的物体不会抢焦点；场景无法跟踪（平坦、虚化、太暗）时交还原厂 AF；照片拍摄菜单 / 对焦与显示：关闭 / 开启（框组固定 3×3） | [文档](docs/af-tracker.md)，已有实机确认 |
| `focus-lock` | 对焦范围锁与距离显示：照片取景时转动对焦环会显示 EXPEED 7 式距离标尺（花朵 … ∞，标记上方显示 x.x m）；对焦与显示 → Focus limit 可把当前距离设为这支镜头的近限 / 远限，AF 不越过；每支镜头按序列号存在 `WL-FOCUS.CFG`；第三方镜头不报告距离时不可用 | [文档](docs/lens-focus-lock.md)，已有实机确认 |
| `iso-double-click` | 双击 ISO 切换自动 ISO：拍摄画面上快速按两下机身 ISO 按钮，照片模式切换 ISO 感光度自动控制开 / 关，视频模式切换 M 档自动 ISO；按住 ISO 转拨盘照旧；照片 → 连按ISO切换自动 可关闭（默认开启） | [文档](docs/iso-double-click.md)，待实机确认 |
| `focal-length` | 照片取景对所有 CPU 镜头显示当前焦距（原厂只对电动变焦镜头显示），常开 | [文档](docs/focal-length.md)，已有实机确认 |
| `photo-lut` | 拍摄直出 3D LUT：支持 DLTP v5 `.YF4`，在机内展开为 64 MiB 完整表（双核加速直出＋EXPEED 6 MIPU 60fps 实时取景预览）与 1 KiB Direct-ISP 硬件模式；支持 16 个卡槽（`Z30/LUT/LUT01..16.YF4`）、自定义名称、LUT 强度（100/75/50/25%）及 Fn＋拨盘双行快捷条；同时包含**云创色彩**：16 个 `.NP3` 预设槽位，与照片 LUT 同时只能开一个 | [LUT 使用教程](docs/lut-tutorial.md) · [云创色彩教程](docs/cloud-color.md) |
| `imenu-page2` | 拍照 i 菜单扩展至两页 24 格（支持自定义设定 f1 自定义第 2 页） | — |
| `pre-capture` | 预拍摄：半按并合焦后持续缓存，全按时保存之前的 3 或 5 张电子快门照片，再拍一张机械快门照片。拍照 → 预拍摄，默认关闭；快门不能慢于 1/60 秒 | [文档](docs/jpeg-precapture-queue.md)，仅卡加载版² |
| `live-photo` | 实况照片：半按 0.3 秒后开始缓存，另存一张内嵌按快门前约 3 秒视频的 JPEG。拍照 → 实况照片，默认关闭 | [文档](docs/live-photo.md)，仅卡加载版² |
| `open-gate` | Open Gate：原厂“画面尺寸/帧频”列表末尾增加 3:2 全画幅录像，实际编码 3072×2048（24p / 25p / 30p） | [文档](docs/open-gate-32-readout.md)，仅卡加载版² |
| `oversampled-1080p` | 1080p 超采样：原厂“画面尺寸/帧频”列表末尾增加 1080p HQ（24p / 25p / 30p），由 4K 读出 2×2 平均得到，摩尔纹比原厂 1080p 少，读出时间与 4K 相同。需要 `open-gate` | [文档](docs/oversampled-1080p.md)，仅卡加载版² |
| `starlight` | 星光视图：照片取景曝光延长到 1/15、1/8 或 1/4 秒，半按、拍摄和录像时恢复原厂；支持 Fn 切换，每次开机默认关闭 | [文档](docs/starlight.md) |

¹ `wifi-5ghz` 只改无线国家请求，不写整机销售地区或 NVRAM。原本可用 2.4 GHz 第 12、13 信道的机身可能无法再连接这些信道（推断，未实测）。它不保证相机自身的 5 GHz 热点，也不保证提速；有效信道与功率需符合使用地点的规定。

² 只在带第 8 个菜单标签和启动提示的卡文件里提供：用图形界面，或命令行 `tools/build_card.py --menu-tab`。`patch.py --card` 和整机刷写版的 `full` 不含这三项。预拍摄和实况照片都由半按触发，又需要同一块照片内存，所以同时只能开一个：打开其中一个会自动关掉另一个。

### 可选预设（不在 `full` 中）

以下预设不包含在 `full` 中，可按需单独选用或搭配组合：

| 预设 | 功能 | 说明 |
| --- | --- | --- |
| `liveview-dual` | 旧版全信息 DISP 页：在水平仪页后新增“顶部信息＋直方图＋水平仪”页；已在 `full` 中被 `custom-disp` 取代，不能与 `custom-disp` 同选 | [文档](docs/liveview-full-info.md) |
| `level-type-a` | 旧版全局 Type A 水平仪（EXPEED 7 / Z8 风格，需要 `focus-lock`）；已在 `full` 中被 `custom-disp` 的逐页 Type A 取代，不能与 `custom-disp` 同选 | [文档](docs/level-type-a-research.md) |
| `nef-uncompressed` | 构建时把 NEF 固定为未压缩（无菜单）；与 `full` 同选时替换其中的 `nef-menu` | [文档](docs/nef-compression.md)，已有实机确认 |
| `nef-compressed` | 构建时把 NEF 固定为压缩（有损，无菜单）；与 `full` 同选时替换其中的 `nef-menu` | [文档](docs/nef-compression.md)，已有实机确认 |
| `battery-percent` | 实验性：照片取景电池图标显示精确电量百分比（≤20% 变红），常开 | — |
| `net-priority` | 实验性：网络优先级菜单（默认 / 较高 / 激进），调节 Wi-Fi / PTP-IP 任务优先级 | — |
| `af-priority` | 实验性：提升连续对焦任务 CONTAF / AF_AREA 优先级（仅整机刷写） | — |

> 注：早期独立的 `imu-embedding` 预设已整合为 `gyro-evr` 菜单内的 Gyroflow 元数据开关，现作为 `gyro-evr` 的兼容别名保留。详情见[Gyroflow 元数据文档](docs/imu-embedding.md)。

## 快速开始

### 准备原厂固件

固件需要自行准备，仓库不附带原厂固件，也不附带修改后的升级包。打包工具只接受下面这个原厂文件：

| 项目 | 值 |
| --- | --- |
| 相机 / 固件 | Nikon Z30 / C 1.20 |
| 文件 | `Z_30_0120.bin`，34,496,798 字节 |
| SHA-256 | `1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a` |

### 图形界面（Windows / macOS，推荐）

每一步的截图和常见问题见 **[图形界面打包教程](docs/gui-tutorial.md)**。

1. 从 [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) 按系统下载 `WonderLanternZ30-windows-x64.zip` 或 `WonderLanternZ30-macos-arm64.zip`（Apple 芯片原生），**完整解压**后再运行。Linux 暂时没有打包版，请从源码运行。
2. 把 `Z_30_0120.bin` 放进解压后的文件夹，或在程序里手动选择。
3. 打开 `WonderLanternZ30`（Windows 是 `WonderLanternZ30.exe`，macOS 是 `WonderLanternZ30.app`），等待固件校验通过。界面可切换中文或英文、深色或浅色。
4. **首次安装加载器固件。** 选择存储卡，macOS 上按提示确认卡的根目录并点“允许访问”。点“生成加载器固件”，将 `EG209020.BIN` 直接写入卡根目录。弹出卡，插入相机刷入（设定菜单 → 固件版本）。先不放卡文件，确认相机和原厂一样、固件版本页正常。
5. **写入功能卡文件。** 把卡插回电脑，勾选功能，点“写入功能”，将 `Z30/WL.PATCH` 直接写入卡中。若选择了“本地文件夹”，再把生成的 `Z30` 文件夹复制到卡根目录。弹出卡，插回相机并开机。
6. **以后换功能：** 直接打包卡文件即可，不用再打包或重刷加载器——输出文件夹里没有加载器 EG 时，卡文件按本程序打包出的加载器构建（同一版本程序每次打包出的加载器完全相同）。相机里刷的是**更早版本**程序打包的加载器时，把输出文件夹选成那次的文件夹（先移走旧的 `Z30/WL.PATCH`）。程序提示需要更新加载器时，才重复第 4 步。

程序没有代码签名，可以先核对 Release 页面列出的 SHA-256。Windows SmartScreen 可能提示风险，程序需要 Windows 10/11 自带的 Microsoft Edge WebView2 运行时；如果 Windows 启动时报错 `Failed to resolve Python.Runtime.Loader.Initialize`（多见于直接解压网络下载的压缩包后文件带有安全锁定标记），请在压缩包上右键 → 属性 → 勾选“解除锁定”后再解压，或在解压目录的 PowerShell 中运行 `Get-ChildItem -Recurse | Unblock-File`。macOS 第一次请在 Finder 里右键 → 打开。各系统的细节见教程第 1 节。也可以从源码运行 `python patch_gui.py`，或改用命令行。

### 版本号

构建器和固件各有自己的版本号：

| | 版本号 | 在哪里 | 什么时候更新 |
| --- | --- | --- | --- |
| 构建器（打包程序） | `builder-vX.Y.Z` | [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases) 下载 | 构建器本身有更新时，才需要重新下载 |
| 固件功能（`WL.PATCH`） | `vX.Y.Z` | [标签](https://github.com/WonderLantern/wonder-lantern-z30/tags)，没有单独的下载 | 构建器启动时自动取最新版本，重新写入功能即可 |

v0.8.x 及更早的构建器没有独立版本号，它的“检查更新”链接可能打不开，请直接从 [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) 下载一次新的构建器。

### 命令行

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
- 省略预设时会显示交互式多选菜单，包含 `full`、上表各项功能及可选预设；直接回车选 `full`。多个预设用空格分隔，重复的功能只应用一次。
- GUI 打包程序打出的卡文件总是带第 8 个标签。即使所选功能都没有菜单页，第 8 个标签里也有“状态”页。
- 要得到和 GUI 一样的完整 `full`（扩展菜单在第 8 个标签，含预拍摄、实况照片和 Open Gate），改用 `python tools/build_card.py --preset full --menu-tab --source "Z_30_0120.bin" --output "output/card"`。`--no-banner` 可去掉取景就绪提示，但这三项功能也会一起去掉。
- **macOS：** 如果安装后报 `fail to load the dynamic library`，在构建用的 Python 环境里执行：

```bash
brew install keystone
ln -s "$(brew --prefix keystone)/lib/libkeystone.dylib" "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/keystone/libkeystone.dylib"
```

更详细的从源码构建步骤（含 `resident_id` 匹配、`--patch-only`、第 8 菜单标签、`WL.LOG` 排错与 `.YF4` LUT 兼容性说明）见 **[从源码构建卡文件教程](docs/source-build-tutorial.md)**；其他常见错误见[离线构建指引](PATCH_GUIDE.md)。

### 打包结果

| 文件 | 用途 |
| --- | --- |
| `EG209020.BIN` | 加载器固件，独立 EG 模块（不是重新封装的 `Z_30_0120.bin`），刷进相机一次 |
| `EG209020.json` | 加载器的构建报告：摘要、加载器身份和能力；以后用 `--patch-only` 打包卡文件时要用到，和 BIN 放在一起 |
| `Z30/WL.PATCH` | 功能卡文件，复制到存储卡根目录的 `Z30` 文件夹 |

- 打包工具会先校验原厂包的大小和 SHA-256，内部解码并检查各级 CRC，再逐项核对原字节、边界和不重叠条件。
- 它不修改输入，也拒绝覆盖已有输出。
- 打包完成只表示本地构建成功，不代表所有机身行为都已验证。

实现细节见[构建说明](docs/build.md)。

### 不用卡：整体刷入（开发者）

命令行省略 `--card` 时，功能直接写进一个完整的 EG（`python patch.py full --source "Z_30_0120.bin" --output "output/EG209020.BIN"`）。这种方式每换一次功能都要重刷，出问题也不能拔卡恢复，只保留给开发和对照测试；图形界面不提供。

## 使用说明

### 菜单与语言

- **菜单入口：** 新功能集中在 **设定菜单 → 自定义菜单**（繁体“自訂選單”，英文 `Extensions`）；只构建声音时入口叫“快门声音”。用 GUI 打包，或命令行加 `--menu-tab` 时，改为菜单左侧第 8 个标签（灯笼图标）。
- **根页：** 第一行是“状态”（卡文件是否加载、版本、功能数、设置是否保存），下面按用途分类，各功能页在分类页里（[说明](docs/menu-framework.md#根页分类2026-11-25)）。
- **直达行：** 照片画幅、照片高光显示、竖拍显示、日期水印、3D 跟踪、对焦框颜色和 AF-C 增强也列在照片拍摄菜单末尾，视频码率列在视频拍摄菜单末尾，在列表第一行按一次上键即可到达。直达行右侧固定显示 `--`。
- **语言：** 菜单跟随原厂 **语言 (Language)** 设置，显示简体中文、繁体中文或英文；其他语言显示英文。
- **补字：** 原厂中文字库只有菜单用字。加载器固件为原厂中文字体补上全部可打印 ASCII、中文标签用到的缺字、GB2312 一级字和 Big5 常用字。字形由 Noto Sans CJK 转换而来（SIL OFL 1.1）。补字不提供任意中文输入。
- **固件版本页：** 加载器固件在 设定 → 固件版本 页的版本号后面加 `+WL` 和加载器版本，不插卡也显示。项目名、版权和 GitHub 组织在扩展菜单 状态 页的前三行。

### 自定义快门声音

把声音放在 SD 卡上：

```text
SD 卡根目录/
├─ SHUTTER.WAV
└─ SHUTTER/
   ├─ 1.WAV  …  4.WAV
```

- **格式：** 8000 Hz、单声道、16 位有符号 PCM，非空且最长 1.08 秒，标准 44 字节 WAV 头。可以用 `python tools/prepare_wav.py input.wav SHUTTER.WAV` 转换。
- **触发：** 需要同时开启原厂**静音拍摄**，在静音拍照时播放；录像和非静音拍照不触发。
- **记忆：** 选择、开关和音量会保存到卡上的 `Z30/WL.CFG`，重启后自动恢复。

详见[声音说明](docs/shutter-sound.md)。

### 视频码率与慢动作

在 **自定义菜单 → 视频 → 视频码率** 中选择档位，默认“高质量”，保存在 `Z30/WL.CFG`。单位 Mbps，格式为“最大 / 平均”：

| 高画质模式 | 原厂 | 均衡 | 高质量（默认） |
| --- | --- | --- | --- |
| 4K 30p、25p、24p | 144 / 120 | 168 / 140 | 200 / 168 |
| 1080p 60p、50p | 56 / 48 | 84 / 70 | 108 / 90 |
| 1080p 30p、25p、24p | 28 / 24 | 48 / 40 | 72 / 60 |

- 慢动作录制上限从 3 分钟延长到 25 分钟：FAT32 最多分 8 个文件，exFAT 用单个文件。
- 其他模式的码率、帧率和 125 分钟上限保持原厂值。
- “原厂”档只恢复码率，不撤销慢动作扩展。

### 其他功能

- **视频方向**：开始录制时锁定 0°、90°、180° 或 270°，只写方向元数据，不旋转像素（[文档](docs/video-rotation.md)）。
- **照片画幅**：由相机原生裁切取景并显示原厂黑边，选“关闭”即恢复原厂画幅（[文档](docs/aspect-profiles.md)）。
- **日期水印**：默认关闭，只作用于机内生成的 JPEG（[文档](docs/date-stamp.md)）。

## 验证状态

离线检查和机身反馈分开记录。下表只列已有证据，不推断所有模式或故障条件都已覆盖。

| 范围 | 已有证据 |
| --- | --- |
| 构建与单元测试 | 发布前在 CI 运行单元测试；构建可逐字节重复，CRC 残差为零 |
| 加载器安装 | 维护者确认可在 Z30 C 1.20 上安装，安装后固件升级页仍可用 |
| 菜单、语言与补字 | QEMU 原生页面与 Unicorn 指令检查；中文补字、语言页（各地区列表）和固件升级页有 QEMU 检查与用户实机确认 |
| 快门声音、M900、多画幅 | 用户实机确认 |
| 自定义 DISP | 示波器在视频待机和录制中显示正常，已获用户实机确认 |
| 3D 跟踪、AF-C 增强、对焦范围锁 | 用户实机确认 |
| 预拍摄、实况照片、Open Gate、星光视图 | 各自上机测过，合在一起的 `full` 也已上机实测；星光视图各档的帧率和星点可见性没有逐项记录 |
| 日期水印 | 五种格式、四种颜色、光晕和左右竖拍已获实机确认 |
| 视频方向 | 横拍、两侧竖拍和录制中锁定有实机反馈；倒置横拍无单独记录 |
| 竖拍显示 | 布局、转动后自动补全（USB 计时约 0.3–0.5 秒）和横竖来回切换已获实机确认；正式构建去掉诊断读数后的版本另行实机确认 |
| 码率与慢动作 | 档位、均衡档和记忆功能已获实机确认；4K 200/168 码率行尚无实机记录 |
| 照片斑马纹 | 取景、独立的开关、样式和强度，以及文件完整性有机身验证 |
| MTP 加速 | 与原厂对照，590 条属性列表响应一致，查询更快 |
| Wi-Fi 5 GHz | 用户确认可连接 5 GHz；吞吐和长期稳定性未测 |
| SD 卡加载 | 加载器在 Unicorn 中与参考实现逐字节一致；常驻 EG 的语言页和固件版本页有 QEMU 检查；`full` 卡文件加载、拔卡恢复、损坏文件拒绝和固件升级已获实机确认；分类根页、第 8 个标签和取景就绪提示已获实机确认 |
| Gyroflow 元数据 | 24–120p、慢动作、4K 都能嵌入，相机回放正常，陀螺仪与画面对齐在 +4～+7 ms，逐帧焦距、连续录制、录制中关机都已实机验证；嵌入让路、FAT32 分段等未验证；逐帧曝光时间：相机上快门从 1/30 改到 1/512 都不需要同步，曝光变化与画面同一帧（60p、120p 实测），见[文档](docs/imu-embedding.md#验证) |

构建报告里的 `camera_verified: false` 表示**构建脚本本身没有做机身测试**，实机结果另行记录在各专题文档里。

## 文档

| 文档 | 内容 |
| --- | --- |
| [图形界面打包教程](docs/gui-tutorial.md) | 图文演示：校验固件、打包并刷入加载器、打包卡文件、常见问题 |
| [从源码构建卡文件教程](docs/source-build-tutorial.md) | 从源码用 CLI / GUI 构建底包与 `Z30/WL.PATCH`、`--patch-only` 与 `resident_id` 匹配、`.YF4` LUT 兼容性 |
| [离线构建指引](PATCH_GUIDE.md) | 图形界面与命令行步骤、常见错误 |
| [贡献者开发文档](CONTRIBUTING.md) | 提 PR 的流程、代码结构、补丁写法、测试与 QEMU 检查、提交与发布流程 |
| [构建说明](docs/build.md) | 输入校验、解码、预设组合与补丁流程 |
| [验证说明](docs/verification.md) | 单元测试、原厂指令执行与机身证据 |
| [UI 验证记录](docs/ui-qemu.md) | 菜单、中文显示、字库与补字、语言页与固件升级页检查 |
| [SD 卡加载说明](docs/card-loader.md) | 常驻 EG、卡文件格式、加载过程、日志代码与实机记录；前期内存探测见 [MMU 探测](docs/card-loader-probe.md) |
| [自定义 DISP 与曝光示波器](docs/custom-disp.md) | 逐页自定义 DISP（水平仪含 Type A、Luma Wave / RGB Parade / RGB Wave / RGB Hist 实时示波器、详细/简洁信息） |
| [扩展菜单框架](docs/menu-framework.md) | 框架与快门声音分离、分类根页、状态页、第 8 个标签；布局方案见 [menu-layout](docs/menu-layout.md) |
| [取景就绪提示](docs/ready-banner.md) | 卡文件加载后的取景提示、图像对齐要求 |
| [NOR 引导区读取](docs/nor-dump.md) | 在 `ptp_xfer` 上加只读窗口读 `0x10000000..0x1001FFFF`，为找 `SAPP` 式恢复通道准备 |
| [引导区与 SAPP 恢复通道](https://github.com/WonderLantern/z30-sapp)（独立仓库 `z30-sapp`） | 实机逆出：触发位 `0x0428201C` bit 9、`A:\SAPP*.BIN`、16 字节尾部（Device 3 / Model 10）、加载与跳转 |
| 各功能专题 | 见“功能一览”中的链接 |
| [获取支持](SUPPORT.md) | 提问前先看什么、去哪里提问 |
| [更新日志](CHANGELOG.md) | 各版本的变更 |
| [安全政策](SECURITY.md)、[行为准则](CODE_OF_CONDUCT.md) | 安全问题怎么私下报告、参与社区的约定 |
| [许可与第三方说明](THIRD_PARTY_NOTICES.md) | 按文件划分的许可证与资源来源 |

专题文档以中文为主；英文 README 与本文内容一致。

## 鸣谢

感谢所有[贡献代码](https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors)、[提交问题与建议](https://github.com/WonderLantern/wonder-lantern-z30/issues?q=is%3Aissue)以及参与实机测试的朋友。

<a href="https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=WonderLantern/wonder-lantern-z30&max=100" alt="代码贡献者头像">
</a>

## 许可

- **项目身份：** 本项目属于 **WonderLantern** 组织，是独立项目，不代表 Nikon 支持或认可。
- **代码许可：** 原创代码和文档采用 [MIT License](LICENSE)，范围说明见 [NOTICE](NOTICE)。[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 列出的文件（菜单框架、照片 LUT 与效果、画幅、对焦、声音等实现）采用 [Wonder Lantern Community License](licenses/Wonder-Lantern.txt)：允许使用、修改和免费分发，禁止收费分发。云创色彩的白盒引擎仅限非商业用途。
- **补字字形：** 由 Noto 字体转换的补字字形按 [SIL OFL 1.1](licenses/OFL-Noto-CJK.txt) 授权。
- **以文件为准：** 各文件以开头的 SPDX 标记为准。
- **不涉及的权利：** 本项目许可证不授予 Nikon 固件、原厂资源或商标的任何权利。

## Star 走势

<a href="https://star-history.com/#WonderLantern/wonder-lantern-z30&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date" alt="Star 走势图" width="600">
  </picture>
</a>
