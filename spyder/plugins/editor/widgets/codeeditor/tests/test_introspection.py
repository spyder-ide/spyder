# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for code completion."""

# Standard library imports
import os
import os.path as osp
import random
import textwrap
import sys

# Third party imports
from flaky import flaky
from lsprotocol import types as lsp
import pytest
import pytestqt
from qtpy.QtCore import Qt
from qtpy.QtGui import QTextCursor
from spyder_kernels.utils.pythonenv import is_conda_env

# Local imports
from spyder.config.base import running_in_ci
from spyder.config.manager import CONF
from spyder.plugins.languageservices.api.policies import CompletionResult
from spyder.plugins.languageservices.api.uri import path_as_uri
from spyder.utils.conda import get_list_conda_envs
from spyder.utils.test import process_events_for, process_events_until


# Location of this file
LOCATION = osp.realpath(osp.join(os.getcwd(), osp.dirname(__file__)))


def set_executable_helper(completion_plugin, executable=None):
    if executable is None:
        completion_plugin._sig_interpreter_changed.emit(sys.executable)
    else:
        completion_plugin._sig_interpreter_changed.emit(executable)


def displayed_labels(completion):
    """Labels of the items the completion widget currently displays."""
    return [
        completion.item(i).data(Qt.UserRole).label
        for i in range(completion.count())
    ]


@pytest.mark.order(1)
@pytest.mark.skipif(not sys.platform.startswith('linux'),
                    reason='Only works on Linux')
