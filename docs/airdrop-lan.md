# Z30 隔空投送实验版（AirDrop LAN）

无需电脑转发的独立开发分支见 [原生 AWDL 开发与 USB 实测](airdrop-awdl.md)。本文仅描述 LAN 构建。

适用机型为 Nikon Z30 C 1.20，构建标记为 `airdrop-lan1`。保留 Quick Share，在回放 i 菜单底部增加 **AirDrop (LAN)**。每次主动选择后只发送一张 JPG。默认构建不启用这一功能。

**目前需要可达的 AirDrop 服务。** 相机负责选片、TLS、请求接收和上传。相机端沿用原厂 IPv4 Wi-Fi 接口，尚无 AWDL、IPv6 或附近设备搜索。接收端只有 AWDL 地址时，可以用另一台具有相应接口的电脑转发 TCP。转发程序不终止相机的 TLS 连接，也不保存图片。仅将 iPhone 和相机连到同一路由器，不能保证能访问系统隔空投送服务。

目前只验证了本机模拟接收端。尚未在 Z30、Mac 或 iPhone 上完成真实互通。接收方若要求联系人凭证或隔空投送代码，本版无法处理。没有测速结论。

## 准备卡上的文件

- 先核对相机常驻版本与构建报告 `resident_id`，备份卡上原有 `Z30/WL.PATCH` 和 `Z30/WL.PAT`。只使用与常驻 ID 匹配的卡补丁。保留原有 `PHONE.TXT`，它只供 Quick Share 使用。
- `Z30/LINUX/WIFI.CONF` 沿用自由 Wi-Fi 配置，第一行是网络名，第二行是密码，使用纯文本。需要一个相机能连通的可信网络。
- `Z30/LINUX/AIRDROP.BIN` 由下文的 `pair` 生成，内含客户端私钥、随机种子和指定接收端的公钥。保存在该子目录，勿放到 `Z30/` 顶层或上传。切换接收端时重新生成。工具拒绝覆盖已有输出。
- 仅更新卡上的 `Z30/WL.PATCH` 和兼容别名 `Z30/WL.PAT`。两者内容相同。无需更新常驻固件。回退时关机后恢复原来的两个文件，首次增加的文件则移出卡。配对文件不再使用时单独移除。

## 向接收端发一张照片

下面用另一台 Mac 作转发机，假设它在相机所在局域网的地址为 `192.168.1.2`，相机为 `192.168.1.3`。可以在路由器 DHCP 租约中核对地址。示例接收端地址和端口都要换成实际发现的值。运行目录下应有 `tools/airdrop_peer.py`。使用 Python 3.10 以上，`zeroconf` 仅用于搜索。

1. 在目标设备开启隔空投送接收，允许此次非联系人投送。在转发机上搜索。没有发现结果时先确认该机有可用的 `awdl0` 接口，接收端处于可发现状态。普通 Windows Wi-Fi 接口无法代替它。

   ```sh
   python3 -m pip install cryptography zeroconf
   python3 tools/airdrop_peer.py browse --interface awdl0
   python3 tools/airdrop_peer.py inspect fe80::1%awdl0 8770
   ```

2. `inspect` 只握手并显示证书指纹。首次看到的指纹本身不能证明对端身份。确认接收端和指纹后，用实际的 64 位十六进制 SHA-256 值替换 `HEX`。将输出的 `AIRDROP.BIN` 复制到卡的 `Z30/LINUX/`。

   ```sh
   python3 tools/airdrop_peer.py pair fe80::1%awdl0 8770 --sha256 HEX --via 192.168.1.2:5056
   ```

3. 在转发机上运行以下命令。它只接受指定来源的一个连接，等候连接最多 180 秒。每次发送前重新启动。接收端的 AWDL 地址或端口更新后，修改这里的目标值即可。若密钥变化，需重新核对并配对。

   ```sh
   python3 tools/airdrop_peer.py proxy fe80::1%awdl0 8770 --listen 192.168.1.2:5056 --camera 192.168.1.3
   ```

   若已有直接可达的 IPv4 AirDrop 服务，在 `inspect` 和 `pair` 中直接指定该服务的地址和端口，省略 `--via`，跳过转发步骤。这里需要接收端支持同一套 HTTPS 协议。

