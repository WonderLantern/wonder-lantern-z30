# 从源码构建 SD 卡补丁文件教程

本教程面向希望直接从 Git 源码（例如拉取最新修复或自行修改代码后）构建 **Nikon Z30 C 1.20** 加载器固件（`EG209020.BIN`）与 SD 卡功能补丁（`Z30/WL.PATCH`）的用户。

> [!IMPORTANT]
> **SD 卡文件系统**：**加载器 v2.3+** 已同时兼容 **exFAT** 和 **FAT32**（在 FAT32 下自动回退读取 `Z30/WL~1.PAT` 或 `Z30/WL.PAT`）。如果相机里仍是旧版 v2.2 加载器，请使用 **exFAT** 格式或先升级到 v2.3 加载器。

---

## 1. 环境准备

1. **安装 Python 3.10 及以上版本**（Windows 建议勾选 *Add Python to PATH*）。
2. **获取源码**并进入仓库根目录：
   ```powershell
   git clone https://github.com/WonderLantern/wonder-lantern-z30.git
   cd wonder-lantern-z30
   ```
3. **安装构建依赖**：
   - **仅命令行（CLI）构建卡文件**：
     ```powershell
     python -m pip install keystone-engine==0.9.2
     ```
     或使用项目可选依赖组：
     ```powershell
     python -m pip install ".[sound]"
     ```
   - **同时需要从源码运行图形界面（GUI）或转换 `.cube` → `.YF4` LUT**：
     ```powershell
     python -m pip install keystone-engine==0.9.2 numpy pywebview
     ```
   - **macOS 补充**：如果运行时提示 `fail to load the dynamic library`，执行：
     ```bash
     brew install keystone
     ln -s "$(brew --prefix keystone)/lib/libkeystone.dylib" "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/keystone/libkeystone.dylib"
     ```
4. **准备原厂固件 `Z_30_0120.bin`**：
   - 将尼康官方 **Z 30 C 1.20** 原始固件 `Z_30_0120.bin`（34,496,798 字节，SHA-256 为 `1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a`）放到仓库根目录。
   - 构建前工具会自动校验大小与 SHA-256，不会修改原厂文件。

---

## 2. 方式 A：命令行（CLI）构建（推荐）

命令行支持直接运行仓库根目录的 `patch.py`（无需安装为包）。输出目录必须是**新的空目录（或不含旧目标文件）**，工具会拒绝覆盖已有产物。

### 场景 1：完整构建「常驻加载器 + SD 卡补丁」（首次安装 / 更新加载器）

当你是**第一次安装**，或者源码里改动了常驻加载器（`src/z30_extensions/features/card/loader.py`）并希望同步更新相机里的底包时，执行：

```powershell
python patch.py full --card --source Z_30_0120.bin --output build\card-kit
```

如果需要和 GUI 一样把扩展菜单放到菜单左侧**第 8 个标签（灯笼图标）**，可以改用 `tools/build_card.py` 并加上 `--menu-tab`：

```powershell
python tools\build_card.py full --menu-tab --source Z_30_0120.bin --output build\card-kit
```

