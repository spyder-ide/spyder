# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for editor decorations."""

# Third party imports
import os
import os.path as osp
import random
from unittest.mock import patch

from flaky import flaky
import pytest
from qtpy import QT_VERSION
from qtpy.QtCore import Qt
from qtpy.QtGui import QFont, QTextCursor

# Local imports
from spyder.config.base import running_in_ci
from spyder.plugins.editor.widgets.base import TextEditBaseWidget
from spyder.plugins.editor.widgets.codeeditor import (
    CodeEditor, codeeditor as codeeditor_module
)


HERE = osp.dirname(osp.realpath(__file__))
PARENT = osp.dirname(HERE)


def test_decorations(codeeditor, qtbot):
    """Test decorations."""
    editor = codeeditor

    # Set random size
    editor.resize(640, random.randint(200, 500))

    # Set cell of different length.
    base_function = (
        "def some_function():\n"
        "    some_variable = 1\n"
        "    some_variable += 2\n"
        "    return some_variable\n\n"
    )

    text = ''
    for __ in range(100):
        base_text = base_function * random.randint(2, 8) + "# %%\n"
        text = text + base_text

    editor.set_text(text)

    # Move cursor over 'some_variable'
    editor.go_to_line(2)
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.Right, n=5)
    editor.setTextCursor(cursor)

    # Assert number of decorations is the one we expect.
    qtbot.wait(3000)
    decorations = editor.decorations._sorted_decorations()

    first, last = editor.get_buffer_block_numbers()
    lines = text.split('\n')[first:last + 1]
    assert len(decorations) == 2 + '\n'.join(lines).count('some_variable')
    assert len(editor.occurrences) == text.count('some_variable')

    # Assert that selection 0 is current cell
    assert decorations[0].kind == 'current_cell'

    # Assert that selection 1 is current_line
    assert decorations[1].kind == 'current_line'

    # Assert the other decorations are occurrences
    assert all([d.kind == 'occurrences' for d in decorations[2:5]])

    # Assert all other decorations are some_variable
    selected_texts = [d.cursor.selectedText() for d in decorations]
    assert set(selected_texts[2:]) == set(['some_variable'])

    # Assert painted extra selections are much smaller.
    max_decorations = last - first
    assert len(editor.extraSelections()) < max_decorations

    # Clear decorations to be sure they are painted again below.
    editor.decorations.clear()
    editor.decorations._update()
    assert editor.decorations._sorted_decorations() == []

    # Move to a random place in the file and wait until decorations are
    # updated.
    line_number = random.randint(100, editor.blockCount())
    editor.go_to_line(line_number)
    qtbot.wait(editor.UPDATE_DECORATIONS_TIMEOUT + 100)

    # Assert a new cell is painted
    decorations = editor.decorations._sorted_decorations()
    assert decorations[0].kind == 'current_cell'


