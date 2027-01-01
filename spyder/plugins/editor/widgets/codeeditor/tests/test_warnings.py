# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for editor codeanalysis warnings."""

# Stdlib imports
import sys

# Third party imports
from flaky import flaky
import pytest
from qtpy.QtCore import Qt

# Local imports
from spyder.config.manager import CONF
from spyder.utils.test import get_faded_text


TEXT = ("def some_function():\n"
        "    \n"  # W293 blank line with whitespace
        "    a = 1 # a comment\n"
        "\n"
        "    a += s\n"  # Undefined variable s
        "    return a\n"
        "undefined_function()")  # Undefined name 'undefined_function', W292


def current_warnings(editor):
    """
    Editor warnings as ``[message, line]`` pairs, keeping only the first
    line of each message. Ruff appends a ``help:`` paragraph to some
    messages.
    """
    return [
        [message.splitlines()[0], line]
        for message, line in editor.get_current_warnings()
    ]


@pytest.fixture
def completions_codeeditor_linting(request, qtbot, completions_codeeditor):
    editor, completion_plugin = completions_codeeditor
    # Style rules on top of ruff's defaults, like flake8 reported.
    CONF.set('language_services',
             ('providers', 'ruff', 'values', 'extend_select'),
             'E, W')

    # After this call the manager needs to be reinitialized
    completion_plugin.after_configuration_update([])
    qtbot.wait(2000)

    def teardown():
        CONF.set('language_services',
                 ('providers', 'ruff', 'values', 'extend_select'),
                 '')

        # After this call the manager needs to be reinitialized
        completion_plugin.after_configuration_update([])
        qtbot.wait(2000)

    request.addfinalizer(teardown)

    return editor, completion_plugin


@pytest.mark.order(2)
@flaky(max_runs=5)
def test_ignore_warnings(qtbot, completions_codeeditor_linting):
    """Test that the editor is ignoring some warnings."""
    editor, completion_plugin = completions_codeeditor_linting

    CONF.set('language_services',
             ('providers', 'ruff', 'values', 'ignore'),
             'W293')

    # After this call the manager needs to be reinitialized
    completion_plugin.after_configuration_update([])
    qtbot.wait(2500)

    # Set text in editor
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.set_text(TEXT)

    # Get current warnings
    qtbot.wait(2500)
    warnings = current_warnings(editor)

    expected = [["Could not find name `s`", 5],
                ["Undefined name `s`", 5],
                ["Could not find name `undefined_function`", 7],
                ["Undefined name `undefined_function`", 7],
                ["No newline at end of file", 7]]

    CONF.set('language_services',
             ('providers', 'ruff', 'values', 'ignore'),
             '')

    completion_plugin.after_configuration_update([])
    qtbot.wait(2500)

    assert warnings == expected


@pytest.mark.order(2)
@flaky(max_runs=5)
def test_adding_warnings(qtbot, completions_codeeditor_linting):
    """Test that warnings are saved in the editor blocks."""
    editor, _ = completions_codeeditor_linting

    # Set text in editor
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.set_text(TEXT)

    qtbot.wait(2000)
    block = editor.textCursor().block()
    line_count = editor.document().blockCount()

    warnings = []
    for i in range(line_count):
        data = block.userData()
        if data:
            for analysis in data.code_analysis:
                warnings.append((i+1, analysis[-1]))
        block = block.next()

    expected_warnings = {2: ['Blank line contains whitespace'],
                         5: ['Could not find name', 'Undefined name'],
                         7: ['Could not find name', 'Undefined name',
                             'No newline at end of file']}
    for i, warning in warnings:
        assert any([expected in warning for expected in expected_warnings[i]])


