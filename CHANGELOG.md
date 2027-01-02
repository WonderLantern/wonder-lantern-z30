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

## [builder-v1.1.0] · [v0.10.0] - 2027-01-02

适用于 Nikon Z30 C 1.20。以下分别列出自固件 v0.9.0 和构建器 1.0.0 以来的变化。

### 固件新增 / Added

- **[快速 LUT](docs/lut-tutorial.md#快速-lut)**。在「图像效果」中开启后，照片和 SDR 视频沿用取景预览的调色参数与强度，拍照跳过 64 MiB 完整查表。默认关闭，复杂调色与完整 3D LUT 可能有色差。普通照片 LUT 的预览不再带入视频，HLG 和 N-Log 停用扩展 LUT。
- **[C20 / C30 高速连拍](docs/high-speed-burst.md)**。按住机背连拍键转动主拨轮选档，自动切到静音摄影和纯 JPEG，也可从原厂释放模式、照片 i 菜单或扩展菜单选择。C20 目标约 20 张/秒，每组最多 100 张。C30 目标约 30 张/秒，每组最多 54 张。实际张数和速度受快门、画面内容、缓冲和写卡速度影响。
- **[连拍音效](docs/high-speed-burst.md#连拍音效)**。全部功能卡包和同时选择高速连拍、自定义快门声音的卡包支持分段 PCM。普通 C20 / C30 每次开机默认开启内置合成音 Click，可在「高速连拍 → 连拍音效」中关闭。原固件旁有校验通过的 `Z8-C.wav` 时改用本地 Z8 C 原声。高速预拍摄保持静音。实测采集帧率稳定，C30 长组拍后写卡等待可能增加。
- **[C20 / C30 高速预拍摄（实验性）](docs/high-speed-burst.md#高速预拍摄)**。半按合焦后在内存中持续滚动缓存，直接松手不保存。全按只保存此前 0.3、0.5 或 1 秒内的 JPEG。C20 对应最多 6、10、20 张，C30 对应最多 9、15、30 张。取景显示当前缓存张数和上限。已实测 C20 的 0.3 秒档，其余档位仍需实机验证。
- **预拍摄操作**。标准、C20、C30 可直接切换。修复高速预拍待命时误显示连拍图标的问题。M、S 档普通定时曝光自动限制为 1/60 秒或更快。半按时临时使用电子快门。修复取消后仍停留在拍摄状态和预拍图标消失的问题。原来使用机械快门时，全按后优先进行一次原厂机械单拍，再保存预拍 JPEG。
- **高速预拍摄连续使用**。修复拍完一组就退出的问题。松开快门并成功保存后自动回到原档位。每次半按重新读取图像品质，预拍只存 JPEG，机械单拍按所选 JPEG、RAW 或 RAW＋JPEG 保存。
- **连拍套用快速 LUT**。先选槽位和强度，开启快速 LUT，再选 C20 或 C30。整组沿用选档时的参数。快速 LUT 关闭或参数无效时跳过 LUT。高速连拍不使用完整查表、云创色彩、颗粒、柔焦和皮肤柔化。
- **视频色调与超采样**。新增 SDR（默认）、HLG、N-Log，机内编码仍为 8-bit 4:2:0。重启后使用 HLG 或 N-Log，需从照片档拨到视频档一次。卡加载版新增 [1080p HQ](docs/oversampled-1080p.md) 24p、25p 和 30p，从 4K 读出缩小，减少摩尔纹。
- **[对焦增强](docs/af-enhancement.md)**。构建器只显示一个选项，机身可选关闭、开启或自定义。新配置默认开启 AF-C 增强跟踪和对焦跳变确认。自定义可分别开关这两项，以及默认关闭的实验功能「主体防遮挡」和「跟踪找回」。3D 跟踪优先于 AF-C 增强跟踪。
- **无 CPU 镜头合焦提示**。卡加载版可单独开启，默认关闭。照片 MF 下手动调焦，同一点连续两个测距周期可靠合焦时，原厂对焦框变绿。不驱动镜头，不触发快门。
- **[按模式记忆风格](docs/mode-look-memory.md)**。分别为 P、S、A、M 和 U1–U3 保存照片 LUT 及强度、云创色彩、胶片颗粒和柔焦。默认关闭，跳过 AUTO。
- **半按合焦音与日期水印**。照片模式下半按快门首次合焦时可播放自选声音，持续半按不重复，文件与音量可独立设置。合焦音为实验功能，默认关闭（#149）。日期水印新增 `YYYY-MM-DD`（#28）。
- **原厂菜单入口**。照片拍摄、视频拍摄、设定菜单及视频 i 菜单增加部分扩展功能入口，与扩展菜单共用设置。较长的设置页支持滚动。

### 固件改进 / Changed

- 3D 跟踪在自动区域 AF-C 下自动显示起始框。人眼或人脸识别丢失后可转为物体跟踪，短暂遮挡时保留跟踪位置。主体防遮挡可核对最多 30 个 B 表相位候选点，仍只接受坐标匹配的可靠读数。
- 缩短标准预拍摄全按后的机械快门释放延迟（#151）。高速预拍摄也会为机械单拍预留内存，减少等待预拍照片写卡造成的快门延迟。
- 优化柔焦、胶片颗粒、皮肤柔化及组合处理，皮肤柔化支持更大的人脸。
- 恢复照片 LUT 时复用已扫描的槽位，减少重复读卡（#86）。合并 Type A 水平仪的重复刷新，限制直方图缓存只在当前 DISP 页复用（#89、#130）。
- 改进陀螺仪采样和校准，按传感器时序写入 Gyroflow 数据。导出日志增加构建版本、最近错误和原厂异常记录 `Z30/WL-EXC.LOG`。

### 固件修复 / Fixed

**色彩与配置**

- 修复快门音文件 `1.WAV`、`2.WAV` 被误读为白柔、黑柔的问题。快门声与柔焦现已分开保存。**从 v0.9.0 升级后，原来使用柔焦的用户需重新选择一次**（#164）。
- 修复同档修改效果后直接关机会丢失设置、切档时将风格写回上一档，以及精简构建覆盖未安装效果、Fn 绑定或 i 菜单布局的问题（#166）。替换 `WL.CFG` 前先读回核对，失败时保留原配置，避免保存到错误目录。
- 修正云创色彩转换的黑位、暗部中性和部分色相区间串色（#103、#107）。换槽或调强度时统一使用同一份参数，拒绝损坏的槽位。i 菜单保存失败时恢复之前的 LUT、云创色彩预览和优化校准（#93）。

**拍摄与视频**

- 修复快门声音干扰原厂像素映射的问题（#141）。关机前保存仍在等待写入的实况照片（#111）。
- 修复实况照片切换时的资源冲突、皮肤柔化误用上一张的人脸框、日期水印缓存异常，以及松开快门后对焦跳变确认沿用上次状态的问题（#167）。
- 修正 N-Log / HLG 切回拍照时的 SDR 恢复逻辑，隔离视频色调和照片 LUT（#163）。选择 Open Gate 时自动关闭原厂电子减震，避免开录时额外裁切（#162）。
- 修正电子减震采样间隔异常及 1080p HQ 的 Gyroflow 读出时间，增加异常情况下的画面复制回退处理（#165）。

**菜单、取景与回放**

- 修复自定义画幅 JPEG 在回放网格中缺少缩略图、Fn1 功能列表按下键光标不动（#131），以及照片 i 菜单第 2 页干扰视频 i 菜单的问题（#123）。
- 修复恢复自定义 DISP 后部分界面元素未刷新的问题（#160），以及竖拍直方图遮挡放大、对焦指示或擦除手动对焦标尺的问题（#161）。

### 构建器 1.1.0 / Builder

- 新版界面支持跟随系统或手动选择语言和明暗主题。效果预览有四张内置样图，可切换缩略图、放大查看和拖动调整两栏宽度，改善竖图显示（#104）。
- 照片 LUT 和云创色彩列表标出已写入的槽位，支持拖动排序、确认删除。写卡时显示进度及错误详情，可试听半按合焦音并导出 `SHUTTER/HALF.WAV`。
- 修复固定窗口下部分按钮不可见、样图加载异常和已写入标记被截断的问题。删除槽位与写卡共用同一个锁，避免同时修改存储卡。
- 修复启动或切换代码版本时因 `worker.log` 被占用或无写入权限而加载失败的问题。每个构建进程使用独立的临时日志，无法创建日志时仍可加载代码。

### 升级与验证范围 / Notes

- 已安装兼容的 v2.5 加载器时，备份 `Z30/WL.PATCH` 与 `Z30/WL.CFG` 后更新卡文件即可。「对焦增强」会读取已有分项设置，首次保存后使用合并配置。
- 普通 C20 / C30 选档后临时开启静音摄影、切换到纯 JPEG 并暂停空闲的标准预拍摄或实况照片。两档互切保留最初设置，退出或拍完一组后尝试恢复。连拍期间只保存 JPEG，文件位于 `Z30/B000` 至 `Z30/B999`。原厂回放及只扫描 DCIM 的软件可能看不到这些照片。自动切换与恢复已通过离线回放，仍待实机验证。
- 高速连拍与快速 LUT 组合、合并后的对焦菜单和无 CPU 镜头提示仍待集成版实机验证。1080p HQ 已验证 30p，24p、25p 及重启后保留选档仍待验证。
- #163 在主分支实测中未复现明显偏色，原厂单色直方图在白屏测试中可达 255。自定义 RGB 直方图未覆盖。#180 的 4K30 中断仍在排查。

### 许可 / Licensing

- [社区许可证 2.0](LICENSE) 统一适用于项目有权许可的原创内容，包括此前采用 MIT 的部分。既有授权不变。第三方材料和未获换证授权的贡献沿用原条款。高速连拍所用 Z30BOOST 代码的 MIT 许可见[第三方声明](THIRD_PARTY_NOTICES.md)。
  Community License 2.0 now covers all authorized original project material, including formerly MIT portions.
  Earlier grants, third-party terms and contributions without permission for this change remain intact.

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

[builder-v1.1.0]: https://github.com/WonderLantern/wonder-lantern-z30/releases/tag/builder-v1.1.0
[v0.10.0]: https://github.com/WonderLantern/wonder-lantern-z30/tree/v0.10.0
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
