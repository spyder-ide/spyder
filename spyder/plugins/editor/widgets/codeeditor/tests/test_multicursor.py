# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

# Standard library imports

# Third party imports
import pytest
from qtpy.QtCore import Qt, QPoint
from qtpy.QtGui import QTextCursor
from qtpy.QtWidgets import QApplication

# Local imports
from spyder.api.highlighting.document import SyntaxSnapshot


ControlModifier = Qt.KeyboardModifier.ControlModifier
AltModifier = Qt.KeyboardModifier.AltModifier
ShiftModifier = Qt.KeyboardModifier.ShiftModifier


def click_at(codeeditor, qtbot, position, ctrl=False, alt=False, shift=False):
    """
    Convienience function to generate a mouseClick at a given text position
    with the specified modifiers held.
    """

    x, y = codeeditor.get_coordinates(position)
    point = QPoint(x, y)

    modifiers = Qt.KeyboardModifier.NoModifier
    if ctrl:
        modifiers |= ControlModifier
    if alt:
        modifiers |= AltModifier
    if shift:
        modifiers |= ShiftModifier

    qtbot.mouseClick(
        codeeditor.viewport(),
        Qt.MouseButton.LeftButton,
        modifiers,
        pos=point
    )


def set_cursors(codeeditor, positions):
    """Put a cursor at each position. The last one is the main cursor."""
    cursors = []
    for position in positions:
        cursor = QTextCursor(codeeditor.document())
        cursor.setPosition(position)
        cursors.append(cursor)

    codeeditor.setTextCursor(cursors[-1])
    codeeditor.extra_cursors = cursors[:-1]
    codeeditor.cursorPositionChanged.emit()


def get_cursors(codeeditor):
    """Get the anchor and the position of every cursor."""
    return [(c.anchor(), c.position()) for c in codeeditor.all_cursors]


@pytest.fixture
def block_parses(monkeypatch):
    """Texts parsed for syntax lookups made inside an edit block."""
    texts = []
    copy_with_text = SyntaxSnapshot.copy_with_text

    def record(self, text):
        texts.append(text)
        return copy_with_text(self, text)

    monkeypatch.setattr(SyntaxSnapshot, "copy_with_text", record)
    return texts


def call_shortcut(codeeditor, name):
    """
    Convienience function to call a QShortcut without having to simulate the
    key sequence (which may be different for each platform?)
    """
    context = codeeditor.CONF_SECTION.lower()
    plugin_name = None
    qshortcut = codeeditor._shortcuts[(context, name, plugin_name)]
    qshortcut.activated.emit()


@pytest.mark.order(1)
def test_add_cursor(codeeditor, qtbot):
    """Test adding and removing extra cursors with crtl-alt click"""

    # Enabled by default arg on CodeEditor.setup_editor (which is called in the
    # pytest fixture creation in conftest.py)
    assert codeeditor.multi_cursor_enabled  # This is assumed for other tests
    assert codeeditor.cursorWidth() == 0  # Required for multi-cursor rendering
    codeeditor.set_text("0123456789")
    click_at(codeeditor, qtbot, 6, ctrl=True, alt=True)

    # A cursor was added
    assert bool(codeeditor.extra_cursors)
    qtbot.keyClick(codeeditor, "a")

    # Text was inserted correctly from two cursors
    assert codeeditor.toPlainText() == "a012345a6789"

    # Regular click to set main cursor and clear extra cursors
    click_at(codeeditor, qtbot, 6)
    assert not bool(codeeditor.extra_cursors)
    qtbot.keyClick(codeeditor, "b")
    assert codeeditor.toPlainText() == "a01234b5a6789"

    # Don't add another cursor on top of main cursor
    click_at(codeeditor, qtbot, 7, ctrl=True, alt=True)
    assert not bool(codeeditor.extra_cursors)

    # Test removing cursors
    click_at(codeeditor, qtbot, 2, ctrl=True, alt=True)

    # Remove main cursor
    click_at(codeeditor, qtbot, 2, ctrl=True, alt=True)
    assert codeeditor.textCursor().position() == 7