@pytest.mark.order(2)
@flaky(max_runs=5)
def test_move_warnings(qtbot, completions_codeeditor_linting):
    """Test that moving to next/previous warnings is working."""
    editor, _ = completions_codeeditor_linting


    # Set text in editor
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.set_text(TEXT)


    # Wait for linting info to arrive
    qtbot.wait(2000)

    # Move between warnings
    editor.go_to_next_warning()
    assert 2 == editor.get_cursor_line_number()

    editor.go_to_next_warning()
    assert 5 == editor.get_cursor_line_number()

    editor.go_to_next_warning()
    assert 7 == editor.get_cursor_line_number()

    # Test cycling behaviour
    editor.go_to_line(7)
    editor.go_to_next_warning()
    assert 2 == editor.get_cursor_line_number()

    editor.go_to_previous_warning()
    assert 7 == editor.get_cursor_line_number()


@pytest.mark.order(2)
@flaky(max_runs=5)
@pytest.mark.skipif(sys.platform == "darwin", reason="Fails sometimes on Mac")
def test_get_warnings(qtbot, completions_codeeditor_linting):
    """Test that the editor is returning the right list of warnings."""
    editor, _ = completions_codeeditor_linting

    # Set text in editor
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.set_text(TEXT)

    # Wait for linting info to arrive
    qtbot.wait(2000)

    # Get current warnings
    warnings = current_warnings(editor)

    expected = [["Blank line contains whitespace", 2],
                ["Could not find name `s`", 5],
                ["Undefined name `s`", 5],
                ["Could not find name `undefined_function`", 7],
                ["Undefined name `undefined_function`", 7],
                ["No newline at end of file", 7]]

    assert warnings == expected


@pytest.mark.order(2)
@flaky(max_runs=5)
@pytest.mark.skipif(sys.platform == "darwin", reason="Fails sometimes on Mac")
def test_update_warnings_after_delete_line(qtbot, completions_codeeditor_linting):
    """
    Test that code style warnings are correctly updated after deleting a line
    in the Editor.

    Regression test for spyder-ide/spyder#9299.
    """
    editor, _ = completions_codeeditor_linting
    
    # Set text in editor
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.set_text(TEXT)

    # Wait for linting info to arrive
    qtbot.wait(2000)

    # Delete the blank line that is causing the W293 warning on line 2.
    editor.go_to_line(2)
    editor.delete_line()

    # Wait for the lsp_response_signal.
    qtbot.waitSignal(editor.completions_response_signal, timeout=30000)

    # Assert that the W293 warning is gone.
    expected = [["Could not find name `s`", 4],
                ["Undefined name `s`", 4],
                ["Could not find name `undefined_function`", 6],
                ["Undefined name `undefined_function`", 6],
                ["No newline at end of file", 6]]

    assert current_warnings(editor) == expected


@pytest.mark.order(2)
@flaky(max_runs=5)
@pytest.mark.skipif(sys.platform == "darwin", reason="Fails sometimes on Mac")
def test_update_warnings_after_closequotes(qtbot, completions_codeeditor_linting):
    """
    Test that code errors are correctly updated after activating closequotes
    in the Editor.

    Regression test for spyder-ide/spyder#9323.
    """
    editor, _ = completions_codeeditor_linting

    # Pyrefly and ruff both report the error, with different messages
    expected = [
        ['Parse error: missing closing quote in string literal', 1],
        ['missing closing quote in string literal', 1],
        ['Parse error: unexpected EOF while parsing', 2],
        ['unexpected EOF while parsing', 2],
    ]

    # Notify changes.
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.textCursor().insertText("print('test)\n")

    # Wait for linting info to arrive
    qtbot.wait(2000)

    assert editor.get_current_warnings() == expected

    # Wait for the lsp_response_signal.
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        # Add a single quote to fix the error
        editor.move_cursor(-2)
        qtbot.keyPress(editor, Qt.Key_Apostrophe)
        assert editor.toPlainText() == "print('test')\n"

    # Assert that the error is gone.
    qtbot.wait(2000)
    expected = []
    assert editor.get_current_warnings() == expected


