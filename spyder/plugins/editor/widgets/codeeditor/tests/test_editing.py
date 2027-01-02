# -*- coding: utf-8 -*-

# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for CodeEditor LSP text change buffering and merge behavior."""

from __future__ import annotations

import os

import pytest
from lsprotocol import types as lsp
from qtpy.QtCore import Qt
from qtpy.QtGui import QTextCursor

from spyder.plugins.editor.widgets.codeeditor.stack_mixin import (
    CursorState,
    EditBlock,
    EditMismatchError,
    TextDelta,
    UTF16String,
)
from spyder.plugins.editor.widgets.codeeditor.tests.conftest import (
    codeeditor_factory,
    record_requests,
)


def create_lsp_editor(qtbot, text):
    editor = codeeditor_factory()
    qtbot.addWidget(editor)
    editor.show()

    with editor.suspend_undo_recording():
        editor.setPlainText(text)

    editor.clear_undo_stack()
    editor.clear_extra_cursors()
    editor.completions_available = True
    editor.filename = "test.py"
    editor.language = "Python"
    editor.sync_mode = lsp.TextDocumentSyncKind.Incremental
    editor.setFocus()
    return editor


def set_cursor(editor, position, anchor=None):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(position)
    if anchor is not None:
        cursor.setPosition(anchor, QTextCursor.KeepAnchor)
    editor.setTextCursor(cursor)
    return cursor


def block_position(editor, line, column=0):
    block = editor.document().findBlockByNumber(line)
    return block.position() + column


def flush_document_change(editor, qtbot):
    with record_requests(editor) as requests:
        editor._flush_document_sync()

    method, payload = requests[0]
    assert method == lsp.TEXT_DOCUMENT_DID_CHANGE
    assert not any(
        pending[0] == lsp.TEXT_DOCUMENT_DID_CHANGE
        for pending in editor._pending_server_requests
    )
    return payload


def change_signature(change):
    rng = change.range
    return (
        rng.start.line,
        rng.start.character,
        rng.end.line,
        rng.end.character,
        change.text,
    )


def resolve_position(editor, position):
    if isinstance(position, tuple):
        line, column = position
        return block_position(editor, line, column)
    return position


def apply_single_cursor_steps(editor, steps):
    cursor = editor.textCursor()
    for step in steps:
        kind = step[0]
        if kind == "move":
            cursor.setPosition(resolve_position(editor, step[1]))
        elif kind == "select":
            cursor.setPosition(resolve_position(editor, step[1]))
            cursor.setPosition(
                resolve_position(editor, step[2]), QTextCursor.KeepAnchor
            )
        elif kind == "insert":
            cursor.insertText(step[1])
        elif kind == "delete":
            cursor.deleteChar()
        elif kind == "backspace":
            cursor.deletePreviousChar()
        elif kind == "remove":
            cursor.removeSelectedText()
        else:
            raise ValueError(f"Unknown step kind: {kind}")
        editor.setTextCursor(cursor)


def set_multicursor_selections(editor, selections):
    cursors = []
    for start, end in selections:
        cursor = QTextCursor(editor.document())
        cursor.setPosition(resolve_position(editor, start))
        cursor.setPosition(
            resolve_position(editor, end), QTextCursor.KeepAnchor
        )
        cursors.append(cursor)

    editor.setTextCursor(cursors[-1])
    editor.extra_cursors = cursors[:-1]
    editor.set_extra_cursor_selections()


def assert_document_change(editor, qtbot, expected_text, expected_changes):
    payload = flush_document_change(editor, qtbot)

    assert editor.toPlainText() == expected_text
    assert len(payload.content_changes) == len(expected_changes)
    assert [
        change_signature(change) for change in payload.content_changes
    ] == expected_changes
    return payload


