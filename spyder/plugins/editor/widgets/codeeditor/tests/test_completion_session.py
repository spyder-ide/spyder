# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the requests and the filtering of an open completion list."""

# Standard library imports
import asyncio
from contextlib import contextmanager

# Third party imports
from lsprotocol import types as lsp
import pytest
from qtpy.QtCore import Qt
from qtpy.QtGui import QTextCursor

# Local imports
from spyder.api.asyncdispatcher import AsyncDispatcher
from spyder.plugins.editor.widgets.codeeditor.lsp_mixin import LSPHandleError
from spyder.plugins.editor.widgets.codeeditor.stack_mixin import (
    _SYNC_WINDOW_MS as SYNC_WINDOW_MS,
)
from spyder.plugins.editor.widgets.codeeditor.tests.conftest import (
    record_requests,
)
from spyder.plugins.languageservices.api.policies import CompletionResult


@pytest.fixture
def editor(codeeditor, tmp_path):
    codeeditor.filename = str(tmp_path / "file.py")
    codeeditor.set_text("")
    codeeditor.completions_available = True
    return codeeditor


@contextmanager
def record_completion_requests(editor):
    """Record the trigger kind, providers and column of each request."""
    requests = []

    def emit_request(method, params, requires_response):
        if method == lsp.TEXT_DOCUMENT_COMPLETION:
            requests.append(
                (
                    params.context.trigger_kind,
                    editor._completion_session.asked,
                    params.position.character,
                )
            )

    editor.emit_request = emit_request
    try:
        yield requests
    finally:
        del editor.emit_request


def press_key(editor, qtbot, key):
    """Press ``key`` on the widget that has the focus in the application."""
    widget = editor.completion_widget
    qtbot.keyClick(editor if widget.isHidden() else widget, key)


def make_result(providers_of_labels, incomplete=()):
    return CompletionResult(
        [
            lsp.CompletionItem(
                label=label, sort_text=label, data={"provider": provider}
            )
            for label, provider in providers_of_labels.items()
        ],
        frozenset(incomplete),
    )


def open_list(editor, qtbot, providers_of_labels, incomplete=()):
    """Type ``abc`` and answer its request with the given items."""
    with record_completion_requests(editor) as requests:
        for char in "abc":
            press_key(editor, qtbot, char)

        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 1)

    assert requests == [(lsp.CompletionTriggerKind.Invoked, None, 3)]
    editor.process_completion(make_result(providers_of_labels, incomplete))


def list_shown_labels(editor):
    widget = editor.completion_widget
    if widget.isHidden():
        return None

    return [
        widget.item(row).data(Qt.UserRole).label
        for row in range(widget.count())
    ]


def send_edits_and_wait(editor, qtbot):
    """Send the edits and give an automatic completion time to be made."""
    editor._flush_document_sync()
    qtbot.waitUntil(editor.highlighter._has_parsed_state)
    qtbot.wait(150)


LABELS = {"abcde": "part", "abcdf": "part", "abcx": "whole"}


def test_typing_filters_the_list_without_a_request(editor, qtbot):
    open_list(editor, qtbot, LABELS)
    assert list_shown_labels(editor) == ["abcde", "abcdf", "abcx"]

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, "d")
        assert list_shown_labels(editor) == ["abcde", "abcdf"]
        send_edits_and_wait(editor, qtbot)

    assert requests == []
    assert list_shown_labels(editor) == ["abcde", "abcdf"]


def test_only_the_incomplete_providers_are_asked_again(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, "d")
        send_edits_and_wait(editor, qtbot)

    assert requests == [
        (
            lsp.CompletionTriggerKind.TriggerForIncompleteCompletions,
            frozenset({"part"}),
            4,
        )
    ]

    editor.process_completion(make_result({"abcdy": "part"}))
    assert list_shown_labels(editor) == ["abcdy"]

    # The items of the provider that was not asked are kept.
    session = editor._completion_session
    assert [item.label for item in session.items] == ["abcdy", "abcx"]
    assert session.incomplete == frozenset()

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        press_key(editor, qtbot, "d")
        send_edits_and_wait(editor, qtbot)

    assert requests == []


def test_unanswered_incomplete_request_keeps_the_list(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor):
        press_key(editor, qtbot, "d")
        send_edits_and_wait(editor, qtbot)

    editor.process_completion(None)
    assert list_shown_labels(editor) == ["abcde", "abcdf"]
    assert editor._completion_session.incomplete == frozenset({"part"})


def test_list_closes_when_its_only_item_is_the_typed_word(editor, qtbot):
    open_list(editor, qtbot, {"abcd": "whole", "abxx": "whole"})
    assert list_shown_labels(editor) == ["abcd"]

    press_key(editor, qtbot, "d")
    assert list_shown_labels(editor) is None
    assert editor._completion_session is None


