# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Shared extension pages reached from the custom root and from direct rows
in the stock photo, movie and setup menus.

Feature pages are declarations (menu/page.py ListPage) and register through
`add(...)`, the shutter sound's too (`sound=True`), which also adds the audio
hooks; without it no sound buffers are allocated.
"""
import os
import itertools
import struct
from ...assembly import assemble, constant, invoke, jump
from .layout import *
from .slots import BLOCKS, check_refresh, shared
from . import scroll
from .page import ListPage

# The root page lists these categories in order (docs/menu-layout.md). A category
# whose build has one member puts that member straight on the root; an empty one
# is left out; a root that would hold a single category lists its members instead.
# A None title marks a member that is always a root row (the sound's own group page).
CATEGORIES = (('photo', 'Photo', ('aspect', 'zebra', 'nef', 'isodbl', 'jumpcf', 'precap', 'live', 'facev2', 'burst')),
              ('effects', 'Image effects', ('plut', 'plutst', 'fastlut', 'np3', 'soft', 'skin', 'grain', 'stamp', 'modelook')),
              ('focus', 'Focus & display', ('trk3d', 'afcol', 'aftrk', 'mfassist', 'birdv1', 'flock', 'level', 'cdisp', 'rednight', 'star', 'portrait')),
              ('video', 'Video', ('bitrate', 'tonemode', 'gyro')),
              ('sound', None, ('sound',)),
              ('net', None, ('netpr',)),     # v96: network priority, always a root row
              # The subject shield and track recovery are not tested on a camera yet, and full's focus page has no row left.
              ('lab', 'Experimental', ('modules', 'mods', 'shield', 'trkrec', 'tcptst')))
# Each category page keeps one page number and one title slot whatever the build holds.
CATEGORY_PAGES = dict(photo=970, focus=971, video=972, lab=973, effects=985)
CATEGORY_TITLE_SLOTS = dict(
    photo=BLOCKS['category'][0], focus=BLOCKS['category'][0] + 1,
    video=BLOCKS['category'][0] + 2, lab=BLOCKS['category'][0] + 3,
    effects=BLOCKS['category_effects'][0],
)
# Every key that can take a root row, in root order (the categories expanded).
ROOT_ORDER = tuple(key for _, _, members in CATEGORIES for key in members)
# The status page: the root's first row in every grouped build (docs/menu-layout.md).
# System rows first, then the current value of the pages that change the files shot;
# those rows open their page. Slots: title (the root label), root value, labels, values.
STATUS_INDEX = 974
# The status page only shows information: no row opens a page or changes a setting
# (2026-11-25; the feature values are on the category pages).
STATUS_FEATURES = ()
# Project, author and repository come first, so they are on the first screen.
STATUS_ROWS = (
    'project', 'copyright', 'github',
    'card', 'version', 'features', 'settings',
    'battery', 'focal', 'temp', 'uptime',
    'pool', 'ui_state', 'log_export', 'log_auto',
    'host',
)
STATUS_SLOTS = tuple(base + i for name in ('status', 'status2', 'status3')
                     for base, size in [BLOCKS[name]] for i in range(size))
STATUS_TITLE_SLOT, STATUS_ROOT_VALUE_SLOT = STATUS_SLOTS[:2]
# Scrolling 8-row screen ring: screen rows 0..3 keep the 8 dedicated low slots;
# screen rows 4..7 take 8 slots of the shared pool choice6 (266..273). Pool slots
# are written only while the Status page opens, draws or scrolls, never by the global refresh.
_STATUS_SHARED = shared('choice6', 'status')[1:9]
STATUS_SCREEN_LABELS = (*STATUS_SLOTS[2:6], *_STATUS_SHARED[:4])
STATUS_SCREEN_VALUES = (*STATUS_SLOTS[6:10], *_STATUS_SHARED[4:8])
STATUS_SHARED_ROWS = tuple(row for i, row in enumerate(STATUS_ROWS) if i % MAX_ROWS >= 4)
STATUS_LABEL_SLOTS = {row: STATUS_SCREEN_LABELS[i % MAX_ROWS] for i, row in enumerate(STATUS_ROWS)}
STATUS_VALUE_SLOTS = {row: STATUS_SCREEN_VALUES[i % MAX_ROWS] for i, row in enumerate(STATUS_ROWS)}
# (label right, value left) of screen rows whose longest value needs more than the usual 330 px
# (about 20 px a character): "Wonder Lantern Z30" and "CaCl2 & contributors". The rows of the
# next screen use the same boxes, so "Focal length" and "Temp LSB" must still fit on the left.
STATUS_COLUMNS = {0: (330, 334), 1: (288, 292)}
STATUS_TEXTS = dict(
    title='Status', card='Card file', host='Host', version='Version',
    features='Features', settings='Settings', copyright='Copyright', project='Project', github='GitHub',
    battery='Battery', focal='Focal length', temp='Temp LSB', uptime='Uptime',
    pool='Image pool', ui_state='UI / View', log_export='Export log', log_auto='Auto log',
    loaded='Loaded', check='Check', built_in='Built in',
    saved='Saved', not_saved='Not saved', normal='Normal',
    ready='Ready', failed='Failed', inactive='Inactive', off='OFF', on='ON',
)
# Load state the resident loader leaves in its cell (card_loader.CELL): DONE | code << 8.
CARD_LOADED = 0x8000 | 1 << 8


def root_layout(present):
    """Root rows (feature, 'sound' or category keys) and the category pages a build needs."""
    rows, categories = [], []
    for key, title, members in CATEGORIES:
        have = tuple(m for m in members if m in present)
        if not have:
            continue
        if title is None or len(have) == 1:
            rows.extend(have)
        else:
            rows.append(key)
            categories.append(dict(key=key, title=title, members=have, index=CATEGORY_PAGES[key],
                                   title_slot=CATEGORY_TITLE_SLOTS[key]))
    if len(rows) == 1 and categories:
        return list(categories[0]['members']), []
    return rows, categories
# Historical allocation order of the function slots; the sound's own slots are
# interleaved here because they were allocated together before the split.
SLOT_ORDER = ('get', 'cas', 'validate', 'convert', 'load', 'start', 'stop', 'trigger', 'complete', 'open',
              'config', 'data', 'shot', 'ensure', 'labels', 'render', 'action', 'row', 'getter', 'route',
              'show_error', 'save_settings', 'restore_settings', 'settings_close',
              'dismiss_error', 'page_return', 'touch_page', 'rescale', 'load_buffer', 'rescale_buffer', 'queue',
              'half_keys', 'half_request', 'half_af', 'half_tick', 'half_play', 'half_alloc', 'half_select',
              'half_restore', 'half_preview')
TEXT_ORDER = ('entry', 'title', 'empty', 'current', 'missing', 'read', 'invalid', 'close',
              'busy', 'queue', 'audio', 'ok', 'save')
FRAMEWORK_TEXTS = dict(entry='Extensions', title='Extensions', empty='', current='*', ok='OK',
                       save='Settings not saved')
# Error popup messages by RESULT code; codes 1-7 belong to the sound.
ERROR_KEYS = ('empty', 'missing', 'read', 'invalid', 'close', 'busy', 'queue', 'audio', 'save', 'og_vr',
              'burst_format', 'burst_off', 'burst_peer', 'burst_busy')
# Without the sound the popup sits right after the framework header and root page.
PLAIN_POPUP_OFFSET = WAV_OFFSET

# A menu object (scatter RAM) holds at +16 a pointer to its 5-word callback record;
# the first word is the page init callback the menus replace.
SEED_RECORD_BYTES = 20


def menu_paths(group, categories, category_ids, by_key):
    """Per page key, the rows to activate from the root: page, row, control id and the page it opens."""
    paths = {}
    if group.get('status'):
        paths['status'] = [dict(page=PAGE_INDEX, row=group['status']['root_row'],
                                control_id=category_ids['status'], opens=STATUS_INDEX)]
    for key in by_key:
        target = by_key[key]['index']
        cat = next((c for c in categories if key in c['members']), None)
        if cat:
            paths[key] = [dict(page=PAGE_INDEX, row=cat['root_row'], control_id=category_ids[cat['key']], opens=cat['index']),
                          dict(page=cat['index'], row=cat['members'].index(key), control_id=category_ids[key], opens=target)]
        elif key in group['order']:
            paths[key] = [dict(page=PAGE_INDEX, row=group['order'].index(key), control_id=category_ids[key], opens=target)]
    return paths


def seed_record(plan, menu_object, callback, name):
    record = plan.image.words(menu_object + 16, 1)[0]
    if getattr(plan, 'card', False):
        # The records sit in EG flash the camera cannot write. Card builds give
        # the object a RAM copy of its record instead (the object itself is RAM).
        copy = plan.copy_table(record, SEED_RECORD_BYTES, [(0, struct.pack('<I', callback | 1), None)])
        plan.edit(menu_object + 16, struct.pack('<I', copy), f'{name}: RAM record', struct.pack('<I', record))
    else:
        plan.edit(record, struct.pack('<I', callback | 1), name)


def add(plan, sound=True, menu_tab=False, modules=False, mods=False, bitrate=False, aspect=False, zebra=False, stamp=False, grain=False, plut=False, soft=False, skin=False, portrait=False, nef=False, gyro=False, trk3d=False, afcol=False, aftrk=False, enhance=False, mfassist=False, flock=False, netpr=False, level=False, cdisp=False, rednight=False, star=False, isodbl=False, shield=False, trkrec=False, jumpcf=False, tcptst=False, fnkey=False, imenu=False, wireless=False, aspect_trace=False, aspect_border=False, aspect_border_diagnostic=False, aspect_border_lease=False, aspect_mask=False, aspect_mask_trial=False, aspect_native_lv=False, precapture_probe=False, precapture=False, cmos_dump=False, cmos_trace=False, cmos_spi=False, cmos_window=False, live_photo=False, lut_sd=False, lut_cube_text=None, lut_size=17,
        build_tag='dev', resident_id=None, feature_count=None, native_og=False, open_gate=False, hq1080=False, facev2=False, birdv1=False, tonemode=False, modelook=False, burst=None):
    bird_area = birdv1 and os.environ.get('WL_BIRD_320') == 'flow'
    if cdisp and level:
        raise ValueError('Custom DISP replaces the standalone Level type page: choose one')
    if lut_sd and (wireless or bitrate or precapture_probe):
        raise ValueError('SD LUT research menu requires the independent experimental page slot')
    if precapture_probe and (wireless or bitrate):
        raise ValueError('JPG capture probe needs the independent experimental page slot')
    if sum(map(bool, (cmos_dump, cmos_trace, cmos_spi, cmos_window))) > 1:
        raise ValueError('Choose one CMOS research page: dump, trace, spi or window')
    cmos_dump = cmos_dump or cmos_trace or cmos_spi or cmos_window
    if cmos_dump and (wireless or bitrate or precapture_probe or lut_sd):
        raise ValueError('CMOS data dump needs the independent experimental page slot')
    if (precapture or live_photo) and not getattr(plan, 'card', False):
        raise ValueError('Pre-capture and Live Photo need a card build')
    if open_gate and cmos_dump:
        raise ValueError('Open gate and the CMOS research pages are the same code: choose one')
    if wireless and bitrate:
        raise ValueError('Wireless research menu and bitrate menu currently share one owned page slot')
    if mods and modules:
        raise ValueError('The card Mods page and the research SD module host share one text slot block')
    bitrate = bitrate or wireless or precapture_probe or lut_sd or cmos_dump
    # A menu tab is always grouped, so its root has the status page even without feature pages.
    grouped = bool(sound or menu_tab or modules or mods or bitrate or aspect or zebra or fnkey or imenu or stamp or grain or plut or soft or skin or portrait or nef or gyro or trk3d or afcol or aftrk or mfassist or flock or netpr or level or cdisp or rednight or star or isodbl or shield or trkrec or jumpcf or facev2 or birdv1 or tonemode or modelook or precapture or live_photo or open_gate or tcptst)
    if not grouped:
        raise ValueError('The extension menu needs the shutter sound or at least one feature page')
    if sound:
        from ..sound import shutter_sound
    im = plan.image
    if im.read(STATE_ANCHOR, 44) != bytes(44):
        raise ValueError('The extension menu state requires the unused stock page-zero slot')
    setup_header = list(im.words(SETUP_META_SOURCE, 7))
    if setup_header[5] & 65535 != 38:
        raise ValueError('Unexpected stock settings row count')
    # Copy a valid native callback table into the private state prefix. Page 0
    # remains absent from the flash layout; only its unused RAM pointer anchors
    # this allocation after opening the menu. No Camera Status page is registered.
    anchor_table = im.words(0xC1832D50 + 16, 1)[0]
    sizes = {'get': 128, 'cas': 96, 'open': 192, 'ensure': 512, 'labels': 1024, 'render': 576,
             'action': 768, 'row': 256, 'getter': 256, 'route': 320}
    sizes.update(ensure=768, action=1024, getter=384, show_error=192)
    sizes['dismiss_error'] = 96
    sizes['page_return'] = 96
    sizes['touch_page'] = 48
    from . import config_store
    if sound:
        sizes.update(shutter_sound.SIZES)
    sizes = {name: sizes[name] for name in SLOT_ORDER if name in sizes}
    sizes.update(config_store.SIZES)
    if aspect:
        sizes.update(ensure=1024, getter=512, route=448, row=384)
    if grouped:
        sizes.update(ensure=1280, getter=640, route=640, action=1280)
    if stamp:
        sizes.update(ensure=1536, getter=768, route=768, action=1536)
    if nef:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    if grain:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    if plut:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    if soft:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128,
                     render=sizes['render'] + 64)
    if skin:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    if modelook:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128, labels=sizes['labels'] + 32)
    if star:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128,
                     labels=sizes['labels'] + 64, render=sizes['render'] + 64)
    if rednight:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    if fnkey:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    for _ in filter(None, (precapture, live_photo, open_gate, mfassist, shield, trkrec, jumpcf, tcptst, facev2, birdv1, tonemode, modelook, burst)):
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128)
    if imenu:
        sizes.update(ensure=sizes['ensure'] + 32)
    if mods:
        # Two pages (the list and a mod's page).
        sizes.update(ensure=sizes['ensure'] + 256, getter=sizes['getter'] + 128,
                     route=sizes['route'] + 128, action=sizes['action'] + 256)
    if cdisp:
        # Two pages (Custom DISP root and the shared DISP 0..3 options subpage).
        sizes.update(ensure=sizes['ensure'] + 256, getter=sizes['getter'] + 128,
                     route=sizes['route'] + 128, action=sizes['action'] + 256,
                     render=sizes['render'] + 64)
    # The draw dispatch of the pages (menu/ui.py page_draw).
    sizes.update(render=sizes['render'] + 640)
    has_picker = bool(enhance or sound or zebra or soft or grain or stamp or gyro or cdisp or cmos_window or precapture or live_photo or shield or trkrec or jumpcf or modelook or burst)
    if has_picker:
        sizes.update(ensure=sizes['ensure'] + 128, getter=sizes['getter'] + 64,
                     route=sizes['route'] + 64, action=sizes['action'] + 128,
                     render=sizes['render'] + 64)
    # Research builds keep their single-purpose page inside the custom menu only.
    present = {key for key, on in dict(modules=modules, mods=mods, bitrate=bitrate, aspect=aspect, zebra=zebra, fnkey=fnkey, stamp=stamp, grain=grain, plut=plut, plutst=plut, fastlut=plut, np3=plut, soft=soft, skin=skin,
               portrait=portrait, nef=nef, gyro=gyro, trk3d=trk3d, afcol=afcol, aftrk=aftrk, mfassist=mfassist, flock=flock, netpr=netpr, level=level, cdisp=cdisp, rednight=rednight, star=star, isodbl=isodbl, shield=shield, trkrec=trkrec, jumpcf=jumpcf, facev2=facev2, birdv1=birdv1, tonemode=tonemode, modelook=modelook, tcptst=tcptst, precap=precapture, live=live_photo, og=open_gate, sound=sound).items() if on}
    if burst:
        if not menu_tab:
            raise ValueError('Burst selector requires a menu tab')
        present.add('burst')
    root_keys, categories = root_layout(present) if grouped else ([], [])
    card = bool(getattr(plan, 'card', False))
    status = None
    if grouped:
        from . import diag
        # Card builds show the loader's result and the resident id; flash builds have neither.
        system = STATUS_ROWS
        status = dict(key='status', title=STATUS_TEXTS['title'], index=STATUS_INDEX, title_slot=STATUS_TITLE_SLOT,
                      system=system, members=tuple(k for k in STATUS_FEATURES if k in present), card=card,
                      banner_debug=getattr(plan, 'banner_debug', None))
        root_keys = ['status'] + list(root_keys)
        sizes.update(ensure=sizes['ensure'] + 96, getter=sizes['getter'] + 48, route=sizes['route'] + 64,
                     action=sizes['action'] + 128 + 64 * len(status['members']),
                     labels=sizes['labels'] + 384, show_error=sizes['show_error'] + 64,
                     render=sizes['render'] + 64, status_info=96, rows_build_hook=320)
        sizes.update(diag.SIZES)
    if categories:
        n = len(categories)
        members = sum(len(cat['members']) for cat in categories)
        sizes.update(ensure=sizes['ensure'] + 64 * n, getter=sizes['getter'] + 48 * n,
                     route=sizes['route'] + 32 * n, action=sizes['action'] + 96 * n + 64 * members,
                     labels=sizes['labels'] + 32 * n)
    direct_keys = present.copy()
    if wireless or lut_sd or precapture_probe or cmos_dump:
        direct_keys.clear()  # Research pages can reuse the bitrate slot.
    if bird_area:
        from ..photo import bird_area as ba
        direct_keys.discard('birdv1')  # Already in the two stock AF-area lists.
        sizes.update(select_bird_af0=128, select_bird_af1=128)
    native_menus = []
    for name, obj, count, keys in NATIVE_MENUS:
        if burst and name == 'photo':
            keys += ('burst',)
        selected = tuple(k for k in keys if k in direct_keys)
        if name == 'setup' and not menu_tab:
            selected = ('root',) + selected  # Preserve the original Extensions entry at row 38.
        if selected:
            native_menus.append((name, obj, count, selected))
    if native_menus or gyro or cmos_window or open_gate or tcptst or bird_area:
        sizes.update(row=1024)
    if tcptst:
        sizes.update(select_playback=128, row=1280)
    # Native menu reservations establish the base size. Keep room for the
    # additional owned page even when the build also adds native entries.
    if modelook:
        sizes['row'] += 64
    if bird_area:
        sizes['row'] = 1792
    if gyro:
        sizes['select_evr'] = 128
        sizes['row'] += 128
    for name, _, _, keys in native_menus:
        if name != 'setup':
            sizes[f'select_{name}'] = 128
        sizes[f'init_{name}'] = 128
        sizes.update({f'direct_{key}': 96 for key in keys if key != 'root'})
        # One object test and descriptor refresh per list, plus one ID test per row.
        sizes['row'] += 80 + 16 * len(keys)
    f = {name: plan.alloc(bytes(size)) for name, size in sizes.items()}
    from . import text as ui_text
    if grain:
        # Its title uses characters outside the stock fonts; only builds with the page add them.
        from ..photo.film_grain_ui import TITLE
        plan.feature_labels = getattr(plan, 'feature_labels', ()) + (TITLE,)
    text_resources = ui_text.prepare(plan, f)
    own_indexes = [PAGE_INDEX, POPUP_INDEX]
    tables = {i: plan.alloc(bytes(32)) for i in own_indexes}
    metas = {i: plan.alloc(bytes(28)) for i in own_indexes}
    texts = dict(FRAMEWORK_TEXTS)
    if sound:
        texts.update(shutter_sound.TEXTS)
    strings = {key: text_resources.alloc(texts[key]) for key in TEXT_ORDER if key in texts}
    for cat in categories:
        strings[f"category_{cat['key']}"] = text_resources.alloc(cat['title'])
    if status:
        from ..card import loader as card_loader
        status['strings'] = {key: text_resources.alloc(text) for key, text in STATUS_TEXTS.items()}
        status['strings']['host_value'] = text_resources.alloc(f'C 1.20 / v{card_loader.VERSION}')
        status['strings']['version_value'] = text_resources.alloc(build_tag)
        status['build_tag'] = build_tag
        status['features'] = total = feature_count if feature_count is not None else len(present)
        status['strings']['features_value'] = text_resources.alloc(f'{total} features', (f'{total} 项', f'{total} 項'))
        status['strings']['copyright_value'] = text_resources.alloc('CaCl2 & contributors')
        status['strings']['project_value'] = text_resources.alloc('Wonder Lantern Z30')
        status['strings']['github_value'] = text_resources.alloc('WonderLantern')
        status['string'] = status['strings']['title']
    if sound:
        sound_paths = shutter_sound.prepare(plan)
    if gyro and open_gate:
        strings['og_vr'] = text_resources.alloc('Exit Open gate first', ('请先退出 Open gate', '請先退出 Open gate'))
    if burst:
        strings['burst_format'] = text_resources.alloc('Use silent JPEG', ('请用静音摄影和纯 JPEG', '請用靜音攝影和純 JPEG'))
        strings['burst_off'] = text_resources.alloc('Exit burst first', ('请先退出高速连拍', '請先退出高速連拍'))
        strings['burst_peer'] = text_resources.alloc('Exit Pre/Live first', ('请关闭预拍摄和实况照片', '請關閉預拍攝和實況照片'))
        strings['burst_busy'] = text_resources.alloc('Check card or wait', ('请检查存储卡或稍后重试', '請檢查記憶卡或稍後重試'))
    errors = plan.alloc(struct.pack(f'<{len(ERROR_KEYS)}I', *[strings.get(k, strings['empty']) for k in ERROR_KEYS]))
    # Settings is a child of the native tab container. Returning to the
    # settings object directly skips reconstruction of the shared sidebar.
    # Match native settings leaf pages by parenting to that container.
    setup_parent = im.words(SETUP_OBJECT + 4, 1)[0]
    template = plan.alloc(struct.pack('<11I', (PAGE_INDEX << 16) | 2, setup_parent, 0, 0,
                                    tables[PAGE_INDEX], 0, 0, 0, 0, 0, metas[PAGE_INDEX]))
    child_templates = {i: plan.alloc(struct.pack('<11I', (i << 16) | 2, 0, 0, 0, tables[i],
                                                0, 0, 0, 0, 0, metas[i])) for i in own_indexes[1:]}
    def declare(index):
        if burst and index in tables:
            raise ValueError(f'Conflicting burst build page {index}')
        tables[index], metas[index] = plan.alloc(bytes(32)), plan.alloc(bytes(28))
        child_templates[index] = plan.alloc(struct.pack('<11I',
            (index << 16) | 2, 0, 0, 0, tables[index], 0, 0, 0, 0, 0, metas[index]))
    # The one place a feature page is registered. Each entry names its module,
    # how many rows it shows and how its state restores; the state block,
    # control IDs, root row and all native routing derive from this list.
    pages = []
    popup_offset = POPUP_OFFSET if sound else PLAIN_POPUP_OFFSET
    fixed_end = NEW_SIZE if sound else popup_offset + 44
    if modules:
        # The ABI-2 menu adapter derives the root from the fixed module context.
        from ..modules import host as mh
        fixed_end = mh.ALLOCATION_SIZE
    cfg_buf_offset = (fixed_end + 63) & ~63
    cfg_lock_offset = cfg_buf_offset + config_store.BUF_BYTES
    allocation_size = cfg_lock_offset + 64
    cfg_paths = config_store.prepare(plan)
    def register(key, module, rows=None, prefix=None, restore=(), value_slot=None, prepare=None, refresh_blocks=(),
                 **options):
        """What the page's <prefix>_labels writes in the global refresh: its root label and value,
        plus every slot of REFRESH_BLOCKS (names in menu/slots.py BLOCKS) when it also rewrites its
        own title / rows there. These go through check_refresh with the framework's own, so a block
        in a shared pool or owned by another page fails the build; tests/test_menu_slot_pages.py
        runs each _labels and checks it writes nothing else."""
        nonlocal allocation_size
        # A settings page is a declaration (menu/page.py ListPage); its module adds what it drives.
        spec = module if isinstance(module, ListPage) else getattr(module, 'PAGE', module)
        if key == 'precap' and hasattr(plan, 'fast_pre'):
            spec = module.COMBINED
        rows = rows or spec.ROWS
        declare(module.PAGE_INDEX)
        page = prepare() if prepare else module.prepare(plan, f, text_resources, allocation_size, **options)
        value_slot = value_slot or spec.CURRENT_SLOT
        page.update(key=key, module=module, spec=spec, draw=getattr(spec, 'draw', None), rows=rows, index=module.PAGE_INDEX, functions=prefix or key,
                    restore=restore, template=child_templates[module.PAGE_INDEX],
                    fd_offset=page.get('fd_offset', 4), root_slot=spec.ROOT_SLOT,
                    value_slot=value_slot,
                    refresh_slots=(spec.ROOT_SLOT, value_slot) + tuple(
                        slot for name in refresh_blocks
                        for slot in range(BLOCKS[name][0], BLOCKS[name][0] + BLOCKS[name][1])))
        if page['allocation_size'] < allocation_size:
            raise ValueError(f'{key}: menu allocation moved backwards')
        allocation_size = page['allocation_size']
        pages.append(page)
        return page
    if has_picker:
        from . import picker as pk
        picker_page = register('picker', pk, pk.ROWS,
                               prepare=lambda: pk.prepare(plan, f, text_resources, allocation_size, metas[pk.PAGE_INDEX]))
        picker_page['draw'] = 'picker_page_labels'
    if sound:
        from ..sound import ui as snd
        register('sound', snd, restore=('restore_settings',))
    if modules:
        register('modules', mh, 4, prefix='module', value_slot=mh.STATUS_SLOT)
    if mods:
        # Card Core (Phase 4): the MODS.LST list and the page of the chosen mod.
        from ..card import mods_ui
        mods_list, mods_detail = mods_ui.prepare(plan, f, text_resources, allocation_size)
        register('mods', mods_ui.LIST, mods_ui.LIST_ROWS, prepare=lambda: mods_list)['draw'] = 'mods_rows'
        register('modsd', mods_ui.DETAIL, mods_ui.DETAIL_ROWS, prepare=lambda: mods_detail)['draw'] = 'modsd_rows'
        mods_detail['parent_offset'] = mods_list['page_offset']
    if bitrate:
        if lut_sd:
            from ..lut import ui as bu
        elif precapture_probe:
            from ..research import precapture_probe as bu
        elif cmos_window:
            from ..research import cmos_window as bu
        elif cmos_spi:
            from ..research import cmos_spi as bu
        elif cmos_trace:
            from ..research import cmos_trace as bu
        elif cmos_dump:
            from ..research import cmos_dump as bu
        elif wireless:
            from ..research import wireless_ui as bu
        else:
            from ..video import bitrate_ui as bu
        video = register('bitrate', bu, getattr(bu, 'ROWS', 4 if wireless or lut_sd else 3), restore=('bitrate_restore',),
                         refresh_blocks=('video',) + getattr(bu, 'REFRESH_BLOCKS', ()),
                         **(dict(cube_text=lut_cube_text, size=lut_size) if lut_sd else {}),
                         **(dict(native_og=True) if native_og and cmos_window else {}))
        video['default'] = video.get('default', 2)
    if grain and aspect:
        # Both write into the NEF crd XMP block at its closing 0x101B86B4: the aspect gate
        # calls the grain elements first (inside crd:), film_grain.add_crd fills this hook.
        from ..photo.film_grain import CRD_HOOK_BYTES
        f['grain_crd'] = plan.alloc(bytes(CRD_HOOK_BYTES))
    if aspect:
        from ..aspect import ui as au
        register('aspect', au, restore=('aspect_restore', 'aspect_sync'), trace=aspect_trace,
                 border=aspect_border, border_diagnostic=aspect_border_diagnostic, border_lease=aspect_border_lease,
                 mask=aspect_mask, mask_trial=aspect_mask_trial, native_lv=aspect_native_lv)
    if fnkey:
        # Experimental: which Fn button carries "Highlight display" (photo/fn_zebra.py). The
        # choice lives in the stock f2 lists; this page only holds the state and WL-FNKEY.CFG,
        # so it is in no category and no menu row opens it.
        from ..photo import fn_zebra as fk
        register('fnkey', fk, restore=('fnkey_restore',), star=star)
    if star:
        from ..liveview import starlight
        register('star', starlight)
    if portrait:
        from ..portrait import menu as pm
        register('portrait', pm, restore=('portrait_restore',))
    if zebra:
        from ..photo import zebra_ui as zu
        register('zebra', zu, restore=('zebra_restore',))
    if stamp:
        from ..photo import date_stamp_ui as su
        register('stamp', su, restore=('stamp_restore',))
    if grain:
        from ..photo import film_grain_ui as gr
        register('grain', gr, restore=('grain_restore',))
    if plut:
        from ..photo import photo_lut_ui as pl
        # The list rows are written while the page opens or draws (plut_rows), never in the
        # global refresh; the strength is its own row and page right under it.
        register('plut', pl, pl.ROWS, restore=('plut_restore',))['draw'] = 'plut_rows'
        from ..photo import photo_lut_strength_ui as pst
        register('plutst', pst)
        from ..photo import fast_lut_ui
        register('fastlut', fast_lut_ui, restore=('fastlut_restore',))
        from ..photo import cloud_np3_ui as np3u
        register('np3', np3u, np3u.ROWS, restore=('np3_restore', 'color_restore'))['draw'] = 'np3_rows'
    if soft:
        from ..photo import soft_focus_ui as sf
        register('soft', sf, restore=('soft_restore',))
    if skin:
        from ..photo import skin_soften_ui as sk
        register('skin', sk, restore=('skin_restore',))
    if nef:
        from ..nef import ui as nu
        register('nef', nu, restore=('nef_restore',), refresh_blocks=('nef',))
    if gyro:
        from ..gyro import ui as gu
        register('gyro', gu, restore=('gyro_restore', 'gyro_normalize'), refresh_blocks=('gyroflow',))
    if trk3d:
        # A direct row in the stock photo shooting menu, and a row of the focus category.
        from ..tracking3d import ui as fu
        register('trk3d', fu, restore=('trk3d_restore',))
    if afcol:
        # Also a direct photo-menu row and a row of the focus category.
        from ..photo import af_frame_colour_ui as au_col
        register('afcol', au_col, restore=('afcol_restore',))
    if aftrk:
        # AF-C tracking: a direct photo-menu row and a row of the focus category.
        if enhance:
            from ..photo import af_enhance_ui as at
        else:
            from ..photo import af_tracker_ui as at
        register('aftrk', at, restore=('aftrk_restore',))
    if mfassist:
        from ..photo import mf_assist_ui as mf
        register('mfassist', mf, restore=('mfassist_restore',))
    if shield:
        # Subject shield (docs/subject-shield.md): OFF / ON, with the experimental rows (alone: a root row).
        from ..photo import subject_shield_ui as ssu
        register('shield', ssu, restore=('shield_restore',))
    if trkrec:
        # Track recovery (docs/track-recover.md): OFF / ON, next to the subject shield.
        from ..photo import track_recover_ui as tru
        register('trkrec', tru, restore=('trkrec_restore',))
    if burst:
        register('burst', burst)
        picker_page['on_show'] = burst.picker_setup
    if jumpcf:
        # AF jump confirm (docs/af-jump-confirm.md): OFF / ON / Compare, in Photo (the focus page is full).
        from ..photo import af_jump_confirm_ui as ajc
        register('jumpcf', ajc, restore=('jumpcf_restore',))
    if facev2:
        from ..photo import face_v2_ui as fv2
        register('facev2', fv2, restore=('facev2_restore',))
    if birdv1:
        from ..photo import bird_v1_ui as bv1
        register('birdv1', ba if bird_area else bv1, restore=('birdv1_restore',))
    if tonemode:
        from ..video import tone_mode_ui as tmu
        register('tonemode', tmu, restore=('tonemode_restore',))
    if modelook:
        # Per-mode look memory (docs/mode-look-memory.md): OFF / ON, a row of the Image effects category.
        from ..photo import mode_look_memory_ui as mlm
        register('modelook', mlm, restore=('modelook_restore',))
    if tcptst:
        # Sharing trials (research/tcp_test.py): with the experimental rows (alone: a root row).
        from ..research import tcp_test_ui as ttu
        airdrop = 'airdrop' in plan.features['tcp_test']
        phones = register('tcpph', ttu.PHONES_PAGE)          # opened from the next one
        phones['parent_offset'] = register('tcptst', ttu.SHARING_PAGE if airdrop else ttu)['page_offset']
    if flock:
        # Focus limit: a row of the focus category; the payload keeps its own file.
        from ..photo import focus_lock_ui as fl
        register('flock', fl, entries=plan.focus_lock_entries)
    if level:
        # Level type (v98): Stock / Type A, a row of the focus category; focus-lock's payload draws it.
        from ..photo import level_ui as lu
        register('level', lu, restore=('level_restore',))
    if cdisp:
        # Custom DISP (Z5-style per-DISP customization): root page + shared DISP 0..3 subpage.
        from ..liveview import custom_disp_ui as cdu
        cdisp_root, cdisp_detail = cdu.prepare(plan, f, text_resources, allocation_size)
        register('cdisp', cdu.ROOT, restore=('cdisp_restore',),
                 prepare=lambda: cdisp_root)
        register('cdispd', cdu.DETAIL,
                 prepare=lambda: cdisp_detail)
        cdisp_detail['parent_offset'] = cdisp_root['page_offset']
    if rednight:
        # Astro Red Night Mode: pure red LCD Output Y2R matrix (OFF / Red light / Dim red / Ultra-dim).
        from ..liveview import red_night_ui as rnu
        register('rednight', rnu, restore=('rednight_restore',))
    if isodbl:
        # ISO double press -> Auto ISO (v100): Enable / Disable, a row of the photo category.
        from ..photo import iso_double_click_ui as idu
        register('isodbl', idu, restore=('isodbl_restore',))
    if precapture:
        # Pre-capture (docs/jpeg-precapture-queue.md): OFF / 3 / 5 frames, a row of the photo category.
        from ..research import precapture_ui as pcu
        register('precap', pcu, restore=('precap_restore',))
    if live_photo:
        # Live Photo (docs/live-photo.md): OFF / ON, a row of the photo category.
        from ..research import live_photo_ui as lpu
        register('live', lpu, restore=('live_restore',))
    if open_gate:
        # Open gate (docs/open-gate-32-readout.md): state only, its rows are in the stock frame size list.
        from ..research import open_gate as og
        register('og', og, og.ROWS, refresh_blocks=('open_gate',) + ('hq1080',) * hq1080,
                 restore=('hq_restore',) * hq1080,
                 prepare=lambda: og.prepare(plan, f, text_resources, allocation_size, hq=hq1080))
    if netpr:
        # Network priority (v96): always a root row; the IMU tick applies it.
        from ..connect import net_priority_ui as npu
        register('netpr', npu, restore=('netpr_restore',))
    # State-only blocks: no page, only bytes after the pages and a restore call in ensure.
    states = []
    if imenu:
        # Experimental: the i menu's second page (photo/imenu_page2.py).
        from ..photo import imenu_page2 as ip
        states.append(ip.prepare_state(plan, f, allocation_size,
                                       items=ip.built_items(aspect=aspect, grain=grain, plut=plut, np3=plut, stamp=stamp, soft=soft, skin=skin)))
        allocation_size = states[-1]['allocation_size']
    by_key = {page['key']: page for page in pages}
    # Scan stock row IDs now: direct rows need theirs before the row hook assembles.
    used = set()
    for index in range(955):
        page = im.words(0xC1832D24 + index * 44, 11)
        if not any(page):
            continue
        meta = im.words(page[10], 7)
        for row in range(meta[5] & 65535):
            used.add(struct.unpack('<H', im.read(meta[3] + row * 28 + 24, 2))[0])
    # Direct rows take IDs from the top so page IDs do not depend on which menus exist.
    native_ids = (i for i in range(0x2FFF,0x2400,-1) if i not in used)
    native = []
    if bird_area:
        for bank, (obj, count, *_) in enumerate(ba.PAGES):
            native.append(dict(name=f'bird_af{bank}', object=obj, first_row=count, keys=(),
                               select=f'select_bird_af{bank}', custom=True, bird_area=bank,
                               ids=(next(native_ids),)))
    for name, page_object, stock_rows, keys in native_menus:
        for key in keys:
            if key != 'root':
                by_key[key]['direct'] = True
        native.append(dict(name=name, object=page_object, first_row=stock_rows, keys=keys,
                           select='entry_select' if name == 'setup' else f'select_{name}',
                           ids=tuple(ENTRY_ID if key == 'root' else next(native_ids) for key in keys)))
    if gyro:
        from ..gyro import native as gyro_native
        native.append(dict(name='evr', object=gyro_native.OBJECT, first_row=2, keys=(),
                           select='select_evr', custom=True, ids=(next(native_ids), next(native_ids))))
    if cmos_window or open_gate:
        # Open gate rows in the stock Frame size/frame rate list (research/cmos_window.py).
        from ..research import cmos_window as cw
        native.append(dict(name='framesize', object=cw.FRAME_PAGE, first_row=cw.FRAME_ROWS, keys=(),
                           select='select_framesize', custom=True,
                           ids=tuple(itertools.islice(native_ids, len(cw.OG_LABELS) * (1 + bool(hq1080))))))
    if tcptst:
        # One control ID per send action in the stock playback i menu.
        native.append(dict(name='playback', object=ttu.PLAYBACK_MENU, first_row=ttu.PLAYBACK_ROWS, keys=(),
                           select='select_playback', custom=True, install=ttu.install_playback_row,
                           ids=tuple(itertools.islice(native_ids, 2 if airdrop else 1))))
    group = None
    if grouped:
        order = list(root_keys)
        group = dict(order=order, allocation_size=allocation_size, labels={}, values={})
        for cat in categories:
            declare(cat['index'])
            cat.update(page_offset=group['allocation_size'], template=child_templates[cat['index']],
                       root_row=order.index(cat['key']), string=strings[f"category_{cat['key']}"],
                       first_id_word=plan.alloc(bytes(4)))   # filled once the row IDs are claimed
            group['allocation_size'] += 44
            group['labels'][cat['key']], group['values'][cat['key']] = cat['title_slot'], EMPTY_SLOT
        group['categories'] = categories
        if status:
            declare(STATUS_INDEX)
            diag_offset = (group['allocation_size'] + 48 + 63) & ~63
            status.update(page_offset=group['allocation_size'], template=child_templates[STATUS_INDEX],
                          root_row=order.index('status'), first_id_word=plan.alloc(bytes(4)),
                          flag_offset=group['allocation_size'] + 44,   # set once a settings save failed
                          diag_offset=diag_offset)
            group['allocation_size'] = diag_offset + diag.DIAG_STATE_BYTES
            group['labels']['status'], group['values']['status'] = STATUS_TITLE_SLOT, STATUS_ROOT_VALUE_SLOT
        group['status'] = status
        for page in pages:
            group['labels'][page['key']], group['values'][page['key']] = page['root_slot'], page['value_slot']
            cat = next((cat for cat in categories if page['key'] in cat['members']), None)
            if cat:
                page.update(category=cat, category_row=cat['members'].index(page['key']),
                            parent_offset=cat['page_offset'])
            elif page['key'] in order:
                page['root_row'] = order.index(page['key'])
            if status and page['key'] in status['members']:
                page['status_row'] = len(status['system']) + status['members'].index(page['key'])
        if modules and 'root_row' in by_key.get('modules', {}):
            plan.features['module_host']['root_row'] = by_key['modules']['root_row']
    # Per-page slot ownership: what the global refresh writes must not be in a shared pool,
    # and no slot may be written there by two pages (menu/slots.py check_refresh).
    refresh = {'framework': [ENTRY_SLOT, TITLE_SLOT, EMPTY_SLOT, CURRENT_SLOT, POPUP_BODY_SLOT, POPUP_OK_SLOT]}
    if grouped:
        for key in group['labels']:
            if group['labels'][key] != EMPTY_SLOT:
                refresh.setdefault(key, []).append(group['labels'][key])
            if group['values'][key] != EMPTY_SLOT:
                refresh.setdefault(key, []).append(group['values'][key])
        if status:
            refresh['status'] += [slot for row in status['system'] if row not in STATUS_SHARED_ROWS
                                  for slot in (STATUS_LABEL_SLOTS[row], STATUS_VALUE_SLOTS[row])]
    for page in pages:      # what each page's _labels declares it writes (register refresh_slots)
        refresh.setdefault(page['key'], []).extend(slot for slot in page['refresh_slots'] if slot != EMPTY_SLOT)
    check_refresh(refresh)
    codes = shutter_sound.code(plan, f, sound_paths, anchor_table) if sound else {}
    codes.update(config_store.code(f, cfg_paths, cfg_buf_offset, cfg_lock_offset))
    if status:
        diag_data = diag.prepare_data(plan, diag.session_line(status, resident_id))
        status_label_table = plan.alloc(struct.pack(
            f'<{len(STATUS_ROWS)}I', *(status['strings'][k] for k in STATUS_ROWS)))
        status_screen_slots = plan.alloc(struct.pack(
            f'<{2 * MAX_ROWS}H', *STATUS_SCREEN_LABELS, *STATUS_SCREEN_VALUES))
        codes.update(diag.build_code(
            f, status, status['diag_offset'], diag_data, status_label_table, status_screen_slots))
    # Screen-ring lists (menu/scroll.py): their row writers follow every stock window move.
    row_writers = ([(STATUS_INDEX, 'status_rows')] if status else []) + [
        (page['index'], page['draw']) for page in pages if page['rows'] > MAX_ROWS and page.get('draw')]
    if row_writers:
        codes['rows_build_hook'] = scroll.hook_code(f, row_writers)
    from .ui import ui_code
    codes.update(ui_code(f, strings, errors, anchor_table, template, child_templates, pages,
                         sidebar_parent=setup_parent, group=group,
                         popup_offset=popup_offset, allocation_size=cfg_lock_offset + 64,
                         states=states,
                         ensure_root=menu_tab))
    c = constant
    call = lambda name: invoke(f[name])
    owned_pages = own_indexes + [page['index'] for page in pages]
    owned_pages += [cat['index'] for cat in categories] + ([STATUS_INDEX] if status else [])
    row_menus = [*native, burst.release_menu] if burst else native
    codes['row'] = ui_text.row_code(f, owned_pages, row_menus)
    for menu in native:
        if menu.get('custom'):
            continue
        # Stock menu leaves parent to the tab container, whose current child is the
        # menu the row was opened from, so back and a confirmed choice both return there.
        for key in menu['keys']:
            if key == 'root':
                continue
            page = by_key[key]
            # With no LUT selected, the native strength shortcut should
            # first let the user choose a LUT. Never select one for them.
            prerequisite = ''
            if key == 'plutst':
                prerequisite = f"""mov r4,r0;{call('plut_get')}cbz r0,done;
                    ldr r1,[r0];cbnz r1,ready;{call('direct_plut')}b done;
                    ready:mov r0,r4;"""
            codes[f'direct_{key}'] = f"""push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;
                {prerequisite}
                {c('r1',page['page_offset'])}add r0,r0,r1;{c('r1',setup_parent)}str r1,[r0,#4];
                {call(page['functions']+'_open')}done:movs r0,#0;pop {{r4,pc}};"""
        original = im.words(im.words(menu['object'] + 16, 1)[0], 1)[0]
        codes[f"init_{menu['name']}"] = f"""push {{r0-r4,lr}};{call(menu['select'])}{call('labels')}
            pop {{r0-r4,lr}};{c('r12',original|1)}bx r12;"""
    # Template with a blank value field, taken from the last original setup row.
    entry = im.read(setup_header[3] + 37 * 28, 28)
    code_sizes = {}
    for name, source in codes.items():
        try:
            raw = assemble(source, f[name], sizes[name])
        except ValueError as error:
            raise ValueError(f'{name}: {error}') from error
        plan.put(f[name], raw)
        code_sizes[name] = len(raw)
    zero = plan.alloc(bytes.fromhex('00207047 01207047'))

    # Retain native navigation handlers. Never copy firmware-update/device
    # callbacks into owned pages for unrelated messages.
    source_events = []
    for n in range(200):
        row = im.words(0x1140ED20 + n * 16, 4)
        source_events.append(row)
        if row[0] == 0x31E:
            break
    else:
        raise ValueError('Missing native event-map terminator')
    navigation = {0x1045FA81, 0x1045FA83, 0x1045FAA9, 0x1045FA65,
                  0x1045FA71, 0x1045FA7D, 0x1045FAF7}
    def events(callback, up=None, down=None):
        words = []
        for event, fn, predicate, destination in source_events:
            if event in (0x256, 0x25B, 0x26F, 0x27E):
                fn, predicate, destination = callback | 1, 0, 0x3BB
            elif up is not None and event in (0x253, 0x26D):
                fn, predicate, destination = up | 1, predicate, 0x3BB
            elif down is not None and event in (0x254, 0x26E):
                fn, predicate, destination = down | 1, predicate, 0x3BB
            elif fn not in navigation:
                fn, predicate = 0, 0
                destination = 0x3BC if destination == 0x3BC else 0x3BB
            words.extend((event, fn, predicate, destination))
        return plan.alloc(struct.pack('<' + 'I' * len(words), *words))
    owned_events = events(f['action'])
    # Every list keeps the stock up / down. The Mods detail page only steps a CHOICE being adjusted.
    key_events = {}
    if mods:
        key_events[mods_ui.DETAIL_INDEX] = events(f['action'], up=f['modsd_up'], down=f['modsd_down'])
    settings_count = 38
    setup_tables = {}
    for menu in native:
        if menu.get('custom'):
            if menu['name'] == 'evr':
                by_key['gyro']['native'] = gyro_native.install(plan, f, text_resources, menu, events)
            elif 'bird_area' in menu:
                ba.install(plan, f, by_key['birdv1'], menu)
            elif menu.get('install'):
                menu['install'](plan, f, by_key['tcptst'], menu)
            elif open_gate:
                by_key['og']['frame_rows'] = og.install_frame_rows(plan, f, by_key['og'], menu)
            else:
                by_key['bitrate']['frame_rows'] = cw.install_frame_rows(plan, f, by_key['bitrate'], menu)
            continue
        source = im.rom(im.words(menu['object'] + 40, 1)[0])
        header = im.words(source, 7)
        count = header[5] & 65535
        if count != menu['first_row'] or im.words(menu['object'] + 4, 1)[0] != setup_parent:
            raise ValueError(f"Unexpected native {menu['name']} menu")
        stock_controls = im.read(header[3], count * 28)
        def direct_rows(flags):
            added = bytearray()
            for key, ident in zip(menu['keys'], menu['ids']):
                row = bytearray(entry)
                struct.pack_into('<I', row, 0, ENTRY_SLOT if key == 'root' else by_key[key]['root_slot'])
                struct.pack_into('<I', row, 16, flags)
                struct.pack_into('<I', row, 24, ident)
                added += row
            return bytes(added)
        unicode_table = plan.alloc(stock_controls + direct_rows(0x3001))
        ascii_table = plan.alloc(stock_controls + direct_rows(0x1201))
        ui_text.configure_entry(plan, f, ascii_table, unicode_table, menu['select'])
        row_events = [events(f['open' if key == 'root' else f'direct_{key}']) for key in menu['keys']]
        if menu['name'] == 'setup':
            settings_count += len(row_events)
            setup_tables = {'ascii': hex(ascii_table), 'utf16': hex(unicode_table)}
        dispatch = plan.alloc(im.read(header[4], count * 4) + struct.pack(f'<{len(row_events)}I', *row_events))
        plan.edit(source + 12, struct.pack('<2I', ascii_table, dispatch), f"Native {menu['name']} menu direct rows")
        plan.edit(source + 20, struct.pack('<I', (header[5] & 0xFFFF0000) | (count + len(row_events))), f"Native {menu['name']} menu row count")
        seed_record(plan, menu['object'], f[f"init_{menu['name']}"], f"Seed native {menu['name']} menu rows")

    # Stock leaf page 0x18f contains both a header and the native back bitmap.
    # Copy those records from the caller's stock, then use dynamic header text.
    leaf = im.words(0xC1832D24 + 0x18F * 44, 11)
    if not setup_parent or leaf[1] != setup_parent:
        raise ValueError('Unexpected native settings tab parent')
    leaf_header = list(im.words(leaf[10], 7))
    if leaf_header[0] != 0x1008:
        raise ValueError('Unexpected native leaf menu flags')
    base_layout = bytearray(im.read(leaf_header[2], 96))
    if im.words(leaf_header[2] + 32, 8)[1] != 4:
        raise ValueError('Native back icon record missing')
    if im.words(leaf_header[2] + 64, 8)[1] != 0:
        raise ValueError('Unexpected leaf layout terminator')
    # Layout kind 1 constructs a text widget. Kind 2 is not the dynamic
    # string selector; the render callback supplies that selector separately.
    struct.pack_into('<I', base_layout, 28, 0xA18 << 16)
    # As a menu tab the root is a top-level page: the setup page's centred title
    # (the same 0xA18 header widget) and no back icon.
    top_layout = bytearray(im.read(setup_header[2], 64))
    title_record = im.words(setup_header[2], 8)
    if title_record[1] != 1 or title_record[7] != 0xA18 << 16 or im.words(setup_header[2] + 32, 8)[1] != 0:
        raise ValueError('Unexpected stock settings layout')

    if {ENTRY_ID, POPUP_ID} & used:
        raise ValueError('Custom control identifiers conflict with stock')
    page_report = {}
    page_specs = [None]                   # the root, once the control ids of its rows are claimed
    page_specs.append((POPUP_INDEX, 1, POPUP_OK_SLOT, EMPTY_SLOT, TITLE_SLOT, (POPUP_ID,)))
    free_ids = (i for i in range(0x2400,0x3000) if i not in used)
    def claim_ids(count):
        ids = tuple(itertools.islice(free_ids, count))
        if len(ids) != count:
            raise ValueError('No free control IDs for owned menu pages')
        return ids
    category_ids = {}
    for page in pages:
        ids = claim_ids(page['rows'] + 1)
        category_ids[page['key']] = ids[-1]
        module = page['module']
        spec = page['spec']
        marks = mh.EMPTY_SLOT if page['key'] == 'modules' else spec.MARK_SLOT
        page_specs.append((page['index'], page['rows'], spec.LABEL_SLOT, marks, spec.TITLE_SLOT, ids[:-1]))
        if page['key'] == 'modules':
            plan.features['module_host']['controls'] = list(ids[:-1])
        elif page['key'] in ('mods', 'modsd', 'cdisp', 'cdispd'):
            page['ids'] = ids[:-1]
        else:
            module.finish(plan, f, page, ids[:-1])
    if mods:
        mods_ui.finish(plan, f, by_key['mods'], by_key['modsd'], by_key['mods']['ids'], by_key['modsd']['ids'])
    if cdisp:
        cdu.finish(plan, f, by_key['cdisp'], by_key['cdispd'], by_key['cdisp']['ids'], by_key['cdispd']['ids'])
    row_slots, choice_rows = {}, set()
    if plut:
        row_slots[pl.PAGE_INDEX] = list(pl.ROW_SLOTS)      # a choice list (photo_lut_ui)
        choice_rows.add(pl.PAGE_INDEX)
        row_slots[np3u.PAGE_INDEX] = list(np3u.ROW_SLOTS)  # Cloud Color choice list (cloud_np3_ui)
        choice_rows.add(np3u.PAGE_INDEX)
    for page in pages:                    # choice pages whose rows take scattered slots (focus limit, network priority)
        spec = page['spec']
        if hasattr(spec, 'LABEL_SLOTS'):
            row_slots[page['index']] = list(zip(spec.LABEL_SLOTS, spec.MARK_SLOTS))
            if not getattr(spec, 'WIDE_VALUES', False):
                choice_rows.add(page['index'])
    if grouped:
        for cat in categories:
            category_ids[cat['key']] = claim_ids(1)[0]
        if status:
            category_ids['status'] = claim_ids(1)[0]
            status['ids'] = claim_ids(len(status['system']) + len(status['members']))
            plan.put(status['first_id_word'], struct.pack('<I', status['ids'][0]))
        page_specs[0] = (PAGE_INDEX,len(group['order']),ROOT_LABEL_SLOT,ENABLED_VALUE_SLOT,TITLE_SLOT,
                         tuple(category_ids[key] for key in group['order']))
        row_slots[PAGE_INDEX] = [(group['labels'][key], group['values'][key]) for key in group['order']]
        for cat in categories:
            plan.put(cat['first_id_word'], struct.pack('<I', category_ids[cat['members'][0]]))
            page_specs.append((cat['index'], len(cat['members']), ROOT_LABEL_SLOT, EMPTY_SLOT, cat['title_slot'],
                               tuple(category_ids[key] for key in cat['members'])))
            row_slots[cat['index']] = [(group['labels'][key], group['values'][key]) for key in cat['members']]
        if status:
            page_specs.append((STATUS_INDEX, len(status['ids']), ROOT_LABEL_SLOT, EMPTY_SLOT, STATUS_TITLE_SLOT,
                               status['ids']))
            row_slots[STATUS_INDEX] = ([(STATUS_LABEL_SLOTS[k], STATUS_VALUE_SLOTS[k]) for k in status['system']] +
                                       [(group['labels'][k], group['values'][k]) for k in status['members']])
    # Every page is the same stock list (menu/scroll.py): geometry for one screen, the header's
    # high half the rows a screen; longer pages scroll, with the stock scrollbar.
    writer_pages = {index for index, _ in row_writers}
    for index, count, label, value, title, identifiers in page_specs:
        if index in row_slots:
            scroll.check_rows(index, row_slots[index], index in writer_pages)
        visible = min(count, MAX_ROWS)
        is_root = index == PAGE_INDEX
        is_module = modules and index == mh.PAGE_INDEX
        controls = bytearray()
        for i in range(count):
            control = bytearray(entry)
            label_slot = row_slots[index][i][0] if index in row_slots else label+i
            struct.pack_into('<I', control, 0, label_slot)
            struct.pack_into('<I', control, 16, 0x1209)
            if index in row_slots:
                value_slot = row_slots[index][i][1]
            elif is_module:
                value_slot = mh.STATUS_SLOT if i == 2 else mh.EMPTY_SLOT
            else:
                value_slot = value+i
            struct.pack_into('<I', control, 20, value_slot)
            struct.pack_into('<I', control, 24, identifiers[i])
            controls.extend(control)
        control_address = plan.alloc(controls)
        page_events = key_events.get(index, owned_events)
        dispatch = plan.alloc(struct.pack('<' + 'I' * count, *([page_events] * count)))
        layout = bytearray(top_layout if menu_tab and is_root else base_layout)
        struct.pack_into('<I', layout, 0, title)
        if menu_tab and is_root:
            # An empty text widget over the back button of the feature pages:
            # returning to the root repaints that corner.
            blank = bytearray(top_layout[:32])
            struct.pack_into('<I', blank, 0, EMPTY_SLOT)
            struct.pack_into('<4h', blank, 16, 628, 0, 720, 54)
            struct.pack_into('<I', blank, 28, ROOT_BLANK_OBJECT << 16)
            layout = layout[:32] + blank + layout[32:]
        if index == POPUP_INDEX:
            # Preserve the normal header/back geometry; put messages in an
            # independent body widget, never in the shared title widget.
            body = bytearray(base_layout[:32])
            struct.pack_into('<I', body, 0, POPUP_BODY_SLOT)
            struct.pack_into('<4h', body, 16, 150, 150, 620, 260)
            struct.pack_into('<I', body, 28, 0xA19 << 16)
            layout = layout[:64] + body + bytes(32)
        layout_address = plan.alloc(layout)
        # Menu boxes, label boxes, value boxes. Root filenames get a 330 px
        # value column; choices use a compact '*' marker in a 126 px column.
        boxes, labels, values = [], [], []
        for row in range(visible):
            y = ROW_TOP + row * ROW_PITCH
            boxes.extend((72, y, 702, y + 48))
            if index in choice_rows:
                has_value = None              # a choice page: the compact mark column
            elif index in row_slots:
                # Category rows on the root have no value; feature rows show their current value.
                has_value = row_slots[index][row][1] != EMPTY_SLOT
            elif is_module:
                has_value = row == 2
            else:
                has_value = None
            if has_value is None:
                label_right, value_left = 550,570
            else:
                label_right, value_left = (350,366) if has_value else (696,696)
                if status and index == STATUS_INDEX:
                    label_right, value_left = STATUS_COLUMNS.get(row, (label_right, value_left))
            labels.extend((78, y + 4, label_right, y + 44))
            # Native row composition clips its label at the value box even
            # when that box contains an empty string. Give label-only rows
            # a zero-width value box at the right edge.
            values.extend((value_left, y, 696, y + 48))
        if index == POPUP_INDEX:
            boxes, labels, values = [250,280,500,332], [270,284,480,328], [480,280,480,332]
        rectangles = [plan.alloc(struct.pack('<' + 'h' * len(rect), *rect)) for rect in (boxes, labels, values)]
        geometry = plan.alloc(struct.pack('<4I', visible, *rectangles))
        header = leaf_header.copy()
        # Bit 3 makes the leaf replace its parent's drawing. Keep the
        # ancestor tab container visible while retaining owned leaf controls.
        header[0] &= ~8
        header[1:5] = [geometry, layout_address, control_address, dispatch]
        # Low half: total rows. High half: rows per screen. The source leaf
        # only shows three; owned geometry fits all rows and must own capacity.
        header[5] = (visible << 16) | count
        plan.put(metas[index], struct.pack('<7I', *header))
        plan.put(tables[index], struct.pack('<8I', f['render'] | 1, (f['dismiss_error'] if index == POPUP_INDEX else zero) | 1, 0x1045FDA1,
                                           (zero + 4) | 1, zero | 1, zero | 1, zero | 1, 0x1045FDA1))
        page_report[str(index)] = {'metadata': hex(metas[index]), 'functions': hex(tables[index]),
                             'count': count, 'visible': visible, 'controls': hex(control_address), 'layout': hex(layout_address),
                             'geometry': hex(geometry), 'label_rectangles': [labels[i:i+4] for i in range(0, len(labels), 4)],
                             'value_rectangles': [values[i:i+4] for i in range(0, len(values), 4)],
                             'title_index': title, 'label_start': label, 'value_start': value,
                             'back_icon': not (menu_tab and is_root), 'header_object_id': hex(0xA18),
                             'ancestor_sidebar_visible': True, 'layout_flags': hex(header[0])}
    hooks = ((0x1045E33C, 'row', 8), (0x104571FE, 'getter', 12), (0x10072592, 'shot', 10),
             (0x1006BEDE, 'config', 12), (0x1006BE90, 'data', 8), (0x103CE804, 'route', 8),
             (0x10475A58, 'touch_page', 8))
    for site, name, length in hooks:
        if name in f:
            plan.edit(site, jump(site, f[name], length),
                      ('Sound hook: ' if name in ('shot', 'config', 'data') else 'Menu hook: ') + name)
    if row_writers:
        ROWS_BUILD, ROWS_BUILD_ENTRY = scroll.ROWS_BUILD, scroll.ROWS_BUILD_ENTRY
        if plan.image.read(ROWS_BUILD, len(ROWS_BUILD_ENTRY)) != ROWS_BUILD_ENTRY:
            raise ValueError('Unexpected stock list row rebuild entry')
        plan.edit(ROWS_BUILD, jump(ROWS_BUILD, f['rows_build_hook'], len(ROWS_BUILD_ENTRY)),
                  'Menu: list rows follow the stock scroll (keys and touch)')
    report = {
        'functions': {k: hex(v | 1) for k, v in f.items()}, 'code_sizes': code_sizes,
        'pages': page_report, 'state_anchor': hex(STATE_ANCHOR + 16), 'anchor_table': hex(anchor_table),
        'page_template': hex(template),
        'persistent_state_size': (group['allocation_size'] if grouped else NEW_SIZE) + 63,
        'cfg_buf_offset': cfg_buf_offset, 'cfg_lock_offset': cfg_lock_offset,
        'root_parent': hex(setup_parent), 'shutter_sound': bool(sound), 'popup_offset': popup_offset,
        'page_offsets': {str(PAGE_INDEX): PAGE_OFFSET, str(POPUP_INDEX): popup_offset,
                         **{str(page['index']): page['page_offset'] for page in pages},
                         **{str(cat['index']): cat['page_offset'] for cat in categories},
                         **({str(STATUS_INDEX): status['page_offset']} if status else {})},
        'menu_categories': ([dict(key=key,row=row,control_id=category_ids[key],
                                  page_index=(by_key[key]['index'] if key in by_key else
                                              CATEGORY_PAGES[key] if key in CATEGORY_PAGES else
                                              STATUS_INDEX))
                             for row,key in enumerate(group['order'])] if grouped else []),
        'category_rows': {cat['key']: [r[0] for r in row_slots[cat['index']]] for cat in categories},
        'category_pages': {cat['key']: dict(index=cat['index'], page_offset=cat['page_offset'], root_row=cat['root_row'],
                                            title_slot=cat['title_slot'], title=cat['title'], members=list(cat['members']))
                           for cat in categories},
        # Rows to activate from the root to reach each page: one (page, row, control id) per step.
        'menu_paths': menu_paths(group, categories, category_ids, by_key) if grouped else {},
        'status_page': (dict(index=STATUS_INDEX, page_offset=status['page_offset'], root_row=status['root_row'],
                             flag_offset=status['flag_offset'], diag_offset=status['diag_offset'],
                             diag_log_path=diag.DIAG_LOG_PRIMARY,
                             rows=list(status['system'] + status['members']),
                             control_ids=list(status['ids']), title_slot=STATUS_TITLE_SLOT,
                             root_value_slot=STATUS_ROOT_VALUE_SLOT, label_slots=STATUS_LABEL_SLOTS,
                             value_slots=STATUS_VALUE_SLOTS, build_tag=build_tag, card=card,
                             features=status['features'], resident_id=hex(resident_id) if card and resident_id is not None else None)
                        if status else None),
        'text_slots': {str(index): dict(title=title, label=label, value=value)
                       for index, _, label, value, title, _ in page_specs},
        'entry_slot': ENTRY_SLOT, 'root_label_slots': group['labels'] if grouped else {},
        # Each page's global-refresh writer and the slots it declares (register refresh_slots).
        'refresh_slots': {page['key']: dict(labels=hex(f[page['functions'] + '_labels'] | 1),
                                            slots=sorted(set(page['refresh_slots']) - {EMPTY_SLOT}))
                          for page in pages},
        'native_rows': {menu['name']: dict(object=hex(menu['object']), first_row=menu['first_row'] + ('root' in menu['keys']),
                                           rows=[dict(key=key, row=menu['first_row']+i, control_id=menu['ids'][i],
                                                      label_slot=by_key[key]['root_slot'], page_index=by_key[key]['index'],
                                                      opens=(pk.PAGE_INDEX if getattr(by_key[key]['spec'], 'direct', False)
                                                             else by_key[key]['index']),
                                                      direct=hex(f[f'direct_{key}'] | 1))
                                                 for i, key in enumerate(menu['keys']) if key != 'root'])
                        for menu in native if any(key != 'root' for key in menu['keys'])},
        'control_identifiers': {str(index): list(identifiers) for index, _, _, _, _, identifiers in page_specs},
        'setup_entry_id': None if menu_tab else hex(ENTRY_ID), 'settings_count': settings_count,
        'setup_entry_controls': setup_tables,
        'setup_entry_prefetch_refresh': not menu_tab,
        'error_ui': 'Native dialog body and OK control; stable menu titles',
        'ui_languages': {'26': 'zh-Hans', '27': 'zh-Hant', 'other': 'en'},
        'ui_text_api': {'ascii': '0x10454efe', 'utf16': '0x10454f5a', 'language_key': '0x1400',
                        'ascii_widget_kind': 2, 'utf16_widget_kind': 3, 'unicode_style': 120,
                        'chinese_fonts': {'26': 2, '27': 0}, 'chinese_module_output_limit': 24},
        'selection_mark': '*', 'native_back_icon_preserved': True, 'no_status_ui': True,
    }
    if menu_tab:
        from . import tab
        tab.add(plan, f['open'])
    if card:
        # ensure() makes the state block and restores every page from the card (WL.CFG,
        # shutter sound...). The menu hooks are live as soon as the loader writes its edits,
        # but the other load-time functions (photo LUT slot scan, mods) take seconds: a MENU
        # press in that window ran ensure() on the UI task, whose card reads then queued
        # behind the loader's and froze the camera until the watchdog reset. Make the block
        # first, in the loader's task; later callers only find it.
        boot = plan.alloc(bytes(24))
        plan.put(boot, assemble(f"push {{r4,lr}};{invoke(f['ensure'])}movs r0,#1;pop {{r4,pc}};", boot, 24))
        plan.on_load_first(boot)
        report['boot_ensure'] = hex(boot | 1)
    plan.features['menu_framework'] = report
    if sound:
        report.update(shutter_sound.report())
        plan.features['shutter_sound'] = report
    return report
