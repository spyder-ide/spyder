# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for document.py."""

# Standard library imports
import random
import sys
import threading
import time

# Third party imports
import pytest

# Local imports
from spyder.api.highlighting import document as document_module
from spyder.api.highlighting.document import (
    UNPAIRED,
    SyntaxDocument,
    find_marks,
)
from spyder.api.highlighting.grammars import get_grammar
from spyder.api.highlighting.tokens import TokenKind as K


@pytest.fixture(scope="module")
def python():
    return get_grammar("python")


def utf16(text):
    return text.encode("utf-16-le", "surrogatepass")


def kinds_by_text(document):
    """``{(line, text): kind}`` of every token of ``document``."""
    lines = document.text.split("\n")
    found = {}
    all_tokens = document.get_tokens(0, document.line_count)
    for number, tokens in enumerate(all_tokens):
        units = utf16(lines[number])
        for start, length, kind in tokens:
            text = units[2 * start : 2 * (start + length)].decode(
                "utf-16-le", "surrogatepass"
            )
            found[(number, text)] = K(kind)

    return found


def test_python_token_kinds(python):
    document = SyntaxDocument(
        python,
        "import os.path as osp\n"
        "\n"
        "@decorate\n"
        "class Foo(Base):\n"
        '    """Doc."""\n'
        "    LIMIT = 3\n"
        "\n"
        "    def meth(self, x: int = 1.5, *args) -> str:\n"
        "        value = len(x) + self.attr  # note\n"
        "        return Other(value, key=None).run()\n",
    )
    found = kinds_by_text(document)

    assert found[(0, "import")] is K.KEYWORD
    assert found[(0, "os")] is K.NAMESPACE
    assert found[(0, "osp")] is K.NAMESPACE
    assert found[(2, "@decorate")] is K.DECORATOR
    assert found[(3, "class")] is K.KEYWORD
    assert found[(3, "Foo")] is K.DEFINITION
    assert found[(3, "Base")] is K.TYPE
    assert found[(4, '"""Doc."""')] is K.STRING
    assert found[(5, "LIMIT")] is K.CONSTANT
    assert found[(5, "=")] is K.OPERATOR
    assert found[(5, "3")] is K.NUMBER
    assert found[(7, "meth")] is K.DEFINITION
    assert found[(7, "self")] is K.INSTANCE
    assert found[(7, "x")] is K.PARAMETER
    assert found[(7, "int")] is K.BUILTIN
    assert found[(7, "1.5")] is K.NUMBER
    assert found[(7, "args")] is K.PARAMETER
    assert found[(7, "str")] is K.BUILTIN
    assert found[(8, "len")] is K.BUILTIN
    assert found[(8, "attr")] is K.PROPERTY
    assert found[(8, "# note")] is K.COMMENT
    assert found[(9, "return")] is K.KEYWORD
    assert found[(9, "Other")] is K.TYPE
    assert found[(9, "key")] is K.PARAMETER
    assert found[(9, "None")] is K.CONSTANT
    assert found[(9, "run")] is K.FUNCTION

    # Plain names are not reported.
    assert (8, "value") not in found


def test_nested_capture_overrides_its_ancestor(python):
    document = SyntaxDocument(python, 'f"a{count!r}b\\n"\n')
    (tokens,) = document.get_tokens(0, 1)

    assert tokens == [
        (0, 3, K.STRING),    # f"a
        (3, 1, K.ESCAPE),    # {
        # count is normal text inside the interpolation.
        (9, 3, K.ESCAPE),    # !r}
        (12, 1, K.STRING),   # b
        (13, 2, K.ESCAPE),   # \n
        (15, 1, K.STRING),   # "
    ]


def test_multiline_token_is_split_by_line(python):
    document = SyntaxDocument(python, 'x = """a\nbb\n"""\ny = 1\n')

    assert document.get_tokens(0, 4) == [
        [(2, 1, K.OPERATOR), (4, 4, K.STRING)],
        [(0, 2, K.STRING)],
        [(0, 3, K.STRING)],
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)],
    ]
    # A range that starts inside the string still sees it.
    assert document.get_tokens(1, 2) == [[(0, 2, K.STRING)]]


