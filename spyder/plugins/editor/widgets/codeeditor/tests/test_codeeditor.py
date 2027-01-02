# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

# Standard library imports
import os.path as osp
import sys
from textwrap import dedent
from unittest.mock import MagicMock

# Third party imports
from lsprotocol import types as lsp
from qtpy import PYQT6, QT_VERSION
from qtpy.QtCore import QObject, Qt, QEvent, QPointF
from qtpy.QtGui import (
    QClipboard,
    QKeyEvent,
    QMouseEvent,
    QTextCursor,
    QTextDocument,
)
from qtpy.QtWidgets import QApplication, QMainWindow, QTextEdit
import pytest

# Local imports
from spyder.config.base import running_in_ci
from spyder.plugins.editor.widgets.codeeditor import CodeEditor
from spyder.plugins.preferences.tests.conftest import config_dialog  # noqa
from spyder.plugins.shortcuts.plugin import Shortcuts
from spyder.utils import sourcecode
from spyder.widgets.mixins import TIP_PARAMETER_HIGHLIGHT_COLOR


HERE = osp.dirname(osp.abspath(__file__))
ASSETS = osp.join(HERE, 'assets')


class MainWindow(QMainWindow):

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cli_options = MagicMock()

    def get_plugin(self, name, error=True):
        return MagicMock()


def test_editor_upper_to_lower(codeeditor):
    widget = codeeditor
    text = 'UPPERCASE'
    widget.set_text(text)
    cursor = widget.textCursor()
    cursor.movePosition(QTextCursor.NextCharacter,
                        QTextCursor.KeepAnchor)
    widget.setTextCursor(cursor)
    widget.transform_to_lowercase()
    new_text = widget.get_text('sof', 'eof')
    assert text != new_text


def test_editor_lower_to_upper(codeeditor):
    widget = codeeditor
    text = 'uppercase'
    widget.set_text(text)
    cursor = widget.textCursor()
    cursor.movePosition(QTextCursor.NextCharacter,
                        QTextCursor.KeepAnchor)
    widget.setTextCursor(cursor)
    widget.transform_to_uppercase()
    new_text = widget.get_text('sof', 'eof')
    assert text != new_text


def test_editor_undo_stack_exposed(codeeditor):
    editor = codeeditor
    stack = editor.undo_stack

    editor.set_text('')
    editor.insert_text('abc')
    editor._commit_pending_edit()

    assert stack.can_undo()
    assert editor.get_text('sof', 'eof') == 'abc'

    editor.undo()
    assert editor.get_text('sof', 'eof') == ''

    editor.redo()
    assert editor.get_text('sof', 'eof') == 'abc'

    editor.set_text('replacement text')
    assert stack.count() == 0


@pytest.mark.parametrize(
    "input_text, expected_text, keys, strip_all",
    [
        ("for i in range(2): ",
         "for i in range(2): \n    \n     \n    ",
         [Qt.Key_Enter, Qt.Key_Enter, ' ', Qt.Key_Enter],
         False),
        ('for i in range(2): ',
         'for i in range(2):\n\n    ',
         [Qt.Key_Enter, Qt.Key_Enter],
         True),
        ('myvar = 2 ',
         'myvar = 2\n',
         [Qt.Key_Enter],
         True),
        ('somecode = 1\nmyvar = 2 \nmyvar = 3',
         'somecode = 1\nmyvar = 2 \nmyvar = 3',
         [' ', Qt.Key_Up, Qt.Key_Up],
         True),
        ('somecode = 1\nmyvar = 2 ',
         'somecode = 1\nmyvar = 2 ',
         [Qt.Key_Left],
         True),
        ('"""This is a string with important spaces\n    ',
         '"""This is a string with important spaces\n    \n',
         [Qt.Key_Enter],
         True),
        ('"""string   ',
         '"""string   \n',
         [Qt.Key_Enter],
         True),
        ('somecode = 1\nmyvar = 2',
         'somecode = 1\nmyvar = 2',
         [' ', (Qt.LeftButton, 0)],
         True),
        ('somecode = 1\nmyvar = 2',
         'somecode = 1\nmyvar = 2 ',
         [' ', (Qt.LeftButton, 23)],
         True),
        ('a=1\na=2 \na=3',
         'a=1\na=2 \na=3',
         [(Qt.LeftButton, 6), Qt.Key_Up],
         True),
        ('def fun():\n    """fun',
         'def fun():\n    """fun\n\n    ',
         [Qt.Key_Enter, Qt.Key_Enter],
         True),
        ('def fun():\n    """fun',
         'def fun():\n    """fun\n    \n    ',
         [Qt.Key_Enter, Qt.Key_Enter],
         False),
        ("('🚫')",
         "('🚫')\n",
         [Qt.Key_Enter],
         True),
        ("def fun():",
         "def fun():\n\n    ",
         [Qt.Key_Enter, Qt.Key_Enter],
         True),
        ("def fun():",
         "def fun():\n\n\n",
         [Qt.Key_Enter, Qt.Key_Enter, Qt.Key_Enter],
         True),
        ("def fun():\n    i = 0\n# no indent",
         "def fun():\n    i = 0\n# no indent\n",
         [Qt.Key_Enter],
         True),
        ("if a:\n    def b():\n        i = 1",
         "if a:\n    def b():\n        i = 1\n\n    ",
         [Qt.Key_Enter, Qt.Key_Enter, Qt.Key_Backspace],
         True),
    ])
def test_editor_rstrip_keypress(codeeditor, qtbot, input_text, expected_text,
                                keys, strip_all):
    """
    Test that whitespace is removed when leaving a line.
    """
    widget = codeeditor
    widget.strip_trailing_spaces_on_modify = strip_all
    widget.set_text(input_text)
    cursor = widget.textCursor()
    cursor.movePosition(QTextCursor.End)
    widget.setTextCursor(cursor)
    for key in keys:
        if isinstance(key, tuple):
            # Mouse event
            button, position = key
            cursor = widget.textCursor()
            cursor.setPosition(position)
            xypos = QPointF(widget.cursorRect(cursor).center())
            widget.mousePressEvent(QMouseEvent(
                    QEvent.MouseButtonPress, xypos,
                    button, button,
                    Qt.NoModifier))
        else:
            qtbot.keyPress(widget, key)
    assert widget.toPlainText() == expected_text