def type_chars(editor, qtbot, text):
    """Type ``text`` one character at a time.

    Unlike ``QTextCursor.insertText`` (which inserts a whole string in a single
    ``contentsChange``), this mirrors real user typing where every character
    emits its own ``contentsChange``.
    """
    qtbot.keyClicks(editor, text)


def replay_content_changes(text, changes, linesep="\n"):
    """Reconstruct a document by applying incremental LSP changes in order.

    This mirrors how a downstream consumer (e.g. the fallback completion
    provider) keeps its own copy of the document in sync, and is the invariant
    that a correct ``didChange`` stream must satisfy. Assumes BMP-only text so
    UTF-16 code units map 1:1 to Python characters.
    """
    for start_line, start_col, end_line, end_col, new_text in changes:
        lines = text.split(linesep)

        def offset(line, col):
            return sum(len(lines[i]) + len(linesep) for i in range(line)) + col

        start = offset(start_line, start_col)
        end = offset(end_line, end_col)
        text = text[:start] + new_text + text[end:]

    return text


def sent_document_changes(editor):
    """Send the queued requests and return the didChange params among them."""
    editor._server_requests_timer.stop()

    with record_requests(editor) as requests:
        editor._process_server_requests()

    return [
        params for method, params in requests
        if method == lsp.TEXT_DOCUMENT_DID_CHANGE
    ]


def test_document_did_change_merges_sequential_single_cursor_inserts(qtbot):
    editor = create_lsp_editor(qtbot, "abc")

    apply_single_cursor_steps(
        editor,
        [
            ("move", (0, 1)),
            ("insert", "x"),
            ("insert", "y"),
        ],
    )

    assert_document_change(
        editor,
        qtbot,
        "axybc",
        [
            (
                0,
                1,
                0,
                1,
                "xy",
            )
        ],
    )


@pytest.mark.parametrize(
    "text,steps,expected_text,expected_changes",
    [
        (
            "",
            [("insert", "ab"), ("backspace",)],
            "a",
            [(0, 0, 0, 0, "a")],
        ),
        (
            "abc",
            [("move", (0, 1)), ("delete",), ("insert", "X")],
            "aXc",
            [(0, 1, 0, 2, "X")],
        ),
        (
            "abc\ndef\nghi\n",
            [("select", (1, 0), (1, 3)), ("insert", "D\nE")],
            "abc\nD\nE\nghi\n",
            [(1, 0, 1, 3, "D\nE")],
        ),
        (
            "abc\ndef\nghi\n",
            [("select", (1, 0), (2, 0)), ("remove",)],
            "abc\nghi\n",
            [(1, 0, 2, 0, "")],
        ),
        (
            "abc",
            [("move", (0, 2)), ("insert", "\n")],
            "ab\nc",
            [(0, 2, 0, 2, "\n")],
        ),
        (
            "abc\ndef\n",
            [("select", (0, 2), (1, 1)), ("insert", "Q")],
            "abQef\n",
            [(0, 2, 1, 1, "Q")],
        ),
    ],
)
def test_document_did_change_single_cursor_edit_combinations(
    qtbot, text, steps, expected_text, expected_changes
):
    editor = create_lsp_editor(qtbot, text)

    apply_single_cursor_steps(editor, steps)

    assert_document_change(editor, qtbot, expected_text, expected_changes)


def test_document_did_change_merges_insert_followed_by_backspace(qtbot):
    editor = create_lsp_editor(qtbot, "")

    apply_single_cursor_steps(editor, [("insert", "ab"), ("backspace",)])

    assert_document_change(editor, qtbot, "a", [(0, 0, 0, 0, "a")])


def test_document_did_change_merges_delete_then_insert_at_same_position(qtbot):
    editor = create_lsp_editor(qtbot, "abc")

    apply_single_cursor_steps(
        editor, [("move", (0, 1)), ("delete",), ("insert", "X")]
    )

    assert_document_change(editor, qtbot, "aXc", [(0, 1, 0, 2, "X")])


