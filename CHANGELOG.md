# 更新日志 / Changelog

本项目的重要变更记录在此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。
固件版本为 `vX.Y.Z`，构建器自 1.0.0 起有独立版本号（`builder-vX.Y.Z`）。
完整说明见对应的 GitHub Release 页面；v0.9.0 起固件只打标签，说明写在标签信息里，
下载与校验和在构建器的 Release 页面。

All notable changes are recorded here, following
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Firmware versions
are `vX.Y.Z`; the builder has its own version line (`builder-vX.Y.Z`) since
1.0.0. Full notes are on each GitHub Release page. Since v0.9.0 the firmware is
only tagged, with its notes in the tag message; downloads and checksums are on
the builder releases.

## [未发布 / Unreleased]

以下为 v0.9.0 之后 main 分支上的固件变更。

### 新增 / Added

- Gyroflow 数据轨道附带镜头防抖的原始状态和位移（`docs/lens-vr-state.md`）。Gyroflow 会跳过这部分；
  状态码含义和位移单位还没有标定，相机录像未验证。新增只读工具 `tools/lens_vr_probe.py`。
- 快门声音新增半按合焦音（实验性，默认关闭）。照片模式下半按快门首次合焦时响一次，
  持续半按期间不重复。写入器可试听并导出 `SHUTTER/HALF.WAV`，机内可独立选文件和音量。
- 1080p 超采样（`oversampled-1080p`）：“画面尺寸/帧频”列表末尾增加 1080p HQ
  24p / 25p / 30p，由 4K 读出平均得到，摩尔纹更少；仅卡加载版提供。30p 已实机
  确认，24p / 25p 与关机后保持所选项未验证。
- 对焦跳变确认（`af-jump-confirm`，默认关闭）：AF-C 下测距突然跳远时，下一次
  结果一致才移动镜头。
- “导出日志”同时导出原厂固件保存的异常记录 `Z30/WL-EXC.LOG`；`WL-DIAG.LOG`
  增加构建版本和最近一次错误。
- 主体防遮挡（`subject-shield`）和跟踪找回（`track-recover`）：实验功能，默认
  关闭，不在 `full` 中，未实机验证。

### 变更 / Changed

- [社区许可证 2.0](LICENSE) 统一适用于项目有权许可的原创内容，包括此前采用 MIT 的部分。
  既有授权不变。第三方材料和未获换证授权的贡献沿用原条款。
  Community License 2.0 now covers all authorized original project material, including formerly MIT portions.
  Earlier grants, third-party terms and contributions without permission for this change remain intact.
- 3D 跟踪：自动区域 AF-C 下起始框自动出现；眼睛或人脸识别丢失后改用物体跟踪；
  跟丢的物体在原位置重新开始；主体被挡住时框不跳走。
- 设置页改用同一套页面框架，较长的页面可以滚动；设置文件格式不变。
- 柔焦、胶片颗粒和皮肤柔化运算更快，成片不变；皮肤柔化支持更大的人脸。

### 修复 / Fixed

- 云创色彩：修正 `.NP3` 转换的黑位与暗部中性（#107）。

## [builder-v1.0.0] - 2026-12-22

构建器独立版本号的第一版，同时发布固件 v0.9.0。完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/builder-v1.0.0)。

### 新增 / Added

- 构建器：下载源自动测速（8 个镜像 + GitHub 直连，失败自动切换）；LUT 与
  `.NP3` 效果预览（示例照片或自己的照片，左右拖动对比）；云创色彩页签
  （`.NP3` 配方转相机预设，内置 16 个尼康云创配方）；只列出已插入的存储卡。
- 固件 v0.9.0：预拍摄、实况照片、Open Gate 3:2 录像（3072×2048，
  24p/25p/30p）、星光视图、云创色彩 16 槽位、星空红光模式。

### 变更 / Changed

- 固件 v0.9.0 只读取新的照片 LUT 格式（DLTP v5），旧 `.YF4` 需用构建器
  重新生成（有转换工具）；加载器仍为 v2.5，v0.8.0 以后升级不用重新刷机。
- 照片 LUT 更快，取景预览与成片色差（ΔE00）进一步缩小；照片斑马纹有
  自己的样式与阈值；自定义 DISP 波形/直方图支持视频取景与录像。

### 修复 / Fixed

- 一次写入多个 LUT 时从选中槽位或第一个空槽位开始，不再总从 01 覆盖
  （#81、#90）；macOS 根证书（#84）与存储卡访问权限（#85）。

## [v0.8.3] - 2026-12-13

无单独 Release 页面，说明见
[tag](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.3)。
与 v0.8.0–v0.8.2 共用加载器 v2.5，无需重新刷机。

