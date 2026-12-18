# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the list widget of the editor completions."""

# Third party imports
from lsprotocol import types as lsp
from qtpy.QtWidgets import QApplication


def test_completion_list_measures_one_item(codeeditor, qtbot):
    """The items have one height, so a long list measures only one of them."""
    codeeditor.set_text("")
    widget = codeeditor.completion_widget
    delegate = widget.itemDelegate()
    calls = []
    size_hint = delegate.sizeHint

    def count_calls(option, index):
        calls.append(index.row())
        return size_hint(option, index)

    delegate.sizeHint = count_calls
    items = [
        lsp.CompletionItem(label=f"name_{number}", sort_text=f"{number:03}")
        for number in range(300)
    ]

    widget.show_list(items, 0, automatic=True)
    QApplication.processEvents()

    assert widget.isVisible()
    assert widget.count() == 300
    assert 0 < len(calls) < 10
