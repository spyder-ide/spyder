# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Syntax coloring of a ``QTextDocument``.

:class:`SyntaxHighlighter` only works on the Qt thread to write the formats of
the lines that its views show. The text is parsed and its tokens are computed
on the syntax thread (see :mod:`.session`).
"""

from __future__ import annotations

# Standard library imports
import functools
import weakref
from bisect import bisect_right
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from operator import itemgetter

# Third party imports
from qtpy.compat import isalive
from qtpy.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from qtpy.QtGui import (
    QColor,
    QFont,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextLayout,
)
from qtpy.QtWidgets import QPlainTextDocumentLayout

# Local imports
from spyder.utils.qstringhelpers import qstring_length
from spyder.api.highlighting.document import SyntaxSnapshot
from spyder.api.highlighting.patterns import (
    DEFAULT_COMPILED_PATTERNS,
    DEFAULT_PATTERNS,
    LinkPatterns,
)
from spyder.api.highlighting.session import (
    BLANK,
    LINK,
    Edit,
    FlaggedToken,
    SyntaxSession,
    SyntaxSessionError,
    SyntaxTokens,
)
from spyder.api.highlighting.tokens import SCHEME_KEYS, TokenKind
from spyder.utils.theme_manager import THEME_MANAGER


_COMMENT = int(TokenKind.COMMENT)
_STRING = int(TokenKind.STRING)

_EDITOR_COLORS = (
    "background",
    "currentline",
    "currentcell",
    "occurrence",
    "ctrlclick",
    "sideareas",
    "matched_p",
    "unmatched_p",
)
"""Color scheme keys that are colors of the editor, not text styles."""


# Announced changes kept for the lookups to parse. A lookup waits for the
# syntax thread when there are more.
MAX_UNPARSED = 512

# Lines with new formats that are repainted one by one. More of them are
# repainted with every line after them.
MAX_LINE_REPAINTS = 4

_HIGH = (0xD800, 0xDBFF)
_LOW = (0xDC00, 0xDFFF)


def _is_surrogate(character: str, bounds: tuple[int, int]) -> bool:
    return bool(character) and bounds[0] <= ord(character) <= bounds[1]


def _is_word(character: str) -> bool:
    return character.isalnum() or character == "_"


def merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Sorted ranges of the same lines that do not touch each other."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))

    return merged


def subtract_ranges(
    ranges: list[tuple[int, int]], removed: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Parts of ``ranges`` outside of ``removed``, which must be merged."""
    rest = []
    for start, end in ranges:
        for removed_start, removed_end in removed:
            if removed_end <= start or removed_start >= end:
                continue
            if removed_start > start:
                rest.append((start, removed_start))
            start = removed_end

        if start < end:
            rest.append((start, end))

    return rest


def shift_tokens(
    tokens: list[FlaggedToken],
    character: int,
    removed: int,
    added: int,
    joins: bool = False,
) -> list[FlaggedToken]:
    """Tokens of a line after an edit inside it, before it is parsed again.

    ``removed`` code units at ``character`` were replaced by ``added`` ones.
    Text typed inside a token, or at the end of a comment, joins it. With
    ``joins``, text typed at the end of any token does.
    """
    delta = added - removed
    old_end = character + removed
    shifted = []
    for start, length, kind, flags in tokens:
        end = start + length
        if start >= old_end:
            shifted.append((start + delta, length, kind, flags))
        elif end < character:
            shifted.append((start, length, kind, flags))
        elif end == character:
            if kind == _COMMENT or joins:
                length += added
            shifted.append((start, length, kind, flags))
        elif start <= character and end >= old_end:
            if length + delta > 0:
                shifted.append((start, length + delta, kind, flags))
        else:
            if start < character:
                shifted.append((start, character - start, kind, flags))
            if end > old_end:
                shifted.append(
                    (character + added, end - old_end, kind, flags)
                )

    return shifted


def split_tokens(
    tokens: list[FlaggedToken],
    character: int,
    removed: int,
    head: int,
    tail: int,
) -> tuple[list[FlaggedToken], list[FlaggedToken]]:
    """Tokens of a line after text with line breaks is put in it.

    ``removed`` code units at ``character`` were replaced by text that has
    ``head`` code units before its first line break and ``tail`` after its
    last one. Returns the tokens of the line that ends at the first line
    break and those of the line that starts after the last one, before they
    are parsed again. A token around the replaced text covers the new text
    on both lines.
    """
    old_end = character + removed
    first = []
    last = []
    for start, length, kind, flags in tokens:
        end = start + length
        if end <= character:
            first.append((start, length, kind, flags))
        elif start >= old_end:
            last.append((start - old_end + tail, length, kind, flags))
        elif start < character and end > old_end:
            first.append((start, character - start + head, kind, flags))
            last.append((0, tail + end - old_end, kind, flags))
        else:
            if start < character:
                first.append((start, character - start, kind, flags))
            if end > old_end:
                last.append((tail, end - old_end, kind, flags))

    return first, last


