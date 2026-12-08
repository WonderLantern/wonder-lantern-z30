# 真机验证清单（O5）

覆盖 Unicorn 仿真无法替代的部分：真卡文件系统、真实开机时序、模式切换和菜单显示。每项写明操作、预期结果和失败时看哪里。结果填在文末的记录表里。

## 准备

1. 构建两套卡（`--source` 指向 `Z_30_0120.bin`）：
   - **A 卡（正常）**：`full`，带 Core 和两个示例 Mod。
     ```
     python -m z30_extensions full --card --mod menu_example --mod heavy_example --output build/kit-a
     ```
     另外准备 `Z30/MODS/HEAVY.BIN`（任意内容，最多 1 MiB，第一个字节是权重）。
   - **B 卡（护栏）**：同上，再加 `--mod guard_test`。
2. 第一次使用要刷 `EG209020.BIN`（常驻加载器）。之后只换卡上的 `Z30/` 目录即可。
3. 每次开机后读日志：
   ```
   python tools/read_wl_log.py E:/
   ```
   全部正常时退出码为 0。`--json` 输出完整解析结果。

日志格式（`Z30/WL.LOG`，每次开机重写）：

```
WL.PATCH S=01 B=… T=… E=… K=… V=204 R=… F=…     加载器：卡文件结果
CORE A=03 N=<已加载> L=<列出> X=<状态>             Core：X 位 1 = 防死机跳过，位 2 = 已封存
MOD <文件> S=<结果> B=<尾部> T=<大小> E=<改动数> F=<细节>   每个 MODS.LST 条目一行
```

`S` 是加载器的结果码（`loader.RESULTS`）：`01` 已加载，`02` 文件不存在，`0E` 加载期函数返回失败。没有列出 Mod、也没有被跳过时，只有第一行。

## 1. 开机与 Core（O2 / O3 后首次上机）

O2 把 Core 的加载、注册和总线分发改成了 C，O3 改成从 `CameraProfile` 取地址（构建产物逐字节不变）。

| # | 操作 | 预期 |
| --- | --- | --- |
| 1.1 | 插 A 卡开机 | 正常进入取景；约 0.5 s 后扩展菜单可用 |
| 1.2 | `read_wl_log.py` | `WL.PATCH: loaded`；`Core API v5: 2 of 2 listed mods loaded`；两行 MOD 都是 `loaded`；退出码 0 |
| 1.3 | 开机 10 秒后看卡 | `Z30/MODS/.BOOTING` 已被删除 |
| 1.4 | 关机再开 3 次 | 每次结果同 1.2；`WL.LOG` 每次只有本次开机的内容 |
| 1.5 | 放入 `Z30/WL.SKIP` 开机 | 原厂行为；`WL.LOG` 第一行 `S=0F`，没有 CORE 行。删掉 `WL.SKIP` 后恢复 |

## 2. Mods 页

入口：`扩展 > 实验 > Mods`。

| # | 操作 | 预期 |
| --- | --- | --- |
| 2.1 | 打开列表页 | 两项都是 `On`，名称取自 META（`Menu example`、`Heavy mod example`）；根菜单值 `2 on` |
| 2.2 | 进入 Menu example，在第 0 行（`Menu example 1.1`）按 OK 关掉 | 状态变为 `Off*`（本次开机仍在运行）；卡上 `MODS.LST` 里该行前多了 `#` |
| 2.3 | 重新开机 | 该项为 `Off`；`read_wl_log.py` 显示 `1 of 1 listed mods loaded`（注释行不计入） |
| 2.4 | 在第 0 行重新打开并开机 | 恢复 `On`；`MODS.LST` 其余内容逐字节不变 |
| 2.5 | Menu example 的 SWITCH / CHOICE / ACTION 各操作一次，关机再开 | 值保持（存于 `WL.CFG`） |
| 2.6 | 进入 Menu example | 标题是固定的 `插件` / `Mods`（标题栏不写别的字，返回角标正常）；行 0 `Menu example 1.1`（值 `On`），行 1..4 `Highlight` / `Style` / `Size` / `Blink` |
| 2.7 | 在行 4 按下，再在行 0 按上 | 按下：翻到下一屏，行 0 `Reset`，其余空，光标在行 0；按上：回到第一屏，光标在行 4 |
| 2.8 | 第二屏按 `Reset`，再翻回第一屏 | `Highlight` Off、`Style` Normal、`Size` Small、`Blink` Off |
| 2.9 | MODS.LST 多于 6 项时打开列表页 | 列表 6 行一屏；在最后一行按下翻到下一屏，在第 0 行按上翻回（首尾循环），没有 `More` 行 |

## 3. JPEG 总线顺序

内置客户端的顺序：肌肤柔化 10 → 柔焦 20 → 照片 LUT 30 → 胶片颗粒 40 → 日期水印 50；Mod 按 META `priority` 插在其间（`heavy_example` 为 80，排在最后）。

