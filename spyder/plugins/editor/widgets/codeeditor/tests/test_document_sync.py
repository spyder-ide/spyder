# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the synchronization of document edits with language services."""

# Standard library imports
import threading

# Third party imports
from lsprotocol import types as lsp
import pytest
from qtpy.QtGui import QTextCursor

# Local imports
from spyder.plugins.editor.widgets.codeeditor import CodeEditor, stack_mixin
from spyder.plugins.editor.widgets.codeeditor.tests.conftest import (
    record_requests,
)
from spyder.api.highlighting.session import SYNTAX_EXECUTOR


# Time given to a sync window to end.
SYNC_TIMEOUT_MS = stack_mixin._SYNC_WINDOW_MS + 300


def collect_syncs(editor):
    """Record the deltas of every ``sig_document_sync`` emission."""
    syncs = []
    editor.sig_document_sync.connect(syncs.append)
    return syncs


def list_sent_methods(requests):
    return [method for method, _ in requests]


def open_in_services(editor, tmp_path):
    """Make ``editor`` send the requests of an open document."""
    editor.filename = str(tmp_path / "file.py")
    editor.set_text("")
    editor.completions_available = True


def test_edit_is_synced_before_the_undo_block_commits(codeeditor, qtbot):
    editor = codeeditor
    editor.set_text("")
    syncs = collect_syncs(editor)

    editor.insert_text("abc")

    # The sync window ends before the undo grouping timeout.
    assert stack_mixin._SYNC_WINDOW_MS < stack_mixin._COMMIT_TIMEOUT_MS
    qtbot.waitUntil(lambda: len(syncs) == 1, timeout=SYNC_TIMEOUT_MS)

    (deltas,) = syncs
    assert [str(d.inserted_text) for d in deltas] == ["abc"]
    assert (deltas[0].line, deltas[0].col) == (0, 0)

    # The edit is still pending for undo grouping.
    assert not editor.undo_stack.can_undo()


def test_edits_in_one_window_are_merged(codeeditor, qtbot):
    editor = codeeditor
    editor.set_text("")
    syncs = collect_syncs(editor)

    editor.insert_text("ab")
    editor.insert_text("cd")

    qtbot.waitUntil(lambda: len(syncs) == 1, timeout=SYNC_TIMEOUT_MS)
    assert [str(d.inserted_text) for d in syncs[0]] == ["abcd"]
    assert [d.position for d in syncs[0]] == [0]


def apply_deltas(text, deltas):
    for delta in deltas:
        start = delta.position
        end = start + len(str(delta.removed_text))
        text = text[:start] + str(delta.inserted_text) + text[end:]
    return text


def test_edits_in_one_window_rebuild_the_text(codeeditor, qtbot):
    editor = codeeditor
    editor.set_text("0123456789ABC")
    syncs = collect_syncs(editor)

    # Each edit is in the coordinates of the text left by the one before.
    for position, text in ((10, "X"), (0, "Y"), (11, "x")):
        cursor = QTextCursor(editor.document())
        cursor.setPosition(position)
        cursor.insertText(text)

    qtbot.waitUntil(lambda: len(syncs) == 1, timeout=SYNC_TIMEOUT_MS)
    assert editor.toPlainText() == "Y0123456789xXABC"
    assert apply_deltas("0123456789ABC", syncs[0]) == editor.toPlainText()


def test_removals_in_one_window_rebuild_the_text(codeeditor, qtbot):
    editor = codeeditor
    editor.set_text("abcdef")
    syncs = collect_syncs(editor)

    # The second removal is one character after the first one.
    for position in (1, 2):
        cursor = QTextCursor(editor.document())
        cursor.setPosition(position)
        cursor.deleteChar()

    qtbot.waitUntil(lambda: len(syncs) == 1, timeout=SYNC_TIMEOUT_MS)
    assert editor.toPlainText() == "acef"
    assert apply_deltas("abcdef", syncs[0]) == "acef"


