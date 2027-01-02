# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for the folding features."""

# Standard library imports
import sys
import threading
import time

# Third party imports
from flaky import flaky
from lsprotocol import types as lsp
import pytest
import pytestqt
from qtpy.QtCore import Qt
from qtpy.QtGui import QTextCursor

# Local imports
from spyder.config.base import running_in_ci
from spyder.plugins.editor.widgets.codeeditor import lsp_mixin


# ---- Code to test
# -----------------------------------------------------------------------------
text = """
def myfunc2():
    x = [0, 1, 2, 3,
        3 , 4] # Arbitary Code
    x[0] = 2 # Desired break
    print(x[1]) # Arbitary Code
# don't delete this comment
responses = {
    100: ('Continue', 'Request received, please continue'),
    101: ('Switching Protocols','Switching to new protocol'),
    200: ('OK', 'Request fulfilled, document follows'),
    201: ('Created', 'Document created, URL follows'),
    202: ('Accepted','Request accepted, processing continues off-line'),
    203: ('Non-Authoritative Information', 'Request fulfilled from cache'),
    204: ('No Content', 'Request fulfilled, nothing follows'),
    205: ('Reset Content', 'Clear input form for further input.'),
    206: ('Partial Content', 'Partial content follows.'),
    300: ('Multiple Choices','Object has several resources'),
    301: ('Moved Permanently', 'Object moved permanently -- see URI list'),
    302: ('Found', 'Object moved temporarily -- see URI list'),
    303: ('See Other', 'Object moved -- see Method and URL list'),
    304: ('Not Modified',
        'Document has not changed since given time'),
    305: ('Use Proxy',
        'You must use proxy specified in Location to access this ',
        'resource.'),
    307: ('Temporary Redirect',
        'Object moved temporarily -- see URI list'),

    400: ('Bad Request',
        'Bad request syntax or unsupported method'),
    401: ('Unauthorized',
        'No permission -- see authorization schemes'),
    402: ('Payment Required',
        'No payment -- see charging schemes')
}"""


# ---- Tests
# -----------------------------------------------------------------------------
@pytest.mark.order(2)
@flaky(max_runs=5)
def test_folding(completions_codeeditor, qtbot):
    code_editor, __ = completions_codeeditor
    code_editor.toggle_code_folding(True)
    code_editor.insert_text(text)
    folding_panel = code_editor.panels.get('FoldingPanel')

    # Wait for folding to be fully applied
    qtbot.waitSignal(code_editor.sig_update_code_folding)
    qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))

    folding_regions = folding_panel.folding_regions
    folding_levels = folding_panel.folding_levels

    expected_regions = {2: 6, 3: 4, 8: 36, 22: 23, 24: 26, 27: 28,
                        30: 31, 32: 33, 34: 35}
    expected_levels = {2: 0, 3: 1, 8: 0, 22: 1, 24: 1, 27: 1, 30: 1,
                       32: 1, 34: 1}
    assert folding_regions == expected_regions
    assert expected_levels == folding_levels
    code_editor.toggle_code_folding(False)


@pytest.mark.order(2)
@flaky(max_runs=5)
def test_unfold_when_searching(search_codeeditor, qtbot):
    editor, finder = search_codeeditor
    editor.toggle_code_folding(True)

    folding_panel = editor.panels.get('FoldingPanel')
    editor.insert_text(text)

    # Wait for folding to be fully applied
    qtbot.waitSignal(editor.sig_update_code_folding)
    qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))

    line_search = editor.document().findBlockByLineNumber(3)

    # fold region
    block = editor.document().findBlockByLineNumber(2)
    folding_panel.toggle_fold_trigger(block)
    assert not line_search.isVisible()

    # unfolded when searching
    finder.show()
    qtbot.keyClicks(finder.search_text, 'print')
    qtbot.keyPress(finder.search_text, Qt.Key_Return)
    assert line_search.isVisible()
    editor.toggle_code_folding(False)


@pytest.mark.order(2)
@flaky(max_runs=5)
def test_unfold_goto(completions_codeeditor, qtbot):
    editor, __ = completions_codeeditor
    editor.toggle_code_folding(True)
    editor.insert_text(text)
    folding_panel = editor.panels.get('FoldingPanel')

    # Wait for folding to be fully applied
    qtbot.waitSignal(editor.sig_update_code_folding)
    qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))

    line_goto = editor.document().findBlockByLineNumber(5)

    # fold region
    block = editor.document().findBlockByLineNumber(2)
    folding_panel.toggle_fold_trigger(block)
    assert not line_goto.isVisible()

    # unfolded when goto
    editor.go_to_line(6)
    assert line_goto.isVisible()
    editor.toggle_code_folding(False)