def test_document_did_change_reports_multiline_replacement(qtbot):
    editor = create_lsp_editor(qtbot, "abc\ndef\nghi\n")

    apply_single_cursor_steps(
        editor, [("select", (1, 0), (1, 3)), ("insert", "D\nE")]
    )

    assert_document_change(
        editor,
        qtbot,
        "abc\nD\nE\nghi\n",
        [(1, 0, 1, 3, "D\nE")],
    )


def test_document_did_change_preserves_trailing_newline_ranges(qtbot):
    editor = create_lsp_editor(qtbot, "abc\ndef\nghi\n")

    apply_single_cursor_steps(
        editor, [("select", (1, 0), (2, 0)), ("remove",)]
    )

    assert_document_change(editor, qtbot, "abc\nghi\n", [(1, 0, 2, 0, "")])


def test_document_did_change_deletes_first_character_before_blank_lines(qtbot):
    editor = create_lsp_editor(qtbot, "ba\n\n")

    apply_single_cursor_steps(editor, [("move", 1), ("delete",)])

    assert_document_change(editor, qtbot, "b\n\n", [(0, 1, 0, 2, "")])


def test_document_did_change_deletes_entire_line_inclusive_of_newline(qtbot):
    editor = create_lsp_editor(qtbot, "alpha\nbeta\ngamma\n")

    apply_single_cursor_steps(
        editor, [("select", (1, 0), (2, 0)), ("remove",)]
    )

    assert_document_change(editor, qtbot, "alpha\ngamma\n", [(1, 0, 2, 0, "")])


def test_document_did_change_replaces_line_prefix_with_multiline_text(qtbot):
    editor = create_lsp_editor(qtbot, "one\ntwo\n")

    apply_single_cursor_steps(
        editor, [("select", (0, 0), (0, 3)), ("insert", "1\nuno")]
    )

    assert_document_change(
        editor, qtbot, "1\nuno\ntwo\n", [(0, 0, 0, 3, "1\nuno")]
    )


def test_document_did_change_replaces_multiline_span_across_blank_lines(qtbot):
    editor = create_lsp_editor(qtbot, "aa\n\nbb\ncc\n")

    apply_single_cursor_steps(
        editor,
        [("select", (0, 1), (3, 1)), ("insert", "X\nY\nZ")],
    )

    assert_document_change(
        editor,
        qtbot,
        "aX\nY\nZc\n",
        [(0, 1, 3, 1, "X\nY\nZ")],
    )


def test_document_did_change_removes_multiline_span_across_blank_lines(qtbot):
    editor = create_lsp_editor(qtbot, "aa\n\nbb\ncc\ndd\n")

    apply_single_cursor_steps(
        editor,
        [("select", (0, 1), (4, 1)), ("remove",)],
    )

    assert_document_change(
        editor,
        qtbot,
        "ad\n",
        [(0, 1, 4, 1, "")],
    )


@pytest.mark.parametrize(
    "text,selection,inserted,expected_text,expected_change",
    [
        (
            "alpha\nbeta\ngamma\n",
            ((0, 2), (1, 2)),
            "Z",
            "alZta\ngamma\n",
            (0, 2, 1, 2, "Z"),
        ),
        (
            "alpha\n\nbeta\ngamma\n",
            ((0, 1), (2, 2)),
            "X\nY",
            "aX\nYta\ngamma\n",
            (0, 1, 2, 2, "X\nY"),
        ),
        (
            "ab\ncd\nef\n",
            ((0, 1), (2, 1)),
            "Q\nR\nS",
            "aQ\nR\nSf\n",
            (0, 1, 2, 1, "Q\nR\nS"),
        ),
        (
            "line1\nline2\nline3\n",
            ((0, 0), (2, 0)),
            "joined",
            "joinedline3\n",
            (0, 0, 2, 0, "joined"),
        ),
        (
            "row1\nrow2\nrow3\n",
            ((1, 0), (2, 0)),
            "",
            "row1\nrow3\n",
            (1, 0, 2, 0, ""),
        ),
    ],
)
def test_document_did_change_multiline_replacement_matrix(
    qtbot, text, selection, inserted, expected_text, expected_change
):
    editor = create_lsp_editor(qtbot, text)

    apply_single_cursor_steps(
        editor,
        [("select", selection[0], selection[1]), ("insert", inserted)],
    )

    assert_document_change(editor, qtbot, expected_text, [expected_change])