@flaky(max_runs=5)
def test_fallback_completions(completions_codeeditor, qtbot):
    code_editor, completion_plugin = completions_codeeditor
    completion = code_editor.completion_widget

    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    # Set cursor to start
    code_editor.go_to_line(1)

    # Add some words in comments
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, '# some comment and whole words')

    # Enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=1000)

    qtbot.keyClicks(code_editor, 'wh')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    # Assert all retrieved fallback words start with 'wh' (the language
    # server returns every visible name and the widget filters them)
    fallback = [
        x for x in sig.args[0] if (x.data or {}).get('provider') == 'fallback'
    ]
    assert fallback
    assert all({x.insert_text.startswith('wh') for x in fallback})

    # Delete 'wh'
    for _ in range(2):
        qtbot.keyPress(code_editor, Qt.Key_Backspace)

    # Insert another word
    qtbot.keyClicks(code_editor, 'another')

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    qtbot.keyClicks(code_editor, 'a')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    word_set = {x.insert_text for x in sig.args[0]}
    assert 'another' in word_set

    # Assert that keywords are also retrieved
    assert 'assert' in word_set

    for _ in range(3):
        qtbot.keyPress(code_editor, Qt.Key_Backspace)

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    qtbot.keyClicks(code_editor, 'a')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab, delay=300)

    word_set = {x.insert_text for x in sig.args[0]}
    assert 'another' not in word_set

    # Check that fallback doesn't give an error with utf-16 characters.
    # This is a regression test for issue spyder-ide/spyder#11862.
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        code_editor.append("'😒 foobar'")
        qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
        qtbot.keyClicks(code_editor, 'foob')
        qtbot.keyPress(code_editor, Qt.Key_Tab, delay=300)

    word_set = {x.insert_text for x in sig.args[0]}
    assert 'foobar' in word_set

    code_editor.toggle_automatic_completions(True)
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
def test_space_completion(completions_codeeditor, qtbot):
    """Validate completion's space character handling."""
    code_editor, _ = completions_codeeditor

    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    completion = code_editor.completion_widget

    # Set cursor to start
    code_editor.go_to_line(1)

    # Complete from numpy --> from numpy import
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'from numpy ')

    # press tab and get completions
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(completion, Qt.Key_Tab)

    assert "import" in [x.label for x in sig.args[0]]

    first = sig.args[0][0]
    inserted = first.insert_text or first.label
    assert code_editor.toPlainText() == f'from numpy {inserted}'
    assert not completion.isVisible()

    code_editor.toggle_automatic_completions(True)
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
@flaky(max_runs=5)
@pytest.mark.skipif(running_in_ci(), reason='Fails on CI!')
def test_hide_widget_completion(completions_codeeditor, qtbot):
    """Validate hiding completion widget after a delimeter or operator."""
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget

    delimiters = ['(', ')', '[', ']', '{', '}', ',', ':', ';', '@', '=', '->',
                  '+=', '-=', '*=', '/=', '//=', '%=', '@=', '&=', '|=', '^=',
                  '>>=', '<<=', '**=']

    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    # Set cursor to start
    code_editor.set_text('')
    code_editor.completion_widget.hide()
    code_editor.go_to_line(1)

    # Complete from numpy import --> from numpy import ?
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'from numpy import ')

    # Press tab and get completions
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000):
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    # Check the completion widget is visible
    assert completion.isHidden() is False

    # Write a random delimeter on the code editor
    delimiter = random.choice(delimiters)
    print(delimiter)
    qtbot.keyClicks(code_editor, delimiter)
    qtbot.wait(1000)

    # Check the completion widget is not visible
    assert completion.isHidden() is True

    code_editor.toggle_automatic_completions(True)
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
@flaky(max_runs=10)
def test_automatic_completions(completions_codeeditor, qtbot):
    """Test on-the-fly completions."""
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget
    delay = 50
    code_editor.toggle_code_snippets(False)

    # Set cursor to start
    code_editor.go_to_line(1)

    # Complete f -> from
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=3000) as sig:
        qtbot.keyClicks(code_editor, 'f', delay=delay)

    assert "from" in [x.label for x in sig.args[0]]
    # qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyClicks(code_editor, 'rom')

    # Due to automatic completion, the completion widget may appear before
    stop = False
    while not stop:
        try:
            with qtbot.waitSignal(completion.sig_show_completions,
                                  timeout=5000) as sig:
                pass
            code_editor.completion_widget.hide()
        except Exception:
            stop = True

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyClicks(code_editor, ' n', delay=delay)

    assert "ntpath" in [x.label for x in sig.args[0]]

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyClicks(code_editor, 'ump', delay=delay)

    assert "numpy" in [x.label for x in sig.args[0]]

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyClicks(code_editor, 'y', delay=delay)

    # Due to automatic completion, the completion widget may appear before
    stop = False
    while not stop:
        try:
            with qtbot.waitSignal(completion.sig_show_completions,
                                  timeout=5000) as sig:
                pass
            code_editor.completion_widget.hide()
        except Exception:
            stop = True

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyClicks(code_editor, ' imp', delay=delay)

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(completion, Qt.Key_Tab)

    assert code_editor.toPlainText() == 'from numpy import'

    # Due to automatic completion, the completion widget may appear before
    stop = False
    while not stop:
        try:
            with qtbot.waitSignal(completion.sig_show_completions,
                                  timeout=5000) as sig:
                pass
            code_editor.completion_widget.hide()
        except Exception:
            stop = True

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyClicks(code_editor, ' r', delay=delay)

    assert "random" in [x.label for x in sig.args[0]]
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
@flaky(max_runs=5)
def test_automatic_completions_tab_bug(completions_codeeditor, qtbot):
    """
    Test on-the-fly completions.

    Autocompletions should not be invoked when Tab/Backtab is pressed.

    See: spyder-ide/spyder#11625
    """
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget
    code_editor.toggle_code_snippets(False)

    code_editor.set_text('x = 1')
    code_editor.set_cursor_position('sol')

    try:
        with qtbot.waitSignal(completion.sig_show_completions,
                              timeout=5000):
            qtbot.keyPress(code_editor, Qt.Key_Tab)
        assert False
    except pytestqt.exceptions.TimeoutError:
        pass

    try:
        with qtbot.waitSignal(completion.sig_show_completions,
                              timeout=5000):
            qtbot.keyPress(code_editor, Qt.Key_Backtab)
        assert False
    except pytestqt.exceptions.TimeoutError:
        pass


@pytest.mark.order(1)
@flaky(max_runs=5)
def test_automatic_completions_space_bug(completions_codeeditor, qtbot):
    """Test that completions are not invoked when pressing the space key."""
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget
    code_editor.toggle_code_snippets(False)

    code_editor.set_text('x = 1')
    code_editor.set_cursor_position('sol')
    qtbot.keyPress(code_editor, Qt.Key_Right)

    try:
        with qtbot.waitSignal(completion.sig_show_completions,
                              timeout=5000):
            qtbot.keyPress(code_editor, Qt.Key_Space)
        assert False
    except pytestqt.exceptions.TimeoutError:
        pass


