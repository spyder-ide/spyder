# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""
Tests for pathmanager.py
"""
# Standard library imports
import os

# Test library imports
from flaky import flaky
import pytest
from qtpy import PYSIDE6
from qtpy.QtCore import Qt
from qtpy.QtGui import QFont, QTextCursor
from qtpy.QtWebEngineCore import QWebEngineFindTextResult
from qtpy.QtWidgets import QVBoxLayout, QWidget

# Local imports
from spyder.plugins.editor.widgets.codeeditor import CodeEditor
from spyder.widgets.browser import WebView
from spyder.widgets.findreplace import FindReplace
from spyder.utils.stylesheet import APP_STYLESHEET


def get_text_changed_receivers(editor):
    """Number of slots connected to the textChanged signal of editor."""
    if PYSIDE6:
        # The SIGNAL macro is only available in PySide
        from qtpy.QtCore import SIGNAL
        return editor.receivers(SIGNAL("textChanged()"))

    # PyQt has a different method signature
    return editor.receivers(editor.textChanged)


@pytest.fixture
def findreplace_editor(qtbot, request):
    """Set up CodeEditor with FindReplace widget."""
    # Widget to show together the two other below
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.setStyleSheet(str(APP_STYLESHEET))

    # Widget's layout
    layout = QVBoxLayout()
    widget.setLayout(layout)

    # Code editor
    editor = CodeEditor(parent=widget)
    editor.setup_editor(
        color_scheme='spyder_themes.spyder/dark',
        font=QFont("Courier New", 10)
    )
    widget.editor = editor
    layout.addWidget(editor)

    # Find replace
    findreplace = FindReplace(editor, enable_replace=True)
    findreplace.set_editor(editor)
    widget.findreplace = findreplace
    layout.addWidget(findreplace)

    # Resize widget and show
    widget.resize(900, 360)
    widget.show()

    return widget


@pytest.fixture
def findreplace_webview(qtbot, request):
    """Set up WebView with FindReplace widget."""
    # Widget to show together the two other below
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.setStyleSheet(str(APP_STYLESHEET))

    # Widget's layout
    layout = QVBoxLayout()
    widget.setLayout(layout)

    # WebView
    webview = WebView(parent=widget)
    widget.webview = webview
    layout.addWidget(webview)

    # Find replace
    findreplace = FindReplace(webview, enable_replace=False)
    findreplace.set_editor(webview)
    widget.findreplace = findreplace
    layout.addWidget(findreplace)

    # Resize widget and show
    widget.resize(900, 360)
    widget.show()

    return widget


def test_findreplace_multiline_replacement(findreplace_editor, qtbot):
    """
    Test find replace widget for multiline regex replacements
    See: spyder-ide/spyder#2675
    """
    expected = '\n\nhello world!\n\n'
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text('\n\nhello\n\n\nworld!\n\n')
    findreplace.show_replace()

    findreplace.re_button.setChecked(True)
    edit = findreplace.search_text.lineEdit()
    edit.clear()
    edit.setText('\\n\\n\\n')
    findreplace.replace_text.setCurrentText(' ')
    qtbot.wait(1000)
    findreplace.replace_find_all()
    qtbot.wait(1000)
    assert editor.toPlainText() == expected


def test_replace_selection(findreplace_editor, qtbot):
    """Test find replace final selection in the editor.
    For further information see spyder-ide/spyder#12745
    """
    expected = 'Spyder is greit!\nSpyder is greit!'
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text('Spyder as great!\nSpyder as great!')
    editor.select_lines(0, 2)
    findreplace.show_replace()

    edit = findreplace.search_text.lineEdit()
    edit.clear()
    edit.setText('a')

    findreplace.replace_text.setCurrentText('i')
    findreplace.replace_find_selection()
    qtbot.wait(1000)
    assert editor.get_selected_text() == expected
    assert len(editor.get_selected_text()) == len(expected)


def test_replace_all(findreplace_editor, qtbot):
    """
    Test find replace final selection in the editor.

    Regression test for spyder-ide/spyder#20403
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    findreplace.show_replace()

    findreplace.search_text.setCurrentText('a')
    findreplace.replace_text.setCurrentText('x')

    # Replace all
    editor.set_text('a\naa')
    expected = 'x\nxx'
    qtbot.wait(500)
    findreplace.replace_find_all()
    qtbot.wait(500)
    assert editor.toPlainText() == expected

    # Replace all with whole word matching
    editor.set_text('a\naa')
    expected = 'x\naa'
    qtbot.wait(500)
    qtbot.mouseClick(findreplace.words_button, Qt.LeftButton)
    findreplace.replace_find_all()
    qtbot.wait(500)
    qtbot.mouseClick(findreplace.words_button, Qt.LeftButton)
    assert editor.toPlainText() == expected

    findreplace.search_text.setCurrentText(r'a(\d+)a')
    findreplace.replace_text.setCurrentText(r'b\1b')

    # Replace all with regex
    editor.set_text('a123a\nabca')
    expected = 'b123b\nabca'
    qtbot.wait(500)
    qtbot.mouseClick(findreplace.re_button, Qt.LeftButton)
    findreplace.replace_find_all()
    qtbot.wait(500)
    qtbot.mouseClick(findreplace.re_button, Qt.LeftButton)
    assert editor.toPlainText() == expected


