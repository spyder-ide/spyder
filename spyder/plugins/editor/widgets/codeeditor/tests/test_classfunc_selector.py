# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#
"""Tests for the class and method panel selector."""

# Third party imports
from flaky import flaky
from lsprotocol import types as lsp
from qtpy.QtCore import QPoint, Qt
from qtpy.QtWidgets import QListView
import pytest

# Local imports
from spyder.api.widgets.comboboxes import SpyderComboBoxWithIcons
from spyder.utils.test import get_document_symbol


text = """
from collections import OrderedDict


class SomeObject:  # Block number 4

    def __init__(self):
        pass

    def hello_1(self):  # Block number 9
        pass

    def hello_2(self):
        pass


class SomeOtherObject:

    def __init__(self):
        pass

    def hello_3(self):
        pass

        def nested_func():
            pass
"""


@pytest.mark.order(2)
@flaky(max_runs=5)
def test_class_func_selector(completions_codeeditor, qtbot):
    code_editor, _ = completions_codeeditor
    panel = code_editor.classfuncdropdown
    panel.setVisible(True)
    code_editor.toggle_automatic_completions(False)
    code_editor.set_text(text)

    # Wait for symbols info to arrive
    qtbot.wait(3000)

    class_names = [item.name for item in panel.classes]
    func_names = [item.name for item in panel.funcs]

    assert len(panel.classes) == 2
    assert len(panel.funcs) == 6
    assert 'SomeObject' in class_names
    assert 'SomeOtherObject' in class_names
    assert '__init__' in func_names
    assert 'nested_func' in func_names

    # Check line is followed
    for _ in range(7):
        qtbot.keyPress(code_editor, Qt.Key_Down)
    assert panel.class_cb.currentText() == 'SomeObject'
    assert panel.method_cb.currentText() == 'SomeObject.__init__'

    for _ in range(18):
        qtbot.keyPress(code_editor, Qt.Key_Down)
    assert panel.class_cb.currentText() == 'SomeOtherObject'
    assert (panel.method_cb.currentText()
            == 'SomeOtherObject.hello_3.nested_func')

    # Check go to line works for class selector
    qtbot.mouseClick(panel.class_cb, Qt.LeftButton, pos=QPoint(5, 5))
    listview = panel.class_cb.findChild(QListView)
    qtbot.keyPress(listview, Qt.Key_Up)
    qtbot.keyPress(listview, Qt.Key_Return)
    qtbot.wait(1000)
    cursor = code_editor.textCursor()
    assert cursor.blockNumber() == 4
    assert panel.method_cb.currentIndex() == 0

    # Check go to line works for func selector
    panel.method_cb.setFocus()
    qtbot.mouseClick(panel.method_cb, Qt.LeftButton, pos=QPoint(5, 5))
    listview = panel.method_cb.findChild(QListView)
    qtbot.keyPress(listview, Qt.Key_Down)
    qtbot.keyPress(listview, Qt.Key_Down)
    qtbot.keyPress(listview, Qt.Key_Return)
    qtbot.wait(1000)
    cursor = code_editor.textCursor()
    assert cursor.blockNumber() == 9
    assert panel.class_cb.currentIndex() == 1

    panel.setVisible(False)
    code_editor.toggle_automatic_completions(True)


def _get_symbols():
    return [
        get_document_symbol("SomeObject", lsp.SymbolKind.Class, 4, 13),
        get_document_symbol("__init__", lsp.SymbolKind.Method, 6, 7),
        get_document_symbol("hello_1", lsp.SymbolKind.Method, 9, 10),
    ]


def test_comboboxes_are_created_when_shown(codeeditor, qtbot):
    """A hidden panel has no comboboxes and shows the data it received."""
    panel = codeeditor.classfuncdropdown
    codeeditor.set_text(text)
    codeeditor._update_classfuncdropdown(_get_symbols())
    codeeditor.go_to_line(10)
    assert panel.findChildren(SpyderComboBoxWithIcons) == []

    panel.setVisible(True)
    assert len(panel.findChildren(SpyderComboBoxWithIcons)) == 2
    assert panel.class_cb.isVisible() and panel.method_cb.isVisible()
    assert panel.class_cb.currentText() == "SomeObject"
    assert panel.method_cb.currentText() == "SomeObject.hello_1"

    codeeditor.go_to_line(7)
    assert panel.method_cb.currentText() == "SomeObject.__init__"

    # Symbols that arrive while the panel is visible
    codeeditor._update_classfuncdropdown(_get_symbols()[:2])
    assert panel.method_cb.count() == 2


def test_hidden_panel_can_be_filled(codeeditor):
    """The public methods work before the panel is shown."""
    panel = codeeditor.classfuncdropdown
    codeeditor.set_text(text)
    panel.update_selected(0)
    panel.update_data(_get_symbols())

    assert [item.name for item in panel.classes] == ["SomeObject"]
    assert panel.class_cb.count() == 2
    assert panel.method_cb.count() == 3
    assert not panel.isVisible()