@flaky(max_runs=10)
def test_automatic_completions_parens_bug(completions_codeeditor, qtbot):
    """
    Test on-the-fly completions.

    Autocompletions for variables don't work inside function calls.
    Note: Don't mark this as first because it fails on Windows.

    See: spyder-ide/spyder#10448
    """
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget
    delay = 50
    code_editor.toggle_code_snippets(False)

    # Parens:
    # Set cursor to start
    code_editor.set_text('my_list = [1, 2, 3]\nlist_copy = list((my))')
    qtbot.wait(500)
    code_editor.moveCursor(QTextCursor.End)

    # Move cursor next to list((my$))
    qtbot.keyPress(code_editor, Qt.Key_Left)
    qtbot.keyPress(code_editor, Qt.Key_Left)
    qtbot.wait(500)

    # Complete my_ -> my_list
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=5000) as sig:
        qtbot.keyClicks(code_editor, '_', delay=delay)

    assert "my_list" in [x.label for x in sig.args[0]]
    qtbot.keyPress(completion, Qt.Key_Enter)

    # Square braces:
    # Set cursor to start
    code_editor.set_text('my_dic = {1: 1, 2: 2}\nonesee = 1\none = my_dic[on]')
    qtbot.wait(500)
    code_editor.moveCursor(QTextCursor.End)

    # Move cursor next to my_dic[on$]
    qtbot.keyPress(code_editor, Qt.Key_Left)
    qtbot.wait(500)

    # Complete one -> onesee
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=5000) as sig:
        qtbot.keyClicks(code_editor, 'e', delay=delay)

    assert "onesee" in [x.label for x in sig.args[0]]
    qtbot.keyPress(completion, Qt.Key_Enter)

    # Curly braces:
    # Set cursor to start
    code_editor.set_text('my_dic = {1: 1, 2: 2}\nonesee = 1\none = {on}')
    qtbot.wait(500)
    code_editor.moveCursor(QTextCursor.End)

    # Move cursor next to {on*}
    qtbot.keyPress(code_editor, Qt.Key_Left)
    qtbot.wait(500)

    # Complete one -> onesee
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=5000) as sig:
        qtbot.keyClicks(code_editor, 'e', delay=delay)

    assert "onesee" in [x.label for x in sig.args[0]]
    qtbot.keyPress(completion, Qt.Key_Enter)