def test_string_that_is_not_closed(python):
    document = SyntaxDocument(python, 'x = f(1, "ab + 1  # c\ny = 2\n')
    assert document.get_tokens(0, 2) == [
        [
            (2, 1, K.OPERATOR),
            (5, 1, K.SYMBOL),
            (6, 1, K.NUMBER),
            (7, 1, K.SYMBOL),
            (9, 12, K.STRING),
        ],
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)],
    ]
    assert document.get_snapshot().get_context_at(0, 14) == K.STRING

    # A final backslash continues it on the next line.
    document = SyntaxDocument(python, "'ab \\\ncd\nx = 1\n")
    assert document.get_tokens(0, 3) == [
        [(0, 5, K.STRING)],
        [(0, 2, K.STRING)],
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)],
    ]

    # With triple quotes it takes the rest of the text.
    document = SyntaxDocument(python, "x = 1\ny = '''ab\nz = 2\n")
    assert document.get_tokens(0, 3) == [
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)],
        [(2, 1, K.OPERATOR), (4, 5, K.STRING)],
        [(0, 5, K.STRING)],
    ]
    # A range after the start of the string still sees it.
    assert document.get_tokens(2, 3) == [[(0, 5, K.STRING)]]

    document.splice(2, 5, 0, "'''")
    assert document.get_tokens(2, 3) == [[(0, 8, K.STRING)]]
    document.splice(3, 0, 0, "w = 3")
    assert document.get_tokens(3, 4) == [
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)]
    ]


def test_columns_are_utf16_code_units(python):
    # "é" is one UTF-16 unit and two UTF-8 bytes. The emoji is two units and
    # four bytes.
    document = SyntaxDocument(python, 's = "é😀"  # 😀 c\n')
    (tokens,) = document.get_tokens(0, 1)

    assert tokens == [
        (2, 1, K.OPERATOR),
        (4, 5, K.STRING),
        (11, 6, K.COMMENT),
    ]


def test_bytes_of_a_line_are_converted_to_utf16_once(python, monkeypatch):
    converted = []
    count_units = document_module._count_utf16_units

    def record(content):
        converted.append(len(content))
        return count_units(content)

    monkeypatch.setattr(document_module, "_count_utf16_units", record)
    line = "é = " + ", ".join(f"'{number}'" for number in range(200))
    (tokens,) = SyntaxDocument(python, line).get_tokens(0, 1)

    assert sum(converted) <= len(line.encode())
    # "é" and "e" take one UTF-16 code unit each.
    ascii_line = line.replace("é", "e")
    assert [tokens] == SyntaxDocument(python, ascii_line).get_tokens(0, 1)


def test_line_range_is_clipped_to_the_text(python):
    document = SyntaxDocument(python, "x = 1\ny = 2")

    assert document.line_count == 2
    assert len(document.get_tokens(0, 100)) == 2
    assert document.get_tokens(-5, 1) == [
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)]
    ]
    assert document.get_tokens(5, 9) == []


@pytest.mark.parametrize("eol", ["\r\n", "\r"])
def test_line_breaks_are_normalized(python, eol):
    document = SyntaxDocument(python, f"x = 1{eol}y = '2'{eol}")

    assert document.line_count == 3
    assert document.get_tokens(1, 2) == [
        [(2, 1, K.OPERATOR), (4, 3, K.STRING)]
    ]

    document.splice(1, 0, 0, f"# c{eol}")
    assert document.text == "x = 1\n# c\ny = '2'\n"
    assert document.get_tokens(1, 2) == [[(0, 3, K.COMMENT)]]


def test_edit_updates_tokens(python):
    document = SyntaxDocument(python, "x = 1\ny = 2\n")

    # A string opened on the first line and closed on the last one swallows
    # the line between them.
    document.splice(2, 0, 0, '"""')
    document.splice(0, 4, 0, '"""')
    assert document.text == 'x = """1\ny = 2\n"""'
    assert document.get_tokens(1, 2) == [[(0, 5, K.STRING)]]

    document.splice(0, 4, 3, "")
    document.splice(2, 0, 3, "")
    assert document.text == "x = 1\ny = 2\n"
    assert document.get_tokens(1, 2) == [
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)]
    ]


def test_edit_position_uses_utf16_columns(python):
    document = SyntaxDocument(python, 's = "😀" + 1\n')

    # The emoji takes the columns 5 and 6.
    document.splice(0, 11, 1, "22")
    assert document.text == 's = "😀" + 22\n'
    assert document.get_tokens(0, 1)[0][-1] == (11, 2, K.NUMBER)


