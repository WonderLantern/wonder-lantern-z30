# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Film grain page: grain style, strength and NEF write, remembered on the SD card.

Rows: Style (OFF / FUJI400 / HP5), Strength (1..6) and Write to NEF (OFF / ON)
open the shared choice picker subpage (stock ON/OFF list style). Write to NEF adds the matching Lightroom grain
to each NEF's own XMP crd: block (film_grain.add_crd); it does nothing while the
style is OFF.

State after the page object (44 bytes), in words: the payload's ST_* layout
(modules/film_grain/film_grain.c): +0 style, +4 settings fd, +8 strength code
(0 = strength 3, then 4, 5, 6, 1, 2). The payload also keeps its last result
there (+12 result, +16 ms, +20 count, +24 PAR, +28 calls, +32 size, +36 site,
+40..63 ASCII text); the page does not show it (2026-11-25: no diagnostics in the
release menu), a memory read does. After the payload's 64 bytes: +64 Write to NEF
(0 / 1), +68 NEF blocks written, +72 skipped for lack of room, +76 bytes left in
the last block before the grain elements. WL-FILM.CFG keeps style, strength code
and, in bit 8 of the strength word, Write to NEF (files from before it restore OFF).
"""
from ...host.film_grain import STRENGTH_ORDER, STRENGTHS, STYLES
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 975   # 970-973 category pages, 974 status page
STYLE_ROW, STRENGTH_ROW, NEF_ROW = range(3)
MAGIC = 0x31464C57  # WLF1
STRENGTH_FIELD = 8
TEXT_FIELD = 40
NEF_FIELD = 64
CRD_WRITTEN, CRD_SKIPPED, CRD_LEFT = 68, 72, 76
STATE_BYTES = 80
TITLE = ('胶片颗粒', '膠片顆粒')
PAGE = ListPage('grain', PAGE_INDEX, ('Film grain', TITLE), [
    Pick('Style', STYLES, name='style'),
    # The choices are 1..6; the stored code 0 is strength 3 (STRENGTH_ORDER).
    Pick('Strength', tuple(str(i + 1) for i in range(STRENGTHS)), default=STRENGTH_ORDER[0] - 1, name='strength',
         load=f'''ldr r1,[r0,#{STRENGTH_FIELD}];cmp r1,#{STRENGTHS - 1};it hi;movhi r1,#0;
             adds r1,#2;cmp r1,#{STRENGTHS};it hs;subhs r1,r1,#{STRENGTHS};''',
         store=f'adds r4,#{STRENGTHS - 2};cmp r4,#{STRENGTHS};it hs;subhs r4,r4,#{STRENGTHS};str r4,[r6,#{STRENGTH_FIELD}];'),
    Pick('Write to NEF', ('OFF', 'ON'), field=NEF_FIELD, name='nef'),
], slots=own_slots('grain'), state_bytes=STATE_BYTES,
    save=Save(MAGIC, 'WL-FILM.CFG', enabled=STRENGTH_FIELD, enabled_max=STRENGTHS - 1,
              options=dict(restore_enabled=True, flag_offset=NEF_FIELD)))
prepare = PAGE.prepare


def finish(plan, f, extension, identifiers):
    plan.features['film_grain_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0,
        strength_offset=extension['state_offset'] + STRENGTH_FIELD,
        text_offset=extension['state_offset'] + TEXT_FIELD, nef_offset=extension['state_offset'] + NEF_FIELD,
        crd_record_offset=extension['state_offset'] + CRD_WRITTEN, settings_file='WL-FILM.CFG',
        styles=list(STYLES), strength_order=list(STRENGTH_ORDER),
        rows=['Style', 'Strength', 'Write to NEF'],
        restore_policy='First extension-menu initialisation after power-on; OFF before that',
        physical_verified=False)
