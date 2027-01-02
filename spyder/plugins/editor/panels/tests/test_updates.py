# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the work that panels do when the editor updates a few rows."""

from lsprotocol import types as lsp
import pytest
from qtpy.QtCore import Qt
from qtpy.QtGui import QFont, QPainter, QTextCursor
from qtpy.QtWidgets import QApplication

from spyder.plugins.editor.panels import indentationguides, linenumber
from spyder.plugins.editor.widgets.codeeditor import CodeEditor
from spyder.utils.test import PaintRecorder


def get_painted_lines(editor, paints):
    """Numbers of the visible lines that ``paints`` saw painted, from 0."""
    return [
        line
        for line in range(len(editor.visible_blocks))
        if paints.region.intersects(get_row(editor, line))
    ]


def get_row(editor, line):
    """Rectangle of a line in the viewport, without its first and last row."""
    block = editor.document().findBlockByNumber(line)
    geometry = editor.blockBoundingGeometry(block).translated(
        editor.contentOffset()
    )
    return geometry.toAlignedRect().adjusted(0, 2, 0, -2)


def blink(editor):
    editor._on_cursor_blinktimer_timeout()
    QApplication.processEvents()


@pytest.fixture
def editor(qtbot):
    widget = CodeEditor(None)
    widget.setup_editor(
        linenumbers=True,
        markers=True,
        scrollflagarea=True,
        indent_guides=True,
        edge_line=True,
        font=QFont("Courier New", 10),
        color_scheme="spyder_themes.spyder/dark",
        language="Python",
    )
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    # A letter typed at the end of these lines changes no color.
    widget.set_text("".join(f"x{line} = foo\n" for line in range(200)))
    widget.show()
    qtbot.waitExposed(widget)
    qtbot.wait(50)
    return widget


def go_to_line_end(editor, line):
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(line).position())
    cursor.movePosition(QTextCursor.EndOfBlock)
    editor.setTextCursor(cursor)
    QApplication.processEvents()


def test_line_numbers_draw_only_the_updated_rows(editor, monkeypatch):
    # With wrapped lines every number is drawn on its own.
    editor.toggle_wrap_mode(True)
    QApplication.processEvents()
    drawn = []

    class Painter(QPainter):
        def drawText(self, *args):
            drawn.append(args[-1])
            super().drawText(*args)

    monkeypatch.setattr(linenumber, "QPainter", Painter)
    area = editor.linenumberarea
    top, number, _ = editor.visible_blocks[5]
    area.repaint(0, top, area.width(), editor.fontMetrics().height())

    assert str(number) in drawn
    assert len(drawn) <= 3

    drawn.clear()
    area.repaint()
    assert len(drawn) == len(editor.visible_blocks)


@pytest.mark.parametrize("column", [0, 8])
def test_cursor_move_paints_the_numbers_of_both_lines(editor, qtbot, column):
    # Without these only the area of the cursor is updated.
    editor.set_highlight_current_line(False)
    editor.set_occurrence_highlighting(False)
    editor.set_highlight_current_cell(False)
    cursor = editor.textCursor()
    cursor.setPosition(
        editor.document().findBlockByNumber(3).position() + column
    )
    editor.setTextCursor(cursor)
    qtbot.wait(50)
    paints = PaintRecorder(editor.linenumberarea)

    qtbot.keyClick(editor, Qt.Key_Down)
    qtbot.wait(50)
    assert get_painted_lines(editor, paints) == [3, 4]


def test_typed_letter_does_not_place_floating_panels(editor, qtbot):
    go_to_line_end(editor, 3)
    guides = editor.indent_guides
    assert guides.isVisible()
    calls = []
    set_geometry = guides.set_geometry

    def record(crect):
        calls.append(crect)
        set_geometry(crect)

    guides.set_geometry = record
    qtbot.keyClicks(editor, "a")
    QApplication.processEvents()
    assert calls == []

    editor.resize(420, 300)
    QApplication.processEvents()
    assert calls


def test_floating_panels_follow_the_horizontal_scroll(editor, qtbot):
    go_to_line_end(editor, 3)
    guides = editor.indent_guides
    left = guides.x()

    qtbot.keyClicks(editor, "y" * 120)
    QApplication.processEvents()
    assert editor.horizontalScrollBar().value() > 0
    assert guides.x() < left

    moved = guides.x()
    guides.set_geometry(editor.contentsRect())
    assert guides.x() == moved


def test_scrollflag_is_painted_when_its_picture_can_change(editor, qtbot):
    go_to_line_end(editor, 3)
    qtbot.wait(50)
    paints = PaintRecorder(editor.scrollflagarea)

    qtbot.keyClicks(editor, "a")
    QApplication.processEvents()
    assert paints.count == 0

    # A new line moves the flags of the lines after it.
    qtbot.keyClick(editor, Qt.Key_Return)
    QApplication.processEvents()
    assert paints.count > 0

    # The flags keep their places when the text scrolls.
    editor.process_todo([("note", 100)])
    flags = editor.scrollflagarea
    flags.update_flags.flush()
    flags._update_flags_thread.wait()
    QApplication.processEvents()
    picture = flags.grab().toImage()
    paints.clear()
    editor.verticalScrollBar().setValue(20)
    QApplication.processEvents()
    assert editor.verticalScrollBar().value() == 20
    # Qt 6 updates the first column of pixels with the viewport next to it.
    assert paints.region.boundingRect().width() <= 1
    assert flags.grab().toImage() == picture


