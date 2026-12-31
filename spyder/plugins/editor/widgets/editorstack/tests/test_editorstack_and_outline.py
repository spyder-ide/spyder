# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""
Tests syncing between the EditorStack and OutlineExplorerWidget.
"""

# Standard library imports
import os
import os.path as osp
import sys
from unittest.mock import Mock

# Third party imports
import pytest
from lsprotocol import types as lsp
from qtpy.QtCore import Qt
from qtpy.QtGui import QFont

# Local imports
from spyder.config.base import running_in_ci
from spyder.plugins.editor.widgets.codeeditor.tests.conftest import (
    record_requests,
)
from spyder.plugins.editor.widgets.editorstack import EditorStack
from spyder.utils.test import get_document_symbol


def get_tree_elements(treewidget):
    """Get elements present in the Outline tree widget."""
    root_item = treewidget.get_top_level_items()[0]
    root_ref = root_item.ref
    filename = osp.basename(root_ref.name)
    root_tree = {filename: []}
    stack = [(root_tree[filename], node) for node in root_ref.children]

    while len(stack) > 0:
        parent_tree, node = stack.pop(0)
        this_tree = {node.name: []}
        parent_tree.append(this_tree)
        this_stack = [(this_tree[node.name], child)
                      for child in node.children]
        stack = this_stack + stack
    return root_tree


# ---- Qt Test Fixtures
@pytest.fixture(scope="module")
def test_files(tmpdir_factory):
    """Create and save some python codes and text in temporary files."""
    tmpdir = tmpdir_factory.mktemp("files")

    filename1 = osp.join(tmpdir.strpath, 'foo1.py')
    with open(filename1, 'w') as f:
        f.write("# -*- coding: utf-8 -*-\n"
                "def foo:\n"
                "    print(Hello World!)\n")

    filename2 = osp.join(tmpdir.strpath, 'text1.txt')
    with open(filename2, 'w') as f:
        f.write("This is a simple text file for\n"
                "testing the Outline Explorer.\n")

    filename3 = osp.join(tmpdir.strpath, 'foo2.py')
    with open(filename3, 'w') as f:
        f.write("# -*- coding: utf-8 -*-\n"
                "# ---- a comment\n")

    return [filename1, filename2, filename3]


@pytest.fixture
def editorstack(qtbot, outlineexplorer):
    def _create_editorstack(files):
        editorstack = EditorStack(None, [], False)
        editorstack.set_find_widget(Mock())
        editorstack.analysis_timer = Mock()
        editorstack.save_dialog_on_tests = True
        editorstack.set_outlineexplorer(outlineexplorer)

        # Some tests explicitly close the editorstack widget. qtbot also
        # closes the widget after the test finishes. The latter action
        # may fail when "delete on close" flag is set => clear the flag.
        editorstack.setAttribute(Qt.WA_DeleteOnClose, False)

        qtbot.addWidget(editorstack)
        editorstack.show()

        for index, file in enumerate(files):
            focus = index == 0
            editorstack.load(file, set_current=focus)
        return editorstack
    return _create_editorstack


# ---- Test all files mode
def test_load_files(editorstack, outlineexplorer, test_files):
    """
    Test that the content of the outline explorer is updated correctly
    after a file is loaded in the editor.
    """
    editorstack = editorstack([])
    treewidget = outlineexplorer.treewidget

    # Load the test files one by one and assert the content of the
    # outline explorer.
    expected_result = [['foo1.py'],
                       ['foo1.py', 'text1.txt'],
                       ['foo1.py', 'text1.txt', 'foo2.py']]
    for index, file in enumerate(test_files):
        editorstack.load(file)
        assert editorstack.get_current_filename() == file
        assert editorstack.get_stack_index() == index

        results = [item.text(0) for item in treewidget.get_visible_items()]
        assert results == expected_result[index]
        assert editorstack.get_stack_index() == index


def test_close_editor(editorstack, outlineexplorer, test_files):
    """
    Test that the content of the outline explorer is empty after the
    editorstack has been closed.

    Regression test for spyder-ide/spyder#7798.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget
    assert treewidget.get_visible_items()

    # Close the editor and assert that the outline explorer tree is empty.
    editorstack.close()
    assert not treewidget.get_visible_items()


def test_close_a_file(editorstack, outlineexplorer, test_files):
    """
    Test that the content of the outline explorer is updated corrrectly
    after a file has been closed in the editorstack.

    Regression test for spyder-ide/spyder#7798.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget

    # Close 'foo2.py' and assert that the content of the outline explorer
    # tree has been updated.
    editorstack.close_file(index=1)
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['foo1.py', 'foo2.py']


def test_sort_file_alphabetically(editorstack, outlineexplorer, test_files):
    """
    Test that the option to sort the files in alphabetical order in the
    outline explorer is working as expected.

    This feature was introduced in spyder-ide/spyder#8015.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['foo1.py', 'text1.txt', 'foo2.py']

    # Set the option to sort files alphabetically to True.
    treewidget.toggle_sort_files_alphabetically(True)
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['foo1.py', 'foo2.py', 'text1.txt']


