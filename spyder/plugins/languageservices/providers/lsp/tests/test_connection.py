# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the language server connection."""

import asyncio
import json
from collections import namedtuple
from concurrent.futures import Future

from lsprotocol import types as lsp
import pytest

from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.providers.lsp.config import ServerConfig
from spyder.plugins.languageservices.providers.lsp.connection import (
    LanguageServerConnection,
)


def make_connection():
    return LanguageServerConnection(
        ServerConfig(name="test"), "/tmp", lambda *args: None
    )


def test_client_advertises_only_utf16():
    capabilities = LanguageServerConnection.client_capabilities()
    assert capabilities.general.position_encodings == [
        lsp.PositionEncodingKind.Utf16
    ]


def test_auto_languages_serve_everything_until_registration():
    connection = make_connection()
    assert connection.config.auto_languages
    assert connection.languages() == frozenset(Language)

    connection.registered_languages.add("rust")
    assert connection.languages() == Language.from_language_id("rust")


def register(connection, id, method, options=None):
    connection.on_register_capability(
        lsp.RegistrationParams(
            registrations=[
                lsp.Registration(
                    id=id, method=method, register_options=options
                )
            ]
        )
    )


def test_registrations_extend_initialize_capabilities():
    connection = make_connection()
    connection.set_initialize_capabilities(
        lsp.ServerCapabilities(hover_provider=True)
    )

    register(
        connection,
        "fmt",
        lsp.TEXT_DOCUMENT_FORMATTING,
        {"documentSelector": [{"language": "python"}]},
    )
    register(
        connection,
        "completion",
        lsp.TEXT_DOCUMENT_COMPLETION,
        {"documentSelector": None, "triggerCharacters": ["."]},
    )
    register(connection, "rename", lsp.TEXT_DOCUMENT_RENAME)

    capabilities = connection.capabilities
    assert capabilities.hover_provider
    assert capabilities.document_formatting_provider
    assert capabilities.completion_provider.trigger_characters == (".",)
    assert capabilities.rename_provider is True

    connection.on_unregister_capability(
        lsp.UnregistrationParams(
            unregisterations=[
                lsp.Unregistration(
                    id="fmt", method=lsp.TEXT_DOCUMENT_FORMATTING
                )
            ]
        )
    )
    assert connection.capabilities.document_formatting_provider is None
    assert connection.capabilities.hover_provider


def test_registration_before_initialize_result_is_kept():
    connection = make_connection()
    register(connection, "fmt", lsp.TEXT_DOCUMENT_FORMATTING)
    assert connection.capabilities is None

    connection.set_initialize_capabilities(lsp.ServerCapabilities())
    assert connection.capabilities.document_formatting_provider is True


def test_initialize_sends_workspace_folders(monkeypatch):
    connection = make_connection()
    folder = lsp.WorkspaceFolder(uri="file:///proj", name="proj")
    connection.workspace_folders = {folder.uri: folder}
    sent = {}

    async def reply(method, params):
        sent["params"] = params
        return lsp.InitializeResult(capabilities=lsp.ServerCapabilities())

    monkeypatch.setattr(
        connection._client.protocol, "send_request_async", reply
    )
    monkeypatch.setattr(
        connection._client.protocol, "notify", lambda *args: None
    )

    asyncio.run(connection._initialize())
    assert sent["params"].workspace_folders == [folder]


def test_late_response_after_cancel_is_ignored():
    connection = make_connection()
    connection.initialized = True
    protocol = connection._client.protocol

    async def cancel_pending_request():
        task = asyncio.create_task(
            connection.request(lsp.TEXT_DOCUMENT_DEFINITION, None)
        )

        await asyncio.sleep(0)

        (msg_id,) = protocol._request_futures
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        return msg_id

    msg_id = asyncio.run(cancel_pending_request())

    assert msg_id not in protocol._request_futures
    assert msg_id not in protocol._result_types

    protocol._handle_response(msg_id, result=None)


def test_answer_to_a_cancelled_request_is_not_decoded(monkeypatch, caplog):
    connection = make_connection()
    connection.initialized = True
    protocol = connection._client.protocol
    created = []

    def record_namedtuple(*args, **kwargs):
        created.append(args)
        return namedtuple(*args, **kwargs)

    monkeypatch.setattr("pygls.protocol.namedtuple", record_namedtuple)

    async def cancel_request():
        task = asyncio.create_task(
            connection.request(lsp.TEXT_DOCUMENT_COMPLETION, None)
        )
        await asyncio.sleep(0)
        (msg_id,) = protocol._request_futures
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        return msg_id

    def receive(msg_id):
        answer = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"isIncomplete": False, "items": [{"label": "a"}]},
        }
        protocol.handle_message(
            json.loads(
                json.dumps(answer), object_hook=protocol.structure_message
            )
        )

    msg_id = asyncio.run(cancel_request())
    caplog.clear()
    receive(msg_id)
    assert created == []
    assert not protocol._discarded_requests

    # An id that was never requested is decoded and reported the same way.
    receive("other")
    assert len(created) == 2
    warning = 'Received response to unknown message id "{}"'
    assert caplog.messages == [warning.format(msg_id), warning.format("other")]


def test_discard_request_ignores_a_request_that_has_its_answer():
    protocol = make_connection()._client.protocol
    answered = Future()
    answered.set_result(None)

    protocol.discard_request("answered", answered)
    protocol.discard_request("pending", Future())

    assert protocol._discarded_requests == {"pending"}


def test_only_changed_configurations_are_sent(monkeypatch):
    connection = LanguageServerConnection(
        ServerConfig(name="test", configurations={"python": {"path": "a"}}),
        "/tmp",
        lambda *args: None,
    )
    sent = []

    async def reply(method, params):
        return lsp.InitializeResult(capabilities=lsp.ServerCapabilities())

    protocol = connection._client.protocol
    monkeypatch.setattr(protocol, "send_request_async", reply)
    monkeypatch.setattr(
        protocol,
        "notify",
        lambda method, params: sent.append(getattr(params, "settings", None)),
    )

    # A server that starts gets the configurations.
    asyncio.run(connection._initialize())
    assert sent == [None, {"python": {"path": "a"}}]

    connection.send_configurations({"python": {"path": "a"}})
    assert len(sent) == 2

    connection.send_configurations({"python": {"path": "b"}})
    assert sent[2:] == [{"python": {"path": "b"}}]


def test_initialize_rejects_non_utf16_encoding(monkeypatch):
    connection = make_connection()

    async def reply(method, params):
        return lsp.InitializeResult(
            capabilities=lsp.ServerCapabilities(
                position_encoding=lsp.PositionEncodingKind.Utf8
            )
        )

    monkeypatch.setattr(
        connection._client.protocol, "send_request_async", reply
    )

    with pytest.raises(ValueError, match="UTF-16"):
        asyncio.run(connection._initialize())

    assert not connection.initialized