@flaky(max_runs=10)
@pytest.mark.skipif(
    QT_VERSION.startswith("6"),
    reason="Fails with Qt 6 (extra call after key-driven scrolling because "
           "scrollbar valueChanged is now emitted for it, see QTBUG-25365)"
)
@pytest.mark.skipif(
    os.name == 'nt' and running_in_ci(),
    reason="Race condition(?) with update timer"
)
def test_update_decorations_when_scrolling(qtbot):
    """
    Test how many calls we're doing to update decorations when
    scrolling.
    """
    # NOTE: Here we need to use `patch` from unittest.mock, instead of the
    # mocker fixture, to have the same results when running the test
    # alone and with the other tests in this file.

    patched_object = ('spyder.plugins.editor.utils.decoration.'
                      'TextDecorationsManager._update')

    with patch(patched_object) as _update:
        # NOTE: We can't use a fixture to build a CodeEditor instance here
        # because the testing results are not consistent.
        editor = CodeEditor(parent=None)
        editor.setup_editor(
            language='Python',
            color_scheme='spyder_themes.spyder/dark',
            font=QFont("Monospace", 10),
        )
        editor.resize(640, 480)
        editor.show()
        qtbot.addWidget(editor)

        # If there's no waiting after CodeEditor is created, there shouldn't
        # be a call to _update.
        assert _update.call_count == 0

        with open(osp.join(PARENT, 'codeeditor.py'), 'r', encoding='utf-8') as f:
            text = f.read()
        editor.set_text(text)

        # If there's no waiting after setting text, there shouldn't be a
        # call to _update either.
        assert _update.call_count == 0

        # Simulate scrolling
        scrollbar = editor.verticalScrollBar()
        for i in range(6):
            scrollbar.setValue(i * 70)
            qtbot.wait(100)

        # A new call is done here due to _cursor_position_changed being
        # called, which in turn calls highlight_current_cell and
        # highlight_current_line
        assert _update.call_count == 1

        # Wait for decorations to update
        qtbot.wait(editor.UPDATE_DECORATIONS_TIMEOUT + 100)

        # Assert a new call to _update was done
        assert _update.call_count == 2

        # Simulate grabbing and moving the scrollbar with the mouse
        scrollbar = editor.verticalScrollBar()
        value = scrollbar.value()
        for __ in range(400):
            scrollbar.setValue(value + 1)
            value = scrollbar.value()

        # No calls should be done after this.
        assert _update.call_count == 2

        # Wait for decorations to update
        qtbot.wait(editor.UPDATE_DECORATIONS_TIMEOUT + 100)

        # Assert a new call to _update was done
        assert _update.call_count == 3

        # Move to the last visible line
        _, last = editor.get_visible_block_numbers()
        editor.go_to_line(last)

        # Simulate continuously pressing the down arrow key.
        for __ in range(200):
            qtbot.keyPress(editor, Qt.Key_Down)

        # Only one call to _update should be done, after releasing the key.
        qtbot.wait(editor.UPDATE_DECORATIONS_TIMEOUT + 100)
        assert _update.call_count == 5

        # Simulate continuously pressing the up arrow key.
        for __ in range(200):
            qtbot.keyPress(editor, Qt.Key_Up)

        # Only one call to _update should be done, after releasing the key.
        qtbot.wait(editor.UPDATE_DECORATIONS_TIMEOUT + 100)
        assert _update.call_count == 6


def get_visible_highlights(editor, kind):
    """Get the text and line of the matches that are highlighted in view."""
    editor.decorations._update()
    first, last = editor.get_visible_block_numbers()
    highlights = []
    for decoration in editor.extraSelections():
        cursor = decoration.cursor
        line = cursor.blockNumber()
        if (
            decoration.format.background().color()
            == getattr(editor, kind)
            and first <= line <= last
        ):
            highlights.append((line, cursor.selectedText()))

    return sorted(highlights)


def get_visible_lines_with(editor, word):
    """Get the visible lines with a word, in the form of the highlights."""
    first, last = editor.get_visible_block_numbers()
    lines = editor.toPlainText().split("\n")
    return [
        (line, word)
        for line in range(first, last + 1)
        if word in lines[line].split()
    ]


def test_found_results_are_decorated_near_the_view(codeeditor):
    """All matches are counted and only those near the view are decorated."""
    editor = codeeditor
    editor.set_text("😀 spam eggs\nfoo\n" * 1000)

    editor.highlight_found_results("spam")
    assert len(editor.found_results) == 1000
    assert editor.get_number_matches("spam") == 1000
    assert len(editor.get_extra_selections("find")) < 100

    # The highlights follow the view.
    for line in (1, 900, 2000, 400):
        editor.go_to_line(line)
        expected = get_visible_lines_with(editor, "spam")
        assert expected
        assert (
            get_visible_highlights(editor, "found_results_color") == expected
        )

    # And the edits.
    editor.go_to_line(400)
    editor.textCursor().insertText("spam 😀\n\nspam ")
    assert len(editor.found_results) == 1002
    expected = get_visible_lines_with(editor, "spam")
    assert get_visible_highlights(editor, "found_results_color") == expected

    editor.clear_found_results()
    assert get_visible_highlights(editor, "found_results_color") == []