@pytest.mark.parametrize(
    "input_text, expected_state", [
        ("'string ", [True, False]),
        ('"string ', [True, False]),
        ("'string \\", [True, True]),
        ('"string \\', [True, True]),
        ("'string \\ ", [True, False]),
        ('"string \\ ', [True, False]),
        ("'string ' ", [False, False]),
        ('"string " ', [False, False]),
        ("'string \"", [True, False]),
        ('"string \'', [True, False]),
        ("'string \" ", [True, False]),
        ('"string \' ', [True, False]),
        ("'''string ", [True, True]),
        ('"""string ', [True, True]),
        ("'''string \\", [True, True]),
        ('"""string \\', [True, True]),
        ("'''string \\ ", [True, True]),
        ('"""string \\ ', [True, True]),
        ("'''string ''' ", [False, False]),
        ('"""string """ ', [False, False]),
        ("'''string \"\"\"", [True, True]),
        ('"""string \'\'\'', [True, True]),
        ("'''string \"\"\" ", [True, True]),
        ('"""string \'\'\' ', [True, True]),
    ])
def test_in_string(codeeditor, input_text, expected_state):
    """
    Test that in_string works correctly.
    """
    widget = codeeditor
    widget.set_text(input_text + '\n  ')
    cursor = widget.textCursor()

    for blanks_enabled in [True, False]:
        widget.set_blanks_enabled(blanks_enabled)

        cursor.setPosition(len(input_text))
        assert cursor.position() == len(input_text)
        assert widget.in_string(cursor) == expected_state[0]

        cursor.setPosition(len(input_text) + 3)
        assert widget.in_string(cursor) == expected_state[1]


def test_comment(codeeditor):
    """
    Test that in_string works correctly.
    """
    widget = codeeditor
    widget.set_text("import numpy")
    cursor = widget.textCursor()
    cursor.setPosition(8)
    cursor.setPosition(11, QTextCursor.KeepAnchor)
    widget.setTextCursor(cursor)
    widget.toggle_comment()
    assert widget.toPlainText() == "# import numpy"
    widget.toggle_comment()
    assert widget.toPlainText() == "import numpy"


def test_undo_return(codeeditor, qtbot):
    """Test that we can undo a return."""
    editor = codeeditor
    text = "if True:\n    0"
    returned_text = "if True:\n    0\n    "
    editor.set_text(text)
    cursor = editor.textCursor()
    cursor.setPosition(14)
    editor.setTextCursor(cursor)
    qtbot.keyPress(editor, Qt.Key_Return)
    assert editor.toPlainText() == returned_text
    editor.undo()
    assert editor.toPlainText() == text


def test_brace_match(codeeditor):
    """Tests for the highlighting of matching parenthesis, braces and brackets.

    Specifically provides regression tests for issues
     * spyder-ide/spyder#2965
     * spyder-ide/spyder#9179
     * spyder-ide/spyder#14374

    If this test fails the best way to investigate is probably to open
    assets/braces.py in Spyder, step through the file and visually
    observe brace matching.

    Some caveats for brace matching can be found in pull request
    spyder-ide/spyder#14376

    The functions being tested are essentially:
     * TextEditBaseWidget.find_brace_match
     * CodeEditor.in_comment
     * CodeEditor.in_string
    """
    # Create editor with contents loaded from assets/brackets.py
    editor = codeeditor
    with open(osp.join(ASSETS, 'braces.py'), 'r') as file:
        editor.set_text(file.read())

    # Each element of *positions* is a two element list:
    #  [position, expected]
    # Here *position* is the position at which to place the cursor and
    # *expected* is what editor.bracepos should be at that location if
    # the brace matching works correctly. Specifically if at *position* ...
    # a) ... there is no brace, then *expected* should be None.
    # b) ... there is an unmatched brace, then *expected* should be a
    #        1-tuple containing position-1
    # c) ... there is a matched brace then *expected* should be a
    #        2-tuple with the first element being position-1 and the
    #        second element being the position of the mathing brace.
    # At the end of each row, a comment has been added that attempts to
    # illustrate in what part of 'braces.py' the cursor is placed in
    # that test case.
    positions = [
        [0, None],       # b
        [5,  (4, 55)],   # b = [
        [56, (55,  4)],  # ]
        [7,  (6, 12)],   # [x
        [13, (12,  6)],  # x*2]
        [29, (28, 54)],  # [1
        [55, (54, 28)],  # ]
        [32, (31, 35)],  # [2
        [36, (35, 31)],  # 3]
        [38, (37, 53)],  # [4
        [54, (53, 37)],  # ]
        [41, (40, 42)],  # [5
        [42, None],      # 5
        [43, (42, 40)],  # 5]
        [47, (46, 52)],  # [7
        [53, (52, 46)],  # 8]
        [63, (62, 143)],  # a = [
        [144, (143, 62)],  # ]
        [69, (68, )],    # """(
        [70, (69, 78)],  # (
        [71, (70, 77)],  # (
        [72, (71, 76)],  # (
        [73, (72, 75)],  # (
        [74, (73, 74)],  # (
        [75, (74, 73)],  # )
        [76, (75, 72)],  # )
        [77, (76, 71)],  # )
        [78, (77, 70)],  # )
        [79, (78, 69)],  # )
        [82, (81, 88)],  # [
        [83, (82, 87)],  # [
        [84, (83, 86)],  # [
        [85, (84, 85)],  # [
        [86, (85, 84)],  # ]
        [87, (86, 83)],  # ]
        [88, (87, 82)],  # ]
        [89, (88, 81)],  # ]
        [90, (89, )],    # ]"""
        [99, (98, )],    # 'x)'
        [105, (104, )],  # 'b('
        [111, (110, )],  # # )
        [112, (111, 128)],  # {[
        [129, (128, 111)],  # ]}
        [113, (112, 127)],  # [(
        [128, (127, 112)],  # )]
        [114, (113, 126)],  # (
        [127, (126, 113)],  # )
    ]
    cursor = editor.textCursor()
    for position, expected in positions:
        cursor.setPosition(position)
        editor.setTextCursor(cursor)
        assert editor.bracepos == expected


