# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""
Tests for the Outline explorer widgets.
"""

# Standard Libray Imports
import json
import os.path as osp
import sys
from unittest.mock import MagicMock

# Third party imports
from flaky import flaky
from lsprotocol import types as lsp
import pytest
from qtpy.QtCore import Qt, QTimer

# Local imports
from spyder.plugins.completion.api import SpyderSymbolKind
from spyder.plugins.outlineexplorer.editor import OutlineExplorerProxyEditor
from spyder.plugins.outlineexplorer.main_widget import (
    OutlineExplorerWidget, OutlineExplorerToolbuttons)
from spyder.plugins.outlineexplorer.widgets import SymbolStatus
from spyder.plugins.editor.widgets.codeeditor import CodeEditor


def _dicts_to_symbols(items):
    """Convert a list of SymbolInformation-like dicts to lsprotocol objects."""
    symbols = []
    for item in items:
        kind_val = item['kind']
        try:
            kind = lsp.SymbolKind(kind_val)
        except ValueError:
            # handle Spyder-specific symbol kinds that are not in the LSP spec
            kind = SpyderSymbolKind(kind_val)

        loc = item['location']
        rng = loc['range']
        symbols.append(
            lsp.SymbolInformation(
                name=item["name"],
                kind=kind,
                location=lsp.Location(
                    uri=loc["uri"],
                    range=lsp.Range(
                        start=lsp.Position(
                            line=rng["start"]["line"],
                            character=rng["start"]["character"],
                        ),
                        end=lsp.Position(
                            line=rng["end"]["line"],
                            character=rng["end"]["character"],
                        ),
                    ),
                ),
                container_name=item.get("containerName"),
            )
        )

    return symbols


# ---- Constants
HERE = osp.abspath(osp.dirname(__file__))
ASSETS = osp.join(HERE, 'assets')
SUFFIX = 'test_widgets'

AVAILABLE_CASES = ['text']
CASES = {
    case: {
        'file': osp.join(ASSETS, '{0}_{1}.py'.format(case, SUFFIX)),
        'data': osp.join(ASSETS, '{0}_{1}.json'.format(case, SUFFIX)),
        'tree': osp.join(ASSETS, '{0}_exp_{1}.json'.format(case, SUFFIX))
    }
    for case in AVAILABLE_CASES
}


# ---- Fixtures
@pytest.fixture
def create_outlineexplorer(qtbot):
    def _create_outlineexplorer(case, follow_cursor=False):
        case_info = CASES[case]
        filename = case_info['file']
        with open(case_info['file'], 'r') as f:
            text = f.read()

        with open(case_info['data'], 'r') as f:
            symbol_info = _dicts_to_symbols(json.load(f))

        with open(case_info['tree'], 'r') as f:
            expected_tree = json.load(f)

        code_editor = CodeEditor(None)
        code_editor.set_language('py', filename)
        code_editor.show()
        code_editor.set_text(text)

        editor = OutlineExplorerProxyEditor(code_editor, filename)
        plugin_mock = MagicMock()
        plugin_mock.NAME = 'outline_explorer'

        outlineexplorer = OutlineExplorerWidget(
            'outline_explorer', plugin_mock, None)
        outlineexplorer.setup()

        outlineexplorer.set_conf('show_fullpath', True)
        outlineexplorer.set_conf('show_comments', True)
        outlineexplorer.set_conf('group_cells', True)
        outlineexplorer.set_conf('display_variables', True)
        outlineexplorer.set_conf('follow_cursor', follow_cursor)

        outlineexplorer.register_editor(editor)
        outlineexplorer.set_current_editor(editor, False, False)
        outlineexplorer.show()
        outlineexplorer.setFixedSize(400, 350)
        outlineexplorer.treewidget.is_visible = True

        editor.update_outline_info(symbol_info)
        qtbot.addWidget(outlineexplorer)
        qtbot.addWidget(code_editor)
        return outlineexplorer, expected_tree
    return _create_outlineexplorer


# ---- Tests
@pytest.mark.parametrize('case', AVAILABLE_CASES)
def test_outline_explorer(case, create_outlineexplorer):
    """
    Test to assert the outline explorer is initializing correctly and
    is showing the expected number of items, the expected type of items, and
    the expected text for each item.
    """
    outlineexplorer, expected_tree = create_outlineexplorer(case)
    assert outlineexplorer

    outlineexplorer.treewidget.expandAll()
    tree_widget = outlineexplorer.treewidget

    root_item = tree_widget.get_top_level_items()[0]
    root_ref = root_item.ref
    filename = osp.basename(root_ref.name)
    root_tree = {filename: []}
    stack = [(root_tree[filename], node) for node in root_ref.children]

    while len(stack) > 0:
        parent_tree, node = stack.pop(0)
        this_tree = {node.name: [], 'kind': node.kind}
        parent_tree.append(this_tree)
        this_stack = [(this_tree[node.name], child) for child in node.children]
        stack = this_stack + stack

    assert root_tree == expected_tree


@pytest.mark.skipif(sys.platform == 'darwin', reason="Fails on Mac")
def test_go_to_cursor_position(create_outlineexplorer, qtbot):
    """
    Test that clicking on the 'Go to cursor position' button located in the
    toolbar of the outline explorer is working as expected.

    Regression test for spyder-ide/spyder#7729.
    """
    outlineexplorer, _ = create_outlineexplorer('text')

    # Move the mouse cursor in the editor to line 15
    editor = outlineexplorer.treewidget.current_editor
    editor._editor.go_to_line(15)
    assert editor._editor.get_text_line(14) == "    def inner():"

    # Click on the 'Go to cursor position' button of the outline explorer's
    # toolbar :
    assert outlineexplorer.treewidget.currentItem() is None
    qtbot.mouseClick(
        outlineexplorer.get_toolbutton(OutlineExplorerToolbuttons.GoToCursor),
        Qt.LeftButton)
    assert outlineexplorer.treewidget.currentItem().text(0) == 'inner'


@flaky(max_runs=10)
def test_follow_cursor(create_outlineexplorer, qtbot):
    """
    Test that the cursor is followed.
    """
    outlineexplorer, _ = create_outlineexplorer('text', follow_cursor=True)

    # Move the mouse cursor in the editor to line 52
    editor = outlineexplorer.treewidget.current_editor
    editor._editor.go_to_line(52)
    assert editor._editor.get_text_line(51) == "        super().__init__()"

    # __init__ is collapsed
    assert outlineexplorer.treewidget.currentItem().text(0) == '__init__'

    # Go to cursor to open the cursor
    qtbot.mouseClick(
        outlineexplorer.get_toolbutton(OutlineExplorerToolbuttons.GoToCursor),
        Qt.LeftButton)

    # Check if follows
    editor._editor.go_to_line(1)
    text = outlineexplorer.treewidget.currentItem().text(0)
    assert text == CASES['text']['file']

    editor._editor.go_to_line(37)
    assert editor._editor.get_text_line(36) == "# %%%% cell level 3"
    assert outlineexplorer.treewidget.currentItem().text(0) == 'cell level 3'


@flaky(max_runs=10)
def test_go_to_cursor_position_with_new_file(create_outlineexplorer, qtbot):
    """
    Test that clicking on the 'Go to cursor position' button located in the
    toolbar of the outline explorer is working as expected for newly created
    files.

    Regression test for spyder-ide/spyder#8510.
    """
    # text = "# -*- coding: utf-8 -*-\nSome newly created\nPython file."
    outlineexplorer, _ = create_outlineexplorer('text')

    # Click on the 'Go to cursor position' button of the outline explorer's
    # toolbar :
    filename = CASES['text']['file']
    qtbot.mouseClick(
        outlineexplorer.get_toolbutton(OutlineExplorerToolbuttons.GoToCursor),
        Qt.LeftButton)
    assert outlineexplorer.treewidget.currentItem().text(0) == filename


@flaky(max_runs=10)
def test_go_to_last_item(create_outlineexplorer, qtbot):
    """
    Test that clicking on the 'Go to cursor position' button located in the
    toolbar of the outline explorer is working as expected when the cursor
    is located in the editor under the last item of the outline tree widget.

    Regression test for spyder-ide/spyder#7744.
    """
    outlineexplorer, _ = create_outlineexplorer('text')

    # Move the mouse cursor in the editor to the last line :
    editor = outlineexplorer.treewidget.current_editor
    line_count = editor._editor.document().blockCount() - 2
    editor._editor.go_to_line(line_count)
    assert editor._editor.get_text_line(line_count) == "        pass"

    # Click on the 'Go to cursor position' button of the outline explorer's
    # toolbar :
    qtbot.mouseClick(
        outlineexplorer.get_toolbutton(OutlineExplorerToolbuttons.GoToCursor),
        Qt.LeftButton)
    assert outlineexplorer.treewidget.currentItem().text(0) == 'method1'


@flaky(max_runs=10)
def test_display_variables(create_outlineexplorer, qtbot):
    """
    Test that clicking on the 'Display variables and attributes' button located in the
    toolbar of the outline explorer is working as expected by updating the tree widget.

    Regression test for spyder-ide/spyder#21456.
    """
    outlineexplorer, _ = create_outlineexplorer('text')

    editor = outlineexplorer.treewidget.current_editor
    state = outlineexplorer.treewidget.display_variables

    editor_id = editor.get_id()

    initial_tree = outlineexplorer.treewidget.editor_tree_cache[editor_id]

    outlineexplorer.treewidget.toggle_variables(not state)

    first_toggle_tree = outlineexplorer.treewidget.editor_tree_cache[editor_id]

    assert first_toggle_tree != initial_tree

    outlineexplorer.treewidget.toggle_variables(state)

    second_toggle_tree = outlineexplorer.treewidget.editor_tree_cache[editor_id]

    assert (second_toggle_tree != first_toggle_tree) and (
        second_toggle_tree == initial_tree)


def _create_symbols(positions, kind=lsp.SymbolKind.Function):
    """Create symbols from a dict of names and their first and last lines."""
    symbols = []
    for name, (start, end) in positions.items():
        symbol_range = lsp.Range(
            start=lsp.Position(line=start, character=0),
            end=lsp.Position(line=end, character=0),
        )
        symbols.append(
            lsp.DocumentSymbol(
                name=name,
                kind=kind,
                range=symbol_range,
                selection_range=symbol_range,
            )
        )
    return symbols


def _get_items(treewidget):
    """Get the text, tooltip and parent's text of the items of the tree."""
    return [
        (item.text(0), item.toolTip(0), item.parent.text(0))
        for item in treewidget.get_items()
    ]