@pytest.mark.order(2)
@flaky(max_runs=5)
@pytest.mark.skipif(sys.platform == "darwin", reason="Fails sometimes on Mac")
def test_update_warnings_after_closebrackets(qtbot, completions_codeeditor_linting):
    """
    Test that code errors are correctly updated after activating closebrackets
    in the Editor.

    Regression test for spyder-ide/spyder#9323.
    """
    editor, _ = completions_codeeditor_linting

    expected = [
        ['Parse error: unexpected EOF while parsing', 2],
        ['unexpected EOF while parsing', 2],
    ]

    # Notify changes.
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.textCursor().insertText("print('test'\n")

    # Wait for linting info to arrive
    qtbot.wait(2000)

    assert editor.get_current_warnings() == expected

    # Wait for the lsp_response_signal.
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        # Add a bracket to fix the error
        editor.move_cursor(-1)
        qtbot.keyPress(editor, Qt.Key_ParenRight)
        assert editor.toPlainText() == "print('test')\n"

    # Assert that the error is gone.
    qtbot.wait(2000)
    expected = [] 

    assert editor.get_current_warnings() == expected


@pytest.mark.order(2)
@flaky(max_runs=5)
@pytest.mark.parametrize(
    'ignore_comment', ['#noqa', '# NOQA', '# analysis:ignore', '# no-work']
)
@pytest.mark.skipif(sys.platform == "darwin", reason="Fails sometimes on Mac")
def test_ignore_warnings_with_comments(
    qtbot, completions_codeeditor_linting, ignore_comment
):
    """
    Test that ignoring linting messages with inline comments works as
    expected.
    """
    editor, _ = completions_codeeditor_linting

    # Ruff may report more rules on these lines (B018 since 0.17), so only
    # the undefined names and the set of reported lines are checked.
    if ignore_comment == '# no-work':
        expected = [
            ['Could not find name `foo`', 1],
            ['Undefined name `foo`', 1],
            ['Could not find name `bar`', 2],
            ['Undefined name `bar`', 2],
        ]
        expected_lines = {1, 2}
    else:
        expected = [['Could not find name `bar`', 2],
                    ['Undefined name `bar`', 2]]
        expected_lines = {2}

    # Notify changes.
    with qtbot.waitSignal(editor.completions_response_signal, timeout=30000):
        editor.textCursor().insertText(
            f"foo {ignore_comment}\n"
            "bar\n"
        )

    # Wait for linting info to arrive
    qtbot.wait(2000)

    warnings = current_warnings(editor)
    assert all(warning in warnings for warning in expected)
    assert {line for _, line in warnings} == expected_lines


def test_diagnostic_past_last_line_is_dropped(qtbot, codeeditor):
    """A diagnostic on a line the document does not have leaves no data behind.

    Servers answer for the version they last saw, which can have more lines
    than the current text. Under PySide, attaching data to the invalid block
    such a line yields would pin the data and the editor forever.
    """
    import gc

    from lsprotocol import types as lsp

    from spyder.plugins.editor.utils.editor import BlockUserData

    codeeditor.set_text("aaa")
    assert codeeditor.blockCount() == 1

    def data_for_editor():
        gc.collect()
        return [
            obj for obj in gc.get_objects()
            if isinstance(obj, BlockUserData) and obj.editor is codeeditor
        ]

    attached_before = len(list(codeeditor.blockuserdata_list()))
    diagnostic = lsp.Diagnostic(
        range=lsp.Range(
            start=lsp.Position(line=1, character=0),
            end=lsp.Position(line=1, character=3),
        ),
        message="stale",
        severity=lsp.DiagnosticSeverity.Warning,
        source="test",
    )
    codeeditor.process_code_analysis([diagnostic])
    qtbot.waitUntil(
        lambda: not codeeditor.update_diagnostics_thread.isRunning(),
        timeout=5000,
    )

    assert len(list(codeeditor.blockuserdata_list())) == attached_before
    assert len(data_for_editor()) == attached_before
    assert codeeditor.get_current_warnings() == []