def set_layout_formats(layout: QTextLayout, ranges: list) -> None:
    """Replace the formats of ``layout`` with ``ranges``.

    The positions of ``ranges`` are in the text of the block. While an input
    method composes text in the block, the formats Qt gave the composed text
    are kept and ``ranges`` are moved in place to positions in the text shown.
    A range that starts at or after the composed text moves after it, and a
    range that reaches it from before covers it.
    """
    # The same as QSyntaxHighlighterPrivate::applyFormatChanges.
    composed = layout.preeditAreaText()
    if composed:
        start = layout.preeditAreaPosition()
        length = qstring_length(composed)
        kept = [
            format_range
            for format_range in layout.formats()
            if format_range.start >= start
            and format_range.start + format_range.length <= start + length
        ]
        for format_range in ranges:
            if format_range.start >= start:
                format_range.start += length
            elif format_range.start + format_range.length >= start:
                format_range.length += length

        ranges = kept + ranges

    layout.setFormats(ranges)


def make_text_formats(
    color_scheme: dict, alpha: float = 1.0
) -> dict[str, QTextCharFormat]:
    """Format of every text style of a color scheme, by scheme key.

    ``alpha`` is the opacity of the text.
    """
    formats = {}
    for name, value in color_scheme.items():
        if name in _EDITOR_COLORS:
            continue

        color, bold, italic = value
        color = QColor(color)
        color.setAlphaF(alpha)
        text_format = QTextCharFormat()
        text_format.setForeground(color)
        if bold:
            text_format.setFontWeight(QFont.Bold)
        if italic:
            text_format.setFontItalic(True)
        formats[name] = text_format

    return formats