def test_messages_action(findreplace_editor, qtbot):
    """
    Test that we set the right icons and tooltips on messages_action.
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text('Spyder as great!')

    # Assert messages_action is not visible by default
    assert not findreplace.messages_action.isVisible()

    # Search for missing text
    edit = findreplace.search_text.lineEdit()
    edit.clear()
    qtbot.keyClicks(edit, 'foo')
    assert not findreplace.number_matches_text.isVisible()
    assert findreplace.messages_action.icon().cacheKey() == \
           findreplace.no_matches_icon.cacheKey()
    assert findreplace.messages_action.toolTip() == \
           findreplace.TOOLTIP['no_matches']

    # Assert messages_action is not visible when there's no text
    edit.selectAll()
    qtbot.keyClick(edit, Qt.Key_Delete)
    assert not findreplace.messages_action.isVisible()

    # Search with wrong regexp
    msg = ': nothing to repeat at position 0'
    edit.clear()
    findreplace.re_button.setChecked(True)
    qtbot.keyClicks(edit, '?')
    assert not findreplace.number_matches_text.isVisible()
    assert findreplace.messages_action.icon().cacheKey() == \
           findreplace.error_icon.cacheKey()
    assert findreplace.messages_action.toolTip() == \
           findreplace.TOOLTIP['regexp_error'] + msg

    # Search for available text
    edit.clear()
    qtbot.keyClicks(edit, 'great')
    qtbot.wait(500)
    assert not findreplace.messages_action.isVisible()
    assert findreplace.number_matches_text.isVisible()
    assert findreplace.number_matches_text.text() == '1 of 1'


def test_replace_text_button(findreplace_editor, qtbot):
    """
    Test that replace_text_button is checked/unchecked under different
    scenarios.
    """
    findreplace = findreplace_editor.findreplace
    findreplace.hide()

    # Show replace row directly
    findreplace.show(hide_replace=False)
    qtbot.wait(500)
    assert findreplace.replace_text_button.isChecked()

    # Hide with the close button and show find row only
    qtbot.mouseClick(findreplace.close_button, Qt.LeftButton)
    findreplace.show(hide_replace=True)
    qtbot.wait(500)
    assert not findreplace.replace_text_button.isChecked()

    # Show both find and replace rows and then only the find one
    findreplace.show(hide_replace=False)
    qtbot.wait(500)
    findreplace.show(hide_replace=True)
    assert not findreplace.replace_text_button.isChecked()


def test_update_matches(findreplace_editor, qtbot):
    """
    Test that we update the total number of matches when the editor text has
    changed.
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text('foo\nfoo\n')

    # Search for present text
    edit = findreplace.search_text.lineEdit()
    edit.clear()
    edit.setFocus()
    qtbot.keyClicks(edit, 'foo')
    assert findreplace.number_matches_text.text() == '1 of 2'

    # Add the same text and check matches were updated
    editor.setFocus()
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    qtbot.keyClicks(editor, 'foo')
    qtbot.wait(500)
    assert findreplace.number_matches_text.text() == '3 matches'

    # Assert found results are highlighted in the editor
    assert len(editor.found_results) == 3

    # Check we don't update matches when the widget is hidden
    findreplace.hide()
    qtbot.wait(500)
    qtbot.keyClick(editor, Qt.Key_Return)
    qtbot.keyClicks(editor, 'foo')
    qtbot.wait(500)
    assert findreplace.number_matches_text.text() == '3 matches'


