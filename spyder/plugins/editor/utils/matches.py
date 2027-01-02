# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Search of texts in a document.

Spans are start and end positions in UTF-16 code units, as Qt counts them.
"""

from __future__ import annotations

# Standard library imports
from bisect import bisect_left
import re
import unicodedata

# Local imports
from spyder.utils.qstringhelpers import qstring_length


def find_spans(regexp: re.Pattern, text: str) -> list[tuple[int, int]]:
    """Get the spans of all the matches of a regular expression."""
    return _to_utf16_spans([m.span() for m in regexp.finditer(text)], text)


def find_word_spans(word: str, text: str) -> list[tuple[int, int]]:
    """
    Get the spans of a whole word, with the rules of ``QTextDocument.find``.

    A match stays in one line, a non-breaking space in the text counts as a
    space, only ASCII characters make word boundaries and no letter or number
    can be next to a match.
    """
    if not word or "\n" in word:
        return []

    text = text.replace("\xa0", " ")
    regexp = re.compile(r"\b%s\b" % re.escape(word), re.ASCII)
    spans = []
    match = regexp.search(text)
    while match:
        start, end = match.span()
        if _is_letter_or_number(text[start - 1:start]) or (
            _is_letter_or_number(text[end:end + 1])
        ):
            end += 1
        else:
            spans.append((start, end))

        match = regexp.search(text, end)

    return _to_utf16_spans(spans, text)


def _is_letter_or_number(char: str) -> bool:
    """Check a character as ``QChar``, which holds a single code unit."""
    return (
        bool(char)
        and char <= "\uffff"
        and unicodedata.category(char)[0] in "LN"
    )


def _to_utf16_spans(
    spans: list[tuple[int, int]], text: str
) -> list[tuple[int, int]]:
    """Convert spans in characters to spans in UTF-16 code units."""
    if len(text) == qstring_length(text):
        return spans

    wide = [m.start() for m in re.finditer("[\U00010000-\U0010ffff]", text)]
    return [
        (start + bisect_left(wide, start), end + bisect_left(wide, end))
        for start, end in spans
    ]
