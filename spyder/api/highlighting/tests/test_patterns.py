# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for patterns.py."""

# Standard library imports
import random

# Third party imports
import pytest

# Local imports
from spyder.api.highlighting.patterns import (
    DEFAULT_COMPILED_PATTERNS,
    DEFAULT_PATTERNS,
    LinkPatterns,
    compile_patterns,
)


def list_links(patterns, text):
    return [
        (match.span(), match.lastgroup, match.groupdict())
        for match in patterns.finditer(text)
    ]


@pytest.mark.parametrize(
    "text, links",
    [
        ("see spyder-ide/spyder#12.", ["spyder-ide/spyder#12"]),
        ("(gh:a/b#1)", ["gh:a/b#1"]),
        ("xgh:a/b#1 xgh-23", ["gh:a/b#1", "gh-23"]),
        ("/b#1 #2 a/#3", ["/b#1", "a/#3"]),
        ("ABc@d.org éa@b.org", ["c@d.org", "a@b.org"]),
        ("xmailto: a@b.org", ["mailto: a@b.org"]),
        # Links that start inside a word, where another link ends.
        ("a/b#1c/d#2", ["a/b#1", "c/d#2"]),
        ("a/b#1/d#2", ["a/b#1", "/d#2"]),
        ("a@b.companyx/y#1", ["a@b.compan", "yx/y#1"]),
        ("gh-1.a@b.org", ["gh-1", ".a@b.org"]),
        ("https://a.org/b file:///c d", ["https://a.org/b", "file:///c"]),
    ],
)
def test_links(text, links):
    matches = DEFAULT_COMPILED_PATTERNS.finditer(text)
    assert [match[0] for match in matches] == links


@pytest.mark.parametrize("seed", range(6))
def test_links_are_the_ones_of_a_search_from_every_character(seed):
    rng = random.Random(seed)
    pieces = [
        "gh:", "gl:", "bb:", "gh-", "bb-", "/", "/", "#", "#1", "#23", "a/b#4",
        "mailto:", "mailto: ", "@", "@", "a@b.org", "@c.company", ".", ".",
        "-", "_", "a", "bc", "D", "é", "😀", "0", "9", " ", " ", "\t", '"',
        "'", "^", "(", "http://", "https://x.org", "file://", "file:///y", "=",
    ]
    # More patterns, with some that match inside words and empty texts.
    more_patterns = [{}, {"code": r"[a-c]\d"}, {"any": r"\b\w?|9*"}]

    for patterns in more_patterns:
        patterns = {**DEFAULT_PATTERNS, **patterns}
        links = LinkPatterns(patterns)
        reference = compile_patterns(patterns)
        for _ in range(3000):
            text = "".join(rng.choices(pieces, k=rng.randrange(1, 14)))
            assert list_links(links, text) == list_links(reference, text)


@pytest.mark.parametrize("text", ["aa/b#1", "aa@b.org"])
def test_link_search_does_not_start_inside_a_word(text):
    pattern = DEFAULT_COMPILED_PATTERNS._from_word_start

    assert pattern.match(text, 0)[0] == text
    assert pattern.match(text, 1) is None
