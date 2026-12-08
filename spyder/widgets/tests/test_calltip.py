# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the tooltip and calltip widgets."""

# Third party imports
from qtpy.QtWidgets import QLabel

# Local imports
from spyder.widgets.calltip import get_tip_size


def test_get_tip_size(qtbot):
    label = QLabel()
    qtbot.addWidget(label)
    label.setMaximumWidth(300)

    # Without word wrap the size is the hint of the label.
    label.setText("<p>short</p><p>a second line, longer than the first</p>")
    hint = label.sizeHint()
    assert get_tip_size(label) == hint

    # A text that fits keeps the width it has without wrapping. The hint of
    # a label with word wrap can be narrower.
    label.setWordWrap(True)
    assert get_tip_size(label) == hint
    assert label.wordWrap()

    # A longer text takes the maximum width and wraps.
    label.setText("<p>" + "word " * 100 + "</p>")
    size = get_tip_size(label)
    assert size.width() == 300
    assert size.height() > 3 * hint.height()