def test_document_did_change_merges_multicursor_inserts_and_shifts_positions(
    qtbot,
):
    editor = create_lsp_editor(qtbot, "ab\ncd\n")

    main_cursor = set_cursor(editor, block_position(editor, 1, 1))
    extra_cursor = QTextCursor(editor.document())
    extra_cursor.setPosition(block_position(editor, 0, 1))
    editor.extra_cursors = [extra_cursor]
    editor.set_extra_cursor_selections()
    editor.setTextCursor(main_cursor)

    qtbot.keyClick(editor, "x")

    payload = flush_document_change(editor, qtbot)

    assert editor.toPlainText() == "axb\ncxd\n"
    assert len(payload.content_changes) == 2
    assert [
        change_signature(change) for change in payload.content_changes
    ] == [
        (0, 1, 0, 1, "x"),
        (1, 1, 1, 1, "x"),
    ]


def test_document_did_change_handles_three_cursor_column_inserts(qtbot):
    editor = create_lsp_editor(qtbot, "ab\ncd\nef\n")

    cursors = []
    for line in range(3):
        cursor = QTextCursor(editor.document())
        cursor.setPosition(block_position(editor, line, 1))
        cursors.append(cursor)

    editor.setTextCursor(cursors[-1])
    editor.extra_cursors = cursors[:-1]
    editor.set_extra_cursor_selections()

    qtbot.keyClick(editor, "x")

    payload = flush_document_change(editor, qtbot)

    assert editor.toPlainText() == "axb\ncxd\nexf\n"
    assert len(payload.content_changes) == 1
    assert [
        change_signature(change) for change in payload.content_changes
    ] == [
        (0, 1, 2, 1, "xb\ncxd\nex"),
    ]


def test_document_did_change_handles_multicursor_backspace(qtbot):
    editor = create_lsp_editor(qtbot, "ab\ncd\n")

    first = QTextCursor(editor.document())
    first.setPosition(block_position(editor, 0, 2))
    second = QTextCursor(editor.document())
    second.setPosition(block_position(editor, 1, 2))
    editor.setTextCursor(second)
    editor.extra_cursors = [first]
    editor.set_extra_cursor_selections()

    qtbot.keyClick(editor, Qt.Key.Key_Backspace)

    payload = flush_document_change(editor, qtbot)

    assert editor.toPlainText() == "a\nc\n"
    assert len(payload.content_changes) == 1
    assert [
        change_signature(change) for change in payload.content_changes
    ] == [
        (0, 1, 1, 2, "\nc"),
    ]


@pytest.mark.parametrize(
    "text,selections,key,expected_text,expected_changes",
    [
        (
            "aa\nbb\ncc\ndd\n",
            [((0, 0), (1, 0)), ((2, 0), (3, 0))],
            "x",
            "xbb\nxdd\n",
            [(0, 0, 3, 0, "xbb\nx")],
        ),
        (
            "aa\nbb\ncc\ndd\n",
            [((0, 0), (1, 0)), ((2, 0), (3, 0))],
            Qt.Key.Key_Backspace,
            "bb\ndd\n",
            [(0, 0, 2, 2, "bb")],
        ),
    ],
)
def test_document_did_change_multicursor_multiline_span_matrix(
    qtbot, text, selections, key, expected_text, expected_changes
):
    editor = create_lsp_editor(qtbot, text)

    set_multicursor_selections(editor, selections)

    if key == Qt.Key.Key_Backspace:
        qtbot.keyClick(editor, key)
    else:
        qtbot.keyClick(editor, key)

    payload = flush_document_change(editor, qtbot)

    assert editor.toPlainText() == expected_text
    assert len(payload.content_changes) == len(expected_changes)
    assert [
        change_signature(change) for change in payload.content_changes
    ] == expected_changes