| # | 操作 | 预期 |
| --- | --- | --- |
| 3.1 | 同时开胶片颗粒（强）和日期水印，拍一张 | 水印字本身没有颗粒（水印在颗粒之后写入） |
| 3.2 | 再开一个照片 LUT，拍一张 | LUT 色调作用于画面但不改变水印颜色 |
| 3.3 | 拍摄时观察取景 | `heavy_example` 在最亮处画绿色方框约 2 秒，说明 Mod 客户端在内置客户端之后被调用 |
| 3.4 | 连拍 10 张 | 不卡顿、不死机；每张都有水印 |

## 4. 图像池租约回收

`heavy_example` 把权重放在图像池租约里，原厂在模式切换时回收图像池，Core 在回收前通知租约持有者。

| # | 操作 | 预期 |
| --- | --- | --- |
| 4.1 | 拍照模式下拍一张 | 出现绿框（权重已读入租约） |
| 4.2 | 切到视频模式，再切回拍照，拍一张 | 不死机；绿框再次出现（租约被回收后在 tick 中重新读入） |
| 4.3 | 进回放、再回取景，拍一张 | 同 4.2 |
| 4.4 | 4.2、4.3 各重复 5 次 | 不死机、不黑屏 |

## 5. USB 同步 Mod（`sync-mods`）

| # | 操作 | 预期 |
| --- | --- | --- |
| 5.1 | 相机连 USB（PTP），不改任何文件，运行 `python tools/z30_ptp_xfer.py sync-mods build/kit-a --dry-run` | 报告没有需要推送的文件（CRC 全部一致） |
| 5.2 | 修改 `menu_example.c` 重建 kit-a，运行 `sync-mods build/kit-a` | 只推送 `MENU_EXA.PAT`，`MODS.LST` 最后推送 |
| 5.3 | 在相机上关掉一个 Mod，再运行 `sync-mods build/kit-a --keep-list` | 相机上的 `MODS.LST`（含 `#`）不被覆盖 |
| 5.4 | 重新开机 | `read_wl_log.py` 结果与卡上的 `MODS.LST` 一致 |

## 6. Mod 护栏（B 卡，`guard_test`）

`guard_test` 故意失败，模式由 `Z30/MODS/GUARD.CFG` 的第一个字符决定。**只在这一节用 B 卡。**

| # | 操作 | 预期 |
| --- | --- | --- |
| 6.1 | 不放 `GUARD.CFG`（回滚模式），开机 | 正常取景；`read_wl_log.py` 显示 `GUARD_TE.PAT a load-time function reported failure [S=0E]`，其他 Mod `loaded`；退出码 1 |
| 6.2 | 观察取景 30 秒、拍一张 | 左上角**没有**红色方块；照片左上角**没有**白块（Mod 注册的 tick / overlay / JPEG 回调都被撤回） |
| 6.3 | Mods 页 | `Guard test (debug)` 显示 `Failed` |
| 6.4 | `GUARD.CFG` 写入 `h`（挂起模式），开机 | 开机卡住或 IMU 相关功能停止，属于预期。等 10 秒后拔电池 |
| 6.5 | 装回电池开机 | 正常取景，所有 Mod 都没有加载；Mods 页根值 `Safe mode`，各项 `Skipped`；`read_wl_log.py` 显示防死机跳过和 `.BOOTING is on the card` |
| 6.6 | 删除 `Z30/MODS/.BOOTING` 和 `GUARD.CFG`（或从 `MODS.LST` 去掉 `GUARD_TE.PAT`），开机 | 恢复到 6.1 或 1.2 的结果 |

如果 6.4 之后无法开机（不只是卡住），取卡开机应能进入原厂；再插卡前删掉 `.BOOTING`，或放 `WL.SKIP`。

## 7. 菜单文本槽（O4）

O4 修复了全局刷新把状态页 3 行信息（Host / Copyright / Project）写进对焦范围锁和肌肤柔化页行标签的问题（只在仿真中复现过）。

| # | 操作 | 预期 |
| --- | --- | --- |
| 7.1 | 打开 `扩展 > 状态` | 3 行信息显示正确 |
| 7.2 | 打开对焦范围锁页 | 6 行行标签是该页自己的文字，不是 Host / Copyright / Project |
| 7.3 | 打开肌肤柔化页 | 行标签正确 |
| 7.4 | 回到状态页 | 3 行信息仍在 |
| 7.5 | 按 7.2 → 7.3 → 7.1 的顺序再走一遍，中间各返回一次根菜单 | 每页文字都正确 |

## 8. 按名字引用原厂地址的 Mod（Core API v5）