@flaky(max_runs=5)
@pytest.mark.order(2)
@pytest.mark.skipif(
    running_in_ci() and sys.platform.startswith("linux"),
    reason="Fails on Linux and CIs"
)
def test_delete_folded_line(completions_codeeditor, qtbot):
    editor, __ = completions_codeeditor
    editor.toggle_code_folding(True)
    editor.insert_text(text)
    folding_panel = editor.panels.get('FoldingPanel')

    def fold_and_delete_region(key):
        # Wait for folding to be fully applied
        qtbot.waitSignal(editor.sig_update_code_folding)
        qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))


        # fold region
        folded_line = editor.document().findBlockByLineNumber(5)
        folding_panel.toggle_fold_trigger(
            editor.document().findBlockByLineNumber(2)
        )
        qtbot.waitUntil(lambda: folding_panel.folding_status.get(2))
        assert not folded_line.isVisible()

        editor.go_to_line(2)
        if key == Qt.Key_Delete:
            move = QTextCursor.MoveAnchor
        else:
            move = QTextCursor.KeepAnchor
        editor.moveCursor(QTextCursor.NextCharacter, move)

        # Press Delete or Backspace in folded line
        qtbot.keyPress(editor, key)

    # Remove folded line with Delete key
    fold_and_delete_region(Qt.Key_Delete)

    # Check entire folded region was removed
    assert "myfunc2" not in editor.toPlainText()
    assert "print" not in editor.toPlainText()
    assert editor.blockCount() == 31

    # Check line after folded region was not removed
    assert "# don't delete this comment" in editor.toPlainText()

    # Press Ctrl+Z
    qtbot.keyClick(editor, Qt.Key_Z, Qt.ControlModifier)

    # Remove folded line with Backspace key
    fold_and_delete_region(Qt.Key_Backspace)

    # Check entire folded region was removed
    assert "myfunc2" not in editor.toPlainText()
    assert "print" not in editor.toPlainText()
    assert editor.blockCount() == 31

    # Check line after folded region was not removed
    assert "# don't delete this comment" in editor.toPlainText()

    # Press Ctrl+Z again
    qtbot.keyClick(editor, Qt.Key_Z, Qt.ControlModifier)

    # Wait for folding to be fully applied
    qtbot.waitSignal(editor.sig_update_code_folding)
    qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))

    # Check the folded region was restored
    assert "myfunc2" in editor.toPlainText()
    assert "print" in editor.toPlainText()
    assert editor.blockCount() == 36

    # Check first folding was computed correctly again
    assert folding_panel.folding_regions.get(2) == 6

    editor.toggle_code_folding(False)


@flaky(max_runs=5)
@pytest.mark.order(2)
@pytest.mark.skipif(
    running_in_ci() and sys.platform.startswith("linux"),
    reason="Fails on Linux and CIs"
)
def test_delete_selections_with_folded_lines(completions_codeeditor, qtbot):
    editor, __ = completions_codeeditor
    editor.toggle_code_folding(True)
    editor.insert_text(text)
    folding_panel = editor.panels.get('FoldingPanel')

    def remove_selection_with_fold_line(start_line, nlines_to_select):
        # Wait for folding to be fully applied
        qtbot.waitSignal(editor.sig_update_code_folding)
        qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))


        # fold region
        folded_line = editor.document().findBlockByLineNumber(5)
        folding_panel.toggle_fold_trigger(
            editor.document().findBlockByLineNumber(2)
        )
        qtbot.waitUntil(lambda: folding_panel.folding_status.get(2))
        assert not folded_line.isVisible()

        # Create a selection
        editor.go_to_line(start_line)

        visible_lines = 0
        for i in range(editor.blockCount()):
            if i < start_line:
                continue
            editor.moveCursor(QTextCursor.NextBlock, QTextCursor.KeepAnchor)
            if editor.textCursor().block().isVisible():
                visible_lines += 1
            if visible_lines == nlines_to_select:
                break

        editor.moveCursor(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)

        # Press Delete key
        qtbot.keyPress(editor, Qt.Key_Delete)

    def restore_initial_state():
        # Press Ctrl+Z
        qtbot.keyClick(editor, Qt.Key_Z, Qt.ControlModifier)

        # Wait for folding to be fully applied
        qtbot.waitSignal(editor.sig_update_code_folding)
        qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))


        # Check the folded region was restored
        assert "myfunc2" in editor.toPlainText()
        assert editor.blockCount() == 36

    # Remove a selection that ends in the folded region
    remove_selection_with_fold_line(start_line=1, nlines_to_select=1)

    # Check folded region was removed
    assert "print" not in editor.toPlainText()
    assert editor.blockCount() == 30

    restore_initial_state()

    # Remove a selection that starts wtih the folded region
    remove_selection_with_fold_line(start_line=2, nlines_to_select=2)

    # Check folded region was removed
    assert "print" not in editor.toPlainText()
    assert "responses" not in editor.toPlainText()
    assert editor.blockCount() == 30

    restore_initial_state()

    # Remove a selection that has a folded region in the middle
    remove_selection_with_fold_line(start_line=1, nlines_to_select=4)

    # Check folded region was removed
    assert "print" not in editor.toPlainText()
    assert "responses" not in editor.toPlainText()
    assert "100" not in editor.toPlainText()
    assert editor.blockCount() == 28

    editor.toggle_code_folding(False)


