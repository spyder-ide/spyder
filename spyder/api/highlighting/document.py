# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Incrementally parsed text and its highlight tokens.

Positions follow the LSP default and Qt. Lines are zero-based and characters
are UTF-16 code units. A :class:`SyntaxDocument` must be used from one thread
at a time. A :class:`SyntaxSnapshot` is immutable and can be read from any
thread.
"""

from __future__ import annotations

# Standard library imports
import bisect
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import accumulate

# Third party imports
import tree_sitter

# Local imports
from spyder.api.highlighting.grammars import Grammar
from spyder.api.highlighting.tokens import TokenKind


Token = tuple[int, int, int]
"""``(start, length, kind)`` of a span in one line, in UTF-16 code units.
``kind`` is a :class:`~spyder.api.highlighting.tokens.TokenKind` value."""

# Lone surrogates are valid in a Qt document, so they must survive encoding.
_ERRORS = "surrogatepass"

FRESH_PARSE_CHILDREN = 10_000
"""Children of the root node from which a text is parsed without its earlier
tree.

A parse that reuses the earlier tree keeps the GIL, and its time grows with
the number of these children. A fresh parse takes a bit longer than that for a
root with this many children, but it lets the other threads run meanwhile."""

_CONTEXT_KINDS = frozenset({int(TokenKind.STRING), int(TokenKind.COMMENT)})


def normalize_newlines(text: str) -> str:
    """Use ``\\n`` for every line break, as tree-sitter only counts those."""
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")

    return text


def _find_line_starts(source: bytes) -> list[int]:
    lines = source.split(b"\n")
    starts = [0]
    starts.extend(accumulate(len(line) + 1 for line in lines[:-1]))
    return starts


def _count_common_prefix(first: bytes, second: bytes) -> int:
    """Number of leading bytes that two byte strings share."""
    low, high = 0, min(len(first), len(second))
    while low < high:
        middle = (low + high + 1) // 2
        if first[low:middle] == second[low:middle]:
            low = middle
        else:
            high = middle - 1

    return low


def _count_common_suffix(first: bytes, second: bytes, limit: int) -> int:
    """Number of trailing bytes that two byte strings share, up to ``limit``."""
    low, high = 0, limit
    while low < high:
        middle = (low + high + 1) // 2
        if (
            first[len(first) - middle : len(first) - low]
            == second[len(second) - middle : len(second) - low]
        ):
            low = middle
        else:
            high = middle - 1

    return low


BRACKETS = {"(": ")", "[": "]", "{": "}"}
"""Closing bracket of every opening one."""

_OPENING = {closing: opening for opening, closing in BRACKETS.items()}

UNPAIRED = (-1, -1)
"""What :meth:`SyntaxSnapshot.find_matching_bracket` returns for a bracket
that the parser found no partner for."""


def _count_utf16_units(content: bytes) -> int:
    text = content.decode("utf-8", _ERRORS)
    return len(text.encode("utf-16-le", _ERRORS)) // 2


def _get_byte_column(content: bytes, character: int) -> int:
    """Byte offset in the line ``content`` of the UTF-16 ``character``.

    Offsets past the end of the line clamp to its length.
    """
    if content.isascii():
        return min(character, len(content))

    units = content.decode("utf-8", _ERRORS).encode("utf-16-le", _ERRORS)
    prefix = units[: 2 * character].decode("utf-16-le", _ERRORS)
    return len(prefix.encode("utf-8", _ERRORS))


def _convert_spans_to_utf16(content: bytes, spans: list[Token]) -> list[Token]:
    """Spans of the line ``content`` in UTF-16 code units instead of bytes.

    ``spans`` must be sorted and must not overlap.
    """
    converted = []
    position = character = 0
    for start, length, kind in spans:
        character += _count_utf16_units(content[position:start])
        units = _count_utf16_units(content[start : start + length])
        converted.append((character, units, kind))
        character += units
        position = start + length

    return converted


def compute_tokens(
    grammar: Grammar,
    tree: tree_sitter.Tree,
    source: bytes,
    starts: list[int],
    start_line: int,
    end_line: int,
    only: frozenset[int] | None = None,
    extensions: Sequence[tuple[int, int, int]] = (),
) -> list[list[Token]]:
    """Tokens of the lines ``start_line`` (included) to ``end_line``.

    The result has one list per line, clipped to the lines of the text. A
    nested capture overrides its ancestors and, for the same node, the last
    pattern of the query wins. Spans of normal text are left out.

    With ``only``, captures of other kinds are ignored. A string then keeps
    its kind over the escapes and the code embedded in it.

    ``extensions`` are the spans found by :func:`compute_extensions`.
    """
    line_count = len(starts)
    start_line = max(start_line, 0)
    end_line = min(end_line, line_count)
    if start_line >= end_line:
        return []

    first = starts[start_line]
    # One byte past the text stands for the line break of the last line.
    last = starts[end_line] if end_line < line_count else len(source) + 1

    cursor = tree_sitter.QueryCursor(grammar.highlights)
    # Must be a byte range. py-tree-sitter keeps the GIL for a small one and
    # releases it for any point range, and getting it back from a busy
    # thread takes a switch interval.
    cursor.set_byte_range(first, min(last, len(source)))
    kinds = grammar.capture_kinds

    captures = []
    for pattern, match in cursor.matches(tree.root_node):
        for name, nodes in match.items():
            kind = kinds[name]
            if kind is None or (only is not None and kind not in only):
                continue
            for node in nodes:
                captures.append(
                    (node.start_byte, -node.end_byte, pattern, kind)
                )

    # Ancestors first, then by pattern, so painting in order leaves the
    # innermost and last capture on top.
    captures.sort()

    painted = bytearray(last - first)
    bounds = set()
    for start_byte, negative_end, _, kind in captures:
        begin = max(start_byte, first) - first
        end = min(-negative_end, last) - first
        if end <= begin:
            continue
        painted[begin:end] = bytes((kind,)) * (end - begin)
        bounds.add(begin)
        bounds.add(end)

    for start_byte, end_byte, kind in extensions:
        begin = max(start_byte, first) - first
        end = min(end_byte, last) - first
        if end <= begin or (only is not None and kind not in only):
            continue
        painted[begin:end] = bytes((kind,)) * (end - begin)
        bounds.add(begin)
        bounds.add(end)

    ordered = sorted(bounds)
    bound_count = len(ordered)
    index = 0
    result = []
    for line in range(start_line, end_line):
        line_start = starts[line] - first
        if line + 1 < line_count:
            line_end = starts[line + 1] - 1 - first
        else:
            line_end = len(source) - first

        while index < bound_count and ordered[index] <= line_start:
            index += 1

        spans: list[Token] = []
        span_start = line_start
        kind = painted[line_start] if line_end > line_start else 0
        while index < bound_count and ordered[index] < line_end:
            bound = ordered[index]
            index += 1
            next_kind = painted[bound]
            if next_kind != kind:
                if kind:
                    spans.append(
                        (span_start - line_start, bound - span_start, kind)
                    )
                kind = next_kind
                span_start = bound

        if kind and line_end > span_start:
            spans.append(
                (span_start - line_start, line_end - span_start, kind)
            )

        if spans:
            content = source[first + line_start : first + line_end]
            if not content.isascii():
                spans = _convert_spans_to_utf16(content, spans)

        result.append(spans)

    return result


def _find_continued_line_end(
    source: bytes, starts: list[int], line: int
) -> int:
    """End of a line, after the lines a final backslash continues it on."""
    while True:
        if line + 1 >= len(starts):
            return len(source)

        end = starts[line + 1] - 1
        content = source[starts[line] : end]
        backslashes = len(content) - len(content.rstrip(b"\\"))
        if backslashes % 2 == 0:
            return end

        line += 1


Marks = dict[int, tuple[int, bool, int]]
"""Start byte of every capture of the extend query -> its end byte, whether
its span runs to the end of the text, and its kind."""


def find_marks(
    grammar: Grammar,
    tree: tree_sitter.Tree,
    ranges: Sequence[tuple[int, int]] | None = None,
) -> Marks:
    """Captures of the extend query, in the whole tree or in byte ranges."""
    marks: Marks = {}
    if grammar.extend is None or not tree.root_node.has_error:
        return marks

    cursor = tree_sitter.QueryCursor(grammar.extend)
    for byte_range in [None] if ranges is None else ranges:
        if byte_range is not None:
            cursor.set_byte_range(*byte_range)

        for pattern, match in cursor.matches(tree.root_node):
            whole_text = grammar.extend_scopes[pattern] == "text"
            for name, nodes in match.items():
                kind = grammar.capture_kinds[name]
                if kind is None:
                    continue
                for node in nodes:
                    start = node.start_byte
                    if start in marks:
                        whole_text = whole_text or marks[start][1]
                    marks[start] = (node.end_byte, whole_text, kind)

    return marks


def compute_extensions(
    marks: Marks, source: bytes, starts: list[int]
) -> list[tuple[int, int, int]]:
    """``(start byte, end byte, kind)`` of the spans that ``marks`` start."""
    extensions = []
    for start, (_, whole_text, kind) in sorted(marks.items()):
        if whole_text:
            end = len(source)
        else:
            line = bisect.bisect_right(starts, start) - 1
            end = _find_continued_line_end(source, starts, line)
        extensions.append((start, end, kind))

    return extensions


@dataclass(frozen=True)
class SyntaxSnapshot:
    """Parsed state of a text at one moment."""

    grammar: Grammar
    tree: tree_sitter.Tree
    source: bytes
    starts: list[int]
    extensions: Sequence[tuple[int, int, int]] = ()
    marks: Marks = field(default_factory=dict)
    _lines: dict[int, list[Token]] = field(
        default_factory=dict, repr=False, compare=False
    )
    _contexts: dict[int, list[Token]] = field(
        default_factory=dict, repr=False, compare=False
    )

    @property
    def line_count(self) -> int:
        return len(self.starts)

    def get_tokens(self, start_line: int, end_line: int) -> list[list[Token]]:
        """Tokens of the lines ``start_line`` (included) to ``end_line``."""
        return compute_tokens(
            self.grammar,
            self.tree,
            self.source,
            self.starts,
            start_line,
            end_line,
            extensions=self.extensions,
        )

    def get_line_tokens(self, line: int) -> list[Token]:
        """Tokens of one line. An unknown line has none."""
        if line not in self._lines:
            tokens = self.get_tokens(line, line + 1)
            self._lines[line] = tokens[0] if tokens else []

        return self._lines[line]

    def get_kind_at(self, line: int, character: int) -> int:
        """``TokenKind`` value of the character at a position."""
        for start, length, kind in self.get_line_tokens(line):
            if start <= character < start + length:
                return kind

        return 0

    def get_context_at(self, line: int, character: int) -> int:
        """Whether a position is in a string, a comment or neither.

        Returns ``TokenKind.STRING``, ``TokenKind.COMMENT`` or
        ``TokenKind.NORMAL``. Code embedded in a string is in the string.
        """
        if line not in self._contexts:
            tokens = compute_tokens(
                self.grammar,
                self.tree,
                self.source,
                self.starts,
                line,
                line + 1,
                only=_CONTEXT_KINDS,
                extensions=self.extensions,
            )
            self._contexts[line] = tokens[0] if tokens else []

        for start, length, kind in self._contexts[line]:
            if start <= character < start + length:
                return kind

        return 0

    def find_matching_bracket(
        self, line: int, character: int
    ) -> tuple[int, int] | None:
        """Bracket that the parser pairs with the one at a position.

        Returns the ``(line, character)`` of the partner, or :data:`UNPAIRED`
        for a bracket that has none. Returns ``None`` when the tree does not
        tell. That is the case when the position holds no bracket token, as
        in a string or a comment, and when the grammar does not make the
        two brackets children of one node.
        """
        starts = self.starts
        if not 0 <= line < len(starts):
            return None

        source = self.source
        start = starts[line]
        end = starts[line + 1] - 1 if line + 1 < len(starts) else len(source)
        offset = start + _get_byte_column(source[start:end], character)
        node = self.tree.root_node.descendant_for_byte_range(
            offset, offset + 1
        )
        if node is None or node.is_named or node.start_byte != offset:
            return None

        kind = node.type
        if kind in BRACKETS:
            opening, closing = kind, BRACKETS[kind]
        elif kind in _OPENING:
            opening, closing = _OPENING[kind], kind
        else:
            return None

        parent = node.parent
        if parent is None:
            return None

        # Brackets of the same kind nest among the children of the node.
        opened = []
        cursor = parent.walk()
        cursor.goto_first_child()
        while True:
            child = cursor.node
            if not (child.is_named or child.is_missing):
                if child.type == opening:
                    opened.append(child.start_byte)
                elif child.type == closing:
                    partner = opened.pop() if opened else None
                    if child.start_byte == offset:
                        if partner is None:
                            break

                        return self._get_position(partner)

                    if partner == offset:
                        return self._get_position(child.start_byte)

            if not cursor.goto_next_sibling():
                break

        # A node without errors has all its brackets, so the grammar keeps
        # the partner somewhere else.
        return UNPAIRED if parent.has_error else None

    def _get_position(self, offset: int) -> tuple[int, int]:
        """Line and UTF-16 character of a byte offset."""
        starts = self.starts
        line = bisect.bisect_right(starts, offset) - 1
        return line, _count_utf16_units(self.source[starts[line] : offset])

    def copy_with_edits(
        self, edits: Sequence[tuple[int, int, int, str]]
    ) -> SyntaxSnapshot:
        """Snapshot of the text after ``edits``.

        Every edit is ``(line, character, removed, text)``, as
        :meth:`SyntaxDocument.splice` takes them.
        """
        document = SyntaxDocument.from_snapshot(self)
        for edit in edits:
            document.splice(*edit)

        return document.get_snapshot()

    def copy_with_text(self, text: str) -> SyntaxSnapshot:
        """Snapshot of ``text``, parsed again only where it differs."""
        document = SyntaxDocument.from_snapshot(self)
        if not document.update(text):
            return self

        return document.get_snapshot()


class SyntaxDocument:
    """Text parsed by tree-sitter and kept up to date with its edits."""

    def __init__(self, grammar: Grammar, text: str = ""):
        self.grammar = grammar
        self._parser = tree_sitter.Parser(grammar.language)
        self._tree: tree_sitter.Tree | None = None
        self._source = b""
        self._starts = [0]
        self._parsed = False
        self._can_parse_afresh = True
        self._marks: Marks = {}
        # Bytes replaced after the last parse, in offsets of the current
        # text.
        self._replaced: tuple[int, int] | None = None
        # Spans of the last parse, in offsets of the current text.
        self._extensions: list[tuple[int, int, int]] = []
        # What take_changes returns next.
        self._changes: list[tuple[int, int]] | None = None
        self.set_text(text)

    @classmethod
    def from_snapshot(cls, snapshot: SyntaxSnapshot) -> SyntaxDocument:
        """Document with the text and the tree of ``snapshot``.

        It always reuses the tree, which is the fastest way to parse for a
        thread that waits for the result.
        """
        document = cls(snapshot.grammar)
        document._can_parse_afresh = False
        document._source = snapshot.source
        document._starts = snapshot.starts
        document._tree = snapshot.tree.copy()
        document._marks = snapshot.marks
        document._extensions = list(snapshot.extensions)
        document._parsed = True
        return document

    @property
    def line_count(self) -> int:
        return len(self._starts)

    @property
    def text(self) -> str:
        """Current text, with ``\\n`` line breaks."""
        return self._source.decode("utf-8", _ERRORS)

    def set_text(self, text: str) -> None:
        """Replace the whole text."""
        self._source = normalize_newlines(text).encode("utf-8", _ERRORS)
        self._starts = _find_line_starts(self._source)
        self._tree = None
        self._parsed = False
        self._replaced = None
        self._changes = None

    def update(self, text: str) -> bool:
        """Replace the whole text, parsing again only where it differs.

        Returns whether the text changed.
        """
        source = normalize_newlines(text).encode("utf-8", _ERRORS)
        old = self._source
        if source == old:
            return False

        start = _count_common_prefix(old, source)
        suffix = _count_common_suffix(
            old, source, min(len(old), len(source)) - start
        )
        old_end = len(old) - suffix
        starts = self._starts
        self._replace_bytes(
            start,
            old_end,
            bisect.bisect_right(starts, start) - 1,
            bisect.bisect_right(starts, old_end) - 1,
            source[start : len(source) - suffix],
        )
        return True

    def _get_line_end(self, line: int) -> int:
        if line + 1 < len(self._starts):
            return self._starts[line + 1] - 1

        return len(self._source)

    def _get_offset(self, line: int, character: int) -> int:
        if not 0 <= line < len(self._starts):
            raise ValueError(
                f"Line {line} is outside the document, which has "
                f"{len(self._starts)} lines"
            )

        start = self._starts[line]
        content = self._source[start : self._get_line_end(line)]
        return start + _get_byte_column(content, character)

    def _advance(self, start: int, units: int) -> int:
        """Byte offset ``units`` UTF-16 code units after the offset ``start``.

        A line break counts as one unit.
        """
        source = self._source
        end = start + units
        chunk = source[start:end]
        if len(chunk) == units and chunk.isascii():
            return end

        # Every code unit takes at most three bytes.
        end = min(start + 3 * units, len(source))
        while end < len(source) and source[end] & 0xC0 == 0x80:
            end += 1

        offset = start
        for character in source[start:end].decode("utf-8", _ERRORS):
            if units <= 0:
                break
            code = ord(character)
            units -= 2 if code > 0xFFFF else 1
            offset += (
                1 if code < 0x80 else
                2 if code < 0x800 else
                3 if code < 0x10000 else
                4
            )

        if units != 0:
            raise ValueError(
                f"The edit removes {units} code units more than the text "
                f"has after its start"
            )

        return offset

    def splice(
        self, line: int, character: int, removed: int, text: str
    ) -> tuple[int, int]:
        """Replace ``removed`` UTF-16 code units after a position.

        A line break counts as one unit, as in ``QTextDocument`` positions.
        Returns the line and the character where the removed text ended.
        """
        start = self._get_offset(line, character)
        old_end = self._advance(start, removed)
        end_line = bisect.bisect_right(self._starts, old_end) - 1
        end_character = _count_utf16_units(
            self._source[self._starts[end_line] : old_end]
        )
        self._replace_bytes(
            start,
            old_end,
            line,
            end_line,
            normalize_newlines(text).encode("utf-8", _ERRORS),
        )
        return end_line, end_character

    def _replace_bytes(
        self,
        start: int,
        old_end: int,
        start_line: int,
        end_line: int,
        inserted: bytes,
    ) -> None:
        new_end = start + len(inserted)
        starts = self._starts
        start_point = (start_line, start - starts[start_line])
        old_end_point = (end_line, old_end - starts[end_line])

        inserted_starts = []
        position = inserted.find(b"\n")
        while position != -1:
            inserted_starts.append(start + position + 1)
            position = inserted.find(b"\n", position + 1)

        shift = new_end - old_end
        # A new list, so snapshots keep the one they were given.
        self._starts = (
            starts[: start_line + 1]
            + inserted_starts
            + [offset + shift for offset in starts[end_line + 1 :]]
        )
        self._source = (
            self._source[:start] + inserted + self._source[old_end:]
        )

        # A capture that touches the replaced bytes is searched for again.
        # A new dictionary, so snapshots keep the one they were given.
        marks = {}
        for position, (end, whole_text, kind) in self._marks.items():
            if end < start:
                marks[position] = (end, whole_text, kind)
            elif position > old_end:
                marks[position + shift] = (end + shift, whole_text, kind)
        self._marks = marks

        # A new list, so snapshots keep the one they were given.
        self._extensions = [
            (
                first if first < start
                else first + shift if first >= old_end
                else start,
                last if last < start
                else last + shift if last >= old_end
                else new_end,
                kind,
            )
            for first, last, kind in self._extensions
        ]
        if self._changes:
            # Their lines are the ones of the text before this edit.
            self._changes = None

        if self._replaced is None:
            self._replaced = (start, new_end)
        else:
            low, high = self._replaced
            high = high + shift if high > old_end else new_end
            self._replaced = (min(low, start), max(high, new_end))

        new_end_line = start_line + len(inserted_starts)
        new_end_point = (new_end_line, new_end - self._starts[new_end_line])
        if self._tree is not None:
            self._tree.edit(
                start_byte=start,
                old_end_byte=old_end,
                new_end_byte=new_end,
                start_point=start_point,
                old_end_point=old_end_point,
                new_end_point=new_end_point,
            )
        self._parsed = False

    def _ensure_parsed(self) -> tree_sitter.Tree:
        if self._parsed:
            return self._tree

        grammar = self.grammar
        source = self._source
        starts = self._starts
        old = self._tree
        if old is None:
            tree = self._parser.parse(source)
            marks = find_marks(grammar, tree)
            extensions = compute_extensions(marks, source, starts)
            self._changes = None
        else:
            if (
                self._can_parse_afresh
                and old.root_node.child_count >= FRESH_PARSE_CHILDREN
            ):
                tree = self._parser.parse(source)
            else:
                tree = self._parser.parse(source, old)
            # The captures can only differ where the structure of the tree
            # changed and around the replaced bytes.
            ranges = [
                (changed.start_byte, changed.end_byte)
                for changed in old.changed_ranges(tree)
            ]
            marks = {}
            if tree.root_node.has_error:
                # A node next to such a range can have changed with it.
                near = [
                    (max(start - 1, 0), end + 1)
                    for start, end in ranges + [self._replaced]
                ]
                marks = {
                    position: mark
                    for position, mark in self._marks.items()
                    if not any(
                        position < end and mark[0] > start
                        for start, end in near
                    )
                }
                marks.update(find_marks(grammar, tree, near))

            extensions = compute_extensions(marks, source, starts)
            ranges.extend(
                (start, end)
                for start, end, _ in set(extensions).symmetric_difference(
                    self._extensions
                )
            )
            if self._changes is not None:
                self._changes.extend(
                    (
                        bisect.bisect_right(starts, start) - 1,
                        bisect.bisect_right(starts, end),
                    )
                    for start, end in ranges
                )

        self._tree = tree
        self._parsed = True
        self._replaced = None
        self._marks = marks
        self._extensions = extensions
        return tree

    def take_changes(self) -> list[tuple[int, int]] | None:
        """Lines whose tokens changed without an edit in them.

        An edit can change the tokens of lines that it did not replace, as
        when it opens a string. This parses the text and returns those lines
        for the edits made after the last call, as ``(first, end)`` ranges
        of lines of the current text. The ranges can overlap and can hold
        replaced lines. ``None`` stands for every line.
        """
        self._ensure_parsed()
        changes, self._changes = self._changes, []
        return changes

    def get_tokens(self, start_line: int, end_line: int) -> list[list[Token]]:
        """Tokens of the lines ``start_line`` (included) to ``end_line``.

        The text is parsed first if it changed.
        """
        tree = self._ensure_parsed()
        return compute_tokens(
            self.grammar,
            tree,
            self._source,
            self._starts,
            start_line,
            end_line,
            extensions=self._extensions,
        )

    def get_snapshot(self) -> SyntaxSnapshot:
        """Current parsed state, safe to read from another thread.

        The text is parsed first if it changed.
        """
        tree = self._ensure_parsed()
        return SyntaxSnapshot(
            self.grammar,
            tree.copy(),
            self._source,
            self._starts,
            self._extensions,
            self._marks,
        )
