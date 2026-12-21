# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#
"""Tests for rich_text.py"""

# Third party imports
from qtpy.QtGui import (
    QColor,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextLayout,
)

# Local imports
from spyder.plugins.editor.utils.rich_text import (
    NewLine,
    selection_to_rtf,
    yield_spans,
)


def make_format(color):
    text_format = QTextCharFormat()
    text_format.setForeground(QColor(color))
    return text_format


def set_formats(block, ranges):
    format_ranges = []
    for start, length, color in ranges:
        format_range = QTextLayout.FormatRange()
        format_range.start = start
        format_range.length = length
        format_range.format = make_format(color)
        format_ranges.append(format_range)

    block.layout().setFormats(format_ranges)


def get_spans(cursor, normal_format):
    return [
        "\n" if isinstance(span, NewLine) else
        (span, text_format.foreground().color().name())
        for text_format, span in yield_spans(cursor, normal_format)
    ]


def test_yield_spans(qtbot):
    """Spans cover the selected text, with the normal format between
    format ranges and the last of overlapping ranges."""
    document = QTextDocument("def f(\U0001F600):\nreturn x")
    first = document.firstBlock()
    # Overlapping ranges, in code units, with a surrogate pair at 6.
    set_formats(first, [(0, 3, "#ff0000"), (0, 1, "#00ff00"),
                        (6, 2, "#0000ff")])
    set_formats(first.next(), [(0, 6, "#ff0000")])
    cursor = QTextCursor(document)
    cursor.setPosition(1)
    cursor.setPosition(document.characterCount() - 2, QTextCursor.KeepAnchor)

    assert get_spans(cursor, make_format("#ffffff")) == [
        ("ef", "#ff0000"),
        (" f(", "#ffffff"),
        ("\U0001F600", "#0000ff"),
        ("):", "#ffffff"),
        "\n",
        ("return", "#ff0000"),
        (" ", "#ffffff"),
    ]


def test_selection_to_rtf_without_formats(qtbot):
    """Text without format ranges and an empty document make RTF."""
    normal_format = make_format("#ffffff")
    document = QTextDocument("first line\n\nsecond line")
    cursor = QTextCursor(document)
    cursor.select(QTextCursor.Document)
    rtf = selection_to_rtf(cursor, normal_format, "#000000")
    assert b"\\cf1 first line\\\n\\\n\\i0\\b0\\cf1 second line}" in rtf

    empty = QTextCursor(QTextDocument())
    rtf = selection_to_rtf(empty, normal_format, "#000000")
    assert rtf.startswith(b"{\\rtf1{\\fonttbl")