@flaky(max_runs=5)
@pytest.mark.order(2)
def test_preserve_folded_regions_after_paste(completions_codeeditor, qtbot):
    editor, __ = completions_codeeditor
    editor.toggle_code_folding(True)
    editor.insert_text(text)
    folding_panel = editor.panels.get('FoldingPanel')

    def copy_region(start_line, nlines_to_select):
        editor.go_to_line(start_line)
        for __ in range(nlines_to_select):
            editor.moveCursor(QTextCursor.NextBlock, QTextCursor.KeepAnchor)
        editor.moveCursor(QTextCursor.EndOfBlock, QTextCursor.KeepAnchor)
        editor.copy()

    def paste_region(start_line, nenters, paste_line=None):
        editor.go_to_line(start_line)
        for __ in range(nenters):
            qtbot.keyPress(editor, Qt.Key_Return)
        if paste_line:
            editor.go_to_line(paste_line)
        editor.paste()

    # Wait for folding to be fully applied
    qtbot.waitSignal(editor.sig_update_code_folding)
    qtbot.waitUntil(lambda: bool(folding_panel.folding_regions))

    # Fold last region
    folding_panel.toggle_fold_trigger(
        editor.document().findBlockByLineNumber(34)
    )
    assert folding_panel.folding_status[34]

    # First region to copy/paste (code has a syntax error).
    copy_region(start_line=7, nlines_to_select=13)
    paste_region(start_line=7, nenters=2, paste_line=8)

    # Check folding was preserved
    editor.go_to_line(49)
    qtbot.waitUntil(lambda: folding_panel.folding_status.get(49))

    # Second region to copy/paste
    copy_region(start_line=10, nlines_to_select=12)
    paste_region(start_line=22, nenters=1, paste_line=22)

    # Make the code syntactically correct
    qtbot.keyClicks(editor, "}")

    # Check folding decos are not updated out of the visible buffer
    with pytest.raises(pytestqt.exceptions.TimeoutError):
        qtbot.waitUntil(
            lambda: folding_panel.folding_status.get(62),
            timeout=3000
        )

    # Show expected folded line to get folding updated.
    editor.go_to_line(62)

    # Check folding was preserved
    qtbot.waitUntil(lambda: folding_panel.folding_status.get(62))


def lines_shown(editor):
    """Numbers of the visible lines that the viewport shows."""
    lines = []
    block = editor.firstVisibleBlock()
    offset = editor.contentOffset()
    bottom = editor.viewport().height()
    while (
        block.isValid()
        and editor.blockBoundingGeometry(block).translated(offset).top()
        < bottom
    ):
        if block.isVisible():
            lines.append(block.blockNumber())
        block = block.next()

    return lines


def lines_without_formats(editor):
    """Numbers of the shown lines that have text and no formats."""
    document = editor.document()
    return [
        line
        for line in lines_shown(editor)
        if document.findBlockByNumber(line).text()
        and not document.findBlockByNumber(line).layout().formats()
    ]


@pytest.mark.parametrize("fold", ["one_region", "all_regions"])
def test_folding_colors_the_lines_it_shows(codeeditor, qtbot, fold):
    editor = codeeditor
    editor.toggle_code_folding(True)
    sizes = [300] + [30] * 60
    starts = [sum(sizes[:c]) + c for c in range(len(sizes))]
    editor.set_text(
        "".join(
            f"class A{c}:\n"
            + "".join(f"    x{i} = {i}\n" for i in range(size))
            for c, size in enumerate(sizes)
        )
    )
    qtbot.waitExposed(editor)
    qtbot.waitUntil(lambda: not lines_without_formats(editor))

    editor._update_folding_info(
        [
            lsp.FoldingRange(start_line=start, end_line=start + size)
            for start, size in zip(starts, sizes)
        ]
    )
    editor.apply_code_folding(editor._folding_info)
    folding_panel = editor.panels.get("FoldingPanel")
    if fold == "one_region":
        folding_panel.toggle_fold_trigger(
            editor.document().findBlockByNumber(1)
        )
    else:
        folding_panel.collapse_all()

    assert not editor.document().findBlockByNumber(1).isVisible()
    qtbot.waitUntil(lambda: not lines_without_formats(editor))


