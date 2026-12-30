# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the font utilities."""

# Third party imports
import pytest
from qtpy.QtGui import QFont

# Local imports
from spyder.config.manager import CONF
from spyder.utils import fonts
from spyder.utils.fonts import (
    get_font,
    ligatures_can_be_disabled,
    set_ligatures,
)


# Coding fonts such as Cascadia Code make their ligatures with "calt" as well
# as "liga", so both must be turned off. Listed here rather than imported, so
# that a change to the features used by Spyder makes these tests fail.
LIGATURE_FEATURES = ("calt", "liga")


requires_font_features = pytest.mark.skipif(
    not ligatures_can_be_disabled(),
    reason="Turning off ligatures requires Qt 6.7 or later"
)


def ligatures_are_off(font):
    """Check that all ligature features are turned off in a font."""
    return all(
        font.isFeatureSet(QFont.Tag(feature))
        and font.featureValue(QFont.Tag(feature)) == 0
        for feature in LIGATURE_FEATURES
    )


def ligatures_are_default(font):
    """Check that no ligature feature is set, so the font's own are used."""
    return not any(
        font.isFeatureSet(QFont.Tag(feature)) for feature in LIGATURE_FEATURES
    )


@requires_font_features
def test_set_ligatures(qtbot):
    """Ligatures can be turned off and back on to the font's default."""
    font = QFont("Monospace", 10)
    assert ligatures_are_default(font)

    set_ligatures(font, False)
    assert ligatures_are_off(font)

    set_ligatures(font, True)
    assert ligatures_are_default(font)


@requires_font_features
def test_get_font_follows_ligatures_option(qtbot):
    """get_font turns ligatures off and on again following its option."""
    try:
        CONF.set('appearance', 'font/ligatures', False)
        assert ligatures_are_off(get_font())

        # The font is cached, so it must also change back
        CONF.set('appearance', 'font/ligatures', True)
        assert ligatures_are_default(get_font())
    finally:
        CONF.set('appearance', 'font/ligatures', True)


def test_set_ligatures_does_nothing_without_qt_support(qtbot, monkeypatch):
    """On Qt versions older than 6.7, fonts are left unchanged."""
    monkeypatch.setattr(fonts, "ligatures_can_be_disabled", lambda: False)
    font = QFont("Monospace", 10)
    before = QFont(font)

    set_ligatures(font, False)

    assert font == before


if __name__ == "__main__":
    pytest.main()