def test_splice_counts_utf16_code_units(python):
    document = SyntaxDocument(python, 's = "😀é"\nx = 1\ny = 2\n')

    # From the emoji to "x": two units for the emoji, one for "é", the
    # quote, the line break and "x".
    document.splice(0, 5, 6, "a")
    assert document.text == 's = "a = 1\ny = 2\n'
    assert document.line_count == 3

    document.splice(1, 0, 0, "# 😀\n")
    assert document.text == 's = "a = 1\n# 😀\ny = 2\n'
    assert document.get_tokens(1, 2) == [[(0, 4, K.COMMENT)]]

    with pytest.raises(ValueError, match="more than the text has"):
        document.splice(2, 0, 99, "")


def test_edit_outside_the_text_raises(python):
    document = SyntaxDocument(python, "x = 1\n")

    with pytest.raises(ValueError, match="Line 7 is outside the document"):
        document.splice(7, 0, 0, "y")


def test_snapshot_is_not_changed_by_later_edits(python):
    document = SyntaxDocument(python, "x = 1\ny = 2\n")
    snapshot = document.get_snapshot()

    document.splice(0, 0, 0, "# ")
    document.splice(1, 0, 5, "")
    assert document.get_tokens(0, 2) == [[(0, 7, K.COMMENT)], []]

    assert snapshot.line_count == 3
    assert snapshot.get_tokens(0, 2) == [
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)],
        [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)],
    ]


def test_snapshot_kind_at(python):
    snapshot = SyntaxDocument(python, "x = 'ab'  # c\n").get_snapshot()

    assert snapshot.get_kind_at(0, 0) == K.NORMAL
    assert snapshot.get_kind_at(0, 4) == K.STRING
    assert snapshot.get_kind_at(0, 7) == K.STRING
    assert snapshot.get_kind_at(0, 8) == K.NORMAL
    assert snapshot.get_kind_at(0, 10) == K.COMMENT
    # Positions outside the text have no kind.
    assert snapshot.get_kind_at(0, 99) == K.NORMAL
    assert snapshot.get_kind_at(42, 0) == K.NORMAL


def test_snapshot_context_at(python):
    snapshot = SyntaxDocument(python, 'f"a{b(1)}\\n"  # c\nx\n').get_snapshot()

    # The embedded code and the escape are part of the string.
    assert snapshot.get_kind_at(0, 4) == K.FUNCTION
    assert snapshot.get_context_at(0, 4) == K.STRING
    assert snapshot.get_kind_at(0, 9) == K.ESCAPE
    assert snapshot.get_context_at(0, 9) == K.STRING
    assert snapshot.get_context_at(0, 12) == K.NORMAL
    assert snapshot.get_context_at(0, 14) == K.COMMENT
    assert snapshot.get_context_at(1, 0) == K.NORMAL
    assert snapshot.get_context_at(9, 0) == K.NORMAL


def _random_edit(rng, text):
    """A random replacement as ``(start, end, inserted)`` string offsets."""
    start = rng.randrange(len(text) + 1)
    end = min(len(text), start + rng.choice([0, 0, 0, 1, 2, 7, 40]))
    # Never split a CRLF pair or a surrogate pair. The editor cannot either.
    inserted = rng.choice(
        [
            "",
            "x",
            "\n",
            '"""',
            "'",
            "# ",
            "def f(a):\n    return a\n",
            "é",
            "😀",
            "(",
            ")",
            " = 1",
        ]
    )
    return start, end, inserted


def _position(text, offset):
    line = text.count("\n", 0, offset)
    line_start = text.rfind("\n", 0, offset) + 1
    return line, len(utf16(text[line_start:offset])) // 2


@pytest.fixture(params=[False, True], ids=["reused_tree", "fresh_tree"])
def parse_afresh(request, monkeypatch):
    """Run a test with trees that are reused and with fresh ones."""
    if request.param:
        monkeypatch.setattr(document_module, "FRESH_PARSE_CHILDREN", 0)


def test_incremental_edits_match_a_fresh_parse(python, parse_afresh):
    rng = random.Random(1234)
    text = (
        "import os\n"
        "\n"
        "class Foo:\n"
        '    """Doc é."""\n'
        "\n"
        "    def meth(self, x=1):\n"
        "        s = f'{x!r} 😀'  # c\n"
        "        return [s, os.sep]\n"
    )
    document = SyntaxDocument(python, text)

    for _ in range(300):
        start, end, inserted = _random_edit(rng, text)
        removed = len(utf16(text[start:end])) // 2
        document.splice(*_position(text, start), removed, inserted)
        text = text[:start] + inserted + text[end:]

        assert document.text == text
        fresh = SyntaxDocument(python, text)
        assert document.line_count == fresh.line_count
        assert document.get_tokens(0, document.line_count) == fresh.get_tokens(
            0, fresh.line_count
        )


