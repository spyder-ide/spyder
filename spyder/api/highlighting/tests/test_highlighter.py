# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for highlighter.py."""

# Standard library imports
import random
import threading

# Third party imports
import pytest
from qtpy.QtGui import QTextCursor
from qtpy.QtWidgets import QPlainTextEdit

# Local imports
from spyder.api.highlighting.highlighter import (
    SyntaxHighlighter,
    merge_ranges,
    shift_tokens,
    split_tokens,
    subtract_ranges,
)
from spyder.api.highlighting import session as session_module
from spyder.api.highlighting.grammars import get_grammar as real_get_grammar
from spyder.api.highlighting.session import (
    SYNTAX_EXECUTOR,
    SyntaxSessionError,
)
from spyder.api.highlighting.tokens import SEMANTIC_TOKEN_TYPES, TokenKind as K
from spyder.utils.test import (
    PaintRecorder,
    compose_text,
    get_faded_text,
    get_format_spans,
    get_underlined_ranges,
    wait_for_formats,
)


@pytest.fixture
def make_view(qtbot):
    def make(text="", language_id="python", lines=10):
        view = QPlainTextEdit()
        qtbot.addWidget(view)
        view.setPlainText(text)
        view.resize(600, view.fontMetrics().lineSpacing() * lines)
        highlighter = SyntaxHighlighter(
            view.document(), language_id=language_id
        )
        highlighter.add_view(view)
        view.show()
        qtbot.waitExposed(view)
        return view, highlighter

    return make


def spans(highlighter, view, line):
    block = view.document().findBlockByNumber(line)
    return get_format_spans(block, highlighter.formats)


def insert(view, position, text, removed=0):
    cursor = QTextCursor(view.document())
    cursor.setPosition(position)
    cursor.setPosition(position + removed, QTextCursor.KeepAnchor)
    cursor.insertText(text)


def session_text(highlighter):
    return highlighter.get_snapshot().source.decode("utf-8", "surrogatepass")


def test_visible_lines_get_formats(make_view, qtbot):
    text = "".join(f"x{i} = {i}  # c\n" for i in range(500))
    view, highlighter = make_view(text)
    wait_for_formats(qtbot, highlighter)

    assert spans(highlighter, view, 0) == [
        (3, 1, "operator"),
        (5, 1, "number"),
        (8, 3, "comment"),
    ]
    # Lines far from the viewport are left alone.
    assert spans(highlighter, view, 400) == []

    view.verticalScrollBar().setValue(400)
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 400) == [
        (5, 1, "operator"),
        (7, 3, "number"),
        (12, 3, "comment"),
    ]


def test_formats_do_not_change_the_document(make_view, qtbot):
    view, highlighter = make_view("x = 1\n")
    document = view.document()
    document.setUndoRedoEnabled(False)
    document.setModified(False)
    changes = []
    document.contentsChange.connect(lambda *args: changes.append(args))
    view.textChanged.connect(lambda: changes.append("textChanged"))
    revision = document.revision()

    highlighter.rehighlight()
    wait_for_formats(qtbot, highlighter)

    assert spans(highlighter, view, 0)
    assert changes == []
    assert not document.isModified()
    assert document.revision() == revision


def test_edits_update_formats(make_view, qtbot):
    view, highlighter = make_view("x = 1\ny = 2\n")
    wait_for_formats(qtbot, highlighter)

    insert(view, 0, '"""')
    wait_for_formats(qtbot, highlighter)
    insert(view, view.document().characterCount() - 1, '"""')
    wait_for_formats(qtbot, highlighter)

    assert session_text(highlighter) == '"""x = 1\ny = 2\n"""'
    assert spans(highlighter, view, 1) == [(0, 5, "string")]

    view.setPlainText("# only\n")
    wait_for_formats(qtbot, highlighter)
    assert session_text(highlighter) == "# only\n"
    assert spans(highlighter, view, 0) == [(0, 6, "comment")]


def test_typing_shifts_formats_before_the_answer(make_view, qtbot):
    view, highlighter = make_view("x = 'ab'  # c\n")
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == [
        (2, 1, "operator"),
        (4, 4, "string"),
        (10, 3, "comment"),
    ]

    # Typed inside the string and at the end of the comment.
    insert(view, 6, "zz")
    insert(view, 15, "d")
    assert spans(highlighter, view, 0) == [
        (2, 1, "operator"),
        (4, 6, "string"),
        (12, 4, "comment"),
    ]

    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == [
        (2, 1, "operator"),
        (4, 6, "string"),
        (12, 4, "comment"),
    ]