def test_editor_backspace_char(codeeditor, qtbot):
    """Regression test for issue spyder-ide/spyder#12663."""
    editor = codeeditor
    text = "0123456789\nabcdefghij\n9876543210\njihgfedcba\n"
    editor.set_text(text)
    expected_column = 7
    cursor = editor.textCursor()
    cursor.setPosition(expected_column)
    editor.setTextCursor(cursor)
    for line in range(3):
        qtbot.keyPress(editor, Qt.Key_Backspace)
        expected_column -= 1
        assert editor.textCursor().columnNumber() == expected_column
        qtbot.keyPress(editor, Qt.Key_Down)
        assert editor.textCursor().columnNumber() == expected_column

    for line in range(3):
        qtbot.keyPress(editor, Qt.Key_Backspace)
        expected_column -= 1
        assert editor.textCursor().columnNumber() == expected_column
        qtbot.keyPress(editor, Qt.Key_Up)
        assert editor.textCursor().columnNumber() == expected_column


def test_editor_backspace_selection(codeeditor, qtbot):
    """Regression test for issue spyder-ide/spyder#12663."""
    editor = codeeditor
    text = "0123456789\nabcdefghij\n9876543210\njihgfedcba\n"
    editor.set_text(text)
    expected_column = 5
    cursor = editor.textCursor()
    cursor.setPosition(expected_column)
    editor.setTextCursor(cursor)

    # This first subtest does not trigger the original bug
    for press in range(3):
        qtbot.keyPress(editor, Qt.Key_Left, Qt.ShiftModifier)
    expected_column -= 3
    qtbot.keyPress(editor, Qt.Key_Backspace)
    assert editor.textCursor().columnNumber() == expected_column
    qtbot.keyPress(editor, Qt.Key_Down)
    assert editor.textCursor().columnNumber() == expected_column

    # However, this second subtest does trigger the original bug
    for press in range(3):
        qtbot.keyPress(editor, Qt.Key_Right, Qt.ShiftModifier)
    qtbot.keyPress(editor, Qt.Key_Backspace)
    assert editor.textCursor().columnNumber() == expected_column
    qtbot.keyPress(editor, Qt.Key_Down)
    assert editor.textCursor().columnNumber() == expected_column


def test_editor_delete_char(codeeditor, qtbot):
    """Regression test for issue spyder-ide/spyder#12663."""
    editor = codeeditor
    text = "0123456789\nabcdefghij\n9876543210\njihgfedcba\n"
    editor.set_text(text)
    expected_column = 2
    cursor = editor.textCursor()
    cursor.setPosition(expected_column)
    editor.setTextCursor(cursor)
    for line in range(3):
        qtbot.keyPress(editor, Qt.Key_Delete)
        assert editor.textCursor().columnNumber() == expected_column
        qtbot.keyPress(editor, Qt.Key_Down)
        assert editor.textCursor().columnNumber() == expected_column

    for line in range(3):
        qtbot.keyPress(editor, Qt.Key_Delete)
        assert editor.textCursor().columnNumber() == expected_column
        qtbot.keyPress(editor, Qt.Key_Up)
        assert editor.textCursor().columnNumber() == expected_column


# Fails in CI Linux tests, but not necessarily on all Linux installations
@pytest.mark.skipif(sys.platform.startswith('linux'), reason='Fail on Linux')
def test_editor_delete_selection(codeeditor, qtbot):
    """Regression test for issue spyder-ide/spyder#12663."""
    editor = codeeditor
    text = "0123456789\nabcdefghij\n9876543210\njihgfedcba\n"
    editor.set_text(text)
    expected_column = 5
    cursor = editor.textCursor()
    cursor.setPosition(expected_column)
    editor.setTextCursor(cursor)

    # This first subtest does not trigger the original bug
    for press in range(3):
        qtbot.keyPress(editor, Qt.Key_Left, Qt.ShiftModifier)
    expected_column -= 3
    qtbot.keyPress(editor, Qt.Key_Delete)
    assert editor.textCursor().columnNumber() == expected_column
    qtbot.keyPress(editor, Qt.Key_Down)
    assert editor.textCursor().columnNumber() == expected_column

    # However, this second subtest does trigger the original bug
    for press in range(3):
        qtbot.keyPress(editor, Qt.Key_Right, Qt.ShiftModifier)
    qtbot.keyPress(editor, Qt.Key_Delete)
    assert editor.textCursor().columnNumber() == expected_column
    qtbot.keyPress(editor, Qt.Key_Up)
    assert editor.textCursor().columnNumber() == expected_column


@pytest.mark.skipif(QT_VERSION.startswith('5.15'),
                    reason='Fixed on Qt 5.15')
@pytest.mark.skipif(QT_VERSION.startswith('6'), reason="Fails with Qt 6")
def test_qtbug35861(qtbot):
    """This test will detect if upstream QTBUG-35861 is fixed.
    If that happens, then the workarounds for spyder-ide/spyder#12663
    can be removed. Such a fix would probably only happen in the most
    recent Qt version however...
    See also https://bugreports.qt.io/browse/QTBUG-35861
    """
    widget = QTextEdit(None)
    qtbot.addWidget(widget)
    widget.show()

    cursor = widget.textCursor()
    cursor.setPosition(0)
    # Build the text from a single character since a non-fixed width
    # font is used by default.
    cursor.insertText("0000000000\n"*5)

    expected_column = 5
    cursor.setPosition(expected_column)
    widget.setTextCursor(cursor)

    assert widget.textCursor().columnNumber() == expected_column
    for line in range(4):
        qtbot.keyClick(widget, Qt.Key_Backspace)
        assert widget.textCursor().columnNumber() == (expected_column - 1)
        qtbot.keyClick(widget, Qt.Key_Down)
        assert widget.textCursor().columnNumber() == expected_column

    for line in range(4):
        qtbot.keyClick(widget, Qt.Key_Backspace)
        assert widget.textCursor().columnNumber() == (expected_column - 1)
        qtbot.keyClick(widget, Qt.Key_Up)
        assert widget.textCursor().columnNumber() == expected_column


@pytest.mark.parametrize(
    "text",
    [
        "def foo(x):\n    return x\n",      # LF
        "def foo(x):\r\n    return x\r\n",  # CRLF
        "def foo(x):\r    return x\r"       # CR
    ]
)
def test_get_text_with_eol(codeeditor, text):
    """
    Test that get_text_with_eol returns the right text with the most
    common line endings.
    """
    editor = codeeditor
    editor.set_text(text)
    assert editor.get_text_with_eol() == text