def test_update_matches_a_fresh_parse(python):
    rng = random.Random(7)
    text = "def f(a):\n    return 'é' + a  # 🚀\n"
    document = SyntaxDocument(python, text)
    snapshot = document.get_snapshot()

    for _ in range(150):
        start, end, inserted = _random_edit(rng, text)
        previous, text = text, text[:start] + inserted + text[end:]
        assert document.update(text) == (text != previous)
        fresh = SyntaxDocument(python, text)
        lines = fresh.line_count
        assert document.text == fresh.text
        assert document.get_tokens(0, lines) == fresh.get_tokens(0, lines)

        snapshot = snapshot.copy_with_text(text)
        assert snapshot.get_tokens(0, lines) == fresh.get_tokens(0, lines)

    assert not document.update(text)
    assert snapshot.copy_with_text(text) is snapshot


@pytest.mark.parametrize("seed", range(8))
def test_strings_that_are_not_closed_follow_the_edits(
    python, seed, parse_afresh
):
    rng = random.Random(seed)
    text = (
        "a = 'one\n"
        "b = 2\n"
        'c = "two \\\n'
        "three\n"
        "def f(x):\n"
        "    return x\n"
        "d = '''four\n"
        "five\n"
    )
    pieces = ["'", '"', "'''", '"""', "\\", "\n", "x", "", " = 1\n", "# "]
    document = SyntaxDocument(python, text)
    snapshot = document.get_snapshot()

    for _ in range(120):
        start = rng.randrange(len(text) + 1)
        end = min(len(text), start + rng.choice([0, 0, 1, 3, 12]))
        text = text[:start] + rng.choice(pieces) + text[end:]
        document.update(text)
        fresh = SyntaxDocument(python, text)
        lines = fresh.line_count
        assert document.get_tokens(0, lines) == fresh.get_tokens(0, lines)

        snapshot = snapshot.copy_with_text(text)
        assert snapshot.get_tokens(0, lines) == fresh.get_tokens(0, lines)


@pytest.mark.parametrize("seed", range(40))
def test_extend_captures_are_kept_up_to_date(python, seed, parse_afresh):
    rng = random.Random(seed)
    text = (
        "a = 'one\n"
        'c = "two \\\n'
        "three\n"
        "d = '''four\n"
        "class A:\n"
        "    def g(self):\n"
        "        return f'{self}' + rb'x'\n"
    ) * rng.choice([1, 3])
    pieces = [
        "'", '"', "'''", '"""', "\\", "\n", "x", "", " = 1\n", "# ", "b",
        "f'", "(", ")", "é", "    ", "def h():\n    pass\n",
    ]
    document = SyntaxDocument(python, text)

    for _ in range(100):
        # The text can change several times before it is parsed again.
        for _ in range(rng.choice([1, 1, 2, 4])):
            start = rng.randrange(len(text) + 1)
            end = min(len(text), start + rng.choice([0, 0, 1, 3, 12, 60]))
            text = text[:start] + rng.choice(pieces) + text[end:]
            document.update(text)

        snapshot = document.get_snapshot()
        assert snapshot.marks == find_marks(python, snapshot.tree)


def test_tokens_of_a_line_do_not_wait_for_a_busy_thread(python):
    # py-tree-sitter releases the GIL for some queries on a tree this large.
    document = SyntaxDocument(python, "x = 1\n" * 6000)
    document.get_tokens(0, 1)
    assert document.get_snapshot().tree.root_node.descendant_count >= 16384

    stop = threading.Event()

    def spin():
        while not stop.is_set():
            pass

    # A thread that gives the GIL away gets it back after this long.
    interval = sys.getswitchinterval()
    sys.setswitchinterval(0.5)
    thread = threading.Thread(target=spin)
    try:
        thread.start()
        start = time.perf_counter()
        for line in range(1000, 1004):
            assert document.get_tokens(line, line + 1) == [
                [(2, 1, K.OPERATOR), (4, 1, K.NUMBER)]
            ]
        elapsed = time.perf_counter() - start
    finally:
        stop.set()
        thread.join()
        sys.setswitchinterval(interval)

    assert elapsed < 0.25