def test_typing_at_the_end_of_a_word_extends_its_format(make_view, qtbot):
    view, highlighter = make_view("x = 12\n")
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == [(2, 1, "operator"), (4, 2, "number")]

    insert(view, 6, "3")
    assert spans(highlighter, view, 0) == [(2, 1, "operator"), (4, 3, "number")]

    # A character that cannot be part of a word does not join it.
    insert(view, 7, ")")
    assert spans(highlighter, view, 0) == [(2, 1, "operator"), (4, 3, "number")]


@pytest.mark.parametrize(
    "position, composed_spans",
    [
        # At the start of the line.
        (
            0,
            [
                (7, 1, "operator"),
                (9, 5, "string"),
                (15, 1, "operator"),
                (17, 3, "function"),
                (20, 1, "symbol"),
                (21, 1, "number"),
                (22, 1, "symbol"),
                (25, 9, "comment"),
            ],
        ),
        # Inside the string.
        (
            6,
            [
                (2, 1, "operator"),
                (4, 10, "string"),
                (15, 1, "operator"),
                (17, 3, "function"),
                (20, 1, "symbol"),
                (21, 1, "number"),
                (22, 1, "symbol"),
                (25, 9, "comment"),
            ],
        ),
    ],
)
def test_formats_of_composed_text_and_after_it(
    make_view, qtbot, position, composed_spans
):
    view, highlighter = make_view("x = 'abc' + foo(1)  # comment\n")
    wait_for_formats(qtbot, highlighter)
    block = view.document().firstBlock()
    expected = [
        (2, 1, "operator"),
        (4, 5, "string"),
        (10, 1, "operator"),
        (12, 3, "function"),
        (15, 1, "symbol"),
        (16, 1, "number"),
        (17, 1, "symbol"),
        (20, 9, "comment"),
    ]
    assert spans(highlighter, view, 0) == expected

    cursor = view.textCursor()
    cursor.setPosition(position)
    view.setTextCursor(cursor)
    compose_text(view, "nihao")
    wait_for_formats(qtbot, highlighter)
    assert block.layout().preeditAreaText() == "nihao"
    assert spans(highlighter, view, 0) == composed_spans
    assert get_underlined_ranges(block) == [(position, 5)]

    compose_text(view, "")
    wait_for_formats(qtbot, highlighter)
    assert get_underlined_ranges(block) == []
    assert spans(highlighter, view, 0) == expected


def written_lines(highlighter):
    """Record the number of every block whose formats are written."""
    lines = []
    write = highlighter._write_formats

    def record(block, *entry):
        lines.append(block.blockNumber())
        write(block, *entry)

    highlighter._write_formats = record
    return lines


@pytest.mark.parametrize(
    "position, removed, text, changed",
    [
        # A line break in the middle of the second line.
        (9, 0, "\n", [1, 2]),
        # Two lines pasted at the start of the second line.
        (6, 0, "u = 5\nv = 6\n", [1, 2, 3]),
        # The second line and its line break removed.
        (6, 6, "", [1]),
    ],
)
def test_lines_after_a_change_keep_their_formats(
    make_view, qtbot, position, removed, text, changed
):
    view, highlighter = make_view("a = 1\nb = 2\nc = 3\nd = '4'\n")
    wait_for_formats(qtbot, highlighter)
    lines = written_lines(highlighter)

    insert(view, position, text, removed)
    wait_for_formats(qtbot, highlighter)
    assert sorted(set(lines)) == changed

    last = view.document().blockCount() - 2
    assert spans(highlighter, view, last) == [
        (2, 1, "operator"),
        (4, 3, "string"),
    ]

    # The formats are the ones of a text that is colored from scratch.
    expected = [
        spans(highlighter, view, line)
        for line in range(view.document().blockCount())
    ]
    highlighter.rehighlight()
    wait_for_formats(qtbot, highlighter)
    assert expected == [
        spans(highlighter, view, line)
        for line in range(view.document().blockCount())
    ]


@pytest.mark.parametrize(
    "position, removed, text",
    [
        # A line break and the indentation of the new line, at the end of
        # the second line.
        (19, 0, "\n    "),
        # A line break between two tokens.
        (13, 0, "\n"),
        # A line break in place of the spaces that end the second line.
        (16, 3, "\n"),
    ],
)
def test_line_break_needs_no_formats_from_the_syntax_thread(
    make_view, qtbot, position, removed, text
):
    view, highlighter = make_view("a = 1\nb = (2, 3)   \nc = '4'\n")
    wait_for_formats(qtbot, highlighter)

    insert(view, position, text, removed)
    lines = written_lines(highlighter)
    wait_for_formats(qtbot, highlighter)
    assert lines == []

    expected = [
        spans(highlighter, view, line)
        for line in range(view.document().blockCount())
    ]
    assert expected[-2] == [(2, 1, "operator"), (4, 3, "string")]
    highlighter.rehighlight()
    wait_for_formats(qtbot, highlighter)
    assert expected == [
        spans(highlighter, view, line)
        for line in range(view.document().blockCount())
    ]