def test_flush_document_sync_emits_pending_edits_now(codeeditor):
    editor = codeeditor
    editor.set_text("")
    syncs = collect_syncs(editor)

    editor.insert_text("abc")
    assert syncs == []

    editor._flush_document_sync()
    assert len(syncs) == 1

    # Nothing is left to emit.
    editor._flush_document_sync()
    assert len(syncs) == 1


def test_undo_and_redo_are_synced(codeeditor):
    editor = codeeditor
    editor.set_text("")
    editor.insert_text("abc")
    editor._commit_pending_edit()
    editor._flush_document_sync()
    syncs = collect_syncs(editor)

    editor.undo()
    editor._flush_document_sync()
    assert len(syncs) == 1
    assert [str(d.removed_text) for d in syncs[0]] == ["abc"]

    editor.redo()
    editor._flush_document_sync()
    assert len(syncs) == 2
    assert [str(d.inserted_text) for d in syncs[1]] == ["abc"]


def test_new_text_replaces_pending_edits(codeeditor):
    editor = codeeditor
    editor.set_text("")
    editor.insert_text("abc")
    syncs = collect_syncs(editor)

    # A full replacement is announced with new_text_set. The edits that were
    # waiting describe a text that no longer exists.
    editor.set_text("xyz")
    editor._flush_document_sync()
    assert syncs == []


def test_did_change_is_sent_after_the_sync_window(codeeditor, qtbot, tmp_path):
    editor = codeeditor
    editor.filename = str(tmp_path / "file.py")
    editor.set_text("")
    editor.completions_available = True
    version = editor.text_version

    def did_change_sent():
        return any(
            method == lsp.TEXT_DOCUMENT_DID_CHANGE for method, _ in requests
        )

    with record_requests(editor) as requests:
        editor.insert_text("abc")

        # The wait ends before the undo grouping timeout.
        qtbot.waitUntil(did_change_sent, timeout=SYNC_TIMEOUT_MS)

    params = next(
        params
        for method, params in requests
        if method == lsp.TEXT_DOCUMENT_DID_CHANGE
    )
    assert [change.text for change in params.content_changes] == ["abc"]
    assert params.text_document.version == version + 1
    assert editor.text_version == version + 1

    # Syncing does not split the undo block.
    assert not editor.undo_stack.can_undo()


def test_did_change_keeps_surrogate_pairs_whole(codeeditor, qtbot, tmp_path):
    editor = codeeditor
    open_in_services(editor, tmp_path)
    editor.set_text("x = '\U0001f600'\n")
    editor._flush_document_sync()

    with record_requests(editor) as requests:
        # These two characters share their first UTF-16 code unit.
        cursor = QTextCursor(editor.document())
        cursor.setPosition(5)
        cursor.setPosition(7, QTextCursor.KeepAnchor)
        cursor.insertText("\U0001f601")
        editor._flush_document_sync()

    (change,) = [
        params.content_changes
        for method, params in requests
        if method == lsp.TEXT_DOCUMENT_DID_CHANGE
    ][-1]
    assert change.text == "\U0001f601"
    assert (change.range.start.character, change.range.end.character) == (5, 7)


def test_requests_at_the_cursor_count_the_wrapped_part_of_a_line(
    codeeditor, qtbot, tmp_path
):
    editor = codeeditor
    open_in_services(editor, tmp_path)
    editor.resize(200, 200)
    editor.toggle_wrap_mode(True)
    editor.show()
    qtbot.waitExposed(editor)
    editor.set_text("value = call(first, second, third); value.")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    assert cursor.block().layout().lineCount() > 1

    expected = lsp.Position(line=0, character=42)
    params = editor._get_completion_params(
        lsp.CompletionTriggerKind.Invoked
    )
    assert params.position == expected
    editor.go_to_definition_enabled = True
    editor.request_signature()
    editor.go_to_definition_from_cursor()
    positions = {
        method: params.position
        for method, params, _ in editor._pending_server_requests
        if method != lsp.TEXT_DOCUMENT_DID_CHANGE
    }
    assert positions == {
        lsp.TEXT_DOCUMENT_SIGNATURE_HELP: expected,
        lsp.TEXT_DOCUMENT_DEFINITION: expected,
    }