def _lines(changes):
    return {line for first, end in changes for line in range(first, end)}


def test_changes_are_the_lines_whose_tokens_an_edit_changed(
    python, parse_afresh
):
    document = SyntaxDocument(python, "a = 1\nb = 2\nc = 3\nd = 4\n")
    # Nothing is known about a text that was not parsed before.
    assert document.take_changes() is None
    assert document.take_changes() == []

    document.splice(1, 4, 1, "22")
    assert _lines(document.take_changes()) <= {1}

    # The string that this opens runs to the end of the text.
    document.splice(1, 0, 0, "'''")
    assert _lines(document.take_changes()) >= {2, 3, 4}
    assert document.take_changes() == []

    document.splice(1, 0, 3, "")
    assert _lines(document.take_changes()) >= {2, 3, 4}

    # The string that this opens ends with its line.
    document.splice(2, 4, 0, "'")
    assert _lines(document.take_changes()) <= {2}

    document.set_text("a = 1\n")
    assert document.take_changes() is None


@pytest.mark.parametrize("seed", range(6))
def test_changes_cover_every_line_with_new_tokens(python, seed, parse_afresh):
    rng = random.Random(seed)
    text = (
        "import os\n"
        "a = 'one\n"
        "\n"
        "class Foo(Base):\n"
        '    """Doc é."""\n'
        "\n"
        "    @property\n"
        "    def meth(self, x=1):\n"
        "        s = f'{x!r} 😀' \\\n"
        "            + 'two'  # c\n"
        "        return [s, os.sep]\n"
        "\n"
        "value = Foo().meth(\n"
        "    2,\n"
        ")\n"
    ) * 3
    pieces = [
        "", "x", "\n", '"""', "'''", "'", '"', "# ", "(", ")", "[", " = 1",
        "é", "\\", "    ", "def f(a):\n    return a\n", "class A:\n", ":",
        "@", "lambda: ", "f'", "{",
    ]
    document = SyntaxDocument(python, text)
    document.take_changes()
    known = document.get_tokens(0, document.line_count)

    for _ in range(150):
        # The text can change several times before it is parsed again.
        for _ in range(rng.choice([1, 1, 2, 4])):
            start = rng.randrange(len(text) + 1)
            end = min(len(text), start + rng.choice([0, 0, 0, 1, 3, 12, 60]))
            inserted = rng.choice(pieces)
            line, character = _position(text, start)
            removed = len(utf16(text[start:end])) // 2
            end_line, _ = document.splice(line, character, removed, inserted)
            text = text[:start] + inserted + text[end:]
            new_end_line = line + inserted.count("\n")
            known[line : end_line + 1] = [None] * (new_end_line - line + 1)

        changes = document.take_changes()
        assert changes is not None
        for first, end in changes:
            known[first:end] = [None] * (end - first)

        tokens = document.get_tokens(0, document.line_count)
        assert len(known) == len(tokens)
        stale = [
            number
            for number, line in enumerate(known)
            if line is not None and line != tokens[number]
        ]
        assert not stale
        known = tokens


def test_text_with_many_statements_is_parsed_without_its_tree(python):
    class Parser:
        def __init__(self, parser):
            self.parser = parser
            self.reused = []

        def parse(self, source, tree=None):
            self.reused.append(tree is not None)
            args = () if tree is None else (tree,)
            return self.parser.parse(source, *args)

    count = document_module.FRESH_PARSE_CHILDREN
    # The number of lines does not matter.
    for text, column, reused in [
        ("x = 1\n" * (count - 1), 5, True),
        ("def f():\n" + "    x = 1\n" * count, 9, True),
        ("x = 1\n" * count, 5, False),
    ]:
        document = SyntaxDocument(python, text)
        assert document.take_changes() is None
        document._parser = Parser(document._parser)
        document.splice(100, column, 0, "2")

        # The edited line is the only one with other tokens.
        assert _lines(document.take_changes()) <= {100}
        assert document._parser.reused == [reused]

        # A caller waits for the parse of a snapshot.
        copy = SyntaxDocument.from_snapshot(document.get_snapshot())
        copy._parser = Parser(copy._parser)
        copy.splice(0, 0, 0, "y")
        copy.get_snapshot()
        assert copy._parser.reused == [True]


