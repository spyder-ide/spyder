# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""pygls client routing server-initiated messages to the connection."""

from __future__ import annotations

# Standard library imports
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, Optional, TYPE_CHECKING, Union

# Third party imports
from lsprotocol import types as lsp
from pygls.client import JsonRPCClient
from pygls.protocol import (
    JsonRPCResponseMessage,
    LanguageServerProtocol,
    default_converter,
)

# Local imports
from spyder.plugins.languageservices.api.symbols import SpyderSymbolKind


if TYPE_CHECKING:
    from spyder.plugins.languageservices.providers.lsp.connection import (
        LanguageServerConnection,
    )


def configuration_section(settings: Any, section: str | None) -> Any:
    """Value of a ``workspace/configuration`` item.

    ``section`` is a dotted path into ``settings``. ``None`` selects the
    whole object and an unknown path has no value, as the LSP specifies.
    """
    if section is None:
        return settings

    value = settings
    for key in section.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]

    return value


def spyder_converter():
    """cattrs converter of pygls extended for Spyder's needs.

    Adds a structure hook for ``Optional[Union[str, NotebookDocumentFilter*]]``
    (``NotebookDocumentFilterWithCells.notebook`` in lsprotocol 2025.0.0 has
    no hook for the Optional variant, which breaks structuring the
    ``notebookDocumentSync`` capabilities some servers report) and accepts
    Spyder's extended symbol kinds (cells, block comments) in ``SymbolKind``
    fields.
    """
    converter = default_converter()

    notebook_filter = Optional[
        Union[
            str,
            lsp.NotebookDocumentFilterNotebookType,
            lsp.NotebookDocumentFilterScheme,
            lsp.NotebookDocumentFilterPattern,
        ]
    ]

    def structure_notebook_filter(obj, _):
        if obj is None or isinstance(obj, str):
            return obj

        if "notebookType" in obj:
            return converter.structure(
                obj, lsp.NotebookDocumentFilterNotebookType
            )

        if "scheme" in obj:
            return converter.structure(obj, lsp.NotebookDocumentFilterScheme)

        return converter.structure(obj, lsp.NotebookDocumentFilterPattern)

    converter.register_structure_hook(
        notebook_filter, structure_notebook_filter
    )

    def structure_symbol_kind(obj, _):
        try:
            return lsp.SymbolKind(obj)
        except ValueError:
            return SpyderSymbolKind(obj)

    converter.register_structure_hook(lsp.SymbolKind, structure_symbol_kind)
    return converter


class SpyderLanguageServerProtocol(LanguageServerProtocol):
    """Protocol that does not decode the answers to discarded requests."""

    def __init__(self, server, converter):
        super().__init__(server, converter)
        self._discarded_requests: set[str] = set()

    def discard_request(self, msg_id: str, future: Future) -> None:
        """Forget a pending request and ignore its answer.

        ``future`` is the one that ``send_request`` returned for ``msg_id``.
        """
        self._request_futures.pop(msg_id, None)
        self._result_types.pop(msg_id, None)
        # pygls 3 forgets a cancelled request by itself, so only the future
        # tells whether the answer is still to come.
        if future.cancelled() or not future.done():
            self._discarded_requests.add(msg_id)

    def structure_message(self, data: dict[str, Any]) -> Any:
        # The JSON decoder calls this for every object in a message.
        if (
            "jsonrpc" in data
            and "method" not in data
            and data.get("id") in self._discarded_requests
        ):
            self._discarded_requests.remove(data["id"])
            return JsonRPCResponseMessage(
                id=data["id"], jsonrpc=data["jsonrpc"], result=None
            )

        return super().structure_message(data)


class SpyderPyglsClient(JsonRPCClient):
    """pygls client forwarding server messages to
    :class:`LanguageServerConnection`."""

    def __init__(
        self,
        connection: LanguageServerConnection,
        name: str,
        version: str = "0.1.0",
    ):
        self.name = name
        self.version = version
        super().__init__(
            protocol_cls=SpyderLanguageServerProtocol,
            converter_factory=spyder_converter,
        )
        self._connection = connection
        self._register_server_handlers()

    def _register_server_handlers(self) -> None:
        connection = self._connection

        def notification(method: str) -> Callable[[Any], None]:
            def handler(params: Any) -> None:
                connection.on_server_notification(method, params)

            return handler

        for method in (
            lsp.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS,
            lsp.WINDOW_SHOW_MESSAGE,
            lsp.WINDOW_LOG_MESSAGE,
        ):
            self.feature(method)(notification(method))

        @self.feature(lsp.WORKSPACE_WORKSPACE_FOLDERS)
        def on_workspace_folders(params: None) -> list[lsp.WorkspaceFolder]:
            return list(connection.workspace_folders.values())

        @self.feature(lsp.WORKSPACE_CONFIGURATION)
        def on_workspace_configuration(
            params: lsp.ConfigurationParams,
        ) -> list:
            # The scope of an item is ignored: every folder gets the same
            # settings.
            return [
                configuration_section(connection.configurations, item.section)
                for item in params.items
            ]

        @self.feature(lsp.WORKSPACE_APPLY_EDIT)
        def on_apply_edit(
            params: lsp.ApplyWorkspaceEditParams,
        ) -> lsp.ApplyWorkspaceEditResult:
            connection.on_server_notification(lsp.WORKSPACE_APPLY_EDIT, params)
            return lsp.ApplyWorkspaceEditResult(applied=True)

        @self.feature(lsp.CLIENT_REGISTER_CAPABILITY)
        def on_register_capability(params: lsp.RegistrationParams) -> None:
            connection.on_register_capability(params)

        @self.feature(lsp.CLIENT_UNREGISTER_CAPABILITY)
        def on_unregister_capability(params: lsp.UnregistrationParams) -> None:
            connection.on_unregister_capability(params)