def test_add_symbols_does_not_visit_all_siblings(
    create_outlineexplorer, mocker
):
    """The work to add a symbol doesn't grow with the number of siblings."""
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    reads = []

    def get_position(symbol):
        reads.append(symbol)
        return symbol.__dict__['position']

    def set_position(symbol, value):
        symbol.__dict__['position'] = value

    mocker.patch.object(
        SymbolStatus,
        'position',
        property(get_position, set_position),
        create=True,
    )
    n_symbols = 400
    treewidget.current_editor.update_outline_info(
        _create_symbols({f'f{i}': (2 * i, 2 * i) for i in range(n_symbols)})
    )

    assert len(treewidget.get_items()) == n_symbols
    assert len(reads) < 50 * n_symbols


def test_symbols_of_one_line_keep_their_order(create_outlineexplorer):
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    treewidget.current_editor.update_outline_info(
        _create_symbols({'a': (0, 0), 'b': (1, 1), 'c': (1, 3), 'd': (2, 2)})
    )

    root = treewidget.get_top_level_items()[0].ref
    assert [child.index for child in root.children] == [0, 1, 2]
    assert [child.name for child in root.children] == ['a', 'c', 'b']
    assert [child.name for child in root.children[1].children] == ['d']


def test_moved_symbols_keep_their_items(create_outlineexplorer):
    """Symbols that only change their lines don't rebuild the tree."""
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    editor = treewidget.current_editor
    editor.update_outline_info(
        _create_symbols({'A': (0, 5), 'method': (1, 2), 'B': (7, 9)})
    )
    items = treewidget.get_items()
    items[0].setExpanded(True)
    items[2].setExpanded(False)
    treewidget.setCurrentItem(items[1])

    # Add a line in A below its method
    editor.update_outline_info(
        _create_symbols({'A': (0, 6), 'method': (1, 2), 'B': (8, 10)})
    )

    current_items = treewidget.get_items()
    assert len(items) == len(current_items)
    assert all(old is new for old, new in zip(items, current_items))
    assert [item.ref.position for item in items] == [(0, 6), (1, 2), (8, 10)]
    assert [item.isExpanded() for item in items] == [True, False, False]
    assert treewidget.currentItem() is items[1]
    assert 'B' in items[2].toolTip(0) and '9' in items[2].toolTip(0)

    # The cursor position gives the moved item
    editor._editor.go_to_line(9)
    assert treewidget.get_item_at_cursor() is items[2]


