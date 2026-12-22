# 发版说明草稿

> 基准：标签 v0.8.3 → main `b4b9a4d`。分两份：构建器 `builder-v1.0.0`，固件 `v0.9.0`。
> 先发构建器，再发固件：发布固件时，流程会把最新的构建器附到固件版本里，旧构建器靠它收到更新提示。
> 推送 `v0.9.0` 标签后，构建器就会把它当作最新版本，不用等 Release 页面发布。

---

## 一、构建器 builder-v1.0.0

### 中文

构建器从这一版起有自己的版本号，与固件版本（`vX.Y.Z`）分开。固件出新版时，一般不用重新下载构建器。

**新增**
- **下载源自动测速**：启动时先检查 8 个镜像和 GitHub 直连哪些能用，再测下载速度，用最快的那个，中途失败自动换下一个。设置里可以点「测速」查看每个源的速度，也可以固定某个源。
- **LUT 与 .NP3 效果预览**：选中后直接在示例照片（建筑、花卉、肤色与色卡）或自己的照片上看效果，左右拖动对比原图。照片只在本机处理。预览是近似效果，不等于相机成片。需要固件 v0.9.0 或更新版本。
- **云创色彩页签**：把 Nikon `.NP3` 配方转换成相机预设并写入 16 个槽位，不需要 NX Studio。内置 16 个尼康云创配方，注明创作者，也可以用自己的文件。只支持 Flexible Color（`0310`）配方。需要固件 v0.9.0 或更新版本。`.NP3` 只在这里导入，照片 LUT 页签只接受 `.cube`。

**修复**
- 一次写入多个 LUT 时，从选中的槽位或第一个空槽位开始，不再总从 01 开始覆盖（#81、#90）。
- macOS：程序找不到根证书、只能使用内置版本的问题（#84）。
- macOS：写卡前申请存储卡访问权限；卷名末尾带空格的卡也能识别（#85）。

### English

The builder now has its own version number, separate from the firmware's (`vX.Y.Z`). A new firmware release normally needs no new builder.

**New**
- **Download source speed test**: on start, the builder checks which of 8 mirrors and GitHub answer, measures download speed and uses the fastest, with the others as fallbacks. **Test speed** in the settings shows every source's speed, and you can still fix one source.
- **LUT and .NP3 preview**: see the picked look on sample photos (architecture, flower, skin tones and colour chart) or on your own photo, and drag to compare. Photos stay on your computer. The preview is approximate. Needs firmware v0.9.0 or newer.
- **Cloud Color tab**: converts Nikon `.NP3` recipes into camera presets for 16 slots, without NX Studio. Comes with 16 Nikon Imaging Cloud recipes, credited to their creators, and takes your own files. Flexible Color (`0310`) recipes only. Needs firmware v0.9.0 or newer. `.NP3` files are imported here only; the Photo LUT tab takes `.cube` files.