def test_document_did_change_char_by_char_typing_merges_midline(qtbot):
    # Typing a word one character at a time in the middle of a line should
    # collapse into a single insert change at the right column.
    editor = create_lsp_editor(qtbot, "ab\ncd\n")

    set_cursor(editor, block_position(editor, 1, 1))
    type_chars(editor, qtbot, "another")

    assert_document_change(
        editor, qtbot, "ab\ncanotherd\n", [(1, 1, 1, 1, "another")]
    )


def test_document_did_change_retype_word_char_by_char_after_delete(qtbot):
    # Regression test for a stale ``QTextCursor.columnNumber()`` read during
    # incremental edits. Deleting a word and retyping a longer one character by
    # character produced a follow-up delta whose column was left at 0, so the
    # reported range corrupted a downstream document mirror (reconstructing
    # 'eranoth' instead of 'another'). See test_fallback_completions.
    editor = create_lsp_editor(qtbot, "wh\n")

    set_cursor(editor, block_position(editor, 0, 2))
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    type_chars(editor, qtbot, "another")

    payload = flush_document_change(editor, qtbot)
    changes = [
        change_signature(change) for change in payload.content_changes
    ]

    assert editor.toPlainText() == "another\n"
    # The second change must start at column 5 (after 'anoth'), not column 0.
    assert changes == [(0, 0, 0, 2, "anoth"), (0, 5, 0, 5, "er")]
    # Replaying the change stream must reproduce the document exactly.
    assert replay_content_changes("wh\n", changes) == editor.toPlainText()


def test_document_did_change_retype_word_then_newline_char_by_char(qtbot):
    # Same stale-column scenario, but spanning a newline and a following line,
    # exercising the line/col bookkeeping across a paragraph boundary.
    editor = create_lsp_editor(qtbot, "wh\n")

    set_cursor(editor, block_position(editor, 0, 2))
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    qtbot.keyClick(editor, Qt.Key.Key_Backspace)
    type_chars(editor, qtbot, "another")
    qtbot.keyClick(editor, Qt.Key.Key_Enter)
    type_chars(editor, qtbot, "a")

    payload = flush_document_change(editor, qtbot)
    changes = [
        change_signature(change) for change in payload.content_changes
    ]

    assert editor.toPlainText() == "another\na\n"
    # Whatever the merge produces, replaying it must rebuild the document.
    assert replay_content_changes("wh\n", changes) == editor.toPlainText()


def test_document_did_change_typing_across_newline_in_crlf_document(qtbot):
    # Ensure that typing across a newline in a CRLF document produces a single
    # insert change with the correct line break characters, and that replaying
    # the change stream reconstructs the document with the editor's EOL chars.
    editor = create_lsp_editor(qtbot, "import mat")
    editor.eol_chars = "\r\n"

    set_cursor(editor, block_position(editor, 0, 10))
    type_chars(editor, qtbot, "h")
    qtbot.keyClick(editor, Qt.Key.Key_Enter)
    type_chars(editor, qtbot, "math.h")

    payload = flush_document_change(editor, qtbot)
    changes = [
        change_signature(change) for change in payload.content_changes
    ]

    assert editor.toPlainText() == "import math\nmath.h"
    # A single insert, with the line break sent using the editor's EOL chars.
    assert changes == [(0, 10, 0, 10, "h\r\nmath.h")]
    # Replaying the stream must rebuild the text as the server received it on
    # didOpen, i.e. with the editor's EOL chars.
    assert (
        replay_content_changes("import mat", changes, "\r\n")
        == editor.get_text_with_eol()
    )