class SyntaxHighlighter(QObject):
    """Colors the lines of a document that its views show.

    Parameters
    ----------
    parent: QTextDocument
        Document to color.
    font: QFont | None
        Font of the views. It is only kept for them to read.
    color_scheme: str | dict
        Name of a color scheme, or the scheme itself.
    language_id: str | None
        LSP ``languageId`` of the text. See
        :class:`~spyder.api.highlighting.session.SyntaxSession`.
    """

    BLANK_ALPHA_FACTOR = 0.31
    INLINE_ALPHA = 0.75
    FADED_ALPHA_FACTOR = 0.5

    WAIT_TIMEOUT = 5
    """Seconds a synchronous lookup waits for the syntax thread."""

    sig_font_changed = Signal()

    sig_tokens_applied = Signal()
    """The formats of the visible lines match the current text."""

    sig_grammar_changed = Signal()
    """A grammar unpacked later now parses the text."""

    _sig_answer = Signal(object, object)
    _sig_parsed = Signal(object, object, object)
    _sig_grammar = Signal(object)

    def __init__(
        self,
        parent: QTextDocument,
        font: QFont | None = None,
        color_scheme: str | dict = "Spyder",
        language_id: str | None = None,
    ):
        super().__init__(parent)
        self.font = font
        self.color_scheme = self._resolve_scheme(color_scheme)

        self.background_color = None
        self.currentline_color = None
        self.currentcell_color = None
        self.occurrence_color = None
        self.ctrlclick_color = None
        self.sideareas_color = None
        self.matched_p_color = None
        self.unmatched_p_color = None

        self.formats: dict[str, QTextCharFormat] = {}
        self.inline_formats: dict[str, QTextCharFormat] = {}
        self._format_cache: dict[tuple[int, int, bool], QTextCharFormat] = {}
        self._normal_styled = False
        self.setup_formats(font)

        self.patterns = DEFAULT_COMPILED_PATTERNS
        self._language_id = language_id
        self._blanks = False
        self._views: list[weakref.ref] = []

        # Line -> (inline completion start, tokens, faded spans) of the
        # formats written to its block.
        self._written_tokens: dict[
            int,
            tuple[int | None, list[FlaggedToken], list[tuple[int, int]]],
        ] = {}
        # Cursors that select the faded text. Qt moves them with the edits.
        self._faded_cursors: list[QTextCursor] = []
        # Document revision and the ranges that the cursors select in it.
        self._faded_ranges: tuple[int, list[tuple[int, int]]] | None = None
        self._block_count = parent.blockCount()
        self._length = parent.characterCount() - 1

        self._version = 0
        self._epoch = 0
        self._snapshot: SyntaxSnapshot | None = None
        # Changes that Qt announced after the text of the snapshot. None
        # when the snapshot is not known to be an earlier state of the text.
        self._unparsed_edits: list[Edit] | None = None
        # Block and formats to write when the change of the block is done.
        self._late_write: tuple | None = None
        # Changes that the session has not been sent.
        self._unsent_edits: list[Edit] = []
        # Version of the tokens that were last asked for and all the lines
        # they were asked for.
        self._requested: tuple[int, list[tuple[int, int]]] | None = None

        # Qt announces the changes of an edit block when the block ends.
        # The revision changes when it begins.
        self._revision = parent.revision()
        self._open_block_snapshot: SyntaxSnapshot | None = None
        self._deferred = False
        self._waiting_calls: list[Callable[[], None]] = []
        """Calls to make when the syntax thread has parsed the text."""

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._request_tokens)

        self._sig_answer.connect(self._on_answer, Qt.QueuedConnection)
        self._sig_parsed.connect(self._on_parsed, Qt.QueuedConnection)
        self._sig_grammar.connect(self._on_grammar, Qt.QueuedConnection)
        parent.contentsChange.connect(self._on_contents_change)
        parent.contentsChanged.connect(self._on_contents_changed)
        self._session = self._start_session(self._read_text())

    # ---- Color scheme ----------------------------------------------------
    @staticmethod
    def _resolve_scheme(color_scheme: str | dict) -> dict:
        if isinstance(color_scheme, str):
            return THEME_MANAGER.get_color_scheme(color_scheme)

        return color_scheme

    def get_background_color(self):
        return QColor(self.background_color)

    def get_foreground_color(self):
        """Return foreground ('normal' text) color"""
        return self.formats["normal"].foreground().color()

    def get_currentline_color(self):
        return QColor(self.currentline_color)

    def get_currentcell_color(self):
        return QColor(self.currentcell_color)

    def get_occurrence_color(self):
        return QColor(self.occurrence_color)

    def get_ctrlclick_color(self):
        return QColor(self.ctrlclick_color)

    def get_sideareas_color(self):
        return QColor(self.sideareas_color)

    def get_matched_p_color(self):
        return QColor(self.matched_p_color)

    def get_unmatched_p_color(self):
        return QColor(self.unmatched_p_color)

    def get_comment_color(self):
        """ Return color for the comments """
        return self.formats['comment'].foreground().color()

    def get_color_name(self, fmt):
        """Return color name assigned to a given format"""
        return self.formats[fmt].foreground().color().name()

    def setup_formats(self, font=None):
        """Build the text formats of the color scheme."""
        if font is not None:
            self.font = font

        if self.font is not None:
            self.sig_font_changed.emit()

        colors = self.color_scheme
        for key in _EDITOR_COLORS:
            setattr(self, f"{key}_color", colors[key])

        self.formats = make_text_formats(colors)
        self.inline_formats = make_text_formats(colors, self.INLINE_ALPHA)
        self._format_cache.clear()

        _, bold, italic = colors["normal"]
        self._normal_styled = bool(bold or italic)

    def set_color_scheme(self, color_scheme):
        """Use another color scheme and color the text with it."""
        self.color_scheme = self._resolve_scheme(color_scheme)
        self.setup_formats()
        self._clear_formats()
        self.rehighlight()

    @property
    def _document(self) -> QTextDocument:
        # A wrapper of the document is not kept. PySide makes it a child of
        # the last view that was set to show the document and invalidates
        # it when that view is deleted.
        return self.parent()

    def _get_format(
        self, kind: int, flags: int, inline: bool
    ) -> QTextCharFormat:
        key = (kind, flags, inline)
        text_format = self._format_cache.get(key)
        if text_format is None:
            formats = self.inline_formats if inline else self.formats
            text_format = QTextCharFormat(formats[SCHEME_KEYS[kind]])
            if flags & BLANK:
                color = text_format.foreground().color()
                color.setAlphaF(self.BLANK_ALPHA_FACTOR * color.alphaF())
                text_format.setForeground(color)
            if flags & LINK:
                text_format.setUnderlineStyle(QTextCharFormat.SingleUnderline)
            self._format_cache[key] = text_format

        return text_format

    # ---- Options ---------------------------------------------------------
    @property
    def language_id(self) -> str | None:
        return self._language_id

    def set_language(self, language_id: str | None) -> None:
        """Parse the text as another language."""
        if language_id == self._language_id:
            return

        self._language_id = language_id
        self._clear_formats()
        self._restart_session()

    def set_blanks_dimmed(self, enabled: bool) -> None:
        """Make spaces and tabs less apparent, for when they are shown."""
        if enabled != self._blanks:
            self._blanks = enabled
            self._session.set_extras(enabled, self.patterns)
            self.rehighlight()

    def update_patterns(self, patterns):
        """Update patterns to underline."""
        all_patterns = DEFAULT_PATTERNS.copy()
        for key, value in patterns.items():
            # Default patterns are not overwritten.
            all_patterns.setdefault(key, value)

        self.patterns = LinkPatterns(all_patterns)
        self._session.set_extras(self._blanks, self.patterns)
        self.rehighlight()

    # ---- Views -----------------------------------------------------------
    def add_view(self, view) -> None:
        """Color the lines that the ``QPlainTextEdit`` ``view`` shows."""
        self._views.append(weakref.ref(view))
        scroll_bar = view.verticalScrollBar()
        scroll_bar.valueChanged.connect(self._schedule_request)
        # Folding changes the number of rows and not the value.
        view.document().documentLayout().documentSizeChanged.connect(
            self._schedule_request
        )
        # Qt 5 emits no valueChanged when the view scrolls by itself, for
        # example to show the cursor.
        view.updateRequest.connect(self._schedule_request_on_scroll)
        view.viewport().installEventFilter(self)
        self._schedule_request()

    def _schedule_request_on_scroll(self, rect, dy: int) -> None:
        """Schedule a request when the update of a view scrolls it."""
        if dy:
            self._schedule_request()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            self._schedule_request()

        return False

    def _get_visible_ranges(self) -> list[tuple[int, int]]:
        """Line ranges shown by the views, with a margin around each.

        The margin above and below a view has as many rows as the view
        shows. Hidden lines take no rows, so a folded region is in no range
        and does not widen the margin.
        """
        ranges = []
        alive = []
        for reference in self._views:
            view = reference()
            if view is None or not isalive(view):
                continue

            alive.append(reference)
            if not view.isVisible():
                continue

            # The line numbers of a QPlainTextDocumentLayout count rows.
            document = view.document()
            first = view.firstVisibleBlock().firstLineNumber()
            bottom = QPoint(0, view.viewport().height())
            last_block = view.cursorForPosition(bottom).block()
            last = last_block.firstLineNumber() + last_block.lineCount() - 1
            rows = last - first + 1
            start = end = None
            for row in range(
                max(first - rows, 0),
                min(last + rows, document.lineCount() - 1) + 1,
            ):
                line = document.findBlockByLineNumber(row).blockNumber()
                if end is not None and line > end:
                    ranges.append((start, end))
                    start = None
                if start is None:
                    start = line
                end = line + 1

            if start is not None:
                ranges.append((start, end))

        self._views = alive
        return merge_ranges(ranges)

    # ---- Text ------------------------------------------------------------
    def _read(self, start: int, end: int) -> str:
        """Text between two positions of the document."""
        document = self._document
        cursor = QTextCursor(document)
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        text = cursor.selectedText()
        length = end - start
        if len(text) != length and qstring_length(text) != length:
            # PySide leaves lone surrogates out of the strings it returns.
            # They must be kept for positions to match the document.
            units = "".join(
                document.characterAt(position)
                for position in range(start, end)
            )
            # Joins the two halves of the complete pairs.
            text = units.encode("utf-16-le", "surrogatepass").decode(
                "utf-16-le", "surrogatepass"
            )

        return text.replace("\u2029", "\n")

    def _read_text(self) -> str:
        document = self._document
        length = document.characterCount() - 1
        text = document.toRawText()
        if len(text) != length and qstring_length(text) != length:
            return self._read(0, length)

        return text.replace("\u2029", "\n")

    def _start_session(self, text: str, version: int = 0) -> SyntaxSession:
        """Start a session that parses ``text``.

        The parsed state, the waiting calls and the edits and requests of
        the previous session are dropped.
        """
        self._epoch += 1
        self._snapshot = None
        self._unparsed_edits = None
        self._waiting_calls = []
        self._unsent_edits = []
        self._requested = None
        session = SyntaxSession(
            self._language_id,
            text,
            version,
            grammar_changed=self._emit_grammar,
        )
        session.set_extras(self._blanks, self.patterns)
        return session

    def _emit_grammar(self, session: SyntaxSession) -> None:
        try:
            self._sig_grammar.emit(session)
        except RuntimeError:
            # The highlighter was deleted while the grammar was unpacked.
            pass

    def _on_grammar(self, session: SyntaxSession) -> None:
        if session is not self._session:
            return

        # The parsed state of the text comes from the new grammar.
        self._snapshot = None
        self._unparsed_edits = None
        self._open_block_snapshot = None
        self.rehighlight()
        self.sig_grammar_changed.emit()

    def _restart_session(self) -> None:
        """Parse the current text from scratch."""
        self._session.close()
        self._version = 0
        self._session = self._start_session(self._read_text())
        self._schedule_request()

    def _in_edit_block(self) -> bool:
        """Whether the document can hold changes Qt has not announced."""
        return self._document.revision() != self._revision

    def _on_contents_changed(self) -> None:
        self._revision = self._document.revision()
        self._open_block_snapshot = None
        late_write, self._late_write = self._late_write, None
        if late_write is not None:
            block, inline, tokens = late_write
            heights = self._measure_heights([block])
            self._write_formats(
                block, inline, tokens, self._get_faded_spans(block)
            )
            self._repaint([block], heights)

        if self._deferred:
            self._deferred = False
            self._schedule_request()

    def _on_contents_change(self, position: int, removed: int, added: int):
        document = self._document
        self._waiting_calls = []
        self._revision = document.revision()
        length = document.characterCount() - 1
        block_count = document.blockCount()
        previous_count, self._block_count = self._block_count, block_count
        previous_length, self._length = self._length, length

        # Qt can count one character too many when a change reaches the end
        # of the document. The changed range is then unknown.
        resync = (
            position + added > length
            or position + removed > previous_length
            # The syntax thread cannot edit half of a surrogate pair.
            or _is_surrogate(document.characterAt(position + added), _LOW)
            or _is_surrogate(document.characterAt(position - 1), _HIGH)
        )
        if resync:
            added = length - position

        block = document.findBlock(position)
        line = block.blockNumber()
        character = position - block.position()
        end_line = document.findBlock(position + added).blockNumber()

        moved = block_count - previous_count
        if resync:
            for key in [key for key in self._written_tokens if key >= line]:
                del self._written_tokens[key]
        elif moved or end_line != line:
            # The blocks after the change keep their formats.
            old_end_line = end_line - moved
            entry = (
                self._written_tokens.get(line)
                if old_end_line == line
                else None
            )
            self._written_tokens = {
                (key if key < line else key + moved): written
                for key, written in self._written_tokens.items()
                if key < line or key > old_end_line
            }
            if entry is not None:
                # Line breaks were put in one line. The first and the last
                # line of the change are written before they are painted.
                end_block = document.findBlock(position + added)
                first, last = split_tokens(
                    entry[1],
                    character,
                    removed,
                    block.length() - 1 - character,
                    position + added - end_block.position(),
                )
                for changed, tokens in ((block, first), (end_block, last)):
                    inline = getattr(
                        changed.userData(), "inline_completion_start", None
                    )
                    self._write_formats(
                        changed,
                        inline,
                        tokens,
                        self._get_faded_spans(changed),
                    )
                    document.markContentsDirty(
                        changed.position(), changed.length()
                    )
        elif line in self._written_tokens:
            inline, tokens, faded = self._written_tokens[line]
            # A word character typed after another one continues its word.
            joins = (
                added == 1
                and removed == 0
                and _is_word(document.characterAt(position))
                and _is_word(document.characterAt(position - 1))
            )
            shifted = shift_tokens(tokens, character, removed, added, joins)
            if shifted != tokens or faded:
                # Written when Qt has told the layout about the change. A
                # write before that makes the layout paint every line.
                self._late_write = (block, inline, shifted)

        edit = None
        if not resync:
            edit = (
                line,
                character,
                removed,
                self._read(position, position + added),
            )

        unparsed_edits = self._unparsed_edits
        if (
            edit is None
            or unparsed_edits is None
            or len(unparsed_edits) >= MAX_UNPARSED
        ):
            self._unparsed_edits = None
        else:
            unparsed_edits.append(edit)

        self._version += 1
        if edit is None or len(self._unsent_edits) >= MAX_UNPARSED:
            self._unsent_edits = []
            self._session.set_text(self._read_text(), self._version)
        else:
            # Sent from the event loop, after the view is painted. The work
            # of the syntax thread would hold up the paint.
            self._unsent_edits.append(edit)

        self._schedule_request()

    def _sync(self) -> None:
        """Send the session the changes it does not have."""
        if self._unsent_edits:
            self._session.edit(self._unsent_edits, self._version)
            self._unsent_edits = []

    # ---- Semantic tokens -------------------------------------------------
    def get_text_state(self) -> tuple[int, int]:
        """Identifies the current text.

        The edits the session does not have are sent to it first. Read it
        when a language server is asked for semantic tokens and has the same
        text, and give it to :meth:`set_semantic_tokens` with the answer.
        """
        # The session moves tokens through the edits it received after a
        # version, so it must have received the edits up to this one.
        self._sync()
        return self._epoch, self._version

    def set_semantic_tokens(
        self, text_state: tuple[int, int], data: Sequence[int] | None
    ) -> None:
        """Color the text with the semantic tokens of a language server.

        The tokens are painted over the syntax tokens. They move with the
        text when it is edited, until they are set again.

        Parameters
        ----------
        text_state: tuple[int, int]
            What :meth:`get_text_state` returned for the text of the tokens.
            Tokens for a text that can no longer be followed are ignored.
        data: Sequence[int] | None
            ``data`` of an LSP ``SemanticTokens`` result that uses the
            legend of :mod:`spyder.api.highlighting.semantic`. ``None`` removes
            the semantic tokens.
        """
        epoch, version = text_state
        if epoch != self._epoch:
            return

        self._sync()
        self._session.set_semantic_tokens(version, data)
        self._requested = None
        self._schedule_request()

    # ---- Faded text ------------------------------------------------------
    def set_faded_ranges(self, ranges: Sequence[tuple[int, int]]) -> None:
        """Show the text of ``ranges`` with a lower opacity.

        They replace the previous ranges and move with the text when it is
        edited.

        Parameters
        ----------
        ranges: Sequence[tuple[int, int]]
            Start and end positions in the document.
        """
        ranges = merge_ranges([
            (start, end) for start, end in ranges if start < end
        ])
        if ranges == self._get_faded_ranges():
            return

        self._faded_cursors = []
        for start, end in ranges:
            cursor = QTextCursor(self._document)
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.KeepAnchor)
            self._faded_cursors.append(cursor)

        self._faded_ranges = None
        self._requested = None
        self._schedule_request()

    def _get_faded_ranges(self) -> list[tuple[int, int]]:
        """Sorted ranges of the document that are faded."""
        revision = self._document.revision()
        if self._faded_ranges is None or self._faded_ranges[0] != revision:
            ranges = merge_ranges([
                (cursor.selectionStart(), cursor.selectionEnd())
                for cursor in self._faded_cursors
                if cursor.hasSelection()
            ])
            self._faded_ranges = (revision, ranges)

        return self._faded_ranges[1]

    def _get_faded_spans(self, block) -> list[tuple[int, int]]:
        """Start and end of the faded parts of the text of ``block``."""
        if not self._faded_cursors:
            return []

        ranges = self._get_faded_ranges()
        block_start = block.position()
        length = block.length() - 1
        spans = []
        first = bisect_right(ranges, block_start, key=itemgetter(1))
        for start, end in ranges[first:]:
            if start >= block_start + length:
                break
            spans.append(
                (max(start - block_start, 0), min(end - block_start, length))
            )

        return spans

    # ---- Tokens ----------------------------------------------------------
    def rehighlight(self):
        """Write the formats of the visible lines again."""
        self._written_tokens.clear()
        self._requested = None
        self._schedule_request()

    def _clear_formats(self) -> None:
        document = self._document
        block = document.firstBlock()
        while block.isValid():
            block.layout().clearFormats()
            block = block.next()

        self._written_tokens.clear()
        document.markContentsDirty(0, document.characterCount())

    def _schedule_request(self, *args) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def _request_tokens(self) -> None:
        """Ask the session for the tokens of the visible lines.

        Lines that were asked for since the last change of the text are left
        out. The edits the session does not have are sent first. The calls that
        wait for a parsed state get it with an answer of their own. Inside
        an edit block, the request waits for the block to end.
        """
        if self._in_edit_block():
            self._deferred = True
            return

        ranges = self._get_visible_ranges()
        waiting_calls, self._waiting_calls = self._waiting_calls, []
        if not ranges and not waiting_calls:
            return

        self._sync()
        session = self._session
        requested = []
        if self._requested is not None and self._requested[0] == self._version:
            requested = self._requested[1]
        ranges = subtract_ranges(ranges, requested)
        if ranges:
            self._requested = (
                self._version, merge_ranges(requested + ranges)
            )
            for start_line, end_line in ranges:
                future = session.request_tokens(start_line, end_line)
                future.add_done_callback(
                    functools.partial(self._emit_answer, session)
                )

        if waiting_calls:
            future = session.request_tokens(0, 0)
            future.add_done_callback(
                functools.partial(self._emit_parsed, session, waiting_calls)
            )

    def _emit_answer(self, session: SyntaxSession, future: Future) -> None:
        try:
            self._sig_answer.emit(session, future)
        except RuntimeError:
            # The highlighter was deleted while the request was pending.
            pass

    def _on_answer(self, session: SyntaxSession, future: Future) -> None:
        if session is not self._session:
            return

        answer: SyntaxTokens = future.result()
        if answer.version != self._version:
            return

        if self._in_edit_block():
            self._deferred = True
            self._requested = None
            return

        self._check_line_count(answer)
        self._snapshot = answer.snapshot
        self._unparsed_edits = []
        self._apply_tokens(answer)
        self.sig_tokens_applied.emit()

    def _check_line_count(self, answer: SyntaxTokens) -> None:
        block_count = self._document.blockCount()
        if answer.line_count != block_count:
            raise SyntaxSessionError(
                f"The syntax thread has {answer.line_count} lines for the "
                f"version {answer.version} of a text that has {block_count}"
            )

    def _apply_tokens(self, answer: SyntaxTokens) -> None:
        document = self._document
        written_tokens = self._written_tokens
        block = document.findBlockByNumber(answer.start_line)
        changed = []
        for line, tokens in enumerate(answer.lines, answer.start_line):
            data = block.userData()
            inline = getattr(data, "inline_completion_start", None)
            entry = (inline, tokens, self._get_faded_spans(block))
            if written_tokens.get(line) != entry:
                changed.append((block, entry))

            block = block.next()

        if changed:
            blocks = [block for block, _ in changed]
            heights = self._measure_heights(blocks)
            for block, entry in changed:
                self._write_formats(block, *entry)

            self._repaint(blocks, heights)

    def _measure_heights(self, blocks: list) -> list[float] | None:
        """Heights of the blocks that can be repainted one by one."""
        layout = self._document.documentLayout()
        if len(blocks) > MAX_LINE_REPAINTS or not isinstance(
            layout, QPlainTextDocumentLayout
        ):
            return None

        return [layout.blockBoundingRect(block).height() for block in blocks]

    def _repaint(self, blocks: list, heights: list[float] | None) -> None:
        """Paint ``blocks`` with the formats written to them.

        ``heights`` are the ones :meth:`_measure_heights` gave before the
        write.
        """
        document = self._document
        start = blocks[0].position()
        length = blocks[-1].position() + blocks[-1].length() - start
        if heights is None:
            document.markContentsDirty(start, length)
            return

        # The layout answers new formats with a paint of every line. Its
        # signals are blocked while it takes them in, and only the lines
        # that have them are painted.
        layout = document.documentLayout()
        blocked = layout.blockSignals(True)
        document.markContentsDirty(start, length)
        layout.blockSignals(blocked)
        if heights != [
            layout.blockBoundingRect(block).height() for block in blocks
        ]:
            # The lines after a taller or shorter one move.
            document.markContentsDirty(start, length)
            return

        for block in blocks:
            layout.updateBlock.emit(block)

    def _write_formats(
        self,
        block,
        inline: int | None,
        tokens: list[FlaggedToken],
        faded: list[tuple[int, int]],
    ):
        """Set the formats of ``block`` and keep what they were made from.

        The caller marks the block dirty.
        """
        ranges = []

        def add(start, length, text_format):
            format_range = QTextLayout.FormatRange()
            format_range.start = start
            format_range.length = length
            format_range.format = text_format
            ranges.append(format_range)

        length = block.length() - 1
        if self._normal_styled or faded:
            add(0, length, self.formats["normal"])
        if inline is not None and inline < length:
            add(inline, length - inline, self.inline_formats["normal"])

        for start, span, kind, flags in tokens:
            if inline is None or start + span <= inline:
                add(start, span, self._get_format(kind, flags, False))
            elif start >= inline:
                add(start, span, self._get_format(kind, flags, True))
            else:
                head = inline - start
                add(start, head, self._get_format(kind, flags, False))
                add(inline, span - head, self._get_format(kind, flags, True))

        if faded:
            # Qt gives the text the last of the colors that cover it.
            for format_range in list(ranges):
                start = format_range.start
                end = start + format_range.length
                text_format = QTextCharFormat(format_range.format)
                color = text_format.foreground().color()
                color.setAlphaF(self.FADED_ALPHA_FACTOR * color.alphaF())
                text_format.setForeground(color)
                for faded_start, faded_end in faded:
                    clip_start = max(start, faded_start)
                    clip_end = min(end, faded_end)
                    if clip_start < clip_end:
                        add(clip_start, clip_end - clip_start, text_format)

        set_layout_formats(block.layout(), ranges)
        self._written_tokens[block.blockNumber()] = (inline, tokens, faded)

    # ---- Synchronous lookups ---------------------------------------------
    def _wait_for_tokens(
        self, start_line: int, end_line: int
    ) -> SyntaxTokens:
        """Tokens of a line range, waited for on this thread.

        The edits the session does not have are sent first. The parsed
        state of the answer becomes the one of the highlighter.
        """
        self._sync()
        session = self._session
        answer = session.request_tokens(start_line, end_line).result(
            self.WAIT_TIMEOUT
        )
        if not self._in_edit_block():
            self._check_line_count(answer)
        self._snapshot = answer.snapshot
        self._unparsed_edits = []
        return answer

    def get_snapshot_before_edit_block(self) -> SyntaxSnapshot | None:
        """Parsed state without the changes of an open edit block.

        ``None`` without a grammar. The changes made after the last tokens of
        the syntax thread are parsed here. This only waits for the syntax
        thread when it has sent no tokens of an earlier state of the text.
        """
        if self._unparsed_edits is None:
            self._wait_for_tokens(0, 0)
        elif self._unparsed_edits:
            if self._snapshot is not None:
                self._snapshot = self._snapshot.copy_with_edits(
                    self._unparsed_edits
                )
            self._unparsed_edits = []

        return self._snapshot

    def get_snapshot(self) -> SyntaxSnapshot | None:
        """Parsed state of the current text. ``None`` without a grammar.

        See :meth:`get_snapshot_before_edit_block` for the changes that this
        parses. The whole text is read inside an edit block.
        """
        snapshot = self.get_snapshot_before_edit_block()
        if snapshot is None or not self._in_edit_block():
            return snapshot

        # The syntax thread gets the changes of the edit block when it ends.
        snapshot = (self._open_block_snapshot or snapshot).copy_with_text(
            self._read_text()
        )
        self._open_block_snapshot = snapshot
        return snapshot

    def _has_parsed_state(self) -> bool:
        return self._unparsed_edits == []

    def call_when_parsed(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` when lookups of the current text do not wait.

        It is called before this returns when the parsed state of the text
        is already here. It is never called when the text changes before
        the syntax thread has parsed it.
        """
        if self._has_parsed_state():
            callback()
            return

        # The syntax thread is asked from the event loop, after the view is
        # painted. Its work would hold up the paint.
        self._waiting_calls.append(callback)
        self._schedule_request()

    def _emit_parsed(
        self, session: SyntaxSession, callbacks: list, future: Future
    ) -> None:
        try:
            self._sig_parsed.emit(session, callbacks, future)
        except RuntimeError:
            # The highlighter was deleted while the request was pending.
            pass

    def _on_parsed(
        self, session: SyntaxSession, callbacks: list, future: Future
    ) -> None:
        if session is not self._session:
            return

        answer: SyntaxTokens = future.result()
        if answer.version != self._version or self._in_edit_block():
            return

        self._check_line_count(answer)
        self._snapshot = answer.snapshot
        self._unparsed_edits = []
        for callback in callbacks:
            if not self._has_parsed_state():
                return

            callback()

    def get_context_at(self, line: int, character: int) -> int:
        """Whether a position is in a string, a comment or neither.

        Returns ``TokenKind.STRING``, ``TokenKind.COMMENT`` or
        ``TokenKind.NORMAL``.
        """
        snapshot = self.get_snapshot()
        if snapshot is None:
            return int(TokenKind.NORMAL)

        return snapshot.get_context_at(line, character)

    def highlight_now(self, start_line: int, end_line: int) -> None:
        """Write the formats of a line range before returning.

        Raises
        ------
        SyntaxSessionError
            If an edit block of the document is open.
        """
        if self._in_edit_block():
            raise SyntaxSessionError(
                "Lines cannot be colored while an edit block is open"
            )

        self._apply_tokens(self._wait_for_tokens(start_line, end_line))

    def close(self) -> None:
        """Stop coloring the document."""
        self._timer.stop()
        self._document.contentsChange.disconnect(self._on_contents_change)
        self._document.contentsChanged.disconnect(self._on_contents_changed)
        self._sig_answer.disconnect(self._on_answer)
        self._sig_parsed.disconnect(self._on_parsed)
        self._sig_grammar.disconnect(self._on_grammar)
        self._session.close()