**Fixed**
- Writing several LUTs starts at the selected or first free slot instead of always overwriting from 01 (#81, #90).
- macOS: no root certificate, which left only the built-in version available (#84).
- macOS: asks for card access before writing, and accepts volume names that end in a space (#85).

---

## 二、固件 v0.9.0

### 中文

#### ⚠️ 升级前必读：旧的照片 LUT 文件要重新生成

相机现在只读取新的 LUT 格式（DLTP v5）。v0.8.3 及更早版本生成的 `.YF4` 不能再用，请用构建器从内置预设或原始 `.cube` 重新写入。1 KiB 的 Direct-ISP 预设可以继续用。

只有旧 `.YF4`、没有原始 `.cube` 时，64 MiB 的旧文件可以转换：`python tools/make_yf4.py 旧文件.YF4 新文件.YF4`。转换后能正常使用，但没有新的取景预览改进。

升级前请备份卡上的 `Z30/WL.PATCH` 和 `Z30/LUT`。加载器仍是 v2.5，从 v0.8.0 及以后版本升级**不用重新刷机**。

#### 新功能

以下功能都包含在「全部功能」里。

- **预拍摄**（照片 → 预拍摄，默认关闭）：半按合焦后持续缓存，按下快门时保存之前的 3 或 5 张，再拍一张机械快门照片。支持 JPEG 或仅 RAW，不支持 RAW+JPEG；快门不能慢于 1/60 秒。
- **实况照片**（照片 → 实况照片，默认关闭）：除正常照片外，另存一张带按下快门前约 3 秒视频的 JPEG，手机相册可以识别。与预拍摄同时只能开一个，后选的生效。
- **Open Gate 3:2 录像**：视频「画面尺寸/帧频」列表末尾新增三项，录制 3072×2048、24p / 25p / 30p。画面最下方约 15% 内的人脸可能检测不到。
- **星光视图**（默认关闭，可用 Fn 切换）：暗处取景更亮，半按、拍摄和录像时恢复原厂，不影响照片。
- **云创色彩**（图像效果 → 云创色彩）：16 个 `.NP3` 预设槽位，可从 `i` 菜单切换。与照片 LUT 同时只能开一个，后选的生效。
- **星空红光模式**（对焦与显示 → 星空红光模式）：可以整块屏幕变红，也可以只让菜单和取景信息变红。只改屏幕，不影响照片、视频和 HDMI。

预拍摄、实况照片和 Open Gate 只在卡加载版（`WL.PATCH`）中提供。

#### 改进

- **照片 LUT 更快**：在一个测试场景中，拍一张全尺寸 JPEG，从全按快门到保存完成平均约 0.91 秒（不开 LUT 为 0.60 秒）。连拍和高 ISO 还没有测过。
- **LUT 取景更接近成片**：34 个内置 LUT 在 100% 强度下，取景与成片的平均色差（ΔE00）为 1.72；75%、50%、25% 强度也分别做了校准。需要重新生成 LUT 文件。
- **高精度制表**（构建器里的实验性选项）：成片更贴近原始 `.cube`，平均 ΔE00 从 0.333 降到 0.173。取景不变，切换槽位后的首张可能更慢。
- **照片斑马纹**：有自己的样式和阈值，不再依赖视频的加亮显示。
- **自定义 DISP**：波形和直方图在视频取景与录像时也能显示；Type A 水平仪画到屏幕边缘，刷新更快，也不再盖住原厂界面（#89）。
- **取景图标**：显示正在使用的照片 LUT、云创色彩、预拍摄或实况照片。

#### 修复

- 切换 LUT 时，取景可能混用两个 LUT 的颜色（#93）。
- 部分 LUT 预览在高光处出现彩色边缘。需要重新生成 LUT 文件。
- 竖拍时打开 `i` 菜单，部分格子不显示。
- 带陀螺仪数据的视频在 PotPlayer 中打不开。
- `.cube` 文件里有无效数值时直接报错，不再生成损坏的 LUT（#94）。

#### 已知限制

- 相机分不出 64 MiB 连续内存时（例如 RAW+JPEG），这张照片会跳过照片 LUT。

#### 许可

`.NP3` 转换引擎来自 [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool)，其中白盒引擎采用 MIT-NC 许可，**仅限非商业用途**。

### English

#### ⚠️ Before upgrading: rebuild your Photo LUT files

The camera now reads only the new LUT format (DLTP v5). `.YF4` files made by v0.8.3 or older no longer work; write them again with the builder from the built-in presets or the original `.cube`. 1 KiB Direct-ISP presets still work.

If you only have an old 64 MiB `.YF4`, convert it with `python tools/make_yf4.py old.YF4 new.YF4`. It will work, without the new live-view improvements.

Back up `Z30/WL.PATCH` and `Z30/LUT` on the card first. The loader is still v2.5: **no re-flash** when coming from v0.8.0 or newer.

#### New

All of these are part of Everything (`full`).

- **Pre-capture** (Photo → Pre-capture, off by default): buffers once a half press is in focus; the full press saves the 3 or 5 frames before it plus one mechanical-shutter photo. JPEG or RAW only, not RAW+JPEG; 1/60 s or faster.
- **Live Photo** (Photo → Live Photo, off by default): besides the normal photo, saves a JPEG with about 3 s of video from before the shot, which phone galleries recognise. Only one of Pre-capture and Live Photo can be on; the last one chosen wins.
- **Open Gate 3:2 video**: three new entries at the end of the movie Frame size/frame rate list record 3072×2048 at 24p / 25p / 30p. Faces in about the bottom 15% of the picture may not be detected.
- **Starlight view** (off by default, can be toggled with Fn): a brighter live view in the dark. Stock again on a half press, while shooting and while recording; photos are unchanged.
- **Cloud Color** (Image effects → Cloud Color): 16 `.NP3` preset slots, also in the `i` menu. Only one of Cloud Color and Photo LUT can be on; the last one chosen wins.
- **Red night mode** (Focus & display → Red night mode): turns the whole screen red, or only the menus and live-view info. Display only: photos, video and HDMI are unaffected.

Pre-capture, Live Photo and Open Gate are in card builds (`WL.PATCH`) only.

#### Improved

- **Faster Photo LUT**: in one test scene, a full-size JPEG took about 0.91 s on average from full press to saved (0.60 s with the LUT off). Bursts and high ISO are not measured yet.
- **LUT live view closer to the photo**: mean colour difference (ΔE00) of 1.72 over the 34 built-in LUTs at 100% strength, with separate calibration for 75, 50 and 25%. Needs rebuilt LUT files.
- **High-precision table** (experimental builder option): photos follow the original `.cube` more closely, mean ΔE00 0.333 → 0.173. The live view is unchanged, and the first shot after a slot change may be slower.
- **Photo zebra** has its own pattern and threshold and no longer depends on the movie highlight display.
- **Custom DISP**: waveforms and histograms also show in movie live view and while recording. The Type A level reaches the screen edges, refreshes faster and no longer covers the stock interface (#89).
- **Live-view icons** show the active Photo LUT, Cloud Color, Pre-capture or Live Photo.

#### Fixed

- The live view could mix the colours of two LUTs while switching (#93).
- Coloured fringes in the highlights of some LUT previews. Needs rebuilt LUT files.
- Missing `i`-menu cells when it was opened in portrait.
- Videos with gyro data did not open in PotPlayer.
- `.cube` files with invalid values are rejected instead of producing a broken LUT (#94).

#### Known limit

- When the camera has no free 64 MiB block (for example RAW+JPEG), that photo skips the Photo LUT.

#### Licence

`.NP3` conversion is based on [z30-direct-isp-tool](https://github.com/Miku-Z/z30-direct-isp-tool); its white-box engine is MIT-NC, **non-commercial use only**.