4. 相机原厂无线传输空闲时，在回放里选中照片，按 **i → AirDrop (LAN)**。回放 NEF+JPG 时发对应 JPG，纯 NEF 或视频不会改发别的照片。也可以到扩展菜单的 **Quick Share / AirDrop → AirDrop newest** 发送最新一张 JPG。列表中的 Phone 仅控制 Quick Share。
5. 在目标设备确认接收。相机上进入同一扩展页，按 **Result → OK** 刷新进度。以最终文件可打开且 SHA-256 与卡上原件相同为验收条件。

| 相机显示 | 含义 |
| --- | --- |
| `Check AIRDROP.BIN` | 配置缺失、长度错误或版本不匹配，未连接网络 |
| `Fail: radio in use` | 原厂无线正在使用，未抢占 |
| `Fail: WIFI` / `Fail: connect` | 核对网络配置、目标地址、转发监听及来源限制 |
| `AirDrop TLS err N` | 握手或对端密钥校验失败，未上传。先核对目标设备 |
| `Wait for accept` | 已进入询问阶段，等候对端响应 |
| `Ask HTTP N` / `No acceptance` | 接收请求未获有效 200 确认，未上传 |
| `Sending KiB N` | 相机读取的文件量，不代表对端已经收到 |
| `No upload reply` / `Upload HTTP N` | 上传未获得成功确认，重试前查看对端是否已有副本 |
| `OK: AirDrop HTTP 200` | 已收到上传成功响应，仍需核对保存或导入结果 |

## 开发与复核

材料中的 D36 包含实测记录、设计说明和相对于另一仓库的差异文件，缺少对应的 Z fc 基线。Z fc → Mac 的单图记录只说明该机型与接收端的试验结果。这里重新实现了单文件发送，未使用 Z fc 的地址或改写无线芯片。参考交接包内的 D16 批量归档报告、D33 分块说明、[OpenDrop 请求字段](https://github.com/seemoo-lab/opendrop/blob/master/opendrop/client.py)及 [Apple 隔空投送的连接方式](https://support.apple.com/guide/security/airdrop-security-sec2261183f4/web)。

- `modules/tcp_test/airdrop.c` 产生二进制 plist 与 gzip 包裹的 POSIX odc CPIO，32 KiB stored DEFLATE 块，8 KiB 读卡缓冲。只有 `/Ask` 成功才发送 `/Upload`，其 `TotalBytes` 与 `Content-Length` 均为完整 gzip 长度。编码器可识别 NEF、MOV、MP4，菜单目前只接 JPG。
- `airdrop_tls.c` 通过 BearSSL 进行 TLS 1.2 公钥固定和可选客户端证书认证，复用单个连接。接收端公钥限 P-256 或 RSA 2048/3072/4096、指数 65537。相机没有经过验证的硬件随机源，使用配对时的随机种子与运行期计时样本。该实现仍属研究用途。
- `tcp_test.c` 复用回放、读卡、后台任务、防休眠及忙状态。与 Quick Share 共用同一块工作区。后续实现原生 AWDL 时，需要替换建链、发现和 TCP 收发，保留应用层与照片读取。需在 Z30 上独立验证无线固件和地址。

### 从源码构建

构建目录包含用于本地验证的常驻镜像，不能整目录发布。实验补丁的项目声明见 `LICENSE` 和 `NOTICE`，链接 BearSSL 时另有上游原文 `BearSSL-LICENSE.txt`。配对文件含私钥，不能随补丁分发。

准备项目验证环境、ARM GNU Toolchain 和[官方 BearSSL 0.6 源码包](https://www.bearssl.org/bearssl-0.6.tar.gz)。将压缩包放到 `build/`，构建器检查 SHA-256，提取源码并在输出目录写入许可。源码包[校验记录](https://www.freshports.org/security/bearssl/)可供复核。下例中的 `build/resident` 需要替换成与设备匹配的现有常驻套件目录，含 `EG209020.BIN` 和 `EG209020.json`。输出目录须为新路径。

```sh
python tools/build_tcp_test.py --source Z_30_0120.bin --resident-dir build/resident --output build/kit-airdrop-lan --airdrop build/bearssl-0.6.tar.gz
python -m unittest discover -s tests -p "test_airdrop*.py" -v
```

未设置 `--airdrop` 或 `--awdl` 时保留原 Quick Share 构建方式。新构建按卡补丁的三个基址分别链接，推导并复核 BearSSL 函数表的重定位。测试涵盖 ARM 编码器、模拟任务和读卡、真实本机 TLS、透明转发、公钥不匹配、拒收、畸形响应和断线。缺少本地固件或工具链时会跳过相关测试，需核对测试输出。
