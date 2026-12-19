# 通过维修会话解锁 Z30 的全部语言列表

我在美国买了一套 Z30。语言菜单里只有英语、西班牙语、法语和葡萄牙语（BR）。我本来想刷个中文固件，翻了下 Z30 原厂 C1.20 版本的固件，发现简体中文和繁体中文都在里面。

## 我改了什么

我一开始以为得改地区码。看了下生成语言菜单的代码，发现相机会先读配置键 `8` 里偏移 `0x10` 的那个字节。如果读到的是 `1`，就直接用完整的语言列表，跳过了按地区筛选的那段代码。

我在 Windows 上通过 USB 把 `key8[0x10]` 从 `0` 改成 `1`。重启以后再进 **Setup Menu → Language**，就能选 **中文（简体）** 了。整个过程没刷固件，[地区码前后读出来都是 `2`](../../docs/ui-qemu.md#美版-z30-原厂语言菜单2026-09-22实机)。

## 怎么用

用到 Git、Windows PowerShell 5.1 和 .NET Framework 4.x 的 x86 编译器 `csc.exe`。四个 DLL 都在 [nikon-firmware-tools](https://github.com/simeonpilgrim/nikon-firmware-tools/tree/de8019ee30db7fe7bc61e520da289078ae82dcaa/PTP%20Tools/NikonCameraControl) 里。从仓库根目录运行下面的命令。

```powershell
git clone "--filter=blob:none" --no-checkout https://github.com/simeonpilgrim/nikon-firmware-tools.git .\build\nikon-firmware-tools
git -C .\build\nikon-firmware-tools checkout de8019ee30db7fe7bc61e520da289078ae82dcaa -- "PTP Tools/NikonCameraControl"
.\research\z30-language\build.ps1 -LibraryDir ".\build\nikon-firmware-tools\PTP Tools\NikonCameraControl"
```

### 先读一下相机里的值

先给相机充满电，关掉 NX Tether、NX Studio 等会占用相机的软件。用 USB 数据线直连电脑，再打开相机。

```powershell
.\build\z30-language\Z30AllLanguageGateWriter-x86.exe --preflight
```

以我这台相机修改前的读数为例，预检结果是这样的。

```text
Camera=Nikon Corporation / Z 30 / V1.20
F001 response=0x2001
key8[0x10]=0x00 region=2 key47-language=22 generation=1
Full key 8: bytes=131068 SHA256=...
Matches observed baseline.
F002 response=0x2001
Preflight complete. No configuration written.
```

`key8[0x10]` 就是全语言开关，`0x00` 是关，`0x01` 是开。上面四个值都跟我这台相机一样，才会显示 `Matches observed baseline.`。

### 打开全语言开关

在相机的「设定菜单 → 固件版本」里确认是原厂 C1.20。我后来装了 WL2.5，电脑上读到的版本号还是 `V1.20`。

预检通过后，把 `Full key 8` 那行 `SHA256=` 后面的 64 个字符复制出来，替换下面的 `<本次预检的键8摘要>`。

**这一步会写入机身配置。** 中途断电可能导致相机无法开机，等程序跑完再关机、拔线。

```powershell
.\build\z30-language\Z30AllLanguageGateWriter-x86.exe "--stock-c120" "--expected-sha256" "<本次预检的键8摘要>" --confirm ENABLE_AND_COMMIT_ALL_LANGUAGE_MENU
```

看到 `Verified across sessions` 后，关机，拔掉 USB 线，再开机选中文。如果发出 `F030` 后没收到回复，相机可能已经保存了，别重复写入。

修改前的配置和暂存后的数据都保存在 `%LOCALAPPDATA%\WonderLantern\Z30-Language` 下。

## USB 发了哪些命令

我用 Windows 的 WPD 接口跟相机通信。`F02E` 负责暂存，我发过去的就一个字节 `01`。这时候读出来已经是 `01` 了，还得再发一次 `F030` 才能保存到机身里。

下面是我当时发的命令。操作码和参数都是十六进制，最后几个 `0` 也要传。

| 步骤 | 操作码 | 参数 1 到 5 | 我的检查结果 |
| --- | --- | --- | --- |
| 进入维修会话 | `94FD` | `F001 0 0 0 0` | 返回 `2001` |
| 读地区和语言 | `94FF` | `F006 0 0 0 0` | 返回 4 字节，前两个字节按十进制读是 `2` 和 `22` |
| 读开关 | `94FF` | `F02D 10 1 0 0` | 返回 `00` |
| 读完整的键 8 | `94FF` | `F02D 0 1FFFC 0 0` | 共 131,068 字节，偏移 `0x10` 与单独读取的值一致，先保存原始数据 |
| 暂存 | `94FE` | `F02E 10 1 0 0` | 数据阶段发送 `01`，返回 `2001`，再读开关为 `01` |
| 检查暂存结果 | `94FF` | `F02D 0 1FFFC 0 0` | 间隔 250 ms 读两次，两个完整块逐字节一致 |
| 保存到机身 | `94FD` | `F030 0 0 0 0` | 不带数据，返回 `2001` |
| 退出会话 | `94FD` | `F002 0 0 0 0` | 返回 `2001` |

我对比了暂存前后的数据。除了我改的 `0x10`，相机还把 `0x1FFF8` 处的 4 字节小端计数器从 `1` 加到了 `2`。发完 `F030`，我退出维修会话再进去读了一遍，整块数据跟暂存时完全一样。

[USB 通信](FiveParameterWpd.cs)和[读写配置](Z30AllLanguageGateWriter.cs)的代码都在这个目录里。