def test_split_tokens():
    line = [(2, 3, K.STRING, 0), (6, 2, K.NUMBER, 0), (9, 2, K.COMMENT, 0)]

    # A line break between two tokens, then two characters.
    assert split_tokens(line, 5, 0, 0, 2) == (
        [(2, 3, K.STRING, 0)],
        [(3, 2, K.NUMBER, 0), (6, 2, K.COMMENT, 0)],
    )
    # A token around the added text covers it on both lines.
    assert split_tokens(line, 3, 0, 1, 4) == (
        [(2, 2, K.STRING, 0)],
        [(0, 6, K.STRING, 0), (7, 2, K.NUMBER, 0), (10, 2, K.COMMENT, 0)],
    )
    # The replaced text takes the end of a token and the start of another.
    assert split_tokens(line, 4, 3, 0, 0) == (
        [(2, 2, K.STRING, 0)],
        [(0, 1, K.NUMBER, 0), (2, 2, K.COMMENT, 0)],
    )
    # The replaced text takes whole tokens.
    assert split_tokens(line, 0, 8, 2, 1) == ([], [(2, 2, K.COMMENT, 0)])


def test_shift_tokens():
    line = [(2, 3, K.STRING, 0), (6, 2, K.NUMBER, 0), (9, 2, K.COMMENT, 0)]

    # Insertion before, inside and right after a token.
    assert shift_tokens(line, 0, 0, 1)[0] == (3, 3, K.STRING, 0)
    assert shift_tokens(line, 2, 0, 1)[0] == (3, 3, K.STRING, 0)
    assert shift_tokens(line, 3, 0, 2)[:2] == [
        (2, 5, K.STRING, 0),
        (8, 2, K.NUMBER, 0),
    ]
    assert shift_tokens(line, 5, 0, 1)[:2] == [
        (2, 3, K.STRING, 0),
        (7, 2, K.NUMBER, 0),
    ]
    assert shift_tokens(line, 11, 0, 1)[-1] == (9, 3, K.COMMENT, 0)
    assert shift_tokens(line, 8, 0, 1)[1] == (6, 2, K.NUMBER, 0)
    assert shift_tokens(line, 8, 0, 1, joins=True)[1] == (6, 3, K.NUMBER, 0)
    # Removal of the end of a token and the start of the next one.
    assert shift_tokens(line, 4, 3, 0) == [
        (2, 2, K.STRING, 0),
        (4, 1, K.NUMBER, 0),
        (6, 2, K.COMMENT, 0),
    ]
    # Removal of a whole token.
    assert shift_tokens(line, 6, 2, 0) == [
        (2, 3, K.STRING, 0),
        (7, 2, K.COMMENT, 0),
    ]


def test_random_edits_keep_the_session_text(make_view, qtbot):
    rng = random.Random(7)
    view, highlighter = make_view("import os\n\nx = 'é😀'\n")
    document = view.document()
    pieces = ["a", "\n", "'", "# ", "😀", "é", "def f():\n    pass\n", " "]

    for _ in range(200):
        length = document.characterCount() - 1
        position = rng.randrange(length + 1)
        removed = min(rng.choice([0, 0, 1, 3, 30]), length - position)
        cursor = QTextCursor(document)
        cursor.setPosition(position)
        cursor.setPosition(position + removed, QTextCursor.KeepAnchor)
        # Some of these changes split a surrogate pair.
        cursor.insertText(rng.choice(pieces))

        # The whole text is read again, lone surrogates included.
        assert session_text(highlighter) == highlighter._read_text()


@pytest.mark.parametrize("seed", range(6))
def test_random_edits_keep_the_formats_of_every_line(make_view, qtbot, seed):
    rng = random.Random(seed)
    view, highlighter = make_view(
        "import os\n\nx = 'a'\ndef f(y):\n    return y  # z\n", lines=60
    )
    document = view.document()
    wait_for_formats(qtbot, highlighter)
    pieces = [
        "a", "\n", "'", "# ", "1", "\n\n", "def f():\n    pass\n", " ", "",
    ]

    def all_spans():
        return [
            spans(highlighter, view, line)
            for line in range(document.blockCount())
        ]

    for _ in range(40):
        # Formats are kept through several changes before the answer.
        for _ in range(rng.choice([1, 1, 2, 3])):
            length = document.characterCount() - 1
            position = rng.randrange(length + 1)
            removed = min(rng.choice([0, 0, 1, 3, 30]), length - position)
            insert(view, position, rng.choice(pieces), removed)

        qtbot.waitUntil(highlighter._has_parsed_state)
        kept = all_spans()
        highlighter._clear_formats()
        highlighter.rehighlight()
        wait_for_formats(qtbot, highlighter)
        assert kept == all_spans()