def test_text_version_counts_unsent_edits(codeeditor, tmp_path):
    editor = codeeditor
    open_in_services(editor, tmp_path)
    editor._flush_document_sync()
    version = editor.text_version

    editor.insert_text("abc")

    # An answer for the text before the edit is outdated at once.
    assert editor.text_version == version + 1
    assert editor._is_outdated_response(
        lsp.TEXT_DOCUMENT_FOLDING_RANGE, version
    )

    with record_requests(editor) as requests:
        editor._flush_document_sync()

    (params,) = [
        params
        for method, params in requests
        if method == lsp.TEXT_DOCUMENT_DID_CHANGE
    ]
    assert params.text_document.version == version + 1
    assert editor.text_version == version + 1


def type_and_remove(editor):
    editor.insert_text("abc")
    for _ in range(3):
        editor.textCursor().deletePreviousChar()


def remove_and_retype(editor):
    editor.textCursor().deletePreviousChar()
    editor.insert_text("t")


def open_with_text_sent(editor, tmp_path):
    """Open ``editor`` in services with a text that was sent to them."""
    open_in_services(editor, tmp_path)
    editor.set_text("text")
    editor.moveCursor(QTextCursor.End)
    editor._process_server_requests()


@pytest.mark.parametrize(
    "sync_mode",
    [lsp.TextDocumentSyncKind.Incremental, lsp.TextDocumentSyncKind.Full],
)
@pytest.mark.parametrize("edit_text", [type_and_remove, remove_and_retype])
def test_edits_that_leave_the_text_unchanged_send_no_did_change(
    codeeditor, tmp_path, sync_mode, edit_text
):
    editor = codeeditor
    open_with_text_sent(editor, tmp_path)
    editor.sync_mode = sync_mode

    edit_text(editor)
    assert editor.toPlainText() == "text"

    with record_requests(editor) as requests:
        editor._flush_document_sync()

    assert lsp.TEXT_DOCUMENT_DID_CHANGE not in list_sent_methods(requests)


def test_edits_that_leave_the_text_unchanged_ask_for_symbols_and_folding(
    codeeditor, qtbot, tmp_path
):
    editor = codeeditor
    open_with_text_sent(editor, tmp_path)
    editor.document_did_open()
    editor.folding_supported = True
    editor.document_symbols_enabled = True
    editor.request_folding()
    editor.request_symbols()
    editor._process_server_requests()
    version = editor.text_version

    type_and_remove(editor)

    # The answers to the requests made before the edits are dropped.
    assert editor._is_outdated_response(
        lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL, version
    )

    with record_requests(editor) as requests:
        editor._flush_document_sync()
        editor._timer_sync_symbols_and_folding.setInterval(0)
        qtbot.waitUntil(
            lambda: lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL
            in list_sent_methods(requests)
        )
        qtbot.waitUntil(
            lambda: lsp.TEXT_DOCUMENT_FOLDING_RANGE
            in list_sent_methods(requests)
        )

    assert lsp.TEXT_DOCUMENT_DID_CHANGE not in list_sent_methods(requests)


def test_sending_edits_starts_the_sync_of_symbols_and_folding(
    codeeditor, tmp_path
):
    """Diagnostics that stay the same are not published again."""
    editor = codeeditor
    open_with_text_sent(editor, tmp_path)
    editor.document_did_open()
    editor._timer_sync_symbols_and_folding.stop()

    with record_requests(editor) as requests:
        editor.insert_text("abc")
        editor._flush_document_sync()

    assert lsp.TEXT_DOCUMENT_DID_CHANGE in list_sent_methods(requests)
    assert editor._timer_sync_symbols_and_folding.isActive()


def test_opening_a_document_starts_the_sync_of_symbols_and_folding(
    codeeditor, tmp_path
):
    editor = codeeditor
    open_with_text_sent(editor, tmp_path)
    editor._timer_sync_symbols_and_folding.stop()

    editor.document_did_open()

    assert editor._timer_sync_symbols_and_folding.isActive()