def test_column_add_cursor(codeeditor, qtbot):
    """Test adding a column of extra cursors with ctrl-alt-shift click"""

    codeeditor.set_text("0123456789\n0123456789\n0123456789\n0123456789\n")
    cursor = codeeditor.textCursor()

    # Move main cursor to bottom left
    cursor.movePosition(
        QTextCursor.MoveOperation.Down,
        QTextCursor.MoveMode.MoveAnchor,
        3
    )
    codeeditor.setTextCursor(cursor)

    # Column cursor click at top row 6th column
    click_at(codeeditor, qtbot, 6, ctrl=True, alt=True, shift=True)

    assert codeeditor.extra_cursors
    assert len(codeeditor.all_cursors) == 4
    for cursor in codeeditor.all_cursors:
        assert cursor.selectedText() == "012345"


def test_settings_toggle(codeeditor, qtbot):
    """Test toggling multicursor support in settings"""

    codeeditor.set_text("0123456789\n0123456789\n")
    click_at(codeeditor, qtbot, 6, ctrl=True, alt=True)

    # A cursor was added
    assert bool(codeeditor.extra_cursors)
    codeeditor.toggle_multi_cursor(False)

    # Extra cursors removed on settings toggle
    assert not bool(codeeditor.extra_cursors)
    click_at(codeeditor, qtbot, 3, ctrl=True, alt=True)

    # Extra cursors not added wnen settings "multi-cursor enabled" is False
    assert not bool(codeeditor.extra_cursors)
    click_at(codeeditor, qtbot, 13, ctrl=True, alt=True, shift=True)

    # Column cursors not added wnen settings "multi-cursor enabled" is False
    assert not bool(codeeditor.extra_cursors)


def test_extra_selections_decoration(codeeditor, qtbot):
    """Ensure text decorations are created to paint extra cursor selections."""

    codeeditor.set_text("0123456789\n0123456789\n0123456789\n0123456789\n")
    cursor = codeeditor.textCursor()
    cursor.movePosition(
        QTextCursor.MoveOperation.Down,
        QTextCursor.MoveMode.MoveAnchor,
        3
    )
    codeeditor.setTextCursor(cursor)
    click_at(codeeditor, qtbot, 6, ctrl=True, alt=True, shift=True)
    selections = codeeditor.get_extra_selections("extra_cursor_selections")
    assert len(selections) == 3


def test_multi_cursor_verticalMovementX(codeeditor, qtbot):
    """Ensure cursors keep their column position when moving up and down."""
    codeeditor.set_text("012345678\n012345678\n\n012345678\n012345678\n")
    click_at(codeeditor, qtbot, 4)
    click_at(codeeditor, qtbot, 14, ctrl=True, alt=True)
    for _ in range(3):
        qtbot.keyClick(codeeditor, Qt.Key.Key_Down)
    assert codeeditor.extra_cursors[0].position() == 25
    assert codeeditor.textCursor().position() == 35

    for _ in range(3):
        qtbot.keyClick(codeeditor, Qt.Key.Key_Up)
    assert codeeditor.extra_cursors[0].position() == 4
    assert codeeditor.textCursor().position() == 14


def test_overwrite_mode(codeeditor, qtbot):
    """
    Multi-cursor rendering requires overwrite mode be handled manually as there
    is no way to hide the primary textCursor with overwriteMode, and there is
    no way to sync the blinking of extra cursors with native rendering.

    Test overwrite mode (insert key)
    """

    codeeditor.set_text("0123456789\n0123456789\n")
    click_at(codeeditor, qtbot, 4)
    qtbot.keyClick(codeeditor, Qt.Key.Key_Insert)

    # Overwrite mode is tracked manually, ensure the Qt property is False
    assert not codeeditor.overwriteMode()
    assert codeeditor.overwrite_mode

    # Test overwrite mode functionality for single cursor
    qtbot.keyClick(codeeditor, Qt.Key.Key_A)
    assert codeeditor.toPlainText() == "0123a56789\n0123456789\n"

    # Test overwrite mode for multiple cursors
    click_at(codeeditor, qtbot, 16, ctrl=True, alt=True)
    qtbot.keyClick(codeeditor, Qt.Key.Key_B)
    assert codeeditor.toPlainText() == "0123ab6789\n01234b6789\n"

    # Test returning to insert mode
    qtbot.keyClick(codeeditor, Qt.Key.Key_Insert)
    assert not codeeditor.overwriteMode()
    assert not codeeditor.overwrite_mode
    qtbot.keyClick(codeeditor, Qt.Key.Key_C)
    assert codeeditor.toPlainText() == "0123abc6789\n01234bc6789\n"

