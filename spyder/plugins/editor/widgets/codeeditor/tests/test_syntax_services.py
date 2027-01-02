# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the coloring of an editor that language services serve."""

# Standard library imports
import asyncio
import threading

# Third party imports
from lsprotocol import types as lsp
import pytest
from qtpy.QtCore import Qt
from qtpy.QtGui import QTextCursor

# Local imports
from spyder.plugins.editor.widgets.codeeditor.lsp_mixin import PLUGIN_METHODS
from spyder.plugins.editor.widgets.codeeditor.tests.conftest import (
    record_requests,
)
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.api.provider import (
    LanguageServicesProvider,
    ProviderConfigAccessor,
)
from spyder.plugins.languageservices.plugin import LanguageServices
from spyder.plugins.languageservices.services import LanguageServicesAPI
from spyder.api.highlighting.tokens import (
    SEMANTIC_TOKEN_MODIFIERS,
    SEMANTIC_TOKEN_TYPES,
)
from spyder.utils.test import get_format_spans, run_in_language_services


class SemanticProvider(LanguageServicesProvider):
    """Reports the first character of every document as a parameter."""

    NAME = "semantic"

    def __init__(self):
        super().__init__(None, ProviderConfigAccessor(self.NAME))
        self.requests = []

    def supported_languages(self):
        return frozenset({Language.PYTHON})

    def capabilities(self, language):
        return lsp.ServerCapabilities(
            semantic_tokens_provider=lsp.SemanticTokensOptions(
                legend=lsp.SemanticTokensLegend(
                    token_types=list(SEMANTIC_TOKEN_TYPES),
                    token_modifiers=list(SEMANTIC_TOKEN_MODIFIERS),
                ),
                full=True,
            )
        )

    async def semantic_tokens_full(self, params):
        self.requests.append(params)
        return lsp.SemanticTokens(
            data=[0, 0, 1, SEMANTIC_TOKEN_TYPES.index("parameter"), 0]
        )


class Plugin:
    """The part of the Language services plugin the editor calls."""

    def __init__(self, services_api):
        self.services_api = services_api


for _name in PLUGIN_METHODS.values():
    setattr(Plugin, _name, getattr(LanguageServices, _name))


@pytest.fixture
def served_codeeditor(codeeditor, tmp_path):
    """Editor whose document is open in services with semantic tokens."""
    api = LanguageServicesAPI()
    semantic = api.register_provider(SemanticProvider())
    run_in_language_services(api.start_provider, semantic.NAME)

    editor = codeeditor
    editor.SEMANTIC_TOKENS_DELAY_MS = 20
    editor._semantic_tokens_timer.setInterval(20)
    editor.set_text("x = 1\n")
    editor.filename = str(tmp_path / "test.py")
    editor.language_services = Plugin(api)
    editor.register_completion_capabilities(api.capabilities(Language.PYTHON))
    editor.completions_available = True
    editor.document_did_open()

    yield editor, semantic
    editor.notify_close()


def colors(editor, line):
    """Scheme key of every colored span of a line."""
    block = editor.document().findBlockByNumber(line)
    return get_format_spans(block, editor.highlighter.formats)


def test_served_editor_colors_its_text(served_codeeditor, qtbot):
    editor, _ = served_codeeditor
    qtbot.waitUntil(lambda: (4, 1, "number") in colors(editor, 0))

    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    qtbot.keyClicks(editor, "y = 'a'")
    qtbot.waitUntil(lambda: (4, 3, "string") in colors(editor, 1))

    # A lookup right after an edit reads the text with that edit.
    qtbot.keyClicks(editor, "  # c")
    assert editor.in_comment()

    editor.stop_completion_services()
    qtbot.keyClick(editor, Qt.Key_Return)
    qtbot.keyClicks(editor, "z = 2")
    qtbot.waitUntil(lambda: (4, 1, "number") in colors(editor, 2))


