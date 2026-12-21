# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for code formatting using CodeEditor instances."""

# Third party imports
from lsprotocol import types as lsp
import pytest
from qtpy.QtGui import QTextCursor

# Local imports
from spyder.config.manager import CONF
from spyder.plugins.editor.widgets.codeeditor.tests.conftest import (
    autopep8,
    black,
    get_formatter_values,
    ruff,
    set_formatter,
)


# ---- Tests
@pytest.mark.order(1)
@pytest.mark.parametrize('formatter', [autopep8, black, ruff])
@pytest.mark.parametrize('newline', ['\r\n', '\r', '\n'])
def test_document_formatting(formatter, newline, completions_codeeditor,
                             qtbot):
    """Validate text autoformatting via autopep8, black or ruff."""
    code_editor, completion_plugin = completions_codeeditor
    text, expected = get_formatter_values(formatter, newline)

    # Set formatter
    set_formatter(formatter)
    completion_plugin.after_configuration_update([])
    qtbot.wait(2000)

    # Set text in editor
    with qtbot.waitSignal(
        code_editor.completions_response_signal, timeout=30000
    ):
        code_editor.set_text(text)

    # Assert eols are the expected ones
    assert code_editor.get_line_separator() == newline

    # Perform formatting
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        code_editor.format_document()

    # Wait for text to be formatted
    qtbot.wait(2000)

    assert code_editor.get_text_with_eol() == expected


@pytest.mark.order(1)
@pytest.mark.parametrize("formatter", [autopep8, black, ruff])
@pytest.mark.parametrize('newline', ['\r\n', '\r', '\n'])
def test_document_range_formatting(formatter, newline, completions_codeeditor,
                                   qtbot):
    """Validate text range autoformatting."""
    code_editor, completion_plugin = completions_codeeditor
    text, expected = get_formatter_values(formatter, newline, range_fmt=True)

    # Set formatter
    set_formatter(formatter)
    completion_plugin.after_configuration_update([])
    qtbot.wait(2000)

    # Set text in editor
    with qtbot.waitSignal(
        code_editor.completions_response_signal, timeout=30000
    ):
        code_editor.set_text(text)

    # Assert eols are the expected ones
    assert code_editor.get_line_separator() == newline

    # Select region to format
    code_editor.go_to_line(12)
    cursor = code_editor.textCursor()
    start = code_editor.get_position_line_number(11, -1)
    end = code_editor.get_position_line_number(27, 0)
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.KeepAnchor)
    cursor.movePosition(QTextCursor.EndOfBlock,
                        QTextCursor.KeepAnchor)
    code_editor.setTextCursor(cursor)

    # Perform formatting
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        code_editor.format_document_range()

    # Wait to text to be formatted
    qtbot.wait(2000)
    assert code_editor.get_text_with_eol() == expected


@pytest.mark.order(1)
@pytest.mark.parametrize('formatter', [autopep8, black, ruff])
def test_max_line_length(formatter, completions_codeeditor, qtbot):
    """Validate autoformatting with a different value of max_line_length."""
    code_editor, completion_plugin = completions_codeeditor
    text, expected = get_formatter_values(
        formatter, newline='\n', max_line=True)
    max_line_length = 20

    # Set formatter and max line length options
    set_formatter(formatter)
    CONF.set('editor', 'line_length', max_line_length)
    completion_plugin.after_configuration_update([])
    qtbot.wait(2000)

    # Set text in editor
    with qtbot.waitSignal(
        code_editor.completions_response_signal, timeout=30000
    ):
        code_editor.set_text(text)

    # Perform formatting
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        code_editor.format_document()

    # Wait for text to be formatted
    qtbot.wait(2000)

    assert code_editor.get_text_with_eol() == expected


@pytest.mark.order(1)
@pytest.mark.parametrize("formatter", [autopep8, black, ruff])
def test_document_formatting_without_final_newline(
    formatter, completions_codeeditor, qtbot
):
    """Format a text whose last line has no line break."""
    code_editor, completion_plugin = completions_codeeditor
    set_formatter(formatter)
    completion_plugin.after_configuration_update([])
    qtbot.wait(2000)

    with qtbot.waitSignal(
        code_editor.completions_response_signal, timeout=30000
    ):
        code_editor.set_text("a = 1\nb=2")

    with qtbot.waitSignal(
        code_editor.completions_response_signal, timeout=30000
    ):
        code_editor.format_document()
    qtbot.wait(2000)

    assert code_editor.get_text_with_eol() == "a = 1\nb = 2\n"


def text_edit(start, end, new_text):
    """LSP edit replacing the ``(line, character)`` range with ``new_text``."""
    return lsp.TextEdit(
        range=lsp.Range(
            start=lsp.Position(line=start[0], character=start[1]),
            end=lsp.Position(line=end[0], character=end[1]),
        ),
        new_text=new_text,
    )


