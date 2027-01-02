# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compose stock-relative firmware features."""
from .plan import Plan
from .patch import Edit
from .features.liveview.dual import build as build_dual, VIDEO_STOCK_WINDOWS
from .platform.z30_120 import BASE, STOCK_SHA256, STOCK_SIZE, sha256


PRESETS = ('full', 'liveview-dual', 'custom-disp', 'red-night', 'shutter-sound', 'm900', 'mtp-fast', 'video-rot',
           'bitrate-slowmo-uncap', 'aspect-profiles', 'photo-zebra', 'wifi-5ghz', 'date-stamp', 'film-grain', 'soft-focus', 'skin-soften', 'portrait-ui',
           'gyro-evr', '3d-tracking', 'af-frame-colour', 'af-enhance', 'mf-assist', 'af-tracker', 'focus-lock', 'level-type-a', 'iso-double-click', 'focal-length', 'photo-lut', 'imenu-page2', 'nef-menu', 'nef-uncompressed', 'nef-compressed',
           'battery-percent', 'net-priority', 'af-priority', 'starlight', 'pre-capture', 'live-photo', 'open-gate', 'oversampled-1080p', 'subject-shield', 'track-recover', 'af-jump-confirm', 'face-v2', 'bird-v1', 'tone-mode', 'mode-look-memory', 'high-speed-burst')
LEGACY_PRESETS = ('modular', 'fn-zebra', 'imu-embedding')
FEATURE_ORDER = ('liveview-dual', 'custom-disp', 'red-night', 'm900', 'shutter-sound', 'mtp-fast', 'video-rot',
                 'bitrate-slowmo-uncap', 'aspect-profiles', 'photo-zebra', 'imenu-page2', 'wifi-5ghz', 'skin-soften', 'soft-focus', 'photo-lut', 'film-grain', 'date-stamp', 'portrait-ui',
                 'gyro-evr', '3d-tracking', 'af-frame-colour', 'af-enhance', 'mf-assist', 'af-tracker', 'focus-lock', 'level-type-a', 'iso-double-click', 'focal-length', 'nef-menu', 'nef-uncompressed', 'nef-compressed',
                 'battery-percent', 'net-priority', 'af-priority', 'starlight', 'pre-capture', 'live-photo', 'open-gate', 'oversampled-1080p', 'subject-shield', 'track-recover', 'af-jump-confirm', 'face-v2', 'bird-v1', 'tone-mode', 'mode-look-memory', 'high-speed-burst')
# Opt-in builds, not part of full.
EXPERIMENTAL_FEATURES = ('battery-percent', 'net-priority', 'af-priority', 'subject-shield', 'track-recover', 'face-v2', 'bird-v1')
# Only in card files with the menu tab and the ready banner; full leaves them out of other builds.
CARD_FEATURES = ('pre-capture', 'live-photo', 'open-gate', 'oversampled-1080p', 'high-speed-burst', 'mf-assist')
# Replaced in full by custom-disp (still available as standalone opt-in presets).
AF_COMPONENTS = ('af-tracker', 'af-jump-confirm', 'subject-shield', 'track-recover')
SUPERSEDED_FEATURES = ('liveview-dual', 'level-type-a')
NEF_FIXED_FEATURES = ('nef-uncompressed', 'nef-compressed')
NEF_COMPRESSION_FEATURES = ('nef-menu',) + NEF_FIXED_FEATURES
FULL_FEATURES = tuple(name for name in FEATURE_ORDER
                      if name not in NEF_FIXED_FEATURES + EXPERIMENTAL_FEATURES + SUPERSEDED_FEATURES + AF_COMPONENTS)