def test_save_sends_pending_edits_first(codeeditor, tmp_path):
    editor = codeeditor
    open_in_services(editor, tmp_path)

    with record_requests(editor) as requests:
        editor.insert_text("abc")
        editor.notify_save()

    assert list_sent_methods(requests) == [
        lsp.TEXT_DOCUMENT_DID_CHANGE,
        lsp.TEXT_DOCUMENT_DID_SAVE,
    ]


def test_reopen_sends_pending_edits_first(codeeditor, tmp_path):
    """A server that already has the document ignores a didOpen, so the
    edits waiting to be sent reach it as a didChange."""
    editor = codeeditor
    open_in_services(editor, tmp_path)

    with record_requests(editor) as requests:
        editor.insert_text("abc")
        editor.document_did_open()

    assert list_sent_methods(requests) == [
        lsp.TEXT_DOCUMENT_DID_CHANGE,
        lsp.TEXT_DOCUMENT_DID_OPEN,
    ]
    assert requests[1][1].text_document.text.startswith("abc")


def test_scheduled_request_sends_pending_edits_first(
    codeeditor, qtbot, tmp_path
):
    editor = codeeditor
    open_in_services(editor, tmp_path)

    with record_requests(editor) as requests:
        editor.insert_text("abc")
        editor.request_hover(0, 1, 1)

        # The edits do not wait for the sync window to end.
        assert list_sent_methods(requests) == [lsp.TEXT_DOCUMENT_DID_CHANGE]
        qtbot.waitUntil(
            lambda: lsp.TEXT_DOCUMENT_HOVER in list_sent_methods(requests)
        )

    assert list_sent_methods(requests) == [
        lsp.TEXT_DOCUMENT_DID_CHANGE,
        lsp.TEXT_DOCUMENT_HOVER,
    ]


def test_close_discards_pending_edits(codeeditor, qtbot, tmp_path):
    editor = codeeditor
    open_in_services(editor, tmp_path)

    with record_requests(editor) as requests:
        editor.insert_text("abc")
        editor.notify_close()
        qtbot.wait(SYNC_TIMEOUT_MS)

    assert list_sent_methods(requests) == [lsp.TEXT_DOCUMENT_DID_CLOSE]


def test_full_text_change_discards_pending_edits(codeeditor, qtbot, tmp_path):
    editor = codeeditor
    open_in_services(editor, tmp_path)
    editor._flush_document_sync()
    version = editor.text_version

    with record_requests(editor) as requests:
        editor.insert_text("abc")

        # Find and replace sends the whole text after its edits.
        editor.document_did_change()
        qtbot.wait(SYNC_TIMEOUT_MS)

    ((method, params),) = requests
    assert method == lsp.TEXT_DOCUMENT_DID_CHANGE
    assert [change.text for change in params.content_changes] == ["abc"]
    assert isinstance(
        params.content_changes[0], lsp.TextDocumentContentChangeWholeDocument
    )
    assert params.text_document.version == version + 1


def test_requested_completion_is_kept_with_pending_edits(
    codeeditor, qtbot, tmp_path
):
    editor = codeeditor
    open_in_services(editor, tmp_path)

    with record_requests(editor) as requests:
        qtbot.keyClicks(editor, "imp")
        editor.do_completion()
        qtbot.wait(SYNC_TIMEOUT_MS)

    # The automatic completion of the typed text does not replace it.
    session = editor._completion_session
    assert (session.position, session.automatic) == (3, False)
    (params,) = [
        params
        for method, params in requests
        if method == lsp.TEXT_DOCUMENT_COMPLETION
    ]
    assert params.context.trigger_kind == lsp.CompletionTriggerKind.Invoked


def test_requested_completion_replaces_the_automatic_one(
    codeeditor, qtbot, tmp_path
):
    editor = codeeditor
    open_in_services(editor, tmp_path)

    with record_requests(editor) as requests:
        qtbot.keyClicks(editor, "imp")

        # Sending the edits now makes the automatic completion at once.
        qtbot.waitUntil(editor.highlighter._has_parsed_state)
        editor.do_completion()
        qtbot.wait(SYNC_TIMEOUT_MS)

    session = editor._completion_session
    assert (session.position, session.automatic) == (3, False)
    (params,) = [
        params
        for method, params in requests
        if method == lsp.TEXT_DOCUMENT_COMPLETION
    ]
    assert params.context.trigger_kind == lsp.CompletionTriggerKind.Invoked


