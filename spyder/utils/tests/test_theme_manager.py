# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for spyder.utils.theme_manager."""

import pytest

from spyder.utils.theme_manager import THEME_MANAGER


VARIANT = "spyder_themes.spyder/dark"


@pytest.fixture
def palette_loads(monkeypatch):
    """Record the palettes that are loaded, starting with none."""
    loads = []
    load_theme = THEME_MANAGER._load_theme_internal

    def record_load(theme_name, ui_mode=None):
        loads.append((theme_name, ui_mode))
        return load_theme(theme_name, ui_mode)

    monkeypatch.setattr(THEME_MANAGER, "_palettes", {}, raising=False)
    monkeypatch.setattr(THEME_MANAGER, "_load_theme_internal", record_load)
    yield loads
    THEME_MANAGER.remove_color_overrides(VARIANT)


def test_palette_is_loaded_once_per_variant(palette_loads):
    dark = THEME_MANAGER.get_color_scheme(VARIANT)
    assert THEME_MANAGER.get_color_scheme(VARIANT) == dark
    assert THEME_MANAGER.get_theme_color_scheme(VARIANT) == dark

    light = THEME_MANAGER.get_color_scheme("spyder_themes.spyder/light")
    assert light != dark
    assert palette_loads == [
        ("spyder_themes.spyder", "dark"),
        ("spyder_themes.spyder", "light"),
    ]


@pytest.mark.parametrize(
    "get_scheme",
    [THEME_MANAGER.get_color_scheme, THEME_MANAGER.get_theme_color_scheme],
)
def test_changing_a_returned_scheme_does_not_change_the_next(
    palette_loads, get_scheme
):
    scheme = get_scheme(VARIANT)
    expected = dict(scheme)
    scheme["keyword"] = None

    assert get_scheme(VARIANT) == expected


def test_stored_colors_are_applied_at_once(palette_loads):
    installed = THEME_MANAGER.get_color_scheme(VARIANT)
    stored = ("#010203", True, False)

    THEME_MANAGER.set_conf(f"{VARIANT}/keyword", stored)
    assert THEME_MANAGER.get_color_scheme(VARIANT)["keyword"] == stored
    assert THEME_MANAGER.get_theme_color_scheme(VARIANT) == installed

    THEME_MANAGER.remove_color_overrides(VARIANT)
    assert THEME_MANAGER.get_color_scheme(VARIANT) == installed


def test_selecting_another_variant_changes_the_default_scheme(palette_loads):
    selected = THEME_MANAGER.get_conf("selected")
    try:
        for variant in (VARIANT, "spyder_themes.spyder/light"):
            THEME_MANAGER.set_conf("selected", variant)
            assert THEME_MANAGER.get_color_scheme(
                "spyder"
            ) == THEME_MANAGER.get_color_scheme(variant)
    finally:
        THEME_MANAGER.set_conf("selected", selected)