MODULAR_FEATURES = ('liveview-dual', 'm900', 'shutter-sound')
# Features with a page in the extension menu. Any of them (or the shutter sound)
# brings the menu framework; none of them brings the shutter sound any more.
MENU_FEATURES = ('starlight', 'pre-capture', 'live-photo', 'open-gate', 'oversampled-1080p', 'custom-disp', 'red-night', 'bitrate-slowmo-uncap', 'aspect-profiles', 'photo-zebra', 'imenu-page2', 'photo-lut', 'soft-focus', 'skin-soften', 'date-stamp', 'portrait-ui', 'nef-menu',
                 'gyro-evr', '3d-tracking', 'af-frame-colour', 'af-enhance', 'mf-assist', 'af-tracker', 'focus-lock', 'level-type-a', 'iso-double-click', 'film-grain', 'net-priority', 'subject-shield', 'track-recover', 'af-jump-confirm', 'face-v2', 'bird-v1', 'tone-mode', 'mode-look-memory', 'high-speed-burst')


def resolve_presets(preset='full'):
    """Expand aliases once, independent of selection order or duplicates."""
    selected = [preset] if isinstance(preset, str) else list(preset)
    if not selected:
        raise ValueError('Select at least one feature preset')
    features = set()
    for name in selected:
        if name not in PRESETS + LEGACY_PRESETS:
            raise ValueError(f'Unknown feature preset: {name}')
        if name == 'full':
            features.update(FULL_FEATURES)
        elif name == 'modular':
            features.update(MODULAR_FEATURES)
        elif name == 'fn-zebra':
            features.add('photo-zebra')
        elif name == 'imu-embedding':
            features.add('gyro-evr')
        else:
            features.add(name)
    # Keep standalone CLI probes, but never install a hook twice.
    if 'af-enhance' in features:
        features.difference_update(AF_COMPONENTS)
    # A fixed NEF preset chosen with full replaces the menu that full brings.
    if 'nef-menu' not in selected and any(name in features for name in NEF_FIXED_FEATURES):
        features.discard('nef-menu')
    if sum(name in features for name in NEF_COMPRESSION_FEATURES) > 1:
        raise ValueError('Select only one NEF compression preset')
    if 'custom-disp' in features and 'liveview-dual' in features:
        raise ValueError('custom-disp replaces liveview-dual: choose one')
    if 'custom-disp' in features and 'level-type-a' in features:
        raise ValueError('custom-disp includes per-page Type A level: do not also select level-type-a')
    return list(dict.fromkeys(selected)), [f for f in FEATURE_ORDER if f in features]


