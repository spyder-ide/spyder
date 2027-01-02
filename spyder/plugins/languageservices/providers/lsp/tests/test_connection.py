# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the language server connection."""

import asyncio
import json
import logging
import sys
from collections import namedtuple
from concurrent.futures import Future

from lsprotocol import types as lsp
import pytest

from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.providers.lsp.config import ServerConfig
from spyder.plugins.languageservices.providers.lsp import (
    connection as connection_module,
)
from spyder.plugins.languageservices.providers.lsp.connection import (
    LanguageServerConnection,
)


# Answers every request. It writes ``stderr_size`` bytes to stderr before each
# answer and ignores SIGTERM and the exit notification if ``frozen`` is set.
SERVER = """
import json, signal, sys, time

stderr_size, frozen = int(sys.argv[1]), sys.argv[2] == "frozen"
if frozen:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
while True:
    size = 0
    while (line := stdin.readline().strip()):
        if line.lower().startswith(b"content-length:"):
            size = int(line.split(b":")[1])

    message = json.loads(stdin.read(size))
    if message["method"] == "exit":
        while frozen:
            time.sleep(1)
        break

    if "id" in message:
        sys.stderr.write("x" * stderr_size)
        sys.stderr.flush()
        initialize = message["method"] == "initialize"
        result = {"capabilities": {}} if initialize else None
        body = json.dumps(
            {"jsonrpc": "2.0", "id": message["id"], "result": result}
        ).encode()
        stdout.write(b"Content-Length: %d\\r\\n\\r\\n" % len(body) + body)
        stdout.flush()
"""


def make_server_connection(tmp_path, stderr_size=0, frozen=False):
    """Connection to a real process that runs ``SERVER``."""
    script = tmp_path / "server.py"
    script.write_text(SERVER)
    mode = "frozen" if frozen else "normal"
    config = ServerConfig(
        name="test",
        stdio=True,
        cmd=sys.executable,
        args=f"{script} {stderr_size} {mode}",
    )
    return LanguageServerConnection(config, str(tmp_path), lambda *args: None)


def make_connection():
    return LanguageServerConnection(
        ServerConfig(name="test"), "/tmp", lambda *args: None
    )


def test_client_advertises_only_utf16():
    capabilities = LanguageServerConnection.client_capabilities()
    assert capabilities.general.position_encodings == [
        lsp.PositionEncodingKind.Utf16
    ]


def test_client_advertises_the_tags_it_shows():
    capabilities = LanguageServerConnection.client_capabilities()
    diagnostics = capabilities.text_document.publish_diagnostics
    assert diagnostics.tag_support.value_set == [
        lsp.DiagnosticTag.Unnecessary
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
    # Importing spyder.app.start sets the root logger to ERROR.
    caplog.set_level(logging.WARNING, logger="pygls")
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


@pytest.mark.parametrize("debug_level", [0, 1])
def test_server_with_large_stderr_answers(tmp_path, monkeypatch, debug_level):
    """The output of a server in stderr does not block it."""
    monkeypatch.setattr(
        connection_module, "get_debug_level", lambda: debug_level
    )
    monkeypatch.setattr(
        connection_module, "get_conf_path", lambda name: str(tmp_path / name)
    )
    stderr_size = 500_000
    connection = make_server_connection(tmp_path, stderr_size)
    params = lsp.HoverParams(
        text_document=lsp.TextDocumentIdentifier(uri="file:///a.py"),
        position=lsp.Position(line=0, character=0),
    )

    async def run():
        try:
            await asyncio.wait_for(connection.start(), 20)
            for __ in range(3):
                await asyncio.wait_for(
                    connection.request(lsp.TEXT_DOCUMENT_HOVER, params), 20
                )
            log_file = connection.log_file
        finally:
            await connection.stop()

        assert asyncio.all_tasks() == {asyncio.current_task()}
        return log_file

    log_file = asyncio.run(run())
    if debug_level == 0:
        assert log_file is None
    else:
        with open(log_file, "rb") as f:
            assert len(f.read()) >= 4 * stderr_size


def test_stop_kills_a_server_that_ignores_exit(tmp_path, monkeypatch):
    monkeypatch.setattr(connection_module, "EXIT_TIMEOUT", 0.2)
    monkeypatch.setattr(connection_module, "TERMINATE_TIMEOUT", 0.2)
    connection = make_server_connection(tmp_path, frozen=True)

    async def run():
        await asyncio.wait_for(connection.start(), 20)
        process = connection._client._server
        await connection.stop()
        returncode = process.returncode
        if returncode is None:
            process.kill()
            await process.wait()

        return returncode

    assert asyncio.run(run()) is not None
