"""The design tokens must stay honest in three ways.

* Both palettes expose the same roles, so a component can never ask for a colour
  one theme forgot.
* Body text clears WCAG AA contrast in both themes.
* The web client's generated CSS matches the tokens exactly, so a palette change
  cannot silently skip one of the two front ends.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from design import tokens

ROOT = Path(__file__).resolve().parents[1]


def _load_exporter():
    path = ROOT / "scripts" / "export_web_tokens.py"
    spec = importlib.util.spec_from_file_location("export_web_tokens", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _channel(value: int) -> float:
    srgb = value / 255.0
    return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4


def _luminance(hex_colour: str) -> float:
    raw = hex_colour.lstrip("#")
    assert len(raw) == 6, hex_colour
    red, green, blue = (int(raw[index : index + 2], 16) for index in (0, 2, 4))
    return (
        0.2126 * _channel(red)
        + 0.7152 * _channel(green)
        + 0.0722 * _channel(blue)
    )


def _contrast(first: str, second: str) -> float:
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_palettes_share_role_set() -> None:
    dark = set(tokens.DARK.__slots__)
    light = set(tokens.LIGHT.__slots__)
    assert dark == light
    assert tokens.DEFAULT_THEME == tokens.DARK.id


@pytest.mark.parametrize("palette", [tokens.DARK, tokens.LIGHT], ids=["dark", "light"])
def test_body_text_meets_aa_on_every_surface(palette: tokens.Palette) -> None:
    surfaces = (
        palette.bg,
        palette.bg_elevated,
        palette.surface,
        palette.surface_sunken,
        palette.surface_hover,
        palette.surface_active,
    )
    for surface in surfaces:
        assert _contrast(palette.text_primary, surface) >= 7.0, (palette.id, surface)
        assert _contrast(palette.text_secondary, surface) >= 4.5, (palette.id, surface)
        assert _contrast(palette.text_muted, surface) >= 4.5, (palette.id, surface)


@pytest.mark.parametrize("palette", [tokens.DARK, tokens.LIGHT], ids=["dark", "light"])
def test_ink_accent_is_readable_both_ways(palette: tokens.Palette) -> None:
    assert _contrast(palette.accent_text, palette.accent) >= 4.5
    assert _contrast(palette.accent, palette.bg) >= 7.0


def test_generated_web_tokens_are_current() -> None:
    exporter = _load_exporter()
    target: Path = exporter.TARGET
    assert target.is_file(), "run scripts/export_web_tokens.py --write"
    assert target.read_text(encoding="utf-8") == exporter.render()
