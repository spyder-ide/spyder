# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the coloring of the code typed at the prompts of a console."""

# Standard library imports
import threading

# Third party imports
import pytest
from qtpy.QtGui import QTextCursor
from qtpy.QtWidgets import QTextEdit, QWidget

# Local imports
from spyder.plugins.ipythonconsole.utils.highlighter import (
    ConsoleHighlighter,
)
from spyder.api.highlighting.highlighter import make_text_formats
from spyder.api.highlighting.session import SYNTAX_EXECUTOR
from spyder.utils.test import (
    compose_text,
    get_format_spans,
    get_underlined_ranges,
    wait_for_formats,
)
from spyder.utils.theme_manager import THEME_MANAGER


class Frontend(QWidget):
    """The part of a console widget that the highlighter reads."""

    other_output_prefix = "[remote] "

    def __init__(self):
        super().__init__()
        self._control = QTextEdit(self)


@pytest.fixture
def console(qtbot):
    frontend = Frontend()
    qtbot.addWidget(frontend)
    highlighter = ConsoleHighlighter(frontend, "Spyder")
    yield frontend._control, highlighter
    highlighter.close()


def append(control, text):
    cursor = control.textCursor()
    cursor.movePosition(QTextCursor.End)
    cursor.insertText(text)


def spans(control, line):
    block = control.document().findBlockByNumber(line)
    formats = make_text_formats(THEME_MANAGER.get_color_scheme("Spyder"))
    return get_format_spans(block, formats)


def test_code_after_the_prompts_is_colored(console, qtbot):
    control, highlighter = console
    append(control, "banner = 1\n\nIn [1]: ")
    highlighter.highlighting_on = True

    append(control, "x = '''a")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 0) == []
    assert spans(control, 2) == [(10, 1, "operator"), (12, 4, "string")]

    # The string goes on in the continuation line.
    append(control, "\n   ...: b''' + 1")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 2) == [(10, 1, "operator"), (12, 4, "string")]
    assert spans(control, 3) == [
        (8, 4, "string"),
        (13, 1, "operator"),
        (15, 1, "number"),
    ]


def test_output_printed_before_a_prompt_has_no_colors(console, qtbot):
    control, highlighter = console
    append(control, "In [1]: ")
    highlighter.highlighting_on = True
    append(control, "x = 'abc'  # c")
    wait_for_formats(qtbot, highlighter)
    expected = [(10, 1, "operator"), (12, 5, "string"), (19, 3, "comment")]
    assert spans(control, 0) == expected

    # qtconsole writes the output of the kernel before the prompt.
    cursor = control.textCursor()
    cursor.setPosition(0)
    cursor.insertText("a long line of output = 'abc'\n")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 0) == []
    assert spans(control, 1) == expected


def test_formats_of_composed_text_and_after_it(console, qtbot):
    control, highlighter = console
    append(control, "In [1]: ")
    highlighter.highlighting_on = True
    append(control, "x = 'abc'  # c")
    wait_for_formats(qtbot, highlighter)
    block = control.document().firstBlock()
    expected = [(10, 1, "operator"), (12, 5, "string"), (19, 3, "comment")]
    assert spans(control, 0) == expected

    cursor = control.textCursor()
    cursor.setPosition(8)
    control.setTextCursor(cursor)
    compose_text(control, "nihao")
    wait_for_formats(qtbot, highlighter)
    assert block.layout().preeditAreaText() == "nihao"
    assert spans(control, 0) == [
        (15, 1, "operator"),
        (17, 5, "string"),
        (24, 3, "comment"),
    ]
    assert get_underlined_ranges(block) == [(8, 5)]

    compose_text(control, "")
    wait_for_formats(qtbot, highlighter)
    assert get_underlined_ranges(block) == []
    assert spans(control, 0) == expected