def test_multi_cursor_typing_undo_stack(codeeditor, qtbot):
    """Typing with multiple cursors should produce one undoable edit."""

    codeeditor.set_text("0123456789\n0123456789\n")
    click_at(codeeditor, qtbot, 4)
    click_at(codeeditor, qtbot, 16, ctrl=True, alt=True)

    qtbot.keyClick(codeeditor, Qt.Key.Key_A)

    codeeditor._commit_pending_edit()

    assert codeeditor.toPlainText() == "0123a456789\n01234a56789\n"
    assert codeeditor.undo_stack.can_undo()

    codeeditor.undo()
    assert codeeditor.toPlainText() == "0123456789\n0123456789\n"

    codeeditor.redo()
    assert codeeditor.toPlainText() == "0123a456789\n01234a56789\n"


def test_cursor_signals_of_a_key(codeeditor, qtbot):
    """
    Extensions get a key once per cursor. The rest of the editor gets one
    change of the cursor position, after all cursors moved.
    """
    codeeditor.set_text("abc\n" * 6)
    set_cursors(codeeditor, [0, 4, 8, 12, 16])

    keys = []
    moves = []
    braces = []
    find_brace_match = codeeditor.find_brace_match

    def record_brace(*args, **kwargs):
        braces.append(args)
        return find_brace_match(*args, **kwargs)

    codeeditor.find_brace_match = record_brace
    codeeditor.sig_key_pressed.connect(
        lambda event: keys.append(codeeditor.textCursor().position())
    )
    codeeditor.sig_cursor_position_changed.connect(
        lambda line, column: moves.append((line, column))
    )

    qtbot.keyClick(codeeditor, "x")
    assert keys == [0, 4, 8, 12, 16]
    assert moves == [(4, 1)]

    moves.clear()
    qtbot.keyClick(codeeditor, "(")
    assert codeeditor.toPlainText() == "x(abc\n" * 5 + "abc\n"
    assert moves == [(4, 2)]
    assert len(braces) == 1
    assert codeeditor.bracepos is not None

    for shortcut in ("next char", "duplicate line down", "delete line"):
        moves.clear()
        call_shortcut(codeeditor, shortcut)
        assert len(moves) == 1

    moves.clear()
    codeeditor.delete()
    assert len(moves) == 1


@pytest.mark.parametrize("edited_before", [True, False])
def test_undo_redo_cursors(codeeditor, qtbot, edited_before):
    """Undo and redo restore the cursors of each edit."""
    codeeditor.set_text("0123456789\n" * 6)
    if edited_before:
        QTextCursor(codeeditor.document()).insertText("#")
        codeeditor._commit_pending_edit()

    set_cursors(codeeditor, [2, 15, 18, 40, 30])

    states = [(codeeditor.toPlainText(), get_cursors(codeeditor))]
    for key in ("x", "(", Qt.Key_Return, Qt.Key_Backspace, "'", ")"):
        qtbot.keyClick(codeeditor, key)
        codeeditor._commit_pending_edit()
        states.append((codeeditor.toPlainText(), get_cursors(codeeditor)))

    for state in reversed(states[:-1]):
        codeeditor.undo()
        assert (codeeditor.toPlainText(), get_cursors(codeeditor)) == state

    for state in states[1:]:
        codeeditor.redo()
        assert (codeeditor.toPlainText(), get_cursors(codeeditor)) == state


