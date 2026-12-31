<p align="center">
  <img src="docs/assets/header.svg" alt="Wonder Lantern Z30" width="100%">
</p>

<p align="center">
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/releases"><img src="https://img.shields.io/github/v/release/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=builder-v*&label=release" alt="Latest builder release"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/tags"><img src="https://img.shields.io/github/v/tag/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=v*&sort=semver&label=firmware" alt="Latest firmware version"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/WonderLantern/wonder-lantern-z30/ci.yml?style=for-the-badge&labelColor=0b3f46&branch=main&label=CI" alt="CI"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/stargazers"><img src="https://img.shields.io/github/stars/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=177a7c" alt="Stars"></a>
  <a href="NOTICE"><img src="https://img.shields.io/badge/license-WLCL%202.0-177a7c?style=for-the-badge&labelColor=0b3f46" alt="License: WLCL 2.0, see NOTICE for exceptions"></a>
</p>

# Wonder Lantern Z30

**简体中文** · [English](README.en.md)

**Nikon Z30（固件 C 1.20）** 的非官方固件扩展，给相机加上照片 LUT、实时示波器、3D 跟踪、预拍摄等 31 项功能。只适用于 Z30，与 Nikon 无关。

加载器固件**只需刷一次**。之后所有功能都在存储卡的 `Z30/WL.PATCH` 里，换功能就是换这个文件；拔掉卡，相机就恢复原厂行为。

> [!WARNING]
> 修改固件有风险。刷入前请保留未修改的 `Z_30_0120.bin`，并确认自己知道怎样从 **设定菜单 → 固件版本** 升级：只要能进入这个页面，就能刷回原厂固件。

## 功能

| 类别 | 功能 |
| --- | --- |
| 色彩与效果 | [照片 LUT](docs/lut-tutorial.md)（16 个槽位，取景实时预览）、[云创色彩](docs/cloud-color.md)（`.NP3` 配方）、[胶片颗粒](docs/film-grain.md)、柔焦、磨皮、[日期水印](docs/date-stamp.md) |
| 照片 | [预拍摄](docs/jpeg-precapture-queue.md)、[实况照片](docs/live-photo.md)、[六种画幅](docs/aspect-profiles.md)、M 档最长 900 秒曝光、[NEF 压缩选择](docs/nef-compression.md) |
| 视频 | [Open Gate 3:2](docs/open-gate-32-readout.md)、[1080p 超采样](docs/oversampled-1080p.md)、[更高码率与更长慢动作](docs/bitrate-slowmo-uncap.md)、[陀螺仪防抖](docs/gyro-evr.md)、[Gyroflow 元数据](docs/imu-embedding.md)、[方向元数据](docs/video-rotation.md) |
| 对焦 | [3D 跟踪](docs/3d-tracking.md)、[AF-C 增强](docs/af-tracker.md)、[对焦范围锁与距离标尺](docs/lens-focus-lock.md)、[对焦框颜色](docs/af-frame-colour.md)、[对焦跳变确认](docs/af-jump-confirm.md) |
| 取景与操作 | [自定义 DISP 与示波器](docs/custom-disp.md)、[照片斑马纹](docs/photo-zebra.md)、[竖拍界面](docs/portrait-ui.md)、[星光视图](docs/starlight.md)、星空红光模式、[焦距显示](docs/focal-length.md)、[双击 ISO](docs/iso-double-click.md)、两页 `i` 菜单 |
| 声音与连接 | [自定义快门声音](docs/shutter-sound-tutorial.md)、半按合焦音（实验性，默认关闭）、5 GHz Wi-Fi、更快的 MTP |

每项功能的说明、限制、菜单位置和实机验证情况见 **[功能与使用说明](docs/features.md)**。

### [云创色彩与照片 LUT 五图预览](docs/color-five-ui.md)

- **选风格**。在 f1「自定义 i 菜单」添加云创色彩或照片 LUT。拍照时选中该格按 OK，每页最多并排显示五张花朵示例图。左右切换，OK 保存，按 i 取消。直接转拨轮仍使用原来的条带。
- **调强度**。照片 LUT 开启时，副拨轮或上下键切换 100%、75%、50%、25%。标题显示当前强度，示例图保持不变。
- **换配方**。图形构建器选择照片 LUT 或 `full` 写入卡补丁时自动启用五图并为兼容的已有配方补图。之后导入配方会同步写入同名 PNG，装卡重启即可，无需重建 `WL.PATCH`。单选照片 LUT 不开启第二页。命令行需显式添加 `--preset color-five-ui`。

