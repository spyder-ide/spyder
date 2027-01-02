# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#
"""Tests for the code snippets extension."""

# Third party imports
from lsprotocol import types as lsp
import pytest
from qtpy.QtCore import Qt

# Local imports
from spyder.plugins.editor.extensions.snippets import (
    call_arguments_snippet,
    UNDO_LENGTH,
)
from spyder.plugins.editor.widgets.codeeditor import CodeEditor
from spyder.utils.test import process_events_until


# =============================================================================
# ---- Fixtures
# =============================================================================
def signature_help(label, parameters):
    return lsp.SignatureHelp(
        signatures=[
            lsp.SignatureInformation(
                label=label,
                parameters=[
                    lsp.ParameterInformation(label=parameter)
                    for parameter in parameters
                ],
            )
        ],
        active_signature=0,
        active_parameter=0,
    )


def editor_answering(qtbot, language, signature):
    """Editor whose signature requests are answered with `signature`."""
    editor = CodeEditor(parent=None)
    editor.setup_editor(language=language)
    qtbot.addWidget(editor)

    def emit_request(method, params, requires_response):
        if method == lsp.TEXT_DOCUMENT_SIGNATURE_HELP:
            editor.handle_response(method, signature)

    editor.emit_request = emit_request
    editor.filename = 'test.py'
    editor.completions_available = True
    return editor


# =============================================================================
# ---- Tests
# =============================================================================
@pytest.mark.parametrize(
    'label, parameters, expected',
    [
        (
            'def f(xlonger: Unknown, y1: Unknown) -> Unknown: ...',
            ['xlonger: Unknown', 'y1: Unknown'],
            '${1:xlonger}, ${2:y1}',
        ),
        # Parameters with a default value and variadic ones are left out.
        (
            "(a: int, b: str = 'x, y', *args: int, *, key: dict[str, int] "
            "= ..., **kw: Unknown) -> list[int]",
            ['a: int', "b: str = 'x, y'", '*args: int',
             'key: dict[str, int] = ...', '**kw: Unknown'],
            '${1:a}',
        ),
        # Keyword-only parameters after a bare star.
        (
            'def f(a: Unknown, b: Unknown, /, c: Unknown, *, d: Unknown) '
            '-> Unknown: ...',
            ['a: Unknown', 'b: Unknown', 'c: Unknown', 'd: Unknown'],
            '${1:a}, ${2:b}, ${3:c}, d=${4:d}',
        ),
        ('(*, a: int) -> None', ['a: int'], 'a=${1:a}'),
        # Keyword-only parameters after the variadic one.
        (
            '(*args: int, flag: bool) -> None',
            ['*args: int', 'flag: bool'],
            'flag=${1:flag}',
        ),
        ('(**kwargs: int, ) -> None', ['**kwargs: int'], ''),
        # The receiver is in the label but not among the parameters.
        (
            '(self: Klass, first: Unknown, second: int = 2) -> None',
            ['first: Unknown', 'second: int = 2'],
            '${1:first}',
        ),
        # A star in the type parameters is not a keyword-only marker.
        ('def f[*Ts](a: int) -> None: ...', ['a: int'], '${1:a}'),
        ('f(a, b=1, *, c)', [(2, 3), (5, 8), (13, 14)], '${1:a}, c=${2:c}'),
        ("(*values: object, sep: str = ' ') -> None",
         ['*values: object', "sep: str = ' '"], ''),
        ('() -> None', [], ''),
    ]
)
def test_call_arguments_snippet(label, parameters, expected):
    signature = signature_help(label, parameters).signatures[0]
    assert call_arguments_snippet(signature) == expected


def test_call_arguments_snippet_without_parameters():
    signature = lsp.SignatureInformation(label='type[dict]')
    assert call_arguments_snippet(signature) == ''