@pytest.mark.order(1)
@flaky(max_runs=5)
def test_completions(completions_codeeditor, qtbot, request):
    """Exercise code completion in several ways."""
    code_editor, completion_plugin = completions_codeeditor
    completion = code_editor.completion_widget

    # This test asserts on the completions returned by the Python language
    # server (the ``math.f*`` functions and the single-match auto-insert for
    # ``math.h``). The fallback (buffer words and keywords) and snippet
    # providers race with file registration on the shared completion plugin
    # and also add items to member-access popups.
    language_status = completion_plugin.language_status['python']
    saved_status = dict(language_status)
    for provider in ('fallback', 'snippets'):
        language_status[provider] = False
    request.addfinalizer(lambda: language_status.update(saved_status))

    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    # Set cursor to start
    code_editor.go_to_line(1)

    # Complete dunder imports from _ --> import _foo/_foom
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'from _')

    # press tab and get completions
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert "__future__" in [x.label for x in sig.args[0]]
    code_editor.set_text('')  # Delete line
    code_editor.go_to_line(1)

    # Complete underscore variables
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, '_foo = 1;_foom = 2;_fo')

    # press tab and get completions
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    completions = [x.label for x in sig.args[0]]
    assert "_foo" in completions
    assert "_foom" in completions
    code_editor.set_text('')  # Delete line
    code_editor.go_to_line(1)

    # Complete import mat--> import math
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'import mat')

    # press tab and get completions
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert "math" in [x.label for x in sig.args[0]]

    # enter should accept first completion
    qtbot.keyPress(completion, Qt.Key_Enter, delay=300)
    assert code_editor.toPlainText() == 'import math'

    # enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)

    # Complete math.h() -> math.hypot()
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.h')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(completion, Qt.Key_Tab)

    assert "hypot" in [x.label for x in sig.args[0]]
    assert code_editor.toPlainText() == 'import math\nmath.hypot'

    qtbot.keyPress(code_editor, Qt.Key_Escape)

    try:
        with qtbot.waitSignal(completion.sig_show_completions,
                              timeout=10000) as sig:
            qtbot.keyPress(code_editor, Qt.Key_Tab)
    except pytestqt.exceptions.TimeoutError:
        # This should generate a timeout error because the completion
        # prefix is the same that the completions returned by Jedi.
        # This is a regression test for spyder-ide/spyder#11600
        pass

    # enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)

    # Complete math.h() -> math.degrees()
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.h(')
        qtbot.keyPress(code_editor, Qt.Key_Left, delay=300)
        qtbot.keyClicks(code_editor, 'y')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert "hypot" in [x.label for x in sig.args[0]]

    # right for () + enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Right, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Right, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    assert code_editor.toPlainText() == 'import math\nmath.hypot\n'\
                                        'math.hypot()\n'

    # Complete math.a <tab> ... s <enter> to math.asin
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.a')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert "asin" in [x.label for x in sig.args[0]]
    # Test if the list is updated. The server ranks recently resolved items
    # first, so only membership of the displayed labels is checked.
    assert {"acos", "asin"} <= set(displayed_labels(completion))
    qtbot.keyClicks(completion, 's')
    assert "acos" not in displayed_labels(completion)
    data = completion.item(0).data(Qt.UserRole)
    assert "asin" == data.insert_text
    qtbot.keyPress(completion, Qt.Key_Enter, delay=300)

    # enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    assert code_editor.toPlainText() == 'import math\nmath.hypot\n'\
                                        'math.hypot()\nmath.asin\n'

    # Check can get list back
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.f')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    # Later Python versions add ``math.f*`` functions and the stubs re-export
    # names such as ``Final`` that pass the prefix filter, so the count is
    # only used as the baseline for the round trip below.
    assert {"fabs", "factorial", "floor", "fmod", "frexp", "fsum"} <= set(
        displayed_labels(completion)
    )
    math_f_count = completion.count()
    qtbot.keyClicks(completion, 'l')
    assert completion.count() == 1
    qtbot.keyPress(completion, Qt.Key_Backspace)
    assert completion.count() == math_f_count

    # enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    assert code_editor.toPlainText() == 'import math\nmath.hypot\n'\
                                        'math.hypot()\nmath.asin\n'\
                                        'math.f\n'

    # Complete math.a <tab> s ...<enter> to math.asin
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.a')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
        qtbot.keyPress(code_editor, 's')
    assert "asin" in [x.label for x in sig.args[0]]
    qtbot.keyPress(completion, Qt.Key_Enter, delay=300)

    # enter for new line
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    assert code_editor.toPlainText() == 'import math\nmath.hypot\n'\
                                        'math.hypot()\nmath.asin\n'\
                                        'math.f\nmath.asin\n'

    # Complete math.a|angle <tab> s ...<enter> to math.asin|angle
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.aangle')
        for i in range(len('angle')):
            qtbot.keyClick(code_editor, Qt.Key_Left)



    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)
        qtbot.keyPress(code_editor, 's')
    assert "asin" in [x.label for x in sig.args[0]]
    qtbot.keyPress(completion, Qt.Key_Enter, delay=300)
    for i in range(len('angle')):
        qtbot.keyClick(code_editor, Qt.Key_Right)

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    assert code_editor.toPlainText() == 'import math\nmath.hypot\n'\
                                        'math.hypot()\nmath.asin\n'\
                                        'math.f\nmath.asin\n'\
                                        'math.asinangle\n'

    # Check math.a <tab> <backspace> <escape> do not emit sig_show_completions
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'math.a')

    try:
        with qtbot.waitSignal(completion.sig_show_completions,
                              timeout=5000) as sig:
            qtbot.keyPress(code_editor, Qt.Key_Tab)
            qtbot.keyPress(code_editor, Qt.Key_Backspace)
            qtbot.keyPress(code_editor, Qt.Key_Escape)
        raise RuntimeError("The signal should not have been received!")
    except pytestqt.exceptions.TimeoutError:
        pass

    try:
        with qtbot.waitSignal(completion.sig_show_completions,
                              timeout=5000) as sig:
            qtbot.keyPress(code_editor, Qt.Key_Tab)
            qtbot.keyPress(code_editor, Qt.Key_Return)
        raise RuntimeError("The signal should not have been received!")
    except pytestqt.exceptions.TimeoutError:
        pass

    assert code_editor.toPlainText() == 'import math\nmath.hypot\n'\
                                        'math.hypot()\nmath.asin\n'\
                                        'math.f\nmath.asin\n'\
                                        'math.asinangle\n'\
                                        'math.\n'
    code_editor.toggle_automatic_completions(True)
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
@pytest.mark.skipif(os.name == 'nt', reason='Fails on Windows')
def test_code_snippets(completions_codeeditor, qtbot):
    code_editor, completion_plugin = completions_codeeditor
    completion = code_editor.completion_widget
    snippets = code_editor.editor_extensions.get('SnippetsExtension')

    CONF.set('language_services', 'enable_code_snippets', True)
    completion_plugin.after_configuration_update([])

    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(True)

    # Set cursor to start
    code_editor.go_to_line(1)

    text = """
    def test_func(xlonger, y1, some_z):
        pass
    """
    text = textwrap.dedent(text)

    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        code_editor.insert_text(text)

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    qtbot.keyClicks(code_editor, 'test_')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    if len(sig.args[0]) > 1:
        qtbot.keyPress(completion, Qt.Key_Tab)

    assert 'test_func($0)' in {x.insert_text for x in sig.args[0]}

    # The placeholders come with the signature of the inserted call.
    # CallTipWidget.show() makes Qt process events in a nested loop on macOS.
    # The 10 ms timer of qtbot.waitUntil fires inside that loop and its quit
    # never stops the outer loop, so qtbot.waitUntil would wait forever.
    process_events_until(code_editor.has_selected_text, timeout=10000)

    assert snippets.is_snippet_active
    assert code_editor.has_selected_text()

    # Rotate through snippet regions
    cursor = code_editor.textCursor()
    arg1 = cursor.selectedText()
    assert 'xlonger' == arg1
    assert snippets.active_snippet == 1

    qtbot.keyPress(code_editor, Qt.Key_Tab)
    cursor = code_editor.textCursor()
    arg2 = cursor.selectedText()
    assert 'y1' == arg2
    assert snippets.active_snippet == 2

    qtbot.keyPress(code_editor, Qt.Key_Tab)
    cursor = code_editor.textCursor()
    arg2 = cursor.selectedText()
    assert 'some_z' == arg2
    assert snippets.active_snippet == 3

    qtbot.keyPress(code_editor, Qt.Key_Tab)

    assert not snippets.is_snippet_active

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)

    qtbot.keyClicks(code_editor, 'test_')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    if len(sig.args[0]) > 1:
        qtbot.keyPress(completion, Qt.Key_Tab)
    process_events_until(code_editor.has_selected_text, timeout=10000)

    # Replace selection
    qtbot.keyClicks(code_editor, 'arg1')
    process_events_for(5000)

    # Snippets are disabled when there are no more left
    for _ in range(3):
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert not snippets.is_snippet_active

    cursor = code_editor.textCursor()
    cursor.movePosition(QTextCursor.StartOfBlock)
    cursor.movePosition(QTextCursor.EndOfBlock, mode=QTextCursor.KeepAnchor)
    text1 = cursor.selectedText()
    assert text1 == 'test_func(arg1, y1, some_z)'

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)

    qtbot.keyClicks(code_editor, 'test_')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    if len(sig.args[0]) > 1:
        qtbot.keyPress(completion, Qt.Key_Tab)
    process_events_until(code_editor.has_selected_text, timeout=10000)

    qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert snippets.active_snippet == 2

    # Extend text from right
    qtbot.keyPress(code_editor, Qt.Key_Right, delay=300)
    qtbot.keyClicks(code_editor, '_var')

    qtbot.keyPress(code_editor, Qt.Key_Up, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Down, delay=300)

    cursor = code_editor.textCursor()
    cursor.movePosition(QTextCursor.StartOfBlock)
    cursor.movePosition(QTextCursor.EndOfBlock, mode=QTextCursor.KeepAnchor)
    text1 = cursor.selectedText()
    assert text1 == 'test_func(xlonger, y1_var, some_z)'

    cursor.movePosition(QTextCursor.EndOfBlock)
    code_editor.setTextCursor(cursor)

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)

    qtbot.keyClicks(code_editor, 'test_')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    if len(sig.args[0]) > 1:
        qtbot.keyPress(completion, Qt.Key_Tab)
    process_events_until(code_editor.has_selected_text, timeout=10000)

    for _ in range(2):
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    assert snippets.active_snippet == 3

    # Extend text from left
    qtbot.keyPress(code_editor, Qt.Key_Left, delay=300)
    qtbot.keyClicks(code_editor, 's')

    qtbot.keyPress(code_editor, Qt.Key_Tab)

    assert not snippets.is_snippet_active

    cursor = code_editor.textCursor()
    cursor.movePosition(QTextCursor.StartOfBlock)
    cursor.movePosition(QTextCursor.EndOfBlock, mode=QTextCursor.KeepAnchor)
    text1 = cursor.selectedText()
    assert text1 == 'test_func(xlonger, y1, ssome_z)'

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)

    qtbot.keyClicks(code_editor, 'test_')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    if len(sig.args[0]) > 1:
        qtbot.keyPress(completion, Qt.Key_Tab)
    process_events_until(code_editor.has_selected_text, timeout=10000)

    assert snippets.active_snippet == 1

    # Delete snippet region
    qtbot.keyPress(code_editor, Qt.Key_Left, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Backspace, delay=300)
    assert len(snippets.snippets_map) == 3

    qtbot.keyPress(code_editor, Qt.Key_Tab)
    cursor = code_editor.textCursor()
    arg1 = cursor.selectedText()
    assert 'some_z' == arg1

    # Undo action
    with qtbot.waitSignal(code_editor.sig_undo,
                          timeout=10000) as sig:
        code_editor.undo()
    assert len(snippets.snippets_map) == 4

    for _ in range(2):
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    cursor = code_editor.textCursor()
    arg1 = cursor.selectedText()
    assert 'some_z' == arg1

    with qtbot.waitSignal(code_editor.sig_redo,
                          timeout=10000) as sig:
        code_editor.redo()
    assert len(snippets.snippets_map) == 3

    for _ in range(3):
        qtbot.keyPress(code_editor, Qt.Key_Tab)
    qtbot.keyPress(code_editor, Qt.Key_Right)

    qtbot.keyPress(code_editor, Qt.Key_Enter)
    qtbot.keyPress(code_editor, Qt.Key_Backspace)

    qtbot.keyClicks(code_editor, 'test_')
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    if len(sig.args[0]) > 1:
        qtbot.keyPress(completion, Qt.Key_Tab)
    process_events_until(code_editor.has_selected_text, timeout=10000)

    # Delete text
    qtbot.keyPress(code_editor, Qt.Key_Left, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Right, delay=300)
    qtbot.keyPress(code_editor, Qt.Key_Backspace)

    for _ in range(3):
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    cursor = code_editor.textCursor()
    cursor.movePosition(QTextCursor.StartOfBlock)
    cursor.movePosition(QTextCursor.EndOfBlock, mode=QTextCursor.KeepAnchor)
    text1 = cursor.selectedText()
    assert text1 == 'test_func(longer, y1, some_z)'

    CONF.set('language_services', 'enable_code_snippets', False)
    completion_plugin.after_configuration_update([])

    code_editor.toggle_automatic_completions(True)
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
@flaky(max_runs=5)
def test_completion_order(completions_codeeditor, qtbot):
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget

    code_editor.toggle_automatic_completions(False)

    # Set cursor to start
    code_editor.go_to_line(1)
    with qtbot.waitSignal(
            code_editor.completions_response_signal, timeout=30000):
        qtbot.keyClicks(code_editor, 'impo')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(completion, Qt.Key_Tab)

    # The server returns every keyword and name. The widget filters and
    # orders them, so the inserted text tells which one came first.
    assert code_editor.toPlainText() == 'import'

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(code_editor, Qt.Key_Enter, delay=300)
    qtbot.keyClicks(code_editor, 'Impo')

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(completion, Qt.Key_Tab)

    assert code_editor.toPlainText().splitlines()[-1] == 'ImportError'