def test_format_signature(codeeditor):
    """Test signature format method."""
    signature = """
    concatenate((a1, a2, a...), [b1, b2, b...], axis={}, index=[],
                *args, **kargs)"""
    editor = codeeditor
    color = TIP_PARAMETER_HIGHLIGHT_COLOR

    format_signature = editor._format_signature(signature, parameter="(a1")

    assert f"color:{color}'><b>a1</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="a2")
    assert f"color:{color}'><b>a2</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="a...")
    print(format_signature)
    assert f"color:{color}'><b>a...</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="[b1")
    assert f"color:{color}'><b>b1</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="b2")
    assert f"color:{color}'><b>b2</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="b...")
    assert f"color:{color}'><b>b...</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="axis")
    assert f"color:{color}'><b>axis</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="index")
    assert f"color:{color}'><b>index</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="*args")
    assert f"color:{color}'><b>*args</b></span>" in format_signature

    format_signature = editor._format_signature(signature, parameter="**kargs")
    assert f"color:{color}'><b>**kargs</b></span>" in format_signature


def test_delete(codeeditor):
    """Test CodeEditor.delete()."""
    editor = codeeditor
    text = ('def f1(a, b):\n')
    editor.set_text(text)

    # Move to start and delete next character without selection.
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.Start)
    editor.setTextCursor(cursor)
    editor.delete()
    assert editor.get_text_line(0) == 'ef f1(a, b):'

    # Delete selection.
    cursor = editor.textCursor()
    cursor.select(QTextCursor.WordUnderCursor)
    editor.setTextCursor(cursor)
    editor.delete()
    assert editor.get_text_line(0) == ' f1(a, b):'

    # Move to end of document - nothing to delete after cursor.
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    editor.delete()
    assert editor.get_text_line(0) == ' f1(a, b):'


def test_copy_entire_line(codeeditor):
    """Test copying an entire line, if nothing is selected."""
    editor = codeeditor
    text = "import this\nmsg='Hello World!'\nprint(msg)"
    editor.set_text(text)

    # copy first line
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.Start)
    editor.setTextCursor(cursor)
    editor.copy()

    cb = QApplication.clipboard()
    assert cb.text() == "import this\n"

    # copy second line
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.NextBlock)
    editor.setTextCursor(cursor)
    editor.copy()
    cb = QApplication.clipboard()
    assert cb.text() == "msg='Hello World!'\n"

    # copy third line
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.NextBlock)
    editor.setTextCursor(cursor)
    editor.copy()
    cb = QApplication.clipboard()
    # since it is the last line, the newline should be
    # at the start with the current implementation
    assert cb.text() == "\nprint(msg)"


def test_copy_html_has_all_text(codeeditor):
    """The rich text of a copy has every character of the selection, and
    lines that the highlighter has not colored yet are colored in it."""
    editor = codeeditor
    code = "def f(value):\n    result = value + 1\n    return result"
    editor.set_text("x = 0\n" * 400 + code)

    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(400).position())
    cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
    editor.setTextCursor(cursor)
    editor.copy()

    html = QApplication.clipboard().mimeData().html()
    pasted = QTextDocument()
    pasted.setHtml(html)
    assert pasted.toPlainText() == code
    keyword_color = editor.highlighter.formats["keyword"].foreground()
    assert f"color:{keyword_color.color().name()}" in html


def test_cut_entire_line(codeeditor):
    """Test cutting an entire line, if nothing is selected."""
    editor = codeeditor
    text = "import this\nmsg='Hello World!'\nprint(msg)"
    editor.set_text(text)

    # cut first line
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.Start)
    editor.setTextCursor(cursor)
    editor.cut()

    cb = QApplication.clipboard()
    assert cb.text() == "import this\n"

    # cut third line (tests last line case)
    cb = QApplication.clipboard()
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.NextBlock)
    editor.setTextCursor(cursor)
    editor.cut()
    assert cb.text() == "\nprint(msg)"

    # cut third line
    editor.cut()
    cb = QApplication.clipboard()
    # since it is the last line in the document,
    # there is no newline to cut, thus this has no newline anymore
    assert cb.text() == "msg='Hello World!'"


def test_paste_files(codeeditor, copy_files_clipboard):
    """Test pasting files/folders into the editor."""
    editor = codeeditor
    file_paths = copy_files_clipboard
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.Start)
    editor.setTextCursor(cursor)
    editor.paste()
    editor.selectAll()
    text = editor.toPlainText()
    path_list_in_editor = [path.strip(',"') for path in text.splitlines()]
    assert len(file_paths) == len(path_list_in_editor)
    for path, expected_path in zip(path_list_in_editor, file_paths):
        assert osp.normpath(path) == osp.normpath(expected_path)


@pytest.mark.parametrize('line_ending_char', ['\n', '\r\n', '\r'])
@pytest.mark.parametrize('text', ['def fun(a, b):\n\treturn a + b',
                                  'https://www.spyder-ide.org'])
def test_paste_text(codeeditor, text, line_ending_char):
    """Test pasting text into the editor."""
    editor = codeeditor
    text = text.replace(osp.os.linesep, line_ending_char)
    cb = QApplication.clipboard()
    cb.setText(text, mode=QClipboard.Clipboard)
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.Start)
    editor.setTextCursor(cursor)
    editor.paste()
    for line_no, txt in enumerate(text.splitlines()):
        assert editor.get_text_line(line_no) == txt