def test_new_diagnostics_clear_only_the_marked_lines(qtbot, codeeditor):
    """The old markers go away without walking every line of the text."""
    from lsprotocol import types as lsp

    def diagnostic_on(line):
        return lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=line, character=0),
                end=lsp.Position(line=line, character=1),
            ),
            message=f"line {line}",
            severity=lsp.DiagnosticSeverity.Warning,
            source="test",
        )

    def analyze(diagnostics):
        codeeditor.process_code_analysis(diagnostics)
        qtbot.waitUntil(
            lambda: not codeeditor.update_diagnostics_thread.isRunning(),
            timeout=5000,
        )

    def marked_lines():
        document = codeeditor.document()
        blocks = (document.findBlockByNumber(n) for n in range(51))
        return [
            block.blockNumber()
            for block in blocks
            if block.userData() and block.userData().code_analysis
        ]

    codeeditor.set_text("x = 1\n" * 50)
    analyze([diagnostic_on(3), diagnostic_on(7)])
    assert marked_lines() == [3, 7]

    walks = []
    blockuserdata_list = codeeditor.blockuserdata_list
    codeeditor.blockuserdata_list = lambda: (
        walks.append(1) or blockuserdata_list()
    )
    analyze([diagnostic_on(10)])

    assert marked_lines() == [10]
    assert walks == []


def test_new_split_underlines_the_diagnostics_it_shows(qtbot, codeeditor):
    """A clone underlines without waiting for the diagnostics to change."""
    from lsprotocol import types as lsp
    from qtpy.QtGui import QFont

    from spyder.plugins.editor.widgets.codeeditor import CodeEditor

    codeeditor.set_text("x = 1\n" * 5)
    codeeditor.process_code_analysis([
        lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=2, character=0),
                end=lsp.Position(line=2, character=1),
            ),
            message="warning",
            severity=lsp.DiagnosticSeverity.Warning,
            source="test",
        )
    ])
    qtbot.waitUntil(
        lambda: bool(codeeditor.get_extra_selections("code_analysis_underline")),
        timeout=5000,
    )

    clone = CodeEditor(None)
    qtbot.addWidget(clone)
    clone.setup_editor(
        language="Python",
        font=QFont("Courier New", 10),
        cloned_from=codeeditor,
    )
    clone.resize(640, 480)
    clone.show()

    qtbot.waitUntil(
        lambda: bool(clone.get_extra_selections("code_analysis_underline")),
        timeout=3000,
    )


def warning_on(line):
    from lsprotocol import types as lsp

    return lsp.Diagnostic(
        range=lsp.Range(
            start=lsp.Position(line=line, character=0),
            end=lsp.Position(line=line, character=1),
        ),
        message=f"line {line}",
        severity=lsp.DiagnosticSeverity.Warning,
        source="test",
    )


def wait_for_diagnostics(qtbot, editor):
    qtbot.waitUntil(
        lambda: not editor.update_diagnostics_thread.isRunning(),
        timeout=5000,
    )


def list_marked_lines(editor):
    return [
        number
        for number in range(editor.blockCount())
        if (data := editor.document().findBlockByNumber(number).userData())
        and data.code_analysis
    ]


def test_format_keeps_the_diagnostics_of_its_lines(qtbot, codeeditor):
    """Servers do not publish diagnostics again when they did not change."""
    from lsprotocol import types as lsp

    codeeditor.set_text("x=1\ny = 2\n")
    codeeditor.process_code_analysis([warning_on(0)])
    wait_for_diagnostics(qtbot, codeeditor)

    codeeditor._apply_document_edits([
        lsp.TextEdit(
            range=lsp.Range(
                start=lsp.Position(line=0, character=0),
                end=lsp.Position(line=1, character=0),
            ),
            new_text="x = 1\n",
        )
    ])
    wait_for_diagnostics(qtbot, codeeditor)

    assert list_marked_lines(codeeditor) == [0]