@pytest.mark.order(1)
@flaky(max_runs=5)
def test_text_snippet_completions(completions_codeeditor, qtbot):
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget

    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    # Set cursor to start
    code_editor.go_to_line(1)

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyClicks(code_editor, 'f')
        qtbot.keyPress(code_editor, Qt.Key_Tab, delay=300)

    results = [
        x for x in sig.args[0] if (x.data or {}).get('provider') == 'Snippets'
    ]

    # Assert all retrieved words start with 'f'
    assert all({x.filter_text in {'for', 'from'} for x in results})

    code_editor.toggle_automatic_completions(True)
    code_editor.toggle_code_snippets(True)


@pytest.mark.order(1)
@flaky(max_runs=5)
@pytest.mark.skipif(os.name == 'nt', reason='Hangs on Windows')
def test_completions_extra_paths(completions_codeeditor, qtbot, tmpdir):
    """Exercise code completion when adding extra paths."""
    code_editor, completion_plugin = completions_codeeditor
    completion = code_editor.completion_widget
    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    # Create a file to use as extra path
    temp_content = '''
def spam():
    pass
'''
    CONF.set('pythonpath_manager', 'spyder_pythonpath', [])
    completion_plugin.after_configuration_update([])
    qtbot.wait(500)
    qtbot.keyClicks(code_editor, 'import foo')
    qtbot.keyPress(code_editor, Qt.Key_Enter)
    qtbot.keyClicks(code_editor, 'foo.s')
    
    qtbot.keyPress(code_editor, Qt.Key_Tab)
    qtbot.wait(500)
    assert code_editor.toPlainText() == 'import foo\nfoo.s'

    p = tmpdir.mkdir("extra_path")
    extra_paths = [str(p)]
    p = p.join("foo.py")
    p.write(temp_content)

    # Set extra paths
    print(extra_paths)
    CONF.set('pythonpath_manager', 'spyder_pythonpath', extra_paths)
    completion_plugin.after_configuration_update([])
    
    qtbot.wait(500)

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    qtbot.keyPress(completion, Qt.Key_Tab)

    assert "spam" in [x.label for x in sig.args[0]]
    assert code_editor.toPlainText() == 'import foo\nfoo.spam'

    # Reset extra paths
    CONF.set('pythonpath_manager', 'spyder_pythonpath', [])
    completion_plugin.after_configuration_update([])
    qtbot.wait(500)


