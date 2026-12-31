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
from spyder.plugins.editor.panels.utils import (
    FoldingRegion, collect_folding_regions, merge_folding
)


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


FUNCTIONS = [
    ["def read(path):", "    with open(path) as f:", "        return f", ""],
    ["def add(a, b):", "    return a + b", ""],
    ["def add(a, b):", "    return a + b", ""],
    [
        "class Editor:",
        "    def first(self):",
        "        self.value = 1",
        "",
        "    def second(self):",
        "        print('second method')",
        "",
    ],
]


def merge_blocks(blocks, tree=None, root=None):
    lines = [line for block in blocks for line in block]
    return merge_lines(lines, tree, root)


def get_folded_lines(root):
    regions, nesting, levels, status = collect_folding_regions(root)
    return [line for line in regions if status[line]]


@pytest.mark.parametrize(
    "folded, blocks, expected",
    [
        # Nothing changes
        ([1, 8, 15], FUNCTIONS, [1, 8, 15]),
        # A line is added at the top
        ([1, 8, 15], [[""], *FUNCTIONS], [2, 9, 16]),
        # A region is added at the top
        ([1, 8, 15], [["class A:", "    b = 1", ""], *FUNCTIONS], [4, 11, 18]),
        # The first of two equal regions is removed
        ([1, 5, 11], [FUNCTIONS[0], *FUNCTIONS[2:]], [1, 5, 8]),
        # A region is renamed
        (
            [1, 11],
            [["def read(path):", *FUNCTIONS[0][1:]], *FUNCTIONS[1:]],
            [1, 11],
        ),
        # A line is added to the last method of a folded class
        (
            [11, 15],
            [*FUNCTIONS[:3], [*FUNCTIONS[3][:6], "        pass", ""]],
            [11, 15],
        ),
        # The class is removed
        ([5, 11, 15], FUNCTIONS[:3], [5]),
    ],
)
def test_merge_folding_keeps_folded_regions(folded, blocks, expected):
    tree, root = merge_blocks(FUNCTIONS)
    status = collect_folding_regions(root)[3]
    assert list(status) == [1, 5, 8, 11, 12, 15]
    for line in folded:
        status[line] = True

    __, root = merge_blocks(blocks, tree, root)
    assert get_folded_lines(root) == expected


def test_collect_folding_regions_of_nested_ranges():
    lines = [""] * 20
    ranges = [(12, 14), (0, 10), (1, 4), (5, 9), (0, 3), (6, 7), (15, 15)]
    __, root = merge_folding(
        [lsp.FoldingRange(start, end) for start, end in ranges],
        lines, "\n", IntervalTree(), FoldingRegion(None, None)
    )
    regions, nesting, levels, __ = collect_folding_regions(root)

    assert list(regions) == [1, 2, 6, 7, 13]
    assert regions == {1: 11, 2: 5, 6: 10, 7: 8, 13: 15}
    assert nesting == {1: 1, 2: 1, 6: 1, 7: 6, 13: -1}
    assert levels == {1: 1, 2: 2, 6: 2, 7: 3, 13: 0}


def test_merge_folding_keeps_the_tree_of_unchanged_ranges():
    lines = ["def first():", "    return 100", "", "def second():", "    pass"]
    tree, root = merge_lines(lines)

    edited = [lines[0], "    return 101", *lines[2:]]
    new_tree, new_root = merge_lines(edited, tree, root)

    assert new_tree is tree
    assert new_root is root
    assert root.children[0].text == "\n".join(edited[:2])


def test_merge_folding_does_not_visit_all_regions_to_add_one(monkeypatch):
    """The work to add a region doesn't grow with the number of regions."""
    reads = []

    def get_range(region):
        reads.append(region)
        return region.__dict__["fold_range"]

    def set_range(region, value):
        region.__dict__["fold_range"] = value

    lines = []
    for number in range(400):
        lines += [f"def function_{number}():", "    return 1", ""]
    tree, root = merge_lines(lines)

    monkeypatch.setattr(
        FoldingRegion, "fold_range", property(get_range, set_range),
        raising=False
    )
    merge_lines(["class A:", "    b = 1", "", *lines], tree, root)
    assert len(reads) < 20 * 400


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
