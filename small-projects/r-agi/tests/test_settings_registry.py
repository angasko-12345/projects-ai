"""The settings registry is the one list every client renders and the API accepts."""

from __future__ import annotations

import re
from pathlib import Path

import config
import settings_registry
from bridge.core_api import EDITABLE_SETTINGS
from interface.settings import FEATURE_ROWS

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_registry_covers_every_stored_setting_once() -> None:
    expected = set(config.DEFAULT_SETTINGS) | set(config.FEATURE_SETTINGS)
    keys = [row.key for row in settings_registry.SETTINGS]

    assert len(keys) == len(set(keys))
    assert set(keys) == expected


def test_registry_defaults_are_the_stored_defaults() -> None:
    assert settings_registry.defaults() == {
        **config.DEFAULT_SETTINGS,
        **config.FEATURE_SETTINGS,
    }


def test_bridge_accepts_exactly_the_registry_keys() -> None:
    assert EDITABLE_SETTINGS == settings_registry.SETTING_KEYS


def test_desktop_feature_card_matches_the_registry() -> None:
    registry_names = {
        row.key.removeprefix(config.FEATURE_PREFERENCE_PREFIX)
        for row in settings_registry.FEATURE_SETTINGS_LIST
    }

    assert {name for name, _label, _text in FEATURE_ROWS} == registry_names


def test_web_settings_type_names_every_web_setting() -> None:
    source = (PROJECT_ROOT / "web" / "src" / "lib" / "types.ts").read_text(
        encoding="utf-8"
    )
    block = source.split("export interface Settings {", 1)[1].split("\n}", 1)[0]
    keys = set(
        re.findall(
            r'^\s*"?([A-Za-z][\w.]*)"?\??:\s*(?:boolean|number|string)',
            block,
            flags=re.MULTILINE,
        )
    )
    owned = {row.key for row in settings_registry.SETTINGS if "web" in row.clients}

    assert owned <= keys, sorted(owned - keys)


def test_every_feature_switch_has_a_web_control() -> None:
    source = (
        PROJECT_ROOT / "web" / "src" / "pages" / "SettingsPage.tsx"
    ).read_text(encoding="utf-8")

    # The web Feature section renders whatever the schema sends, so the guard is
    # that it asks the server rather than carrying its own copy of the flags.
    assert "/api/settings/schema" in source
    assert "feature.relations" not in source
