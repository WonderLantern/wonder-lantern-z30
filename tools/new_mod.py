#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Start a new card mod from the template: mods/<name>/<name>.c.

  python tools/new_mod.py night_grid
  python tools/new_mod.py night_grid --title "Night grid" --author "Me" --no-menu
  python tools/new_mod.py night_grid --dir build/my_mods

The template builds as it is: a 1 s tick that counts, and (unless --no-menu) a settings
page under Extensions > Mods with one switch saved in Z30/WL.CFG. Then:

  python tools/build_mod.py --check mods/night_grid/night_grid.c
  python -m z30_extensions full --card --mod night_grid --output build/kit
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import mod_set  # noqa: E402

NAME = re.compile(r'[a-z][a-z0-9_]{0,23}')

HEADER = '''/*
 * {title}: (describe what the mod does).
 *
 * Built from tools/new_mod.py. Build and check it with
 *     python tools/build_mod.py --check mods/{name}/{name}.c
 * and put it on a card with --mod {name} (file {file} in Z30/MODS).
 * The SDK is described in sdk/API.md; mods/heavy_example and mods/menu_example show
 * the JPEG bus, leases, drawing and menus.
 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "{mod_id}",
    .version = WL_VER(0, 1),
    .min_core_api = {min_core_api},
    .priority = 50,                     /* order on the buses: lower runs first */
    .required_caps = {caps},
    .name = "{title}",
    .author = "{author}"
);

static const wl_core_api_t *g_api;
static volatile uint32_t g_ticks;
'''

MENU = '''
#define CFG_TAG WL_TAG('{t0}', '{t1}', '{t2}', '{t3}')    /* this mod's record in Z30/WL.CFG */
enum {{ ID_ENABLED = 1 }};

static uint32_t g_cfg[4];               /* [0] enabled; the other words are spare */

static const wl_menu_item_t g_items[] = {{
    {{WL_MENU_SWITCH, 0, ID_ENABLED, "Enabled", NULL}},
}};

/* Menu callbacks run in the camera's UI task while the page is shown: never block. */
static uint32_t menu_get(uint16_t id, void *ctx) {{
    (void)ctx;
    return id == ID_ENABLED ? g_cfg[0] : 0u;
}}

static int menu_set(uint16_t id, uint32_t value, void *ctx) {{
    (void)ctx;
    if (id != ID_ENABLED) return 0;
    g_cfg[0] = value ? 1u : 0u;
    wl_cfg_write(g_api, CFG_TAG, g_cfg);
    return 1;
}}

static const wl_menu_page_t g_page = {{
    sizeof(wl_menu_page_t), NULL, sizeof(g_items) / sizeof(g_items[0]), g_items,
    menu_get, menu_set, NULL,
}};
'''

BODY = '''
/* Tick bus: runs in the IMU task; blocking work (file reads) is allowed here. */
static void on_tick(void *ctx) {{
    (void)ctx;
{tick_body}}}

/* Runs once at boot, inside the boot window. Return 1 to stay loaded; return 0 and Core
 * drops everything this mod registered. Register callbacks here only: Core seals the
 * buses after the last mod's init. */
int wl_mod_init(const wl_core_api_t *api) {{
    g_api = api;
{init_body}    return wl_register_tick(api, 1000u, on_tick, 0);
}}
'''


def cfg_tag(name):
    letters = re.sub(r'[^A-Z0-9]', '', name.upper())
    return (letters + 'XXXX')[:4]


def render(name, title=None, author='', menu=True):
    """The C source of a new mod called NAME."""
    if not NAME.fullmatch(name):
        raise ValueError(f'{name!r}: use 1..24 of a-z 0-9 _ starting with a letter')
    title = title or name.replace('_', ' ').capitalize()
    if len(title) > 31 or not title.isascii() or '"' in title or '\\' in title:
        raise ValueError(f'{title!r}: the title is shown on the camera; 1..31 ASCII characters, no quotes')
    if len(author) > 31 or not author.isascii() or '"' in author or '\\' in author:
        raise ValueError(f'{author!r}: the author is 0..31 ASCII characters, no quotes')
    caps = 'WL_CORE_FLAG_TICK_BUS' + (' | WL_CORE_FLAG_CFG | WL_CORE_FLAG_MENU' if menu else '')
    text = HEADER.format(name=name, title=title, author=author, mod_id=f'wl.user.{name}',
                         file=mod_set.short_name(name), min_core_api=3 if menu else 2, caps=caps)
    if menu:
        text += MENU.format(**{f't{i}': ch for i, ch in enumerate(cfg_tag(name))})
        tick_body = '    if (g_cfg[0]) {\n        g_ticks++;                      /* your periodic work */\n    }\n'
        init_body = ('    if (wl_cfg_read(api, CFG_TAG, g_cfg) != 1 || g_cfg[0] > 1u) {\n'
                     '        g_cfg[0] = 1u;                  /* default: enabled */\n    }\n'
                     '    if (!wl_register_menu(api, &g_page)) return 0;\n')
    else:
        tick_body = '    g_ticks++;                          /* your periodic work */\n'
        init_body = ''
    return text + BODY.format(tick_body=tick_body, init_body=init_body)


def create(name, folder=None, **options):
    """Write FOLDER/<name>/<name>.c (FOLDER defaults to mods/); refuses to overwrite or to
    reuse an 8.3 file name another catalog mod already has."""
    folder = Path(folder) if folder else mod_set.CATALOG_DIR
    target = folder / name / f'{name}.c'
    source = render(name, **options)
    if target.exists() or (folder / name).exists():
        raise ValueError(f'{folder / name} already exists')
    if folder.resolve() == mod_set.CATALOG_DIR.resolve():
        clash = [other for other in mod_set.catalog() if mod_set.short_name(other) == mod_set.short_name(name)]
        if clash:
            raise ValueError(f'{name} would be {mod_set.short_name(name)} on the card, like {clash[0]}; pick another name')
    target.parent.mkdir(parents=True)
    target.write_text(source, encoding='utf-8', newline='\n')
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('name', help='folder and file name: a-z 0-9 _, e.g. night_grid')
    parser.add_argument('--title', help='name shown on the camera (default from NAME)')
    parser.add_argument('--author', default='', help='author shown in the mod page')
    parser.add_argument('--no-menu', action='store_true', help='no settings page (Core API v2 is enough)')
    parser.add_argument('--dir', type=Path, help='parent folder (default: mods/ of this repository)')
    args = parser.parse_args(argv)
    try:
        target = create(args.name, args.dir, title=args.title, author=args.author, menu=not args.no_menu)
    except ValueError as error:
        parser.exit(2, f'new_mod: {error}\n')
    print(f'Created {target} ({mod_set.short_name(args.name)} on the card)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