@pytest.mark.order(1)
@flaky(max_runs=20)
@pytest.mark.skipif(
    not is_conda_env(sys.prefix), reason='Requires conda to work'
)
@pytest.mark.skipif(not running_in_ci(), reason="Only meant for CIs")
@pytest.mark.skipif(
    not sys.platform.startswith('linux'), reason="Works reliably on Linux"
)
def test_completions_environment(completions_codeeditor, qtbot, tmpdir):
    """
    Exercise code completions when using another Jedi environment, i.e. a
    different Python interpreter.
    """
    code_editor, completion_plugin = completions_codeeditor
    completion = code_editor.completion_widget
    code_editor.toggle_automatic_completions(False)
    code_editor.toggle_code_snippets(False)

    # Get jedi test env
    py_exe = get_list_conda_envs()['Conda: jedi-test-env'][0]
    assert os.path.isfile(py_exe)

    # Check that we can't code complete Flask in the default interpreter
    # because it doesn't have it.
    qtbot.keyClicks(code_editor, 'import flas', delay=40)
    qtbot.keyPress(code_editor, Qt.Key_Tab)
    qtbot.wait(2000)
    assert code_editor.toPlainText() == 'import flas'

    # Set interpreter that has Flask and check we can provide completions for
    # it
    code_editor.set_text('')
    set_executable_helper(completion_plugin, py_exe)
    completion_plugin.after_configuration_update([])
    qtbot.wait(5000)

    qtbot.keyClicks(code_editor, 'import flas', delay=40)
    qtbot.wait(2000)
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000) as sig:
        qtbot.wait(2000)
        qtbot.keyPress(code_editor, Qt.Key_Tab)

    assert "flask" in [x.label for x in sig.args[0]]

    # Select `flask` from the completion list if multiple available
    if completion.isVisible():
        labels = displayed_labels(completion)
        assert "flask" in labels
        completion.setCurrentRow(labels.index("flask"))
        qtbot.keyPress(completion, Qt.Key_Tab)

    assert code_editor.toPlainText() == 'import flask'

    set_executable_helper(completion_plugin)
    completion_plugin.after_configuration_update([])
    qtbot.wait(5000)