def test_clear_action(findreplace_editor, qtbot):
    """
    Test that clear_action in the search_text line edit is working as expected.
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    clear_action = findreplace.search_text.lineEdit().clear_action
    editor.set_text('foo\nfoo\n')

    # clear_action should not be visible when the widget is shown
    assert not clear_action.isVisible()

    # Search for some existing text and check clear_action is visible
    edit = findreplace.search_text.lineEdit()
    edit.setFocus()
    qtbot.keyClicks(edit, 'foo')
    assert clear_action.isVisible()
    qtbot.wait(500)

    # Trigger clear_action and assert it's hidden, along with
    # number_matches_text
    clear_action.triggered.emit()
    assert not clear_action.isVisible()
    assert not findreplace.number_matches_text.isVisible()

    # Search for unexisting text
    edit.clear()
    edit.setFocus()
    qtbot.keyClicks(edit, 'bar')
    qtbot.wait(500)
    assert findreplace.messages_action.isVisible()

    # Trigger clear_action and assert messages_action is hidden
    clear_action.triggered.emit()
    qtbot.wait(500)
    assert not findreplace.messages_action.isVisible()


def test_replace_regex_without_line_break(findreplace_editor, qtbot):
    """Test a regular expression replace in text without line breaks."""
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text("a = 1")
    edit = findreplace.search_text.lineEdit()
    edit.setFocus()
    qtbot.keyClicks(edit, r"\d")

    findreplace.re_button.setChecked(True)
    findreplace.replace_text_button.setChecked(True)
    findreplace.replace_text.setCurrentText("2")
    qtbot.wait(100)
    findreplace.replace_find()
    assert editor.toPlainText() == "a = 2"


def test_replace_all_backslash(findreplace_editor, qtbot):
    """
    Test that we can replace all occurrences of a certain text with an
    expression that contains backslashes.

    This is a regression test for issue spyder-ide/spyder#21007
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace

    # Replace all instances of | by \
    editor.set_text("a | b | c")
    edit = findreplace.search_text.lineEdit()
    edit.setFocus()
    qtbot.keyClicks(edit, '|')

    findreplace.replace_text_button.setChecked(True)
    findreplace.replace_text.setCurrentText('\\')
    qtbot.wait(100)
    findreplace.replace_find_all()
    assert editor.toPlainText() == "a \\ b \\ c"

    # Clear editor and edit
    editor.selectAll()
    qtbot.keyClick(edit, Qt.Key_Delete)
    edit.clear()

    # Replace all instances of \alpha by \beta
    editor.set_text("\\Psi\n\\alpha\n\\beta\n\\alpha")
    edit.setFocus()
    qtbot.keyClicks(edit, "\\alpha")

    findreplace.replace_text.setCurrentText('\\beta')
    qtbot.wait(100)
    findreplace.replace_find_all()
    assert editor.toPlainText() == "\\Psi\n\\beta\n\\beta\n\\beta"


def test_unset_editor(findreplace_editor, qtbot):
    """
    Test that unsetting the editor also disconnects from it.

    Regression test for issue #25298
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    n_connections = get_text_changed_receivers(editor)

    findreplace.set_editor(None)

    assert get_text_changed_receivers(editor) == n_connections - 1


def test_reset_editor(findreplace_editor, qtbot):
    """
    Test that setting an editor again after unsetting it doesn't connect to it
    twice.

    Regression test for issue #25298
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    n_connections = get_text_changed_receivers(editor)

    findreplace.set_editor(None)
    findreplace.set_editor(editor)

    assert get_text_changed_receivers(editor) == n_connections


def test_update_matches_without_editor(findreplace_editor, qtbot):
    """
    Test that updating matches without an editor is a no-op instead of an error.

    Regression test for issue #25298
    """
    findreplace = findreplace_editor.findreplace

    findreplace.set_editor(None, refresh=False)

    # Should not raise
    findreplace.highlight_matches()
    findreplace.update_matches()


def test_set_editor_after_previous_was_deleted(findreplace_editor, qtbot):
    """
    Test that setting an editor works when the previous one was deleted.

    This happens when the Editor closes a file because it was moved or
    removed outside Spyder and then loads another one.
    """
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace

    # Set an editor and delete it, as closing its file does
    old_editor = CodeEditor(parent=None)
    old_editor.setup_editor(
        color_scheme='spyder_themes.spyder/dark',
        font=QFont("Courier New", 10)
    )
    findreplace.set_editor(old_editor)
    n_connections = get_text_changed_receivers(editor)
    with qtbot.waitSignal(old_editor.destroyed):
        old_editor.deleteLater()

    # Should not raise
    findreplace.set_editor(editor)

    assert findreplace.editor is editor
    assert get_text_changed_receivers(editor) == n_connections + 1


