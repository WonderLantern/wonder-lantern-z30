# 发版说明草稿（v0.8.3 → main `46e8174`）

> 草稿，逐条对照 `46e8174` 的代码、提交说明和 `docs/` 核对过。不含本地未提交的改动（水平仪刷新率等）。
> 版本号待定；因为 LUT 文件格式不兼容，建议用 v0.9.0 而不是 v0.8.4。

### ⚠️ 升级前必读：照片 LUT 文件需要转换

相机端照片 LUT 现在只读取一种完整表格式 **DLTP v5**（16.5 MiB 文件，载入后展开为 64 MiB 无损表）。v0.8.3 及更早打包器写出的 `.YF4` 不能再直接使用，打包器的槽位列表会把它们标为无效：

| 卡上已有文件 | 怎么处理 |
| --- | --- |
| DLTP v5，或云创色彩 / Direct-ISP 的 1 KiB 预设 | 直接沿用 |
| 64 MiB 原始表（v1）或 DLTC（v4） | `python tools/make_yf4.py old/LUT01.YF4 output/Z30/LUT/LUT01.YF4` 转换，保留名称和取景预览参数 |
| NU20、DLT8 等其他旧表 | 用打包器从内置预设或原始 `.cube` 重新生成 |

想用上新的取景预览拟合（见下文），需要从原始预设或 `.cube` 重新生成，转换旧文件不会更新预览参数。换文件前请备份原来的 `WL.PATCH` 和 `Z30/LUT` 目录，方便一起回退。

加载器仍是 v2.5，与 v0.8.0–v0.8.3 相同，无需重新刷机，更新卡上的 `Z30/WL.PATCH` 即可（FAT32 卡会自动同步 `Z30/WL.PAT`）。

### 中文更新日志

- **云创色彩（新功能，#88 / #92）**：
  - 机身：扩展菜单「图像效果 → 云创色彩」，以及可分配到自定义 `i` 菜单的原生横向拨盘条，用来切换 `Z30/NP3/B01..B16.YF4` 共 16 个 1 KiB Direct-ISP 预设。与照片 LUT 的目录、配置文件（`WL-NP3.CFG`）、槽位各自独立；开机恢复上次选中的槽位；开启时自动把原厂优化校准保持在「标准」，避免叠加偏色。
  - 打包器：新增「云创色彩」页签，把 Nikon `.NP3` 配方直接转换成 1 KiB `.YF4` 并写进槽位。使用内置的白盒引擎，不需要 NX Studio；5 个预设离线对比 NX Studio 渲染，平均 ΔE2000 为 1.4–2.2。只支持 `0310`（Flexible Color）配方，`0300` 和改过旧版色相滑块的配方会提示不支持。照片 LUT 的 `.NP3` 导入用同一引擎。引擎为 MIT-NC 许可，仅限非商业用途。
  - 机身端已在 Z30 实机验证取景和拍照（用旧引擎转换的预设）；白盒引擎转换的预设待实机确认。转换方案来自 [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool)（MIT）。
- **星空红光模式（新功能）**：扩展菜单「对焦与显示 → 星空红光模式」。
  - 模式 1：整块屏幕（取景、菜单、回放）变为纯红，有红光 / 暗红 / 极暗三档。
  - 模式 2：只让菜单、取景 HUD 和回放信息变红，有红 / 暗两档，使用硬件 GR0 Y2R 矩阵。
  - 只改屏幕输出，不影响照片、视频和 HDMI。已包含在 `full` 预设中；关闭红光模式时卡初始化也会正常报告成功。
- **照片 LUT（#82）**：
  - 相机端只保留 DLTP v5 一种完整表格式，并取消 16/4 MiB 精简表和相机内的 LUT 模式菜单。图像池分不出 64 MiB 连续空间时（例如 RAW+JPEG），该张照片跳过 LUT。
  - 处理速度：一个场景、全尺寸 JPEG（5568×3712）、普通 Pro400H、100% 强度的实机单张测试中，表已驻留时主图处理 263–268 ms，全按快门到保存返回平均 907.7 ms（关闭 LUT 为 600.5 ms）；首张冷加载 DLTP 约 340 ms。样本较小，尚未覆盖高 ISO、细纹理和连拍。详见 `docs/photo-lut-82.md`。
  - 打包器新增实验性「高精度制表」选项：只影响成片，取景预览不变。34 款内置预设平均 ΔE00 由 0.333 降到 0.173，文件中有效数据由 11.30 MiB 增至 14.70 MiB。
  - 拍照钩子现在拒绝任何 Y/UV 平面重叠的图像描述，防止同一块数据被处理两次。
- **照片 LUT 取景预览**：
  - 64 MiB 表重新使用 `MP01 + HS01 + RG01`（65 点 RGB 曲线）预览，使用 v5 EXPEED 6 模型。512 B 旧文件头仍走 v0.8.1 的预览。
  - 拟合改为保留各阶段中误差最小的一组，并在 17³ 色点上拟合。
  - 新增 YS01：按 75 / 50 / 25% 强度分别拟合色度。
  - 34 款内置预设的取景与成片平均 ΔE00（留出样本）：100% 1.72，75% 1.43，50% 1.14，25% 0.68。
  - 修复切换槽位时一次取景调用可能混用两个 LUT 的参数、以及新曲线偶尔不生效的问题（#93）。
  - 以上改进需要新 `WL.PATCH` 并重新生成 `.YF4`；旧文件照常可用，只是没有这些改进。