@pytest.mark.parametrize(
    "selections, increasing, expected",
    [
        # The main cursor is kept
        ([(3, 3), (5, 5), (3, 3)], True, [(5, 5), (3, 3)]),
        ([(1, 4), (4, 4), (4, 8), (9, 9)], True,
         [(1, 4), (4, 8), (9, 9)]),
        ([(1, 4), (4, 4), (4, 8), (9, 9)], False,
         [(4, 1), (4, 8), (9, 9)]),
        ([(0, 2), (2, 2), (7, 7), (7, 7), (9, 9)], True,
         [(0, 2), (7, 7), (9, 9)]),
    ],
)
def test_merge_extra_cursors(codeeditor, selections, increasing, expected):
    """Cursors at the same position become one."""
    codeeditor.set_text("0123456789")
    set_cursors(codeeditor, [position for __, position in selections])
    for cursor, (anchor, position) in zip(
        codeeditor.extra_cursors, selections
    ):
        cursor.setPosition(anchor)
        cursor.setPosition(position, QTextCursor.MoveMode.KeepAnchor)

    codeeditor.merge_extra_cursors(increasing)
    assert get_cursors(codeeditor) == expected


@pytest.mark.parametrize(
    "line, key, expected",
    [
        ("x =|", '"', 'x =""'),
        ("x = a  # it|", '"', 'x = a  # it"'),
        ("f(a, b[0]|)", ")", "f(a, b[0])"),
        ("f(a, b[0|]", "]", "f(a, b[0]"),
        ("for i in f(x)|", Qt.Key_Return, "for i in f(x):\n    "),
        ("x = f'{a}|'", Qt.Key_Return, "x = f'{a}\n'"),
        ("x|", "a", "xa"),
    ],
)
def test_syntax_lookups_do_not_parse(
    codeeditor, qtbot, block_parses, line, key, expected
):
    """A key does not parse the text again for each cursor."""
    codeeditor.set_close_quotes_enabled(True)
    codeeditor.strip_trailing_spaces_on_modify = key != Qt.Key_Return
    count = 8
    column = line.index("|")
    line = line.replace("|", "")
    codeeditor.set_text((line + "\n\n") * count)
    set_cursors(
        codeeditor, [column + i * (len(line) + 2) for i in range(count)]
    )

    qtbot.keyClick(codeeditor, key)
    assert codeeditor.toPlainText() == (expected + "\n\n") * count
    assert block_parses == []


@pytest.mark.parametrize(
    "text, key, expected",
    [
        # Several cursors in one line
        ("x = |, |, |", '"', 'x = "", "", ""'),
        ("f(|, |)", "(", "f((), ())"),
        ("(a|)(b|)", ")", "(a)(b)"),
        ("# a| b|", '"', '# a" b"'),
        # Next to each other
        ("a|b|", '"', 'a"b"'),
        ("(|(|", ")", "()()"),
        ("|a|", Qt.Key_Return, "\na\n"),
        # The first cursor breaks the comment that the second one is in
        ("# |if a|", Qt.Key_Return, "# \nif a:\n    "),
        # The first cursors move the lines of the later ones
        ("a|\nif b|\n# if c|\nif d|", Qt.Key_Return,
         "a\n\nif b:\n    \n# if c\n\nif d:\n    "),
        ("'a|'\n# b|\nf\"{c|}\"\nd = |", "'",
         "'a'\n# b'\nf\"{c''}\"\nd = ''"),
    ],
)
def test_text_inserted_by_close_cursors(
    codeeditor, qtbot, text, key, expected
):
    """A syntax lookup sees the edits that other cursors made in its line."""
    codeeditor.set_close_quotes_enabled(True)
    codeeditor.strip_trailing_spaces_on_modify = False
    parts = text.split("|")
    positions = []
    for part in parts[:-1]:
        start = positions[-1] if positions else 0
        positions.append(start + len(part))

    codeeditor.set_text("".join(parts))
    set_cursors(codeeditor, positions)
    qtbot.keyClick(codeeditor, key)
    assert codeeditor.toPlainText() == expected


def test_insert_pairs_outside_the_view(codeeditor, qtbot):
    """Pairs are inserted at cursors that the view has to scroll to."""
    codeeditor.set_text("abc\n" * 200)
    set_cursors(codeeditor, [4 * line + 3 for line in range(0, 200, 20)])
    qtbot.keyClick(codeeditor, "(")
    assert codeeditor.toPlainText().count("abc()\n") == 10


# TODO test folded code
#    extra cursor movement (skip past hidden blocks)
#    typing on a folded line (should be read-only)
#    delete & backspace (& delete line shortcut) should delete folded section
#    move/duplicate line up/down should unfold current and previous/next lines


