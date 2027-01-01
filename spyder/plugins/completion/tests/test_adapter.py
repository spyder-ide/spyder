# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the legacy completions adapter registered with LanguageServices."""

import os.path as osp
import threading
from types import SimpleNamespace

from lsprotocol import types as lsp
import pytest
from qtpy.QtCore import QObject, Signal

from spyder.api.asyncdispatcher import AsyncDispatcher
from spyder.plugins.completion.adapter import LegacyCompletionsProvider
from spyder.plugins.languageservices.api.uri import path_as_uri
from spyder.plugins.editor.widgets.codeeditor.lsp_mixin import LSPMixin
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.plugin import wait_for
from spyder.plugins.languageservices.services import LANGUAGE_SERVICES_LOOP
from spyder.utils.test import FakeLanguageServices


def run(coro_func, *args, timeout=30):
    """Await a services-loop coroutine while the Qt loop keeps running."""
    future = AsyncDispatcher(loop=LANGUAGE_SERVICES_LOOP)(coro_func)(*args)
    return wait_for(future, timeout)


@pytest.fixture
def language_services(language_services_all_started):
    plugin, _, _ = language_services_all_started
    return plugin


def test_completion_reaches_pyrefly(language_services, qtbot, tmp_path):
    filename = str(tmp_path / "adapter_test.py")
    uri = path_as_uri(filename)
    text = "import math\nmath.hyp"
    diagnostics = []
    language_services.sig_diagnostics.connect(
        lambda params: diagnostics.append(params)
    )

    run(
        language_services.services_api.open_document,
        lsp.DidOpenTextDocumentParams(
            text_document=lsp.TextDocumentItem(
                uri=uri, language_id="python", version=1, text=text
            )
        ),
    )
    # The legacy adapter serves no language. No third-party providers here
    providers = language_services.providers_for(Language.PYTHON)
    assert providers[0] == "pyrefly"
    assert {
        "ruff",
        "black",
        "autopep8",
        "cells",
        "fallback",
        "snippets",
    } <= set(providers)
    assert "legacy" not in providers

    items = run(
        language_services.services_api.completion,
        lsp.CompletionParams(
            text_document=lsp.TextDocumentIdentifier(uri),
            position=lsp.Position(1, len("math.hyp")),
        ),
    ).items
    labels = [item.label for item in items]
    assert any(label.startswith("hypot") for label in labels)

    providers = {item.data["provider"] for item in items}
    assert "pyrefly" in providers
    assert all(item.data["uri"] == uri for item in items)

    hover = run(
        language_services.services_api.hover,
        lsp.HoverParams(
            text_document=lsp.TextDocumentIdentifier(uri),
            position=lsp.Position(0, len("import ma")),
        ),
    )
    assert isinstance(hover, lsp.Hover)
    hover_text, _ = LSPMixin.get_hover_content(hover)
    assert "math" in hover_text

    # Diagnostics pushed by the servers are routed through the plugin
    run(
        language_services.services_api.change_document,
        lsp.DidChangeTextDocumentParams(
            text_document=lsp.VersionedTextDocumentIdentifier(
                uri=uri, version=2
            ),
            content_changes=[
                lsp.TextDocumentContentChangeWholeDocument(
                    text="import math\nundefined_name\n"
                )
            ],
        ),
    )
    qtbot.waitUntil(
        lambda: any(
            "undefined_name" in d.message
            for p in diagnostics for d in p.diagnostics
        ),
        timeout=30000,
    )
    assert diagnostics[-1].uri == uri

    run(
        language_services.services_api.close_document,
        lsp.DidCloseTextDocumentParams(lsp.TextDocumentIdentifier(uri)),
    )
    assert osp.basename(filename) == "adapter_test.py"


class FakeCompletionPlugin(QObject):
    """Completion plugin that records its requests and answers them."""

    sig_language_completions_available = Signal(object, str)
    sig_stop_completions = Signal(str)
    sig_open_file = Signal(str)

    def __init__(self):
        super().__init__()
        self.requests = []
        self.threads = set()

    def register_file(self, language, filename, codeeditor):
        self.threads.add(threading.current_thread())

    def send_request(self, language, method, params):
        self.threads.add(threading.current_thread())
        self.requests.append((method, params))
        if params["requires_response"]:
            params["response_instance"].handle_response(method, ["answer"])


def test_positions_follow_the_text_of_the_editor(qapp):
    uri = path_as_uri("legacy.py")
    document = lsp.TextDocumentIdentifier(uri)
    plugin = FakeLanguageServices({uri: "x = 1\n"})
    plugin.services_api = SimpleNamespace(
        documents=SimpleNamespace(language_of=plugin.document_reader.language)
    )
    legacy = FakeCompletionPlugin()
    provider = LegacyCompletionsProvider(plugin, legacy)

    # Nothing is asked before the document is opened in the provider
    params = lsp.CompletionParams(document, lsp.Position(0, 1))
    assert run(provider.completion, params) is None
    assert legacy.requests == []

    run(
        provider.did_open,
        lsp.DidOpenTextDocumentParams(
            lsp.TextDocumentItem(uri, "python", 1, "x = 1\n")
        ),
    )

    # Edits that were not sent to the language services yet
    plugin.document_reader.texts[uri] = "é = '😀'; math.hyp\nlast"
    position = lsp.Position(0, len("é = '😀'; math.hyp") + 1)
    offset = len("é = '😀'; math.hyp")

    assert run(
        provider.completion, lsp.CompletionParams(document, position)
    ) == ["answer"]
    method, params = legacy.requests[-1]
    assert method == lsp.TEXT_DOCUMENT_COMPLETION
    assert (params["offset"], params["current_word"]) == (offset, "hyp")

    # The word ends at the cursor, also in the middle of a word
    middle = lsp.Position(0, position.character - 1)
    run(provider.completion, lsp.CompletionParams(document, middle))
    params = legacy.requests[-1][1]
    assert (params["offset"], params["current_word"]) == (offset - 1, "hy")

    for feature, params_class in (
        (provider.hover, lsp.HoverParams),
        (provider.signature_help, lsp.SignatureHelpParams),
        (provider.definition, lsp.DefinitionParams),
    ):
        assert run(feature, params_class(document, position))
        assert legacy.requests[-1][1]["offset"] == offset

    assert legacy.threads == {threading.main_thread()}

    # The editor closed the file before it was read
    del plugin.document_reader.texts[uri]
    count = len(legacy.requests)
    for feature, params_class in (
        (provider.completion, lsp.CompletionParams),
        (provider.hover, lsp.HoverParams),
        (provider.signature_help, lsp.SignatureHelpParams),
        (provider.definition, lsp.DefinitionParams),
    ):
        assert run(feature, params_class(document, position)) is None
    assert len(legacy.requests) == count
