# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Syntax coloring of the code typed at the prompts of a console."""

from __future__ import annotations

# Standard library imports
import functools
import re
from concurrent.futures import Future
from dataclasses import dataclass

# Third party imports
from qtpy.QtCore import QObject, Qt, QTimer, Signal
from qtpy.QtGui import QTextBlock, QTextCursor, QTextLayout

# Local imports
from spyder.api.highlighting.highlighter import (
    make_text_formats,
    set_layout_formats,
)
from spyder.api.highlighting.session import IPYTHON, SyntaxSession, SyntaxTokens
from spyder.api.highlighting.tokens import SCHEME_KEYS
from spyder.utils.theme_manager import THEME_MANAGER


@dataclass
class _Cell:
    """Code that follows a prompt, with its continuation lines."""

    cursor: QTextCursor
    """Stays at the start of the first line when the document changes."""

    offsets: list[int]
    """Length of the prompt of every line."""

    lines: list[str]
    """Code of every line."""

    session: SyntaxSession | None = None
    """Session that was asked for the tokens of this code."""

    version: int = -1
    """Version the session knows this code as."""


class ConsoleHighlighter(QObject):
    """Colors the code that follows the prompts of a console.

    The code is parsed on the syntax thread. This object only reads the
    lines of a cell and writes their formats, on the Qt thread.

    Parameters
    ----------
    frontend: qtconsole.frontend_widget.FrontendWidget
        Console whose document is colored.
    color_scheme: str
        Name of the color scheme.
    """

    sig_tokens_applied = Signal()
    """The formats of a cell were written."""

    _sig_answer = Signal(object, object)

    # qtconsole assigns the Pygments lexer of the kernel language here. It
    # is not used.
    _lexer = None

    def __init__(self, frontend, color_scheme: str):
        super().__init__(frontend)
        self._document = frontend._control.document()

        self.highlighting_on = False
        """Whether the code of the cells that change is colored."""

        prefix = "(%s)?" % re.escape(frontend.other_output_prefix)
        self._classic_prompt_re = re.compile(
            r"^%s([ \t]*>>> |^[ \t]*\.\.\. )" % prefix
        )
        self._first_prompt_re = re.compile(
            r"^%s([ \t]*\(*IPdb \[\d+\]\)*: |[ \t]*In \[\d+\]: )" % prefix
        )
        self._continuation_prompt_re = re.compile(
            r"^%s[ \t]*\ \ \ \.\.\.+: " % prefix
        )

        self._formats = make_text_formats(
            THEME_MANAGER.get_color_scheme(color_scheme)
        )
        self._language_id = IPYTHON
        self._session = SyntaxSession(self._language_id)
        self._version = 0

        # Range of the changes that wait for the timer.
        self._changed: QTextCursor | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._color_changed_cell)

        self._sig_answer.connect(self._on_answer, Qt.QueuedConnection)
        self._document.contentsChange.connect(self._on_contents_change)

    # ---- Prompts ---------------------------------------------------------
    def transform_classic_prompt(self, line: str) -> str:
        """Remove a ``>>>`` or ``...`` prompt from the start of a line."""
        match = self._classic_prompt_re.match(line)
        return line[match.end():] if match else line

    def transform_ipy_prompt(self, line: str) -> str:
        """Remove an IPython or IPdb prompt from the start of a line."""
        match = self._first_prompt_re.match(
            line
        ) or self._continuation_prompt_re.match(line)
        return line[match.end():] if match else line

    @staticmethod
    def _get_line_text(block: QTextBlock) -> str:
        # The continuation prompt can have non-breaking spaces.
        return block.text().replace("\xa0", " ")

    def _find_cell(self, block: QTextBlock) -> _Cell | None:
        """Cell that has ``block`` as one of its lines."""
        first = block
        while not self._first_prompt_re.match(self._get_line_text(first)):
            if not self._continuation_prompt_re.match(
                self._get_line_text(first)
            ):
                return None

            first = first.previous()
            if not first.isValid():
                return None

        offsets = []
        lines = []
        pattern = self._first_prompt_re
        block = first
        while block.isValid():
            line = self._get_line_text(block)
            match = pattern.match(line)
            if match is None:
                break

            offsets.append(match.end())
            lines.append(line[match.end():])
            pattern = self._continuation_prompt_re
            block = block.next()

        return _Cell(QTextCursor(first), offsets, lines)

    # ---- Options ---------------------------------------------------------
    def set_color_scheme(self, color_scheme: str) -> None:
        """Color the code typed from now on with another color scheme."""
        self._formats = make_text_formats(
            THEME_MANAGER.get_color_scheme(color_scheme)
        )

    def set_language(self, language_id: str | None) -> None:
        """Parse the code typed from now on as another language."""
        if language_id == self._language_id:
            return

        self._language_id = language_id
        self._session.close()
        self._session = SyntaxSession(language_id, version=self._version)

    # ---- Tokens ----------------------------------------------------------
    def _on_contents_change(self, position: int, removed: int, added: int):
        if not self.highlighting_on:
            return

        # Qt can count one character too many when a change reaches the end
        # of the document.
        end = min(position + added, self._document.characterCount() - 1)
        start = position
        changed = self._changed
        if changed is not None:
            start = min(start, changed.selectionStart())
            end = max(end, changed.selectionEnd())

        # A cursor follows the range through the changes that come before
        # the timer.
        changed = QTextCursor(self._document)
        changed.setPosition(start)
        changed.setPosition(end, QTextCursor.KeepAnchor)
        self._changed = changed
        self._timer.start()

    def _has_prompt(self, block: QTextBlock) -> bool:
        line = self._get_line_text(block)
        return bool(
            self._first_prompt_re.match(line)
            or self._continuation_prompt_re.match(line)
        )

    def _color_changed_cell(self) -> None:
        """Color the last cell of the changed range, where code is typed.

        The formats of the lines of the range without a prompt are removed.
        Output written before a prompt takes the block of the prompt, and
        the formats of its code with it.
        """
        changed, self._changed = self._changed, None
        document = self._document
        first = document.findBlock(changed.selectionStart()).blockNumber()
        block = document.findBlock(changed.selectionEnd())
        cell = None
        while block.isValid() and block.blockNumber() >= first:
            if cell is None:
                cell = self._find_cell(block)
                if cell is not None:
                    self._request_cell_tokens(cell)

            layout = block.layout()
            if layout.formats() and not self._has_prompt(block):
                set_layout_formats(layout, [])
                document.markContentsDirty(block.position(), block.length())

            block = block.previous()

    def rehighlightBlock(self, block: QTextBlock) -> None:
        """Color the cell of ``block`` again, whatever ``highlighting_on``."""
        cell = self._find_cell(block)
        if cell is not None:
            self._request_cell_tokens(cell)

    def _request_cell_tokens(self, cell: _Cell) -> None:
        self._version += 1
        cell.version = self._version
        cell.session = session = self._session
        session.set_text("\n".join(cell.lines), cell.version)
        future = session.request_tokens(0, len(cell.lines))
        future.add_done_callback(functools.partial(self._emit_answer, cell))

    def _emit_answer(self, cell: _Cell, future: Future) -> None:
        try:
            self._sig_answer.emit(cell, future)
        except RuntimeError:
            # The highlighter was deleted while the request was pending.
            pass

    def _on_answer(self, cell: _Cell, future: Future) -> None:
        if cell.session is not self._session:
            return

        answer: SyntaxTokens = future.result()
        if answer.version != cell.version:
            # The syntax thread already has the code of a later request.
            return

        # The lines can have changed after the request. Tokens of a text
        # that is not there any more are not written.
        block = cell.cursor.block()
        blocks = []
        for offset, line in zip(cell.offsets, cell.lines):
            if (
                not block.isValid()
                or self._get_line_text(block)[offset:] != line
            ):
                return

            blocks.append(block)
            block = block.next()

        for block, offset, tokens in zip(blocks, cell.offsets, answer.lines):
            ranges = []
            for start, length, kind, _ in tokens:
                format_range = QTextLayout.FormatRange()
                format_range.start = offset + start
                format_range.length = length
                format_range.format = self._formats[SCHEME_KEYS[kind]]
                ranges.append(format_range)

            set_layout_formats(block.layout(), ranges)

        start = blocks[0].position()
        self._document.markContentsDirty(
            start, blocks[-1].position() + blocks[-1].length() - start
        )
        self.sig_tokens_applied.emit()

    def close(self) -> None:
        """Stop coloring the document."""
        self._timer.stop()
        self._document.contentsChange.disconnect(self._on_contents_change)
        self._sig_answer.disconnect(self._on_answer)
        self._session.close()
