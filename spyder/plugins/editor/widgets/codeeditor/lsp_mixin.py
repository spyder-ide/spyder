# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Editor mixin and utils to manage connection with the LSP
"""

# Standard library imports
from __future__ import annotations
import functools
from dataclasses import dataclass
import logging
import random
import re
import typing as typ

# Third party imports
from lsprotocol import types as lsp
from qtpy.QtCore import (
    QEventLoop,
    Qt,
    QTimer,
    QThread,
    Signal,
    Slot,
)
from qtpy.QtGui import QColor, QTextCursor

# Local imports
from spyder.api.asyncdispatcher import AsyncDispatcher, DispatcherFuture
from spyder.config.base import running_under_pytest
from spyder.plugins.editor.panels.utils import (
    merge_folding,
    collect_folding_regions,
)
from spyder.plugins.editor.utils.editor import BlockUserData
from spyder.plugins.editor.widgets.codeeditor.stack_mixin import (
    _SYNC_WINDOW_MS,
)
from spyder.plugins.languageservices.api.errors import DocumentNotOpenError
from spyder.plugins.languageservices.api.ipython import ipython_to_python
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.api.provider import (
    FEATURE_METHODS,
    supports_method,
)
from spyder.plugins.languageservices.api.uri import path_as_uri, uri_as_path
from spyder.utils import sourcecode


if typ.TYPE_CHECKING:
    from spyder.plugins.editor.widgets.codeeditor.stack_mixin import (
        TextDelta,
    )
    from spyder.plugins.languageservices.plugin import LanguageServices


logger = logging.getLogger(__name__)

# Regexp to detect noqa inline comments.
NOQA_INLINE_REGEXP = re.compile(r"#?noqa", re.IGNORECASE)

# LSP method -> LanguageServices plugin method answering it.
PLUGIN_METHODS = {
    **FEATURE_METHODS,
    lsp.TEXT_DOCUMENT_DID_OPEN: "open_document",
    lsp.TEXT_DOCUMENT_DID_CHANGE: "change_document",
    lsp.TEXT_DOCUMENT_DID_SAVE: "save_document",
    lsp.TEXT_DOCUMENT_DID_CLOSE: "close_document",
}

# Every other request sends the edits waiting to be sent before it is made.
# didChange carries them. The resolve request carries an item that the server
# made from the text it has. didOpen is not one of them: a server that already
# has the document ignores it.
REQUESTS_KEEPING_EDITS = frozenset({
    lsp.TEXT_DOCUMENT_DID_CHANGE,
    lsp.COMPLETION_ITEM_RESOLVE,
})

# Requests that the user waits for. They leave the queue as soon as the
# running event ends, together with the requests queued before them.
REQUESTS_WITHOUT_DELAY = frozenset({
    lsp.TEXT_DOCUMENT_COMPLETION,
    lsp.TEXT_DOCUMENT_SIGNATURE_HELP,
    lsp.TEXT_DOCUMENT_HOVER,
})


def request(req=None, method=None, requires_response=True):
    """Call ``req`` and send its result to the Language services plugin.

    The edits waiting to be sent go first, unless ``method`` is one of
    ``REQUESTS_KEEPING_EDITS``.
    """
    if req is None:
        return functools.partial(
            request, method=method, requires_response=requires_response
        )

    @functools.wraps(req)
    def wrapper(self, *args, **kwargs):
        if not self.completions_available:
            return

        if method not in REQUESTS_KEEPING_EDITS:
            self._flush_document_sync()

        params = req(self, *args, **kwargs)
        if params is not None:
            self.emit_request(method, params, requires_response)

    return wrapper


def handles(method_name):
    """Mark a method as the handler of the responses to ``method_name``."""

    def wrapper(func):
        func._handle = method_name
        return func

    return wrapper


def class_register(cls):
    """Build ``cls.handler_registry`` from the methods marked by ``handles``."""
    cls.handler_registry = {}
    for method_name in dir(cls):
        method = getattr(cls, method_name)
        if hasattr(method, "_handle"):
            cls.handler_registry[method._handle] = method_name

    return cls


def schedule_request(
    req=None, method=None, requires_response=True, cancel_previous=False
):
    """Call function req and then emit its results to the completion server.

    The edits waiting to be sent go first, unless ``method`` is one of
    ``REQUESTS_KEEPING_EDITS``.
    """
    if req is None:
        return functools.partial(
            schedule_request,
            method=method,
            requires_response=requires_response,
            cancel_previous=cancel_previous,
        )

    @functools.wraps(req)
    def wrapper(self, *args, _cancel_previous=False, **kwargs):
        # This runs before the previous request is cancelled. Sending the
        # edits can queue an automatic completion, which a completion asked
        # by the user replaces.
        if (
            self.completions_available
            and method not in REQUESTS_KEEPING_EDITS
        ):
            self._flush_document_sync()

        if _cancel_previous or cancel_previous:
            pending_reqeusts = self._pending_server_requests
            index = next(
                (
                    i
                    for i, item in enumerate(pending_reqeusts)
                    if item[0] == method
                ),
                None,
            )
            if index is not None:
                self._pending_server_requests = (
                    pending_reqeusts[:index] + pending_reqeusts[index + 1 :]
                )

        if not self.completions_available:
            return

        params = req(self, *args, **kwargs)
        if params is not None:
            self._pending_server_requests.append(
                (method, params, requires_response)
            )
            self._start_server_requests_timer(method)

    return wrapper


class LSPHandleError(Exception):
    """Error raised if there is an error handling an LSP response."""


@dataclass
class CompletionSession:
    """A completion list, from its request until the list closes."""

    position: int
    """Cursor position of the last request."""

    word_start: int
    """Position where the completed word starts."""

    automatic: bool
    """Whether typing started the list, not the user asking for it."""

    asked: frozenset[str] | None = None
    """
    Providers asked by the request waiting for its answer. ``None`` is
    every provider.
    """

    items: list[lsp.CompletionItem] | None = None
    """Items of the answers so far. ``None`` until the first answer."""

    incomplete: frozenset[str] = frozenset()
    """Providers whose items change with the text typed after the request."""


@class_register
class LSPMixin:
    # -- LSP constants
    # Timeouts (in milliseconds) to sychronize symbols and folding after
    # linting results arrive, according to the number of lines in the file.
    SYNC_SYMBOLS_AND_FOLDING_TIMEOUTS = {
        # Lines: Timeout
        500: 600,
        1500: 800,
        2500: 1000,
        6500: 1500,
    }

    # Timeout (in milliseconds) to send pending requests to LSP server
    LSP_REQUESTS_DELAY = 50

    # Time without changes (in milliseconds) after which semantic tokens
    # are requested
    SEMANTIC_TOKENS_DELAY_MS = 100

    # Requests whose results describe the document as a whole, so a response
    # is only meaningful while it's the answer to the last request we sent.
    # See _is_outdated_response.
    WHOLE_DOCUMENT_REQUESTS = frozenset({
        lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL,
        lsp.TEXT_DOCUMENT_FOLDING_RANGE,
    })

    # Requests whose handlers read state saved when the request was made.
    # Only the answer to the last one made is handled.
    LAST_REQUEST_ONLY = frozenset({
        lsp.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL,
        lsp.TEXT_DOCUMENT_COMPLETION,
    })

    # -- LSP signals
    #: Signal emitted when a response is received from the completion plugin
    # For now it's only used on tests, but it could be used to track
    # and profile completion diagnostics.
    completions_response_signal = Signal(str, object)

    #: Signal to display object information on the Help plugin
    # str: object's documentation, bool: help was requested with a click,
    # bool: the documentation is markdown
    sig_display_object_info = Signal(str, bool, bool)

    #: Signal only used for tests
    # TODO: Remove it!
    sig_signature_invoked = Signal(object)

    #: Signal emitted when processing code analysis warnings is finished
    sig_process_code_analysis = Signal()

    #: Signal emitted to tell cloned editors that they need to update their
    # code folding.
    sig_update_code_folding = Signal(tuple)

    # Used to start the status spinner in the editor
    sig_start_operation_in_progress = Signal()

    # Used to start the status spinner in the editor
    sig_stop_operation_in_progress = Signal()

    def __init__(self):
        # Request symbols and folding after a pause that didOpen, didChange
        # and diagnostics start.
        # Connecting the timeout signal is performed in document_did_open()
        self._timer_sync_symbols_and_folding = QTimer(self)
        self._timer_sync_symbols_and_folding.setSingleShot(True)
        self.blockCountChanged.connect(
            self.set_sync_symbols_and_folding_timeout)

        # Semantic tokens are requested once the text stops changing.
        self.semantic_tokens_supported = False
        self._semantic_tokens_text = None
        self._semantic_tokens_timer = QTimer(self)
        self._semantic_tokens_timer.setSingleShot(True)
        self._semantic_tokens_timer.setInterval(
            self.SEMANTIC_TOKENS_DELAY_MS
        )
        self._semantic_tokens_timer.timeout.connect(
            self._sync_semantic_tokens
        )

        # LSP requests handling
        # self.textChanged.connect(self._schedule_document_did_change)
        self._pending_server_requests = []
        self._server_requests_timer = QTimer(self)
        self._server_requests_timer.setSingleShot(True)
        self._server_requests_timer.timeout.connect(
            self._process_server_requests)

        self.sig_document_sync_pending.connect(self._increase_text_version)
        self.sig_document_sync.connect(self._handle_document_sync)
        self.new_text_set.connect(self._handle_new_text_set)

        # Runs after a deletion, until the edits stop and every provider is
        # asked for completions.
        self._completion_pause_timer = QTimer(self)
        self._completion_pause_timer.setSingleShot(True)
        self._completion_pause_timer.setInterval(_SYNC_WINDOW_MS)
        self._completion_pause_timer.timeout.connect(
            self._request_completions_after_pause
        )
        self.textChanged.connect(self._restart_completion_pause)

        # Code Folding
        self.code_folding = True
        self.update_folding_thread = QThread(None)
        self.update_folding_thread.finished.connect(
            self._finish_update_folding)

        # Autoformat on save
        self.format_on_save = False
        self.format_eventloop = QEventLoop(None)
        self.format_timer = QTimer(self)
        self.format_timer.setSingleShot(True)
        self.format_timer.timeout.connect(self.format_eventloop.quit)
        self.__cursor_position_before_format = 0

        # Outline explorer
        self.oe_proxy = None

        # Diagnostics
        self.update_diagnostics_thread = QThread(None)
        self.update_diagnostics_thread.run = self.set_errors
        self.update_diagnostics_thread.finished.connect(
            self.finish_code_analysis)
        self._diagnostics = []
        self._block_data_with_diagnostics = []

        self.leading_whitespaces = {}

        # Other attributes
        self.filename = None
        self.file_uri = None
        self.position_encoding = lsp.PositionEncodingKind.Utf16
        self.completions_available = False
        self.save_include_text = True
        self.open_close_notifications = True
        self.sync_mode = lsp.TextDocumentSyncKind.Incremental
        self.will_save_notify = False
        self.will_save_until_notify = False
        self.enable_hover = False
        self.auto_completion_characters = []
        self.resolve_completions_enabled = False
        self.signature_completion_characters = []
        self.go_to_definition_enabled = False
        self.find_references_enabled = False
        self.highlight_enabled = False
        self.formatting_enabled = False
        self.range_formatting_enabled = False
        self.document_symbols_enabled = False
        self.formatting_characters = []
        self._completion_session: CompletionSession | None = None
        self.folding_supported = False
        self._folding_info = None
        self.is_cloned = False
        self.operation_in_progress = False
        self.formatting_in_progress = False
        self.symbols_sync_version = 0
        self.folding_sync_version = 0

        self._text_version = 0

        # Number of requests already sent to the server that are still waiting
        # for a response, per method. Only tracked for WHOLE_DOCUMENT_REQUESTS.
        self._requests_in_flight = {}

        # LanguageServices plugin answering the requests (None means no services)
        self.language_services: LanguageServices | None = None

        # Last future issued per request method. A new request cancels it.
        self._futures: dict[str, DispatcherFuture] = {}

    @property
    def text_version(self):
        """Version of the text in the editor.

        It counts the edits that are waiting to be sent to language services.
        """
        return self._text_version

    def _increase_text_version(self):
        self._text_version += 1

    # ---- Helper private methods
    # -------------------------------------------------------------------------
    def _start_server_requests_timer(self, method):
        """Start the timer that sends the queue, after ``method`` joins it."""
        timer = self._server_requests_timer
        if method in REQUESTS_WITHOUT_DELAY:
            timer.start(0)
        elif not timer.isActive() or timer.interval() > 0:
            timer.start(self.LSP_REQUESTS_DELAY)

    def _process_server_requests(self):
        """Process server requests."""
        # Send pending requests
        for method, params, requires_response in self._pending_server_requests:
            if method in self.WHOLE_DOCUMENT_REQUESTS:
                self._requests_in_flight[method] = (
                    self._requests_in_flight.get(method, 0) + 1
                )
            self.emit_request(method, params, requires_response)

        # Clear pending requests
        self._pending_server_requests = []

    def _is_outdated_response(self, method: str, sync_version: int) -> bool:
        """
        Check if the response for `method` doesn't describe the current text.

        The response is considered outdated if the current text version is
        greater than `sync_version` and there are no pending requests for `method`.

        Parameters
        ----------
        method: str
            LSP method for which the response was received.
        sync_version: int
            Text version for which the request was sent.
        """
        if self._requests_in_flight.get(method, 0) > 0:
            return True

        if any(
            pending[0] == method for pending in self._pending_server_requests
        ):
            return True

        return self.text_version > sync_version

    def _get_edit_range(self, delta: TextDelta) -> lsp.Range:
        """Get the range of text removed in a text change."""
        start = lsp.Position(line=delta.line, character=delta.col)

        if not delta.removed_text:
            return lsp.Range(start=start, end=start)

        return lsp.Range(
            start=start, end=lsp.Position(*delta.get_end_line_col())
        )

    def _handle_document_sync(self, deltas: list[TextDelta]):
        """Send the edits of one sync window to the language services.

        Nothing is sent when the edits leave the text as it was. The
        requests queued before the edits are sent first. Then the semantic
        tokens of the new text are scheduled and automatic completions run.
        """
        deltas = [
            delta
            for delta in deltas
            if delta.inserted_text != delta.removed_text
        ]
        if not deltas:
            # The symbols and folding answers that the text version dropped
            # are asked for again, as after a didChange.
            self._timer_sync_symbols_and_folding.start()
        elif self.sync_mode == lsp.TextDocumentSyncKind.Incremental:
            self.document_did_change(deltas)
        else:
            self.document_did_change(_cancel_previous=True)

        # didChange is not delayed further. The requests queued before it go
        # first so the server receives them in order.
        self._server_requests_timer.stop()
        self._process_server_requests()
        self._semantic_tokens_timer.start()

        self.do_automatic_completions()

    def _handle_new_text_set(self):
        """Handle full document replacement.

        Notifies the LSP server with the full document text so its view stays
        in sync after a programmatic text replacement that bypasses the normal
        incremental-edit path.
        """
        self._discard_document_sync()
        self._text_version += 1
        self.document_did_change(_cancel_previous=True)
        self._semantic_tokens_timer.start()
        self.do_automatic_completions()

    def set_eol_chars(self, text=None, eol_chars=None):
        """Set the EOL characters and resend the document when they change.

        The server holds the text with the previous EOL characters, which
        incremental changes cannot convert.
        """
        previous = self.get_line_separator()
        super().set_eol_chars(text=text, eol_chars=eol_chars)

        if self.get_line_separator() != previous:
            self._text_version += 1
            self.document_did_change()
            self._semantic_tokens_timer.start()

    def _sync_semantic_tokens(self):
        """Ask language services for the semantic tokens of the text.

        Nothing is asked while edits wait to be sent.
        """
        if (
            not self.semantic_tokens_supported
            or not self.completions_available
            or self.is_cloned
            # IPython text is converted for the servers, so its positions
            # are not the ones of the editor.
            or self.is_ipython()
            # Sending the edits that wait starts the timer again.
            or self._has_pending_document_sync()
        ):
            return

        self._semantic_tokens_timer.stop()
        self.request_semantic_tokens()

    @schedule_request(
        method=lsp.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL, cancel_previous=True
    )
    def request_semantic_tokens(self):
        """Request the semantic tokens of the document."""
        self._semantic_tokens_text = self.highlighter.get_text_state()
        return lsp.SemanticTokensParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri)
        )

    @handles(lsp.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL)
    def handle_semantic_tokens(self, response):
        """Color the text with the semantic tokens of a server."""
        self.highlighter.set_semantic_tokens(
            self._semantic_tokens_text,
            None if response is None else response.data,
        )

    def _clear_semantic_tokens(self):
        self._semantic_tokens_timer.stop()
        highlighter = self.highlighter
        if highlighter is not None and not self.is_cloned:
            highlighter.set_semantic_tokens(highlighter.get_text_state(), None)

    # ---- Basic methods
    # -------------------------------------------------------------------------
    @Slot(str, object)
    def handle_response(self, method, params):
        in_flight = self._requests_in_flight.get(method, 0)
        if in_flight:
            self._requests_in_flight[method] = in_flight - 1

        if method in self.handler_registry:
            handler_name = self.handler_registry[method]
            handler = getattr(self, handler_name)
            handler(params)
            # This signal is only used on tests.
            # It could be used to track and profile LSP diagnostics.
            self.completions_response_signal.emit(method, params)

    @property
    def document_uri(self) -> str:
        """``file:`` URI of the edited file."""
        return path_as_uri(self.filename)

    def document_language(self) -> Language | None:
        """Language of the edited file, or ``None`` when Spyder has none."""
        return Language.find(name=self.language)

    def get_document_item(self) -> lsp.TextDocumentItem | None:
        """Text of the editor for the providers that read it.

        It holds the edits waiting to be sent and IPython code as written.
        ``None`` when Spyder has no language for the file.
        """
        language = self.document_language()
        if language is None:
            return None

        return lsp.TextDocumentItem(
            uri=self.document_uri,
            language_id=language.language_id,
            version=self.text_version,
            text=self.get_text_with_eol(),
        )

    def get_document_line(self, line: int) -> str | None:
        """Text of the zero-based ``line``, or ``None`` when it is missing."""
        block = self.document().findBlockByNumber(line)
        return block.text() if block.isValid() else None

    def emit_request(self, method, params, requires_response):
        """Send a request or notification to the Language services plugin.

        A new request cancels the previous in-flight request of the same
        method. Also, it answers each :meth:`handle_response` on the Qt thread.
        """
        plugin = self.language_services
        if plugin is None:
            return

        call = getattr(plugin, PLUGIN_METHODS[method])
        if method == lsp.TEXT_DOCUMENT_DID_OPEN:
            future = call(params, self.document_language())
        elif method == lsp.TEXT_DOCUMENT_COMPLETION:
            session = self._completion_session
            future = call(params, None if session is None else session.asked)
        else:
            future = call(params)

        if not requires_response:
            @AsyncDispatcher.QtSlot
            def on_notification_done(future: DispatcherFuture):
                if future.cancelled():
                    return

                exc = future.exception()
                if exc is not None:
                    self._report_request_error(method, exc)

            future.connect(on_notification_done)
            return

        previous = self._futures.pop(method, None)
        if previous is not None:
            previous.cancel()
        self._futures[method] = future

        @AsyncDispatcher.QtSlot
        def on_response(future: DispatcherFuture):
            # Only handle_response releases the in-flight count, so the paths
            # that skip it (cancellation, errors) must release it themselves or
            # _is_outdated_response stays true forever and symbols/folding stop
            # updating.
            last = self._futures.get(method) is future
            if last:
                del self._futures[method]

            exc = None if future.cancelled() else future.exception()
            if future.cancelled() or exc is not None:
                self._release_in_flight(method)
                if last and method == lsp.TEXT_DOCUMENT_COMPLETION:
                    # No answer comes for the list that waits for one.
                    self._close_completion_session()

                if exc is not None:
                    self._report_request_error(method, exc)

                return

            if method in self.LAST_REQUEST_ONLY and (
                not last
                or any(
                    pending[0] == method
                    for pending in self._pending_server_requests
                )
            ):
                return

            try:
                self.handle_response(method, future.result())
            except RuntimeError:
                # The editor was deleted before the answer arrived.
                return

        future.connect(on_response)

    def _release_in_flight(self, method):
        """
        Drop one tracked in-flight request that did not reach handle_response

        Only WHOLE_DOCUMENT_REQUESTS are tracked.
        """
        in_flight = self._requests_in_flight.get(method, 0)
        if in_flight:
            self._requests_in_flight[method] = in_flight - 1

    def _report_request_error(self, method, exc):
        if isinstance(exc, DocumentNotOpenError):
            # The document was closed while the request was in flight.
            logger.debug("%s for closed document: %s", method, exc)
            return

        raise LSPHandleError(
            f"Error while handling {method} for {self.filename}"
        ) from exc

    def manage_lsp_handle_errors(self, message):
        """
        Actions to take when we get errors while handling LSP responses.
        """
        # Raise exception so that handle response errors can be reported to
        # Github
        raise LSPHandleError(message)

    # ---- Configuration and start/stop
    # -------------------------------------------------------------------------
    def start_completion_services(self):
        """Start completion services for this instance."""
        self.completions_available = True

        # Requests sent to a previous server instance will never be answered.
        self._requests_in_flight.clear()

        logger.debug(
            "Completion services available for {0}{1}".format(
                self.filename, " (cloned editor)" if self.is_cloned else ""
            )
        )

    def register_completion_capabilities(
        self, capabilities: lsp.ServerCapabilities
    ):
        """
        Register completion server capabilities.

        Parameters
        ----------
        capabilities: lsp.ServerCapabilities
            Server capabilities reported during LSP initialization.
        """
        if capabilities is None:
            capabilities = lsp.ServerCapabilities()

        tds = capabilities.text_document_sync
        open_close = False
        sync_kind = lsp.TextDocumentSyncKind.None_
        will_save = False
        will_save_wait_until = False
        save_include_text = False

        if (
            capabilities.position_encoding is not None
            and capabilities.position_encoding != self.position_encoding
        ):
            raise LSPHandleError(
                f"Unsupported position encoding: "
                f"{capabilities.position_encoding}"
            )

        if isinstance(tds, lsp.TextDocumentSyncOptions):
            open_close = tds.open_close or False
            sync_kind = tds.change or lsp.TextDocumentSyncKind.None_
            will_save = tds.will_save or False
            will_save_wait_until = tds.will_save_wait_until or False
            save_opt = tds.save
            if isinstance(save_opt, lsp.SaveOptions):
                save_include_text = save_opt.include_text or False
        elif isinstance(tds, lsp.TextDocumentSyncKind):
            sync_kind = tds

        self.open_close_notifications = open_close
        if sync_kind != lsp.TextDocumentSyncKind.None_:
            self.sync_mode = sync_kind
        self.will_save_notify = will_save
        self.will_save_until_notify = will_save_wait_until
        self.save_include_text = save_include_text
        self.enable_hover = bool(capabilities.hover_provider)
        self.folding_supported = bool(capabilities.folding_range_provider)

        self.semantic_tokens_supported = supports_method(
            capabilities, lsp.TEXT_DOCUMENT_SEMANTIC_TOKENS_FULL
        )
        if self.semantic_tokens_supported:
            self._semantic_tokens_timer.start()
        else:
            self._clear_semantic_tokens()

        cp = capabilities.completion_provider
        self.auto_completion_characters = (
            list(cp.trigger_characters or []) if cp else []
        )
        self.resolve_completions_enabled = bool(cp and cp.resolve_provider)

        shp = capabilities.signature_help_provider
        self.signature_completion_characters = (
            list(shp.trigger_characters or []) if shp else []
        ) + ["="]  # FIXME:

        self.go_to_definition_enabled = bool(capabilities.definition_provider)
        self.find_references_enabled = bool(capabilities.references_provider)
        self.highlight_enabled = bool(
            capabilities.document_highlight_provider
        )
        self.formatting_enabled = bool(
            capabilities.document_formatting_provider
        )
        self.range_formatting_enabled = bool(
            capabilities.document_range_formatting_provider
        )
        self.document_symbols_enabled = bool(
            capabilities.document_symbol_provider
        )

        otf = capabilities.document_on_type_formatting_provider
        if otf:
            self.formatting_characters.append(otf.first_trigger_character)
            self.formatting_characters += list(
                otf.more_trigger_character or []
            )

        if self.formatting_enabled:
            self.sig_refresh_formatting.emit()

        self.completions_available = True

    def stop_completion_services(self):
        logger.debug("Stopping completion services for %s" % self.filename)
        self.completions_available = False
        self._clear_semantic_tokens()

        # Requests that were not answered before stopping the server won't be
        # answered at all.
        self._requests_in_flight.clear()
        self._cancel_pending_futures()

    def _cancel_pending_futures(self):
        for future in self._futures.values():
            future.cancel()

        self._futures.clear()

    @request(method=lsp.TEXT_DOCUMENT_DID_OPEN, requires_response=False)
    def document_did_open(self):
        """Send textDocument/didOpen request to the server."""

        # We need to be sure that this signal is disconnected before trying to
        # connect it below.
        # Note: It can already be connected when the user requires a server
        # restart or when the server failed to start.
        # Fixes spyder-ide/spyder#20679
        try:
            self._timer_sync_symbols_and_folding.timeout.disconnect()
        except (TypeError, RuntimeError):
            pass

        # The connect is performed here instead of in __init__() because
        # notify_close() may have been called (which disconnects the signal).
        # Qt.UniqueConnection is used to avoid duplicate signal-slot
        # connections (just in case).
        #
        # Note: PyQt5 throws if the signal is not unique (= already connected).
        # It is an error if this happens because as per LSP specification
        # `didOpen` “must not be sent more than once without a corresponding
        # close notification send before”.
        self._timer_sync_symbols_and_folding.timeout.connect(
            self.sync_symbols_and_folding, Qt.UniqueConnection
        )

        text = self.get_text_with_eol()
        # TODO: LSP now supports IPython, update this workaround when
        #       using a language server that also supports it.
        if self.is_ipython():
            # Send valid python text to LSP as it doesn't support IPython
            text = ipython_to_python(text)

        language = self.document_language()
        if language is None:
            return None

        self._semantic_tokens_timer.start()
        self._timer_sync_symbols_and_folding.start()

        return lsp.DidOpenTextDocumentParams(
            text_document=lsp.TextDocumentItem(
                uri=self.document_uri,
                language_id=language.language_id,
                version=self.text_version,
                text=text,
            )
        )

    # ---- Symbols
    # -------------------------------------------------------------------------
    @schedule_request(
        method=lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL, cancel_previous=True
    )
    def request_symbols(self):
        """Request document symbols."""
        if not self.document_symbols_enabled:
            return

        if self.oe_proxy is not None:
            self.oe_proxy.emit_request_in_progress()
        self.symbols_sync_version = self.text_version
        return lsp.DocumentSymbolParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri)
        )

    @handles(lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL)
    def process_symbols(self, params):
        """Handle symbols response."""
        if self._is_outdated_response(
            lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL, self.symbols_sync_version
        ):
            # Ignore outdated response
            return
        try:
            symbols = params or []
            self._update_classfuncdropdown(symbols)

            if self.oe_proxy is not None:
                self.oe_proxy.update_outline_info(symbols)
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing symbols")

    def _update_classfuncdropdown(self, symbols):
        """Update class/function dropdown."""
        symbols = [] if symbols is None else symbols

        if self.classfuncdropdown.isVisible():
            self.classfuncdropdown.update_data(symbols)
        else:
            self.classfuncdropdown.set_data(symbols)

    # ---- Linting and didChange
    # -------------------------------------------------------------------------
    @schedule_request(
        method=lsp.TEXT_DOCUMENT_DID_CHANGE,
        requires_response=False,
    )
    def document_did_change(
        self, deltas: list[TextDelta] | None = None
    ):
        """Send textDocument/didChange request to the server.

        The symbols and folding of the new text are asked for after a pause.
        """
        # Cancel formatting
        self.formatting_in_progress = False

        # Diagnostics that did not change are not published again, so they
        # cannot be what starts this pause.
        self._timer_sync_symbols_and_folding.start()

        # Don't send request for cloned editors because it's not necessary.
        # The original file should send the request.
        if not self.completions_available or self.is_cloned:
            return

        is_ipython = self.is_ipython()
        linesep = self.get_line_separator()

        if deltas:
            content_changes = [
                lsp.TextDocumentContentChangePartial(
                    range=self._get_edit_range(delta),
                    text=self._text_for_server(
                        str(delta.inserted_text).replace("\n", linesep),
                        is_ipython,
                    ),
                )
                for delta in deltas
            ]
        else:
            # The whole text holds the edits waiting to be sent.
            self._discard_document_sync()
            content_changes = [
                lsp.TextDocumentContentChangeWholeDocument(
                    text=self._text_for_server(
                        self.get_text_with_eol(), is_ipython
                    )
                )
            ]

        return lsp.DidChangeTextDocumentParams(
            text_document=lsp.VersionedTextDocumentIdentifier(
                uri=self.document_uri, version=self.text_version
            ),
            content_changes=content_changes,
        )

    def _text_for_server(self, text: str, is_ipython: bool) -> str:
        """Convert text to what the server expects to receive."""
        # TODO: LSP now supports IPython, update this workaround when
        #       using a language server that also supports it.
        return ipython_to_python(text) if is_ipython else text

    @handles(lsp.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
    def process_diagnostics(self, params):
        """Handle linting response."""
        # Symbols and folding are asked for once the diagnostics stop
        # arriving for a while.
        self._timer_sync_symbols_and_folding.start()

        # Process results (runs in a thread)
        self.process_code_analysis(params or [])

    def set_sync_symbols_and_folding_timeout(self):
        """
        Set timeout to sync symbols and folding according to the file
        size.
        """
        current_lines = self.get_line_count()
        timeout = None

        for lines in self.SYNC_SYMBOLS_AND_FOLDING_TIMEOUTS.keys():
            if (current_lines // lines) == 0:
                timeout = self.SYNC_SYMBOLS_AND_FOLDING_TIMEOUTS[lines]
                break

        if not timeout:
            timeouts = self.SYNC_SYMBOLS_AND_FOLDING_TIMEOUTS.values()
            timeout = list(timeouts)[-1]

        # Add a random number so that several files are not synced at the same
        # time.
        self._timer_sync_symbols_and_folding.setInterval(
            timeout + random.randint(-100, 100)
        )

    def sync_symbols_and_folding(self):
        """
        Synchronize symbols and folding after linting results arrive.
        """
        if self.text_version > self.folding_sync_version:
            self.request_folding()

        if self.text_version > self.symbols_sync_version:
            self.request_symbols()

    def process_code_analysis(self, diagnostics):
        """Process code analysis results in a thread."""
        # Providers answer one after the other, so a pass may still be
        # running. Starting the thread again would be a no-op and the running
        # pass would restore markers the cleanup below removes.
        if self.update_diagnostics_thread.isRunning():
            self.update_diagnostics_thread.wait()

        self.cleanup_code_analysis()
        self._diagnostics = diagnostics

        # Process diagnostics in a thread to improve performance.
        self.update_diagnostics_thread.start()

    def mark_diagnostics_again(self):
        """Mark the current diagnostics on lines whose text was replaced.

        Replaced lines lose their marks, and servers do not publish
        diagnostics again when they did not change.
        """
        if self._diagnostics:
            self.process_code_analysis(self._diagnostics)

    def cleanup_code_analysis(self):
        """Remove all code analysis markers"""
        self.setUpdatesEnabled(False)
        self.clear_extra_selections("code_analysis_highlight")
        self.clear_extra_selections("code_analysis_underline")
        for data in self._block_data_with_diagnostics:
            data.code_analysis = []
        self._block_data_with_diagnostics = []

        self.setUpdatesEnabled(True)
        # When the new code analysis results are empty, it is necessary
        # to update manually the scrollflag and linenumber areas (otherwise,
        # the old flags will still be displayed):
        self.sig_flags_changed.emit()
        self.linenumberarea.update()

    def set_errors(self):
        """Set errors and warnings in the line number area."""
        try:
            self._process_code_analysis(underline=False)
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing linting")

    def underline_errors(self):
        """Underline errors and warnings."""
        try:
            # Clear current selections before painting the new ones.
            # This prevents accumulating them when moving around in or editing
            # the file, which generated a memory leakage and sluggishness
            # after some time.
            self.clear_extra_selections("code_analysis_underline")
            self._process_code_analysis(underline=True)
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing linting")

    def finish_code_analysis(self):
        """Finish processing code analysis results."""
        self.linenumberarea.update()
        self._fade_unnecessary_code()
        if self.underline_errors_enabled:
            self.underline_errors()
        self.sig_process_code_analysis.emit()
        self.sig_flags_changed.emit()

    def _fade_unnecessary_code(self):
        """Fade the code that servers report as unreachable or unused."""
        if self.highlighter is None:
            return

        document = self.document()

        def get_position(position):
            block = document.findBlockByNumber(position.line)
            if not block.isValid():
                return document.characterCount() - 1
            return block.position() + min(
                position.character, block.length() - 1
            )

        ranges = []
        for diagnostic in self._diagnostics:
            if lsp.DiagnosticTag.Unnecessary not in (diagnostic.tags or ()):
                continue

            start = diagnostic.range.start
            text = document.findBlockByNumber(start.line).text()
            if not self._is_analysis_ignored(text):
                ranges.append(
                    (get_position(start), get_position(diagnostic.range.end))
                )

        self.highlighter.set_faded_ranges(ranges)

    def _is_analysis_ignored(self, text):
        """Whether a comment in a line of text hides its diagnostics."""
        # This one works for any programming language
        if "analysis:ignore" in text:
            return True

        # Python linters honor noqa comments themselves. Type checkers do
        # not, so the editor keeps skipping those lines.
        return (
            self.language == "Python"
            and NOQA_INLINE_REGEXP.search(text) is not None
        )

    def errors_present(self):
        """
        Return True if there are errors or warnings present in the file.
        """
        return bool(len(self._diagnostics))

    def _process_code_analysis(self, underline):
        """
        Process all code analysis results.

        Parameters
        ----------
        underline: bool
            Determines if errors and warnings are going to be set in
            the line number area or underlined. It's better to separate
            these two processes for perfomance reasons. That's because
            setting errors can be done in a thread whereas underlining
            them can't.
        """
        document = self.document()
        if underline:
            first_block, last_block = self.get_buffer_block_numbers()

        for diagnostic in self._diagnostics:
            if underline and not (
                diagnostic.range.start.line <= last_block
                and diagnostic.range.end.line >= first_block
            ):
                continue

            message = diagnostic.message
            if self.is_ipython() and (
                message == "undefined name 'get_ipython'"
            ):
                # get_ipython is defined in IPython files
                continue

            source = diagnostic.source or ""
            msg_range = diagnostic.range
            start_pos = msg_range.start
            end_pos = msg_range.end
            code = diagnostic.code or "E"
            severity = (
                diagnostic.severity
                if diagnostic.severity is not None
                else lsp.DiagnosticSeverity.Error
            )

            block = document.findBlockByNumber(start_pos.line)

            # Servers may place a diagnostic one line past the last one, which
            # yields an invalid block. setUserData on it attaches nothing but
            # still hands the data to C++ under PySide, so the data and the
            # editor it references are never freed.
            if not block.isValid():
                continue

            if self._is_analysis_ignored(block.text()):
                continue

            data = block.userData()
            if not data:
                data = BlockUserData(self)

            if underline:
                error = severity == lsp.DiagnosticSeverity.Error
                color = self.error_color if error else self.warning_color
                color = QColor(color)
                color.setAlpha(255)
                block.color = color

                data.selection_start = start_pos
                data.selection_end = end_pos

                # Hints about unnecessary code are only shown faded.
                if (
                    severity == lsp.DiagnosticSeverity.Hint
                    and lsp.DiagnosticTag.Unnecessary
                    in (diagnostic.tags or ())
                ):
                    continue

                self.highlight_selection(
                    "code_analysis_underline",
                    data._selection(),
                    underline_color=block.color,
                )
            else:
                # Don't append messages to data for cloned editors to avoid
                # showing them twice or more times on hover.
                # Fixes spyder-ide/spyder#15618
                if not self.is_cloned:
                    if not data.code_analysis:
                        self._block_data_with_diagnostics.append(data)
                    data.code_analysis.append(
                        (source, code, severity, message)
                    )
                block.setUserData(data)

    # ---- Completion
    # -------------------------------------------------------------------------
    def insert_completion(self, completion, completion_position):
        """Insert an accepted completion as one undo step of its own.

        The keys typed before it do not start an automatic completion.
        """
        self._last_pressed_key = None
        self._last_key_pressed_text = ""
        with self.single_edit_block():
            super().insert_completion(completion, completion_position)

    @schedule_request(
        method=lsp.TEXT_DOCUMENT_COMPLETION, cancel_previous=True
    )
    def do_completion(self, automatic=False):
        """Ask every provider for the completions at the cursor.

        The list they give replaces the one that is open.
        """
        self._completion_pause_timer.stop()
        position = self.textCursor().position()
        word_start, _ = self._get_completion_word_start()
        self._completion_session = CompletionSession(
            position=position, word_start=word_start, automatic=automatic
        )
        current_word = self.get_current_word(
            completion=True, valid_python_variable=False
        )

        return self._get_completion_params(
            lsp.CompletionTriggerKind.TriggerCharacter
            if automatic and current_word == ""
            else lsp.CompletionTriggerKind.Invoked
        )

    @schedule_request(
        method=lsp.TEXT_DOCUMENT_COMPLETION, cancel_previous=True
    )
    def _request_incomplete_completions(self):
        """Ask the providers with an incomplete list for their items here.

        Typing starts this request, so it is automatic.
        """
        session = self._completion_session
        session.position = self.textCursor().position()
        session.asked = session.incomplete
        session.automatic = True

        return self._get_completion_params(
            lsp.CompletionTriggerKind.TriggerForIncompleteCompletions
        )

    def _get_cursor_position(self) -> lsp.Position:
        cursor = self.textCursor()
        # The column of a cursor starts again in each row of a wrapped line.
        return lsp.Position(
            line=cursor.blockNumber(), character=cursor.positionInBlock()
        )

    def _get_completion_params(self, trigger_kind):
        return lsp.CompletionParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri),
            position=self._get_cursor_position(),
            context=lsp.CompletionContext(trigger_kind=trigger_kind),
        )

    def _get_completion_word_start(self) -> tuple[int, bool]:
        """Return where the word at the cursor starts and if there is one.

        Without a word the start is the cursor position.
        """
        under_cursor = self.get_current_word_and_position(completion=True)
        if under_cursor is None:
            return self.textCursor().position(), False

        return under_cursor[1], True

    def _refresh_completion_session(self) -> bool:
        """Ask again for the completions that the open list is missing.

        The list is only filtered while the cursor stays in its word, at or
        after the position of its request. Then the providers with an
        incomplete list are the only ones asked again. The list is closed
        when the cursor left the word.

        A deletion before the position of the request hides the list. Every
        provider is asked again once a sync window passes with no edit.

        The list is also filtered here, for the edits that did not pass
        through its key events.

        Returns
        -------
        bool
            Whether a list is open or waiting for its answer.
        """
        session = self._completion_session
        if session is None:
            return False

        word_start, has_word = self._get_completion_word_start()
        if word_start != session.word_start:
            self._close_completion_session()
            return False

        if (
            self.textCursor().position() < session.position
            or self._completion_pause_timer.isActive()
        ):
            if not has_word:
                self._close_completion_session()
                return False

            self._wait_for_pause_to_request_completions()
            self.completion_widget.hide()
            return True

        if not self.completion_widget.isHidden():
            self.completion_widget.update_current()
            if self._completion_session is None:
                # Nothing of the list fits the word.
                return False

        if session.items is not None and session.incomplete:
            self._request_incomplete_completions()

        return True

    def _wait_for_pause_to_request_completions(self):
        """Ask every provider once a sync window passes with no edit.

        The wait that is already running is kept.
        """
        if not self._completion_pause_timer.isActive():
            self._completion_pause_timer.start()

    def _restart_completion_pause(self):
        """Start the running wait for a pause again, for a new edit."""
        if self._completion_pause_timer.isActive():
            self._completion_pause_timer.start()

    def _request_completions_after_pause(self):
        """Ask every provider for the word at the cursor.

        The session ends when the cursor left its word. Without a session
        the completions are the automatic ones that a deletion delayed.
        Typing starts this request, so it is automatic.
        """
        session = self._completion_session
        if session is None:
            self.do_automatic_completions(after_pause=True)
            return

        word_start, has_word = self._get_completion_word_start()
        if not has_word or word_start != session.word_start:
            self._close_completion_session()
            return

        self.do_completion(automatic=True)

    def _close_completion_session(self):
        self._completion_session = None
        self._completion_pause_timer.stop()
        if not self.completion_widget.isHidden():
            self.completion_widget.hide()

    def _handle_completion_list_hidden(self):
        """End the completion session, unless it is asked again."""
        session = self._completion_session
        if session is None:
            return

        word_start, has_word = self._get_completion_word_start()
        if (
            has_word
            and word_start == session.word_start
            and self.textCursor().position() < session.position
        ):
            # A deletion moved the cursor before the position of the
            # request.
            self._wait_for_pause_to_request_completions()
            return

        self._completion_session = None
        self._completion_pause_timer.stop()

    @handles(lsp.TEXT_DOCUMENT_COMPLETION)
    def process_completion(self, result):
        """Show the completions of ``result`` in the list of the session.

        The items of the providers that were asked replace the ones those
        providers gave before.
        """
        session = self._completion_session
        if session is None:
            return

        word_start, _ = self._get_completion_word_start()
        if word_start != session.word_start:
            self._close_completion_session()
            return

        if (
            self.textCursor().position() < session.position
            or self._completion_pause_timer.isActive()
        ):
            # The answer is for the text before a deletion.
            self._wait_for_pause_to_request_completions()
            return

        asked, session.asked = session.asked, None
        if asked is None:
            kept = []
            session.incomplete = (
                frozenset() if result is None else result.incomplete_providers
            )
        elif result is None:
            # No incomplete provider answered, so the list stays.
            return
        else:
            kept = [
                item
                for item in session.items
                if not (
                    isinstance(item.data, dict)
                    and item.data.get("provider") in asked
                )
            ]
            session.incomplete = (
                session.incomplete - asked
            ) | result.incomplete_providers

        start_cursor = self.textCursor()
        start_cursor.movePosition(QTextCursor.StartOfBlock)
        line_text = self.get_text(start_cursor.position(), "eol")
        leading_whitespace = self.compute_whitespace(line_text)
        indentation_whitespace = " " * leading_whitespace
        eol_char = self.get_line_separator()

        try:
            new_items = [
                c
                for c in (() if result is None else result.items)
                if c.insert_text
                or c.label
                or (c.text_edit and c.text_edit.new_text)
            ]
            completions = kept + new_items

            prefix = self.get_current_word(
                completion=True, valid_python_variable=False
            )

            if (
                len(completions) == 1
                and (completions[0].insert_text or completions[0].label)
                == prefix
                and not (
                    completions[0].text_edit
                    and completions[0].text_edit.new_text
                )
            ):
                completions.pop()
                new_items = []

            replace_end = self.textCursor().position()
            under_cursor = self.get_current_word_and_position(completion=True)
            if under_cursor:
                word, replace_start = under_cursor
            else:
                word = ""
                replace_start = replace_end
            first_letter = ""
            if len(word) > 0:
                first_letter = word[0]

            def sort_key(completion):
                te = completion.text_edit
                if te is not None:
                    text_insertion = te.new_text
                else:
                    text_insertion = completion.insert_text or completion.label

                first_insert_letter = (
                    text_insertion[0] if text_insertion else ""
                )
                case_mismatch = (
                    first_letter.isupper() and first_insert_letter.islower()
                ) or (first_letter.islower() and first_insert_letter.isupper())

                # False < True, so case matches go first
                return (case_mismatch, completion.sort_text or "")

            # Allow for textEdit completions to be filtered by Spyder
            # if on-the-fly completions are disabled, only if the
            # textEdit range matches the word under the cursor.
            for completion in new_items:
                te = completion.text_edit
                if te is not None:
                    c_range = te.range
                    c_replace_start = (
                        self.get_position_line_number(
                            c_range.start.line, c_range.start.character
                        )
                    )
                    c_replace_end = (
                        self.get_position_line_number(
                            c_range.end.line, c_range.end.character
                        )
                    )

                    if (
                        c_replace_start == replace_start
                        and c_replace_end == replace_end
                    ):
                        insert_text = te.new_text
                        completion.filter_text = insert_text
                        completion.insert_text = insert_text
                        completion.text_edit = None

                insert_text = completion.insert_text
                if insert_text:
                    insert_text_lines = insert_text.splitlines()
                    reindented_text = [insert_text_lines[0]]
                    for insert_line in insert_text_lines[1:]:
                        insert_line = indentation_whitespace + insert_line
                        reindented_text.append(insert_line)
                    reindented_text = eol_char.join(reindented_text)
                    completion.insert_text = reindented_text

            # A provider asked again can repeat a label of another one.
            completion_list = []
            labels = set()
            for completion in sorted(completions, key=sort_key):
                label = completion.label.strip()
                if label not in labels:
                    labels.add(label)
                    completion_list.append(completion)

            session.items = completion_list
            # An answer to the providers asked again refreshes the open list.
            self.completion_widget.show_list(
                completion_list,
                session.position,
                session.automatic,
                keep_selection=asked is not None,
            )
            if self.completion_widget.isHidden():
                self._completion_session = None
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing completions")

    @schedule_request(
        method=lsp.COMPLETION_ITEM_RESOLVE, cancel_previous=True
    )
    def resolve_completion_item(self, item):
        return item

    @handles(lsp.COMPLETION_ITEM_RESOLVE)
    def handle_completion_item_resolution(self, response):
        try:
            if not response:
                return

            self.completion_widget.augment_completion_info(response)
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors(
                "Error when handling completion item resolution"
            )

    # ---- Signature Hints
    # -------------------------------------------------------------------------
    @schedule_request(
        method=lsp.TEXT_DOCUMENT_SIGNATURE_HELP, cancel_previous=True
    )
    def request_signature(self):
        """Ask for signature."""
        return lsp.SignatureHelpParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri),
            position=self._get_cursor_position(),
        )

    @handles(lsp.TEXT_DOCUMENT_SIGNATURE_HELP)
    def process_signatures(self, response):
        """Handle signature response."""
        try:
            if response is None or not response.signatures:
                return

            active = response.active_signature or 0
            sig = response.signatures[active]

            doc = sig.documentation
            is_markdown = False
            if isinstance(doc, lsp.MarkupContent):
                documentation = doc.value
                is_markdown = doc.kind == lsp.MarkupKind.Markdown
            else:
                documentation = doc or ""

            # The language server returns encoded text with spaces defined as
            # `\xa0`
            documentation = documentation.replace("\xa0", " ")

            # Enable parsing signature's active parameter if available
            # while allowing to show calltip for signatures without parameters.
            # See spyder-ide/spyder#21660
            parameter = None
            if response.active_parameter is not None:
                parameter_idx = response.active_parameter
                parameters = sig.parameters or []
                if 0 <= parameter_idx < len(parameters):
                    label = parameters[parameter_idx].label
                    if isinstance(label, tuple):
                        parameter = sig.label[label[0]:label[1]]
                    else:
                        parameter = label

            self.sig_signature_invoked.emit(response)

            # This method is part of spyder/widgets/mixins
            self.show_calltip(
                signature=sig.label,
                parameter=parameter,
                language=self.language,
                documentation=documentation,
                is_markdown=is_markdown,
            )
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing signature")

    # ---- Hover/Cursor
    # -------------------------------------------------------------------------
    @schedule_request(method=lsp.TEXT_DOCUMENT_HOVER)
    def request_hover(self, line, col, offset, show_hint=True, clicked=True):
        """Request hover information."""
        self._show_hint = show_hint
        self._request_hover_clicked = clicked
        return lsp.HoverParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri),
            position=lsp.Position(line=line, character=col),
        )

    @staticmethod
    def get_hover_content(hover: lsp.Hover | None) -> tuple[str, bool]:
        """
        Text of an LSP hover answer and whether it is markdown.

        Bare strings and language-tagged ``MarkedString`` entries are
        markdown per the LSP spec. The kind decides for ``MarkupContent``.
        """
        if hover is None:
            return "", False

        raw = hover.contents
        entries = raw if isinstance(raw, (list, tuple)) else [raw]
        parts = []
        is_markdown = False
        for entry in entries:
            if isinstance(entry, lsp.MarkupContent):
                parts.append(entry.value)
                is_markdown |= entry.kind == lsp.MarkupKind.Markdown
            elif isinstance(entry, lsp.MarkedStringWithLanguage):
                parts.append(f"```{entry.language}\n{entry.value}\n```")
                is_markdown = True
            else:
                parts.append(str(entry))
                is_markdown = True

        return "\n\n".join(part for part in parts if part), is_markdown

    @handles(lsp.TEXT_DOCUMENT_HOVER)
    def handle_hover_response(self, hover):
        """Handle hover response."""
        if running_under_pytest():
            from unittest.mock import Mock

            # On some tests this is returning a Mock
            if isinstance(hover, Mock):
                return

        try:
            content, is_markdown = self.get_hover_content(hover)

            # Emit this signal before the check for no content below so that
            # the Help pane is updated as expected, even if it was not possible
            # to retrieve content (in that case we'll show the "No
            # documentation available" message)
            self.sig_display_object_info.emit(
                content, self._request_hover_clicked, is_markdown
            )

            # Don't display hover if there's no content to display.
            if not content:
                return

            if content is not None and self._show_hint and self._last_point:
                # This is located in spyder/widgets/mixins.py
                word = self._last_hover_word

                # Replace non-breaking spaces for real ones.
                content = content.replace("\xa0", " ")

                # Show hover
                self.show_hint(
                    content,
                    inspect_word=word,
                    at_point=self._last_point,
                    vertical_position='top',
                    as_hover=True,
                    is_markdown=is_markdown,
                )

                self._last_point = None
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing hover")

    # ---- Go To Definition
    # -------------------------------------------------------------------------
    @Slot()
    @schedule_request(method=lsp.TEXT_DOCUMENT_DEFINITION)
    def go_to_definition_from_cursor(self, cursor=None):
        """Go to definition from cursor instance (QTextCursor)."""
        if not self.go_to_definition_enabled or self.in_comment_or_string():
            return

        if cursor is None:
            cursor = self.textCursor()

        text = str(cursor.selectedText())

        if len(text) == 0:
            cursor.select(QTextCursor.WordUnderCursor)
            text = str(cursor.selectedText())

        if text is not None:
            return lsp.DefinitionParams(
                text_document=lsp.TextDocumentIdentifier(
                    uri=self.document_uri
                ),
                position=self._get_cursor_position(),
            )

    @handles(lsp.TEXT_DOCUMENT_DEFINITION)
    def handle_go_to_definition(self, position):
        """Handle go to definition response (first location wins)."""
        try:
            if isinstance(position, list):
                position = position[0] if position else None

            if position is not None:
                if isinstance(position, lsp.Location):
                    uri = position.uri
                    start = position.range.start
                elif isinstance(position, lsp.LocationLink):
                    uri = position.target_uri
                    start = position.target_range.start
                else:
                    return

                file_path = uri_as_path(uri)
                if self.filename == file_path:
                    self.go_to_line(
                        start.line + 1, start.character, None, word=None
                    )
                else:
                    self.go_to_definition.emit(
                        file_path, start.line + 1, start.character
                    )
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors(
                "Error when processing go to definition"
            )

    # ---- Document/Selection formatting
    # -------------------------------------------------------------------------
    def format_document_or_range(self):
        """Format current document or selected text."""
        if self.has_selected_text() and self.range_formatting_enabled:
            self.format_document_range()
        else:
            self.format_document()

    @schedule_request(method=lsp.TEXT_DOCUMENT_FORMATTING)
    def format_document(self):
        """Format current document."""
        self.__cursor_position_before_format = self.textCursor().position()

        if not self.formatting_enabled:
            return
        if self.formatting_in_progress:
            # Already waiting for a formatting
            return

        params = lsp.DocumentFormattingParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri),
            options=self._formatting_options(),
        )

        # Sets the document into read-only and updates its corresponding
        # tab name to display the filename into parenthesis
        self.setReadOnly(True)
        self.document().setModified(True)
        self.sig_start_operation_in_progress.emit()
        self.operation_in_progress = True
        self.formatting_in_progress = True

        return params

    def _formatting_options(self) -> lsp.FormattingOptions:
        using_spaces = self.indent_chars != "\t"
        tab_size = (
            len(self.indent_chars)
            if using_spaces
            else self.tab_stop_width_spaces
        )

        return lsp.FormattingOptions(
            tab_size=tab_size,
            insert_spaces=using_spaces,
            trim_trailing_whitespace=self.remove_trailing_spaces,
            insert_final_newline=self.add_newline,
            trim_final_newlines=self.remove_trailing_newlines,
        )

    @schedule_request(method=lsp.TEXT_DOCUMENT_RANGE_FORMATTING)
    def format_document_range(self):
        """Format selected text."""
        self.__cursor_position_before_format = self.textCursor().position()

        if not self.range_formatting_enabled or not self.has_selected_text():
            return
        if self.formatting_in_progress:
            # Already waiting for a formatting
            return

        start, end = self.get_selection_start_end()
        start_line, start_col = start
        end_line, end_col = end

        # Remove empty trailing newline from multiline selection
        if end_line > start_line and end_col == 0:
            end_line -= 1

        params = lsp.DocumentRangeFormattingParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri),
            range=lsp.Range(
                start=lsp.Position(line=start_line, character=start_col),
                end=lsp.Position(line=end_line, character=end_col),
            ),
            options=self._formatting_options(),
        )

        # Sets the document into read-only and updates its corresponding
        # tab name to display the filename into parenthesis
        self.setReadOnly(True)
        self.document().setModified(True)
        self.sig_start_operation_in_progress.emit()
        self.operation_in_progress = True
        self.formatting_in_progress = True

        return params

    @handles(lsp.TEXT_DOCUMENT_FORMATTING)
    def handle_document_formatting(self, edits):
        """Handle document formatting response."""
        try:
            if self.formatting_in_progress:
                self._apply_document_edits(edits)
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors(
                "Error when processing document formatting"
            )
        finally:
            # Remove read-only parenthesis and highlight document modification
            self.setReadOnly(False)
            self.document().setModified(False)
            self.document().setModified(True)
            self.sig_stop_operation_in_progress.emit()
            self.operation_in_progress = False
            self.formatting_in_progress = False

    @handles(lsp.TEXT_DOCUMENT_RANGE_FORMATTING)
    def handle_document_range_formatting(self, edits):
        """Handle document range formatting response."""
        try:
            if self.formatting_in_progress:
                self._apply_document_edits(edits)
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors(
                "Error when processing document selection formatting"
            )
        finally:
            # Remove read-only parenthesis and highlight document modification
            self.setReadOnly(False)
            self.document().setModified(False)
            self.document().setModified(True)
            self.sig_stop_operation_in_progress.emit()
            self.operation_in_progress = False
            self.formatting_in_progress = False

    def _apply_document_edits(self, edits):
        """Apply the ``lsp.TextEdit`` list ``edits`` to the document in place.

        As LSP requires, every range refers to the text before the edits and
        inserts at one position keep their order. A position past its line
        or past the text stands for the end of it. The edits are one undo
        step. The breakpoints and the cursor position are restored
        afterwards.

        Raises
        ------
        ValueError
            If two ranges overlap or a range ends before it starts. The
            document is then left unchanged.
        """
        if not edits:
            return

        document = self.document()
        text_end = document.characterCount() - 1

        # LSP characters and Qt positions both count UTF-16 code units.
        def get_offset(position):
            if position.line >= document.blockCount():
                return text_end

            block = document.findBlockByNumber(position.line)
            return block.position() + min(
                position.character, block.length() - 1
            )

        # From the last range to the first, so the offsets of the edits not
        # yet applied stay valid. For one start, a replacement comes before
        # the inserts, and later inserts before earlier ones.
        ranges = sorted(
            (
                (
                    get_offset(edit.range.start),
                    get_offset(edit.range.end),
                    index,
                    edit.new_text,
                )
                for index, edit in enumerate(edits)
            ),
            reverse=True,
        )

        tail = text_end
        for start, end, _index, _new_text in ranges:
            if start > end:
                raise ValueError(
                    f"A formatting edit ends before it starts: {edits}"
                )
            if end > tail:
                raise ValueError(
                    f"Formatting edits with overlapping ranges: {edits}"
                )
            tail = start

        # Save breakpoints here to restore them after the edits
        # Fixes spyder-ide/spyder#16549
        if getattr(self, "breakpoints_manager", False):
            breakpoints = self.breakpoints_manager.get_breakpoints()
        else:
            breakpoints = None

        # No Qt edit block around the loop: Qt would report all the edits as
        # one change spanning from the first to the last.
        cursor = QTextCursor(document)
        with self.single_edit_block():
            for start, end, _index, new_text in ranges:
                eol = sourcecode.get_eol_chars(new_text)
                if eol is not None and eol != "\n":
                    new_text = new_text.replace(eol, "\n")

                cursor.setPosition(start)
                cursor.setPosition(end, QTextCursor.KeepAnchor)
                cursor.insertText(new_text)

        # Restore breakpoints
        if breakpoints:
            self.breakpoints_manager.set_breakpoints(breakpoints)

        self.mark_diagnostics_again()

        # Restore previous cursor position and center it.
        # Fixes spyder-ide/spyder#19958
        # Use QTextCursor.(position | setPosition) to restore the cursor
        # position to be able to do it with any wrap mode.
        # Fixes spyder-ide/spyder#20852
        if self.__cursor_position_before_format:
            self.moveCursor(QTextCursor.Start)
            cursor = self.textCursor()
            cursor.setPosition(self.__cursor_position_before_format)
            self.setTextCursor(cursor)
            self.centerCursor()

    # ---- Code folding
    # -------------------------------------------------------------------------
    def compute_whitespace(self, line):
        tab_size = self.tab_stop_width_spaces
        whitespace_regex = re.compile(r"(\s+).*")
        whitespace_match = whitespace_regex.match(line)
        total_whitespace = 0
        if whitespace_match is not None:
            whitespace_chars = whitespace_match.group(1)
            whitespace_chars = whitespace_chars.replace("\t", tab_size * " ")
            total_whitespace = len(whitespace_chars)
        return total_whitespace

    def update_whitespace_count(self, line, column):
        self.leading_whitespaces = {}
        lines = self.lines()
        for i, text in enumerate(lines):
            total_whitespace = self.compute_whitespace(text)
            self.leading_whitespaces[i] = total_whitespace

    def cleanup_folding(self):
        """Cleanup folding pane."""
        self._folding_info = None
        self.folding_panel.folding_regions = {}

    @schedule_request(
        method=lsp.TEXT_DOCUMENT_FOLDING_RANGE, cancel_previous=True
    )
    def request_folding(self):
        """Request folding."""
        if not self.folding_supported or not self.code_folding:
            return

        self.folding_sync_version = self.text_version

        return lsp.FoldingRangeParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri)
        )

    @handles(lsp.TEXT_DOCUMENT_FOLDING_RANGE)
    def handle_folding_range(self, response):
        """Handle folding response."""
        if self._is_outdated_response(
            lsp.TEXT_DOCUMENT_FOLDING_RANGE, self.folding_sync_version
        ):
            return

        ranges = response or []
        if not ranges:
            return

        # Starting the thread again while it runs would be a no-op and these
        # ranges would be lost.
        if self.update_folding_thread.isRunning():
            self.update_folding_thread.wait()

        # Update folding info in a thread
        self.update_folding_thread.run = functools.partial(
            self._update_folding_info, ranges)
        self.update_folding_thread.start()

    def _update_folding_info(self, ranges):
        """Update folding information with new data from the LSP."""
        try:
            lines = self.lines()

            current_tree, root = merge_folding(
                ranges, lines, self.get_line_separator(),
                self.folding_panel.current_tree, self.folding_panel.root
            )

            self._folding_info = (current_tree, root, *collect_folding_regions(root))
        except RuntimeError:
            # This is triggered when a codeeditor instance was removed
            # before the response can be processed.
            return
        except Exception:
            self.manage_lsp_handle_errors("Error when processing folding")

    def highlight_folded_regions(self):
        self.folding_panel.highlight_folded_regions()

    def _finish_update_folding(self):
        """Finish updating code folding."""
        self.sig_update_code_folding.emit(self._folding_info)
        self.apply_code_folding(self._folding_info)

    def apply_code_folding(self, folding_info):
        """Apply code folding info."""
        # Check if we actually have folding info to update before trying to do
        # it.
        # Fixes spyder-ide/spyder#19514
        if folding_info is not None:
            self.folding_panel.update_folding(folding_info)

        self.highlight_folded_regions()

        # Update indent guides, which depend on folding
        if self.indent_guides._enabled:
            self.indent_guides.lines = self.lines()

            # This is necessary to repaint guides in cloned editors and the
            # original one after making edits in any one of them.
            # See spyder-ide/spyder#23297
            self.update()

    # ---- Save/close file
    # -------------------------------------------------------------------------
    @request(
        method=lsp.TEXT_DOCUMENT_DID_SAVE, requires_response=False
    )
    def notify_save(self):
        """Send save request."""
        return lsp.DidSaveTextDocumentParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri),
            text=self.get_text_with_eol() if self.save_include_text else None,
        )

    def notify_close(self):
        """Abort pending LSP work and send a close request when applicable."""
        self._discard_document_sync()
        self._pending_server_requests = []
        self._cancel_pending_futures()

        # This is necessary to prevent an error when closing the file.
        # Fixes spyder-ide/spyder#20071
        try:
            self._server_requests_timer.stop()
        except RuntimeError:
            pass

        self._semantic_tokens_timer.stop()

        # Cloned editors share the document opened by the original one.
        if not self.completions_available or self.is_cloned:
            return

        # This is necessary to prevent an error in our tests.
        try:
            # Servers can send an empty publishDiagnostics reply to clear
            # diagnostics after they receive a didClose request. Since
            # we also ask for symbols and folding when processing
            # diagnostics, we need to prevent it from happening
            # before sending that request here.
            self._timer_sync_symbols_and_folding.timeout.disconnect()
        except (TypeError, RuntimeError):
            pass

        params = lsp.DidCloseTextDocumentParams(
            text_document=lsp.TextDocumentIdentifier(uri=self.document_uri)
        )
        self.emit_request(
            lsp.TEXT_DOCUMENT_DID_CLOSE, params, requires_response=False
        )
