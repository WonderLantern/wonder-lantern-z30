# 交接说明（2026-11-28 更新，供新对话继续）

新对话请先读本文件，再读 `docs/af-tracker.md`（第 56 版一节）、`docs/lens-focus-lock.md` 末尾、`docs/firmware-research-2026-11-28.md`，以及 `docs/af-tracking-research.md` 末尾和 `docs/gyro-evr.md` 末尾。

## 一、这个包是什么

- 以上游 WonderLantern/wonder-lantern-z30 的 `main`（2026-11-27 `52a3f2a`，含卡上补丁 / 菜单分类 / 胶片颗粒等）为基础，合并了上一次交接包（基于 `b690964`）的全部 AF 研究和 AF-C 跟踪功能。重复的功能用上游的（`focal-length` 用上游 `features/photo/focal_length.py`，已在 `full` 里）。
- 包里带 `.git`：分支 `af-c-tracker`，在上游 `main` 之上 5 个提交（交接原样 → 合并 → 跟踪器 v54 → 陀螺仪 → 文档）。`research/data/`（实机日志、录像 RC*.BIN）被 `.gitignore` 排除，只在 zip 里。

## 二、环境搭建（新容器）

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[sound,verify]' capstone
apt-get install -y gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi   # 必须 13.2.1
curl -L -o Z_30_0120.bin https://download.nikonimglib.com/archive7/0tErF003na2o07Cel9919YVUzB70/Z_30_0120.bin
sha256sum Z_30_0120.bin   # 1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a
python -m unittest discover -s tests      # 343 项通过、2 项跳过
python tools/build_af_tracker.py --check  # payload matches source
python tools/build_gyro_evr.py --check
```

构建：`python patch.py full --source Z_30_0120.bin --output OUT/EG209020.BIN`（传统整机 EG）；`python patch.py full --card --source Z_30_0120.bin --output OUTDIR`（上游现在推荐的卡上补丁：刷一次常驻 EG，再把 `Z30/WL.PATCH` 拷到卡上）。

QEMU：`git clone https://github.com/WonderLantern/z30-qemu ../z30-qemu`，装 `build-essential ninja-build pkg-config libglib2.0-dev libpixman-1-dev zlib1g-dev libfdt-dev`，`python3 tools/build.py --jobs 4`；固件版本页检查见上游 CONTRIBUTING。

## 三、本次完成（2026-11-27）

1. **合并上游**：研究模块移到 `research/af/modules/`，跟踪器到 `features/photo/af_tracker*.py`，AF 钩子到 `features/research/af*_hook.py`。AF-C 跟踪菜单页从 970 改为 **976**（上游 970–973 分类页、974 状态、975 胶片颗粒），文字槽改为 27–29 / 14–17 / 54–57（`menu/slots.split_page_slots`；原来的 90–99 被胶片颗粒占用），并加入“对焦与显示”分类。卡上补丁构建（`--card`）包含 af-tracker，测试通过。
2. **AF-C 跟踪 v54**（`modules/af_tracker/af_tracker.c`，详见 `docs/af-tracker.md`）：
   - 左上角：平坦 / 虚化场景所有偏移分数相同 → 取了第一个（左上角）偏移 + 速度滑行。现在平分留在预测位置、匹配要明显好于平坦块、没匹配上原地不动并立即交还原厂 AF；不可跟踪的场景不锁定。Unicorn 用 v53 模块复现了（8 tick 跑到 (105,40)），v54 通过同一场景。
   - 刷新慢 / 绿格在虚化区域 / “左右脑分离”：去掉 3 次投票和“补绿格”；框组中心 = 实际选中的对焦点所在区格，且只在这次选点被接管时；选点优先相机这一类候选。
   - 速度：粗到精搜索 ±96 px（丢一次再 ±192 px），字读取（4 像素平均），按行失效缓存，模板更新不再读第二次。
   - **录像 AF-F 只改窗口大小**（IMU 存根在 `0x0406` 时不需要半按也启动加载器；模块只写 `0xC18851AA`）。
   - 测试：`tests/test_af_tracker_module.py`（11 个场景）、`tests/test_imu_hook.py`（加载器触发）、`research/af/replay_aftracker.py`（实机录像回放）。
