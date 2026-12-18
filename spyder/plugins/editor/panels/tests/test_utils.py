# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the code folding utilities of the editor panels."""

# Standard library imports
import ast
import random

# Third-party imports
from intervaltree import IntervalTree
from lsprotocol import types as lsp
import pytest
import textdistance

# Local imports
from spyder.plugins.editor.panels import utils
from spyder.plugins.editor.panels.utils import FoldingRegion, merge_folding


def get_folding_ranges(text):
    """Folding ranges of the classes and functions of ``text``."""
    return [
        lsp.FoldingRange(
            start_line=node.lineno - 1, end_line=node.end_lineno - 1
        )
        for node in ast.walk(ast.parse(text))
        if isinstance(node, (ast.ClassDef, ast.FunctionDef))
    ]


def merge_lines(lines, tree=None, root=None):
    if tree is None:
        tree, root = IntervalTree(), FoldingRegion(None, None)

    return merge_folding(
        get_folding_ranges("\n".join(lines)), lines, "\n", tree, root
    )


def test_merge_folding_compares_only_texts_that_can_match(monkeypatch):
    """
    An edit inside a class changes its text. The regions after it keep
    theirs, so only the class needs its distance computed.
    """
    lines = ["class Editor:"]
    for number in range(40):
        lines += [f"    def method_{number}(self):", "        return 1", ""]
    tree, root = merge_lines(lines)

    calls = []
    similarity = textdistance.hamming.normalized_similarity

    def count_calls(first, second):
        calls.append((first, second))
        return similarity(first, second)

    monkeypatch.setattr(
        textdistance.hamming, "normalized_similarity", count_calls
    )
    edited = lines[:3] + ["        value = 2"] + lines[3:]
    merge_lines(edited, tree, root)

    assert len(calls) == 1


@pytest.mark.parametrize(
    "first, second",
    [
        ("", ""),
        ("", "a"),
        ("abcde", "abcde"),
        ("abcdefghij", "abcdefgh"),
        ("abcdefghij", "abcdefg"),
        ("abcdefghij", "abcdefgX"),
        ("abcdefghij", "Xbcdefgh"),
    ],
)
def test_is_similar_text_matches_the_hamming_threshold(first, second):
    """The shortcuts give the answer of the Hamming similarity."""
    expected = (
        textdistance.hamming.normalized_similarity(first, second)
        >= utils.FOLDING_SIMILARITY
    )
    assert utils.is_similar_text(first, second) == expected
    assert utils.is_similar_text(second, first) == expected


def test_is_similar_text_matches_the_hamming_threshold_on_random_texts():
    generator = random.Random(0)
    for _ in range(2000):
        first = "".join(
            generator.choice("ab") for _ in range(generator.randint(0, 12))
        )
        second = "".join(
            generator.choice("ab") for _ in range(generator.randint(0, 12))
        )
        expected = (
            textdistance.hamming.normalized_similarity(first, second)
            >= utils.FOLDING_SIMILARITY
        )
        assert utils.is_similar_text(first, second) == expected, (
            first, second
        )