def test_cell_highlight(codeeditor, qtbot):
    """Test cells are properly highlighted."""
    editor = codeeditor
    text = ('\n\n\n#%%\n\n\n')
    editor.set_text(text)

    # Set cursor to start of file
    cursor = editor.textCursor()
    cursor.setPosition(0)
    editor.setTextCursor(cursor)
    assert editor.current_cell[0].selectionStart() == 0
    assert editor.current_cell[0].selectionEnd() == 3

    # Set cursor to start second cell
    cursor = editor.textCursor()
    cursor.setPosition(6)
    editor.setTextCursor(cursor)
    assert editor.current_cell[0].selectionStart() == 3
    assert editor.current_cell[0].selectionEnd() == 9

    # Delete cell
    qtbot.keyPress(editor, Qt.Key_Backspace)
    assert editor.current_cell[0].selectionStart() == 0
    assert editor.current_cell[0].selectionEnd() == 8

    # Create cell
    qtbot.keyPress(editor, "%")
    assert editor.current_cell[0].selectionStart() == 3
    assert editor.current_cell[0].selectionEnd() == 9

    # Test delete
    cursor = editor.textCursor()
    cursor.setPosition(5)
    editor.setTextCursor(cursor)
    qtbot.keyPress(editor, Qt.Key_Delete)
    assert editor.current_cell[0].selectionStart() == 0
    assert editor.current_cell[0].selectionEnd() == 8

    # Test undo
    editor.undo()
    assert editor.current_cell[0].selectionStart() == 3
    assert editor.current_cell[0].selectionEnd() == 9
    editor.redo()
    assert editor.current_cell[0].selectionStart() == 0
    assert editor.current_cell[0].selectionEnd() == 8


@pytest.mark.parametrize(
    'config_dialog',
    # [[MainWindowMock, [ConfigPlugins], [Plugins]]]
    [[MainWindow, [], [Shortcuts]]],
    indirect=True
)
@pytest.mark.skipif(
    sys.platform.startswith("linux") and running_in_ci(),
    reason="Fails on Linux and CI"
)
def test_shortcut_for_widget_is_updated(
    config_dialog, codeeditor, qtbot  # noqa
):
    """Test shortcuts for codeeditor are updated on the fly."""
    editor = codeeditor
    text = ('aa\nbb\ncc\ndd\n')
    editor.set_text(text)

    # We need to wait for a bit so shortcuts are registered correctly
    qtbot.wait(300)

    # Check shortcuts were registered
    assert editor._shortcuts != {}

    # Check "move line down" shortcut is working as expected
    qtbot.keyClick(editor, Qt.Key_Down, modifier=Qt.AltModifier)
    assert editor.toPlainText() == "bb\naa\ncc\ndd\n"

    # Change "move line down" to a different shortcut
    editor.set_conf("editor/move line down", "Ctrl+B", section="shortcuts")
    qtbot.wait(300)

    # Check new shortcut works
    qtbot.keyClick(editor, Qt.Key_B, modifier=Qt.ControlModifier)
    assert editor.toPlainText() == "bb\ncc\naa\ndd\n"

    # Check previous shortcut doesn't work
    qtbot.keyClick(editor, Qt.Key_Down, modifier=Qt.AltModifier)
    assert editor.toPlainText() == "bb\ncc\naa\ndd\n"

    # Reset all shortcuts to defaults (as users would do it)
    configpage = config_dialog.get_page()
    configpage.reset_to_default(force=True)
    qtbot.wait(300)

    # Make sure we are at the right line before the next check
    block_to_be = editor.document().findBlockByLineNumber(2)
    cursor = editor.textCursor()
    cursor.setPosition(block_to_be.position())
    editor.setTextCursor(cursor)

    # Check default shortcut works
    qtbot.keyClick(editor, Qt.Key_Down, modifier=Qt.AltModifier)
    assert editor.toPlainText() == "bb\ncc\ndd\naa\n"

    # Check new shortcut doesn't work
    qtbot.keyClick(editor, Qt.Key_B, modifier=Qt.ControlModifier)
    assert editor.toPlainText() == "bb\ncc\ndd\naa\n"