@pytest.mark.parametrize(
    'positions',
    [
        # B enters A
        {'A': (0, 9), 'method': (1, 2), 'B': (7, 9)},
        # The method leaves A
        {'A': (0, 1), 'method': (1, 2), 'B': (7, 9)},
        # All of them start on the same line
        {'A': (0, 5), 'method': (0, 5), 'B': (0, 9)},
        # A symbol gets another name
        {'A': (0, 5), 'other': (1, 2), 'B': (7, 9)},
        # New and removed symbols
        {'A': (0, 5), 'method': (1, 2), 'new': (3, 4), 'B': (7, 9)},
        {'A': (0, 5), 'B': (7, 9)},
    ],
)
def test_changed_symbols_rebuild_the_tree(create_outlineexplorer, positions):
    """The tree of an update equals the one built from the start."""
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    editor = treewidget.current_editor

    editor.update_outline_info([])
    editor.update_outline_info(_create_symbols(positions))
    expected = _get_items(treewidget)
    assert len(expected) == len(positions)

    editor.update_outline_info(
        _create_symbols({'A': (0, 5), 'method': (1, 2), 'B': (7, 9)})
    )
    editor.update_outline_info(_create_symbols(positions))
    assert _get_items(treewidget) == expected


def test_follow_cursor_only_when_the_item_changes(
    create_outlineexplorer, mocker
):
    """Cursor moves in the current symbol or with a hidden pane do nothing."""
    outlineexplorer, _ = create_outlineexplorer('text', follow_cursor=True)
    treewidget = outlineexplorer.treewidget
    code_editor = treewidget.current_editor._editor
    code_editor.go_to_line(52)
    assert treewidget.currentItem().text(0) == '__init__'

    scroll = mocker.spy(treewidget, 'scrollToItem')
    for column in range(5):
        code_editor.sig_cursor_position_changed.emit(51, column)
    assert scroll.call_count == 0

    treewidget.change_visibility(False)
    code_editor.go_to_line(37)
    assert scroll.call_count == 0
    assert treewidget.currentItem().text(0) == '__init__'

    treewidget.change_visibility(True)
    assert scroll.call_count == 1
    assert treewidget.currentItem().text(0) == 'cell level 3'

    # The button always shows the item
    treewidget.go_to_cursor_position()
    assert scroll.call_count == 2