3. **陀螺仪电子防抖**（`docs/gyro-evr.md` 末尾）：
   - 主体识别框 / 对焦框跟着额外裁切：模块在上下文 +48 发布缩放，`features/gyro/frames.py` 钩框模块入口 `0x10543CF0`，录像且缩放 < 1 时把图像矩形（AF 显示块 +8 / +0x14）绕中心放大 1/缩放。`tests/test_gyro_frames.py`。
   - 24/25/30p：陀螺仪固定 100 Hz（产品版本来就是 100 Hz，已核对）；IMU 周期 10 ms 的适用范围从原厂 30–100 ms 扩到 10–200 ms；24/25p 提前量按帧周期缩放（47.5 / 45.6 ms）。

## 三之二、2026-11-27 晚 – 11-28 完成

1. **陀螺仪 e-VR 恢复**：用户要求“evr 100hz 恢复成原本的样子”：采样率只看模式、IMU 周期只改原厂 30–100 ms、24/25p 提前量回到 38 ms。框跟着裁切走、给跟踪器 25 ms 周期让路的保护保留。payload 14944 字节 `11b49d26…`。
2. **AF-C 跟踪 v56**（`docs/af-tracker.md` 第 56 版）：模板大小按锁定时绿格（80–192 px）；平手取离预测最近、模糊匹配不教速度（斜向重复纹理上不再滑走）；短暂模糊按住；丢了全画面找（远处只接受全画面唯一的）；±12 / ±25 % 缩放轮流；按住 0.6 s、丢失后 0.6 s 只在原处附近重锁；按相机时钟计时。计算量约为 v55 的 1/3（工作缓冲 26 KB 在加载器分配的块里，`features/photo/af_tracker.py` `WORK_BYTES`）。payload 14500 字节 `58ae89ea…`。22 项模块测试；回放 1x 69/78/68（v55 69/72/63）、2x 23/25/23（v55 31/12/14，v55 有落在墙上的假匹配）。
3. **镜头对焦锁**：两份实机记录（LN000102 = 50-250，LN000109 = 16-50）找到镜头名 `0xC250250C`、每支不同的数 `0xC2502558`、焦距范围、对焦距离刻度 `0xC237C814`（0 最近 – 100 无限远，任何焦距都一样）、细刻度 `0xC28E0BB1`。还没找到 AF 驱动目标（限制点）。`lens_log` v2 加了镜头通信缓冲 `0xC28E4E00`、`0xC28E0400` 的监视，可以再测一次。`research/af/lens_summary.py`。
4. **研究**（`docs/firmware-research-2026-11-28.md`）：RTOS 任务表 `0x1206AC78`（287 项，核 / 优先级 / 栈）；AF 和跟踪器按取景帧跑，识别受 CV 加速器限制；H.264 只有 High 8 位 4:2:0（硬件生成 SPS）；网络任务优先级 32–36，可做优先级补丁测试；鸟类识别、超频不可行 / 不做。

## 四、未完成 / 待实机

1. 实机：`docs/af-tracker.md`“实机要看”（含 v56 第 6 条）；陀螺仪：标准 / 增强下人物框是否对齐。
1b. 镜头对焦锁：等 lens_log v2 的记录找限制点；用户还要回答 0.0 是最近端还是无限远端、到边界停还是当作对不上。
1c. 网络优先级测试版（用户同意后再出）；识别速率计数模块（可选）。
2. QEMU：直达行检查和常驻 EG 的固件版本页没跑通（见第五节）。
3. 框只修了缩放，没加防抖平移；如果实机上框还有随抖动的小偏差，再把平移也传给钩子。
4. 研究：`research/data/` 里 v38–v53 的日志。

## 五、QEMU 结果

- `full` 整机 EG（SHA-256 `6333e5bbc227204e428342e408ff6c4eb495683207d371a696da957454e0aef1`）：固件版本页简体 / 繁体 / 英文通过；菜单分类通过（AF-C 跟踪页正常）。
- 直达行检查没跑：`verify_sound_settings_qemu.py --prepare-fixture` 在原厂固件上停在 `0x1045f732`（工具 / QEMU 问题，与改动无关）。
- 卡上常驻 EG（SHA-256 `be618dea…`）：`verify_firmware_update_qemu.py` 回放时内存写入失败（工具不支持常驻 EG 的布局）；WL.PATCH SHA-256 `67bfe65d…`。

## 六、2026-11-28 构建

- `full` 整机 EG（v56 + e-VR 恢复）：SHA-256 `411be9bd9cb84a322fa72b09390b23c2846c6fbb1d466fb496ede05456636fc8`；固件版本页 QEMU 简体 / 繁体 / 英文通过（`0xc1839680`）。
- lens_log v2：研究 EG 与上次相同（`b8d141c0…`），`Z30/CORE.ZMOD` 3224 字节 `5347d3b0…`。
- 构建命令：`python -m z30_extensions full --source Z_30_0120.bin --output OUT/EG209020.BIN`；`python tools/build_af_log.py --source Z_30_0120.bin --output OUT --module lens`。

