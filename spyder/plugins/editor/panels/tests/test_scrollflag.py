# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License


# Standard library imports
import os
import sys

# Third party imports
import pytest
from lsprotocol import types as lsp
from qtpy.QtCore import QPoint, Qt, QThread
from qtpy.QtGui import QFont

# Local imports
from spyder.plugins.debugger.panels.debuggerpanel import DebuggerPanel
from spyder.plugins.debugger.utils.breakpointsmanager import BreakpointsManager
from spyder.plugins.editor.api.panel import PanelPosition
from spyder.plugins.editor.widgets.codeeditor import CodeEditor

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def editor_bot(qtbot):
    widget = CodeEditor(None, panels=[(DebuggerPanel, PanelPosition.LEFT)])
    widget.setup_editor(
        linenumbers=True,
        markers=True,
        show_blanks=True,
        scrollflagarea=True,
        font=QFont("Courier New", 10),
        color_scheme="Zenburn",
        language="Python",
    )
    qtbot.addWidget(widget)
    return widget


# ---------------------------------------------------------------------------
# Examples to Test Against
# ---------------------------------------------------------------------------
long_code = """Line1
Line2
Line3
Line4
Line5
Line6
Line7
Line8
Line9
Line10
Line11
Line12
Line13
Line14
Line15
Line16
Line17
Line18
Line19
Line20
"""

short_code = """line1: Occurences
line2: Breakpoints
line3: TODOs
line4: Code Analysis: warning
line5: Code Analysis: error
line6: Found Results
"""


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_enabled(editor_bot):
    """"Test that enabling and disabling the srollflagarea panel make
    it visible or invisible depending on the case."""
    editor = editor_bot
    sfa = editor.scrollflagarea
    editor.show()
    editor.set_text(short_code)

    assert sfa.isVisible()
    sfa.set_enabled(False)
    assert not sfa.isVisible()


@pytest.mark.skipif(sys.platform.startswith('linux'),
                    reason="Fails in Linux")
def test_flag_painting(editor_bot, qtbot):
    """"Test that there is no error when painting all flag types on the
    scrollbar area when the editor vertical scrollbar is visible and not
    visible. There is seven different flags: breakpoints, todos, warnings,
    errors, found_results, and occurences"""
    editor = editor_bot
    editor.filename = "file.py"
    editor.breakpoints_manager = BreakpointsManager(editor)
    sfa = editor.scrollflagarea

    editor.resize(450, 300)
    editor.show()

    # Set a short text in the editor and assert that the slider is not visible.
    editor.set_text(short_code)
    qtbot.waitUntil(lambda: not sfa.slider)

    # Trigger the painting of all flag types.
    editor.breakpoints_manager.toogle_breakpoint(line_number=2)
    editor.process_todo([[True, 3]])
    analysis = [
        lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=4, character=0),
                end=lsp.Position(line=4, character=1),
            ),
            message='E227 warning',
            severity=lsp.DiagnosticSeverity.Warning,
            code='E227',
            source='flake8',
        ),
        lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=5, character=0),
                end=lsp.Position(line=5, character=1),
            ),
            message='syntax error',
            severity=lsp.DiagnosticSeverity.Error,
            source='pyflakes',
        ),
    ]
    editor.process_code_analysis(analysis)
    editor.highlight_found_results('line6')
    with qtbot.waitSignal(editor.sig_flags_changed, raising=True,
                          timeout=5000):
        cursor = editor.textCursor()
        cursor.setPosition(2)
        editor.setTextCursor(cursor)

    # Set a long text in the editor and assert that the slider is visible.
    editor.set_text(long_code)

    # Trigger the painting of all flag types.
    editor.breakpoints_manager.toogle_breakpoint(line_number=2)
    editor.process_todo([[True, 3]])
    analysis = [
        lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=4, character=0),
                end=lsp.Position(line=4, character=1),
            ),
            message='E227 warning',
            severity=lsp.DiagnosticSeverity.Warning,
            code='E227',
            source='flake8',
        ),
        lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=5, character=0),
                end=lsp.Position(line=5, character=1),
            ),
            message='syntax error',
            severity=lsp.DiagnosticSeverity.Error,
            source='pyflakes',
        ),
    ]
    editor.process_code_analysis(analysis)
    editor.highlight_found_results('line6')
    with qtbot.waitSignal(editor.sig_flags_changed, raising=True,
                          timeout=5000):
        cursor = editor.textCursor()
        cursor.setPosition(2)
        editor.setTextCursor(cursor)


def test_range_indicator_visible_on_hover_only(editor_bot, qtbot):
    """Test that the slider range indicator is visible only when hovering
    over the scrollflag area when the editor vertical scrollbar is visible.
    The scrollflag area should remain hidden at all times when the editor
    vertical scrollbar is not visible."""
    editor = editor_bot
    sfa = editor.scrollflagarea
    editor.show()

    # Set a short text in the editor and assert that the slider is not visible.
    editor.set_text(short_code)
    editor.resize(450, 150)
    qtbot.waitUntil(lambda: not sfa.slider)

    # Move the mouse cursor to the center of the scrollflagarea and assert
    # that the slider range indicator remains hidden. The slider range
    # indicator should remains hidden at all times when the vertical scrollbar
    # of the editor is not visible.
    x = int(sfa.width()/2)
    y = int(sfa.height()/2)
    qtbot.mouseMove(sfa, pos=QPoint(x, y), delay=-1)

    assert sfa._range_indicator_is_visible is False

    # Set a long text in the editor and assert that the slider is visible.
    editor.set_text(long_code)
    editor.resize(450, 150)
    qtbot.waitUntil(lambda: sfa.slider)

    # Move the mouse cursor to the center of the scrollflagarea and assert
    # that the slider range indicator is now shown. When the vertical scrollbar
    # of the editor is visible, the slider range indicator should be visible
    # only when the mouse cursor hover above the scrollflagarea.
    x = int(sfa.width()/2)
    y = int(sfa.height()/2)
    qtbot.mouseMove(sfa, pos=QPoint(x, y), delay=-1)
    qtbot.wait(500)

    assert sfa._range_indicator_is_visible is True

    # Move the mouse cursor outside of the scrollflagarea and assert that the
    # slider range indicator becomes hidden.
    x = int(editor.width()/2)
    y = int(editor.height()/2)
    qtbot.mouseMove(editor, pos=QPoint(x, y), delay=-1)
    qtbot.waitUntil(lambda: not sfa._range_indicator_is_visible)


