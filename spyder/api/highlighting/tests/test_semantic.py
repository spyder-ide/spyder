# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the semantic tokens of language servers."""

# Standard library imports
import random
import re

# Third party imports
import pytest

# Local imports
from spyder.api.highlighting.semantic import (
    SemanticLines,
    decode_semantic_tokens,
    translate_semantic_tokens,
)
from spyder.api.highlighting.session import SyntaxSession
from spyder.api.highlighting.tokens import (
    SEMANTIC_TOKEN_MODIFIERS,
    SEMANTIC_TOKEN_TYPES,
    TokenKind as K,
)


TIMEOUT = 10


def type_index(name):
    return SEMANTIC_TOKEN_TYPES.index(name)


def modifier_bits(*names):
    return sum(1 << SEMANTIC_TOKEN_MODIFIERS.index(name) for name in names)


def test_decode_semantic_tokens():
    data = [
        # Line 2
        2, 4, 3, type_index("function"), modifier_bits("definition"),
        0, 4, 1, type_index("parameter"), 0,
        0, 3, 5, type_index("variable"), 0,
        0, 6, 4, type_index("parameter"), modifier_bits("selfParameter"),
        # Line 3
        1, 8, 3, type_index("function"), modifier_bits("defaultLibrary"),
        0, 4, 2, type_index("variable"), modifier_bits("readonly"),
        0, 3, 0, type_index("class"), 0,
        0, 1, 4, len(SEMANTIC_TOKEN_TYPES), 0,
        # Line 7
        4, 0, 6, type_index("namespace"), 0,
    ]  # fmt: skip

    assert decode_semantic_tokens(data) == {
        2: [(4, 3, K.DEFINITION), (8, 1, K.PARAMETER), (17, 4, K.INSTANCE)],
        3: [(8, 3, K.BUILTIN), (12, 2, K.CONSTANT)],
        7: [(0, 6, K.NAMESPACE)],
    }
    assert decode_semantic_tokens([]) == {}

    with pytest.raises(ValueError, match="groups of 5 integers, not 4"):
        decode_semantic_tokens([0, 0, 1, 0])


def test_translate_semantic_tokens():
    types = ["comment", "serverOnly", "class"]
    modifiers = ["static", "definition", "defaultLibrary"]
    data = [
        0, 0, 2, 2, 0b110,
        1, 3, 4, 1, 0b001,
        0, 5, 1, 0, 0,
        0, 2, 1, 9, 0,
    ]  # fmt: skip

    assert translate_semantic_tokens(data, types, modifiers) == [
        0, 0, 2, type_index("class"),
        modifier_bits("definition", "defaultLibrary"),
        1, 3, 4, len(SEMANTIC_TOKEN_TYPES), 0,
        0, 5, 1, type_index("comment"), 0,
        0, 2, 1, len(SEMANTIC_TOKEN_TYPES), 0,
    ]  # fmt: skip

    assert decode_semantic_tokens(
        translate_semantic_tokens(data, types, modifiers)
    ) == {0: [(0, 2, K.DEFINITION)], 1: [(8, 1, K.COMMENT)]}


def _position(lines, rng):
    line = rng.randrange(len(lines))
    return line, rng.randrange(len(lines[line]) + 1)


def test_tokens_follow_replacements():
    rng = random.Random(42)
    lines = ["alpha beta gamma", "", "delta  epsilon", "zeta eta theta iota"]

    for _ in range(400):
        words = {
            (line, match.start(), match.end() - match.start()): match.group()
            for line, text in enumerate(lines)
            for match in re.finditer(r"[a-z]+", text)
        }
        semantic = SemanticLines()
        by_line = {}
        for line, start, length in words:
            by_line.setdefault(line, []).append((start, length, 1))
        semantic.set(by_line)

        start, end = sorted([_position(lines, rng), _position(lines, rng)])
        if rng.random() < 0.4:
            end = start
        inserted = rng.choice(["", "x", " ", "\n", "new\nline ", "a\n\nb"])

        new = (
            lines[start[0]][: start[1]] + inserted + lines[end[0]][end[1] :]
        ).split("\n")
        new_lines = lines[: start[0]] + new + lines[end[0] + 1 :]
        new_end = (
            start[0] + len(new) - 1,
            len(new[-1]) - len(lines[end[0]][end[1] :]),
        )
        semantic.follow_replacement((*start, *end, *new_end))

        # A word keeps its token if no part of it was replaced.
        untouched = sorted(
            word
            for (line, column, length), word in words.items()
            if (line, column + length) <= start or (line, column) >= end
        )
        found = sorted(
            new_lines[line][column : column + length]
            for line in range(len(new_lines))
            for column, length, _ in semantic.get_line(line)
        )
        assert found == untouched

        if len(new_lines) < 12 and sum(map(len, new_lines)) < 200:
            lines = new_lines


