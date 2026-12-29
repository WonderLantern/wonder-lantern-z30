# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Built-in 3D LUT preset library bundled with the Wonder Lantern Z30 GUI builder.

The 34 curated 3D .cube presets (33^3 / 32^3) are stored compressed inside
``z30_extensions/builtin_luts.zip`` (LZMA) and converted on demand to 64 MiB
.YF4 files for any of the 16 in-camera LUT slots (LUT01.YF4 .. LUT16.YF4).
"""
from importlib.resources import files
import io
import lzma  # noqa: F401  # ensure PyInstaller bundles _lzma on macOS/Linux for ZIP_LZMA
import zipfile

ARCHIVE_NAME = 'builtin_luts.zip'

# Ordered with 16 signature film/camera looks first (matching the 16 camera slots),
# followed by 12 complementary camera/film looks and 6 creative/scenery looks.
BUILTIN_LUTS = (
    # 16 signature film & camera looks
    dict(id='fuji-nc', file='fuji-nc.cube', zh='富士 NC 经典负片', en='Fuji Classic Neg', title='Fuji Classic Neg', size=33),
    dict(id='fuji-cc', file='fuji-cc.cube', zh='富士 CC 经典正片', en='Fuji Classic Chrome', title='Fuji Classic Chrome', size=33),
    dict(id='fuji-nn', file='fuji-nn.cube', zh='富士 NN 怀旧负片', en='Fuji Nostalgic Neg', title='Fuji Nostalgic Neg', size=33),
    dict(id='fuji-ra', file='fuji-ra.cube', zh='富士 REALA ACE', en='Fuji REALA ACE', title='Fuji REALA ACE', size=33),
    dict(id='kodak-portra-400', file='kodak-portra-400.cube', zh='柯达 Portra 400', en='Kodak Portra 400', title='Kodak Portra 400', size=33),
    dict(id='kodak-5207e', file='kodak-5207e.cube', zh='柯达 5207 电影卷', en='Kodak 5207E Cinema', title='Kodak 5207E', size=33),
    dict(id='kodak-5219t', file='kodak-5219t.cube', zh='柯达 5219 / 800T 夜景', en='Kodak 5219T Night', title='Kodak 5219T', size=33),
    dict(id='kodak-colorplus-200', file='kodak-colorplus-200.cube', zh='柯达 ColorPlus 200', en='Kodak ColorPlus 200', title='Kodak ColorPlus 200', size=33),
    dict(id='kodak-gold-200', file='kodak-gold-200.cube', zh='柯达金 200', en='Kodak Gold 200', title='Kodak Gold 200', size=33),
    dict(id='leica-mtone', file='leica-mtone.cube', zh='徕卡 M Tone', en='Leica M Tone', title='Leica M Tone', size=33),
    dict(id='leica-qclassic', file='leica-qclassic.cube', zh='徕卡 Q Classic', en='Leica Q Classic', title='Leica Q Classic', size=33),
    dict(id='ricoh-gr3-p', file='ricoh-gr3-p.cube', zh='理光 GR3 正片', en='Ricoh GR3 Positive', title='Ricoh GR3 Positive', size=33),
    dict(id='ricoh-gr3-n', file='ricoh-gr3-n.cube', zh='理光 GR3 负片', en='Ricoh GR3 Negative', title='Ricoh GR3 Negative', size=33),
    dict(id='ricoh-gr3-hibw', file='ricoh-gr3-hibw.cube', zh='理光 GR3 高反差黑白', en='Ricoh GR3 Hi-BW', title='Ricoh GR3 Hi-BW', size=33),
    dict(id='cold-white-portrait', file='cold-white-portrait.cube', zh='干净冷白皮人像', en='Cold White Portrait', title='Cold Portrait', size=33),
    dict(id='sony-fl-film', file='sony-fl-film.cube', zh='索尼 FL 胶片', en='Sony FL Film', title='Sony FL Film', size=32),
    # 12 complementary camera/film 33^3 looks from shisongsong/lut-studio (MIT)
    dict(id='fuji-pro400h', file='fuji-pro400h.cube', zh='富士 Pro 400H', en='Fujifilm Pro 400H', title='Fuji Pro 400H', size=33),
    dict(id='fuji-velvia-50', file='fuji-velvia-50.cube', zh='富士 Velvia 50 风光', en='Fujifilm Velvia 50', title='Fuji Velvia 50', size=33),
    dict(id='fuji-acros-100', file='fuji-acros-100.cube', zh='富士 Acros 100 黑白', en='Fujifilm Acros 100', title='Fuji Acros 100', size=33),
    dict(id='kodak-ektar-100', file='kodak-ektar-100.cube', zh='柯达 Ektar 100', en='Kodak Ektar 100', title='Kodak Ektar 100', size=33),
    dict(id='kodachrome-64', file='kodachrome-64.cube', zh='柯达 Kodachrome 64', en='Kodachrome 64', title='Kodachrome 64', size=33),
    dict(id='kodak-trix-400', file='kodak-trix-400.cube', zh='柯达 Tri-X 400 黑白', en='Kodak Tri-X 400', title='Kodak Tri-X 400', size=33),
    dict(id='leica-ccd', file='leica-ccd.cube', zh='徕卡 CCD', en='Leica CCD', title='Leica CCD', size=33),
    dict(id='leica-mono', file='leica-mono.cube', zh='徕卡黑白', en='Leica Mono', title='Leica Mono', size=33),
    dict(id='hasselblad-natural', file='hasselblad-natural.cube', zh='哈苏自然', en='Hasselblad Natural', title='Hasselblad Natural', size=33),
    dict(id='hasselblad-portrait', file='hasselblad-portrait.cube', zh='哈苏人像', en='Hasselblad Portrait', title='Hasselblad Portrait', size=33),
    dict(id='cinema-teal', file='cinema-teal.cube', zh='电影青橙', en='Cinema Teal', title='Cinema Teal', size=33),
    dict(id='airy-day', file='airy-day.cube', zh='日系空气', en='Airy Day', title='Airy Day', size=33),
    # 6 representative creative/scenery/portrait 33^3 looks
    dict(id='film-look', file='film-look.cube', zh='电影质感', en='Film Look', title='Film Look', size=33),
    dict(id='night-scenery', file='night-scenery.cube', zh='夜景风光', en='Night Scenery', title='Night Scenery', size=33),
    dict(id='natural-landscape', file='natural-landscape.cube', zh='风光自然', en='Natural Landscape', title='Natural Landscape', size=33),
    dict(id='vintage-portrait', file='vintage-portrait.cube', zh='复古人像', en='Vintage Portrait', title='Vintage Portrait', size=33),
    dict(id='soft-matte', file='soft-matte.cube', zh='柔和哑光', en='Soft Matte', title='Soft Matte', size=33),
    dict(id='moonlight', file='moonlight.cube', zh='月光冷调', en='Moonlight', title='Moonlight', size=33),
)

_BY_ID = {item['id']: item for item in BUILTIN_LUTS}


def list_presets():
    """Return UI-ready preset metadata for all built-in LUTs."""
    return [
        dict(id=p['id'], zh=p['zh'], en=p['en'], title=p['title'], size=p['size'])
        for p in BUILTIN_LUTS
    ]


def get_preset(preset_id):
    """Return the preset metadata dict for PRESET_ID, or raise ValueError."""
    preset = _BY_ID.get((preset_id or '').strip())
    if preset is None:
        raise ValueError(f'Unknown built-in LUT preset: {preset_id!r}')
    return preset


def read_preset_cube_text(preset_id):
    """Read and decode the .cube text for PRESET_ID from the bundled archive."""
    preset = get_preset(preset_id)
    archive = files('z30_extensions').joinpath(ARCHIVE_NAME)
    with zipfile.ZipFile(io.BytesIO(archive.read_bytes()), 'r') as zf:
        raw = zf.read(preset['file'])
    return raw.decode('utf-8-sig')