@pytest.mark.order(1)
@flaky(max_runs=5)
def test_dot_completions(completions_codeeditor, qtbot):
    """
    Test that completions after a dot are working as expected.

    This is a regression test for issue spyder-ide/spyder#20285
    """
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget
    code_editor.toggle_code_snippets(False)

    # Import module and check completions are shown for it after writing a dot
    # after it
    qtbot.keyClicks(code_editor, "import math")
    qtbot.keyPress(code_editor, Qt.Key_Enter)

    qtbot.wait(500)
    assert not completion.isVisible()

    with qtbot.waitSignal(completion.sig_show_completions, timeout=10000):
        qtbot.keyClicks(code_editor, "math.")

    qtbot.wait(500)
    assert completion.isVisible()

    # Select a random entry in the completion widget
    entry_index = random.randint(0, 30)
    inserted_entry = completion.completion_list[entry_index].insert_text
    for _ in range(entry_index):
        qtbot.keyPress(completion, Qt.Key_Down, delay=50)

    # Insert completion and check that the inserted text is the expected one
    qtbot.keyPress(completion, Qt.Key_Enter)
    qtbot.wait(500)
    assert code_editor.toPlainText() == f'import math\nmath.{inserted_entry}'


@pytest.mark.order(1)
@pytest.mark.parametrize(
    "filename", ['000_test.txt', '.hidden', 'any_file.txt', 'abc.py',
                 'part.0.parquet'])
