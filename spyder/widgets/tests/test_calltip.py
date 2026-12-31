# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the tooltip and calltip widgets."""

# Third party imports
import pytest
from qtpy.QtCore import QPoint, Qt
from qtpy.QtWidgets import QApplication, QLabel, QPlainTextEdit

# Local imports
from spyder.widgets.calltip import get_tip_size, ToolTipWidget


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


@pytest.fixture
def tooltip(qtbot, mocker):
    # Tips are only shown while the application is active.
    mocker.patch.object(
        QApplication, "applicationState", return_value=Qt.ApplicationActive
    )
    editor = QPlainTextEdit()
    qtbot.addWidget(editor)
    editor.resize(600, 400)
    editor.show()
    return ToolTipWidget(editor)


@pytest.mark.parametrize("as_hint", [True, False])
def test_click_on_link_of_tooltip(qtbot, tooltip, as_hint):
    """A click on a link follows it and a click elsewhere shows Help."""
    links, helps = [], []
    tooltip.sig_link_clicked.connect(links.append)
    tooltip.sig_help_requested.connect(helps.append)
    tooltip.sig_completion_help_requested.connect(
        lambda *args: helps.append(args)
    )
    if as_hint:
        tooltip.set_as_hint()
    else:
        tooltip.set_as_hover()

    url = "file:///tmp/t.py#L8,7"
    text = f'<a href="{url}">a long link</a><br><br><br>The documentation'
    completion_doc = {"name": "f"} if as_hint else None

    def show_tip():
        tooltip.show_tip(
            QPoint(10, 10),
            text,
            completion_doc=completion_doc,
            show_help_on_click=True,
        )
        assert tooltip.isVisible()

    on_link = QPoint(20, 10)

    show_tip()
    outside = QPoint(20, tooltip.height() - 8)
    # The tip can appear below a mouse that does not move.
    qtbot.mousePress(tooltip, Qt.LeftButton, pos=on_link)
    assert tooltip.isVisible()
    qtbot.mouseRelease(tooltip, Qt.LeftButton, pos=on_link)
    assert (links, helps) == ([url], [])
    assert not tooltip.isVisible()

    show_tip()
    qtbot.mouseClick(tooltip, Qt.LeftButton, pos=outside)
    assert links == [url]
    assert len(helps) == 1

    # The mouse leaves the link before the click.
    show_tip()
    qtbot.mouseMove(tooltip, on_link)
    qtbot.mouseMove(tooltip, outside)
    qtbot.mouseClick(tooltip, Qt.LeftButton, pos=outside)
    assert links == [url]
    assert len(helps) == 2
