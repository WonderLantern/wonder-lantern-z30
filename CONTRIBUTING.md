# 贡献者开发文档

**简体中文** · [English](CONTRIBUTING.en.md)

本文面向想修改或新增功能的开发者。使用说明见[功能与使用说明](docs/features.md)。

## 提交改动的流程

1. **先沟通。** 修 bug、改文档可以直接提 PR。新功能、改菜单布局或较大的重构，请先开 issue 说明要解决什么问题，避免做完才发现方向不合适或有人在做。
2. **建分支。** Fork 仓库，从最新的 `main` 建分支，一个 PR 只做一件事。
3. **自查。** 运行 `python tools/lint.py` 和相关的[单元测试](#单元测试)；要刷进相机的改动还要做[交付前检查](#交付前检查)。
4. **提 PR。** 目标分支是 `main`，按模板写明改了什么、怎么测的、哪些没验证。没有相机也可以提，注明“未实机验证”即可。没做完的先开草稿 PR。
5. **CI 与审查。** CI 会运行 lint 和全部单元测试；第一次贡献时，可能要等维护者批准才会开始。CI 通过、维护者审查后合并。这是业余维护的项目，不承诺回复时间；久未回复可以在 PR 里留言提醒。

安全问题不要提公开 PR 或 issue，见 [SECURITY.md](SECURITY.md)。参与即表示遵守[行为准则](CODE_OF_CONDUCT.md)。

## 基本原则

1. **升级路径必须可用。** 每个要刷进相机的 EG（整包构建，或 SD 卡加载的常驻 EG）都必须仍能进入 **设定菜单 → 固件版本** 并正常升级，这是换掉它的唯一途径。凡是改动原厂共享数据（字体、样式、菜单表）的功能，都要先跑[交付前检查](#交付前检查)。只换 SD 卡文件（`Z30/WL.PATCH`）的测试不需要这项检查：拔卡或换文件就能恢复。
2. **补丁只针对原厂字节。** 每处修改都带原字节；原字节不符就拒绝构建。不改动原厂数据本体：需要改的表先复制到尾部，再把引用重定向过去。
3. **不分发原厂内容。** 仓库和发布包里不放原厂固件、解码后的模块、生成的 EG 或原厂字形位图。需要原厂数据时，在构建时从用户提供的固件读取。
4. **证据分开记录。** 区分离线检查、QEMU 检查和实机反馈；文档只写有证据的结论，没验证的就写“未验证”。

## 开发环境

```powershell
python -m pip install -e '.[sound,verify]'
```

- **Python 3.10+。** `sound` 安装 Keystone（汇编补丁代码），`verify` 安装 Unicorn（执行原厂与补丁指令的测试）。
- **原厂固件。** 把未修改的 `Z_30_0120.bin` 放在仓库根目录（已被 `.gitignore` 忽略），依赖固件的测试和工具会自动使用它；没有它时这些测试会跳过。
- **QEMU（可选）。** 把 [z30-qemu](https://github.com/WonderLantern/z30-qemu)（基于 WonderLantern/z7-qemu 的 Z30 模拟机）克隆到本仓库旁边（`../z30-qemu`），按它的 README 构建，并把解码后的原厂模块放到 `../z30-qemu/.local/firmware/eg2090_0120a0.bi`。QEMU 工具在 Linux 或 WSL 中用 `python3` 运行，传 `--qemu-root ../z30-qemu`。SD 卡加载的常驻 EG 约 37 MB，超出了模拟机原来 `0x2200000` 的 ROM 区；模拟机的 ROM 区要和真机 EG bank 一样大（`0x2940000`，`nikon-z30.c` 与 `nikon-z30-display.c`），否则写入镜像时报 `E14`。
- **补字字体（只在增加中文标签时需要）。** `python -m pip install fonttools`，再把 [noto-cjk](https://github.com/notofonts/noto-cjk) 的 `Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf`、`Sans/OTF/TraditionalChinese/NotoSansCJKtc-Regular.otf` 和 `Sans/Mono/NotoSansMonoCJKsc-Regular.otf` 下载到 `build/fonts/noto-cjk/`。
- **C 载荷编译器（只在改 `modules/gyro_evr/`、`modules/imu_embedding/` 的内置模块时需要）。** arm-none-eabi-gcc 13.2.1：Debian / Ubuntu 的 `gcc-arm-none-eabi` 软件包 `15:13.2.rel1-2`，或 Arm GNU Toolchain 13.2.Rel1（macOS arm64 用 `darwin-arm64` 版，2026-11-21 确认能逐字节复现已提交的载荷）。用 `tools/build_gyro_evr.py`、`tools/build_imu_embedding.py` 生成，`--check` 核对。普通构建不需要编译器。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `patch.py`、`patch_gui.py` | 从源码直接运行命令行或图形界面 |
| `src/z30_extensions/cli.py`、`gui.py` | 命令行与图形界面；预设列表来自 `build.py` |
| `src/z30_extensions/build.py` | `PRESETS`、`FEATURE_ORDER`、预设展开与功能组合 |
| `src/z30_extensions/container.py` | 校验并解码 `Z_30_0120.bin`，提取 EG 模块 |
| `src/z30_extensions/plan.py`、`patch.py` | 补丁计划（尾部分配、原字节校验）与应用、CRC 重建、报告 |
| `src/z30_extensions/card.py` | SD 卡加载：常驻 EG、多基址链接与重定位、`WL.PATCH` 格式、参考加载器 |
| `src/z30_extensions/features/card/loader.py` | 常驻加载器（Thumb，IMU 任务触发） |
| `src/z30_extensions/features/research/mmu_probe.py` | 研究用 ZMOD：读取 MMU 设置并测试代码区能否写入 |
| `src/z30_extensions/assembly.py` | Keystone 汇编、预汇编缓存和常用指令片段 |
| `src/z30_extensions/platform/z30_120.py` | 原厂模块身份、地址映射（`StockImage`） |
| `src/z30_extensions/platform/fonts.py` | 原厂字体格式：字符表、字形索引、轮廓编解码、字体重建 |
| `src/z30_extensions/features/` | 各功能实现，按子系统分包：`menu/`（扩展菜单框架 `framework.py`/`ui.py`、文字 `text.py`、补字 `cjk_fonts.py`、页面与状态布局 `layout.py`、文字槽 `slots.py`；`tab.py` 是可选的菜单左侧第 8 个标签，它从图像 ID `0x15E6` 起加了自己的图标，再加图像请接在后面）、`card/`（常驻加载器 `loader.py`、固件版本页项目名 `firmware_banner.py`、卡文件的取景就绪提示 `ready_banner*.py`）、`sound/`（可选的快门声音）、`photo/`、`video/`、`liveview/`、`connect/`、`aspect/`、`portrait/`、`nef/`、`gyro/`、`tracking3d/`（各项功能及其菜单页）、`modules/`（研究用 SD 模块宿主与钩子）、`lut/` 和 `research/`（研究页面与探针） |
| `src/z30_extensions/host/` | 相机代码的主机参考实现（日期水印像素、3D LUT） |
| `tests/` | 单元测试（`unittest`） |
| `frontend/` | 图形界面窗口页面的前端源码（React + TypeScript）；`npm run build` 产出单文件 `page.html`，复制到 `src/wl_builder/` 打包 |
| `tools/` | 研究与验证工具（前缀约定见 [tools/README.md](tools/README.md)）：`inspect_*`、`probe_*` 用于分析，`verify_*` 用于检查，`build_*` 用于生成数据和发布 |
| `docs/` | 各功能的设计、证据与验证记录（以中文为主）；版本化研究稿归档在 `docs/research/` |
| `examples/modules/` | SD 模块接口头文件（研究用） |
| `modules/` | 需要交叉编译的功能 C 载荷：各子目录含位置无关 Thumb 源码、`build.sh`（个别为 `build.py`）与 `module.ld`，需 arm-none-eabi-gcc |
| `mods/` | 跨机型 Mod 的 C 源码（实验性，暂停开发）：每个 Mod 一个目录，由 `tools/build_mod.py` 编成卡上的 `Z30/MODS/*.PAT`，SDK 在 `sdk/` |

`build/`、`output/`、`analysis/`、`dist/` 用于存放本地产物，都已被 Git 忽略。

## 补丁是怎么写的

每个功能是 `features/` 某个子包里的一个模块，提供 `add(plan, ...)`。`Plan` 封装了原厂镜像和追加在模块末尾的“尾部”：

```python
from ..assembly import assemble, constant, invoke

def add(plan):
    code = plan.alloc(bytes(64))                     # 在尾部预留空间，返回运行地址
    plan.put(code, assemble(f'''
        push {{r4,lr}}; {constant('r0', 0x1400)} {invoke(0x10465984)}
        pop {{r4,pc}};
    ''', code, 64))                                  # Thumb 汇编，不得超出预留容量
    plan.edit(SITE, new_bytes, 'my-feature-hook',
              expected=STOCK_BYTES)                  # 原厂位置的等长替换，原字节必须一致
    plan.features['my_feature'] = dict(hook=hex(code))  # 写入 JSON 报告
```

- **地址：** 都是运行时地址。ROM 从 `0x10020000` 开始；初始化数据区映射在 `0xC1800000` 起，`StockImage` 会换算到文件偏移。读原厂内容用 `plan.image.read(address, size)` 和 `plan.image.words(address, count)`。
- **跳转：** 挂钩原厂代码时用 `assembly.jump(site, target, length)` 生成长跳转。被覆盖的指令要在补丁里重新执行，再跳回原处。
- **原厂数据表：** 不要直接改。先复制到尾部，再把引用它的字面量改过去。改之前要找全所有引用，例子见 `features/menu/cjk_fonts.py`：字体指针表和大小表是两张表，只复制一张会让原厂语言页卡死。
- **跨任务的 RAM 标志字：** 钩子靠 RAM 里开机为 0 的字判断是否休眠。页 0 菜单记录 `0xC1832D24` 起的这类字已经全部分配（分配表见[陀螺仪电子防抖](docs/gyro-evr.md#内部接口)），新功能要另找经过验证的空闲 RAM。只需要知道原厂状态时，可以像 `imu-embedding` 那样在已有钩子里轮询原厂自己维护的结构，不加新钩子（例子：[录像文件写入的上层调用链](docs/video-rotation.md#录像文件写入的上层调用链)）。
- **汇编缓存：** `assemble()` 先查 `asm_cache.gz`，没命中才调用 Keystone。Windows 发布包已改为内置 Keystone，不再使用缓存。
- **自己的图像数据要 256 字节对齐。** 交给原厂渲染器的像素缓冲没对齐时，相机上什么也画不出来，但 QEMU 不检查、照常显示。卡文件的 tail 总在 64 KiB 边界上，所以 tail 内偏移对齐即可（见[取景就绪提示](docs/ready-banner.md#图像要对齐2026-11-25实机确认)）。

### SD 卡构建的额外要求

`card.build_card` 用 `Plan(card=True, tail_base=…)` 把尾部链接到 `0x20000000` 等三个基址，相互比对后推导重定位，再由加载器放进 RAM（[说明](docs/card-loader.md)）。功能代码要同时满足：

- **地址只能线性依赖尾部基址。** 用 `plan.alloc` 返回的地址、`constant()`（MOVW/MOVT）和 32 位字面量都可以；对尾部地址做移位、截断等非线性运算时，构建会报“address dependence is neither ABS32 nor MOVT”。不要写死尾部地址，也不要假设尾部紧跟在原厂镜像之后（`liveview_dual` 和 `liveview_full_info` 为此接受 `tail_base`）。
- **edits 只能落在可写区。** 相机上只有 EG 的 `0x10000000..0x106FFFFF` 是 DRAM 副本，另外 scatter 数据开机后在 RAM `0xC1800000..`；`0x10700000` 之后的表、菜单记录等都写不进去，`card.runtime_address` 会拒绝。遇到这种表，在 `getattr(plan, 'card', False)` 分支里用 `plan.copy_table` 复制一份改好的副本，再改可写区里引用它的那个指针。例子：`features/connect/wifi_5ghz.py`、`features/video/bitrate.py`、`shutter_sound.seed_record`。普通整包构建不走这个分支，产物保持不变。
- **开机就读的数据要放常驻 EG。** 加载器在开机约 0.5 秒后才运行，例如 CJK 字体表就在常驻 EG 里（`cjk_fonts.add(..., common=True)`），卡构建通过 `plan.resident` 引用它。
- **主 RAM 与加载时初始化。** `plan.ram_edit(address, replacement, expected, name)` 可改 `0xC1800000..0xC79FFFFF` 的主 RAM（scatter、bss、堆），加载器先核对 `expected`。`plan.on_load(function)` 登记加载完成后调用一次的函数 `f(info, tail_base, tail_size)`，返回 1 表示成功。两者只用于卡构建，接口细节见[说明](docs/card-loader.md#功能代码可用的接口)。
- **不要依赖最新加载器。** 卡文件按相机上已刷的常驻 EG 构建（`--patch-only`），它的 `capabilities` 决定能用哪些段和范围。需要新能力时，在 `features/card/loader.py` 加新的段类型并标为 REQUIRED，旧加载器会明确拒绝（`S=0D`），不会误加载；纯附加信息用可选段。
- `full` 的卡构建由 `tests/test_card.py` 和 `tests/test_card_loader.py` 覆盖；新功能进入 `full` 后自动受检。

## 新增功能或预设

1. 在 `src/z30_extensions/features/` 下对应的子包里写实现，并在 `build.py` 的 `build()` 里按顺序调用。
2. 公开预设：同时加入 `PRESETS` 和 `FEATURE_ORDER`。`FULL_FEATURES` 目前就等于 `FEATURE_ORDER`，所以新功能会自动进入 `full`。如果要做成不在 `full` 里的可选预设，就把 `FULL_FEATURES` 改成显式列表；图形界面只显示 `full` 及其包含的功能，不在 `full` 里的预设只能用命令行。有菜单页的功能，要加入 `build.py` 的 `MENU_FEATURES`，构建时会自动带上菜单框架（`features/menu/framework.py`）。
3. 命令行菜单和图形界面直接读取 `PRESETS`，但 `tests/test_presets.py` 里的编号与组合预期要更新。
4. 为新代码写单元测试。能用 Unicorn 执行的补丁代码，尽量执行一遍（参考 `tests/test_ui_text.py`）。
5. 在 `docs/` 写专题文档，写明挂点、证据和未验证范围，并更新 `docs/features.md`、`docs/features.en.md` 的功能表和两份 README 的功能列表。
6. 如果新文件采用 Wonder Lantern Community License，并列入 `THIRD_PARTY_NOTICES.md`；其他新文件默认 MIT。每个源文件开头都要有 SPDX、版权和仓库地址三行（`tests/test_license_headers.py` 会检查前两项）；移植的代码保留原作者的版权行。

## 菜单文字与中文字库

- **标签与翻译：** 菜单标签通过 `ui_text.TextResources.alloc('English text')` 分配；中文翻译写在 `ui_text.TRANSLATIONS`，每条最多 24 个 UTF-16 码元。
- **原厂字体：** 原厂中文字体（简体字体 2、繁体字体 0）只含菜单用字，各约 720 个汉字。`platform/z30_120_extra_glyphs.json` 里有全部可打印 ASCII、标签需要的缺字，以及常用字集：简体 GB2312 一级字，繁体 Big5 常用字，共约 7700 个字形。普通整包构建只补 ASCII 和标签用字（`cjk_fonts.label_chars`）；SD 卡加载的常驻 EG 用 `common=True` 全部补上，这样新标签通常不用重刷 EG。
- **多个索引区间：** 字形索引区间内的偏移是 16 位，`extend_font` 会把新字形按 64 KiB 分成多个区间。
- **缺字检查：** `check_glyphs()` 在构建时检查每个标签，用到字体里没有的字就报错。新增标签缺字时，运行：

  ```powershell
  python tools/build_cjk_glyphs.py --firmware Z_30_0120.bin --write
  ```

  它会从 Noto 字体转换缺的字和常用字集，并更新 JSON（约 5.6 MB）。这份 JSON 要和代码一起提交。新字不在常用字集里时，SD 卡加载的常驻 EG 会随之改变，需要重刷。
- **查询与预览：** `tools/font_coverage.py 某词` 查原厂字体缺哪些字；`tools/render_stock_glyphs.py --fill-from <Noto OTF> 文字 -o out.png` 预览原厂字和补字混排的效果。
- **格式细节：** 字体格式和相关证据见 [UI 验证记录](docs/ui-qemu.md)。

## 测试

### Lint 与格式检查

```powershell
python -m pip install -e '.[dev]'
python tools/lint.py          # 与 CI 相同的检查
python tools/lint.py --fix    # 自动修复，并格式化新文件
```

- **Lint**（`ruff check`）检查全部 Python 文件：语法（按 Python 3.10）、未定义的名字、未使用的导入等。规则在 `pyproject.toml` 的 `[tool.ruff]`。
- **格式**（`ruff format`）只检查引入该检查之后新增的 `.py` 文件（基准提交是 `tools/lint.py` 的 `FORMAT_BASE`）。旧文件保持原排版，请不要顺手整篇重排。
- 有意保留的写法（例如供其他文件导入的名字）在行尾加 `# noqa: <规则>`。
- C 代码不检查：内置载荷要能逐字节复现。

### 单元测试

```powershell
python tools/run_tests.py test_presets test_ui_text   # 只跑相关模块，日常改动用这个
python tools/run_tests.py                             # 全部，与 CI 相同
```

- 根目录没有原厂固件时，依赖固件的测试会跳过。
- 没装 Unicorn 时，执行指令的测试会跳过。
- 提 PR 前跑与改动相关的模块即可，全部测试由 CI 运行，通过后才能合并。

需要挑快速集、看各模块耗时或对比基线（`tests/regress_baseline.json`，有新失败时退出码为 1）时，用回归工具：

```powershell
python tools/regress.py --fast    # 快速集，约 1 分钟内
python tools/regress.py           # 全量（含整机 Unicorn 慢模块）
python tools/regress.py -k imenu --times -v   # 只跑名字含 imenu 的模块，打印耗时与失败堆栈
```

慢模块列表在 `tools/regress.py` 的 `SLOW` 中（并行时单模块 > 约 25 秒），大改后用 `--times` 重新测量。

### 静态检查与覆盖率

```powershell
python -m pip install -e '.[dev]'
python -m ruff check .
python -m coverage run -m unittest discover -s tests   # 串行全量，含固件相关测试
python -m coverage report
```

- ruff 只保留正确性规则（pyflakes、裸 except 等）；分号连写、lambda 赋值等仓库既有写法在 `pyproject.toml` 中显式豁免，根目录 `research/` 整体排除（不影响 `src/` 下的 `features/research` 产品包）。
- black 已配置（120 列、保留单引号），但全量格式化不适合本仓库（会重排约 600 个文件、拆掉工具脚本的分号风格），只建议对个别新写的纯 Python 模块单独使用。
- CI 并在 `.github/workflows/release.yml` 里（发布 Release 或在 Actions 手动触发时运行）：单元测试在 Windows 上分 3 片并行，同一提交已通过则跳过；没有按 push 触发的日常 CI。CI 没有原厂固件、GCC 和 capstone，相关测试自动跳过。

### 前端界面

窗口页面的源码在 `frontend/`（React + TypeScript，需要 Node 22+）：

```powershell
cd frontend
npm ci
npx vitest run --coverage      # 单元测试，行/分支覆盖率不低于 80%
npx eslint . --max-warnings 0  # 静态检查
npm run build                  # 产出 frontend/dist/page.html
npx playwright test            # e2e 直接打开构建产物，改过源码要先 build
```

- `tests/test_frontend_artifact.py` 对构建产物做静态检查（生成器标记、无外部地址、大小上限），产物缺失时跳过。
- 改动提交前，把新的 `frontend/dist/page.html` 复制为 `src/wl_builder/page.html` 一起提交——打包（PyInstaller 与 wheel）读取的是后者。

### QEMU 检查

在 WSL 中运行，`--image`/`--report` 指向构建产物。常用的几个：

| 工具 | 检查内容 |
| --- | --- |
| `verify_firmware_update_qemu.py --expect-page 0xc1839680` | 能打开与原厂相同的“固件版本”页 |
| `probe_language_page_qemu.py --region N --scroll 35` | 语言页在指定地区码下的完整列表能打开和滚动 |
| `verify_ui_qemu.py` | 自定义菜单、中文显示、返回与首次进入 |
| `verify_<功能>_qemu.py` | 各功能菜单流程（日期水印、码率、画幅、斑马纹等） |

注意 QEMU 的局限：
- **地区码：** 模拟机默认是无效值 `0xFF`，语言页只显示 English。要用 `--region` 指定 0–12 才能覆盖真实的语言列表（地区 9 是中文简繁，地区 5、6、7、12 是含中文的长列表）。
- **SD 卡：** 模拟机不挂载虚拟 SD 卡，升级本身只能在相机上验证。
- **启动方式：** QEMU 是辅助启动，不能代替真实开机、录制、SD/USB 等实机测试。
- **`--observe-fonts`：** 当前 `probe_language_page_qemu.py --observe-fonts` 在原厂固件上也会报 `Guest stopped unexpectedly: T02`，不能作为判据；检查语言页时用 `--region N --scroll 35`。

### 交付前检查

把要刷进相机的 EG（整包构建或常驻 EG）交给他人上机之前：

1. 全部单元测试通过。
2. 构建输出到新的 `output/<名称>/` 目录（程序不会自己建目录，也不覆盖已有文件），并记下 SHA-256，供对方核对。
3. `verify_firmware_update_qemu.py` 在简体、繁体、英文三种语言下都打开原厂固件版本页。
4. 改动涉及原厂共享数据（字体、样式、菜单）时，用多个地区码检查语言页，并跑受影响的菜单验证。
5. 实机清单的第一项永远是：能进入固件版本页并正常升级。

只交付新的 `WL.PATCH`（常驻 EG 不变）时：

1. 全部单元测试通过，`tools/build_card.py --patch-only` 在已刷 EG 的输出目录里生成成功（按已刷常驻 EG 的能力和字体检查通过）。
2. 实机清单：放入卡文件后 `Z30/WL.LOG` 为 `S=01`，相关功能正常；拔卡恢复原厂。

## 实机记录

- 实机结果写进对应专题文档，注明日期、构建（目录名或 SHA-256）和具体现象。
- 用户反馈的问题，先尝试在 QEMU 中复现，再修复。修复后重新走一遍交付前检查。
- 有问题的构建目录改名标记（例如 `-BAD-...`），避免被再次拿去测试。

## 文档、许可与提交

- **文档：** 专题文档以中文为主，两份 README 内容保持一致。
- **提交信息：** 用英文祈使句作标题，例如 `Add missing CJK and ASCII glyphs to the stock UI fonts`，正文说明原因与证据。每个提交只做一件事。
- **不要提交：** 原厂固件、生成的 BIN/EG、`asm_cache.gz`、Noto 字体文件或私人测试素材，`.gitignore` 已覆盖这些类型。
- **第三方素材：** 引入新的第三方代码、字体或数据时，必须在 `THIRD_PARTY_NOTICES.md` 写明来源和许可证，并把许可证全文放进 `licenses/`。

## 发布

Windows 发布包内置 Keystone。图形界面分两层：

- **构建器窗口** `src/wl_builder/`（`app.py` + `page.html`，pywebview）：不导入 `z30_extensions`，负责选择代码版本、从 GitHub 或大陆镜像（`repo.py`，经 `info/refs` 列标签、下载提交的 zip）拉取代码，并在工作进程（`worker.py`，打包程序用 `--wl-worker` 启动自身）里运行所选版本的代码。默认只允许最新的 `vX.Y.Z` 标签，高级模式可选任意标签/分支/提交/本地源码。窗口页面的源码在 `frontend/`，`npm run build` 产出单文件页面，提交前复制为 `src/wl_builder/page.html`（见[前端界面](#前端界面)）。
- **每个版本自己的构建后端** `src/z30_extensions/gui.py` 的 `Api`：窗口按方法名调用它，所以要保持方法名与参数兼容（多余的尾部参数会被自动裁掉）；需要新窗口才能用的改动，提高 `gui.MIN_BUILDER` 和 `wl_builder.PROTOCOL`。两侧的方法名与返回结构以前端 `frontend/src/bridge/types.ts` 为准（从 `app.py` 手工转写的 TypeScript 类型，改接口时同步）。

```powershell
python -m pip install '.[gui-exe]'
python tools/build_gui_exe.py
```

- **打包：** `build_gui_exe.py` 生成 `dist/WonderLanternZ30-windows-x64.zip`，附带全部许可证文本，包括 MIT、Wonder Lantern Community License、OFL、Python、PyInstaller、Keystone、pywebview 和 pythonnet。
- **版本号：** 两条独立的版本线。构建器是 `wl_builder.VERSION`，在 GitHub 上以 `builder-vX.Y.Z` 发布；固件代码是 `vX.Y.Z`，只打标签、不建 Release，构建器按标签列出并下载，更新说明写在标签信息里。`build_gui_exe.py` 用 `--builder-version` 和 `--version` 分别指定两者，都不加时用当前 git 短提交号，有未提交改动时加 `+`。每个卡文件的状态页“版本”显示“月-日 v0.9.0”（日期是打包卡文件当天）；分支、提交和源码打包的显示短提交号。
- **自检：** `WonderLanternZ30.exe --selftest Z_30_0120.bin <空文件夹>` 不开窗口打包加载器 EG 和 `full` 卡文件，再经工作进程跑一次内置代码，结果写入 `selftest.json`。
- **发布步骤：**
  1. 改了构建器就提高 `wl_builder.VERSION`，推送 main，在 Actions 里手动运行 Release build（标签留空）试构建。
  2. 通过后在同一提交上推送固件标签 `vX.Y.Z`（带更新说明），再推送 `builder-vX.Y.Z`。固件标签一推送，用户的构建器就会提示新版本。只更新固件时到此为止，不用发 Release。
  3. 构建器有更新时，用 `builder-vX.Y.Z` 发布 Release。
- **自动构建：** `.github/workflows/release.yml` 在发布 Release 后为 Windows 和 macOS 打包（Linux 暂停：打包程序的自检只在 CI 上报 `KsError(512)`，别处无法复现），运行自检并核对加载器 EG 与源码构建的相同，再上传程序并在发布说明末尾追加（重跑时替换）下载表。单元测试在 Windows 上分 3 份并行；同一提交已有通过的运行时跳过。手动运行时填 `builder-v` 标签即上传（Release 不存在时新建草稿），留空只生成 Actions 构件。
- **界面预览：** 在 `frontend/` 里 `npm run build` 后，用浏览器打开 `frontend/dist/page.html#mock`，会用假数据显示布局（不带 `#mock` 时页面只等待真正的 pywebview 接口，避免窗口启动慢时误用假数据）。
- **缓存：** 下载的代码在 `%LOCALAPPDATA%\WonderLanternZ30\sources\<提交>`（保留最近 4 个），工作进程日志在同目录 `worker.log`。