def test_empty_call_completion_gets_arguments(qtbot):
    """
    The completion of a callable as an empty call gets its required
    arguments as placeholders when the signature arrives.
    """
    editor = editor_answering(
        qtbot,
        'Python',
        signature_help(
            'def func(a: int, b: int, c: int = 0) -> None: ...',
            ['a: int', 'b: int', 'c: int = 0'],
        ),
    )
    snippets = editor.editor_extensions.get('SnippetsExtension')
    editor.set_text('x = \n')
    editor.set_cursor_position(4)

    editor.sig_insert_completion.emit('func($0)')
    assert editor.toPlainText() == 'x = func()\n'

    # qtbot.waitUntil hangs on macOS when the calltip shows during the wait.
    process_events_until(
        lambda: editor.toPlainText() == 'x = func(a, b)\n', timeout=5000
    )
    assert editor.textCursor().selectedText() == 'a'
    assert snippets.is_snippet_active

    qtbot.keyPress(editor, Qt.Key_Tab)
    assert editor.textCursor().selectedText() == 'b'

    # The snippet ends after the closing parenthesis.
    qtbot.keyPress(editor, Qt.Key_Tab)
    assert not editor.has_selected_text()
    assert editor.textCursor().columnNumber() == len('x = func(a, b)')
    assert not snippets.is_snippet_active


def test_empty_call_completion_undo(qtbot):
    """Filling the arguments is one undo step after the completion."""
    editor = editor_answering(
        qtbot, 'Python', signature_help('(a: int) -> None', ['a: int'])
    )
    editor.set_text('x = \n')
    editor.set_cursor_position(4)

    editor.sig_insert_completion.emit('func($0)')
    # qtbot.waitUntil hangs on macOS when the calltip shows during the wait.
    process_events_until(
        lambda: editor.toPlainText() == 'x = func(a)\n', timeout=5000
    )

    editor.undo()
    assert editor.toPlainText() == 'x = func()\n'
    editor.undo()
    assert editor.toPlainText() == 'x = \n'

    editor.redo()
    editor.redo()
    assert editor.toPlainText() == 'x = func(a)\n'


def test_empty_call_completion_without_required_arguments(qtbot):
    editor = editor_answering(
        qtbot,
        'Python',
        signature_help('(*values: object) -> None', ['*values: object']),
    )

    with qtbot.waitSignal(editor.sig_signature_invoked):
        editor.sig_insert_completion.emit('print($0)')

    assert editor.toPlainText() == 'print()'
    assert editor.textCursor().columnNumber() == len('print(')


def test_empty_call_completion_edited_before_signature(qtbot):
    """The call is left alone when the signature arrives after an edit."""
    editor = editor_answering(
        qtbot, 'Python', signature_help('(a: int) -> None', ['a: int'])
    )

    with qtbot.waitSignal(editor.sig_signature_invoked):
        editor.sig_insert_completion.emit('func($0)')
        qtbot.keyClicks(editor, 'x')

    assert editor.toPlainText() == 'func(x)'


def test_empty_call_completion_outside_python(qtbot):
    """Signature labels are only read as Python."""
    editor = editor_answering(
        qtbot, 'C++', signature_help('void func(int a)', ['int a'])
    )

    with qtbot.waitSignal(editor.sig_signature_invoked):
        editor.sig_insert_completion.emit('func($0)')

    assert editor.toPlainText() == 'func()'


def test_undo_states_are_kept_only_for_active_snippets(qtbot):
    editor = editor_answering(qtbot, 'Python', None)
    snippets = editor.editor_extensions.get('SnippetsExtension')

    for __ in range(20):
        editor.insert_text('a')
    editor.undo()
    editor.redo()
    assert len(snippets.undo_stack) == 0

    editor.sig_insert_completion.emit('func(${1:arg})')
    assert snippets.is_snippet_active
    editor.insert_text('b')
    assert snippets.is_snippet_active
    assert len(snippets.undo_stack) > 0

    for __ in range(UNDO_LENGTH + 5):
        snippets.update_undo_stack()
    assert len(snippets.undo_stack) == UNDO_LENGTH


if __name__ == '__main__':
    pytest.main()
