# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Local firmware build CLI; never connects to a camera or writes an SD card."""
import argparse
import json
import sys
from pathlib import Path
from . import card
from .build import build, PRESETS, resolve_presets
from .container import extract_eg, CONTAINER_SHA256

PRESET_LABELS = {
    'full': '全功能，包含高速连拍 C20 / C30、预拍摄、实况照片、Open Gate、视频色调模式（SDR / HLG / N-Log）、星光视图、自定义 DISP（每页直方图、水平仪含 Type A、详细 / 简洁信息）、自定义画幅与原生黑边取景、照片斑马纹（含 Fn 键切换）、i 菜单第 2 页、照片 LUT、胶片风格日期水印、胶片颗粒、竖拍显示、NEF 压缩菜单、陀螺仪电子防抖、3D 跟踪、对焦框颜色、对焦增强、无 CPU 镜头合焦提示（卡加载版）、对焦范围锁、双击 ISO 切换自动 ISO 及焦距显示',
    'liveview-dual': '直方图与水平仪同屏，新增全信息 DISP 页；已被 custom-disp 取代，不含在 full 中，不能与 custom-disp 同选',
    'custom-disp': '自定义 DISP：对焦与显示 → 自定义 DISP 里为 DISP 0–3 每页单独设置水平仪（关闭 / 原厂 / Type A）、直方图和详细 / 简洁信息，DISP 4 仍是关闭显示屏；关闭时与原厂完全相同，设置存在 Z30/WL.CFG；包含在 full 中，取代 liveview-dual 和 level-type-a',
    'starlight': '星光视图：照片取景把曝光延长到 1/15、1/8 或 1/4 秒，暗处看得更清楚；半按、拍摄、录像时恢复原厂，不影响照片；支持 Fn 切换，每次开机默认关闭；包含在 full 中',
    'pre-capture': '预拍摄：半按并合焦后持续缓存，按下快门时一起保存之前的 3 或 5 张电子快门照片，再拍一张机械快门照片；照片 → 预拍摄 里开启，默认关闭；与实况照片同时只能开一个；快门不能慢于 1/60 秒；只在卡加载版中，包含在 full 中',
    'live-photo': '实况照片：半按约 0.3 秒后开始缓存，全按时另存一张内嵌之前约 3 秒视频的 JPEG；照片 → 实况照片 里开启，默认关闭；与预拍摄同时只能开一个；只在卡加载版中，包含在 full 中',
    'open-gate': 'Open Gate：视频“画面尺寸/帧频”列表末尾增加 3:2 全画幅 4K（24p / 25p / 30p）三项；只在卡加载版中，包含在 full 中',
    'oversampled-1080p': '1080p 超采样：视频“画面尺寸/帧频”列表末尾增加 1080p HQ（24p / 25p / 30p）三项，由 4K 读出缩小得到，摩尔纹更少；需要同时选 open-gate；只在卡加载版中，包含在 full 中',
    'red-night': '星空红光模式：对焦与显示 → 星空红光模式，通过 LCD 硬件输出矩阵将整屏（取景、菜单、回放）切为纯红光（关闭 / 红光 / 暗红 / 极暗红），零 CPU 占用、不影响拍照/录像和 HDMI 输出，保护暗视觉；包含在 full 中',
    'shutter-sound': '自定义电子快门声音，含半按合焦提示音（实验性，默认关闭）',
    'm900': 'M 档 900 秒曝光',
    'mtp-fast': 'MTP 属性列表加速',
    'video-rot': '视频自动方向；锁定开始录制时的方向',
    'bitrate-slowmo-uncap': '机内码率档位与记忆；放宽慢动作时长和文件限制',
    'tone-mode': '视频色调模式（SDR / HLG / N-Log），同时出现在原厂视频拍摄菜单和扩展菜单 → 视频中；启用原厂 BT.2020 HLG 与 N-Log 曲线（默认 SDR，存于 Z30/WL.CFG）；目前为 8-bit 4:2:0 编码，重启后若非 SDR 需切换一次拍照→视频触发锁存',
    'high-speed-burst': '高速连拍 C20 / C30，仅卡加载版。临时切到静音摄影和纯 JPEG，退出后恢复原设置。单组最多 100 / 54 张，保存至 Z30/Bnnn。搭配自定义快门声音默认开启内置 Click，可在连拍音效中关闭，原固件旁的 Z8-C.wav 会嵌入补丁。',
    'mode-look-memory': '按模式记忆风格：拧动模式转盘时按 P/S/A/M/U1/U2/U3 记忆并恢复照片 LUT（含强度）、云创色彩、胶片颗粒（含 NEF 写入）和柔焦设置（跳过 AUTO 档），位于扩展菜单 → 图像效果，默认关闭，存于 Z30/WL.CFG',
    'aspect-profiles': '自定义照片画幅，取景由相机原生裁切并显示原厂黑边（同原厂 1:1 / 16:9），保留原厂内部网格',
    'photo-zebra': '照片取景斑马纹；开关、样式和强度独立于视频加亮显示，并在自定义设定 f2 的 Fn1/Fn2 列表中增加“加亮显示”一键开关',
    'wifi-5ghz': 'Wi-Fi 5 GHz 地区解锁；全部有效配置请求 US/-1，包含在 full 中',
    'portrait-ui': '竖拿相机时照片取景信息改为竖版，转动后自动重排，默认关闭；包含在 full 中',
    'nef-uncompressed': '实验性：NEF 固定为未压缩（实机已确认变为 Packed 14-bit）；不包含在 full 中，与 full 同选时替换其中的 nef-menu',
    'nef-compressed': '实验性：NEF 固定为压缩（有损）（实机已确认变为 Lossy type 2）；不包含在 full 中，与 full 同选时替换其中的 nef-menu',
    'nef-menu': '实验性：扩展菜单中选择 NEF 压缩（无失真压缩/压缩/未压缩），保存到 Z30/WL.CFG；包含在 full 中，三个选项实机已确认',
    'focal-length': '照片取景对所有 CPU 镜头显示焦距（原厂只对电动变焦镜头显示）；常开；包含在 full 中',
    'film-grain': 'JPEG 胶片颗粒（FUJI400 / HP5，强度 1–6，可选把 Lightroom 颗粒写进 NEF，移植自 Wonder Lantern Z5），机内菜单默认关闭；包含在 full 中',
    'soft-focus': '机内柔焦（白柔 / 黑柔，弱 / 中 / 强，移植自 Wonder Lantern Z5），在 3D LUT 与颗粒之前对 JPEG 亮度平面生效，默认关闭（拍照 → 柔焦）；包含在 full 中',
    'skin-soften': '机内人像美颜磨皮（关闭 / 弱 / 中 / 强，移植自 Wonder Lantern Z5 F5 算法），基于原厂人脸框做保边平滑与羽化椭圆融合，默认关闭（拍照 → 美颜磨皮）；包含在 full 中',
    'net-priority': '网络优先级菜单：默认（原厂）/ 较高（26–30）/ 激进（25–29），运行中改 Wi-Fi / 远程（PTP-IP）任务优先级，仍低于取景、对焦、识别、录像；只能整机刷写',
    'battery-percent': '实验性：照片取景的电池图标显示精确电量百分比（20% 及以下变红）；常开，不含在 full 中',
    'photo-lut': '拍摄直出 3D LUT（DLTP v5 .YF4，机内展开为 64 MiB），在 JPEG 编码前套用并支持实时取景预览，支持 16 个卡槽（Z30/LUT/LUT01..16.YF4，自定义名称与 Fn+波轮切换）；包含在 full 中',
    'imenu-page2': '拍照 i 菜单多一页 12 格（共 24 格）；在 i 菜单或“自定义设定 f1”里第一行按上 / 第二行按下翻页，第 2 页在 f1 里照原厂方式自定义，存在 Z30/WL.CFG；原厂设置不写新值，拔卡后就是原厂的 12 格；包含在 full 中',
    'date-stamp': '在 JPEG 上打胶片风格日期水印，可选六种格式（含 YYYY-MM-DD）、四种颜色和柔光晕，竖拍自动转向，默认关闭；包含在 full 中',
    'gyro-evr': '陀螺仪电子防抖与 Gyroflow 元数据：录像模式下开启电子减震即生效，修正偏航、俯仰、滚转，与镜头 VR 协同；自定义菜单可选标准/增强/原厂裁切/关闭，并独立开关 Gyroflow 数据（录完后把 200 Hz 陀螺仪、加速度计与逐帧焦距/曝光写入视频轨道，默认关闭）；包含在 full 中',
    '3d-tracking': '3D 跟踪：照片 AF-C + 自动区域 AF 下，起始框自动出现，半按跟踪框里的主体，松开后框回来；人物/动物模式下转为眼睛/人脸对焦，识别丢失时改用物体跟踪继续跟；物体跟丢后在原位置重新开始，被挡住时框不跳走；照片拍摄菜单里选关闭/开启，默认关闭；包含在 full 中',
    'mf-assist': '无 CPU 镜头合焦提示：照片 MF 下，连续两次可靠测距确认当前对焦点合焦时，原厂红框变绿。仅卡加载版，默认关闭。',
    'af-enhance': '对焦增强：机身可选关闭、开启或自定义。开启时使用 AF-C 增强跟踪和对焦跳变确认，自定义可分别切换这两项及实验性的主体防遮挡、跟踪找回。3D 跟踪优先于 AF-C 增强跟踪。',
    'af-tracker': 'AF-C 增强跟踪，保留供旧版命令单独构建。full 通过 af-enhance 提供此功能。',
    'af-priority': '实验性：连续对焦任务 CONTAF / AF_AREA 优先级从 24 / 18 提到 15（高于主体识别工作任务，仍低于取景流水线），让 AF-C 周期少等识别；只能整机刷写，不含在 full 中',
    'subject-shield': '主体防遮挡（实验性），保留供旧版命令单独构建。full 通过 af-enhance 提供此功能。',
    'track-recover': '跟踪找回（实验性），保留供旧版命令单独构建。full 通过 af-enhance 提供此功能。',
    'af-jump-confirm': '对焦跳变确认（含对比模式），保留供旧版命令单独构建。full 通过 af-enhance 提供此功能。',
    'face-v2': '实验性：内置 FaceNetV2（v2_9m + 二次复核）+ EyeNet（eye_e16）人脸/眼部增强，只在原厂漏检时补位、不覆盖原厂结果；扩展菜单 → 照片 → AI 人脸眼部 实时开关（默认开启，存于 Z30/WL.CFG）；every=4、每帧仅对主脸跑眼部精修；仅卡加载版',
    'bird-v1': '实验性：内置 BirdNet（b7m）+ BirdEyeNet（be24）鸟类/鸟眼识别，独立对焦模式开关（照片拍摄菜单 / 扩展 → 对焦与显示 → AI 鸟类对焦：关闭 / 动物+鸟类 / 纯鸟类，存于 Z30/WL.CFG）；与 face-v2 共用内存与后台任务；仅卡加载版',
    'focus-lock': '对焦范围锁与距离显示：照片取景时转动对焦环显示 EXPEED 7 式距离标尺和 x.x m；菜单 对焦范围锁 里可以把当前距离设为这支镜头的近限 / 远限，AF 不会越过；每支镜头（按序列号）单独记在卡上 WL-FOCUS.CFG；不报告距离的第三方镜头不可用；包含在 full 中',
    'level-type-a': 'Type A 水平仪：对焦与显示 → 水平线类型 选 Type A 时，照片后屏的原厂水平仪换成 EXPEED 7（Z8）式样（贯穿屏幕的横滚线、随俯仰移动的短标，放平变绿）；默认原厂；需要 focus-lock；卡加载版不含；不含在 full 中（custom-disp 已按页提供 Type A），不能与 custom-disp 同选',
    'iso-double-click': '双击 ISO 切换自动 ISO：拍摄画面上快速按两下 ISO 按钮，照片模式切换"ISO 感光度自动控制"开 / 关，视频模式切换 M 档的自动 ISO；按住 ISO 转拨盘照旧；照片 → 连按ISO切换自动 可选开启 / 关闭（默认开启）；卡加载版不含；包含在 full 中',
    'af-frame-colour': '对焦框颜色改为类似尼康 EXPEED 7 机型（Z9、Z8、Z6III 等）的风格：跟踪框和人物 / 动物框平时白色，半按对上绿色、没对上红色，AF-S 和 AF-C 相同；录像模式的人物 / 动物框为白色；AF-C 普通自动区域框对上时绿色；其他框不变；照片拍摄菜单里可选开启 / 关闭（默认开启）；包含在 full 中',
}