`m900`、`mtp_fast`、`wifi_5ghz`、`video_rot`、`focal_length` 不再写死 Z30 地址，开机时经 Core 的 `wl.stock` 解析并核对原厂字节。用 **C 卡**：一个不含这五个内置功能的 `WL.PATCH` 加五个 Mod（`full` 内置了其中几个，构建时会因挂点重叠被拒绝）：
```
python -m z30_extensions bitrate-slowmo-uncap --card --mod m900 --mod mtp_fast --mod wifi_5ghz --mod video_rot --mod focal_length --output build/kit-c
```

| # | 操作 | 预期 |
| --- | --- | --- |
| 8.1 | 插 C 卡开机，`read_wl_log.py` | `Core API v5: 5 of 5 listed mods loaded`，五行 MOD 都是 `loaded` |
| 8.2 | M 档把快门调到 30 s 以上 | 可选到 900 s（`m900`） |
| 8.3 | 装 CPU 镜头进入拍照取景 | 显示焦距（`focal_length`） |
| 8.4 | 竖拿录一段视频，电脑上播放 | 方向正确（`video_rot`） |
| 8.5 | USB（MTP）连电脑，打开有几百张照片的文件夹 | 列表正常、不报错（`mtp_fast`） |
| 8.6 | 开机 10 次，每次取景 10 秒 | 不死机；每次结果同 8.1 |
| 8.7 | 把 kit-c 的 `M900.PAT` 复制到 A 卡的 `Z30/MODS/`，加进 `MODS.LST`，插 A 卡开机 | A 卡的 `WL.PATCH`（`full`）内置了同一挂点：`M900.PAT` 被拒载（`S=0E`，挂点不是原厂字节），其他 Mod 正常，M 档 900 s 仍可用（内置功能）。测完从 `MODS.LST` 去掉它 |

## 9. Mod 菜单中文与拨盘调值（Core API v6）

卡上用本次 kit 的 `WL.PATCH` 与 `MENU_EXA.PAT`（1.2）。

| # | 操作 | 预期 |
| --- | --- | --- |
| 9.1 | `read_wl_log.py` | `A=06`；`MENU_EXA` 为 `loaded` |
| 9.2 | 相机语言设为简体中文，打开 `扩展 > 实验 > Mods > Menu example` | 行 0 为「Menu example 1.2」，其余标签与值为简体中文，状态值为「开启 / 关闭」 |
| 9.3 | 语言改为繁体中文，重开该页 | 标签为繁体；英文界面下为英文 |
| 9.4 | 拨盘上下转 | 光标在行间移动（和上下键一样），多屏时滚动翻页 |
| 9.5 | 光标停在一个 `CHOICE` 行按 OK | 值显示为 `< 值 >` |
| 9.6 | 转拨盘 / 按上下键 | 值逐项切换、首尾循环，光标不动 |
| 9.7 | 再按 OK | 尖括号消失，回到移动光标；关机重开后值保持 |
| 9.8 | 调值状态下按返回，再进入该页 | 不在调值状态，返回角标正常 |

## 10. 照片效果 Mod（`PHOTO_FX.PAT`）

kit 的 `WL.PATCH` 不含内置肌肤柔化 / 柔焦 / 胶片颗粒，卡上有 `PHOTO_FX.PAT`。

| # | 操作 | 预期 |
| --- | --- | --- |
| 10.1 | `read_wl_log.py` | `PHOTO_FX` 为 `loaded`（`S=01`），开机时间无明显变长 |
| 10.2 | `扩展 > 实验 > Mods > Photo effects` | 5 项：肌肤柔化、柔焦、柔焦强度、胶片颗粒、颗粒强度，中文显示正常 |
| 10.3 | 全部关闭，拍 JPEG | 和原厂一致，拍摄速度无明显变慢 |
| 10.4 | 胶片颗粒 FUJI400 / 强度 3，拍 JPEG、RAW+JPEG、仅 RAW | 和内置版本同样的颗粒（JPEG 主图与预览；RAW+JPEG 只有 JPEG 主图；仅 RAW 是 NEF 内嵌大图） |
| 10.5 | 柔焦 白色柔光 / 黑色柔光，各强度 | 和内置版本一致 |
| 10.6 | 肌肤柔化 中，人像取景对上人脸后拍 | 脸部柔化，背景不变；构图里人脸消失前 2 秒内拍仍生效 |
| 10.7 | 同时开照片 LUT 与日期水印 | 顺序：柔化 / 柔焦 → LUT → 颗粒 → 日期 |
| 10.8 | 关机重开 | 设置保持 |
| 10.9 | 颗粒 HP5 + 写入 NEF 开，画幅比例选 16:9，拍 NEF | Lightroom / ACR（原始默认值「相机设置」）里既有颗粒参数，也有 16:9 裁切 |

## 记录表

| 日期 | 构建 tag / 提交 | 卡 | 项目 | 结果 | 备注（附 `read_wl_log.py` 输出） |
| --- | --- | --- | --- | --- | --- |
| | | | | | |