def test_new_text_keeps_the_diagnostics(qtbot, codeeditor):
    """A reload from disk keeps the marks the servers do not publish again."""
    codeeditor.set_text("x = 1\ny = 2\n")
    codeeditor.process_code_analysis([warning_on(1)])
    wait_for_diagnostics(qtbot, codeeditor)

    codeeditor.set_text("x = 1\ny = 2\n")
    wait_for_diagnostics(qtbot, codeeditor)

    assert list_marked_lines(codeeditor) == [1]


def list_underlined_lines(editor):
    """First and last line of each underlined diagnostic."""
    document = editor.document()
    return [
        (
            document.findBlock(selection.cursor.selectionStart()).blockNumber(),
            document.findBlock(selection.cursor.selectionEnd()).blockNumber(),
        )
        for selection in editor.get_extra_selections("code_analysis_underline")
    ]


def test_underline_processes_only_the_visible_diagnostics(
    qtbot, codeeditor, mocker
):
    n_lines = 2000
    codeeditor.set_text("x = 1\n" * n_lines)
    codeeditor.process_code_analysis([warning_on(i) for i in range(n_lines)])
    wait_for_diagnostics(qtbot, codeeditor)
    codeeditor.go_to_line(1000)
    first, last = codeeditor.get_buffer_block_numbers()

    process = mocker.spy(codeeditor, "is_ipython")
    codeeditor.underline_errors()

    lines = range(first, last + 1)
    assert list_underlined_lines(codeeditor) == [(i, i) for i in lines]
    assert process.call_count == len(lines)


def test_underline_diagnostics_that_start_above_the_view(qtbot, codeeditor):
    codeeditor.set_text("x = 1\n" * 2000)
    ending_above, reaching_view, covering_view = [
        warning_on(line) for line in (10, 20, 30)
    ]
    ending_above.range.end.line = 100
    reaching_view.range.end.line = 1000
    covering_view.range.end.line = 1900
    codeeditor.process_code_analysis(
        [ending_above, reaching_view, covering_view]
    )
    wait_for_diagnostics(qtbot, codeeditor)

    codeeditor.go_to_line(1000)
    codeeditor.underline_errors()

    assert list_underlined_lines(codeeditor) == [(20, 1000), (30, 1900)]


def unnecessary_on(line, severity):
    from lsprotocol import types as lsp

    diagnostic = warning_on(line)
    diagnostic.range.end.character = 5
    diagnostic.severity = severity
    diagnostic.tags = [lsp.DiagnosticTag.Unnecessary]
    return diagnostic


def list_faded_lines(editor):
    document = editor.document()
    return [
        number
        for number in range(editor.blockCount())
        if get_faded_text(document.findBlockByNumber(number))
    ]


@pytest.mark.parametrize("underline", [True, False])
def test_unnecessary_code_is_faded(qtbot, codeeditor, underline):
    """Only hints lose the underline, as the fading says the same."""
    from lsprotocol import types as lsp

    codeeditor.set_underline_errors_enabled(underline)
    codeeditor.set_text("x = 1\n" * 3 + "x = 1  # noqa\n")
    codeeditor.process_code_analysis([
        warning_on(0),
        unnecessary_on(1, lsp.DiagnosticSeverity.Hint),
        unnecessary_on(2, lsp.DiagnosticSeverity.Warning),
        unnecessary_on(3, lsp.DiagnosticSeverity.Hint),
    ])

    qtbot.waitUntil(lambda: list_faded_lines(codeeditor) == [1, 2])
    assert list_underlined_lines(codeeditor) == (
        [(0, 0), (2, 2)] if underline else []
    )
    # The message is still shown on hover.
    assert list_marked_lines(codeeditor) == [0, 1, 2]

    codeeditor.process_code_analysis([])
    qtbot.waitUntil(lambda: list_faded_lines(codeeditor) == [])