def test_whole_text_matches_the_text_read_by_range(make_view):
    view, highlighter = make_view("")
    insert(view, 0, "a\u2028b\u00a0c\nd\ufffc\te😀\n\n\x0bf")

    length = view.document().characterCount() - 1
    assert highlighter._read_text() == highlighter._read(0, length)
    line_breaks = highlighter._read_text().count("\n")
    assert line_breaks == view.document().blockCount() - 1


def test_blanks_and_links(make_view, qtbot):
    view, highlighter = make_view("x = 1  # http://spyder-ide.org\n")
    highlighter.set_blanks_dimmed(True)
    wait_for_formats(qtbot, highlighter)

    formats = view.document().firstBlock().layout().formats()
    blank = formats[0]
    assert (blank.start, blank.length) == (1, 1)
    normal = highlighter.formats["normal"].foreground().color()
    assert blank.format.foreground().color().alphaF() == pytest.approx(
        normal.alphaF() * highlighter.BLANK_ALPHA_FACTOR, abs=0.01
    )

    link = formats[-1]
    assert (link.start, link.length) == (9, 21)
    assert link.format.fontUnderline()
    assert link.format.foreground().color() == highlighter.get_comment_color()


def test_context_lookup_waits_for_the_current_text(make_view):
    view, highlighter = make_view("x = 1\n")

    insert(view, 0, "# ")
    assert highlighter.get_context_at(0, 3) == K.COMMENT
    insert(view, 0, "'", removed=2)
    assert highlighter.get_context_at(0, 3) == K.STRING
    insert(view, 0, "", removed=1)
    assert highlighter.get_context_at(0, 3) == K.NORMAL
    assert highlighter.get_context_at(1, 0) == K.NORMAL


def test_lookup_after_a_change_does_not_wait_for_the_syntax_thread(
    make_view, qtbot
):
    view, highlighter = make_view("x = 1\ny = 2\n")
    wait_for_formats(qtbot, highlighter)
    highlighter.WAIT_TIMEOUT = 0.5

    release = threading.Event()
    for _ in range(SYNTAX_EXECUTOR._max_workers):
        SYNTAX_EXECUTOR.submit(release.wait)
    try:
        insert(view, 4, "'")
        assert highlighter.get_context_at(0, 5) == K.STRING
        insert(view, 0, "'''\n")
        assert highlighter.get_context_at(2, 2) == K.STRING
        # Two changes between lookups.
        insert(view, 0, "# ")
        insert(view, 6, "z")
        assert highlighter.get_context_at(0, 3) == K.COMMENT
        assert highlighter.get_context_at(2, 2) == K.NORMAL
    finally:
        release.set()

    wait_for_formats(qtbot, highlighter)
    assert session_text(highlighter) == "# '''\nzx = '1\ny = 2\n"
    assert highlighter.get_context_at(1, 6) == K.STRING
    assert highlighter.get_context_at(2, 2) == K.NORMAL


def test_snapshot_before_edit_block(make_view, qtbot):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)

    # The syntax thread does not have this change yet
    insert(view, 0, "'")
    cursor = view.textCursor()
    cursor.setPosition(0)
    cursor.beginEditBlock()
    cursor.insertText("# ")
    before = highlighter.get_snapshot_before_edit_block()
    assert before.source == b"'x = 1\n"
    assert before.get_context_at(0, 3) == K.STRING
    assert highlighter.get_snapshot().source == b"# 'x = 1\n"
    assert highlighter.get_context_at(0, 3) == K.COMMENT
    cursor.endEditBlock()


def test_call_when_parsed_does_not_wait_for_the_syntax_thread(
    make_view, qtbot
):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)
    contexts = []

    def lookup():
        contexts.append(highlighter.get_context_at(0, 5))

    # The parsed state of the text is here.
    highlighter.call_when_parsed(lookup)
    assert contexts == [K.NORMAL]

    release = threading.Event()
    for _ in range(SYNTAX_EXECUTOR._max_workers):
        SYNTAX_EXECUTOR.submit(release.wait)
    try:
        insert(view, 4, "'")
        highlighter.call_when_parsed(lookup)
        assert contexts == [K.NORMAL]
    finally:
        release.set()

    qtbot.waitUntil(lambda: len(contexts) == 2)
    assert contexts[1] == K.STRING