def test_backspace_after_the_request_position_filters(editor, qtbot):
    open_list(editor, qtbot, LABELS)
    press_key(editor, qtbot, "d")

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        assert list_shown_labels(editor) == ["abcde", "abcdf", "abcx"]
        send_edits_and_wait(editor, qtbot)

    assert requests == []
    assert list_shown_labels(editor) == ["abcde", "abcdf", "abcx"]


def test_backspace_before_the_request_position_asks_every_provider(
    editor, qtbot
):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        assert list_shown_labels(editor) is None
        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 1)

    assert requests == [(lsp.CompletionTriggerKind.Invoked, None, 2)]

    editor.process_completion(make_result({"abq": "whole", **LABELS}))
    assert list_shown_labels(editor) == ["abcde", "abcdf", "abcx", "abq"]


def test_leaving_the_word_closes_the_list(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Space)
        assert list_shown_labels(editor) is None
        assert editor._completion_session is None
        send_edits_and_wait(editor, qtbot)

    assert requests == []


def test_answer_for_a_longer_word_is_not_shown(editor, qtbot):
    with record_completion_requests(editor) as requests:
        for char in "abc":
            press_key(editor, qtbot, char)

        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 1)
        press_key(editor, qtbot, Qt.Key_Backspace)

        editor.process_completion(make_result(LABELS))
        assert list_shown_labels(editor) is None

        # The shorter word is asked with the edit.
        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 2)

    assert requests[1] == (lsp.CompletionTriggerKind.Invoked, None, 2)


def test_answer_after_the_cursor_left_the_word_ends_the_session(editor, qtbot):
    with record_completion_requests(editor) as requests:
        for char in "abc":
            press_key(editor, qtbot, char)

        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 1)

    press_key(editor, qtbot, Qt.Key_Space)
    editor.process_completion(make_result(LABELS))
    assert list_shown_labels(editor) is None
    assert editor._completion_session is None


NO_ANSWER = object()


class FakeLanguageServices:
    """Plugin whose completions are ``answer``, raise it or never come."""

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def __getattr__(self, name):
        # Every other request and notification is answered with nothing.
        return self._answer_nothing

    @AsyncDispatcher(loop="test_completion_session")
    async def _answer_nothing(self, *args):
        return None

    @AsyncDispatcher(loop="test_completion_session")
    async def completion(self, params, providers=None):
        self.asked.append(providers)
        if self.answer is NO_ANSWER:
            await asyncio.Event().wait()

        if isinstance(self.answer, Exception):
            raise self.answer

        return self.answer


def test_incomplete_request_names_its_providers_to_the_plugin(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})
    services = FakeLanguageServices(make_result({"abcdy": "part"}))
    editor.language_services = services

    press_key(editor, qtbot, "d")
    editor._flush_document_sync()
    qtbot.waitUntil(lambda: list_shown_labels(editor) == ["abcdy"])
    assert services.asked == [frozenset({"part"})]


def test_failed_request_ends_the_session(editor, qtbot):
    services = FakeLanguageServices(RuntimeError("no completions"))
    editor.language_services = services

    with qtbot.capture_exceptions() as exceptions:
        for char in "abc":
            press_key(editor, qtbot, char)

        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(exceptions) == 1)

    assert exceptions[0][0] is LSPHandleError
    assert services.asked == [None]
    assert editor._completion_session is None


def test_cancelled_request_ends_the_session(editor, qtbot):
    services = FakeLanguageServices(NO_ANSWER)
    editor.language_services = services

    for char in "abc":
        press_key(editor, qtbot, char)

    editor._flush_document_sync()
    qtbot.waitUntil(lambda: services.asked == [None])
    assert editor._completion_session is not None

    editor._futures[lsp.TEXT_DOCUMENT_COMPLETION].cancel()
    qtbot.waitUntil(lambda: editor._completion_session is None)


def test_sending_edits_filters_the_list_for_keys_it_did_not_get(editor, qtbot):
    open_list(editor, qtbot, LABELS)

    with record_completion_requests(editor) as requests:
        qtbot.keyClick(editor, "d")
        assert list_shown_labels(editor) == ["abcde", "abcdf", "abcx"]
        send_edits_and_wait(editor, qtbot)

    assert requests == []
    assert list_shown_labels(editor) == ["abcde", "abcdf"]