def build(source, preset='full', *, aspect_trace=False, aspect_border=False,
          aspect_border_diagnostic=False, aspect_border_lease=False,
          aspect_mask=None, aspect_mask_trial=False, aspect_native_lv=None, module_host=False, ptp_read=False,
          evr_hook=False, imu_hook=False, face_hook=False, dsp_hook=False, tail_base=None, card=False, resident=None,
          build_tag='dev', resident_id=None, ready_banner=True, banner_debug=False,
          menu_tab=False, ptp_xfer=False, afsel_hook=False, anchor_hook=False, win_hook=False, zone_hook=False, lensdrv_hook=False,
          trkui_hook=False, prune_languages=None, core_api=False, slow_preview=False, fn_dial_log=False,
          oversampled_1080p=False, shot_timing=False, nlog_trial=None, cmos_window=None,
          precapture_jpeg=None, live_photo=None, tcp_test=None, burst=None, burst_sound=None):
    """card=True returns (plan, report) without writing an image: card.py turns
    the plan's edits and tail (assembled at tail_base) into an SD-card patch."""
    # module_host is a research option only: the SD module host is no longer a
    # patcher preset; its tools still build it as a page of the menu framework.
    selected, features = resolve_presets(preset)
    enhance = 'af-enhance' in features
    tracker = enhance or 'af-tracker' in features
    research = precapture_jpeg or live_photo or cmos_window or oversampled_1080p
    if research or not (card and menu_tab and ready_banner):
        # The research builds bring one of these themselves, with its trace.
        if not research and (named := [f for f in CARD_FEATURES if f in selected]):
            raise ValueError(f'{", ".join(named)}: only in card files with the menu tab and the ready banner')
        features = [f for f in features if f not in CARD_FEATURES]
    if 'oversampled-1080p' in features and 'open-gate' not in features:
        raise ValueError('oversampled-1080p adds its rows to the frame size list after the Open gate ones: add open-gate')
    if slow_preview and 'starlight' not in selected:
        features = [f for f in features if f != 'starlight']
    if slow_preview and 'starlight' in features:
        raise ValueError('Starlight and movie slow preview use the same timing hook')
    if ready_banner == 'qemu-test':
        # The banner's flash test build takes the draw call focus-lock's readout uses.
        features = [f for f in features if f not in ('focus-lock', 'level-type-a')]
    # evr_hook is research-only: a dormant e-VR result hook that only SD modules
    # can arm, so it is never built without the module host.
    if evr_hook and not module_host:
        raise ValueError('The e-VR hook requires the module host')
    if imu_hook and not module_host:
        raise ValueError('The IMU hook requires the module host')
    if face_hook and not module_host:
        raise ValueError('The detection result hook requires the module host')
    if afsel_hook and not module_host:
        raise ValueError('The AF main-point hook requires the module host')
    if afsel_hook and face_hook:
        raise ValueError('The AF main-point hook reuses the detection hook cell')
    if anchor_hook and not module_host:
        raise ValueError('The AF window anchor hook requires the module host')
    if anchor_hook and (face_hook or afsel_hook):
        raise ValueError('The AF window anchor hook reuses the detection hook cell')
    if win_hook and not module_host:
        raise ValueError('The AF window builder probe requires the module host')
    if zone_hook and not module_host:
        raise ValueError('The AF zone list hook requires the module host')
    if trkui_hook and not module_host:
        raise ValueError('The tracking-frame switch requires the module host')
    if dsp_hook and not module_host:
        raise ValueError('The coprocessor mailbox hook requires the module host')
    if ('face-v2' in features or 'bird-v1' in features) and not card:
        raise ValueError('face-v2 and bird-v1 are only available in card builds')
    if ('face-v2' in features or 'bird-v1' in features) and dsp_hook:
        raise ValueError('face-v2 / bird-v1 already install the coprocessor mailbox hooks')
    if nlog_trial and 'tone-mode' not in selected:
        features = [f for f in features if f != 'tone-mode']
    if nlog_trial and 'tone-mode' in features:
        raise ValueError('tone-mode and nlog_trial share the MIPU tone-bundle hooks: choose one')
    # both research hooks own the same page-0 record cell
    if dsp_hook and (face_hook or afsel_hook or anchor_hook):
        raise ValueError('The mailbox hook and the detection result hook share one cell')
    # 3d-tracking runs on the same stock site as the research detection hook.
    if face_hook and '3d-tracking' in features:
        raise ValueError('3d-tracking already hooks the detection result writer')
    # gyro-evr installs the e-VR and IMU hooks itself (with its built-in autostart).
    if 'gyro-evr' in features and (evr_hook or imu_hook):
        raise ValueError('gyro-evr already installs the e-VR and IMU hooks')
    if tracker and (imu_hook or face_hook or afsel_hook or anchor_hook or win_hook or zone_hook or trkui_hook):
        raise ValueError('af-tracker installs the IMU, pick, window and tracking-frame hooks itself')
    # Photo aspect now defaults to native Nikon live-view crop & black bars (Z5 B18 port),
    # replacing the translucent GPU-submit software mask. Explicit mask/border/trial callers
    # keep their own opt-in paths for regression tests and comparisons.
    if aspect_native_lv is None:
        aspect_native_lv = ('aspect-profiles' in features and
                            not (aspect_border or aspect_mask or aspect_mask_trial))
    if aspect_mask is None:
        aspect_mask = False
    if aspect_trace and 'aspect-profiles' not in features:
        raise ValueError('Aspect trace requires aspect-profiles')
    if aspect_border and 'aspect-profiles' not in features:
        raise ValueError('Aspect border requires aspect-profiles')
    if aspect_border_diagnostic and not (aspect_trace and aspect_border):
        raise ValueError('Border diagnostic requires aspect trace and border trial')
    if aspect_border_lease and not aspect_border:
        raise ValueError('Border channel lease requires border trial')
    if (aspect_mask or aspect_mask_trial) and 'aspect-profiles' not in features:
        raise ValueError('Soft aspect mask requires aspect-profiles')
    if aspect_mask and aspect_mask_trial:
        raise ValueError('Soft aspect mask dynamic and trial modes are mutually exclusive')
    if card and (module_host or ptp_read or evr_hook or imu_hook or face_hook or dsp_hook
                 or afsel_hook or anchor_hook or win_hook or zone_hook or trkui_hook):
        raise ValueError('Research hooks are not available in card builds')
    if features == ['liveview-dual'] and not card and prune_languages is False:
        output, report = build_dual(source)
        report.update(preset=selected[0] if len(selected) == 1 else selected,
                      selected_presets=selected, enabled_features=features)
        return output, report
    plan = Plan(source, tail_base=tail_base, card=card, resident=resident)
    # Only the standard controller has the admission and timing ABI used by
    # the PCM worker. Externally provided research controllers stay untouched.
    if burst is None and {'shutter-sound', 'high-speed-burst'} <= set(features):
        plan.burst_sound = burst_sound
    elif burst_sound is not None and not research:
        raise ValueError('Burst audio needs shutter-sound and the built-in high-speed-burst controller')
    if 'high-speed-burst' in features and burst is None:
        from .features.photo.burst import Burst
        burst = Burst()
    if burst is not None:
        if not (card and menu_tab and ready_banner):
            raise ValueError('The burst controller needs the SD menu build')
        if 'high-speed-burst' not in features:
            features = [*features, 'high-speed-burst']
        burst.reserve(plan)
    if shot_timing and (not card or 'photo-lut' not in features or core_api):
        raise ValueError('Shot timing requires a standalone Photo LUT card patch')
    plan.shot_timing = shot_timing
    use_prune = (prune_languages if prune_languages is not None
                 else (not card and tail_base is None
                       and len(plan.source) == STOCK_SIZE and sha256(plan.source) == STOCK_SHA256))
    if use_prune:
        from .features.menu import languages as prune_langs
        prune_langs.add(plan)
    # The overlay draw hook (ready_banner, 0x103BC4D0) calls plan.overlay_draw_extras.
    plan.overlay_available = bool((card and ready_banner) or ready_banner == 'qemu-test')
    if card and core_api:
        from .features.card import core_api as core_api_mod
        core_api_mod.prepare(plan)
    if 'gyro-evr' in features:
        # The SD host (research builds) drives the built-in copy from its Run row.
        from .features.gyro.evr import layout
        plan.evr_builtin_layout = layout()
    if 'liveview-dual' in features:
        dual, report = build_dual(source, plan.address)
        plan.alloc(dual[len(source) - 2:-2])
        plan.edits.extend(Edit(int(e['offset'], 16), bytes.fromhex(e['expected_hex']),
                              bytes.fromhex(e['replacement_hex']), e['name']) for e in report['edits'])
        plan.features['liveview_dual'] = {key: report[key] for key in
                                        ('hooks', 'mask_rom_address', 'full_info_disp', 'full_info_hooks')}
    if 'm900' in features:
        from .features.photo.long_exposure import add
        add(plan)
    # The menu framework keeps the place the shutter sound had in FEATURE_ORDER.
    from .features.card.ready_banner import REPAINT_TRIGGER
    if card and ready_banner and REPAINT_TRIGGER and 'portrait-ui' in features:
        # The banner's repaint trigger runs from portrait-ui's UI hooks (built later).
        from .features.card.ready_banner import prepare_hooks
        plan.banner_hooks = prepare_hooks(plan)
    if card and ready_banner and banner_debug:
        # Diagnostic readout of the ready banner in the status page's version row.
        from .features.card.ready_banner import prepare_debug
        plan.banner_debug = prepare_debug(plan)
    if 'focus-lock' in features:
        if 'battery-percent' in features:
            raise ValueError('focus-lock and battery-percent draw from the same stock call: choose one')
        # The payload first: the menu page calls it.
        from .features.photo.focus_lock import prepare
        prepare(plan)
    if precapture_jpeg:
        # research (card builds): pre-capture controller with its page in the Photo category,
        # docs/jpeg-precapture-queue.md. precapture_jpeg(plan) installs the queue and
        # sets plan.features['jpeg_controller'] before the menu page is built.
        if not card or not menu_tab or not ready_banner or cmos_window:
            raise ValueError('Pre-capture needs a card build with the menu tab and the ready banner, without the CMOS window page')
        precapture_jpeg(plan)
    if live_photo:
        # research (card builds): Live Photo with its page in the Photo category, docs/live-photo.md.
        # live_photo(plan) installs the code, hooks and icon and sets plan.features['live_photo'].
        # Pre-capture uses the same photo-file hook, memory pool, text slots and icon place.
        if not card or not menu_tab or not ready_banner or cmos_window or precapture_jpeg:
            raise ValueError('Live Photo needs a card build with the menu tab and the ready banner, without pre-capture and the CMOS window page')
        live_photo(plan)
    if tcp_test:
        # research (card builds): TCP connection trial, modules/tcp_test. tcp_test(plan) installs its
        # code before the menu page that starts it is built.
        if not card or not menu_tab or core_api or 'subject-shield' in features:
            raise ValueError('The TCP trial needs a card build with the menu tab, without the Core (its page number) and subject-shield (its text slots)')
        tcp_test(plan)
    if 'pre-capture' in features or 'live-photo' in features:
        # Before the framework, whose pages call the two controllers.
        from .features.research.capture import add
        add(plan, precapture='pre-capture' in features, live_photo='live-photo' in features)
    # The menu tab always brings the framework: its root has at least the status page.
    # The card Core brings it for its Mods page (Experimental > Mods, features/card/mods_ui.py).
    if (menu_tab or module_host or (card and core_api) or 'shutter-sound' in features
            or any(name in features for name in MENU_FEATURES)):
        from .features.menu.framework import add
        add(plan, sound='shutter-sound' in features, menu_tab=menu_tab, modules=module_host,
            mods=bool(card and core_api), bitrate='bitrate-slowmo-uncap' in features,
            zebra='photo-zebra' in features, fnkey=any(k in features for k in ('photo-zebra', 'photo-lut', 'starlight')), imenu='imenu-page2' in features, stamp='date-stamp' in features, portrait='portrait-ui' in features,
            grain='film-grain' in features, plut='photo-lut' in features,
            soft='soft-focus' in features, skin='skin-soften' in features,
            nef='nef-menu' in features,
            gyro='gyro-evr' in features, trk3d='3d-tracking' in features, afcol='af-frame-colour' in features,
            aftrk=tracker, enhance=enhance, mfassist='mf-assist' in features, flock='focus-lock' in features, netpr='net-priority' in features,
            level='level-type-a' in features, cdisp='custom-disp' in features, rednight='red-night' in features, star='starlight' in features, isodbl='iso-double-click' in features, shield='subject-shield' in features, trkrec='track-recover' in features, jumpcf='af-jump-confirm' in features, facev2='face-v2' in features, birdv1='bird-v1' in features, tonemode='tone-mode' in features, modelook='mode-look-memory' in features, tcptst=bool(tcp_test),
            aspect='aspect-profiles' in features, aspect_trace=aspect_trace, aspect_border=aspect_border,
            aspect_border_diagnostic=aspect_border_diagnostic,aspect_border_lease=aspect_border_lease,
            aspect_mask=aspect_mask, aspect_mask_trial=aspect_mask_trial, aspect_native_lv=aspect_native_lv,
            cmos_window=bool(cmos_window), native_og=bool(cmos_window and cmos_window.get('native_og')),
            precapture=bool(precapture_jpeg) or 'pre-capture' in features,
            live_photo=bool(live_photo) or 'live-photo' in features, open_gate='open-gate' in features, hq1080='oversampled-1080p' in features,
            build_tag=build_tag, resident_id=resident_id, feature_count=len(features),
            burst=burst.page if burst is not None else None)
    if 'oversampled-1080p' in features:
        # After Live Photo and Open Gate, whose hooks it shares, and after the frame size rows with its switch.
        from .features.research.oversampled_copy import add
        add(plan, copy=True, switch=plan.features['open_gate']['hq_flag'])
    if cmos_window:
        # research (card builds): CMOS readout-window page + read-only PTP 0x9FF1,
        # docs/open-gate-32-readout.md. cmos_window = dict(ptp_fallback=resident PTP hook).
        if not card or 'bitrate-slowmo-uncap' in features:
            raise ValueError('The CMOS window page is a card research build without the bitrate page')
        from .features.research.ptp_read import add as add_ptp_read
        add_ptp_read(plan, fallback=cmos_window['ptp_fallback'])
    if 'mtp-fast' in features:
        from .features.connect.mtp_fast import add
        add(plan)
    if 'custom-disp' in features:
        from .features.liveview.custom_disp import add
        add(plan)
    elif 'starlight' in features or 'portrait-ui' in features:
        from .features.liveview.custom_disp import add_stock_graph_guard
        add_stock_graph_guard(plan)
    if 'red-night' in features:
        from .features.liveview.red_night import add
        add(plan)
    if 'level-type-a' in features or ('custom-disp' in features and 'focus-lock' in features):
        if 'focus-lock' not in features:
            raise ValueError('level-type-a draws through focus-lock\'s live-view readout: add focus-lock')
        from .features.photo.level import add
        add(plan)       # flash: IMU tick; card: on_load restore + stock level lines suppression
    if 'iso-double-click' in features:
        from .features.photo.iso_double_click import add
        add(plan)
    if 'net-priority' in features:
        from .features.connect.net_priority import add
        add(plan)       # flash: IMU tick; card: on_load + overlay_draw_extras
    if 'af-priority' in features:
        from .features.photo.af_priority import add
        add(plan)
    if 'video-rot' in features:
        from .features.video.rotation import add
        add(plan)
    if 'bitrate-slowmo-uncap' in features:
        from .features.video.bitrate import add
        add(plan)
    if 'tone-mode' in features:
        from .features.video.tone_mode import add
        add(plan)
    if 'photo-zebra' in features:
        from .features.photo.zebra import add
        add(plan)
    if 'imenu-page2' in features:
        # After the framework: its state block holds the page flag and the page-2 items.
        from .features.photo.imenu_page2 import add
        add(plan)
    if 'wifi-5ghz' in features:
        from .features.connect.wifi_5ghz import add
        add(plan)
    if 'skin-soften' in features:
        # First on 0x10096EE6: portrait skin softening on clean pixels before soft-focus / LUT / grain / stamp.
        from .features.photo.skin_soften import add
        add(plan,
            downstream=any(f in features for f in ('soft-focus', 'photo-lut', 'film-grain', 'date-stamp')),
            shared_detect=('3d-tracking' in features or face_hook))
    if 'soft-focus' in features:
        # Second on 0x10096EE6: White/Black Mist optical glow before LUT / grain / stamp.
        from .features.photo.soft_focus import add
        add(plan, downstream=any(f in features for f in ('photo-lut', 'film-grain', 'date-stamp')))
    if 'photo-lut' in features:
        # Third on 0x10096EE6: LUT grades pixels before film-grain and date-stamp.
        from .features.photo.photo_lut import add
        add(plan, downstream=('film-grain' in features or 'date-stamp' in features))
        # Cards: the live-view icon of the engine in use (Cloud Color / Photo LUT).
        from .features.photo.color_badge import add as add_color_badge
        add_color_badge(plan)
        if shot_timing:
            from .features.photo import shot_timing as timing
            timing.add(plan)
    if any(k in features for k in ('photo-zebra', 'photo-lut', 'starlight')):
        # Adds "Highlight display" (photo-zebra) and/or "Photo LUT" (Fn+dial) to stock f2 Fn1 / Fn2 lists.
        from .features.photo.fn_zebra import add as add_fn_zebra
        add_fn_zebra(plan)
    if 'film-grain' in features:
        # Before the date stamp: with both, the date stamp gate calls the grain hook first.
        from .features.photo.film_grain import add
        add(plan, stamp='date-stamp' in features)
    if 'date-stamp' in features:
        from .features.photo.date_stamp import add
        add(plan)
    if 'mode-look-memory' in features:
        # After Photo LUT / Cloud Color / Film grain / Soft focus: packs their state fields and previews.
        from .features.photo import mode_look_memory
        mode_look_memory.add(plan)
    if 'portrait-ui' in features:
        from .features.portrait.layout import add
        add(plan)
    for name in NEF_FIXED_FEATURES:
        if name in features:
            from .features.nef.compression import add
            add(plan, name)
    if 'nef-menu' in features:
        from .features.nef.menu import add
        add(plan)
    if 'gyro-evr' in features:
        from .features.gyro.evr import add
        add(plan, install_imu=not tracker)
    if '3d-tracking' in features:
        from .features.tracking3d.tracking import add
        add(plan)
    if 'af-frame-colour' in features:
        from .features.photo.af_frame_colour import add
        add(plan)
    if tracker:
        from .features.photo.af_tracker import add
        add(plan, plan.aftrk_choice, gyro_autostart=getattr(plan, 'gyro_autostart', None))
    if 'mf-assist' in features:
        from .features.photo.mf_assist_ui import install
        install(plan)
    if enhance or 'subject-shield' in features:
        # After the framework: the stub asks the menu page whether it is ON.
        from .features.photo.subject_shield import add
        add(plan)
    if enhance or 'track-recover' in features or '3d-tracking' in features:
        # After the framework, as the subject shield. 3D tracking uses it without the row.
        from .features.photo.track_recover import add
        add(plan)
    if enhance or 'af-jump-confirm' in features:
        # After the framework, as the subject shield.
        from .features.photo.af_jump_confirm import add
        add(plan)
    if 'face-v2' in features or 'bird-v1' in features:
        from .features.photo.face_v2 import add
        add(plan, face='face-v2' in features, bird='bird-v1' in features)
    if 'focus-lock' in features:
        from .features.photo.focus_lock import add
        # Card builds with the ready banner share 0x103BC4D0 via overlay_pre_image + overlay_draw_extras.
        add(plan, readout=True)
    if 'focal-length' in features:
        from .features.photo.focal_length import add
        add(plan)
    if 'battery-percent' in features:
        from .features.photo.battery_percent import add
        add(plan)
    if (card and ready_banner) or ready_banner == 'qemu-test':
        # Card builds: a check badge on the live view after loading.
        from .features.card.ready_banner import add
        add(plan, len(features), qemu_test=not card, debug=getattr(plan, 'banner_debug', None))
    if card and core_api:
        from .features.card import core_api as core_api_mod
        core_api_mod.finish(plan)
    if ptp_read:
        # Research only: read-only USB PTP 0x9FF1 ReadMemory for live readouts.
        from .features.research.ptp_read import add
        add(plan)
    if ptp_xfer:
        # ptp_xfer='remote-lv' also serves 0x9FF8 SetRemoteMode (stock live view over USB).
        from .features.research.ptp_xfer import add
        add(plan, remote_lv=ptp_xfer == 'remote-lv')
    if evr_hook:
        from .features.modules.evr_hook import add
        add(plan)
    # A minimal card can register ticks without the gyro, tracker or Core API.
    if (imu_hook or getattr(plan, 'imu_extras', None)) and 'imu_hook' not in plan.features:
        from .features.modules.imu_hook import add
        add(plan)
    if face_hook:
        from .features.modules.face_hook import add
        add(plan)
    if afsel_hook:
        from .features.research.afsel_hook import add
        add(plan)
    if anchor_hook:
        from .features.research.afanchor_hook import add
        add(plan)
    if win_hook:
        from .features.research.afwin_hook import add
        add(plan)
    if lensdrv_hook:
        if zone_hook or tracker or not module_host:
            raise ValueError('lensdrv_hook shares the zone cell: no afzone_hook / af-tracker, needs the module host')
        if 'focus-lock' in features:
            raise ValueError('lensdrv_hook and focus-lock patch the same lens drive builder: no focus-lock')
        from .features.research.lensdrv_hook import add as add_lensdrv
        add_lensdrv(plan)
    if zone_hook:
        from .features.research.afzone_hook import add
        add(plan)
    if trkui_hook:
        from .features.research.trkui_hook import add
        add(plan)
    if slow_preview:
        # research (card builds): movie slow shutter P1, docs/movie-slow-shutter-research.md
        from .features.research.slow_preview import add
        add(plan)
    if oversampled_1080p:
        # research (card builds): Route A oversampled 1080p at 24/25/30p (Issue #63)
        from .features.research.oversampled_1080p import add
        add(plan)
    if dsp_hook:
        from .features.modules.dsp_hook import add
        add(plan)
    if fn_dial_log:
        # research (card builds): settings reads/writes around Fn + dial, read over USB
        from .features.research.fn_dial_log import add
        add(plan)
    if nlog_trial:
        # research (card builds): dormant N-Log/HLG setting read as on, docs/nlog-z6-comparison.md
        from .features.research.nlog_trial import add
        add(plan, nlog_trial)
    if burst is not None:
        burst.install(plan)
    # Images registered by features (menu tab icon, i-menu items) and their one lookup hook.
    from .features.menu.images import install as install_images
    install_images(plan)
    if card:
        for address, expected in VIDEO_STOCK_WINDOWS:
            for edit in plan.edits:
                if edit.offset < address - BASE + len(expected) and address - BASE < edit.offset + len(edit.expected):
                    raise ValueError('Video shutter differs from stock')
        return plan, dict(preset=selected[0] if len(selected) == 1 else selected,
                          selected_presets=selected, enabled_features=features, features=plan.features)
    output, report = plan.finish()
    for address, expected in VIDEO_STOCK_WINDOWS:
        if output[address - BASE:address - BASE + len(expected)] != expected:
            raise ValueError('Video shutter differs from stock')
    report['preset'] = selected[0] if len(selected) == 1 else selected
    report['selected_presets'] = selected
    report['enabled_features'] = (features + (['module-host'] if module_host else [])
                                  + (['ptp-read-memory'] if ptp_read else [])
                                  + (['evr-hook'] if evr_hook else [])
                                  + (['imu-hook'] if imu_hook else [])
                                  + (['face-hook'] if face_hook else [])
                                  + (['afsel-hook'] if afsel_hook else [])
                                  + (['afanchor-hook'] if anchor_hook else [])
                                  + (['afwin-hook'] if win_hook else [])
                                  + (['afzone-hook'] if zone_hook else [])
                                  + (['trkui-hook'] if trkui_hook else [])
                                  + (['dsp-hook'] if dsp_hook else []))
    report['video_shutter_stock'] = True
    return output, report