def test_changes_are_sent_from_the_event_loop(make_view, qtbot):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)
    session = highlighter._session
    sent = []
    edit = session.edit

    def record(edits, version):
        sent.append((list(edits), version))
        edit(edits, version)

    session.edit = record
    insert(view, 0, "a")
    insert(view, 1, "'")
    # The view is painted before the syntax thread is given work. A lookup
    # parses the changes here.
    assert highlighter.get_context_at(0, 3) == K.STRING
    assert sent == []

    wait_for_formats(qtbot, highlighter)
    assert sent == [([(0, 0, 0, "a"), (0, 1, 0, "'")], highlighter._version)]
    assert session_text(highlighter) == "a'x = 1\n"
    assert spans(highlighter, view, 0) == [(1, 6, "string")]


def test_call_when_parsed_asks_the_syntax_thread_from_the_event_loop(
    make_view, qtbot
):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)
    session = highlighter._session
    requests = []
    request_tokens = session.request_tokens

    def record(*args):
        requests.append(args)
        return request_tokens(*args)

    session.request_tokens = record
    calls = []
    insert(view, 4, "'")
    highlighter.call_when_parsed(lambda: calls.append("first"))
    highlighter.call_when_parsed(lambda: calls.append("second"))
    # The view is painted before the syntax thread is given work.
    assert requests == []

    qtbot.waitUntil(lambda: bool(calls))
    assert calls == ["first", "second"]
    assert requests


def test_call_when_parsed_drops_the_call_when_the_text_changes(
    make_view, qtbot
):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)
    calls = []

    release = threading.Event()
    for _ in range(SYNTAX_EXECUTOR._max_workers):
        SYNTAX_EXECUTOR.submit(release.wait)
    try:
        insert(view, 0, "a")
        highlighter.call_when_parsed(lambda: calls.append("first"))
        insert(view, 0, "b")
        highlighter.call_when_parsed(lambda: calls.append("second"))
    finally:
        release.set()

    qtbot.waitUntil(lambda: bool(calls))
    # The answer of the first request is processed by now.
    qtbot.wait(100)
    assert calls == ["second"]


def test_text_without_grammar(make_view, qtbot):
    view, highlighter = make_view("x = 1 # c\n", language_id=None)
    wait_for_formats(qtbot, highlighter)

    assert spans(highlighter, view, 0) == []
    assert highlighter.get_snapshot() is None
    assert highlighter.get_context_at(0, 8) == K.NORMAL


def test_set_language(make_view, qtbot):
    view, highlighter = make_view('{"a": 1}\n', language_id=None)
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == []

    highlighter.set_language("json")
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == [
        (0, 1, "symbol"),
        (1, 3, "property"),
        (4, 1, "symbol"),
        (6, 1, "number"),
        (7, 1, "symbol"),
    ]


def test_set_color_scheme(make_view, qtbot):
    view, highlighter = make_view("# c\n")
    wait_for_formats(qtbot, highlighter)
    scheme = dict(highlighter.color_scheme)
    scheme["comment"] = ("#123456", True, True)

    highlighter.set_color_scheme(scheme)
    wait_for_formats(qtbot, highlighter)

    (comment,) = view.document().firstBlock().layout().formats()
    assert comment.format.foreground().color().name() == "#123456"
    assert comment.format.fontItalic()
    assert highlighter.get_color_name("comment") == "#123456"


def test_line_count_mismatch_raises(make_view):
    view, highlighter = make_view("x = 1\n")
    highlighter._session.set_text("a\nb\nc\n", highlighter._version)

    with pytest.raises(
        SyntaxSessionError, match="has 4 lines for the version 0"
    ):
        highlighter.get_snapshot()


def test_lookup_inside_an_edit_block_reads_the_current_text(make_view, qtbot):
    view, highlighter = make_view("x = 1\ny = 2\n")
    wait_for_formats(qtbot, highlighter)
    assert highlighter.get_context_at(1, 2) == K.NORMAL

    cursor = view.textCursor()
    cursor.setPosition(0)
    cursor.beginEditBlock()
    assert highlighter.get_context_at(1, 2) == K.NORMAL

    # Qt announces these changes when the block ends.
    cursor.insertText("'''\n")
    assert highlighter.get_context_at(2, 2) == K.STRING
    cursor.insertText("'''\n# ")
    assert highlighter.get_context_at(1, 1) == K.STRING
    assert highlighter.get_context_at(2, 3) == K.COMMENT
    assert highlighter.get_context_at(3, 2) == K.NORMAL

    with pytest.raises(SyntaxSessionError, match="edit block is open"):
        highlighter.highlight_now(0, 1)

    cursor.endEditBlock()
    assert highlighter.get_context_at(2, 3) == K.COMMENT
    assert session_text(highlighter) == "'''\n'''\n# x = 1\ny = 2\n"
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 2) == [(0, 7, "comment")]


