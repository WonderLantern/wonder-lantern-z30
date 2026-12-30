# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The Flexible Color (0310) recipes that come with the builder's Cloud Color tab.

The .np3 files in ``cloud_np3/presets`` are unchanged Nikon Imaging Cloud recipes by the AUTHOR
named here; see THIRD_PARTY_NOTICES.md. The page passes one as the path ``builtin:<id>``.
"""
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / 'cloud_np3' / 'presets'
PREFIX = 'builtin:'

# One per camera slot: film, cinema, portrait, mood.
BUILTIN_NP3 = (
    dict(id='filmic', zh='经典胶片', en='Filmic', title='Filmic',
         author='Fabio Oliveira', tags_zh='均衡 · 日常', tags_en='balanced, everyday'),
    dict(id='vitality-film', zh='活力胶片', en='Vitality Film', title='Vitality Film',
         author='Peng Mango', tags_zh='明亮 · 户外', tags_en='bright, outdoors'),
    dict(id='japanesque-film', zh='和风胶片', en='Japanesque Film', title='Japanesque Film',
         author='Taishi Arashida', tags_zh='雅致 · 旅行', tags_en='calm, travel'),
    dict(id='negative-cyan', zh='青调负片', en='Negative Film Cyan 01a', title='Negative Cyan 01a',
         author='Nikon', tags_zh='低饱和 · 冷影', tags_en='muted, cool shadows'),
    dict(id='vibrant-2383', zh='鲜明 2383', en='Vibrant 2383', title='Vibrant 2383',
         author='Francois Lamoureux', tags_zh='电影印片 · 街拍', tags_en='print film, street'),
    dict(id='vintage-portrait', zh='复古港风', en='Vintage Portrait', title='Vintage Portrait',
         author='Kazu Fujisawa', tags_zh='青绿 · 人像', tags_en='green cast, portrait'),
    dict(id='vintage-flash', zh='复古闪光', en='Vintage Flash', title='Vintage Flash',
         author='Kazu Fujisawa', tags_zh='褪色 · 派对', tags_en='faded, party'),
    dict(id='teal-orange', zh='青橙', en='Color Mode Teal&Orange 01b', title='Teal&Orange 01b',
         author='Nikon', tags_zh='强对比 · 夜景', tags_en='strong, night'),
    dict(id='movie-green-orange', zh='电影绿橙', en='Movie Green Orange', title='Movie Green Orange',
         author='Noise Woo', tags_zh='青空 · 街拍', tags_en='cyan sky, street'),
    dict(id='cinematic-night-red', zh='电影夜红', en='Cinematic Night-Red', title='Cinematic Night-Red',
         author='Kazu Fujisawa', tags_zh='绿影 · 夜景', tags_en='green shadows, night'),
    dict(id='hidamari', zh='向阳日系', en='Hidamari Color', title='Hidamari Color',
         author='Haruka Koharu', tags_zh='柔亮 · 人像', tags_en='soft, portrait'),
    dict(id='air-green', zh='空气绿', en='Air Green', title='Air Green',
         author='Takumi Gunji', tags_zh='高调 · 清新', tags_en='high key, fresh'),
    dict(id='pale-tale', zh='淡彩物语', en='Pale Tale', title='Pale Tale',
         author='Yuri', tags_zh='淡彩 · 日系', tags_en='pale, airy'),
    dict(id='cafe-cat', zh='咖啡馆的猫', en='Café Cat', title='Cafe Cat',
         author='yomowasa', tags_zh='暖调 · 室内', tags_en='warm, indoors'),
    dict(id='golden-brown', zh='金棕', en='Golden Brown', title='Golden Brown',
         author='Siinapse', tags_zh='怀旧 · 街景', tags_en='nostalgic, street'),
    dict(id='faded-blue', zh='褪色蓝', en='Faded Blue Film', title='Faded Blue Film',
         author='Kimura Hinami', tags_zh='暗调 · 冷色', tags_en='dark, cool'),
)


def list_presets():
    """The presets for the page; REF is what the page passes as the path."""
    return [dict(p, ref=PREFIX + p['id']) for p in BUILTIN_NP3]


def resolve(path):
    """The file of a ``builtin:<id>`` PATH; any other PATH unchanged. ValueError for an unknown id."""
    path = (path or '').strip()
    if not path.startswith(PREFIX):
        return path
    name = path[len(PREFIX):]
    if not any(p['id'] == name for p in BUILTIN_NP3):
        raise ValueError(f'Unknown built-in recipe: {name!r}')
    return str(FOLDER / f'{name}.np3')
