# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for the Win32 system caret used by Windows Magnifier."""

# Standard library imports
import ctypes
import os

# Third party imports
import pytest
from qtpy.QtGui import QTextCursor

# Local imports
from spyder.plugins.editor.widgets.codeeditor.system_caret_mixin import (
    SYSTEM_CARET_SUPPORTED
)


TEXT = "\n".join(f"line_{i} = {i}" for i in range(100))


def move_to_line(codeeditor, line, column=0):
    """Move the text cursor to the given line and column."""
    cursor = codeeditor.textCursor()
    cursor.movePosition(QTextCursor.Start)
    cursor.movePosition(QTextCursor.Down, n=line)
    cursor.movePosition(QTextCursor.Right, n=column)
    codeeditor.setTextCursor(cursor)


def test_system_caret_geometry(codeeditor):
    """
    Check that the caret position includes the viewport offset, i.e. the
    width of the line number area.

    With Qt 5, the position computed by Qt doesn't include it, which makes
    Windows Magnifier show the caret too far to the left.
    """
    codeeditor.set_text(TEXT)
    move_to_line(codeeditor, 3, column=4)

    x, y, height = codeeditor._system_caret_geometry()

    ratio = codeeditor.devicePixelRatioF()
    rect = codeeditor.cursorRect()
    expected = codeeditor.viewport().mapTo(
        codeeditor.window(), rect.topLeft()
    )

    assert (x, y) == (round(expected.x() * ratio), round(expected.y() * ratio))
    assert height >= 2

    # The line number area is to the left of the viewport, so the caret must
    # be to the right of the cursor position in viewport coordinates.
    assert codeeditor.viewport().x() > 0
    assert x > round(rect.x() * ratio)


def test_system_caret_geometry_follows_cursor(codeeditor):
    """Check that the caret position follows the text cursor."""
    codeeditor.set_text(TEXT)

    move_to_line(codeeditor, 1)
    _x1, y1, _h1 = codeeditor._system_caret_geometry()
    move_to_line(codeeditor, 5)
    _x2, y2, _h2 = codeeditor._system_caret_geometry()

    assert y2 > y1


@pytest.mark.skipif(
    SYSTEM_CARET_SUPPORTED, reason="Only meaningful on non-Windows systems"
)
def test_no_system_caret_outside_windows(codeeditor, qtbot):
    """Check that nothing is done on other operating systems."""
    codeeditor.set_text(TEXT)
    codeeditor.setFocus()
    move_to_line(codeeditor, 2)
    qtbot.wait(50)

    assert not codeeditor._system_caret_created


@pytest.mark.skipif(not os.name == 'nt', reason="Windows only")
def test_system_caret_on_windows(codeeditor, qtbot):
    """
    Check that the system caret is created on focus, moved with the text
    cursor and destroyed when focus is lost.
    """
    user32 = ctypes.windll.user32
    codeeditor.set_text(TEXT)

    codeeditor.activateWindow()
    codeeditor.setFocus()
    qtbot.waitUntil(codeeditor.hasFocus)
    qtbot.waitUntil(lambda: codeeditor._system_caret_created)

    def caret_position():
        point = ctypes.wintypes.POINT()
        assert user32.GetCaretPos(ctypes.byref(point))
        return point.x, point.y

    move_to_line(codeeditor, 10, column=2)
    x, y, _height = codeeditor._system_caret_geometry()
    qtbot.waitUntil(lambda: caret_position() == (x, y))

    codeeditor.clearFocus()
    qtbot.waitUntil(lambda: not codeeditor._system_caret_created)


if __name__ == '__main__':
    pytest.main(['-x', __file__, '-vv', '-rw'])
