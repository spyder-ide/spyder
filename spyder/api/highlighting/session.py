# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Parsing of one text on a syntax thread.

A :class:`SyntaxSession` is the handle a widget keeps for its text. Every
method returns at once and does its work on :data:`SYNTAX_EXECUTOR`, a few
threads shared by all sessions. Calls on one session run one at a time, in
the order they were made, so a token request always sees the edits sent
before it. Sessions do not wait for the calls of each other.

Their threads still take turns for the GIL. py-tree-sitter releases it for
the first parse of a text and keeps it for a parse that starts from an
earlier tree. A session therefore keeps the tokens of every line it computed
and only computes the lines that an edit changed.
"""

from __future__ import annotations

# Standard library imports
import logging
import re
import threading
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

# Local imports
from spyder.api.highlighting.document import (
    SyntaxDocument,
    SyntaxSnapshot,
    Token,
    normalize_newlines,
)
from spyder.api.highlighting.grammars import get_grammar
from spyder.api.highlighting.patterns import LinkPatterns
from spyder.api.highlighting.semantic import (
    Replacement,
    SemanticLines,
    decode_semantic_tokens,
)
from spyder.api.highlighting.tokens import TokenKind


logger = logging.getLogger(__name__)

SYNTAX_EXECUTOR = ThreadPoolExecutor(
    max_workers=3, thread_name_prefix="spyder-syntax"
)
"""Threads that parse. A session uses one of them at a time."""

Edit = tuple[int, int, int, str]
"""``(line, character, removed, text)``: ``removed`` UTF-16 code units after
the position are replaced by ``text``. A line break is one unit, as in
``QTextDocument`` positions."""

BLANK = 1
"""Flag of a span of spaces or tabs."""

LINK = 2
"""Flag of a span that matches one of the session's patterns."""

FlaggedToken = tuple[int, int, int, int]
"""``(start, length, kind, flags)`` of a span in one line, in UTF-16 code
units."""

_BLANKS = re.compile(r"[ \t]+")

_MAGIC = re.compile(r"[ \t]*(%%?\w[^\s]*|![^\s]*)")
"""IPython magic or shell escape at the start of a line."""

_PAST_LINE = float("inf")
"""Column after every column of a line."""

_NO_TOKEN = (_PAST_LINE, 0, 0)
_NO_SPAN = (_PAST_LINE, _PAST_LINE)

_TEXT_KINDS = (TokenKind.STRING, TokenKind.COMMENT)

IPYTHON = "ipython"
"""Language of Python text with IPython magics. It uses the Python grammar."""


class SyntaxSessionError(Exception):
    """A syntax session or its highlighter cannot do what was asked.

    It is not a ``RuntimeError``, which the widgets take for a deleted Qt
    object and ignore.
    """


@dataclass(frozen=True)
class SyntaxTokens:
    """Answer to :meth:`SyntaxSession.request_tokens`."""

    version: int
    """Version of the text the tokens were computed for."""

    start_line: int
    """Line of the first item of :attr:`lines`."""

    lines: list[list[FlaggedToken]]
    """Tokens of consecutive lines. A line whose tokens did not change has
    the list of the earlier answers, which must not be modified."""

    line_count: int
    """Number of lines of the whole text."""

    snapshot: SyntaxSnapshot | None
    """Parsed state of the whole text. ``None`` without a grammar."""


def _count_utf16_units(text: str) -> int:
    if text.isascii():
        return len(text)

    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _find_end_of_inserted(
    line: int, character: int, text: str
) -> tuple[int, int]:
    """Position after ``text`` once it is inserted at a position."""
    text = normalize_newlines(text)
    breaks = text.count("\n")
    last_line = text[text.rfind("\n") + 1 :]
    return (
        line + breaks,
        (0 if breaks else character) + _count_utf16_units(last_line),
    )


def _get_utf16_columns(text: str) -> list[int] | None:
    """UTF-16 offset of every character of ``text``, plus its length.

    ``None`` when offsets and indexes are the same.
    """
    if text.isascii():
        return None

    columns = [0]
    for character in text:
        columns.append(columns[-1] + (2 if ord(character) > 0xFFFF else 1))

    return columns