## 快速开始

### 准备原厂固件

仓库不提供原厂固件，请自行准备。打包工具只接受这个文件：`Z_30_0120.bin`，34,496,798 字节，SHA-256 `1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a`。

### 图形界面（Windows / macOS，推荐）

1. 从 [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) 下载程序，**完整解压**，把 `Z_30_0120.bin` 放进解压后的文件夹，再打开程序。
2. **刷入加载器（只需一次）。** 选择存储卡，点“开始：生成加载器”，然后在相机的 **设定菜单 → 固件版本** 里刷入。先不放功能文件，确认相机和原厂一样、固件版本页能正常打开。
3. **写入功能。** 把卡插回电脑，勾选功能，点“写入功能”，再插回相机开机。

以后换功能或更新版本只做第 3 步；需要更新加载器时，程序会提示。

截图、系统安全提示和常见问题见 **[图形界面打包教程](docs/gui-tutorial.md)**。程序没有代码签名，可以先核对 Release 页面的 SHA-256。Linux 暂时没有打包版，请[从源码构建](docs/source-build-tutorial.md)或用[命令行](docs/command-line.md)。

> [!NOTE]
> - 存储卡用 exFAT 或 FAT32 都可以；v2.2 及更早的加载器只支持 exFAT。
> - 程序（`builder-vX.Y.Z`）和固件功能（`vX.Y.Z`）各有版本号。程序会自动取最新的固件功能，只有它自己更新时才需要重新下载。v0.8.x 及更早的程序请重新下载一次。

## 文档

| 想做什么 | 看哪里 |
| --- | --- |
| 安装和换功能 | [图形界面打包教程](docs/gui-tutorial.md) · [命令行打包](docs/command-line.md) · [从源码构建](docs/source-build-tutorial.md) · [离线构建指引](PATCH_GUIDE.md) |
| 使用功能 | [功能与使用说明](docs/features.md) · [照片 LUT](docs/lut-tutorial.md) · [云创色彩](docs/cloud-color.md) · [快门声音](docs/shutter-sound-tutorial.md) |
| 解决问题 | [获取支持](SUPPORT.md) · [诊断日志](docs/diagnostic-log.md) · [加载日志代码](docs/card-loader.md) |
| 开发调试 | [Z30 USB 直连调试与 Agent 指南（菜单遥控、截图、拍摄与成片读取）](docs/usb-remote-debug.md) |
| 参与开发 | [贡献指南](CONTRIBUTING.md) · [行为准则](CODE_OF_CONDUCT.md) · [安全政策](SECURITY.md) · [更新日志](CHANGELOG.md) |
| 了解原理 | [SD 卡加载](docs/card-loader.md) · [构建流程](docs/build.md) · [验证说明](docs/verification.md) · [菜单框架](docs/menu-framework.md) · [z30-sapp](https://github.com/WonderLantern/z30-sapp)（引导区与恢复通道） |

其他专题文档都在 [docs](docs/) 里，以中文为主。

## 鸣谢

感谢所有[贡献代码](https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors)、[提交问题与建议](https://github.com/WonderLantern/wonder-lantern-z30/issues?q=is%3Aissue)以及参与实机测试的朋友。

<a href="https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=wonderlantern/wonder-lantern-z30&max=100" alt="代码贡献者头像">
</a>

## 许可

[Wonder Lantern 社区许可证 2.0](LICENSE) 统一适用于本项目有权许可的所有原创内容，包括代码、工具、测试、文档和原创资源。**分发须免费并保留声明。** 公开分发修改版须提供对应源码或可编辑文件。二次发布时请在介绍、下载页和宣传内容中显著标明来源、上游链接及非官方身份，区分沿用、改进和新增的部分。

> **二改署名示例**　本版本基于 [Wonder Lantern Z30](https://github.com/WonderLantern/wonder-lantern-z30) 二次开发，并非 Wonder Lantern 官方发布。

此前授予的权利不变。第三方材料及未获换证授权的内容沿用原条款。云创色彩白盒引擎仍仅限非商业用途。详见 [NOTICE](NOTICE) 和[第三方说明](THIRD_PARTY_NOTICES.md)。

## Star 走势

<a href="https://star-history.com/#WonderLantern/wonder-lantern-z30&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date" alt="Star 走势图" width="600">
  </picture>
</a>