def test_file_completions(filename, mock_completions_codeeditor, qtbot):
    """
    Test that completions for files are handled as expected.

    This includes a regression test for issue spyder-ide/spyder#20156
    """
    code_editor, mock_response = mock_completions_codeeditor
    completion = code_editor.completion_widget

    # Set text to complete and move cursor to the position we want to ask for
    # completions.
    if filename == 'any_file.txt':
        # This checks if we're able to introduce file completions as expected
        # for any file when requesting them inside a string.
        qtbot.keyClicks(code_editor, "''")
    elif filename == 'abc.py':
        # This checks that we can insert file completions correctly after a
        # dot
        qtbot.keyClicks(code_editor, "'abc.'")
    elif filename == 'part.0.parquet':
        # This checks that we can insert file completions next to a dot when a
        # filename has several dots.
        qtbot.keyClicks(code_editor, "'part.0.'")
    else:
        qtbot.keyClicks(code_editor, f"'{filename[0]}'")
    code_editor.moveCursor(QTextCursor.PreviousCharacter)
    qtbot.wait(500)

    mock_response.side_effect = lambda method, params: CompletionResult([
        lsp.CompletionItem(
            label=f'{filename}',
            kind=lsp.CompletionItemKind.File,
            insert_text=f'{filename}',
            filter_text=f'{filename}',
            sort_text=f'000_a{filename}',
            data={
                'provider': 'LSP',
                'resolve': True,
                'doc_uri': path_as_uri(__file__)
            },
        )
    ]) if method == lsp.TEXT_DOCUMENT_COMPLETION else None

    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000):
        qtbot.keyPress(code_editor, Qt.Key_Tab, delay=300)

    qtbot.wait(500)
    assert code_editor.get_text_with_eol() == f"'{filename}'"


@pytest.mark.order(1)
@pytest.mark.parametrize(
    "directory",
    [
        pytest.param(
            '/home',
            marks=pytest.mark.skipif(
                not sys.platform.startswith('linux'),
                reason='Only works on Linux'
            )
        ),
        pytest.param(
            'C:\\Users',
            marks=pytest.mark.skipif(
                not os.name == 'nt',
                reason='Only works on Windows'
            )
        ),
        pytest.param(
            'C:\\Windows\\System32',
            marks=pytest.mark.skipif(
                not os.name == 'nt',
                reason='Only works on Windows'
            )
        ),
        pytest.param(
            '/Library/Frameworks',
            marks=pytest.mark.skipif(
                not sys.platform == 'darwin',
                reason='Only works on macOS'
            )
        )
    ]
)
@pytest.mark.skip(reason="Pyrefly does not complete paths inside strings")
def test_directory_completions(directory, completions_codeeditor, qtbot):
    """
    Test that directory completions work as expected.
    """
    code_editor, _ = completions_codeeditor
    completion = code_editor.completion_widget

    qtbot.wait(500)
    assert not completion.isVisible()

    if directory == '/home':
        qtbot.keyClicks(code_editor, "'/'")
    elif directory == 'C:\\Users':
        qtbot.keyClicks(code_editor, r"'C:\\'")
    elif directory == 'C:\\Windows\\System32':
        qtbot.keyClicks(code_editor, r"'C:\\Windows\\'")
    else:
        qtbot.keyClicks(code_editor, "'/Library/'")

    code_editor.moveCursor(QTextCursor.PreviousCharacter)
    with qtbot.waitSignal(completion.sig_show_completions,
                          timeout=10000):
        qtbot.keyPress(code_editor, Qt.Key_Tab, delay=300)

    qtbot.wait(500)
    assert completion.isVisible()

    # Select the corresponding entry in the completion widget
    selected_entry = False
    while not selected_entry:
        item = completion.currentItem()
        label = item.data(Qt.AccessibleTextRole).split()[0]
        if directory.split(os.sep)[-1] in label:
            selected_entry = True
        else:
            qtbot.keyPress(completion, Qt.Key_Down, delay=50)

    # Insert completion and check that the inserted text is the expected one
    qtbot.keyPress(completion, Qt.Key_Enter)
    qtbot.wait(500)
    assert osp.normpath(code_editor.toPlainText()) == f"'{directory}{os.sep}'"


if __name__ == '__main__':
    pytest.main(['test_introspection.py', '--run-slow'])