def flag_tokens(
    text: str,
    tokens: list[Token],
    blanks: bool,
    patterns: re.Pattern | LinkPatterns | None,
) -> list[FlaggedToken]:
    """Split the tokens of the line ``text`` where its flags change.

    ``tokens`` must be sorted and must not overlap. Blank and link spans
    without a token are reported with the normal kind.
    """
    blank_spans: list[tuple[int, int]] = []
    link_spans: list[tuple[int, int]] = []
    if blanks or patterns is not None:
        columns = _get_utf16_columns(text)

        def add(match, spans):
            start, end = match.span()
            if columns is not None:
                start, end = columns[start], columns[end]
            spans.append((start, end))

        if blanks:
            for match in _BLANKS.finditer(text):
                add(match, blank_spans)
        if patterns is not None:
            for match in patterns.finditer(text):
                add(match, link_spans)

    if not blank_spans and not link_spans:
        return [(start, length, kind, 0) for start, length, kind in tokens]

    # Each of the three sequences is sorted and its items do not overlap, so
    # one pass through each finds the items at every column.
    token_iter = iter(tokens)
    token_start, length, token_kind = next(token_iter, _NO_TOKEN)
    token_end = token_start + length
    blank_iter = iter(blank_spans)
    blank_start, blank_end = next(blank_iter, _NO_SPAN)
    link_iter = iter(link_spans)
    link_start, link_end = next(link_iter, _NO_SPAN)

    flagged: list[FlaggedToken] = []
    piece_start = piece_end = -1
    piece_kind = piece_flags = 0
    start = 0
    while True:
        while token_end <= start:
            token_start, length, token_kind = next(token_iter, _NO_TOKEN)
            token_end = token_start + length
        while blank_end <= start:
            blank_start, blank_end = next(blank_iter, _NO_SPAN)
        while link_end <= start:
            link_start, link_end = next(link_iter, _NO_SPAN)

        # ``end`` is the next column where the kind or a flag changes.
        if token_start <= start:
            kind = token_kind
            end = token_end
        else:
            kind = 0
            end = token_start
        flags = 0
        if blank_start <= start:
            flags = BLANK
            if blank_end < end:
                end = blank_end
        elif blank_start < end:
            end = blank_start
        if link_start <= start:
            flags |= LINK
            if link_end < end:
                end = link_end
        elif link_start < end:
            end = link_start

        if end == _PAST_LINE:
            break

        if kind or flags:
            if (
                start == piece_end
                and kind == piece_kind
                and flags == piece_flags
            ):
                flagged[-1] = (piece_start, end - piece_start, kind, flags)
            else:
                piece_start = start
                flagged.append((start, end - start, kind, flags))
            piece_end = end
            piece_kind = kind
            piece_flags = flags

        start = end

    return flagged


def overlay(tokens: list[Token], start: int, length: int, kind: int):
    """Tokens of a line after giving ``kind`` to a span of it."""
    end = start + length
    result = []
    placed = False
    for token_start, token_length, token_kind in tokens:
        token_end = token_start + token_length
        if token_end <= start or token_start >= end:
            if not placed and token_start >= end:
                result.append((start, length, kind))
                placed = True
            result.append((token_start, token_length, token_kind))
            continue

        if token_start < start:
            result.append((token_start, start - token_start, token_kind))
        if not placed:
            result.append((start, length, kind))
            placed = True
        if token_end > end:
            result.append((end, token_end - end, token_kind))

    if not placed:
        result.append((start, length, kind))

    return result


