# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Patterns of the links that editors underline and open."""

from __future__ import annotations

# Standard library imports
import re
from collections.abc import Iterator

# Local imports
from spyder.utils.qstringhelpers import qstring_length


DEFAULT_PATTERNS = {
    'file':
        r'file:///?(?:[\S]*)',
    'issue':
        (r'(?:(?:(?:gh:)|(?:gl:)|(?:bb:))?[\w\-_]*/[\w\-_]*#\d+)|'
         r'(?:(?:(?:gh-)|(?:gl-)|(?:bb-))\d+)'),
    'mail':
        r'(?:mailto:\s*)?([a-z0-9_\.-]+)@([\da-z\.-]+)\.([a-z\.]{2,6})',
    'url':
        r"https?://([\da-z\.-]+)\.([a-z\.]{2,6})([/\w\.-]*)[^ ^'^\"]+",
}

WORD_START_PATTERNS = {
    'issue':
        (r'(?:(?:(?:gh:)|(?:gl:)|(?:bb:)|(?<![\w\-]))[\w\-_]*/[\w\-_]*#\d+)|'
         r'(?:(?:(?:gh-)|(?:gl-)|(?:bb-))\d+)'),
    'mail':
        (r'(?:mailto:\s*|(?<![a-z0-9_\.-]))'
         r'([a-z0-9_\.-]+)@([\da-z\.-]+)\.([a-z\.]{2,6})'),
}
"""Patterns of :data:`DEFAULT_PATTERNS` that do not start inside a word."""


def get_span(match, key=None):
    """Span of a match in UTF-16 code units, as ``QString`` counts them."""
    if key is not None:
        start, end = match.span(key)
    else:
        start, end = match.span()
    start16 = qstring_length(match.string[:start])
    end16 = start16 + qstring_length(match.string[start:end])
    return start16, end16


def compile_patterns(patterns: dict[str, str]) -> re.Pattern:
    """Regular expression with one named group for each of ``patterns``."""
    return re.compile(
        "|".join(f"(?P<{key}>{value})" for key, value in patterns.items())
    )


class LinkPatterns:
    """Finds the matches of a dictionary of patterns in linear time.

    ``patterns`` holds :data:`DEFAULT_PATTERNS` and can hold more patterns.
    The issue and mail patterns match from the first character of a word
    when they match from a later one. A search that also tries the later
    ones reads the rest of a long word once per character.
    """

    def __init__(self, patterns: dict[str, str]):
        self._anywhere = compile_patterns(patterns)
        self._from_word_start = compile_patterns(
            {**patterns, **WORD_START_PATTERNS}
        )

    def finditer(self, text: str) -> Iterator[re.Match]:
        """Matches in ``text``, as ``re.Pattern.finditer`` gives them."""
        matches = self._from_word_start.finditer(text)
        while match := next(matches, None):
            yield match
            while match.end() > match.start():
                # Another match can start where this one ends, inside a word.
                end = match.end()
                match = self._anywhere.match(text, end)
                if match is None or match.end() == end:
                    break

                yield match
                matches = self._from_word_start.finditer(text, match.end())


DEFAULT_COMPILED_PATTERNS = LinkPatterns(DEFAULT_PATTERNS)