def test_range_indicator_alt_modifier_response(editor_bot, qtbot):
    """Test that the slider range indicator is visible while the alt key is
    held down while the cursor is over the editor, but outside of the
    scrollflag area. In addition, while the alt key is held down, mouse
    click events in the editor should be forwarded to the scrollfag area and
    should set the value of the editor vertical scrollbar."""
    editor = editor_bot
    sfa = editor.scrollflagarea
    sfa._unit_testing = True
    vsb = editor.verticalScrollBar()

    editor.show()
    editor.resize(600, 150)

    # Set a long text in the editor and assert that the slider is visible.
    editor.set_text(long_code)
    qtbot.waitUntil(lambda: sfa.slider)
    qtbot.wait(500)

    # Set the cursor position to the center of the editor.
    w = editor.width()
    h = editor.height()
    qtbot.mousePress(editor, Qt.LeftButton, pos=QPoint(w//2, h//2))
    qtbot.mouseRelease(editor, Qt.LeftButton, pos=QPoint(w//2, h//2))

    # Hold the alt key and assert that the slider range indicator is visible.
    # Because it is not possible to simulate the action of holding the alt
    # key down in pytest-qt, this is done through a flag in the ScrollFlagArea
    # that is set to True when pressing the alt key and to false when releasing
    # it. This flag is only used for testing purpose.
    qtbot.keyPress(editor, Qt.Key_Alt)
    editor.resize(600, 150)
    x = int(sfa.width()/2)
    y = int(sfa.height()/2)
    qtbot.mouseMove(sfa, pos=QPoint(x, y), delay=-1)
    qtbot.waitUntil(lambda: sfa._range_indicator_is_visible)

    # While the alt key is pressed, click with the mouse in the middle of the
    # editor's height and assert that the editor vertical scrollbar has moved
    # to its middle range position.
    with qtbot.waitSignal(editor.sig_scrollflag_shortcut_click, raising=True):
        qtbot.mousePress(editor.viewport(), Qt.LeftButton,
                         Qt.AltModifier, QPoint(w//2, h//2))
        qtbot.mouseRelease(editor.viewport(), Qt.LeftButton,
                           Qt.AltModifier, QPoint(w//2, h//2))
    assert vsb.value() == (vsb.minimum()+vsb.maximum())//2

    # While the alt key is pressed, click with the mouse at the top of the
    # editor's height and assert that the editor vertical scrollbar has moved
    # to its minimum position.
    with qtbot.waitSignal(editor.sig_scrollflag_shortcut_click, raising=True):
        qtbot.mousePress(editor.viewport(), Qt.LeftButton,
                         Qt.AltModifier, QPoint(w//2, 1))
        qtbot.mouseRelease(editor.viewport(), Qt.LeftButton,
                           Qt.AltModifier, QPoint(w//2, 1))
    assert vsb.value() == vsb.minimum()

    # While the alt key is pressed, click with the mouse at the bottom of the
    # editor's height and assert that the editor vertical scrollbar has moved
    # to its maximum position.
    with qtbot.waitSignal(editor.sig_scrollflag_shortcut_click, raising=True):
        qtbot.mousePress(editor.viewport(), Qt.LeftButton,
                         Qt.AltModifier, QPoint(w//2, h-1))
        qtbot.mouseRelease(editor.viewport(), Qt.LeftButton,
                           Qt.AltModifier, QPoint(w//2, h-1))
    assert vsb.value() == vsb.maximum()

    # Release the alt key and assert that the slider range indicator is
    # not visible.
    editor.resize(600, 150)
    x = int(sfa.width()/2)
    y = int(sfa.height()/2)
    qtbot.mouseMove(sfa, pos=QPoint(x*100, y), delay=-1)
    qtbot.keyRelease(editor, Qt.Key_Alt)
    qtbot.waitUntil(lambda: not sfa._range_indicator_is_visible, timeout=3000)


def test_closing_the_editor_waits_for_the_running_flags_update(editor_bot):
    editor = editor_bot
    thread = editor.scrollflagarea._update_flags_thread
    thread.run = lambda: QThread.msleep(300)
    thread.start()
    assert thread.isRunning()

    try:
        editor.close()
        assert not thread.isRunning()
    finally:
        thread.wait()


def test_flags_update_requested_before_closing_starts_no_thread(editor_bot):
    editor = editor_bot
    sfa = editor.scrollflagarea
    thread = sfa._update_flags_thread

    editor.sig_flags_changed.emit()
    editor.close()

    # Make the debounced update now. Waiting for it would delete the editor.
    sfa.update_flags.flush()
    try:
        assert not thread.isRunning()
        assert not thread.isFinished()
    finally:
        thread.wait()


if __name__ == "__main__":  # pragma: no cover
    pytest.main([os.path.basename(__file__)])