def test_updated_tree_is_not_marked_as_outdated(
    create_outlineexplorer, mocker
):
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    editor = treewidget.current_editor
    assert editor.is_tree_updated

    # Giving focus to the editor doesn't process the symbols again
    update_tree = mocker.spy(treewidget, 'update_tree')
    treewidget.set_current_editor(editor, False)
    assert update_tree.call_count == 0

    # Symbols that arrive while the pane is hidden are processed later
    treewidget.is_visible = False
    editor.update_outline_info(_create_symbols({'a': (0, 1)}))
    assert not editor.is_tree_updated
    treewidget.change_visibility(True)
    assert editor.is_tree_updated
    assert [item.text(0) for item in treewidget.get_items()] == ['a']


def test_renamed_file_is_marked_as_outdated(create_outlineexplorer):
    """The items of a renamed file are removed until its symbols arrive."""
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    editor = treewidget.current_editor
    n_items = len(treewidget.get_items())

    treewidget.file_renamed(editor, 'renamed.py')
    assert treewidget.get_items() == []
    treewidget.set_current_editor(editor, False)
    treewidget.change_visibility(True)
    assert len(treewidget.get_items()) == n_items


def test_repeated_start_of_symbol_services(create_outlineexplorer):
    """Starting the services of a language again does not duplicate it."""
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    timers = treewidget.findChildren(QTimer)

    for __ in range(3):
        outlineexplorer.start_symbol_services('python')

    assert outlineexplorer.get_supported_languages() == ['python']
    assert len(treewidget.findChildren(QTimer)) == len(timers) + 1

    outlineexplorer.stop_symbol_services('python')
    assert outlineexplorer.get_supported_languages() == []


def test_update_editors_waits_for_symbols(
        create_outlineexplorer, qtbot):
    """
    A file without symbols does not delay the others nor keep the timer
    running, and its tree is updated when its symbols arrive.
    """
    outlineexplorer, _ = create_outlineexplorer('text')
    treewidget = outlineexplorer.treewidget
    symbols = treewidget.current_editor.info

    editors = []
    for name in ('late.py', 'ready.py'):
        code_editor = CodeEditor(None)
        qtbot.addWidget(code_editor)
        code_editor.set_language('py', name)
        editor = OutlineExplorerProxyEditor(code_editor, name)
        outlineexplorer.register_editor(editor)
        editors.append(editor)

    late, ready = editors
    ready.update_outline_info(symbols)

    def child_count(editor):
        root = treewidget.editor_items[editor.get_id()]
        return root.node.childCount()

    outlineexplorer.start_symbol_services('python')
    qtbot.waitUntil(lambda: child_count(ready) > 0)

    timer = treewidget.update_timers['python']
    qtbot.waitUntil(lambda: not timer.isActive())
    assert not treewidget.starting['python']
    assert child_count(late) == 0

    late.update_outline_info(symbols)
    qtbot.waitUntil(lambda: child_count(late) == child_count(ready))
    qtbot.waitUntil(lambda: not timer.isActive())
    assert treewidget.editors_to_update['python'] == []


if __name__ == "__main__":
    import os
    pytest.main(['-x', os.path.basename(__file__), '-v', '-rw'])
