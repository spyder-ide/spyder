# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) Spyder Project Contributors
#
# Licensed under the terms of the MIT License
# (see LICENSE.txt for details)
# -----------------------------------------------------------------------------

# Third-party imports
import pytest
from qtpy.QtWidgets import QMessageBox
from spyder_themes.spyder import SpyderPaletteLight

# Local imports
from spyder.config.manager import CONF
from spyder.plugins.appearance.plugin import Appearance
from spyder.utils.theme_manager import COLOR_SCHEME_KEYS, THEME_MANAGER
from spyder.widgets.config import SpyderConfigPage
from spyder.plugins.preferences.tests.conftest import (  # noqa
    config_dialog,
    MainWindowMock
)


def get_variant_ids(widget):
    """Theme variant ids currently listed in the schemes combobox."""
    cb = widget.schemes_combobox
    out = []
    for i in range(cb.count()):
        data = cb.itemData(i)
        if data:
            out.append(data)
    return out


def index_for_variant(widget, variant_id):
    idx = widget.schemes_combobox.findData(variant_id)
    assert idx != -1, f"Missing combobox entry for variant {variant_id!r}"
    return idx


def get_stored_color_options():
    """Color options of all theme variants stored in the configuration."""
    return [
        f"{variant}/{key}"
        for variant in THEME_MANAGER.get_available_theme_variants()
        for key in COLOR_SCHEME_KEYS
        if CONF.has_option("appearance", f"{variant}/{key}")
    ]


@pytest.fixture
def no_stored_colors():
    """Remove the stored color options before and after the test."""
    for option in get_stored_color_options():
        CONF.remove_option("appearance", option)

    yield

    for option in get_stored_color_options():
        CONF.remove_option("appearance", option)


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_apply_theme_variant_requests_restart(
    config_dialog, mocker, qtbot  # noqa
):
    """
    Changing the selected theme variant applies config and asks for restart.
    """
    mocker.patch.object(
        SpyderConfigPage, "prompt_restart_required", return_value=True
    )
    mocker.patch.object(SpyderConfigPage, "restart")

    dlg = config_dialog
    widget = dlg.get_page()

    initial = widget.current_scheme
    variant_ids = get_variant_ids(widget)
    others = [v for v in variant_ids if v != initial]

    assert SpyderConfigPage.prompt_restart_required.call_count == 0
    assert SpyderConfigPage.restart.call_count == 0

    other = others[0]
    widget.schemes_combobox.setCurrentIndex(index_for_variant(widget, other))
    dlg.apply_btn.click()
    assert SpyderConfigPage.prompt_restart_required.call_count == 1
    assert SpyderConfigPage.restart.call_count == 1

    widget.schemes_combobox.setCurrentIndex(index_for_variant(widget, initial))
    dlg.apply_btn.click()
    assert SpyderConfigPage.prompt_restart_required.call_count == 2
    assert SpyderConfigPage.restart.call_count == 2

    third_candidates = [v for v in variant_ids if v not in (initial, other)]
    if third_candidates:
        third = third_candidates[0]
        widget.schemes_combobox.setCurrentIndex(
            index_for_variant(widget, third)
        )
        dlg.apply_btn.click()
        assert SpyderConfigPage.prompt_restart_required.call_count == 3
        assert SpyderConfigPage.restart.call_count == 3


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_open_stores_no_colors(no_stored_colors, config_dialog):  # noqa
    """Opening the preferences stores no color options."""
    assert get_stored_color_options() == []


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_apply_stores_only_edited_color(
    no_stored_colors, config_dialog  # noqa
):
    """Applying an edited color stores that color and no other."""
    widget = config_dialog.get_page()
    variant = widget.current_scheme
    editor = widget.scheme_editor_dialog
    editor.widgets[variant]["function"][0].lineedit.setText("#123456")

    config_dialog.apply_btn.click()

    assert get_stored_color_options() == [f"{variant}/function"]
    assert CONF.get("appearance", f"{variant}/function")[0] == "#123456"


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_reset_removes_stored_colors(
    no_stored_colors, config_dialog, mocker  # noqa
):
    """Resetting a variant removes its stored colors and shows the theme's."""
    mocker.patch.object(
        QMessageBox, "question", return_value=QMessageBox.Yes
    )
    widget = config_dialog.get_page()
    variant = widget.current_scheme
    editor = widget.scheme_editor_dialog
    function_edit = editor.widgets[variant]["function"][0].lineedit
    function_edit.setText("#123456")
    config_dialog.apply_btn.click()
    CONF.set("appearance", f"{variant}/normal", ("#abcdef", True, False))
    assert len(get_stored_color_options()) == 2

    widget.reset_to_default()
    config_dialog.apply_btn.click()

    assert get_stored_color_options() == []
    theme_colors = THEME_MANAGER.get_theme_color_scheme(variant)
    assert function_edit.text() == theme_colors["function"][0]
    normal_edits = editor.widgets[variant]["normal"]
    assert normal_edits[0].lineedit.text() == theme_colors["normal"][0]
    assert normal_edits[1].isChecked() == theme_colors["normal"][1]
    assert THEME_MANAGER.get_color_scheme(variant) == theme_colors


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_palette_color_wins_after_open(
    no_stored_colors, config_dialog, monkeypatch  # noqa
):
    """
    A color that a palette defines is used when the user stored none, also
    after the preferences were opened.
    """
    variant = "spyder_themes.spyder/light"
    monkeypatch.setattr(
        SpyderPaletteLight,
        "EDITOR_FUNCTION",
        ("#010203", False, False),
        raising=False,
    )

    assert THEME_MANAGER.get_color_scheme(variant)["function"][0] == "#010203"

    CONF.set(
        "appearance", f"{variant}/function", ("#040506", False, False)
    )
    assert THEME_MANAGER.get_color_scheme(variant)["function"][0] == "#040506"