def _bracket(snapshot, text, needle, nth=0):
    """Offset in ``text`` of the partner of the ``nth`` ``needle``.

    Returns what ``find_matching_bracket`` does for a bracket without a known
    partner.
    """
    offset = -1
    for _ in range(nth + 1):
        offset = text.index(needle, offset + 1)

    match = snapshot.find_matching_bracket(*_position(text, offset))
    if match is None or match == UNPAIRED:
        return match

    line, character = match
    lines = text.split("\n")
    start = sum(len(content) + 1 for content in lines[:line])
    units = utf16(lines[line])[: 2 * character]
    return start + len(units.decode("utf-16-le", "surrogatepass"))


@pytest.mark.parametrize(
    "text, needle, nth, partner",
    [
        ("x = foo(a, (b), [c])\n", "(", 0, 19),
        ("x = foo(a, (b), [c])\n", ")", 1, 7),
        ("x = foo(a, (b), [c])\n", "(", 1, 13),
        ("x = foo(a, (b), [c])\n", "]", 0, 16),
        ("def f(a, b=(1, 2)):\n    pass\n", "(", 0, 17),
        ("a[b[1]][2]\n", "[", 0, 6),
        ("d = {\n    'a': [1, (2)],\n}\n", "{", 0, 25),
        ("d = {\n    'a': [1, (2)],\n}\n", "}", 0, 4),
        ("x = f'{a}'\n", "{", 0, 8),
    ],
)
def test_matching_bracket(python, text, needle, nth, partner):
    snapshot = SyntaxDocument(python, text).get_snapshot()
    assert _bracket(snapshot, text, needle, nth) == partner


def test_matching_bracket_stays_in_the_line_of_the_position(python):
    snapshot = SyntaxDocument(python, "x\n(a)\n").get_snapshot()

    assert snapshot.find_matching_bracket(0, 5) is None
    assert snapshot.find_matching_bracket(1, 0) == (1, 2)


def test_matching_bracket_counts_utf16_code_units(python):
    text = "s = ['😀', (1,\n  '😀é')]\n"
    snapshot = SyntaxDocument(python, text).get_snapshot()

    # The emoji takes two columns.
    assert snapshot.find_matching_bracket(0, 4) == (1, 8)
    assert snapshot.find_matching_bracket(1, 8) == (0, 4)
    assert snapshot.find_matching_bracket(0, 11) == (1, 7)
    assert snapshot.find_matching_bracket(1, 7) == (0, 11)


@pytest.mark.parametrize(
    "text, needle, nth",
    [
        ("x = (1, 2\ny = 3\n", "(", 0),
        ("x = a)\ny = (2)\n", ")", 0),
        ("x = foo(a, (b\ny = 2\n", "(", 1),
        ("x = [1, 2)\n", "[", 0),
    ],
)
def test_bracket_without_a_partner(python, text, needle, nth):
    snapshot = SyntaxDocument(python, text).get_snapshot()
    assert _bracket(snapshot, text, needle, nth) == UNPAIRED


@pytest.mark.parametrize(
    "text, needle",
    [
        ("x = '(a)'\n", "("),
        ("x = 1  # (a)\n", ")"),
        ("x = 1\n", "x"),
        ("x = 1\n", "\n"),
    ],
)
def test_tree_does_not_tell_the_partner(python, text, needle):
    snapshot = SyntaxDocument(python, text).get_snapshot()
    assert _bracket(snapshot, text, needle) is None
    assert snapshot.find_matching_bracket(99, 0) is None


def test_bracket_that_the_grammar_does_not_pair():
    javascript = get_grammar("javascript")
    if javascript is None:
        pytest.skip("No JavaScript grammar")

    # The substitution opens with one "${" token.
    text = "x = `a ${b} c`;\n"
    snapshot = SyntaxDocument(javascript, text).get_snapshot()
    assert _bracket(snapshot, text, "}") is None


def test_matching_bracket_of_a_long_list_is_fast(python):
    text = "d = {\n" + "".join(
        f"    'k{i}': [i, (i)],\n" for i in range(5000)
    ) + "}\n"
    snapshot = SyntaxDocument(python, text).get_snapshot()

    start = time.perf_counter()
    assert _bracket(snapshot, text, "{") == len(text) - 2
    assert _bracket(snapshot, text, "}\n") == 4
    assert time.perf_counter() - start < 0.5