def test_empty_edit_block_does_not_hold_back_tokens(make_view, qtbot):
    view, highlighter = make_view("x = 1\n")
    cursor = view.textCursor()
    cursor.beginEditBlock()

    # The tokens of the first request arrive while the block is open.
    qtbot.wait(100)
    assert spans(highlighter, view, 0) == []

    cursor.endEditBlock()
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == [
        (2, 1, "operator"),
        (4, 1, "number"),
    ]


def test_semantic_tokens_need_the_state_of_their_text(make_view, qtbot):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)
    data = [0, 0, 1, SEMANTIC_TOKEN_TYPES.index("parameter"), 0]
    state = highlighter.get_text_state()

    # The syntax thread starts again from the text, with other versions.
    highlighter.set_language("json")
    highlighter.set_language("python")
    highlighter.set_semantic_tokens(state, data)
    wait_for_formats(qtbot, highlighter)
    assert (0, 1, "parameter") not in spans(highlighter, view, 0)

    highlighter.set_semantic_tokens(highlighter.get_text_state(), data)
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0)[0] == (0, 1, "parameter")

    insert(view, 0, "  ")
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0)[0] == (2, 1, "parameter")


def test_semantic_tokens_for_a_state_with_edits_after_it(make_view, qtbot):
    view, highlighter = make_view("a = b\n")
    wait_for_formats(qtbot, highlighter)
    # No event runs between the edits, so neither is sent to the session
    # before the state is read.
    insert(view, 0, "xx")
    state = highlighter.get_text_state()
    insert(view, 0, "yy")

    # The tokens of "xxa = b" color "b".
    data = [0, 6, 1, SEMANTIC_TOKEN_TYPES.index("parameter"), 0]
    highlighter.set_semantic_tokens(state, data)
    wait_for_formats(qtbot, highlighter)

    assert (8, 1, "parameter") in spans(highlighter, view, 0)


def test_unpacked_grammar_replaces_plain_text(make_view, qtbot, monkeypatch):
    unpacked = []

    def get_grammar(language_id, callback=None):
        if not unpacked:
            unpacked.append(callback)
            return None
        return real_get_grammar(language_id)

    monkeypatch.setattr(session_module, "get_grammar", get_grammar)
    view, highlighter = make_view("x = '('\n")
    wait_for_formats(qtbot, highlighter)

    # Lookups do not wait for the grammar.
    assert highlighter.get_context_at(0, 5) == K.NORMAL
    assert spans(highlighter, view, 0) == []

    # A lookup made when the grammar changes already uses the new grammar.
    contexts = []
    highlighter.sig_grammar_changed.connect(
        lambda: contexts.append(highlighter.get_context_at(0, 5))
    )

    with qtbot.waitSignal(highlighter.sig_tokens_applied, timeout=5000):
        unpacked[0]()

    assert contexts == [K.STRING]
    assert highlighter.get_context_at(0, 5) == K.STRING
    assert (4, 3, "string") in spans(highlighter, view, 0)


def test_typing_after_the_tokens_of_a_line_writes_no_formats(make_view, qtbot):
    view, highlighter = make_view("x = foo\ny = 2\n")
    wait_for_formats(qtbot, highlighter)
    writes = []
    write = highlighter._write_formats

    def record(block, *entry):
        writes.append(block.blockNumber())
        write(block, *entry)

    highlighter._write_formats = record
    insert(view, 7, "o")
    assert spans(highlighter, view, 0) == [(2, 1, "operator")]

    # The tokens of the syntax thread are the ones the line already has.
    wait_for_formats(qtbot, highlighter)
    assert writes == []

    insert(view, 4, "'")
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 0) == [(2, 1, "operator"), (4, 5, "string")]
    assert set(writes) == {0}


