# 许可证与第三方说明

## 全项目许可

本项目有权许可的全部原创内容统一采用 [Wonder Lantern 社区许可证 2.0](LICENSE)（`LicenseRef-Wonder-Lantern-Community-2.0`）。包括已有及新增的代码、加载器、模块、前后端、SDK、工具、测试、配置、文档、研究资料和原创资源。无单独文件头时也按此规则判断。分发须免费，公开修改版须提供对应源码或可编辑文件，二次发布须显著注明上游及非官方身份，并如实区分贡献。该许可包含免费分发限制。

## RetinaFace 人眼标注与 EyeNet e16 V1 权重

eye.qnn（research/detect/face/runs/eye_e16/eye.qnn）由本项目 e16 网络训练得到。其人眼监督使用 RetinaFace 五点标注。research/detect/face/eyes.py 记录该标注及基于它训练的模型仅限非商业研究。该权重不适用本项目社区许可，不得据此作商业用途或按更宽松许可再分发。说明见同目录 MODEL_NOTICE.md。标注来源为 [libfacedetection.train，固定提交 3e238d4](https://github.com/ShiqiYu/libfacedetection.train/tree/3e238d4/data/widerface/labelv2)。训练图像、标注与私有检查点未随仓库提交。

## 既有授权与例外

[原项目 MIT 文本](licenses/Wonder-Lantern-Z30-MIT.txt)和[旧版社区许可](licenses/Wonder-Lantern.txt)保留供核对原有授权。以往授予的权利不变，未经授权换证的内容仍适用原条款。历史许可不构成对新增内容的任选许可。

混合文件中的不同来源分别适用各自条款。`AND MIT` 表示分发包含 MIT 来源的材料时还须保留适用的 MIT 声明。第三方许可原文、依赖、字体、样图、配置配方和其他外部素材均不因随包分发而换证。未获得第三方授权的材料也不因本项目的许可而获得授权。

## Z30BOOST（C20 / C30 高速连拍）

高速连拍控制器使用 [Z30BOOST](https://github.com/PM-5544/Z30BOOST/tree/904b2e0d514d30496c253a706fa3143e0f8d9a2a/c20) 的 C20 控制器代码及 v89 开发包的桥接代码。Z30BOOST 原创部分遵循 [MIT 许可证](licenses/Z30BOOST.txt)，Copyright (c) 2026 Z30BOOST contributors。分发含此控制器的构建时请一并保留该声明和许可全文。

## 内置 LUT

`src/z30_extensions/builtin_luts.zip` 中的外部 LUT 沿用各自的许可。仓库对原创整合代码的授权不延伸至外部 LUT。

以下 12 个文件与 [shisongsong/lut-studio v1.1.0](https://github.com/shisongsong/lut-studio/releases/tag/v1.1.0) 发布包 `lut-archive-64-luts.zip` 中的同名文件逐字节一致，按[该版本的 MIT 许可证](licenses/LUT-Studio-MIT.txt)分发。

Copyright (c) 2026 shisongsong

- `fuji-pro400h.cube`、`fuji-velvia-50.cube`、`fuji-acros-100.cube`
- `kodak-ektar-100.cube`、`kodachrome-64.cube`、`kodak-trix-400.cube`
- `leica-ccd.cube`、`leica-mono.cube`、`hasselblad-natural.cube`、`hasselblad-portrait.cube`
- `cinema-teal.cube`、`airy-day.cube`

## Wonder-Lantern

[Wonder-Lantern](https://github.com/vic2349/Wonder-Lantern) 是自定义电子快门声音与 64 MiB `.YF4` 照片 3D LUT（Z6 `prepare_looks.py` / `reference.c` 量化与排布约定）的参考项目。本仓库属于 WonderLantern 组织，提供面向 Z30 的独立实现，不包含该参考项目的 Z6 固件、SHCORE 二进制或示例音频。本项目声音实现的版权归本项目贡献者所有。

## Wonder Lantern Z5 胶片颗粒

胶片颗粒（`film-grain`）移植自 [wonder-lantern-z5](https://github.com/WonderLantern/wonder-lantern-z5) 的 FILM 功能（A52）：颗粒场的生成方法和滤波系数、亮度强度曲线、每 4 像素的运算和分块相位都沿用该项目；“NEF 写入”沿用其 A48/A49 的做法（在 NEF XMP 的 crd: 区块收尾前追加 Lightroom 颗粒）和 Lightroom 数值校准。原项目按 [MIT License](licenses/Z5-Extensions-MIT.txt) 授权（Copyright (c) 2026 Z5 Extensions contributors），许可文本随附。Z30 上的挂点、调用方判断、页表检查、缓存维护、菜单和设置文件为本项目实现。

## Wonder Lantern Z5 实况照片

实况照片研究构建（`research/live_photo/live_photo.c`、`src/z30_extensions/features/research/live_photo.py`）的会话顺序、取帧与编码节奏、退出保护和 LVP 文件格式来自 [wonder-lantern-z5](https://github.com/WonderLantern/wonder-lantern-z5) 的 Live Photo（C140），按 [MIT License](licenses/Z5-Extensions-MIT.txt) 授权（Copyright (c) 2026 Z5 Extensions contributors）。Z30 的地址、挂点、文件访问和菜单为本项目实现。

## Z7 II Extensions（波形图架构参考）

自定义 DISP 实时曝光示波器载荷（`modules/waveform/waveform_card.c`，支持 Luma Waveform、RGB Parade、RGB Wave 与 RGB Hist）直接挂钩原厂直方图绘制入口的架构参考了 [JKWTCN/z7ii-extensions](https://github.com/JKWTCN/z7ii-extensions) 的 `rotation.c`，Z30 端代码与多模式示波器渲染为本项目独立实现。

另：`src/z30_extensions/host/np3.py` 在解析 0300/0310 `.NP3` 容器 TLV 标签与核对显影管线阶段顺序时，参考了开源社区文档 [ssssota/np3](https://github.com/ssssota/np3) 与 [YCX81/lut-to-np3](https://github.com/YCX81/lut-to-np3)（代码为本项目独立实现）。

## Z7 II Extensions（主体防遮挡）

主体防遮挡（`subject-shield`，`modules/subject_shield/subject_shield.c`）的做法和相位格筛选规则改写自 [JKWTCN/z7ii-extensions](https://github.com/JKWTCN/z7ii-extensions) 的 `extensions/sdk/core/subject_af_meter.h`，原项目按 [MIT License](licenses/Z7II-Extensions-MIT.txt) 授权（Copyright (c) 2026 JKWTCN）。

## Z7 II Extensions（跟踪找回）

跟踪找回（`track-recover`，`modules/track_recover/track_recover.c`）“记住最后可靠位置”的思路来自 [JKWTCN/z7ii-extensions](https://github.com/JKWTCN/z7ii-extensions) 的 `extensions/plugins/tracking_reacquire`，原项目按 [MIT License](licenses/Z7II-Extensions-MIT.txt) 授权（Copyright (c) 2026 JKWTCN）；实现方法不同，见 docs/track-recover.md。

## Z7 II Extensions（导出异常记录）

“导出日志”时一并导出原厂固件保存的异常记录（`src/z30_extensions/features/menu/diag.py`），做法来自 [JKWTCN/z7ii-extensions](https://github.com/JKWTCN/z7ii-extensions) 的 `extensions/plugins/diagnostics`，原项目按 [MIT License](licenses/Z7II-Extensions-MIT.txt) 授权（Copyright (c) 2026 JKWTCN）；Z30 上的地址和读取方式另行分析得到，见 docs/diagnostic-log.md。

## z30-direct-isp-tool（云创色彩）

云创色彩（`.NP3` → 1 KiB Direct-ISP `.YF4`）的转换引擎（`src/z30_extensions/host/cloud_np3/`）及其校准资料来自 [Miku-Z/z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool)。原项目按 [MIT License](licenses/Z30-Direct-ISP-Tool-MIT.txt) 授权（Copyright (c) 2026 Mikuder），许可文本随附。

### White-box Flexible Color 引擎（MIT-NC）

云创色彩（Cloud Color）的离线 Flexible Color 白盒引擎，包括 `src/z30_extensions/host/cloud_np3/whitebox_fc.py`、`src/z30_extensions/host/cloud_np3/nonfc_ops.py` 与 `src/z30_extensions/host/cloud_np3/whitebox_compiler.py`，以及随附的参数资产 `kaiji_fc_assets.npz`（来源 commit `dde61cd`，SHA-256 `758a241fcf89912cdd9aaaea74f62c95434be14d68d36007098c5dff13f3a36a`，863,279 字节），来自 [Miku-Z/z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool) 的 `whitebox/` 目录，采用 [MIT Non-Commercial License (MIT-NC)](licenses/Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt) 授权（Copyright (c) 2026 Miku-Z），许可文本随附。

该白盒引擎及其参数资产**仅限非商业用途**，不适用本项目的社区许可；禁止销售、捆绑进付费产品/服务或提供商业预设转换服务。上文的 MIT 说明仅针对原工具中采用 MIT 的部分。

> **上游仓库许可变更说明（2026-12-30）**：原仓库 [Miku-Z/z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool) 自 commit `3643d75` 起已将后续版本统一切换为 **Z30 Direct-ISP Community License 2.0**（对齐 WLCL 2.0 条款：免费分发、公开修改版须同步开源、显著署名并区分贡献），归档仓 [Miku-Z/z30-direct-isp-exp](https://github.com/Miku-Z/z30-direct-isp-exp)（commit `0580001`）采用同款条款，独立白盒仓 [Miku-Z/z30-flexible-color-whitebox](https://github.com/Miku-Z/z30-flexible-color-whitebox) 采用 **GPL-3.0**。本仓库此前已引入的历史快照（MIT / MIT-NC）继续沿用原有授权；如需从上游同步 `3643d75` 之后的新版本内容，请按其最新许可证处理。

## 内置云创色彩配方

`src/z30_extensions/host/cloud_np3/presets/` 中的 16 个 `.NP3` 是 [Nikon Imaging Cloud](https://imagingcloud.nikon.com.cn/) 上发布的配方，取自 [Timor88/NikonNP3](https://github.com/Timor88/NikonNP3)（commit `fc795fd`），除文件名外未作修改。来源仓库没有许可证声明，本项目也没有取得单独授权；权利归 Nikon 及下列创作者所有，不适用本项目的许可证。权利人如有异议，请提交 issue，我们会移除。

| 文件 | 配方 | 创作者 |
| --- | --- | --- |
| `filmic.np3` | Filmic | Fabio Oliveira |
| `vitality-film.np3` | Vitality Film | Peng Mango |
| `japanesque-film.np3` | Japanesque Film | Taishi Arashida |
| `negative-cyan.np3` | Negative Film Cyan 01a | Nikon |
| `vibrant-2383.np3` | Vibrant 2383 | Francois Lamoureux |
| `vintage-portrait.np3` | Vintage Portrait | Kazu Fujisawa |
| `vintage-flash.np3` | Vintage Flash | Kazu Fujisawa |
| `teal-orange.np3` | Color Mode Teal&Orange 01b | Nikon |
| `movie-green-orange.np3` | Movie Green Orange | Noise Woo |
| `cinematic-night-red.np3` | Cinematic Night-Red | Kazu Fujisawa |
| `hidamari.np3` | Hidamari Color | Haruka Koharu |
| `air-green.np3` | Air Green | Takumi Gunji |
| `pale-tale.np3` | Pale Tale | Yuri |
| `cafe-cat.np3` | Café Cat | yomowasa |
| `golden-brown.np3` | Golden Brown | Siinapse |
| `faded-blue.np3` | Faded Blue Film | Kimura Hinami |

## 效果预览示例照片

构建器的效果预览附带四张照片（清单见 `src/wl_builder/samples/manifest.json`，数字命名即展示顺序，第一张为默认照片）。程序运行时会套用所选 LUT 显示：

- `src/wl_builder/samples/1.jpg`、`2.jpg`：本项目贡献者 LuMingYou 拍摄（已压缩缩放，非第三方素材）
- `src/wl_builder/samples/3.jpg`：© [danielbuechele](https://www.flickr.com/photos/danielbuechele/6061409035/)，按 [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) 授权，未作修改
- `src/wl_builder/samples/4.jpg`：© [vultilion](https://www.flickr.com/photos/vultilion/6056698931/)，按 [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) 授权，未作修改

## Nikon 固件

原厂固件和原厂资源由使用者自行提供。菜单模板在构建时从匹配输入读取，仓库不附完整固件或模板镜像。代码中的原字节窗口用于校验补丁目标，零填充位置用于匹配输入的解码。本项目许可证不授予 Nikon 固件、资源或商标的权利。

## Noto CJK 字形

中文界面（包含原厂简繁菜单用字、全部可打印 ASCII、扩展菜单文案，以及 SD 卡常驻固件中的 GB2312 全集一/二级字和 Big5 常用字，去重合并后共 8,980 个字形）已统一由 Noto Sans CJK SC Regular 与 Noto Sans Mono CJK SC Regular（版本 2.004，© 2014-2021 Adobe，Reserved Font Name “Source”）的轮廓转换而来：缩放与平移到原厂字体坐标、三次曲线转二次曲线、套用原厂度量。转换结果为 `src/z30_extensions/platform/z30_120_extra_glyphs.json`，由 `tools/build_cjk_glyphs.py` 生成；构建时从零生成一份简繁合一的 `hif` 字库（仅从原厂字体 2 保留空格与 6 个相机 UI 图标）替换原厂中文字体 0–3，原厂中文字体区域回收复用。

这些字形属于 Noto 字体的修改版本，按 [SIL Open Font License 1.1](licenses/OFL-Noto-CJK.txt) 授权，不适用本项目的社区许可；不得以 “Source” 为名，也不得单独出售。仓库不附 Noto 字体文件本身，生成数据时需自行下载到 `build/fonts/noto-cjk/`。

## 依赖

可选的 AirDrop LAN 和 AWDL 实验构建使用 [BearSSL 0.6](https://www.bearssl.org/bearssl-0.6.tar.gz)（Copyright (c) 2016 Thomas Pornin，[MIT 许可全文](licenses/BearSSL-MIT.txt)）。源码包由使用者提供，`tools/build_airdrop.py` 校验后编译。`tools/build_tcp_test.py` 将原包的许可声明写入实验目录的 `BearSSL-LICENSE.txt`。默认 Quick Share 构建不链接 BearSSL。

Keystone 和 Unicorn 通过 Python 依赖安装，各自保留其许可证。本仓库不分发这些依赖的二进制，也不包含第三方固件工具的 XOR 表或密钥工具实现。

图形界面打包程序（`tools/build_gui_exe.py`）有 Windows、Linux 和 macOS 三个版本，都内置 Keystone 汇编器（GPLv2，`keystone-engine` 0.9.2，源码见 <https://github.com/keystone-engine/keystone>）、NumPy（BSD-3-Clause）、pywebview（BSD）、Python 和 PyInstaller 引导程序，不包含 Unicorn。各版本的界面后端不同：

- **Windows：** 内置 pythonnet（MIT）；界面由系统的 Microsoft Edge WebView2 运行时显示，该运行时不随程序分发。
- **macOS：** 内置 PyObjC（[MIT](licenses/PyObjC-MIT.txt)）；界面由系统的 WebKit 显示。
- **Linux：** 内置 PySide6、Shiboken6 和 Qt 6（含 Qt WebEngine），按 [LGPL-3.0](licenses/LGPL-3.0.txt)（以及它引用的 [GPL-3.0](licenses/GPL-3.0.txt)）使用，未经修改，以独立的共享库形式随程序分发，可以替换。源码见 <https://code.qt.io/> 和 <https://download.qt.io/official_releases/QtForPython/>；QtPy（MIT）。

窗口页面 `src/wl_builder/page.html` 由 `frontend/` 构建，内置以下 npm 包（版本以 `frontend/package-lock.json` 为准），许可证全文见 [Frontend-Third-Party.txt](licenses/Frontend-Third-Party.txt)：

| 包 | 许可证 | 版权 |
| --- | --- | --- |
| [react、react-dom、scheduler](https://github.com/react/react) | MIT | Meta Platforms, Inc. and affiliates |
| [radix-ui](https://github.com/radix-ui/primitives)（Dialog 及其依赖的 `@radix-ui/*`） | MIT | WorkOS |
| [lucide-react](https://github.com/lucide-icons/lucide) | ISC；部分图标来自 Feather，MIT | Lucide Icons and Contributors；Cole Bemis |
| react-remove-scroll、react-remove-scroll-bar、react-style-singleton、use-callback-ref、use-sidecar、get-nonce | MIT | Anton Korzunov |
| detect-node-es | MIT | Ilya Kantor |
| tslib | 0BSD | Microsoft Corporation |

发布包的 `licenses` 文件夹附有这些许可证文本。
