# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the document reader of the LanguageServices plugin."""

import asyncio

from lsprotocol import types as lsp
import pytest

from spyder.plugins.languageservices import plugin as plugin_module
from spyder.plugins.languageservices.api.documents import DocumentRegistry
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.plugin import DocumentReader


URI = "file:///a.py"


class Editor:
    """Editor with one file. It answers once ``ready`` is set."""

    def __init__(self, text):
        self.text = text
        self.reads = 0
        self.ready = asyncio.Event()
        self.ready.set()

    def get_document(self, uri):
        self.reads += 1
        return lsp.TextDocumentItem(uri, "python", 1, self.text)

    def get_line(self, uri, line):
        lines = self.text.split("\n")
        return lines[line] if line < len(lines) else None

    def wrap_to_qt_loop(self, func):
        async def wrapper(*args):
            result = func(*args)
            await self.ready.wait()
            return result

        return wrapper


@pytest.fixture
def editor(monkeypatch):
    editor = Editor("a\nb\n")
    monkeypatch.setattr(
        plugin_module, "wrap_to_qt_loop", editor.wrap_to_qt_loop
    )
    return editor


@pytest.fixture
def registry():
    registry = DocumentRegistry()
    registry.open(
        lsp.DidOpenTextDocumentParams(
            lsp.TextDocumentItem(URI, "python", 1, "a\nb\n")
        )
    )
    return registry


@pytest.fixture
def reader(editor, registry):
    reader = DocumentReader(registry)
    reader.set_source(editor.get_document, editor.get_line)
    return reader


async def start_reading(reader):
    """Task reading the text, which the editor already took."""
    task = asyncio.ensure_future(reader.get_text(URI))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    return task


def test_reads_the_current_text(editor, reader):
    async def scenario():
        assert reader.language(URI) is Language.PYTHON
        assert await reader.get_text(URI) == "a\nb\n"
        assert await reader.get_line(URI, 1) == "b"
        assert await reader.get_line(URI, 7) is None

        editor.text = "c\n"
        assert (await reader.get_document(URI)).text == "c\n"

    asyncio.run(scenario())


def test_nothing_to_read_without_the_document_or_the_source(reader):
    async def scenario():
        other = "file:///other.py"
        assert reader.language(other) is None
        assert await reader.get_document(other) is None
        assert await reader.get_line(other, 0) is None

        reader.set_source(None, None)
        assert await reader.get_text(URI) is None
        assert await reader.get_line(URI, 0) is None

    asyncio.run(scenario())


def test_simultaneous_reads_are_shared(editor, reader):
    async def scenario():
        editor.ready.clear()
        first = await start_reading(reader)
        second = await start_reading(reader)

        # The other caller still gets the text
        first.cancel()
        editor.ready.set()
        assert await second == "a\nb\n"
        assert editor.reads == 1

        await reader.get_text(URI)
        assert editor.reads == 2

    asyncio.run(scenario())


def test_read_older_than_a_change_is_not_shared(editor, reader, registry):
    async def scenario():
        editor.ready.clear()
        before = await start_reading(reader)

        editor.text = "c\n"
        registry.change(
            lsp.DidChangeTextDocumentParams(
                lsp.VersionedTextDocumentIdentifier(version=2, uri=URI),
                [lsp.TextDocumentContentChangeWholeDocument(text="c\n")],
            )
        )
        after = await start_reading(reader)
        editor.ready.set()
        assert await asyncio.gather(before, after) == ["a\nb\n", "c\n"]

    asyncio.run(scenario())