def test_typing_in_a_colored_word_paints_one_line(make_view, qtbot):
    text = "".join(f"x{line} = 12\n" for line in range(30))
    view, highlighter = make_view(text, lines=20)
    wait_for_formats(qtbot, highlighter)
    qtbot.wait(50)
    # Qt emits this to lay out and paint every visible line again.
    repaints = []
    layout = view.document().documentLayout()
    layout.update.connect(lambda *args: repaints.append(args))
    viewport = view.viewport()
    paints = PaintRecorder(viewport)
    line_height = view.fontMetrics().lineSpacing()
    position = view.document().findBlockByNumber(3).position() + 7

    for typed in range(1, 4):
        insert(view, position + typed - 1, "3")
        # The number is longer before the syntax thread has seen it.
        assert (5, 2 + typed, "number") in spans(highlighter, view, 3)
        wait_for_formats(qtbot, highlighter)

    assert repaints == []
    assert paints.count
    painted = paints.region.boundingRect().height()
    assert painted <= 2 * line_height < viewport.height()

    # The syntax thread colors the rest of the line and no other one.
    paints.clear()
    insert(view, position - 2, "'")
    wait_for_formats(qtbot, highlighter)
    assert (5, 6, "string") in spans(highlighter, view, 3)
    assert repaints == []
    assert paints.region.boundingRect().height() <= 2 * line_height


def test_format_that_makes_a_line_taller_moves_the_lines_after_it(
    make_view, qtbot
):
    view, highlighter = make_view("x = abc\ny = 2\n")
    wait_for_formats(qtbot, highlighter)
    highlighter.formats["string"].setFontPointSize(40)
    repaints = []
    layout = view.document().documentLayout()
    layout.update.connect(lambda *args: repaints.append(args))
    second = view.document().findBlockByNumber(1)
    top = view.blockBoundingGeometry(second).top()

    insert(view, 4, "'")
    wait_for_formats(qtbot, highlighter)
    assert (4, 4, "string") in spans(highlighter, view, 0)
    assert view.blockBoundingGeometry(second).top() > top
    assert repaints


def test_lines_are_asked_for_once_for_a_text(make_view, qtbot):
    view, highlighter = make_view("x = 1\n")
    wait_for_formats(qtbot, highlighter)
    session = highlighter._session
    requests = []
    request_tokens = session.request_tokens

    def record(*args):
        requests.append(args)
        return request_tokens(*args)

    session.request_tokens = record
    highlighter._schedule_request()
    qtbot.wait(50)
    assert requests == []

    insert(view, 0, "y")
    wait_for_formats(qtbot, highlighter)
    highlighter._schedule_request()
    qtbot.wait(50)
    assert len(requests) == 1

    highlighter.rehighlight()
    wait_for_formats(qtbot, highlighter)
    assert len(requests) == 2


def test_merge_and_subtract_ranges():
    rng = random.Random(0)

    def make_ranges():
        starts = [rng.randrange(30) for _ in range(rng.randrange(4))]
        return [(start, start + rng.randrange(1, 9)) for start in starts]

    def list_lines(ranges):
        return {line for start, end in ranges for line in range(start, end)}

    for _ in range(500):
        ranges = make_ranges()
        merged = merge_ranges(ranges)
        assert list_lines(merged) == list_lines(ranges)
        assert all(a[1] < b[0] for a, b in zip(merged, merged[1:]))

        removed = merge_ranges(make_ranges())
        rest = subtract_ranges(merged, removed)
        assert list_lines(rest) == list_lines(merged) - list_lines(removed)
        assert sum(end - start for start, end in rest) == len(
            list_lines(rest)
        )


def test_scrolling_asks_only_for_lines_without_tokens(make_view, qtbot):
    text = "".join(f"x{i} = {i}  # c\n" for i in range(500))
    view, highlighter = make_view(text)
    wait_for_formats(qtbot, highlighter)
    session = highlighter._session
    asked = []
    request_tokens = session.request_tokens

    def record(start_line, end_line):
        asked.extend(range(start_line, end_line))
        return request_tokens(start_line, end_line)

    session.request_tokens = record
    scroll_bar = view.verticalScrollBar()

    for value in (3, 6, 200, 203):
        scroll_bar.setValue(value)
        wait_for_formats(qtbot, highlighter)
    (start, end), = highlighter._get_visible_ranges()
    assert len(asked) == len(set(asked))
    for line in range(start, end):
        assert spans(highlighter, view, line)[0] == (
            len(f"x{line} "), 1, "operator"
        )

    # The lines between two places that were shown are asked for once.
    asked.clear()
    for value in (6, 0, 200):
        scroll_bar.setValue(value)
        qtbot.wait(30)
    assert asked == []

    insert(view, 0, "y")
    wait_for_formats(qtbot, highlighter)
    (start, end), = highlighter._get_visible_ranges()
    assert asked == list(range(start, end))