- **NP3 与 `.cube` 导入（#94）**：修复黑白带色调配方丢失色调、饱和度 −100 仍残留颜色、`0310` 配方中旧版对比度 / 亮度 / 饱和度 / 色相滑块被忽略的问题；`.cube` 中出现 NaN / inf、重复或错误的 `DOMAIN_MIN` / `DOMAIN_MAX`、1D LUT 时直接报错，不再生成损坏的表。
- **打包器**：
  - 打包好的程序找不到根证书时改用系统 CA 证书（#84）。
  - 一次写入多个 LUT 时从选中槽位或第一个空槽位开始，不再覆盖已有槽位（#81 / #90）。
  - macOS 上写卡前申请读卡权限，卷名末尾带空格也能正确识别（#85，由作者在 macOS 上验证）。

### English Changelog

**Before upgrading: Photo LUT files need converting.** The camera now loads a single full-table format, **DLTP v5** (16.5 MiB file, expanded to a 64 MiB lossless table). `.YF4` files written by v0.8.3 or older builders no longer load and show as invalid in the builder. DLTP v5 files and 1 KiB Cloud Color / Direct-ISP presets work as they are. Convert 64 MiB (v1) or DLTC (v4) tables with `python tools/make_yf4.py old/LUT01.YF4 output/Z30/LUT/LUT01.YF4` (title and preview kept); rebuild NU20, DLT8 and other old tables from the built-in presets or the original `.cube`. Back up `WL.PATCH` and `Z30/LUT` before swapping. Same loader as v0.8.0–v0.8.3 (v2.5): no re-flash, just update `Z30/WL.PATCH`.

- **Cloud Color (new, #88 / #92)**:
  - Camera: an extension menu page (Image effects → Cloud Color) and a native `i`-menu dial strip switch between 16 1 KiB Direct-ISP presets in `Z30/NP3/B01..B16.YF4`. Its folder, config (`WL-NP3.CFG`) and slots are separate from Photo LUT; the last slot is restored at boot, and the stock Picture Control is held at Standard while it is on.
  - Builder: a new Cloud Color tab converts Nikon `.NP3` recipes into 1 KiB `.YF4` slots with a built-in white-box engine; NX Studio is not needed. Mean ΔE2000 against NX Studio renders is 1.4–2.2 over 5 presets (offline). Only `0310` (Flexible Color) recipes are supported; `0300` recipes and ones with the legacy Hue slider changed are refused. Photo LUT's `.NP3` import uses the same engine. The engine is MIT-NC: non-commercial use only.
  - The camera side is verified on a Z30 with presets from the previous engine; white-box presets still need a camera check. Based on [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool) (MIT).
- **Astro Red Night Mode (new)**: Focus & display → Red night mode. Mode 1 turns the whole display (live view, menus, playback) red, in red / dim / ultra-dim; Mode 2 tints only menus, the live-view HUD and playback info (red / dim) through the hardware GR0 Y2R matrix. Display only: photos, video and HDMI are unaffected. Included in `full`.
- **Photo LUT (#82)**: one table format (DLTP v5); the 16/4 MiB reduced tiers and the in-camera LUT mode menu are gone, and a shot without a free 64 MiB block skips the LUT. In one scene (full-size JPEG 5568×3712, Pro400H, 100 %), the resident table processed the main image in 263–268 ms and full press to save return averaged 907.7 ms (600.5 ms with the LUT off); the first, cold DLTP load took about 340 ms. Small sample; high ISO, fine texture and bursts not yet covered (`docs/photo-lut-82.md`). New experimental high-precision table option (capture only): mean ΔE00 over the 34 built-ins 0.333 → 0.173, effective data 11.30 → 14.70 MiB. The capture hook rejects any overlapping Y/UV planes.
- **Photo LUT live view**: 64 MiB tables get the `MP01 + HS01 + RG01` preview again (v5 EXPEED 6 model); the fit keeps its best stage and uses 17³ colours; new YS01 fits chroma per strength. Out-of-sample live view vs photo over the 34 built-ins, mean ΔE00: 1.72 / 1.43 / 1.14 / 0.68 at 100 / 75 / 50 / 25 %. A slot switch can no longer mix two LUTs in one live-view call (#93). Needs the new `WL.PATCH` and re-exported `.YF4` files; older files work as before.
- **NP3 & `.cube` import (#94)**: toned B&W keeps its tint, saturation −100 leaves no colour, legacy sliders in `0310` recipes are applied; `.cube` files with NaN/inf, bad `DOMAIN_MIN`/`DOMAIN_MAX` or 1D tables are rejected.
- **Builder**: system CA bundle when the packaged program has no root certificate (#84); multi-LUT writes start at the selected or first free slot (#81 / #90); macOS card access and volume names with trailing spaces (#85, verified on macOS by its author).
