"""Unit tests for the unified Cloud Color + Photo LUT 5-tile preview UI (color_five_ui)."""
from pathlib import Path
from z30_extensions.features.photo import color_five_ui


def test_render_default_rows():
    c_rows = color_five_ui._render_yf4_rows('B', None)
    l_rows = color_five_ui._render_yf4_rows('L', None)
    assert len(c_rows) == 17 and len(l_rows) == 17
    assert c_rows[0][0] == 'OFF' and c_rows[1][0] == 'B01' and c_rows[16][0] == 'B16'
    assert l_rows[0][0] == 'OFF' and l_rows[1][0] == 'L01' and l_rows[16][0] == 'L16'
    for code, name, png in c_rows + l_rows:
        assert png[:8] == b'\x89PNG\r\n\x1a\n', (code, name)
        assert len(name) <= 22


def test_render_strength_badges():
    badges = color_five_ui.render_strength_badges()
    assert len(badges) == 4
    expected_len = color_five_ui.BADGE_W * color_five_ui.BADGE_H * 4
    assert all(len(b) == expected_len for b in badges)


def test_color_five_ui_feature_registered():
    from z30_extensions.build import PRESETS, FEATURE_ORDER
    assert 'color-five-ui' in PRESETS
    assert 'color-five-ui' in FEATURE_ORDER