def available_presets():
    from .features.photo.face_v2 import check_presets
    for name in PRESETS:
        try:
            check_presets(name)
        except ValueError:
            continue
        yield name


def choose_presets():
    """Read a runtime selection without changing firmware on the camera."""
    print('Select presets (combine numbers or names, separated by spaces or commas):')
    from .features.photo.face_v2 import check_presets
    choices = list(available_presets())
    for index, name in enumerate(choices, 1):
        print(f'  {index}. {name} — {PRESET_LABELS[name]}')
    while True:
        try:
            answer = input('Presets [full]: ').strip()
        except (EOFError, KeyboardInterrupt):
            raise ValueError('Preset selection cancelled') from None
        tokens = answer.replace(',', ' ').split() if answer else ['full']
        selected = [choices[int(t) - 1] if t.isdigit() and 1 <= int(t) <= len(choices)
                    else t for t in tokens]
        try:
            check_presets(selected)
            return resolve_presets(selected)[0]
        except ValueError as error:
            print(error)


def build_to_files(source_path, selected, output_path, extracted_eg=False):
    """Build one image and its report, shared by the CLI and the GUI."""
    metadata = output_path.with_suffix('.json')
    supplied = source_path.read_bytes()
    source = supplied if extracted_eg else extract_eg(supplied)
    output, report = build(source, selected)
    report['input_kind'] = 'extracted_eg' if extracted_eg else 'stock_container'
    if not extracted_eg:
        report['container_sha256'] = CONTAINER_SHA256
    # Create exclusively; never overwrite an existing image or report.
    with metadata.open('x', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(report, indent=2) + '\n')
    try:
        with output_path.open('xb') as f:
            f.write(output)
    except OSError:
        metadata.unlink()
        raise
    return report, metadata


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('feature', nargs='*', metavar='PRESET',
                        help='Combine presets with spaces: ' + ', '.join(available_presets()) +
                             '; full includes wifi-5ghz (all valid profiles US/-1), date-stamp, film-grain, portrait-ui, nef-menu, gyro-evr, 3d-tracking, af-frame-colour, af-enhance, focus-lock, level-type-a, iso-double-click and focal-length; '
                             'nef-uncompressed and nef-compressed are optional, and replace the nef-menu inside full; '
                             'aspect-profiles includes a translucent live-view mask; '
                             'photo-zebra includes an independent photo live-view switch; '
                             'date-stamp and portrait-ui are off until chosen in the camera menu; legacy alias: modular')
    parser.add_argument('--interactive', action='store_true', help='Prompt for presets even when stdin is redirected')
    parser.add_argument('--source', type=Path, help='Original Z_30_0120.bin, SHA-256 checked before decoding')
    parser.add_argument('--extracted-eg', action='store_true', help='Developer mode: input is an extracted stock EG module')
    parser.add_argument('--output', type=Path,
                        help='New output path (with --card: a folder); existing files are refused')
    parser.add_argument('--card', action='store_true',
                        help='Build the card kit instead: OUTPUT/EG209020.BIN (resident loader EG, flashed once) '
                             'and OUTPUT/Z30/WL.PATCH (the features, copied to the SD card)')
    parser.add_argument('--menu-tab', action='store_true', help='Use the SD extension menu tab, including C20/C30 in full')
    parser.add_argument('--burst-sound', type=Path, metavar='WAV',
                        help='Embed a local Z8 Type C WAV in a full or burst + shutter-sound card patch (implies --menu-tab)')
    parser.add_argument('--core-api', action='store_true',
                        help='With --card: build WL.PATCH with the card Core API (needs arm-none-eabi-gcc); '
                             'implied by --mod')
    parser.add_argument('--mod', action='append', default=[], metavar='MOD',
                        help='With --card: add a card mod (a name from mods/, a .c file or a .PAT file; '
                             'NAME=MOD sets its 8.3 file name) to OUTPUT/Z30/MODS with MODS.LST; repeatable')
    parser.add_argument('--list-mods', action='store_true', help='List the mods of mods/ and exit')
    parser.add_argument('--patch-only', action='store_true',
                        help='With --card: only OUTPUT/Z30/WL.PATCH, for the resident EG in OUTPUT; '
                             'without one there, for the resident EG this program builds (not written)')
    args = parser.parse_args(argv)
    if args.list_mods:
        from . import mod_set
        found = mod_set.catalog()
        for name, path in found.items():
            print(f'{name:16} {mod_set.short_name(name):13} {path.relative_to(mod_set.ROOT).as_posix()}')
        if not found:
            print('No mods/ folder (packaged app): pass .PAT files to --mod')
        return 0
    if args.source is None or args.output is None:
        parser.error('--source and --output are required')
    if args.patch_only and not args.card:
        parser.error('--patch-only needs --card')
    if (args.menu_tab or args.burst_sound) and not args.card:
        parser.error('--menu-tab and --burst-sound need --card')
    if (args.mod or args.core_api) and not args.card:
        parser.error('--mod and --core-api need --card')
    mods = []
    if args.card:
        if args.extracted_eg:
            parser.error('--card needs the original Z_30_0120.bin')
        try:
            from . import mod_set
            for spec in args.mod:
                name, _, target = spec.rpartition('=') if '=' in spec and not Path(spec).exists() else ('', '', spec)
                mods.append(mod_set.load(target, name or None))
        except (ValueError, OSError) as error:
            parser.exit(1, f'Build failed: {error}\n')
        existing = [str(p) for p in card.kit_outputs(args.output, args.patch_only, mods=mods) if p.exists()]
        if existing:
            parser.error('Already exists; choose a fresh folder (or move the old Z30/WL.PATCH away): '
                         + ', '.join(existing))
    else:
        metadata = args.output.with_suffix('.json')
        if args.output.resolve() == metadata.resolve():
            parser.error('Output path must not have a .json suffix')
        if args.output.exists() or metadata.exists():
            parser.error('Output or report already exists; choose fresh paths')
    try:
        selected = args.feature
        if args.interactive or (not selected and sys.stdin.isatty()):
            selected = choose_presets()
        if not selected:
            selected = ['full']
        selected, features = resolve_presets(selected)
        print('Enabled features: ' + ', '.join(features))
        if args.card:
            kit = card.write_kit(args.source, selected, args.output, patch_only=args.patch_only,
                                 menu_tab=args.menu_tab or bool(args.burst_sound) or 'high-speed-burst' in selected,
                                 burst_sound_path=args.burst_sound,
                                 rebuild_resident=args.patch_only, core_api=args.core_api, mods=mods)
        else:
            report, metadata = build_to_files(args.source, selected, args.output, args.extracted_eg)
    except (ValueError, OSError) as error:
        parser.exit(1, f'Build failed: {error}\n')
    if args.card:
        if audio := (kit.get('card') or {}).get('burst_sound'):
            print(f'Burst sound: {audio["cue"]} (default {"ON" if audio["default_enabled"] else "OFF"})')
        for path in kit['written']:
            print(f'Built {path}')
        print(f'Resident id {kit["resident"].identity:#010x}; WL.PATCH {kit["patch_bytes"]} bytes'
              + (' with the Core API' if kit['core_api'] else ''))
        for mod in kit['mods']:
            print(f'Mod {mod["file"]}: {mod["name"] or mod["mod_id"]} v{mod["version"]} (Core API v{mod["min_core_api"]}+)')
        for line in kit['restore']:
            print(f'Reverse-restore {line}')
        if kit['resident_from'] == 'program':
            print('Built for the resident EG this program builds (no EG209020.BIN in the output folder).')
        if not args.patch_only:
            print(f'Flash {args.output / card.RESIDENT_NAME} once, then copy the Z30 folder to the SD card.')
        return 0
    print(f'Built {args.output}: {report["sha256"]}')
    print(f'Report: {metadata}')
    return 0
