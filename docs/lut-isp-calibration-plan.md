# Z30 LUT 硬件 ISP 前向模型标定与轻量化直出计划

日期：2026-12-07
参考思路：[dino2048/ZV-E10-Custom-LUT](https://github.com/dino2048/ZV-E10-Custom-LUT/blob/main/docs/technical.md)（逆向相机硬件 ISP 管线 → 构建精确前向模型 → 将外部滤镜拟合为硬件参数实时输出）

---

## 一、现状与参考思路对比

Z30 现有的 60fps 实时预览（`MP01 + HS01`，408 字节，存于 `.YF4` 文件头 `+0x60`）已经实现了与 ZV-E10 `zvc_fl4` 类似的四级硬件 ISP 色彩管线，挂载于 `MIPU_APPLY`（`0x100C93B6`）：

| 维度 | ZV-E10 (`zvc_fl4` / BIONZ X) | Z30 现有实现 (`MP01+HS01` / EXPEED 6) |
| --- | --- | --- |
| **线性色彩矩阵** | 3×3 矩阵 | 3×3 Q10 矩阵（`MIPU_WRITE_CMAT` `0x1011D838`，左乘原厂矩阵） |
| **色调 / Gamma** | 96 点 Gamma 曲线 | 3 通道独立 17 点曲线（叠加到原厂 205 点 `MIPU_WRITE_TONE` `0x1011D8E8`） |
| **分区色相 / 色度** | 24 系数动态色度 | 32 扇区 HSL 矩阵 `HS01`（`MIPU_WRITE_HSL` `0x1011DC48`，每扇区 `(a, b, e, f)`） |
| **亮度色度 / 3D 网格** | 5×9×9 硬件 3D 网格 | 5 锚点 `Y2C_GAIN`（叠加到原厂 257 点 `MIPU_WRITE_Y2C` `0x1011DD96`）；静态扫描未发现 EXPEED 6 硬件 3D 网格 |
| **PC 端拟合** | 前向模型优化（`.cube` / `.dcp` / 16-bit TIFF） | Lab 空间加权 LM + 闭式循环平滑 32 扇区交替优化（`compile_grid65_to_preview`） |
| **拍照成片** | 走同一套拟合 ISP 参数 | 拍照（`0x42180801`）故意跳过 MIPU 钩子，改走完整 64 MiB `.YF4` CPU 3D LUT |

### 当前主要缺口

1. **前向模型与硬件实测存在偏差**：2026-12-04 实测（见 `docs/lut-liveview-research.md`）中，主机模型 vs 理想 `.YF4` 平均 ΔE2000 = `2.7`，但**实机预览 vs 主机模型平均 ΔE2000 = `4.3`**（实测色度约模型的 0.75–0.88×，色相偏约 −6°）。
2. **尚无纯 ISP 参数轻量直出模式**：目前必须携带 64 MiB `.YF4` 才能拍照出图，占用卡空间与机内大内存且拍后需几百毫秒 CPU 查表。

---

## 二、为什么用普通屏幕即可标定（无需物理色卡）

本次标定的目标不是“传感器绝对色准校色”，而是 **EXPEED 6 MIPU 硬件管线的差分（相对）传递函数** `RGB_off → RGB_on`：

- 同一静态屏幕色块、同一曝光与白平衡下，同时记录 LUT 关闭时的相机输出 `RGB_off` 与注入已知测试参数后的相机输出 `RGB_on`。
- 屏幕本身的色偏、白点误差与色域不准在 `RGB_off` 与 `RGB_on` 中同时存在，差分建模时完全抵消。
- 屏幕色卡（如 `tools/make_lut_chart.py` 的 72 块色环 + 灰阶）比 24 色物理色卡更均匀，能完整覆盖 `HS01` 的 32 个色相扇区和暗部到亮部曲线。

### 屏幕拍摄防干扰清单

- [ ] **M 档手动曝光**，锁定光圈、快门、ISO。
- [ ] **固定手动白平衡**（禁用自动白平衡 AWB），**关闭动态 D-Lighting（ADL）**。
- [ ] **快门设在 `1/15s`–`1/30s`**（避开显示器 PWM / 刷新率频闪条纹），每组抓 8 帧取平均。
- [ ] **镜头轻微失焦**，消除屏幕像素点阵导致的摩尔纹和伪色。
- [ ] **暗环境拍摄**，避免环境光在屏幕上反光抬高黑位。

---

## 三、分步实施计划

### Step 1：单级隔离实机标定（优先级最高）

> 注意：`docs/lut-liveview-research.md` 已验证不能在 USB 任务里直接调用 `LV_REFRESH`/`LV_COMMIT`（会导致全绿并重启）。切换测试参数后，统一用**停止再启动取景**（`lv_grab.py off` → `on`）使其生效。

构造 4 组“仅单级开启、其余三级恒等”的测试参数包，依次对同一屏幕色卡抓取 `OFF` 与 `ON` 帧并采样：

1. **仅扰动 `TONE_LUT`**（`CMAT = I`, `Y2C = 1.0`, `HS01 = OFF`）
   - 目标：验证 3 通道曲线插值、定标与单调钳位是否与 `_mipu_forward` 逐点一致，顺便反推原厂标准优化校准的真实 S 曲线（替代当前假设的 `gamma = 2.2`）。
2. **仅扰动 `Y2C_GAIN`**（例如全亮度统一 ×0.5 / ×1.5，或分段阶梯）
   - 目标：确认 `Y2C_GAIN` 的实际生效系数、输入亮度定义（BT.601 还是 Rec.709 / Full vs Limited range）以及是否受原厂表裁剪影响。
3. **仅扰动 `CMAT`**（例如仅给 `a01` 或 `a12` 加 +0.20 扰动）
   - 目标：结合第 1 步测出的真实原厂色调曲线，验证“线性光左乘 `our_cmat * stock_cmat`”与实际输出的误差是否消失。
4. **仅扰动 `HS01`**（例如只让某 1–2 个色相扇区旋转 +15° 或饱和度 ×1.4 / 亮度偏移）
   - 目标：实测确认 EXPEED 6 32 扇区的**色相角 0° 起点位置**、**旋转方向（顺/逆时针）**、**Q8 定标系数**，以及 `HS01` 与 `Y2C_GAIN` 在硬件中的真实先后顺序。

产出：更新 `src/z30_extensions/host/photo_lut.py` 中的 `_mipu_forward` / `_mipu_forward_hsl` 与 `_solve_hs01_sectors`，使**实机预览 vs 主机模型**误差从 ΔE2000 `4.3` 压低至 `~1.0` 量级。

### Step 2：重拟合与实机复测

- 用校准后的前向模型重新打包测试用 `.YF4`（如 LUT4 "DAILY FILM" 与 teal-orange 风格）。
- 用 `tools/lv_grab.py` + `tools/lv_chart_sample.py` + `tools/lv_preview_check.py` 复测 `实际预览 vs 理想 .YF4` 的 ΔE2000，记录对比结果到 `docs/lut-liveview-research.md`。

### Step 3：可选“纯 ISP 参数轻量直出模式”（借鉴 `.zvelook`）

- 现状：`photo_lut.py` 的 `MIPU_LV_RETURN_SITES` 仅包含取景/视频，排除了拍照 `0x42180801`。
- 目标：调研将同一套 `MP01 + HS01`（408 字节）作为可选模式接入拍照 `0x42180801`：
  - **轻量模式**：卡上只需 `< 1 KB` 参数文件，零 64 MiB 内存借用、连拍零延迟、取景/视频/成片 100% 所见即所得；
  - **精确模式**：保留现有 64 MiB `.YF4` 路线，供追求完整 3D LUT 精度的场景使用。

### Step 4：后续增强（按需）

- **提高硬件表分辨率**：硬件 `Y2C_GAIN` 为 257 点、`TONE_LUT` 为 205 点，可将 `MP01` 锚点从 5 点 / 17 点扩展到 9–17 点 / 33 点（仍不到 1 KB），提升暗部/高光过渡精度。
- **继续挖掘 EXPEED 6 未用表**：检查 `MIPU_WRITE_HSL` 剩余槽位（12..21）以及 `docs/lut-liveview-research.md` 中记录的 `B1`（8×33 亮度增益）与 `B15`（4×32 色相参数）。
- **PC 端输入源与机内微调**：支持从 `.dcp` 或原图/目标图 TIFF 对直接拟合硬件参数；机内在现有 4 档强度基础上，可零开销叠加饱和度/对比度/黑位微调。

---

## 四、相关文件索引

- 相机端 MIPU 4 级硬件 Hook：`src/z30_extensions/features/photo/photo_lut.py`（`MIPU_APPLY = 0x100C93B6`、`plut_mipu_overlay`）
- 主机端前向模型与联合优化：`src/z30_extensions/host/photo_lut.py`（`_mipu_forward`、`_mipu_forward_hsl`、`_solve_hs01_sectors`、`compile_grid65_to_preview`）
- 历史静态侦察与实测记录：`docs/lut-liveview-research.md`
- 离线拟合精度评测：`tools/eval_lut_preview.py`
- 屏幕色卡生成与远程取景抓取：`tools/make_lut_chart.py`、`tools/lv_grab.py`、`tools/lv_chart_sample.py`、`tools/lv_preview_check.py`
- USB HDMI 采集卡抓帧与单级标定工具：`tools/cap_grab.py`、`tools/make_isp_cal_probes.py`、`tools/analyze_isp_cal.py`

---

## 五、2026-12-07 实机单级标定结果（Hagibis USB HDMI 采集卡，1920×1080，每组 8 帧平均）

| 探针 | 预期 | 实机实测 | 结论 |
| --- | --- | --- | --- |
| `CAL_CMAT` | 正常方向 3×3（γ≈2.2） | 正常方向 mean ΔE = **2.76**（转置 11.49），最佳有效 γ = **2.15** | 矩阵方向与线性空间模型正确 |
| `CAL_Y2C_LO` | 色度 × 0.50 | 中位色度比 **0.512**，色相漂移 `+0.22°` | 准确 |
| `CAL_Y2C_HI` | 色度 × 1.50 | 中位色度比 **1.392**，色相漂移 `-0.35°` | 基本准确（高饱和轻度压缩） |
| `CAL_HSL_ROT` | 统一旋转 `-25.5°`，色度比 1.00 | 中位旋转 **`-26.67°`**，色度比 **`1.024`** | `(A, B)` 符号与幅值准确 |
| `CAL_HSL_EF` | `E=+100, F=0` → `E_eff=+100` | `dY = +0.495·Cb − 0.053·Cr`（`E_eff = +126.7`） | 轴向与符号准确，实际增益约 **`1.25×`** |
| `CAL_HSL_SEC` | 32 扇区按 `atan2(Cr, Cb)` 线性排布 | 实际为象限位索引 `(Cr>=0)<<4 \| (Cb>=0)<<3 \| sub(atan2(\|Cr\|,\|Cb\|))` | **已修复**：主机端增加 `HSL_HUE_TO_HW` 重排与 `HSL_EF_GAIN = 1.25` |
| `CAL_TONE` | `R^0.75, G^1.0, B^1.40` | 实测等效 `R^0.45, G^0.98, B^2.21`（单写 `bank 0` 复测结果一致，排除双 bank 串联） | **已修复**：`TONE_LUT` 位于原厂 `stock_y2c`（ROM `A6` ~1.8× 中灰增益）之前，主机端新增 `STOCK_Y2C_BOOST = 1.8` 后置色度放大建模并预补偿灰轴偏色 |

### 复测验证（2026-12-07 V3）

- **纯 `HS01` 象限位顺序 + `1.25×` E/F（`CAL_HS01_V2` → `teal_orange`）**：实机 vs 模型误差 **mean ΔE2000 = `1.23`，中位 `1.08`**（已贴近采集噪声底）。
- **相机端固件**：确认 `bank 0` 单级生效，无需修改固件 `photo_lut.py`。
- **主机端统一前向模型**（`HSL_HUE_TO_HW` + `HSL_EF_GAIN = 1.25` + `STOCK_Y2C_BOOST = 1.8`）：`test_lut_preview_fit.py` 6/6 全通过。