def request(session, start_line, end_line):
    answer = session.request_tokens(start_line, end_line).result(TIMEOUT)
    return [
        [(start, length, kind) for start, length, kind, _ in line]
        for line in answer.lines
    ]


def test_session_paints_semantic_tokens_over_syntax_tokens():
    session = SyntaxSession("python", "import os\nx = os.sep\n", version=1)
    syntax = request(session, 0, 2)
    assert (0, 1, K.PARAMETER) not in syntax[1]

    data = [
        1, 0, 1, type_index("parameter"), 0,
        0, 4, 2, type_index("namespace"), 0,
    ]  # fmt: skip
    session.set_semantic_tokens(1, data)
    painted = request(session, 0, 2)
    assert painted[0] == syntax[0]
    assert (0, 1, K.PARAMETER) in painted[1]
    assert (4, 2, K.NAMESPACE) in painted[1]
    assert (2, 1, K.OPERATOR) in painted[1]

    session.set_semantic_tokens(1, None)
    assert request(session, 0, 2) == syntax


def test_session_moves_semantic_tokens_with_edits():
    session = SyntaxSession("python", "import os\nx = os.sep\n", version=1)
    data = [1, 0, 1, type_index("parameter"), 0]
    session.set_semantic_tokens(1, data)

    session.edit([(0, 0, 0, "# c\n")], 2)
    session.edit([(2, 0, 0, "  ")], 3)
    lines = request(session, 0, 3)
    assert (2, 1, K.PARAMETER) in lines[2]

    # Tokens that the server computed for an earlier version go through
    # the edits made after it.
    session.set_semantic_tokens(3, None)
    session.set_semantic_tokens(2, [2, 0, 1, type_index("type"), 0])
    assert (2, 1, K.TYPE) in request(session, 0, 3)[2]
    session.set_semantic_tokens(1, data)
    assert (2, 1, K.PARAMETER) in request(session, 0, 3)[2]

    # An edit inside a token removes it.
    session.edit([(2, 2, 1, "yy")], 4)
    assert not any(
        kind == K.PARAMETER for _, _, kind in request(session, 0, 3)[2]
    )


def test_session_ignores_semantic_tokens_it_cannot_place():
    session = SyntaxSession("python", "x = 1\n", version=1)
    data = [0, 0, 1, type_index("parameter"), 0]

    # The text has not reached this version.
    session.set_semantic_tokens(2, data)
    assert (0, 1, K.PARAMETER) not in request(session, 0, 1)[0]

    # The whole text was replaced after this version.
    session.set_text("y = 1\n", 2)
    session.set_semantic_tokens(1, data)
    assert (0, 1, K.PARAMETER) not in request(session, 0, 1)[0]

    session.set_semantic_tokens(2, data)
    assert (0, 1, K.PARAMETER) in request(session, 0, 1)[0]
    session.set_text("z = 1\n", 3)
    assert (0, 1, K.PARAMETER) not in request(session, 0, 1)[0]


def test_session_forgets_old_replacements(monkeypatch):
    monkeypatch.setattr(SyntaxSession, "MAX_REPLACEMENTS", 4)
    session = SyntaxSession(None, "x\n", version=1)
    data = [0, 0, 1, type_index("parameter"), 0]
    for version in range(2, 9):
        session.edit([(0, 0, 0, " ")], version)

    # The replacements after the version 3 are not all kept.
    session.set_semantic_tokens(3, data)
    assert request(session, 0, 1) == [[]]

    session.set_semantic_tokens(7, data)
    assert request(session, 0, 1) == [[(1, 1, K.PARAMETER)]]