# def test_drag_and_drop(codeeditor, qtbot):
#     # test drag & drop cursor rendering
#     codeeditor.set_text("0123456789\nabcdefghij\n")
#     cursor = codeeditor.textCursor()
#     cursor.movePosition(cursor.MoveOperation.NextBlock,
#                         cursor.MoveMode.KeepAnchor)

#     assert codeeditor._drag_cursor is None
#     point = QPoint(*codeeditor.get_coordinates(5))
#     qtbot.mousePress(codeeditor.viewport(),
#                      Qt.MouseButton.LeftButton,
#                      pos=point)

#     point = QPoint(*codeeditor.get_coordinates(22))
#     # TODO not working: this doesn't generate a DragEnter event or DragMove
#     #    events. Why?
#     qtbot.mouseMove(codeeditor.viewport(),
#                     pos=point)
#     assert codeeditor._drag_cursor is not None
#     qtbot.mouseRelease(codeeditor.viewport(),
#                        Qt.MouseButton.LeftButton,
#                        pos=point)
#     assert codeeditor._drag_cursor is None
#     assert codeeditor.toPlainText() == "abcdefghij\n0123456789\n"

# fmt: off
# Disable formatting so that Black/Ruff don't incorrectly format the multiline
# strings below.
def test_smart_text(codeeditor, qtbot):
    """
    Test smart text features: Smart backspace, whitespace insertion, colon
    insertion, parenthesis and quote matching.
    """

    # Closing paren was inserted?
    codeeditor.set_text("def test1\ndef test2\n")
    click_at(codeeditor, qtbot, 9)
    click_at(codeeditor, qtbot, 19, ctrl=True, alt=True)
    qtbot.keyClick(codeeditor, Qt.Key.Key_ParenLeft)
    assert codeeditor.toPlainText() == ("def test1()\ndef test2()\n")

    # Typing close paren advances cursor without adding extra paren?
    qtbot.keyClick(codeeditor, Qt.Key.Key_ParenRight)
    assert codeeditor.toPlainText() == ("def test1()\ndef test2()\n")

    # Auto colon and indent?
    qtbot.keyClick(codeeditor, Qt.Key.Key_Return)
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "    \n"
        "def test2():\n"
        "    \n"
    )

    # Add some extraneous whitespace
    qtbot.keyClick(codeeditor, Qt.Key.Key_Tab)
    qtbot.keyClick(codeeditor, Qt.Key.Key_Tab)
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "            \n"
        "def test2():\n"
        "            \n"
    )

    # Smart backspace to correct indent?
    qtbot.keyClick(codeeditor, Qt.Key.Key_Backspace)
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "    \n"
        "def test2():\n"
        "    \n"
    )

    for cursor in codeeditor.all_cursors:
        cursor.insertText("return")
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "    return\n"
        "def test2():\n"
        "    return\n"
    )

    # Automatic quote
    codeeditor.set_close_quotes_enabled(True)
    qtbot.keyClick(codeeditor, Qt.Key.Key_Space)
    qtbot.keyClick(codeeditor, Qt.Key.Key_Apostrophe)
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "    return ''\n"
        "def test2():\n"
        "    return ''\n"
    )

    # Automatic close quote
    qtbot.keyClick(codeeditor, Qt.Key.Key_Apostrophe)
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "    return ''\n"
        "def test2():\n"
        "    return ''\n"
    )

    # Automatic dedent?
    qtbot.keyClick(codeeditor, Qt.Key.Key_Return)
    assert codeeditor.toPlainText() == (
        "def test1():\n"
        "    return ''\n"
        "\n"
        "def test2():\n"
        "    return ''\n"
        "\n"
    )

# fmt: on

# ---- shortcuts

# def test_disable_code_completion(completions_codeeditor, qtbot):
#     code_editor, _ = completions_codeeditor
#     code_editor.set_text("def test1():\n"
#                          "    return\n")
#     completion = code_editor.completion_widget
#     delay = 50
#     code_editor.toggle_code_snippets(False)

