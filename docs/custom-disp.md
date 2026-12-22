# 自定义 DISP 与实时曝光示波器（`custom-disp`）

`custom-disp` 为 Nikon Z30 C 1.20 提供类似尼康高端机型的逐页 DISP 自定义能力，并在 `full` 预设中取代了早期的 `liveview-dual`（全信息 DISP 页）和 `level-type-a`（全局 Type A 水平仪）。

它保留原厂 5 页 DISP 循环（`DISP 0`–`DISP 3` ＋ `DISP 4` 关闭显示屏），为 `DISP 0`–`DISP 3` 每一页单独配置：

- **水平仪**：关闭 / 原厂 / Type A（EXPEED 7 / Z8 风格）
- **直方图 / 曝光示波器**：关闭 / 原厂单色直方图 / 亮度波形图（Luma Wave）/ RGB 分量图（RGB Parade）/ RGB 叠加波形（RGB Wave）/ RGB 叠加直方图（RGB Hist）
- **信息样式**：详细（Detailed）/ 简洁（Simple）

总开关关闭（`OFF`）或切到 `DISP 4`（关闭显示屏）时，所有挂点直接透传，100% 保持原厂行为。

## 菜单与默认配置

菜单入口：**扩展菜单 → 对焦与显示 → 自定义 DISP**。设置保存在存储卡的 `Z30/WL.CFG`（标签 `CDS1`），重启自动恢复。

### 根页

| 行 | 选项 | 说明 |
| --- | --- | --- |
| 自定义 DISP | `ON` / `OFF` | 默认 `ON`；设为 `OFF` 立即恢复原厂 DISP 0–4 |
| `DISP 0` | 子页（默认 `Detail`） | 仅详细拍摄信息 |
| `DISP 1` | 子页（默认 `Simple`） | 仅简洁信息 |
| `DISP 2` | 子页（默认 `Hist+Type A`） | 曝光图表 ＋ Type A 水平仪 |
| `DISP 3` | 子页（默认 `All (Type A)`） | 详细信息 ＋ 曝光图表 ＋ Type A 水平仪 |

### 单页子菜单（`DISP 0`–`DISP 3`）

| 行 | 可选值 | 说明 |
| --- | --- | --- |
| 水平仪（`Level`） | `OFF` / `Stock` / `Type A` | 仅在开启 `focus-lock` 时启用 Type A 渲染（`full` 已包含） |
| 直方图（`Histogram`） | `OFF` / `Stock` / `Luma Wave` / `RGB Parade` / `RGB Wave` / `RGB Hist` | 每页可独立选择不同示波器模式 |
| 详细信息（`Detailed info`） | `OFF` / `ON` | `ON` 为详细拍摄信息，`OFF` 为简洁信息 |

## 曝光示波器模式说明

所有示波器均绘制在原厂直方图控件框内，随原厂取景画面实时刷新：

| 模式 | 菜单标签 | 分辨率与色彩 | 采样平面 |
| --- | --- | --- | --- |
| 原厂直方图 | `Stock` | 原厂单色亮度直方图（直接透传原厂绘制函数） | 原厂 |
| 亮度波形图 | `Luma Wave` | 64×32 BT.601 studio-swing 亮度波形，3 级密度灰度，带 25% 参考线 | 仅 Y 平面 |
| RGB 分量图 | `RGB Parade` | R \| G \| B 三通道并排波形，每通道 32×32，3 级密度配色 | Y + UV 平面 |
| RGB 叠加波形 | `RGB Wave` | 64×32 全宽 RGB 叠加波形，按通道交叠混合显示红/绿/蓝/黄/青/品红/白 | Y + UV 平面 |
| RGB 叠加直方图 | `RGB Hist` | 64-bin RGB 叠加直方图，加性混色显示各通道分布 | Y + UV 平面 |

## 实现原理

- **DISP 路由层**（[custom_disp.py](../src/z30_extensions/features/liveview/custom_disp.py)、[custom_disp_ui.py](../src/z30_extensions/features/liveview/custom_disp_ui.py)）：
  - 在 `full_info_windows.py` 对应的信息页、水平仪页与控件分类挂点上，将真实 DISP 页号动态映射为每页勾选的组合，不修改原厂快照里的真实页号。
  - 直方图采样与控件门控（`0x1044FF70`、`0x1036E8B4`）按当前 DISP 页的直方图位动态放行；同时兼容 `portrait-ui`（竖拿隐藏原厂直方图掩码时保持不叠加）。
- **示波器绘制载荷**（[waveform_card.c](../modules/waveform/waveform_card.c)）：
  - 直接挂钩原厂直方图绘制入口 `HISTOGRAM_DRAW`（`0x103245FE`），借鉴了 [JKWTCN/z7ii-extensions](https://github.com/JKWTCN/z7ii-extensions) 的挂点架构。
  - 零内存池分配、零 `VG_IMAGE` / scissor 冲突、零递归：直接读取硬件 LCD 控制器（`0x20144000`）当前活动帧槽的 Y / UV 平面（宽 720；行数按 `+0x204` 报告的实际值取样，接受 360–480），通过原厂缓存区间服务（`0x10035AAC`）执行 D-cache 失效，再读取原厂直方图几何框坐标（`0x1073F8AC` ＋ 输出上下文 `0xC1821E29`），调用原厂矩形绘制（`0x1032B86C`）与提交（`0x10455E1A`）完成绘制。
  - 照片和视频取景都显示。早期版本只接受 480 行，视频界面不显示示波器；放宽行数后，用户实机确认视频待机和录制中都正常（2026-12-22，`movie-wave1`）。USB 只读实测：照片取景 720×480，视频取景 720×404，格式（`0x300104`）和行距（768）相同；录制中的行数未单独读取。
  - 当模式为 `Stock`、控件不可见或任一地址边界检查失败时，自动回放被覆盖的 10 字节并无缝回退到原厂直方图绘制。
  - 载荷通过 `tools/gen_waveform_blob.py` 预编译为严格位置无关（PIC、无重定位、无 `.got`/`.plt`）的 Thumb-2 二进制并内嵌于 [waveform_blob.py](../src/z30_extensions/features/liveview/waveform_blob.py)，因此普通构建无需安装 `arm-none-eabi-gcc`。

## 预设关系与互斥

- `full` 默认包含 `custom-disp`，不再包含 `liveview-dual` 和 `level-type-a`。
- `custom-disp` 不能与 `liveview-dual` 或 `level-type-a` 同时选择；如需旧版行为，可手动单独选用后两者。

## 开发与测试

- 单元测试：[tests/test_waveform_card.py](../tests/test_waveform_card.py)（含内嵌二进制一致性检查、Unicorn 模拟运行各模式绘制路径、以及独立研究补丁构建检查）。
- 重新编译内嵌二进制（需安装 `arm-none-eabi-gcc`）：

```powershell
python tools/gen_waveform_blob.py
```

- 构建独立波形图研究补丁（供单独调试）：

```powershell
python tools/build_waveform.py --source "Z_30_0120.bin" --output "output/waveform"
```