def test_automatic_completions_do_not_wait_for_the_syntax_thread(
    codeeditor, qtbot, monkeypatch
):
    editor = codeeditor
    editor.set_text("")
    completions = []
    monkeypatch.setattr(
        editor,
        "do_completion",
        lambda automatic=False: completions.append(automatic),
    )

    release = threading.Event()
    for _ in range(SYNTAX_EXECUTOR._max_workers):
        SYNTAX_EXECUTOR.submit(release.wait)
    try:
        qtbot.keyClicks(editor, "imp")
        editor._flush_document_sync()
        assert completions == []
    finally:
        release.set()

    qtbot.waitUntil(lambda: completions == [True])


def test_automatic_completions_are_not_made_in_a_comment(
    codeeditor, qtbot, monkeypatch
):
    editor = codeeditor
    editor.set_text("# ")
    editor.moveCursor(QTextCursor.End)
    completions = []
    monkeypatch.setattr(
        editor,
        "do_completion",
        lambda automatic=False: completions.append(automatic),
    )

    qtbot.keyClicks(editor, "imp")
    editor._flush_document_sync()
    with qtbot.waitSignal(editor.highlighter.sig_tokens_applied):
        pass
    qtbot.wait(50)
    assert completions == []


def make_split(editor):
    """Make a split of ``editor`` that sends its own requests."""
    split = CodeEditor(None)
    split.setup_editor(
        language="Python",
        filename=editor.filename,
        font=editor.font(),
        cloned_from=editor,
    )
    split.filename = editor.filename
    split.completions_available = True
    return split


def test_request_of_a_split_sends_the_edits_of_the_original_first(
    codeeditor, qtbot, tmp_path
):
    editor = codeeditor
    open_in_services(editor, tmp_path)
    split = make_split(editor)
    qtbot.addWidget(split)
    editor._flush_document_sync()

    sent = []
    editor.emit_request = lambda method, *args: sent.append(
        ("original", method)
    )
    split.emit_request = lambda method, *args: sent.append(("split", method))

    split.insert_text("abc")

    # This request does not need the new text.
    split.resolve_completion_item(lsp.CompletionItem(label="abcde"))
    assert editor._has_pending_document_sync()

    split.do_completion()
    qtbot.waitUntil(
        lambda: ("split", lsp.TEXT_DOCUMENT_COMPLETION) in sent
    )
    assert sent == [
        ("original", lsp.TEXT_DOCUMENT_DID_CHANGE),
        ("split", lsp.COMPLETION_ITEM_RESOLVE),
        ("split", lsp.TEXT_DOCUMENT_COMPLETION),
    ]


def test_requests_the_user_waits_for_are_not_delayed(codeeditor, tmp_path):
    editor = codeeditor
    open_in_services(editor, tmp_path)
    editor._flush_document_sync()
    editor.document_symbols_enabled = True
    timer = editor._server_requests_timer

    def list_queued_methods():
        return [method for method, *_ in editor._pending_server_requests]

    for ask, method in (
        (editor.do_completion, lsp.TEXT_DOCUMENT_COMPLETION),
        (editor.request_signature, lsp.TEXT_DOCUMENT_SIGNATURE_HELP),
        (
            lambda: editor.request_hover(0, 0, 0),
            lsp.TEXT_DOCUMENT_HOVER,
        ),
    ):
        timer.stop()
        editor._pending_server_requests = []
        editor.request_symbols()
        assert timer.interval() == editor.LSP_REQUESTS_DELAY

        ask()
        assert timer.interval() == 0

        # A request that can wait does not delay the ones in the queue.
        editor.request_symbols()
        assert timer.isActive() and timer.interval() == 0
        assert list_queued_methods() == [
            method,
            lsp.TEXT_DOCUMENT_DOCUMENT_SYMBOL,
        ]

    timer.stop()