def test_sync_file_order(editorstack, outlineexplorer, test_files):
    """
    Test that the order of the files in the Outline Explorer is updated when
    tabs are moved in the EditorStack.

    This feature was introduced in spyder-ide/spyder#8015.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['foo1.py', 'text1.txt', 'foo2.py']

    # Switch tab 1 with tab 2.
    editorstack.tabs.tabBar().moveTab(0, 1)
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['text1.txt', 'foo1.py', 'foo2.py']


# ---- Test single file mode
@pytest.mark.skipif(
    running_in_ci() or os.name == 'nt',
    reason="Fails on CIs and on Windows"
)
def test_toggle_off_show_all_files(editorstack, outlineexplorer, test_files,
                                   qtbot):
    """
    Test that toggling off the option to show all files in the Outline Explorer
    hide all root file items but the one corresponding to the currently
    selected Editor and assert that the remaning root file item is
    expanded correctly.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget
    assert editorstack.get_stack_index() == 0

    # Untoggle show all files option.
    treewidget.toggle_show_all_files(False)
    qtbot.wait(500)
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['foo1.py']


# ---- Test splits
def _get_symbols():
    return [
        get_document_symbol("Foo", lsp.SymbolKind.Class, 0, 2),
        get_document_symbol("bar", lsp.SymbolKind.Function, 3, 4),
    ]


@pytest.fixture
def split_files(editorstack, outlineexplorer, tmp_path, qtbot):
    """
    Function to open two files, answer their requests and split the stack.
    """
    def _split_files(symbols_before_split):
        outlineexplorer.treewidget.is_visible = True
        outlineexplorer.start_symbol_services("python")

        filenames = [tmp_path / "foo1.py", tmp_path / "foo2.py"]
        for filename in filenames:
            filename.write_text(
                "class Foo:\n    a = 1\n    b = 2\ndef bar():\n    pass\n"
            )

        stack = editorstack([str(filename) for filename in filenames])
        for finfo in stack.data:
            finfo.editor.completions_available = True
            finfo.editor.folding_supported = True

        def answer_requests():
            for finfo in stack.data:
                editor = finfo.editor
                editor.folding_sync_version = editor.text_version
                editor.symbols_sync_version = editor.text_version
                editor.process_symbols(_get_symbols())
                with qtbot.waitSignal(editor.sig_update_code_folding):
                    editor.handle_folding_range([lsp.FoldingRange(0, 2)])

        if symbols_before_split:
            answer_requests()

        stack.refresh()
        split = editorstack([])
        split.set_default_font(QFont())
        with record_requests(stack.data[0].editor) as requests:
            split.clone_from(stack)
            for finfo in stack.data:
                finfo.editor._process_server_requests()

        return stack, split, requests, answer_requests

    return _split_files


@pytest.mark.parametrize("symbols_before_split", [True, False])
def test_split_gets_symbols_and_folding(
    split_files, outlineexplorer, symbols_before_split
):
    """
    The files of a split have the symbols and folding of the original ones,
    and the split does not send the text of the files again.
    """
    stack, split, requests, answer_requests = split_files(
        symbols_before_split
    )
    assert requests == []

    if not symbols_before_split:
        answer_requests()

    treewidget = outlineexplorer.treewidget
    for current_stack in (split, stack):
        for index, finfo in enumerate(current_stack.data):
            current_stack.set_stack_index(index)
            current_stack.refresh()
            editor = finfo.editor
            assert editor.folding_panel.folding_regions == {1: 3}
            assert editor.classfuncdropdown._data == _get_symbols()

            root = treewidget.editor_items[editor.oe_proxy.get_id()]
            assert [ref.name for ref in root.children] == ["Foo", "bar"]


def test_split_after_cleaning_folding(split_files, editorstack):
    """A split doesn't get the folding that the original editor removed."""
    stack, *__ = split_files(True)
    stack.data[0].editor.cleanup_folding()

    split = editorstack([])
    split.set_default_font(QFont())
    split.clone_from(stack)
    assert split.data[0].editor.folding_panel.folding_regions == {}
    assert split.data[1].editor.folding_panel.folding_regions == {1: 3}


@pytest.mark.skipif(sys.platform.startswith('linux'), reason="Fails on Linux")
def test_single_file_sync(editorstack, outlineexplorer, test_files, qtbot):
    """
    Test that the content of the Outline Explorer is updated correctly
    when the current Editor in the Editorstack changes.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget
    treewidget.toggle_show_all_files(False)
    assert editorstack.get_stack_index() == 0

    # Select the last file in the Editorstack.
    with qtbot.waitSignal(editorstack.editor_focus_changed):
        editorstack.tabs.setCurrentIndex(2)
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['foo2.py']


def test_toggle_on_show_all_files(editorstack, outlineexplorer, test_files):
    """
    Test that toggling back the option to show all files, after the
    order of the files in the Editorstack was changed while it was in single
    file mode, show all the root file items in the correct order.
    """
    editorstack = editorstack(test_files)
    treewidget = outlineexplorer.treewidget
    treewidget.toggle_show_all_files(False)

    # Move the first file to the second position in the tabbar of the
    # Editorstack and toggle back the show all files option.
    editorstack.tabs.tabBar().moveTab(0, 1)
    treewidget.toggle_show_all_files(True)
    results = [item.text(0) for item in treewidget.get_visible_items()]
    assert results == ['text1.txt', 'foo1.py', 'foo2.py']


if __name__ == "__main__":
    pytest.main([os.path.basename(__file__), '-vv', '-rw'])