def test_only_code_typed_while_highlighting_is_on_is_colored(console, qtbot):
    control, highlighter = console
    append(control, "In [1]: x = 1")
    qtbot.wait(50)
    assert spans(control, 0) == []

    # Output that looks like code is not a cell.
    highlighter.highlighting_on = True
    append(control, "\ny = 2\nIn [2]: z = 3")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 0) == []
    assert spans(control, 1) == []
    assert spans(control, 2) == [(10, 1, "operator"), (12, 1, "number")]


def test_code_run_right_after_it_is_typed_is_colored(console, qtbot):
    control, highlighter = console
    append(control, "In [1]: ")
    highlighter.highlighting_on = True
    append(control, "x = 1")

    # The console writes below the cell before the tokens arrive.
    highlighter.highlighting_on = False
    append(control, "\nOut[1]: 1\n")
    cursor = QTextCursor(control.document())
    cursor.insertText("earlier output\n")

    wait_for_formats(qtbot, highlighter)
    assert spans(control, 1) == [(10, 1, "operator"), (12, 1, "number")]
    assert spans(control, 2) == []


def test_tokens_of_a_text_that_changed_are_not_written(console, qtbot):
    control, highlighter = console
    append(control, "In [1]: ")
    highlighter.highlighting_on = True

    # The syntax thread is held until the text changes again.
    release = threading.Event()
    for _ in range(SYNTAX_EXECUTOR._max_workers):
        SYNTAX_EXECUTOR.submit(release.wait)
    append(control, "x = 1")
    qtbot.wait(50)

    # This change is not announced to the highlighter.
    highlighter.highlighting_on = False
    append(control, "23")
    release.set()
    qtbot.wait(100)
    assert spans(control, 0) == []

    highlighter.rehighlightBlock(control.document().firstBlock())
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 0) == [(10, 1, "operator"), (12, 3, "number")]


def test_cell_is_colored_again_after_its_prompt_changes(console, qtbot):
    control, highlighter = console
    append(control, "In [9]: ")
    highlighter.highlighting_on = True
    append(control, "x = 1\n   ...: y")
    wait_for_formats(qtbot, highlighter)
    highlighter.highlighting_on = False

    cursor = QTextCursor(control.document())
    cursor.setPosition(4)
    cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, 1)
    cursor.insertText("10")
    highlighter.rehighlightBlock(cursor.block())
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 0) == [(11, 1, "operator"), (13, 1, "number")]


def test_debugger_prompts_and_magics(console, qtbot):
    control, highlighter = console
    append(control, "((IPdb [2])): ")
    highlighter.highlighting_on = True
    append(control, "%timeit f(1)")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 0)[0] == (14, 7, "magic")

    append(control, "\n[remote] In [3]: !ls")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 1) == [(17, 3, "magic")]


def test_other_languages(console, qtbot):
    control, highlighter = console
    append(control, "In [1]: ")
    highlighter.highlighting_on = True
    highlighter.set_language("json")
    append(control, "[1]")
    wait_for_formats(qtbot, highlighter)
    assert (9, 1, "number") in spans(control, 0)

    # Text in a language without a grammar is not colored.
    highlighter.set_language("no such language")
    append(control, "\nIn [2]: [1]")
    wait_for_formats(qtbot, highlighter)
    assert spans(control, 1) == []


def test_prompts_are_removed_from_lines(console):
    _, highlighter = console
    for line, code in [
        ("In [12]: x = 1", "x = 1"),
        ("    ...: y", "y"),
        ("[remote] In [1]: x", "x"),
        ("(IPdb [3]): next", "next"),
        ("Out[12]: 1", "Out[12]: 1"),
        ("   ", "   "),
        ("", ""),
    ]:
        assert highlighter.transform_ipy_prompt(line) == code

    assert highlighter.transform_classic_prompt(">>> x = 1") == "x = 1"
    assert highlighter.transform_classic_prompt("... y") == "y"
    assert highlighter.transform_classic_prompt("x = 1") == "x = 1"
