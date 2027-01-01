# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests utilities."""

# Standard library imports
import asyncio
import time

# Third party imports
from lsprotocol import types as lsp
from qtpy.QtCore import QEvent, QObject, Qt
from qtpy.QtGui import (
    QInputMethodEvent,
    QRegion,
    QTextCharFormat,
    QTextFormat,
)
from qtpy.QtWidgets import QMessageBox, QApplication

# Local imports
from spyder.api.asyncdispatcher import AsyncDispatcher
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.plugin import wait_for
from spyder.plugins.languageservices.services import LANGUAGE_SERVICES_LOOP
from spyder.utils.qstringhelpers import qstring_length


def close_message_box(qtbot):
    """
    Closes QMessageBox's that can appear when testing.

    You can use this with QTimer to close a QMessageBox.
    Before calling anything that may show a QMessageBox call:
    QTimer.singleShot(1000, lambda: close_message_box(qtbot))
    """
    top_level_widgets = QApplication.topLevelWidgets()
    for w in top_level_widgets:
        if isinstance(w, QMessageBox):
            qtbot.keyClick(w, Qt.Key_Enter)


def process_events_until(condition, timeout):
    """
    Process events until `condition()` is true.

    Raises TimeoutError when it is still false after `timeout` ms.

    This replaces `qtbot.waitUntil` when the code under test processes events
    in a nested loop. The Cocoa event dispatcher drops a `QEventLoop.quit`
    called from a timer in a nested loop, so the loop of `qtbot.waitUntil`
    never returns.
    """
    deadline = time.monotonic() + timeout / 1000
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"{condition} still false after {timeout} ms")

        QApplication.processEvents()
        time.sleep(0.01)


def process_events_for(duration):
    """
    Process events for `duration` ms.

    Use this instead of `qtbot.wait` in the cases described in
    `process_events_until`.
    """
    deadline = time.monotonic() + duration / 1000
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


async def wait_until(predicate, timeout=60):
    """
    Wait until `predicate()` is true, checking every 50 ms.

    Raises TimeoutError when it is still false after `timeout` seconds.
    """
    for _ in range(int(timeout * 20)):
        if predicate():
            return
        await asyncio.sleep(0.05)

    raise TimeoutError("Condition not met")


def run_in_language_services(coro_func, *args, timeout=30):
    """
    Return what `coro_func(*args)` gives on the loop of the language services.

    Qt events are processed while it runs. Raises TimeoutError when it is not
    done after `timeout` seconds.
    """
    future = AsyncDispatcher(loop=LANGUAGE_SERVICES_LOOP)(coro_func)(*args)
    return wait_for(future, timeout)


def compose_text(widget, text):
    """
    Show `text` composed by an input method at the cursor of `widget`.

    The input method underlines the whole of `text`. An empty `text` ends the
    composition without inserting anything.
    """
    underline = QTextCharFormat()
    underline.setUnderlineStyle(QTextCharFormat.SingleUnderline)
    # PyQt5 drops a QTextCharFormat that is not passed as a QTextFormat.
    attributes = [
        QInputMethodEvent.Attribute(
            QInputMethodEvent.TextFormat,
            0,
            qstring_length(text),
            QTextFormat(underline),
        )
    ]
    QApplication.sendEvent(widget, QInputMethodEvent(text, attributes))


class FakeDocumentReader:
    """
    `DocumentReader` of the documents in `texts`, which maps uris to texts.

    `reads` lists the uris read as a whole. All documents are of `language`.
    """

    def __init__(self, texts, language):
        self.texts = dict(texts)
        self.reads = []
        self._language = language

    def language(self, uri):
        return self._language if uri in self.texts else None

    async def get_document(self, uri):
        self.reads.append(uri)
        if uri not in self.texts:
            return None

        return lsp.TextDocumentItem(
            uri=uri,
            language_id=self._language.language_id,
            version=1,
            text=self.texts[uri],
        )

    async def get_text(self, uri):
        document = await self.get_document(uri)
        return None if document is None else document.text

    async def get_line(self, uri, line):
        lines = self.texts.get(uri, "").split("\n")
        return lines[line] if line < len(lines) else None


class FakeLanguageServices(QObject):
    """Plugin of providers that only need to read documents."""

    def __init__(self, texts=(), language=Language.PYTHON):
        super().__init__()
        self.document_reader = FakeDocumentReader(texts, language)


class PaintRecorder(QObject):
    """Counts the paint events of a widget and keeps the painted region."""

    def __init__(self, widget):
        super().__init__(widget)
        self.clear()
        widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Paint:
            self.count += 1
            self.region = self.region.united(event.region())

        return False

    def clear(self):
        self.count = 0
        self.region = QRegion()


def wait_for_formats(qtbot, highlighter):
    """Wait until `highlighter` writes the formats of its text."""
    with qtbot.waitSignal(highlighter.sig_tokens_applied, timeout=5000):
        pass


def get_format_spans(block, formats):
    """
    `(start, length, color scheme key)` of the formats of the layout of `block`.

    `formats` maps the color scheme keys to their text formats. The underlined
    text of an input method is left out.
    """
    names = {
        text_format.foreground().color().name(): name
        for name, text_format in formats.items()
    }
    return [
        (
            format_range.start,
            format_range.length,
            names[format_range.format.foreground().color().name()],
        )
        for format_range in block.layout().formats()
        if not format_range.format.fontUnderline()
    ]


def get_faded_text(block):
    """Characters of `block` shown with less opacity than the normal text."""
    faded = set()
    for format_range in block.layout().formats():
        units = range(
            format_range.start, format_range.start + format_range.length
        )
        if format_range.format.foreground().color().alphaF() < 1:
            faded.update(units)
        else:
            faded.difference_update(units)

    text = block.text()
    return "".join(text[unit] for unit in sorted(faded))


def get_underlined_ranges(block):
    """`(start, length)` of the underlined formats of the layout of `block`."""
    return [
        (format_range.start, format_range.length)
        for format_range in block.layout().formats()
        if format_range.format.fontUnderline()
    ]


def get_document_symbol(name, kind, start, end):
    """`lsp.DocumentSymbol` that goes from line `start` to line `end`."""
    symbol_range = lsp.Range(lsp.Position(start, 0), lsp.Position(end, 0))
    return lsp.DocumentSymbol(name, kind, symbol_range, symbol_range)