构建完成后，`build\card-kit\` 目录下会生成：

| 文件 | 用途 |
| --- | --- |
| `EG209020.BIN` | 常驻加载器固件，放到 SD 卡根目录，在相机 **设定菜单 → 固件版本** 中刷入一次 |
| `EG209020.json` | 加载器构建报告（含 `resident_id` 与能力表），**请妥善保留**，后续单独编卡补丁时用得到 |
| `Z30\WL.PATCH` | SD 卡功能补丁文件，拷贝到 SD 卡根目录的 `Z30\` 文件夹中 |
| `Z30\WL.PATCH.json` | 功能补丁构建报告（不需要拷到 SD 卡） |

---

### 场景 2：不重刷相机底包，只更新 `Z30/WL.PATCH`

> [!WARNING]
> **注意 `resident_id` 匹配**：`WL.PATCH` 文件头中写入了 `resident_id`。开机时相机的常驻加载器会校验该值——如果不一致，加载器会拒绝加载并在 `Z30/WL.LOG` 记为 `S=05`（`other resident firmware`）。

如果你**不想重刷相机里已有的加载器固件**，按以下步骤生成与旧底包匹配的 `WL.PATCH`：

1. 新建一个输出目录（例如 `build\card-patch-only`）。
2. 将**当初刷进相机的那份旧 `EG209020.BIN` 和 `EG209020.json`** 复制到 `build\card-patch-only\` 中（确保里面没有旧的 `Z30\WL.PATCH`）。
3. 加上 `--patch-only` 执行构建：
   ```powershell
   python patch.py full --card --patch-only --source Z_30_0120.bin --output build\card-patch-only
   ```
   工具会自动读取目录内旧 `EG209020.BIN` 的 `resident_id` 与能力信息，打包出完全兼容旧底包的新版 `build\card-patch-only\Z30\WL.PATCH`。
4. 把生成的 `Z30\WL.PATCH` 覆盖到 SD 卡的 `Z30\WL.PATCH` 即可。

> 如果本次拉取的代码**没有改动**加载器（`loader.py` / 字体等），且你之前刷的就是同版本构建出的加载器，直接指定一个新的空目录加 `--patch-only` 也会按当前代码计算的相同 `resident_id` 打包。如果拿不准，**把当初刷机的 `EG209020.BIN` 放进输出目录再编**是最稳妥的做法。

---

### 场景 3：自定义功能组合

将命令中的 `full` 替换为空格分隔的预设名即可，例如：

```powershell
python patch.py liveview-dual photo-lut portrait-ui aspect-profiles --card --patch-only --source Z_30_0120.bin --output build\card-custom
```

- 省略预设名直接运行会进入交互式编号多选菜单。
- 运行 `python patch.py --help` 可查看全部可用预设。

---

## 3. 方式 B：从源码启动图形界面（GUI）

如果你更习惯界面操作、自动检测 SD 卡里的旧加载器版本，或需要一键写卡与转换 LUT，可以直接运行：

```powershell
python patch_gui.py
```

1. 选择 `Z_30_0120.bin` 等待 SHA-256 校验通过。
2. 插入相机的 SD 卡，程序会自动识别卡内 `Z30/WL.LOG` 记录的加载器版本与兼容性。
3. 勾选 `full` 或需要的功能，点击打包 / 写入卡文件即可（默认自带第 8 个菜单标签）。

---

## 4. 拷贝到 SD 卡与上机验证

1. **如需刷入/更新加载器固件**：
   - 将 `EG209020.BIN` 复制到 SD 卡根目录。
   - 装卡开机 → **设定菜单 → 固件版本 → 更新**，等待升级完成并关机。
   - **删除** SD 卡根目录的 `EG209020.BIN`。
2. **写入功能卡文件**：
   - 将 `Z30\WL.PATCH` 拷贝到 SD 卡，目录结构如下：
     ```text
     SD 卡根目录/
     └─ Z30/
        ├─ WL.PATCH        ← 功能补丁（本次构建产物）
        ├─ WL.CFG          ← 机内扩展设置（相机自动生成）
        ├─ WL.LOG          ← 加载日志（相机每次开机自动写入）
        └─ LUT/
           ├─ LUT01.YF4    ← 可选：照片 3D LUT（1..16 号槽位）
           └─ ...
     ```
3. **验证是否生效**：
   - 开机进入实时取景约 0.5–1 秒后，屏幕上沿会出现一个小的白色对勾徽标（约 1.2 秒后自动消失）。
   - 把卡插回电脑查看 `Z30\WL.LOG`：
     - `S=01`：加载成功。
     - `S=05`：`resident_id` 与相机加载器不匹配（请按场景 1 重刷底包，或按场景 2 放入旧 `EG209020.BIN` 重编 `WL.PATCH`）。
     - `S=0D`：当前卡文件需要更新版本的常驻加载器，请按场景 1 重刷一次 `EG209020.BIN`。

---

## 5. 常见问题：更新版本后需要重新转换 `.YF4` LUT 文件吗？

**不需要重新转换也能直接正常使用**，但有一种情况建议重转：

- **直接沿用旧 `.YF4`**：
  - `.YF4` 二进制布局（512 字节 `ZYF4` 文件头 + 64 MiB 预展开 3D LUT 数据，`MP01`/`HS01` 偏移）完全向后兼容。
  - 新增的 **Photo LUT 强度控制**、**i 菜单双行快捷条与 16 槽位图标** 都是机内运行时逻辑，**不依赖**修改 `.YF4` 文件。
  - 拍摄直出的 JPEG 查表结果与是否重转无关，成片完全一致。
- **建议重转的情况**：
  - 新版工具改进了 **MIPU + HS01 联合实时取景预览拟合**（重点改善了**通道混合器黑白 LUT** 和**安全 CMAT 系数**）。
  - 如果你之前转换的 `.YF4` 中有**黑白胶片/通道混合器风格 LUT**、或者**取景器实时预览与直出成片偏色较明显**，以及更早期的不带 `HS01` 块的老 `.YF4`，用新版转换工具重新从 `.cube` 生成一次 `.YF4` 会更新 512 字节头部的预览参数，**实时取景预览会更贴近直出成片**。