## 七、2026-11-28 第二轮

- 用户实机 v56：跟不住，像原厂（中心附近近物抢焦点、静止也跳）；要能跟远处小鸟。→ **v57**：跟踪时把原厂 AF 搜索窗口（`0xC18852E4`）缩到模板大小、按住期间继续引导、最小模板 64 px（`docs/af-tracker.md` 第 57 版）。payload 14896 字节 `f0b57d82…`。
- 网络：用户实测 0.96–2 MB/s。实验预设 `net-priority`（不在 full）。
- 镜头：第三份记录（9 mm Viltrox / 16-50 / 50-250）找到驱动命令 0x48（镜头命令码 0xE6）和组包函数 `0x100F7CC4`；研究 EG `--module lens-drive`（`lensdrv_hook`）记录每条驱动命令的参数。
- 构建：v57 `full` `8b322b36…`；v57 + net-priority `dfd18e94…`；lens-drive 研究 EG `b73e863a…` + CORE.ZMOD `02859fd4…`。三者固件版本页 QEMU 通过（简体 / 英文）。

## 八、2026-11-28 第三轮

- 用户 v57：AF-C 刷新慢、易丢、绿框在背景但对焦在前景；网络“好一些”。→ 研究 ZMOD（`--module trk`）录取景 + 跟踪器状态，等用户录制后回放分析。研究 EG `317864a8…`，CORE.ZMOD `d80acd22…`。
- 镜头：命令 0x48 的 params[0] 是绝对目标位置（`docs/lens-focus-lock.md` 末尾），对焦锁 = 在 lensdrv_hook 里钳位。

## 九、2026-11-28 第四轮（v58）

- 用户用 v57 研究 ZMOD 录了 `RC000069`（`research/data/v57/`，`Saved F128 T513 max386ms`），确认 0 = 近、100 = 远，要米；问能不能像 EXPEED 7 那样手动转环时显示 x.x m。
- 录像结论（`docs/af-tracker.md` 第 58 版）：tick 在相机上 5–60 ms、最慢 386 ms（不是 25 ms 一次）；8 像素模板分数差（采样走样）；跟踪器在主体上但选点大多没接管，相机在 7 × 5 窗口里对到下面更近的物体。
- v58：8 像素模板块平均采样；每 tick 时间预算；整画面搜索先 16 像素；附近无可用点时选窗口里离跟踪点最近的点；窗口按主体大小（3 × 3 起）；prev / tmp 放工作区（`WORK_BYTES` 28384），ZMOD 最大模板也是 192 像素；ZMOD 帧头 64 字节（选点次数、IMU 周期、窗口、跳过步骤、tick 数 / 最慢）。payload 13600 字节 `fa421d44…`。
- 构建：产品 `full net-priority` `ccc62587…`；研究 EG 不变 `317864a8…`，CORE.ZMOD 15676 字节 `c7ae422d…`。
- 镜头距离：`0xC28E0BB0` u8，米 = 0.01 × 10^(值 / 40)（16-50 最近 0.24 m、50-250 最近 0.50 m 与规格一致；Viltrox 不报告）。显示可按 battery_percent 的绘制办法做，尚未实现（`docs/lens-focus-lock.md` 末尾）。

## 十、2026-11-28 第五轮（v59）

- 用户 v58 录像 `research/data/v58/RC000136.BIN`（`F150 T1053 max195ms`）：最慢 tick 386 → 195 ms；小主体 2–5 ms 且绿格跟随；大主体仍 20–60 ms → 8 像素模板粗搜索改 16 像素。
- 用户要求：AF-C 跟踪菜单只剩 关闭 / 开启，框组固定 3×3（`af_tracker_ui.py`，存储值 = 行 ^ 1）。
- 新功能 `focus-lock`（`full`）：对焦范围锁（米，每支镜头按序列号）+ 取景距离显示（`docs/lens-focus-lock.md` 末尾）。
- 文档写明 AF-C 跟踪是仿 EXPEED 7 机型无主体跟踪逻辑（`docs/af-tracker.md` 开头）。
- 上游：`main` = `v0.6.0` = 本分支基点，无新提交；`experimental` 有 13 个未进 main 的提交（菜单触摸修复、macOS 构建等），没有合并。