### 修复 / Fixed

- 自定义 DISP 菜单文字串槽修复；照片 LUT 实时预览偏绿回退到 v0.8.1
  实机验证方案并兼容新旧两种 `.YF4` 头；开机后 LUT 预览自动恢复。

## [v0.8.2] - 2026-12-13

完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.2)。

### 新增 / Added

- 自定义 DISP 专业示波器：亮度波形、RGB 分量图、RGB 叠加波形与直方图。
- 照片 LUT 预览升级为 `MP01 + HS01 + RG01` 拟合；Fn + 拨盘双行 LUT 与
  强度切换条；柔焦、照片 LUT、胶片颗粒双核融合流水线。
- 胶片风格日期水印字体与光晕；通用选项子页面选择器；菜单记忆扩展标签页。

### 修复 / Fixed

- 加载器稳定性加固（消除剩余 return-into-patch hook 窗口）；FAT32 卡自动
  同步 `Z30/WL.PAT`（#78）；构建器秒开与后台更新检测；macOS 只读目录
  回退路径（#73）。

## [v0.8.1] - 2026-12-09

热修复版，无单独 Release 页面，说明见
[tag](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.1)。
与 v0.8.0 共用加载器 v2.5。

### 修复 / Fixed

- i 菜单日期水印格子打开借用原厂子页面可能死机，改为自有双行拨盘条；
  扩展项标题可能空白；照片 LUT YUV 内核提速。

## [v0.8.0] - 2026-12-09

需要重新刷写加载器（v2.5）。完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.0)。

### 新增 / Added

- 四步引导新构建器，自动下载最新代码构建；自定义 DISP（每页水平仪/
  直方图/信息量）；画幅原生取景黑边；快门声音音量 25%–200%；照片 LUT
  强度独立成行与可滚动槽位列表；柔焦与美颜磨皮；10 种界面语言。

### 修复 / Fixed

- 开机、待机唤醒和 i 菜单切换 LUT 卡死；竖拍低电量与放大显示；
  实时取景 LUT 预览颜色问题；加载器支持 FAT32 8.3 短文件名。

## [v0.7.0] - 2026-12-05

完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.7.0)。

### 新增 / Added

- 照片 3D LUT 并入 `full`：16 个卡槽，JPEG 编码前精确套用 64 MiB 表，
  MIPU 硬件拟合实现 60fps 实时取景预览。
- i 菜单第 2 页（24 格）与 Fn 斑马纹开关；AF-C 增强跟踪与对焦范围锁；
  陀螺仪防抖与 Gyroflow 元数据统一后端。
- 引导式构建器界面、内置 LUT 转换器与 34 款精选预设；加载器升级 v2.2，
  设置收敛至 `Z30/WL.CFG`。

### 修复 / Fixed

- 自定义快门声 DMA 缓存一致性与短读；胶片颗粒 RAW+JPEG 预览重复叠加。

## [v0.6.0] - 2026-11-27

下载与校验和见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.6.0)。

## [v0.5.0] - 2026-11-25

下载与校验和见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.5.0)。

## [v0.4.0] - 2026-11-13

完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.4.0)。

### 新增 / Added

- 竖拍显示（`portrait-ui`，包含在 `full` 中）：竖拿时取景信息改为竖版
  布局，转动后自动补全。

### 修复 / Fixed

- 构建检查：汇编器拒绝跳不到目标的 `cbz`/`cbnz`，此前会静默生成错误跳转。

## [v0.3.0] - 2026-11-03

完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.3.0)。

### 修复 / Fixed

- 中文菜单补字：为原厂中文字体补上标签缺字与全部可打印 ASCII，恢复
  自然用词，中文模式下英文字母不再显示方框。

## [v0.2.0] - 2026-11-03

完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.2.0)。

### 新增 / Added

- 日期水印纳入 `full`（五种格式、四种颜色、柔光晕、竖拍转向）；
  菜单直达行；4K 高码率档（30p/25p/24p 最高 200/168 Mbps）。

### 移除 / Removed

- SD 模块宿主（`module-host`）从功能列表与 `full` 中移除。

## [v0.1.0] - 2026-10-31

首个公开版本：面向 Nikon Z30 C 1.20 的图形界面构建程序，Windows 上
无需安装 Python。完整说明见
[Release 页面](https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.1.0)。

[builder-v1.0.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/builder-v1.0.0
[v0.8.3]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.3
[v0.8.2]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.2
[v0.8.1]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.1
[v0.8.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.8.0
[v0.7.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.7.0
[v0.6.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.6.0
[v0.5.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.5.0
[v0.4.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.4.0
[v0.3.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.3.0
[v0.2.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.2.0
[v0.1.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/v0.1.0