@flaky(max_runs=5)
def test_search_in_webview(findreplace_webview, qtbot):
    webview = findreplace_webview.webview
    findreplace = findreplace_webview.findreplace

    # To get number of matches found in the page
    findreplace_webview.results = 0

    def set_find_results(result: QWebEngineFindTextResult):
        findreplace_webview.results = result.numberOfMatches()

    webview.page().findTextFinished.connect(set_find_results)

    # To get active search match
    findreplace_webview.active_match = None

    def set_active_match(result: QWebEngineFindTextResult):
        findreplace_webview.active_match = result.activeMatch()
        print(result.activeMatch())

    webview.page().findTextFinished.connect(set_active_match)

    # To get selected text
    findreplace_webview.selection = None

    def on_selection(text):
        findreplace_webview.selection = text or ""

    # Set simple content
    webview.setHtml(
        """
        <html lang="en">
        <body>
            <p>data</p>
            <p>Data</p>
            <p>data</p>
            <p>data</p>
        </body>
        </html>
        """
    )

    # Set text to search
    edit = findreplace.search_text.lineEdit()
    edit.setFocus()
    qtbot.keyClicks(edit, "Data", delay=80)
    qtbot.wait(100)  # Needed for the search to be performed

    # Check number of results
    qtbot.waitUntil(lambda: findreplace_webview.results == 4)
    assert findreplace.number_matches_text.isVisible()
    assert findreplace.number_matches_text.text() == "4 matches"

    # Find next/previous result
    qtbot.mouseClick(findreplace.next_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: findreplace_webview.active_match == 2)

    qtbot.mouseClick(findreplace.previous_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: findreplace_webview.active_match == 1)

    # Enable/disable case sensitive search
    qtbot.mouseClick(findreplace.case_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: findreplace_webview.results == 1)
    assert findreplace.number_matches_text.isVisible()
    assert findreplace.number_matches_text.text() == "1 matches"

    qtbot.mouseClick(findreplace.case_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: findreplace_webview.results == 4)

    # Clear search text with the lineedit button
    edit.clear_action.trigger()
    assert not edit.clear_action.isVisible()
    assert not findreplace.number_matches_text.isVisible()

    webview.page().runJavaScript(
        "window.getSelection().toString()",
        on_selection,
    )

    qtbot.waitUntil(lambda: findreplace_webview.selection == "")

    # Search for unexisting text
    edit.setFocus()
    qtbot.keyClicks(edit, 'datax', delay=80)
    qtbot.wait(100)  # Needed for the search to be performed
    assert findreplace.messages_action.isVisible()

    # Check there's no selected text
    findreplace_webview.selection = None

    webview.page().runJavaScript(
        "window.getSelection().toString()",
        on_selection,
    )

    qtbot.waitUntil(lambda: findreplace_webview.selection == "")

    # Trigger clear_action and assert messages_action is hidden
    edit.clear_action.trigger()
    qtbot.waitUntil(lambda: not findreplace.messages_action.isVisible())


def test_replace_in_selection_moves_the_cursor_once(
    findreplace_editor, qtbot
):
    """The new text is selected without a cursor move per character."""
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text("head\n" + "spam 😀\n" * 50 + "tail")
    findreplace.show_replace()
    findreplace.search_text.lineEdit().setText("spam")
    findreplace.replace_text.setCurrentText("eggs é")
    editor.select_lines(2, 51)
    moves = []
    editor.cursorPositionChanged.connect(lambda: moves.append(1))

    findreplace.replace_find_selection()
    new_text = "eggs é 😀\n" * 50
    assert editor.toPlainText() == f"head\n{new_text}tail"
    assert editor.get_selected_text(linesep="\n") == new_text
    assert len(moves) < 10


def test_replace_all_with_many_matches(findreplace_editor, qtbot):
    """The matches far from the view hold no cursor during a replacement."""
    editor = findreplace_editor.editor
    findreplace = findreplace_editor.findreplace
    editor.set_text("spam = 1\n" * 1000)
    findreplace.show_replace()
    findreplace.search_text.lineEdit().setText("spam")
    findreplace.replace_text.setCurrentText("spams")
    findreplace.find()
    editor.mark_occurrences()
    assert findreplace.number_matches_text.text() == "1 of 1000"
    assert len(editor.decorations._sorted_decorations()) < 200

    findreplace.replace_find_all()
    assert editor.toPlainText() == "spams = 1\n" * 1000
    assert len(editor.found_results) == 1000
    assert findreplace.number_matches_text.text() == "1000 matches"

    editor.undo()
    assert editor.toPlainText() == "spam = 1\n" * 1000
    assert len(editor.found_results) == 1000


if __name__ == "__main__":
    pytest.main([os.path.basename(__file__)])