def test_deleting_before_the_request_position_waits_for_a_pause(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        send_edits_and_wait(editor, qtbot)
        assert requests == []

        # Each edit starts the wait again.
        press_key(editor, qtbot, Qt.Key_Backspace)
        qtbot.wait(SYNC_WINDOW_MS // 2)
        press_key(editor, qtbot, "x")
        qtbot.wait(SYNC_WINDOW_MS // 2 + 50)
        assert requests == []

        qtbot.waitUntil(lambda: len(requests) == 1)

    assert requests == [(lsp.CompletionTriggerKind.Invoked, None, 2)]


def test_typing_the_deleted_text_again_asks_every_provider(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        press_key(editor, qtbot, "c")
        send_edits_and_wait(editor, qtbot)
        assert requests == []

        qtbot.waitUntil(lambda: len(requests) == 1)

    assert requests == [(lsp.CompletionTriggerKind.Invoked, None, 3)]


def test_answer_asked_before_a_deletion_is_not_shown(editor, qtbot):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, "d")
        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 1)

        # The list closes when the cursor is before its first request.
        press_key(editor, qtbot, Qt.Key_Backspace)
        press_key(editor, qtbot, Qt.Key_Backspace)
        press_key(editor, qtbot, "c")
        press_key(editor, qtbot, "d")
        editor.process_completion(make_result({"abcdy": "part"}))
        assert list_shown_labels(editor) is None

        qtbot.waitUntil(lambda: len(requests) == 2)

    assert requests[1] == (lsp.CompletionTriggerKind.Invoked, None, 4)


def test_completion_asked_by_the_user_ends_the_wait(editor, qtbot):
    open_list(editor, qtbot, LABELS)

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        editor.do_completion()
        qtbot.wait(2 * SYNC_WINDOW_MS)

    assert requests == [(lsp.CompletionTriggerKind.Invoked, None, 2)]


def test_leaving_the_word_after_a_deletion_ends_the_session(editor, qtbot):
    open_list(editor, qtbot, LABELS)

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        press_key(editor, qtbot, Qt.Key_Space)
        send_edits_and_wait(editor, qtbot)
        qtbot.wait(2 * SYNC_WINDOW_MS)

    assert requests == []
    assert editor._completion_session is None


def test_deleting_with_no_list_open_waits_for_a_pause(editor, qtbot):
    editor.set_text("abcdef")
    editor.moveCursor(QTextCursor.End)
    send_edits_and_wait(editor, qtbot)

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Backspace)
        send_edits_and_wait(editor, qtbot)
        assert requests == []

        # Each edit starts the wait again.
        press_key(editor, qtbot, Qt.Key_Backspace)
        qtbot.wait(SYNC_WINDOW_MS - 100)
        assert requests == []

        qtbot.waitUntil(lambda: len(requests) == 1)

    assert requests == [(lsp.CompletionTriggerKind.Invoked, None, 4)]


def test_hint_request_keeps_the_edits_for_the_sync_window(editor, qtbot):
    open_list(editor, qtbot, LABELS)

    with record_requests(editor) as requests:
        press_key(editor, qtbot, "d")
        editor.resolve_completion_item(lsp.CompletionItem(label="abcde"))
        qtbot.wait(2 * editor.LSP_REQUESTS_DELAY)

    assert [method for method, _ in requests] == [
        lsp.COMPLETION_ITEM_RESOLVE
    ]


def test_typing_into_a_requested_list_does_not_insert_its_only_item(
    editor, qtbot
):
    """Only the request of the user inserts a single match."""
    for char in "xy":
        press_key(editor, qtbot, char)
    editor._flush_document_sync()
    with record_completion_requests(editor) as requests:
        editor.do_completion()
        qtbot.waitUntil(lambda: len(requests) == 1)
    editor.process_completion(
        make_result(
            {"xyz_total": "part", "xyz_other": "part"}, incomplete={"part"}
        )
    )
    assert list_shown_labels(editor) == ["xyz_other", "xyz_total"]

    with record_completion_requests(editor) as requests:
        for char in "z_t":
            press_key(editor, qtbot, char)
        send_edits_and_wait(editor, qtbot)
    assert len(requests) == 1
    editor.process_completion(make_result({"xyz_total": "part"}))

    assert editor.toPlainText() == "xyz_t"
    assert list_shown_labels(editor) == ["xyz_total"]


def test_accepting_an_item_does_not_open_a_new_list(editor, qtbot):
    open_list(editor, qtbot, {"abcde": "part", "abcdef": "part"})
    press_key(editor, qtbot, "d")
    send_edits_and_wait(editor, qtbot)

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Return)
        send_edits_and_wait(editor, qtbot)

    assert editor.toPlainText() == "abcde"
    assert requests == []
    assert list_shown_labels(editor) is None


def get_selected_label(editor):
    return editor.completion_widget.currentItem().data(Qt.UserRole).label