@pytest.mark.parametrize("whole_document", [True, False])
def test_formatting_request_sends_pending_edit_first(qtbot, whole_document):
    # A keystroke stays as a pending edit until its commit timer fires, and
    # that commit cancels any formatting in flight. Formatting must commit the
    # pending edit itself so the server formats the current text and the
    # later timer has nothing left to cancel the formatting with.
    editor = create_lsp_editor(qtbot, "import os;import sys\n")
    editor.formatting_enabled = True
    editor.range_formatting_enabled = True

    set_cursor(editor, block_position(editor, 0, len("import os;import sys")))
    type_chars(editor, qtbot, " ")
    editor._server_requests_timer.stop()

    if whole_document:
        method = lsp.TEXT_DOCUMENT_FORMATTING
    else:
        method = lsp.TEXT_DOCUMENT_RANGE_FORMATTING
        set_cursor(editor, block_position(editor, 1), anchor=0)

    with record_requests(editor) as requests:
        editor.format_document_or_range()
        editor._process_server_requests()

    assert [sent for sent, _ in requests] == [
        lsp.TEXT_DOCUMENT_DID_CHANGE,
        method,
    ]

    # The commit timer firing now must not cancel the formatting.
    editor._commit_pending_edit()
    assert editor.formatting_in_progress


def test_set_text_sends_text_with_its_own_eol(qtbot):
    # An empty document has no EOL chars to detect, so it can hold an EOL
    # different from the text set next. The server must end up with that
    # text's EOL chars, not the previous ones.
    editor = create_lsp_editor(qtbot, "")
    editor.eol_chars = "\r"

    editor.set_text("a = 1\nb = 2\n")
    changes = sent_document_changes(editor)

    last_change = changes[-1].content_changes[-1]
    assert getattr(last_change, "range", None) is None
    assert last_change.text == "a = 1\nb = 2\n"


def test_eol_change_resends_document(qtbot):
    editor = create_lsp_editor(qtbot, "a = 1\nb = 2\n")
    editor.eol_chars = "\n"
    set_cursor(editor, block_position(editor, 1, len("b = 2")))
    type_chars(editor, qtbot, "3")

    editor.set_eol_chars(eol_chars="\r\n")
    changes = sent_document_changes(editor)

    versions = [params.text_document.version for params in changes]
    assert versions == sorted(set(versions))

    last_change = changes[-1].content_changes[-1]
    assert getattr(last_change, "range", None) is None
    assert last_change.text == "a = 1\r\nb = 23\r\n"


def test_text_without_line_break_gets_os_eol(qtbot):
    editor = create_lsp_editor(qtbot, "")
    editor.eol_chars = None
    editor.set_text("")
    assert editor.eol_chars == os.linesep

    editor.set_text("a = 1\r\n")
    assert editor.eol_chars == "\r\n"
    assert editor.document().isModified()


UNDO_TEXT = "import os\n\ndef f(x):\n    return x\n"
UNDO_KEYS = {
    "tab": Qt.Key_Tab,
    "enter": Qt.Key_Return,
    "back": Qt.Key_Backspace,
    "left": Qt.Key_Left,
}


def press_keys(editor, qtbot, keys):
    """Press the named keys, type any other text and record every text.

    ``"pause"`` ends the undo block like a pause in the typing does.
    """
    texts = [editor.toPlainText()]
    for key in keys:
        if key == "pause":
            editor._commit_pending_edit()
        elif key in UNDO_KEYS:
            qtbot.keyClick(editor, UNDO_KEYS[key])
        else:
            for char in key:
                qtbot.keyClick(editor, char)
                texts.append(editor.toPlainText())

        texts.append(editor.toPlainText())

    return texts


