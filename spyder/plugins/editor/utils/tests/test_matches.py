# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""Tests for matches.py."""

# Standard library imports
import random
import re

# Third party imports
import pytest
from qtpy.QtCore import QRegularExpression
from qtpy.QtGui import QTextCursor, QTextDocument

# Local imports
from spyder.api.highlighting.patterns import get_span
from spyder.plugins.editor.utils.matches import find_spans, find_word_spans


PIECES = [
    "ab", "Ab", "a", "b", "_", "1", " ", "\xa0", "\t", ".", "(", "\n", "é",
    "ß", "Ⅷ", "²", "\u0301", "𝐚", "😀", "名",
]


def find_word_spans_with_qt(document, word):
    """Spans of a word according to QTextDocument.find."""
    flags = QTextDocument.FindCaseSensitively | QTextDocument.FindWholeWords
    regexp = QRegularExpression(r"\b%s\b" % QRegularExpression.escape(word))
    spans = []
    cursor = document.find(regexp, QTextCursor(document), flags)
    while not cursor.isNull():
        spans.append((cursor.selectionStart(), cursor.selectionEnd()))
        cursor = document.find(regexp, cursor, flags)

    return spans


@pytest.mark.parametrize("seed", range(10))
def test_find_word_spans_matches_qt(qapp, seed):
    """Words are found at the positions that QTextDocument.find gives."""
    rng = random.Random(seed)
    for _ in range(100):
        document = QTextDocument()
        document.setPlainText("".join(rng.choices(PIECES, k=80)))
        text = document.toPlainText()
        for size in (1, 1, 2, 3):
            word = "".join(rng.choices(PIECES, k=size)).strip()
            # Qt skips the rest of a line after a match that it rejects before
            # a surrogate pair.
            rejected = "[éßⅧ²名]" + re.escape(word) + "[😀𝐚]"
            if word and not re.search(rejected, text):
                assert find_word_spans(word, text) == (
                    find_word_spans_with_qt(document, word)
                ), (word, text)


@pytest.mark.parametrize("seed", range(5))
def test_find_spans_counts_utf16_units(seed):
    """Spans count the code units before each match."""
    rng = random.Random(seed)
    for _ in range(100):
        text = "".join(rng.choices(PIECES, k=80))
        for pattern in ("a", r"\bab\b", "^.", "a*", r"\n+", "😀", "[^ab]+$"):
            regexp = re.compile(pattern, re.IGNORECASE | re.MULTILINE)
            assert find_spans(regexp, text) == [
                get_span(match) for match in regexp.finditer(text)
            ]