#     code_editor.moveCursor(QTextCursor.MoveOperation.End)
#     qtbot.keyClicks(code_editor, "tes", delay=delay)
#     qtbot.wait(2000)  # keyboard idle + wait for completion time
#     assert not completion.isHidden()
#     # TODO doesn't hide completions, why?
#     qtbot.keyClick(code_editor, Qt.Key.Key_Escape)
#     # TODO doesn't hide completions, why?
#     click_at(code_editor, qtbot, 0)
#     qtbot.wait(1000)
#     click_at(code_editor, qtbot, 27, ctrl=True, alt=True)
#     qtbot.keyClicks(code_editor, "t", delay=delay)
#     qtbot.wait(1000)  # keyboard idle + wait for completion time
#     # XXX fails because first completions box is never hidden.
#     assert completion.isHidden()
#     # TODO test ctrl-space shortcut too

def test_move_line(codeeditor, qtbot):
    """Test multi-cursor move line up and down shortcut"""

    codeeditor.set_text("\n".join("123456"))
    click_at(codeeditor, qtbot, 4, ctrl=True, alt=True)

    call_shortcut(codeeditor, "move line down")
    call_shortcut(codeeditor, "move line down")
    assert codeeditor.toPlainText() == "\n".join("241536")

    call_shortcut(codeeditor, "move line up")
    assert codeeditor.toPlainText() == "\n".join("214356")


def test_duplicate_line(codeeditor, qtbot):
    """Test multi-cursor duplicate line up and down shortcut"""

    codeeditor.set_text("\n".join("123456"))
    click_at(codeeditor, qtbot, 4, ctrl=True, alt=True)

    call_shortcut(codeeditor, "duplicate line down")
    assert codeeditor.toPlainText() == "\n".join("11233456")
    assert codeeditor.textCursor().position() == 8
    assert codeeditor.extra_cursors[0].position() == 2

    call_shortcut(codeeditor, "duplicate line up")
    assert codeeditor.toPlainText() == "\n".join("1112333456")
    assert codeeditor.textCursor().position() == 10
    assert codeeditor.extra_cursors[0].position() == 2


def test_delete_line(codeeditor, qtbot):
    """Test delete line shortcut"""

    codeeditor.set_text("\n".join("123456"))
    click_at(codeeditor, qtbot, 4, ctrl=True, alt=True)
    call_shortcut(codeeditor, "delete line")
    assert codeeditor.toPlainText() == "\n".join("2456")


def test_goto_new_line(codeeditor, qtbot):
    """Test 'go to new line' shortcut"""

    codeeditor.set_text("\n".join("123456"))
    click_at(codeeditor, qtbot, 4, ctrl=True, alt=True)
    call_shortcut(codeeditor, "go to new line")
    assert codeeditor.toPlainText() == "1\n\n2\n3\n\n4\n5\n6"


# TODO test goto line number / definition / next cell / previous cell
# TODO test toggle comment, blockcomment, unblockcomment
# TODO test transform to UPPER / lower case
# TODO test indent / unindent
# TODO test start/end of document
# TODO test start/end of line
# TODO test prev/next char/word
# TODO test next/prev warning
# TODO test killring
# TODO test undo/redo
# TODO test cut copy paste
# TODO test delete
# TODO test select all
# TODO test docstring
# TODO test autoformatting
# TODO test enter inline array/table
# TODO test inspect current object
# TODO test last edit location
# TODO test next/prev cursor position
# TODO test run Cell (and advance)
# TODO test run selection (and advance)(from line)(in debugger)


@pytest.fixture
def restore_flash_time(qapp):
    flash_time = QApplication.cursorFlashTime()
    yield
    QApplication.setCursorFlashTime(flash_time)


def test_cursor_without_flash_time_does_not_blink(
        codeeditor, qtbot, restore_flash_time):
    """A flash time of 0 shows the cursor and starts no timer."""
    timer = codeeditor.cursor_blink_timer

    QApplication.setCursorFlashTime(1000)
    codeeditor.start_cursor_blink()
    assert timer.isActive()
    assert timer.interval() == 500

    # The flash time can change while the editor is open.
    QApplication.setCursorFlashTime(0)
    codeeditor.start_cursor_blink()
    assert not timer.isActive()
    assert codeeditor.cursor_blink_state

    QApplication.setCursorFlashTime(600)
    codeeditor.start_cursor_blink()
    assert timer.isActive()
    assert timer.interval() == 300


if __name__ == '__main__':
    pytest.main(['test_multicursor.py'])