def check_undo_and_redo(editor, original, texts):
    """Check that undo and redo only show texts that were typed."""
    editor._commit_pending_edit()

    undone = 0
    while editor.undo_stack.can_undo():
        editor.undo()
        undone += 1
        assert editor.toPlainText() in texts

    assert editor.toPlainText() == original

    for _ in range(undone):
        editor.redo()
        assert editor.toPlainText() in texts

    assert editor.toPlainText() == texts[-1]


@pytest.mark.parametrize(
    "keys",
    [
        ["left", "tab", "enter", "tab", "back", "back"],
        ["tab", "tab", "back", "abc def"],
    ],
)
def test_undo_and_redo_restore_texts_that_were_typed(codeeditor, qtbot, keys):
    editor = codeeditor
    editor.set_text(UNDO_TEXT)
    editor.moveCursor(QTextCursor.End)
    texts = press_keys(editor, qtbot, keys)
    check_undo_and_redo(editor, UNDO_TEXT, texts)


def test_undo_and_redo_after_retyping_an_indented_line(codeeditor, qtbot):
    original = (
        "class Languages:\n"
        "    def get(self, languages):\n"
        "        return languages\n"
        "\n"
        "    @classmethod\n"
        "    def find(cls):\n"
        "        pass\n"
    )
    editor = codeeditor
    editor.set_text(original)
    set_cursor(editor, original.index("\n\n"))

    back = ["back"]
    keys = [
        "enter", "SEL", *back * 3, "tab", *back * 3, "enter", "tab",
        "SELF.TE", *back * 7, "self.testing", "pause",
        *back * 11, "elf.a", "back", "language", "pause",
        *back * 8, "frp,", *back * 5, "f", "back", "/", "back", ".from",
        "pause",
        *back * 6, "f.f", *back * 2, ".from",
    ]
    texts = press_keys(editor, qtbot, keys)
    assert texts[-1].split("\n")[3] == "        self.from"
    check_undo_and_redo(editor, original, texts)


def test_apply_edit_raises_when_the_removed_text_differs(qtbot):
    editor = create_lsp_editor(qtbot, "abcdef")
    state = CursorState.from_editor(editor)
    edit = EditBlock(
        before=state,
        deltas=[
            TextDelta(
                position=0, line=0, col=0, inserted_text=UTF16String("X")
            ),
            TextDelta(
                position=3, line=0, col=3, removed_text=UTF16String("zz")
            ),
        ],
        after=state,
    )

    with pytest.raises(EditMismatchError, match="the text there is 'cd'"):
        with editor.suspend_undo_recording():
            editor.apply_edit(edit)

    # The delta applied before the wrong one is taken back.
    assert editor.toPlainText() == "abcdef"


def test_apply_edit_raises_when_the_removed_text_is_past_the_end(qtbot):
    editor = create_lsp_editor(qtbot, "abc")
    state = CursorState.from_editor(editor)
    edit = EditBlock(
        before=state,
        deltas=[
            TextDelta(
                position=2, line=0, col=2, removed_text=UTF16String("cd")
            ),
        ],
        after=state,
    )

    with pytest.raises(EditMismatchError, match="the text ends at 3"):
        with editor.suspend_undo_recording():
            editor.apply_edit(edit)

    assert editor.toPlainText() == "abc"


def test_undo_that_does_not_fit_the_text_changes_nothing(qtbot):
    editor = create_lsp_editor(qtbot, "abc")
    state = CursorState.from_editor(editor)

    # The block says that "zz" was typed at the start of the text.
    editor.undo_stack.push(
        EditBlock(
            before=state,
            deltas=[
                TextDelta(
                    position=0, line=0, col=0, inserted_text=UTF16String("zz")
                ),
            ],
            after=state,
        )
    )

    with pytest.raises(EditMismatchError, match="the text there is 'ab'"):
        editor.undo()

    assert editor.toPlainText() == "abc"
    assert editor.undo_stack.can_undo()
    assert not editor.undo_stack.can_redo()
    assert not editor.is_undoing
    assert not editor.skip_rstrip