def test_lines_shown_by_a_cursor_move_get_formats(make_view, qtbot):
    text = "".join(f"x{i} = {i}  # c\n" for i in range(500))
    view, highlighter = make_view(text)
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 400) == []

    cursor = view.textCursor()
    cursor.setPosition(view.document().findBlockByNumber(400).position())
    view.setTextCursor(cursor)
    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 400) == [
        (5, 1, "operator"),
        (7, 3, "number"),
        (12, 3, "comment"),
    ]


def test_hidden_lines_do_not_widen_the_margin(make_view, qtbot):
    view, highlighter = make_view(
        "".join(f"x{i} = {i}  # c\n" for i in range(1000))
    )
    wait_for_formats(qtbot, highlighter)
    document = view.document()
    for line in range(1, 301):
        document.findBlockByNumber(line).setVisible(False)
    document.markContentsDirty(0, document.characterCount())

    wait_for_formats(qtbot, highlighter)
    assert spans(highlighter, view, 302) == [
        (5, 1, "operator"),
        (7, 3, "number"),
        (12, 3, "comment"),
    ]
    assert spans(highlighter, view, 400) == []


def set_lines_visible(view, lines, visible):
    document = view.document()
    for line in lines:
        document.findBlockByNumber(line).setVisible(visible)
    document.markContentsDirty(0, document.characterCount())


def test_hidden_lines_inside_a_view_are_not_requested(make_view, qtbot):
    view, highlighter = make_view(
        "".join(f"x{i} = {i}  # c\n" for i in range(1000))
    )
    wait_for_formats(qtbot, highlighter)
    set_lines_visible(view, range(1, 301), False)
    wait_for_formats(qtbot, highlighter)

    ranges = highlighter._get_visible_ranges()
    assert len(ranges) == 2
    assert ranges[0] == (0, 1) and ranges[1][0] == 301
    assert spans(highlighter, view, 150) == []
    assert len(spans(highlighter, view, 302)) == 3


def test_lines_get_their_colors_when_they_are_shown_again(make_view, qtbot):
    # The view shows all the lines, so showing them scrolls nothing.
    view, highlighter = make_view("a = 1\nb = 2\nc = 3\nd = 4\n", lines=20)
    wait_for_formats(qtbot, highlighter)
    set_lines_visible(view, [1, 2], False)
    insert(view, view.document().findBlockByNumber(1).position(), "# ")
    wait_for_formats(qtbot, highlighter)

    set_lines_visible(view, [1, 2], True)
    qtbot.waitUntil(
        lambda: spans(highlighter, view, 1) == [(0, 7, "comment")]
    )


def faded_lines(view):
    document = view.document()
    return [
        get_faded_text(document.findBlockByNumber(line))
        for line in range(document.blockCount())
    ]


def test_faded_text_keeps_its_colors(make_view, qtbot):
    view, highlighter = make_view("x = 1\ny = 'a'\n")
    wait_for_formats(qtbot, highlighter)

    highlighter.set_faded_ranges([(4, 11)])
    wait_for_formats(qtbot, highlighter)

    assert faded_lines(view) == ["1", "y = '", ""]
    string = view.document().findBlockByNumber(1).layout().formats()[-1]
    expected = highlighter.formats["string"].foreground().color()
    assert string.format.foreground().color().name() == expected.name()

    highlighter.set_faded_ranges([])
    wait_for_formats(qtbot, highlighter)
    assert faded_lines(view) == ["", "", ""]


def test_faded_text_moves_with_the_edits(make_view, qtbot):
    view, highlighter = make_view("a = 1\nb = c\n")
    wait_for_formats(qtbot, highlighter)
    highlighter.set_faded_ranges([(10, 11)])
    wait_for_formats(qtbot, highlighter)

    # The formats are right before the syntax thread answers.
    insert(view, 6, "bb")
    assert faded_lines(view) == ["", "c", ""]
    insert(view, 0, "z = 0\n")
    wait_for_formats(qtbot, highlighter)
    assert faded_lines(view) == ["", "", "c", ""]
    insert(view, 8, "\n")
    wait_for_formats(qtbot, highlighter)
    assert faded_lines(view) == ["", "", "", "c", ""]


def test_faded_lines_are_written_when_they_are_shown(make_view, qtbot):
    view, highlighter = make_view("x = 1\n" * 500)
    wait_for_formats(qtbot, highlighter)
    highlighter.set_faded_ranges([(0, 3000)])
    wait_for_formats(qtbot, highlighter)
    assert faded_lines(view)[400] == ""

    view.verticalScrollBar().setValue(400)
    wait_for_formats(qtbot, highlighter)
    assert faded_lines(view)[400] == "x = 1"