@pytest.mark.parametrize(
    "text, edits, expected",
    [
        # The edits ruff sends for files without a final newline.
        ("a = 1\nb=2", [text_edit((1, 0), (1, 3), "b = 2\n")],
         "a = 1\nb = 2\n"),
        ("a=1\r\nb=2", [text_edit((0, 0), (1, 3), "a = 1\r\nb = 2\r\n")],
         "a = 1\r\nb = 2\r\n"),
        ("def f( x ):\n  return x\nf(1 )",
         [text_edit((0, 0), (2, 5), "def f(x):\n    return x\n\n\nf(1)\n")],
         "def f(x):\n    return x\n\n\nf(1)\n"),
        # Characters count UTF-16 code units, two for an emoji.
        ("😀=1\nb=2\n", [text_edit((1, 0), (2, 0), "b = 2\n")],
         "😀=1\nb = 2\n"),
        ("x = '😀'+y\n", [text_edit((0, 8), (0, 9), " + ")],
         "x = '😀' + y\n"),
        # Every range refers to the text before the edits.
        ("a=1\nb=2\nc=3\n",
         [text_edit((2, 0), (3, 0), "c = 3\n"),
          text_edit((0, 0), (1, 0), "a = 1\n")],
         "a = 1\nb=2\nc = 3\n"),
        # Inserts at one position keep the order of the edits.
        ("x\n", [text_edit((0, 0), (0, 0), "a"),
                 text_edit((0, 0), (0, 0), "b")],
         "abx\n"),
        # Positions past a line or past the text stand for their end.
        ("a=1\nb=2", [text_edit((0, 1), (0, 99), " = 1")], "a = 1\nb=2"),
        ("a=1\nb=2", [text_edit((1, 0), (5, 0), "b = 2\n")],
         "a=1\nb = 2\n"),
    ],
)
def test_apply_document_edits(codeeditor, text, edits, expected):
    """Apply the edits of a formatting response to the text."""
    codeeditor.set_text(text)

    codeeditor._apply_document_edits(edits)

    assert codeeditor.get_text_with_eol() == expected


def test_apply_document_edits_rejects_overlapping_ranges(codeeditor):
    """Edits whose ranges overlap leave the text as it is."""
    codeeditor.set_text("abcdef\n")
    edits = [
        text_edit((0, 0), (0, 4), "x"),
        text_edit((0, 2), (0, 6), "y"),
    ]

    with pytest.raises(ValueError, match="overlapping ranges"):
        codeeditor._apply_document_edits(edits)

    assert codeeditor.toPlainText() == "abcdef\n"


@pytest.mark.parametrize("typed_after_format", [False, True])
def test_apply_document_edits_is_one_undo_step(
    codeeditor, qtbot, typed_after_format
):
    """Text typed just before or after a format has its own undo step."""
    codeeditor.set_text("a=1\n")
    codeeditor.clear_undo_stack()
    codeeditor.moveCursor(QTextCursor.End)

    if typed_after_format:
        codeeditor._apply_document_edits(
            [text_edit((0, 0), (1, 0), "a = 1\n")]
        )
        qtbot.keyClicks(codeeditor, "b")
        expected = ["a = 1\n", "a=1\n"]
    else:
        qtbot.keyClicks(codeeditor, "b")
        codeeditor._apply_document_edits(
            [text_edit((0, 0), (1, 1), "a = 1\nb\n")]
        )
        expected = ["a=1\nb", "a=1\n"]
    codeeditor._commit_pending_edit()

    texts = []
    while codeeditor.undo_stack.can_undo():
        codeeditor.undo()
        texts.append(codeeditor.toPlainText())

    assert texts == expected


def test_apply_document_edits_changes_only_edited_ranges(codeeditor):
    """The document changes only inside the ranges of the edits."""
    codeeditor.set_text("a=1\nb=2\nc=3\n")
    changes = []
    codeeditor.document().contentsChange.connect(
        lambda *change: changes.append(change)
    )

    codeeditor._apply_document_edits(
        [
            text_edit((0, 0), (1, 0), "a = 1\n"),
            text_edit((2, 0), (3, 0), "c = 3\n"),
        ]
    )

    assert codeeditor.toPlainText() == "a = 1\nb=2\nc = 3\n"
    # (position, removed, added), from the last edit to the first.
    assert changes == [(8, 4, 6), (0, 4, 6)]


def test_apply_document_edits_undo_redo_several_edits(codeeditor):
    """Several edits of one format are undone and redone together."""
    codeeditor.set_text("a=1\nb=2\nc=3\n")
    codeeditor.clear_undo_stack()

    codeeditor._apply_document_edits(
        [
            text_edit((2, 0), (2, 3), "c = 3"),
            text_edit((0, 1), (0, 2), " = "),
            text_edit((1, 3), (2, 0), "\n\n"),
        ]
    )
    codeeditor._commit_pending_edit()
    formatted = "a = 1\nb=2\n\nc = 3\n"
    assert codeeditor.toPlainText() == formatted

    codeeditor.undo()
    assert codeeditor.toPlainText() == "a=1\nb=2\nc=3\n"
    assert not codeeditor.undo_stack.can_undo()

    codeeditor.redo()
    assert codeeditor.toPlainText() == formatted