def test_semantic_tokens_are_painted_over_syntax_tokens(
    served_codeeditor, qtbot
):
    editor, semantic = served_codeeditor
    assert editor.semantic_tokens_supported

    qtbot.waitUntil(lambda: (0, 1, "parameter") in colors(editor, 0))
    assert (2, 1, "operator") in colors(editor, 0)
    assert len(semantic.requests) == 1

    # The tokens move with the text until the server sends new ones.
    cursor = editor.textCursor()
    cursor.setPosition(0)
    editor.setTextCursor(cursor)
    editor.insert_text("  ")
    qtbot.waitUntil(lambda: (2, 1, "parameter") in colors(editor, 0))
    qtbot.waitUntil(lambda: len(semantic.requests) == 2)
    qtbot.waitUntil(lambda: (0, 1, "parameter") in colors(editor, 0))

    editor.stop_completion_services()
    qtbot.waitUntil(
        lambda: not any(
            key == "parameter" for _, _, key in colors(editor, 0)
        )
    )


def test_tokens_are_asked_after_the_edits_that_wait_are_sent(
    served_codeeditor, qtbot
):
    editor, semantic = served_codeeditor
    qtbot.wait(100)
    asked = len(semantic.requests)

    with record_requests(editor) as requests:
        qtbot.keyClick(editor, "y")
        editor._sync_semantic_tokens()
        assert requests == []

        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(semantic.requests) == asked + 1)

    assert [method for method, _ in requests] == [
        lsp.TEXT_DOCUMENT_DID_CHANGE,
        lsp.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL,
    ]


class HeldProvider(SemanticProvider):
    """Holds back its answers after the first one until it is released."""

    def __init__(self):
        super().__init__()
        self.release = threading.Event()

    async def semantic_tokens_full(self, params):
        if self.requests:
            while not self.release.is_set():
                await asyncio.sleep(0.01)

        self.requests.append(params)
        return lsp.SemanticTokens(
            data=[0, 0, 2, SEMANTIC_TOKEN_TYPES.index("parameter"), 0]
        )


def test_answer_to_an_earlier_request_is_not_placed_in_a_later_text(
    codeeditor, qtbot, tmp_path
):
    api = LanguageServicesAPI()
    provider = api.register_provider(HeldProvider())
    run_in_language_services(api.start_provider, provider.NAME)
    editor = codeeditor
    editor.set_text("xy = 1\n")
    editor.filename = str(tmp_path / "test.py")
    editor.language_services = Plugin(api)
    editor.register_completion_capabilities(api.capabilities(Language.PYTHON))
    editor.completions_available = True
    editor.document_did_open()
    qtbot.waitUntil(lambda: (0, 2, "parameter") in colors(editor, 0))
    method = lsp.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL

    # Request A, for "xy = 1", is held by the provider.
    editor._sync_semantic_tokens()
    editor._process_server_requests()
    assert method in editor._futures

    # Request B, for the text with a line before "xy = 1", waits to be sent.
    cursor = QTextCursor(editor.document())
    cursor.insertText("\n")
    editor._flush_document_sync()
    editor._sync_semantic_tokens()
    editor._server_requests_timer.stop()
    editor._semantic_tokens_timer.stop()
    qtbot.waitUntil(lambda: (0, 2, "parameter") in colors(editor, 1))

    provider.release.set()
    qtbot.waitUntil(lambda: method not in editor._futures)
    qtbot.wait(200)

    assert colors(editor, 0) == []
    assert (0, 2, "parameter") in colors(editor, 1)
    editor.notify_close()


def test_language_server_semantic_tokens(completions_codeeditor, qtbot):
    editor, _ = completions_codeeditor
    assert editor.semantic_tokens_supported

    editor.set_text(
        "import os\n"
        "\n"
        "class Foo:\n"
        "    def meth(self, size):\n"
        "        return os.sep * size\n"
    )

    # Syntax alone cannot tell that this name is a parameter.
    qtbot.waitUntil(
        lambda: (24, 4, "parameter") in colors(editor, 4), timeout=30000
    )
    assert (15, 2, "namespace") in colors(editor, 4)
    assert (13, 4, "instance") in colors(editor, 3)