class SyntaxSession:
    """Text parsed on a syntax thread for one widget.

    Parameters
    ----------
    language_id: str | None
        LSP ``languageId`` of the text, or :data:`IPYTHON`. Without a grammar
        for it, the session only reports blank and link spans.
    text: str
        Initial text.
    version: int
        Version of the initial text.
    grammar_changed: Callable[[SyntaxSession], None] | None
        Called with the session, on a syntax thread, when a grammar unpacked
        later replaces the one it started with. The tokens of every line can
        change.
    """

    MAX_REPLACEMENTS = 2048
    """Number of replacements that semantic tokens can be moved through."""

    def __init__(
        self,
        language_id: str | None,
        text: str = "",
        version: int = 0,
        grammar_changed: Callable[[SyntaxSession], None] | None = None,
    ):
        self.language_id = language_id
        self._ipython = language_id == IPYTHON
        self._grammar_changed = grammar_changed

        # Calls that have not run. One syntax thread at a time runs them.
        self._calls: deque[tuple] = deque()
        self._running = False
        self._lock = threading.Lock()

        # State below belongs to the syntax thread that runs the calls.
        self._document: SyntaxDocument | None = None
        self._lines: list[str] | None = None
        self._version = version
        self._blanks = False
        self._patterns: re.Pattern | LinkPatterns | None = None
        self._error: BaseException | None = None
        # Flagged tokens of every line. None for a line whose tokens are
        # not known.
        self._cache: list[list[FlaggedToken] | None] = []

        # Semantic tokens are computed for one version of the text. The
        # replacements made after the floor version put them in place in a
        # later one.
        self._semantic = SemanticLines()
        self._replacements: list[tuple[int, Replacement]] = []
        self._semantic_floor = version

        self._queue_guarded_call(self._open, text)

    def _queue_call(self, function, *args) -> None:
        """Run ``function`` on a syntax thread after the queued calls."""
        with self._lock:
            self._calls.append((function, args))
            if self._running:
                return

            self._running = True

        SYNTAX_EXECUTOR.submit(self._run_calls)

    def _queue_guarded_call(self, function, *args) -> None:
        """Queue ``function`` to run unless the session failed or closed."""
        self._queue_call(self._run_unless_failed, function, *args)

    # ---- Syntax thread ---------------------------------------------------
    def _run_calls(self) -> None:
        while True:
            with self._lock:
                if not self._calls:
                    self._running = False
                    return

                function, args = self._calls.popleft()

            function(*args)

    def _run_unless_failed(self, function, *args) -> None:
        if self._error is not None:
            return

        try:
            function(*args)
        except BaseException as error:
            # The state of the session can be wrong from here on. Every
            # token request raises this error.
            self._error = error
            logger.error("A syntax session failed", exc_info=error)

    def _get_grammar_language(self) -> str | None:
        return "python" if self._ipython else self.language_id

    def _open(self, text: str) -> None:
        language_id = self._get_grammar_language()
        grammar = (
            None
            if language_id is None
            else get_grammar(language_id, self._on_grammar_unpacked)
        )
        if grammar is None:
            self._lines = normalize_newlines(text).split("\n")
        else:
            self._document = SyntaxDocument(grammar, text)

        self._forget_tokens()

    def _on_grammar_unpacked(self) -> None:
        self._queue_guarded_call(self._use_unpacked_grammar)

    def _use_unpacked_grammar(self) -> None:
        grammar = get_grammar(self._get_grammar_language())
        document = self._document
        current = None if document is None else document.grammar
        if grammar is None or grammar is current:
            return

        text = "\n".join(self._lines) if document is None else document.text
        self._document = SyntaxDocument(grammar, text)
        self._lines = None
        self._forget_tokens()
        if self._grammar_changed is not None:
            self._grammar_changed(self)

    def _forget_tokens(self) -> None:
        document = self._document
        count = len(self._lines) if document is None else document.line_count
        self._cache = [None] * count

    def _set_text(self, text: str, version: int) -> None:
        self._version = version
        self._semantic.clear()
        self._replacements = []
        self._semantic_floor = version
        if self._document is None:
            self._lines = normalize_newlines(text).split("\n")
        else:
            self._document.set_text(text)

        self._forget_tokens()

    def _edit(self, edits: list[Edit], version: int) -> None:
        self._version = version
        document = self._document
        if document is None:
            # Without a grammar the text is only needed for the flags.
            document = _PlainText(self._lines)

        replacements = self._replacements
        cache = self._cache
        for line, character, removed, text in edits:
            end_line, end_character = document.splice(
                line, character, removed, text
            )
            new_line, new_character = _find_end_of_inserted(
                line, character, text
            )
            cache[line : end_line + 1] = [None] * (new_line - line + 1)
            replacement = (
                line,
                character,
                end_line,
                end_character,
                new_line,
                new_character,
            )
            self._semantic.follow_replacement(replacement)
            replacements.append((version, replacement))

        if len(replacements) > self.MAX_REPLACEMENTS:
            dropped = len(replacements) - self.MAX_REPLACEMENTS // 2
            self._semantic_floor = replacements[dropped - 1][0]
            del replacements[:dropped]

        if self._document is None:
            self._lines = document.lines

    def _set_semantic(self, version: int, data: Sequence[int] | None) -> None:
        semantic = SemanticLines()
        if data is not None:
            if not self._semantic_floor <= version <= self._version:
                # The replacements made after that version are not all known.
                return

            semantic.set(decode_semantic_tokens(data))
            for replacement_version, replacement in self._replacements:
                if replacement_version > version:
                    semantic.follow_replacement(replacement)

        cache = self._cache
        previous = self._semantic
        for line, tokens in enumerate(cache):
            if tokens is not None and (
                semantic.get_line(line) != previous.get_line(line)
            ):
                cache[line] = None

        self._semantic = semantic

    def _set_extras(
        self, blanks: bool, patterns: re.Pattern | LinkPatterns | None
    ) -> None:
        self._blanks = blanks
        self._patterns = patterns
        self._forget_tokens()

    def _close(self) -> None:
        self._error = SyntaxSessionError("The syntax session is closed")
        self._document = None
        self._lines = None
        self._cache = []

    def _answer(self, future: Future, start_line: int, end_line: int) -> None:
        if not future.set_running_or_notify_cancel():
            return

        if self._error is not None:
            future.set_exception(self._error)
            return

        try:
            result = self._get_tokens(start_line, end_line)
        except BaseException as error:
            future.set_exception(error)
        else:
            future.set_result(result)

    def _get_tokens(self, start_line: int, end_line: int) -> SyntaxTokens:
        """Tokens of the lines ``start_line`` (included) to ``end_line``.

        With a grammar, the text is parsed first and the cached lines whose
        tokens the parse changed are dropped. The lines that are not cached
        are computed. Raises ``SyntaxSessionError`` if the cache and the
        text disagree on the number of lines.
        """
        document = self._document
        if document is None:
            snapshot = None
            line_count = len(self._lines)
        else:
            changes = document.take_changes()
            snapshot = document.get_snapshot()
            line_count = document.line_count
            if changes is None:
                self._forget_tokens()
            else:
                for first, end in changes:
                    self._cache[first:end] = [None] * (end - first)

        cache = self._cache
        if len(cache) != line_count:
            raise SyntaxSessionError(
                f"Tokens are kept for {len(cache)} lines of a text that has "
                f"{line_count}"
            )

        start_line = max(start_line, 0)
        end_line = min(end_line, line_count)
        line = start_line
        while line < end_line:
            if cache[line] is not None:
                line += 1
                continue

            end = line + 1
            while end < end_line and cache[end] is None:
                end += 1

            cache[line:end] = self._compute_tokens(line, end, snapshot)
            line = end

        return SyntaxTokens(
            self._version,
            start_line,
            cache[start_line:end_line],
            line_count,
            snapshot,
        )

    def _compute_tokens(
        self, start_line: int, end_line: int, snapshot: SyntaxSnapshot | None
    ) -> list[list[FlaggedToken]]:
        """Flagged tokens of lines of the text, from its parsed state."""
        flagged = self._blanks or self._patterns is not None
        if snapshot is None:
            texts = self._lines[start_line:end_line]
            tokens = [[] for _ in texts]
        else:
            tokens = self._document.get_tokens(start_line, end_line)
            texts = None
            if flagged or self._ipython:
                starts = snapshot.starts
                if end_line < len(starts):
                    end = starts[end_line] - 1
                else:
                    end = len(snapshot.source)
                texts = (
                    snapshot.source[starts[start_line] : end]
                    .decode("utf-8", "surrogatepass")
                    .split("\n")
                )

        semantic = self._semantic
        if semantic:
            for index, line in enumerate(tokens):
                semantic_tokens = semantic.get_line(start_line + index)
                for start, length, kind in semantic_tokens:
                    line = overlay(line, start, length, kind)
                tokens[index] = line

        if texts is not None and self._ipython:
            for index, text in enumerate(texts):
                match = _MAGIC.match(text)
                if match is None:
                    continue

                start, end = match.span(1)
                columns = _get_utf16_columns(text)
                if columns is not None:
                    start, end = columns[start], columns[end]
                # The text of a string or a comment is not a magic.
                if not any(
                    token_start <= start < token_start + length
                    and kind in _TEXT_KINDS
                    for token_start, length, kind in tokens[index]
                ):
                    tokens[index] = overlay(
                        tokens[index], start, end - start, TokenKind.MAGIC
                    )

        if not flagged:
            return [
                [(start, length, kind, 0) for start, length, kind in line]
                for line in tokens
            ]

        blanks = self._blanks
        patterns = self._patterns
        return [
            flag_tokens(text, line, blanks, patterns)
            for text, line in zip(texts, tokens)
        ]

    # ---- Any thread ------------------------------------------------------
    def set_text(self, text: str, version: int) -> None:
        """Replace the whole text. ``version`` identifies the new text."""
        self._queue_guarded_call(self._set_text, text, version)

    def edit(self, edits: list[Edit], version: int) -> None:
        """Apply ``edits`` in order. ``version`` identifies the new text.

        Semantic tokens can be set for ``version`` and for the versions of
        earlier calls, not for the texts between the edits of one call.
        """
        self._queue_guarded_call(self._edit, edits, version)

    def set_semantic_tokens(
        self, version: int, data: Sequence[int] | None
    ) -> None:
        """Color the text with the semantic tokens of a language server.

        They are painted over the syntax tokens and follow the later edits
        of the text, until they are set again.

        Parameters
        ----------
        version: int
            Version of the text that the server computed the tokens for.
            Tokens for a version that is too old to follow are ignored.
        data: Sequence[int] | None
            ``data`` of an LSP ``SemanticTokens`` result that uses the
            legend of :mod:`spyder.api.highlighting.semantic`. ``None`` removes
            the semantic tokens.
        """
        self._queue_guarded_call(self._set_semantic, version, data)

    def set_extras(
        self,
        blanks: bool = False,
        patterns: re.Pattern | LinkPatterns | None = None,
    ) -> None:
        """Choose the flags reported with the tokens.

        Parameters
        ----------
        blanks: bool
            Flag runs of spaces and tabs with :data:`BLANK`.
        patterns: re.Pattern | LinkPatterns | None
            Flag the matches of these patterns with :data:`LINK`.
        """
        self._queue_guarded_call(self._set_extras, blanks, patterns)

    def request_tokens(
        self, start_line: int, end_line: int
    ) -> Future[SyntaxTokens]:
        """Tokens of the lines ``start_line`` (included) to ``end_line``."""
        future: Future[SyntaxTokens] = Future()
        self._queue_call(self._answer, future, start_line, end_line)
        return future

    def close(self) -> None:
        """Stop the session. The token requests made after this raise."""
        self._queue_guarded_call(self._close)