def test_fold_all_does_not_read_the_text(codeeditor, mocker):
    """Folding regions does not copy the text of the document."""
    editor = codeeditor
    editor.toggle_code_folding(True)
    editor.set_text("def foo():\n    x = 1\n    return x\n" * 20)
    panel = editor.folding_panel
    panel.folding_regions = {line: line + 2 for line in range(1, 60, 3)}
    panel.folding_status = dict.fromkeys(panel.folding_regions, False)
    get_text = mocker.spy(editor, "toPlainText")

    panel.collapse_all()
    assert get_text.call_count == 0
    assert set(panel._block_decos) == set(range(0, 60, 3))

    block = editor.document().firstBlock()
    visible = []
    while block.isValid():
        if block.isVisible():
            visible.append(block.blockNumber())
        block = block.next()

    assert visible == list(range(0, 61, 3))


def set_folding_ranges(editor, ranges):
    """Set folding ranges given as pairs of lines that start from zero."""
    editor._update_folding_info(
        [
            lsp.FoldingRange(start_line=start, end_line=end)
            for start, end in ranges
        ]
    )
    editor.apply_code_folding(editor._folding_info)


@pytest.mark.parametrize("region", ["first", "middle", "last"])
@pytest.mark.parametrize("nested_folded", [False, True])
def test_fold_updates_the_scrollbar_range(
    codeeditor, qtbot, region, nested_folded
):
    editor = codeeditor
    editor.toggle_code_folding(True)
    n_lines = 300
    editor.set_text("\n".join(["x = 1"] * n_lines))
    qtbot.waitExposed(editor)
    start = {"first": 0, "middle": 150, "last": n_lines - 41}[region]
    set_folding_ranges(editor, [(start, start + 40), (start + 10, start + 30)])
    panel = editor.panels.get("FoldingPanel")
    document = editor.document()
    scrollbar = editor.verticalScrollBar()

    def toggle(line, hidden_lines):
        scrollbar.setValue(scrollbar.maximum())
        panel.toggle_fold_trigger(document.findBlockByNumber(line + 1))
        n_shown = n_lines - hidden_lines
        assert document.documentLayout().documentSize().height() == n_shown
        assert scrollbar.maximum() == n_shown - scrollbar.pageStep()

        # The last visible line can be reached
        scrollbar.setValue(scrollbar.maximum())
        block = document.lastBlock()
        while not block.isVisible():
            block = block.previous()
        assert lines_shown(editor)[-1] == block.blockNumber()

    if nested_folded:
        toggle(start + 10, 20)
    toggle(start, 40)
    toggle(start, 20 if nested_folded else 0)
    if nested_folded:
        toggle(start + 10, 0)


def test_fold_keeps_the_layout_of_other_lines(codeeditor, qtbot):
    editor = codeeditor
    editor.toggle_code_folding(True)
    editor.toggle_wrap_mode(True)
    lines = ["x = 1"] * 300
    lines[150] = "word " * 200
    editor.set_text("\n".join(lines))
    qtbot.waitExposed(editor)
    set_folding_ranges(editor, [(0, 5)])
    block = editor.document().findBlockByNumber(150)
    editor.blockBoundingRect(block)
    n_wrapped = block.lineCount()
    assert n_wrapped > 1

    panel = editor.panels.get("FoldingPanel")
    for __ in range(2):
        panel.toggle_fold_trigger(editor.document().findBlockByNumber(1))
        assert block.lineCount() == n_wrapped


def test_folding_answer_that_arrives_during_a_merge(
    codeeditor, qtbot, monkeypatch
):
    editor = codeeditor
    editor.toggle_code_folding(True)
    editor.set_text("\n".join(["x = 1"] * 30))
    merge_folding = lsp_mixin.merge_folding
    merging = threading.Event()

    def merge_slowly(*args):
        merging.set()
        time.sleep(0.2)
        return merge_folding(*args)

    monkeypatch.setattr(lsp_mixin, "merge_folding", merge_slowly)
    editor.folding_sync_version = editor.text_version
    for end_line in (5, 9):
        editor.handle_response(
            lsp.TEXT_DOCUMENT_FOLDING_RANGE,
            [lsp.FoldingRange(start_line=0, end_line=end_line)],
        )
        assert merging.wait(timeout=2)

    panel = editor.panels.get("FoldingPanel")
    qtbot.waitUntil(lambda: panel.folding_regions == {1: 10}, timeout=2000)