def test_occurrences_are_decorated_near_the_view(codeeditor):
    """All occurrences are flagged and those near the view are decorated."""
    editor = codeeditor
    editor.set_text("spam = eggs\nfoo\n" * 1000 + "once\n")

    editor.go_to_line(1)
    editor.mark_occurrences()
    assert [b.blockNumber() for b in editor.occurrences] == (
        list(range(0, 2000, 2))
    )
    assert len(editor.get_extra_selections("occurrences")) < 100

    for line in (900, 2000, 400):
        editor.go_to_line(line)
        expected = get_visible_lines_with(editor, "spam")
        assert expected
        assert get_visible_highlights(editor, "occurrence_color") == expected

    # A change that does not come from the keyboard keeps the highlights.
    cursor = editor.textCursor()
    cursor.insertText("\nspam \n\n")
    expected = get_visible_lines_with(editor, "spam")
    assert get_visible_highlights(editor, "occurrence_color") == expected
    editor.undo()
    expected = get_visible_lines_with(editor, "spam")
    assert get_visible_highlights(editor, "occurrence_color") == expected

    # A single occurrence has a flag and no highlight.
    editor.go_to_line(2001)
    editor.mark_occurrences()
    assert [b.blockNumber() for b in editor.occurrences] == [2000]
    assert get_visible_highlights(editor, "occurrence_color") == []


def test_highlights_of_a_split_follow_the_edits(codeeditor, qtbot):
    """Each split highlights its own search in the text that both edit."""
    editor = codeeditor
    editor.set_text("spam eggs\nfoo\n" * 200)
    split = CodeEditor(None)
    qtbot.addWidget(split)
    split.setup_editor(
        language='Python',
        color_scheme='spyder_themes.spyder/dark',
        font=QFont("Courier New", 10),
        cloned_from=editor,
    )
    split.resize(640, 300)
    split.show()

    split.go_to_line(300)
    split.highlight_found_results("spam")
    editor.go_to_line(1)
    editor.mark_occurrences()

    editor.textCursor().insertText("\n\n\n")
    split.textCursor().insertText("eggs spam\n")
    assert len(split.found_results) == 201
    for view, kind in (
        (split, "found_results_color"), (editor, "occurrence_color")
    ):
        expected = get_visible_lines_with(view, "spam")
        assert expected
        assert get_visible_highlights(view, kind) == expected

    assert get_visible_highlights(editor, "found_results_color") == []


def test_matches_are_counted_as_in_the_text(codeeditor):
    """
    The number of matches and the number of the current one are the same as in
    a search of the text for each of them.
    """
    editor = codeeditor
    rng = random.Random(0)
    pieces = ["ab", "Ab", "aa", "abab", " ", "\n", "é", "😀", "_", ".", "("]
    for _ in range(30):
        editor.set_text("".join(rng.choices(pieces, k=60)))
        cursor = editor.textCursor()
        end = editor.document().characterCount() - 1
        for pattern in ("ab", "a", "aa", "é", "😀", ".", "(", "^a", "a|b"):
            for case, word, regexp in [
                (bool(i & 1), bool(i & 2), bool(i & 4)) for i in range(8)
            ]:
                cursor.setPosition(rng.randint(1, end))
                editor.setTextCursor(cursor)
                options = dict(case=case, word=word, regexp=regexp)
                base = super(TextEditBaseWidget, editor)
                total = base.get_number_matches(pattern, **options)
                assert editor.get_number_matches(pattern, **options) == total

                before = editor.get_text('sof', cursor.position())
                number = base.get_number_matches(
                    pattern, source_text=before, **options
                )
                if before:
                    assert (
                        editor.get_match_number(pattern, **options) == number
                    )

                editor.highlight_found_results(pattern, **options)
                if total is not None:
                    assert len(editor.found_results) == total


def test_open_search_scans_the_text_once(codeeditor, mocker):
    """Highlights, count and match number of a text share one scan."""
    editor = codeeditor
    editor.set_text("spam\n" * 10)
    editor.go_to_line(3)
    find_spans = mocker.spy(codeeditor_module, "find_spans")

    editor.highlight_found_results("spam")
    assert editor.get_number_matches("spam") == 10
    assert editor.get_match_number("spam") == 2
    assert find_spans.call_count == 1

    # A search inside an edit block does not hide the edits after it.
    cursor = editor.textCursor()
    cursor.beginEditBlock()
    cursor.insertText("spam ")
    editor.get_number_matches("spam")
    cursor.insertText("spam ")
    cursor.endEditBlock()
    assert editor.get_number_matches("spam") == 12


if __name__ == "__main__":
    pytest.main()