class _PlainText:
    """Lines of a text without a grammar."""

    def __init__(self, lines: list[str]):
        self.lines = lines

    @staticmethod
    def _get_index(line: str, character: int) -> int:
        if line.isascii():
            return min(character, len(line))

        units = line.encode("utf-16-le", "surrogatepass")[: 2 * character]
        return len(units.decode("utf-16-le", "surrogatepass"))

    def _check_line(self, line: int) -> None:
        if not 0 <= line < len(self.lines):
            raise ValueError(
                f"Line {line} is outside the document, which has "
                f"{len(self.lines)} lines"
            )

    def splice(
        self, line: int, character: int, removed: int, text: str
    ) -> tuple[int, int]:
        lines = self.lines
        self._check_line(line)
        head = lines[line][: self._get_index(lines[line], character)]
        rest = "\n".join(lines[line:])[len(head) :]
        units = rest.encode("utf-16-le", "surrogatepass")
        if 2 * removed > len(units):
            raise ValueError(
                f"The edit removes {removed} code units and the text has "
                f"{len(units) // 2} after its start"
            )

        tail = units[2 * removed :].decode("utf-16-le", "surrogatepass")
        new = (head + normalize_newlines(text) + tail).split("\n")
        self.lines = lines[:line] + new
        return _find_end_of_inserted(
            line,
            character,
            units[: 2 * removed].decode("utf-16-le", "surrogatepass"),
        )