def test_scrollflag_is_painted_when_text_is_found(editor, qtbot):
    flags = editor.scrollflagarea

    def update_flags_now():
        flags.update_flags.flush()
        flags._update_flags_thread.wait()
        qtbot.wait(50)

    go_to_line_end(editor, 3)
    update_flags_now()
    assert not flags._flags_changed
    paints = PaintRecorder(flags)

    editor.highlight_found_results("x1", word=False, regexp=False)
    assert editor.found_results
    assert flags._flags_changed
    update_flags_now()
    assert paints.count > 0


def test_scrollflag_without_scrollbar_is_painted_with_its_rows(editor, qtbot):
    editor.set_text("x = 1\ny = 2\n")
    QApplication.processEvents()
    assert editor.verticalScrollBar().maximum() == 0
    go_to_line_end(editor, 0)
    qtbot.wait(50)
    paints = PaintRecorder(editor.scrollflagarea)

    qtbot.keyClicks(editor, "a")
    QApplication.processEvents()
    assert paints.count > 0


def test_indent_guides_measure_only_the_visible_regions(
    editor, qtbot, monkeypatch
):
    editor.set_text("def f():\n    a = 1\n    return a\n" * 200)
    editor._update_folding_info(
        [
            lsp.FoldingRange(start_line=line, end_line=line + 2)
            for line in range(0, 600, 3)
        ]
    )
    measured = []
    compute_whitespace = editor.compute_whitespace

    def record(line):
        measured.append(line)
        return compute_whitespace(line)

    monkeypatch.setattr(editor, "compute_whitespace", record)
    drawn = []

    class Painter(QPainter):
        def drawLine(self, *args):
            drawn.append(args)
            super().drawLine(*args)

    monkeypatch.setattr(indentationguides, "QPainter", Painter)
    editor.apply_code_folding(editor._folding_info)
    editor.indent_guides.repaint()

    first, last = editor.get_visible_block_numbers()
    n_regions = len(range(first // 3, last // 3 + 1))
    assert 0 < len(measured) <= 2 * (n_regions + 1)

    # There is a guide next to the body of each function
    assert 0 <= n_regions - len(drawn) <= 1


@pytest.fixture
def blinking_editor(editor, qtbot):
    """Editor whose cursors only blink when a test calls ``blink``."""
    editor.toggle_multi_cursor(True)
    go_to_line_end(editor, 3)
    # Later updates of the editor would repaint it.
    qtbot.wait(700)
    editor.cursor_blink_timer.stop()
    editor.cursor_blink_state = False
    editor.viewport().update()
    QApplication.processEvents()
    return editor


def add_cursor(editor, line):
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(line).position())
    editor.extra_cursors.append(cursor)


def test_blink_paints_only_the_lines_with_cursors(blinking_editor):
    editor = blinking_editor
    paints = PaintRecorder(editor.viewport())
    panels = [PaintRecorder(editor.linenumberarea), PaintRecorder(editor.scrollflagarea)]
    add_cursor(editor, 6)
    # This one is not in the visible part of the text.
    add_cursor(editor, 150)

    for _ in range(3):
        paints.clear()
        blink(editor)
        assert get_painted_lines(editor, paints) == [3, 6]

    assert [panel.count for panel in panels] == [0, 0]


def test_blink_erases_the_cursors_drawn_before(blinking_editor):
    editor = blinking_editor
    paints = PaintRecorder(editor.viewport())
    add_cursor(editor, 6)
    add_cursor(editor, 8)
    blink(editor)
    assert editor.cursor_blink_state

    # Nothing paints the lines of the cursors when these are removed.
    editor.extra_cursors = []
    paints.clear()
    blink(editor)
    assert get_painted_lines(editor, paints) == [3, 6, 8]

    paints.clear()
    blink(editor)
    assert get_painted_lines(editor, paints) == [3]


def test_blink_follows_the_cursor_when_the_view_scrolls(
    blinking_editor, qtbot
):
    editor = blinking_editor
    paints = PaintRecorder(editor.viewport())
    blink(editor)

    editor.verticalScrollBar().setValue(2)
    qtbot.wait(200)
    blink(editor)
    paints.clear()
    blink(editor)
    assert paints.region.boundingRect().contains(get_row(editor, 3))
    assert not paints.region.intersects(get_row(editor, 5))

    editor.verticalScrollBar().setValue(50)
    qtbot.wait(200)
    blink(editor)
    paints.clear()
    blink(editor)
    assert paints.count == 0


def test_blink_with_a_cursor_in_a_hidden_line(blinking_editor):
    editor = blinking_editor
    paints = PaintRecorder(editor.viewport())
    add_cursor(editor, 6)
    editor.document().findBlockByNumber(6).setVisible(False)

    blink(editor)
    assert get_painted_lines(editor, paints) == [3]


def test_cursor_blink_of_qt_does_not_paint_the_side_panels(
    blinking_editor, qtbot
):
    editor = blinking_editor
    paints = PaintRecorder(editor.linenumberarea)
    areas = []
    editor.updateRequest.connect(lambda rect, dy: areas.append(rect))

    # Qt updates the area of its cursor when the cursor moves.
    qtbot.keyClick(editor, Qt.Key_Left)
    qtbot.keyClick(editor, Qt.Key_Right)
    QApplication.processEvents()
    area = areas[-1]
    assert area.width() < 20 and area.contains(editor.cursorRect())

    paints.clear()
    editor.updateRequest.emit(area, 0)
    QApplication.processEvents()
    assert paints.count == 0

    area.setWidth(100)
    editor.updateRequest.emit(area, 0)
    QApplication.processEvents()
    assert paints.count == 1


def test_folded_lines_are_not_visited_to_find_the_visible_ones(editor):
    document = editor.document()
    folding = editor.folding_panel
    for start, end in [(3, 100), (102, 104), (110, 200)]:
        block = document.findBlockByNumber(start)
        folding.fold_region(block, start, end)
    folding._refresh_editor_and_scrollbars()
    visited = []
    get_rect = editor.blockBoundingRect

    def record(block):
        visited.append(block.blockNumber())
        return get_rect(block)

    editor.blockBoundingRect = record
    editor.update_visible_blocks(None)

    height = int(get_rect(document.firstBlock()).height())
    top = editor.visible_blocks[0][0]
    lines = [0, 1, 2, 100, 101, 104, 105, 106, 107, 108, 109, 200]
    assert [
        (block_top, line, block.blockNumber())
        for block_top, line, block in editor.visible_blocks
    ] == [
        (top + index * height, line + 1, line)
        for index, line in enumerate(lines)
    ]
    assert len(visited) <= len(lines) + 2

    folding.unfold_region(document.findBlockByNumber(3), 3, 100)
    folding._refresh_editor_and_scrollbars()
    editor.update_visible_blocks(None)
    assert [line for _, line, _ in editor.visible_blocks] == list(
        range(1, len(editor.visible_blocks) + 1)
    )


def test_flags_are_listed_only_after_a_change(editor, qtbot):
    flags = editor.scrollflagarea
    thread = flags._update_flags_thread
    starts = []
    thread.started.connect(lambda: starts.append(1))

    def finish_update():
        """Run the scheduled update, if any."""
        starts.clear()
        if flags.update_flags._timer.isActive():
            flags.update_flags.flush()
        thread.wait()
        QApplication.processEvents()
        return len(starts)

    go_to_line_end(editor, 3)
    finish_update()
    flags.update_flags._timer.stop()

    go_to_line_end(editor, 5)
    assert finish_update() == 0

    qtbot.keyClicks(editor, "a")
    assert finish_update() == 1
    flags.update_flags._timer.stop()

    # A cursor move puts off an update of the flags that is needed.
    editor.process_todo([("note", 100)])
    go_to_line_end(editor, 6)
    assert flags._flags_changed
    assert finish_update() == 1
    assert [
        block.blockNumber() for block in flags._dict_flag_list["todo"]
    ] == [99]


def test_equal_todos_do_not_update_the_flags(editor, qtbot):
    document = editor.document()

    def get_todos():
        return [
            (line, document.findBlockByNumber(line).userData().todo)
            for line in range(document.blockCount())
            if document.findBlockByNumber(line).userData()
            and document.findBlockByNumber(line).userData().todo
        ]

    updates = []
    editor.sig_flags_changed.connect(lambda: updates.append(1))
    paints = PaintRecorder(editor.linenumberarea)
    editor.process_todo([("one", 3), ("two", 6)])
    QApplication.processEvents()
    assert get_todos() == [(2, "one"), (5, "two")]
    assert len(updates) == 1
    assert paints.count == 1

    editor.process_todo([("one", 3), ("two", 6)])
    QApplication.processEvents()
    assert len(updates) == 1
    assert paints.count == 1

    editor.process_todo([("one", 3), ("three", 6)])
    assert get_todos() == [(2, "one"), (5, "three")]
    assert len(updates) == 2

    # Lines that were replaced have no TODO, although the results are equal.
    editor.set_text(editor.toPlainText())
    assert get_todos() == []
    editor.process_todo([("one", 3), ("three", 6)])
    assert get_todos() == [(2, "one"), (5, "three")]

    editor.process_todo([])
    assert get_todos() == []

    # The results of a text with more lines than this one.
    editor.process_todo([("one", 3), ("far", 10**6)])
    assert get_todos() == [(2, "one")]
    assert len(editor._document_todos) == 1
