# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Utilities for fonts.
"""

# Third party imports
from qtpy import QT_VERSION
from qtpy.QtGui import QFont, QFontDatabase

# Local imports
from spyder.config.manager import CONF


def font_is_installed(font):
    """Check if font is installed"""
    db = QFontDatabase() if QT_VERSION.startswith("5") else QFontDatabase
    return [fam for fam in db.families() if str(fam) == font]


def get_family(families):
    """Return the first installed font family in family list"""
    if not isinstance(families, list):
        families = [ families ]
    for family in families:
        if font_is_installed(family):
            return family
    else:
        print("Warning: None of the following fonts is installed: %r" % families)  # spyder: test-skip
        return QFont().family()


# OpenType features that make ligatures. Coding fonts such as Cascadia Code
# and Fira Code build them with contextual alternates ("calt"), so turning
# off standard ligatures ("liga") alone doesn't remove them.
LIGATURE_FEATURES = ("calt", "liga")


def ligatures_can_be_disabled():
    """Return True if this Qt version can turn font ligatures off."""
    # QFont.setFeature was added in Qt 6.7
    return hasattr(QFont, "setFeature")


def set_ligatures(font, enabled):
    """
    Show or hide the ligatures of a font.

    Parameters
    ----------
    font : QFont
        Font to change in place.
    enabled : bool
        If True, use the font's own ligatures, which is the default. If
        False, turn them off. This does nothing on Qt versions older than 6.7.
    """
    if not ligatures_can_be_disabled():
        return

    for feature in LIGATURE_FEATURES:
        tag = QFont.Tag(feature)
        if enabled:
            font.unsetFeature(tag)
        else:
            font.setFeature(tag, 0)


FONT_CACHE = {}

def get_font(section='appearance', option='font', font_size_delta=0):
    """Get console font properties depending on OS and user options"""
    font = FONT_CACHE.get((section, option, font_size_delta))

    if font is None:
        families = CONF.get(section, option+"/family", None)

        if families is None:
            return QFont()

        family = get_family(families)
        weight = QFont.Normal
        italic = CONF.get(section, option+'/italic', False)

        if CONF.get(section, option+'/bold', False):
            weight = QFont.Bold

        size = CONF.get(section, option+'/size', 9) + font_size_delta
        font = QFont(family, size, weight)
        font.setItalic(italic)
        FONT_CACHE[(section, option, font_size_delta)] = font

    size = CONF.get(section, option+'/size', 9) + font_size_delta
    if size > 0:
        font.setPointSize(size)
    set_ligatures(font, CONF.get(section, option + '/ligatures', True))
    return font


def set_font(font, section='appearance', option='font'):
    """Set font properties in our config system."""
    CONF.set(section, option+'/family', str(font.family()))
    CONF.set(section, option+'/size', float(font.pointSize()))
    CONF.set(section, option+'/italic', int(font.italic()))
    CONF.set(section, option+'/bold', int(font.bold()))

    # This function is only used to set fonts that were changed through
    # Preferences. And in that case it's not possible to set a delta.
    font_size_delta = 0

    FONT_CACHE[(section, option, font_size_delta)] = font
