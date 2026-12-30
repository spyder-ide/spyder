# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) Spyder Project Contributors
#
# Licensed under the terms of the MIT License
# (see LICENSE.txt for details)
# -----------------------------------------------------------------------------

# Third-party imports
import pytest

# Local imports
from spyder.config.manager import CONF
from spyder.plugins.appearance.plugin import Appearance
from spyder.utils import fonts
from spyder.utils.fonts import get_font, ligatures_can_be_disabled
from spyder.utils.tests.test_fonts import (
    ligatures_are_default,
    ligatures_are_off,
)
from spyder.widgets.config import SpyderConfigPage
from spyder.plugins.preferences.tests.conftest import (  # noqa
    config_dialog,
    MainWindowMock
)


@pytest.fixture
def qt_without_font_features(mocker):
    """Act as if Qt can't turn ligatures off, as before Qt 6.7."""
    mocker.patch.object(fonts, "ligatures_can_be_disabled", return_value=False)
    mocker.patch(
        "spyder.plugins.appearance.confpage.ligatures_can_be_disabled",
        return_value=False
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


@pytest.mark.skipif(
    not ligatures_can_be_disabled(),
    reason="Turning off ligatures requires Qt 6.7 or later"
)
@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_ligatures_option(config_dialog, qtbot):  # noqa
    """
    Turning off ligatures updates the preview at once, and the fonts after
    applying.
    """
    dlg = config_dialog
    widget = dlg.get_page()
    checkbox = widget.ligatures_checkbox.checkbox
    assert checkbox.isEnabled()
    assert checkbox.isChecked()

    try:
        # Click like a user would: Preferences only saves clicked options
        checkbox.click()
        assert not checkbox.isChecked()
        assert ligatures_are_off(widget.preview_editor.font())
        assert ligatures_are_default(get_font())

        dlg.apply_btn.click()
        assert CONF.get('appearance', 'font/ligatures') is False
        assert ligatures_are_off(get_font())

        checkbox.click()
        assert ligatures_are_default(widget.preview_editor.font())
        dlg.apply_btn.click()
        assert CONF.get('appearance', 'font/ligatures') is True
        assert ligatures_are_default(get_font())
    finally:
        CONF.set('appearance', 'font/ligatures', True)


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Appearance]]],
    indirect=True)
def test_ligatures_option_needs_qt_6_7(
    qt_without_font_features, config_dialog  # noqa
):
    """The ligatures option is disabled when Qt can't turn them off."""
    widget = config_dialog.get_page()
    checkbox = widget.ligatures_checkbox.checkbox
    assert not checkbox.isEnabled()
    assert "Qt 6.7" in widget.ligatures_checkbox.help_label.tip_text