def test_the_selected_item_stays_selected_when_the_list_changes(
    editor, qtbot
):
    open_list(editor, qtbot, LABELS, incomplete={"part"})

    with record_completion_requests(editor) as requests:
        press_key(editor, qtbot, "d")
        press_key(editor, qtbot, Qt.Key_Down)
        assert get_selected_label(editor) == "abcdf"
        send_edits_and_wait(editor, qtbot)
    assert len(requests) == 1
    assert get_selected_label(editor) == "abcdf"

    editor.process_completion(
        make_result({"abcde": "part", "abcdf": "part", "abcdg": "part"})
    )
    assert get_selected_label(editor) == "abcdf"

    press_key(editor, qtbot, Qt.Key_Return)
    assert editor.toPlainText() == "abcdf"


def test_a_list_the_user_asks_for_starts_at_its_first_item(editor, qtbot):
    open_list(editor, qtbot, LABELS)
    press_key(editor, qtbot, Qt.Key_Down)
    assert get_selected_label(editor) == "abcdf"

    with record_completion_requests(editor) as requests:
        editor.do_completion()
        qtbot.waitUntil(lambda: len(requests) == 1)
    editor.process_completion(make_result(LABELS))

    assert get_selected_label(editor) == "abcde"


def test_filtering_keeps_the_selected_item_among_equal_filter_texts(
    editor, qtbot
):
    open_list(editor, qtbot, {"abcd": "part"})
    editor.process_completion(
        CompletionResult(
            [
                lsp.CompletionItem(label=label, filter_text="abcd",
                                   sort_text=label)
                for label in ("abcd", "abcd as alias")
            ],
            frozenset(),
        )
    )
    assert get_selected_label(editor) == "abcd"

    editor.completion_widget.update_current()

    assert get_selected_label(editor) == "abcd"


def open_resolvable_list(editor, qtbot):
    """Type ``abc`` and show two items whose documentation can be asked."""
    result = make_result({"abcde": "part", "abcdf": "part"})
    for item in result.items:
        item.data["resolve"] = True

    with record_completion_requests(editor) as requests:
        for char in "abc":
            press_key(editor, qtbot, char)

        editor._flush_document_sync()
        qtbot.waitUntil(lambda: len(requests) == 1)

    editor.process_completion(result)


def list_resolved_labels(requests):
    return [
        params.label
        for method, params in requests
        if method == lsp.COMPLETION_ITEM_RESOLVE
    ]


def test_hint_is_requested_once_when_the_list_is_idle(editor, qtbot):
    open_resolvable_list(editor, qtbot)
    editor.set_completions_hint_after_ms(200)

    with record_requests(editor) as requests:
        press_key(editor, qtbot, "d")
        qtbot.wait(100)
        assert list_resolved_labels(requests) == []

        qtbot.waitUntil(lambda: editor._completions_hint_idle)
        qtbot.wait(2 * editor.LSP_REQUESTS_DELAY)

    assert list_resolved_labels(requests) == ["abcde"]


def test_hint_is_requested_when_the_user_selects_another_item(editor, qtbot):
    open_resolvable_list(editor, qtbot)

    with record_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Down)
        qtbot.waitUntil(lambda: bool(requests))

    assert list_resolved_labels(requests) == ["abcdf"]


def test_hint_is_not_requested_when_hints_are_disabled(editor, qtbot):
    editor.toggle_completions_hint(False)
    open_resolvable_list(editor, qtbot)

    with record_requests(editor) as requests:
        press_key(editor, qtbot, Qt.Key_Down)
        qtbot.wait(2 * editor.LSP_REQUESTS_DELAY)

    assert list_resolved_labels(requests) == []


def test_sending_edits_keeps_the_items_already_filtered(
    editor, qtbot, monkeypatch
):
    open_list(editor, qtbot, LABELS)
    widget = editor.completion_widget
    built = []
    set_item_display = widget.set_item_display

    def record_item(item_widget, item_info, height, width):
        built.append(item_info.label)
        set_item_display(item_widget, item_info, height, width)

    monkeypatch.setattr(widget, "set_item_display", record_item)

    press_key(editor, qtbot, "d")
    press_key(editor, qtbot, Qt.Key_Down)
    assert built == ["abcde", "abcdf"]

    send_edits_and_wait(editor, qtbot)
    assert built == ["abcde", "abcdf"]
    assert list_shown_labels(editor) == ["abcde", "abcdf"]
    assert get_selected_label(editor) == "abcdf"

    press_key(editor, qtbot, Qt.Key_Backspace)
    assert list_shown_labels(editor) == ["abcde", "abcdf", "abcx"]