@pytest.mark.parametrize('os_name', ['nt', 'mac', 'posix'])
def test_inline_completions_highlighting(codeeditor, os_name):
    """
    Test that the syntax highlighting of inline completions works as expected.
    """
    editor = codeeditor
    hl = editor.highlighter

    # Patch this method to avoid rejecting completions while moving the cursor
    editor.reject_inline_completions = lambda: None

    # Colors to check
    regular_normal_color = hl.formats["normal"].foreground().color()
    inline_normal_color = hl.inline_formats["normal"].foreground().color()

    regular_kw_color = hl.formats["keyword"].foreground().color()
    inline_kw_color = hl.inline_formats["keyword"].foreground().color()

    regular_def_color = hl.formats["definition"].foreground().color()
    inline_def_color = hl.inline_formats["definition"].foreground().color()

    inline_symbol_color = hl.inline_formats["symbol"].foreground().color()

    regular_namespace_color = hl.formats["namespace"].foreground().color()
    regular_parameter_color = hl.formats["parameter"].foreground().color()
    inline_parameter_color = (
        hl.inline_formats["parameter"].foreground().color()
    )

    # Auxiliary function
    def get_fmt_for_position_in_block(
        position: int, inline: bool = False
    ):
        # Text without a format has the normal color.
        color = regular_normal_color.name()
        alpha = regular_normal_color.alphaF()

        fmt_ranges = editor.textCursor().block().layout().formats()
        for fr in fmt_ranges:
            if fr.start <= position < fr.start + fr.length:
                color = fr.format.foreground().color().name()
                alpha = fr.format.foreground().color().alphaF()

        if inline:
            assert alpha < 1

        return [color, alpha]

    # Introduce some initial text
    editor.set_text(
        dedent(
            """
            import math



            def foobar(y):
                return y + 1
            """
        )
    )
    editor.set_eol_chars(
        eol_chars=sourcecode.get_eol_chars_from_os_name(os_name)
    )

    # Move position to the empty line
    initial_position = 14
    editor.set_cursor_position(initial_position)

    # Introduce completion
    code1 = dedent(
        """
        def cos(x):
            return math.cos(x)
        """
    )
    editor.do_inline_completions(code1)

    # The position after the completion is introduced must be the same as the
    # initial one
    assert editor.textCursor().position() == initial_position

    # Move position to the beginning and check formats
    editor.set_cursor_position(1)
    hl.highlight_now(0, editor.blockCount())

    assert get_fmt_for_position_in_block(0) == [
        regular_kw_color.name(),
        regular_kw_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(6) == [
        regular_normal_color.name(),
        regular_normal_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(8) == [
        regular_namespace_color.name(),
        regular_namespace_color.alphaF(),
    ]

    # Move position to start of inline completion and check formats
    editor.set_cursor_position(initial_position)

    assert get_fmt_for_position_in_block(0, inline=True) == [
        inline_kw_color.name(),
        inline_kw_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(4, inline=True) == [
        inline_def_color.name(),
        inline_def_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(8, inline=True) == [
        inline_parameter_color.name(),
        inline_parameter_color.alphaF(),
    ]

    # Move position to second line of inline completion and check formats
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.NextBlock, QTextCursor.MoveAnchor)
    editor.setTextCursor(cursor)

    assert get_fmt_for_position_in_block(4, inline=True) == [
        inline_kw_color.name(),
        inline_kw_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(11, inline=True) == [
        inline_normal_color.name(),
        inline_normal_color.alphaF(),
    ]

    # Move position to last block and check formats
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.NextBlock, QTextCursor.MoveAnchor, 2)
    editor.setTextCursor(cursor)

    assert get_fmt_for_position_in_block(0) == [
        regular_kw_color.name(),
        regular_kw_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(4) == [
        regular_def_color.name(),
        regular_def_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(11) == [
        regular_parameter_color.name(),
        regular_parameter_color.alphaF(),
    ]

    # Set partial code to be completed by an inline completion
    editor.set_text(
        dedent(
            """
            import math

            def 

            def foobar(y):
                return y + 1
            """
        )
    )
    editor.set_eol_chars(
        eol_chars=sourcecode.get_eol_chars_from_os_name(os_name)
    )

    # Introduce completion
    editor.set_cursor_position(18)
    code2 = ("bar(x, y):\n    return x + y")
    editor.do_inline_completions(code2)

    # Check formats
    assert get_fmt_for_position_in_block(0) == [
        regular_kw_color.name(),
        regular_kw_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(4, inline=True) == [
        inline_def_color.name(),
        inline_def_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(9, inline=True) == [
        inline_symbol_color.name(),
        inline_symbol_color.alphaF(),
    ]

    # Move position to next block and check formats
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.NextBlock, QTextCursor.MoveAnchor)
    editor.setTextCursor(cursor)

    assert get_fmt_for_position_in_block(4, inline=True) == [
        inline_kw_color.name(),
        inline_kw_color.alphaF(),
    ]
    assert get_fmt_for_position_in_block(11, inline=True) == [
        inline_normal_color.name(),
        inline_normal_color.alphaF(),
    ]


@pytest.mark.parametrize(
    "completion",
    [
        "math.cos(0)",
        "def cos(x):\n    return math.cos(x)",
        "sin(math.pi)",
        "MyClass:\n    x = 1",
    ],
)
def test_reject_inline_completions(codeeditor, qtbot, completion):
    """Test that rejecting inline completions works as expected."""
    editor = codeeditor

    extra_code = ""
    if completion == "sin(math.pi)":
        extra_code = "math."
    elif completion == "MyClass:\n    x = 1":
        extra_code = "class "

    # Auxiliary functions
    def insert_completion(position: int):
        editor.set_cursor_position(position)
        if extra_code:
            qtbot.keyClicks(editor, extra_code)
        editor.do_inline_completions(completion)

    def remove_extra_code():
        if extra_code:
            assert extra_code in editor.get_text_with_eol()
            editor.undo()

    # Introduce some initial text
    editor.set_text(
        dedent(
            """
            import math



            def foobar(y):
                return y + 1



            """
        )
    )

    for pos in [14, 50]:
        # PageUp
        insert_completion(pos)
        qtbot.keyClick(editor, Qt.Key_PageUp)
        assert completion not in editor.get_text_with_eol()
        assert editor.textCursor().position() == 0

        remove_extra_code()

        # PageDown
        insert_completion(pos)
        qtbot.keyClick(editor, Qt.Key_PageDown)
        assert completion not in editor.get_text_with_eol()
        assert editor.textCursor().position() == 51 + len(extra_code)
        remove_extra_code()

        # Right key
        insert_completion(pos)
        qtbot.keyClick(editor, Qt.Key_Right)
        assert completion not in editor.get_text_with_eol()
        assert editor.textCursor().position() == pos + len(extra_code)
        remove_extra_code()

        # End key
        insert_completion(pos)
        qtbot.keyClick(editor, Qt.Key_End)
        assert completion not in editor.get_text_with_eol()
        assert editor.textCursor().position() == pos + len(extra_code)
        remove_extra_code()

        # Write text
        insert_completion(pos)
        qtbot.keyClicks(editor, "a")
        assert completion not in editor.get_text_with_eol()
        assert editor.textCursor().position() == pos + len(extra_code) + 1
        editor.undo()
        remove_extra_code()

        # Undo action. This should remove the completion text plus the extra
        # code written before
        if extra_code:
            insert_completion(pos)
            editor.undo()
            assert extra_code not in editor.get_text_with_eol()
            assert completion not in editor.get_text_with_eol()
            assert (extra_code + completion) not in editor.get_text_with_eol()


def test_accept_inline_completions(codeeditor, qtbot):
    """Test that accepting inline completions works as expected."""
    editor = codeeditor

    editor.set_text(
        dedent(
            """
            import math



            def foobar(y):
                return y + 1
            """
        )
    )

    # Introduce start of line completion
    code = dedent(
        """
        def cos(x):
            return math.cos(x)
        """
    )

    completion_position = 14
    editor.set_cursor_position(completion_position)
    editor.do_inline_completions(code)

    # Accept completion
    qtbot.keyClick(editor, Qt.Key_Tab)

    # Check new blocks don't have completion metadata
    for i in [3, 4]:
        data = editor.document().findBlockByNumber(i).userData()
        assert data.inline_completion_start is None

    # Revert completion
    editor.undo()
    assert "cos" not in editor.get_text_with_eol()

    # Introduce middle of line completion
    qtbot.keyClicks(editor, "class ")
    editor.do_inline_completions("Test:\n   x = 1")

    # Accept completion
    qtbot.keyClick(editor, Qt.Key_Tab)

    # Check blocks don't have completion metadata
    for i in [3, 4]:
        data = editor.document().findBlockByNumber(i).userData()
        assert data.inline_completion_start is None

    # Revert completion
    editor.undo()
    assert "Test" not in editor.get_text_with_eol()
    assert "x = 1" not in editor.get_text_with_eol()
    assert "class" in editor.get_text_with_eol()


@pytest.mark.parametrize(
    "text, expected",
    [
        ("if x:|", "if x:\n    "),
        ("if x:\n    pass|", "if x:\n    pass\n"),
        # The text that moves to the new line is a string or a comment.
        ("x = f(|'abc')", "x = f(\n      'abc')"),
        ("x = f(a,|# c\n)", "x = f(a,\n      # c\n)"),
        ("x = f(\n|# abc", "x = f(\n\n      # abc"),
        # The line break is inside a string.
        ("x = '''\nf(|abc\n'''", "x = '''\nf(\n  abc\n'''"),
        (
            "if x:\n    y = '''\n    pass|abc\n    '''",
            "if x:\n    y = '''\n    pass\nabc\n    '''",
        ),
    ],
)
@pytest.mark.parametrize("strip", [False, True])
def test_return_indents_without_a_syntax_lookup(
    codeeditor, qtbot, text, expected, strip
):
    editor = codeeditor
    editor.set_strip_mode(strip)
    editor.set_text(text.replace("|", ""))
    cursor = editor.textCursor()
    cursor.setPosition(text.index("|"))
    editor.setTextCursor(cursor)
    highlighter = editor.highlighter
    assert highlighter.get_snapshot() is not None

    # A lookup inside the edit block of Return reads the whole text to
    # find what changed.
    lookups = []
    snapshot = highlighter.get_snapshot

    def record():
        lookups.append(highlighter._in_edit_block())
        return snapshot()

    highlighter.get_snapshot = record
    editor.keyPressEvent(
        QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r")
    )

    assert editor.toPlainText() == expected
    assert not any(lookups)

    editor.undo()
    assert editor.toPlainText() == text.replace("|", "")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("x = 1   |", "x = 1\n"),
        ("if x:\n    y = 1  |z", "if x:\n    y = 1\n    z"),
        ("x = f(a, |'b')", "x = f(a,\n      'b')"),
        # The spaces that end a line in a string are kept.
        ("x = '''a   |\n'''", "x = '''a   \n\n'''"),
        ("x = '''a   |b'''", "x = '''a   \nb'''"),
        # The spaces after a string are removed.
        ("x = 'a'   |", "x = 'a'\n"),
        ("x = 1  # c   |", "x = 1  # c\n"),
    ],
)
def test_return_strips_spaces_without_a_lookup_in_its_edit_block(
    codeeditor, qtbot, text, expected
):
    editor = codeeditor
    editor.set_strip_mode(True)
    editor.set_text(text.replace("|", ""))
    cursor = editor.textCursor()
    cursor.setPosition(text.index("|"))
    editor.setTextCursor(cursor)
    highlighter = editor.highlighter
    assert highlighter.get_snapshot() is not None

    # A lookup inside the edit block of Return reads the whole text to
    # find what changed.
    lookups = []
    snapshot = highlighter.get_snapshot

    def record():
        lookups.append(highlighter._in_edit_block())
        return snapshot()

    highlighter.get_snapshot = record
    editor.keyPressEvent(
        QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r")
    )

    assert editor.toPlainText() == expected
    assert not any(lookups)

    editor.undo()
    assert editor.toPlainText() == text.replace("|", "")


class _Paints(QObject):
    """Records the height of every rectangle a widget is asked to paint."""

    def __init__(self, widget):
        super().__init__(widget)
        self.heights = []
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Paint:
            self.heights.append(event.rect().height())

        return False


def test_typing_a_letter_paints_one_line(codeeditor, qtbot):
    editor = codeeditor
    editor.set_text("".join(f"x{line} = foo\n" for line in range(40)))
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(5).position())
    cursor.movePosition(QTextCursor.EndOfBlock)
    editor.setTextCursor(cursor)
    qtbot.waitUntil(
        lambda: bool(editor.document().findBlockByNumber(5).layout().formats())
    )
    qtbot.wait(100)

    viewport = editor.viewport()
    paints = _Paints(viewport)
    for letter in "bar":
        qtbot.keyClicks(editor, letter)
        QApplication.processEvents()

    line_height = editor.fontMetrics().lineSpacing()
    assert len(paints.heights) == 3
    assert max(paints.heights) <= 2 * line_height < viewport.height()


def test_input_method_query_does_not_update_the_panels(codeeditor):
    editor = codeeditor
    editor.set_text("x = 1\n")
    requests = []
    editor.updateRequest.connect(lambda rect, dy: requests.append(rect))

    rect = editor.inputMethodQuery(Qt.ImCursorRectangle)
    if PYQT6:
        # The editor turns off the automatic conversion of the answer.
        rect = rect.value()

    assert rect.width() == 1
    assert editor.cursorWidth() == 0
    assert requests == []
    assert not editor.signalsBlocked()


def test_brace_match_of_code_does_not_look_up_every_brace(codeeditor, qtbot):
    editor = codeeditor
    lines = [f"x{line} = foo(line, [1, 2])" for line in range(300)]
    lines[100] = "y = (1, [2, 3]"
    editor.set_text("\n".join(lines) + "\n")
    block = editor.document().findBlockByNumber(100)
    qtbot.waitUntil(lambda: editor.highlighter.get_snapshot() is not None)
    lookups = []
    in_string = editor.in_string

    def record(cursor=None, position=None):
        lookups.append(position)
        return in_string(cursor, position)

    editor.in_string = record

    # The parenthesis has no partner and the bracket has one.
    position = block.position() + 4
    assert editor.find_brace_match(position, "(", forward=True) is None
    assert editor.find_brace_match(position + 4, "[", forward=True) == (
        position + 9
    )
    assert editor.find_brace_match(position + 9, "]", forward=False) == (
        position + 4
    )
    assert lookups == []

    # Braces in a string are matched in the text of the string.
    cursor = editor.textCursor()
    cursor.setPosition(block.position())
    cursor.insertText("s = '(a)'  # ")
    position = block.position() + 5
    assert editor.find_brace_match(position, "(", forward=True) == position + 2
    assert lookups


def test_cells_are_listed_only_after_a_header_changes(codeeditor, qtbot):
    editor = codeeditor
    editor.set_language("Python")
    editor.set_text("x\n# %% a\ny\n# %% b\nz")
    document = editor.document()
    lists = []
    get_cell_list = editor.get_cell_list

    def record():
        lists.append(1)
        return get_cell_list()

    editor.get_cell_list = record

    def edit(line, column, text, removed=0):
        cursor = QTextCursor(document.findBlockByNumber(line))
        cursor.movePosition(QTextCursor.Right, n=column)
        cursor.setPosition(
            cursor.position() + removed, QTextCursor.KeepAnchor
        )
        editor.setTextCursor(cursor)
        lists.clear()
        cursor.insertText(text)
        listed = bool(lists)

        # It is the cell found without the one of the text before.
        kept, full = editor.select_current_cell()
        editor.current_cell = None
        found, found_full = editor.select_current_cell()
        assert (kept.selectionStart(), kept.selectionEnd(), full) == (
            found.selectionStart(), found.selectionEnd(), found_full
        )
        return listed

    assert not edit(2, 1, "a")
    assert not edit(2, 1, "\n")
    assert not edit(0, 1, "a")
    # Last cell, at the end of the text.
    assert not edit(5, 1, "a")
    # Name of a header, spaces before one and a new one.
    edit(1, 6, "a")
    edit(1, 0, "  ")
    assert edit(2, 0, "# %% c\n")
    # Start of the first cell, which has no header.
    assert edit(0, 0, "a")
    edit(0, 0, "\n")
    edit(0, 0, "# %%\n")
    # Header that is not one anymore.
    edit(0, 2, "", removed=2)


def test_cell_marker_in_a_string_is_not_a_cell(codeeditor, qtbot):
    from spyder.plugins.outlineexplorer.api import is_cell_header

    editor = codeeditor
    editor.set_language("Python")
    editor.set_text('# %% first\ns = """\n# %% in a string\n"""\n')
    document = editor.document()

    qtbot.waitUntil(
        lambda: not is_cell_header(document.findBlockByNumber(2))
    )
    assert is_cell_header(document.findBlockByNumber(0))
    assert [line for line, _ in editor.get_cell_list()] == [0]

    # Removing the opening quotes makes the marker a comment.
    cursor = QTextCursor(document.findBlockByNumber(1))
    cursor.movePosition(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
    cursor.insertText("s = 1")
    qtbot.waitUntil(lambda: is_cell_header(document.findBlockByNumber(2)))


def test_cells_end_with_a_language_without_cells(codeeditor):
    from spyder.plugins.outlineexplorer.api import is_cell_header

    editor = codeeditor
    editor.set_language("Python")
    editor.set_text("# %% heading\ntext\n")
    assert is_cell_header(editor.document().findBlockByNumber(0))

    editor.set_language("Markdown")

    assert not editor.supported_cell_language
    assert not is_cell_header(editor.document().findBlockByNumber(0))
    assert editor.get_cell_list() == []


def test_cells_are_checked_once_after_a_run_of_edits(
    codeeditor, qtbot, monkeypatch
):
    editor = codeeditor
    editor.set_language("Python")
    editor.set_text("# %% first\nx = 1\n")
    checks = []
    check_cells = editor._check_cells

    def check():
        checks.append(editor.toPlainText())
        check_cells()

    monkeypatch.setattr(editor, "_check_cells", check)
    qtbot.wait(2 * editor.CELL_CHECK_TIMEOUT)
    checks.clear()

    for character in "abc":
        qtbot.keyClick(editor, character)
        qtbot.wait(10)
    qtbot.waitUntil(lambda: bool(checks))
    qtbot.wait(2 * editor.CELL_CHECK_TIMEOUT)

    assert checks == ["abc# %% first\nx = 1\n"]


def test_clone_selects_the_cell_at_its_cursor(codeeditor, qtbot):
    """A new split view runs the cell under its cursor, not the file."""
    editor = codeeditor
    editor.set_text("# %% load\na = 1\n# %% plot\nb = 2\n# %% save\nc = 3\n")
    qtbot.wait(2 * editor.CELL_CHECK_TIMEOUT)

    clone = CodeEditor(None)
    clone.setup_editor(language="Python")
    clone.set_as_clone(editor)
    qtbot.addWidget(clone)
    cursor = clone.textCursor()
    cursor.setPosition(clone.document().findBlockByNumber(3).position())

    text, *__ = clone.get_cell_as_executable_code(cursor)

    assert text.strip() == "b = 2"


def test_clone_updates_its_flags_for_todos(codeeditor, qtbot):
    editor = codeeditor
    editor.set_text("a = 1\n" * 10)
    clone = CodeEditor(None)
    clone.setup_editor(language="Python")
    clone.set_as_clone(editor)
    qtbot.addWidget(clone)
    updates = []
    clone.sig_flags_changed.connect(lambda: updates.append(1))

    marked = []
    for results in ([("one", 3)], [("two", 4)]):
        editor.process_todo(results)
        clone.process_todo(results)
        marked.append([
            line
            for line in range(10)
            if (data := editor.document().findBlockByNumber(line).userData())
            and data.todo
        ])

    assert marked == [[2], [3]]
    assert len(updates) == 2


def test_cell_found_by_the_check_is_selected(codeeditor, qtbot):
    """A header that the delayed check confirms ends the cached cell."""
    editor = codeeditor
    editor.set_text('s = """\n# %% two\ny = 2\n')
    qtbot.wait(2 * editor.CELL_CHECK_TIMEOUT)
    cursor = editor.textCursor()
    cursor.setPosition(4)
    cursor.setPosition(7, QTextCursor.KeepAnchor)
    cursor.removeSelectedText()
    cursor.setPosition(0)
    editor.setTextCursor(cursor)
    qtbot.wait(2 * editor.CELL_CHECK_TIMEOUT)

    text, *__ = editor.get_cell_as_executable_code()

    assert text.strip() == "s ="


def test_accepted_completion_is_its_own_undo_step(codeeditor, qtbot):
    """Undoing an accepted completion brings back the typed word."""
    editor = codeeditor
    editor.set_text("")
    editor.clear_undo_stack()
    qtbot.keyClicks(editor, "value = pri")

    editor.insert_completion(
        lsp.CompletionItem(label="print", insert_text="print"),
        editor.textCursor().position(),
    )
    editor._commit_pending_edit()
    assert editor.toPlainText() == "value = print"

    editor.undo()

    assert editor.toPlainText() == "value = pri"


if __name__ == '__main__':
    pytest.main(['test_codeeditor.py'])
