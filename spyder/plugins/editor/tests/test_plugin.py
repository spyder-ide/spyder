# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) 2009- Spyder Project Contributors
#
# Distributed under the terms of the MIT License
# (see spyder/__init__.py for details)
# -----------------------------------------------------------------------------

"""Tests for the Editor plugin."""

# Standard library imports
import os
import os.path as osp
import pathlib
import shutil
import sys

# Third party imports
from lsprotocol import types as lsp
from qtpy.QtCore import QObject, QSize, Qt, Signal
from qtpy.QtGui import QColor, QFontMetrics, QPainter
from qtpy.QtWidgets import QApplication
import pytest

# Local imports
from spyder.api.plugins import Plugins
from spyder.config.base import running_in_ci
from spyder.plugins.debugger.panels.debuggerpanel import DebuggerPanel
from spyder.plugins.editor.api.panel import Panel, PanelPosition
from spyder.plugins.editor.utils.autosave import AutosaveForPlugin
from spyder.plugins.editor.widgets.editorstack import (
    editorstack as editor_module,
)
from spyder.plugins.editor.widgets.codeeditor import CodeEditor
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.run.api import RunContext
from spyder.utils.misc import getcwd_or_home
from spyder.utils.sourcecode import get_eol_chars, get_eol_chars_from_os_name


# =============================================================================
# ---- External panel example
# =============================================================================
class EmojiPanel(Panel):
    """Example external panel."""

    def __init__(self):
        """Initialize panel."""
        Panel.__init__(self)
        self.setMouseTracking(True)
        self.scrollable = True

    def sizeHint(self):
        """Override Qt method.
        Returns the widget size hint (based on the editor font size).
        """
        fm = QFontMetrics(self.editor.font())
        size_hint = QSize(fm.height(), fm.height())
        if size_hint.width() > 16:
            size_hint.setWidth(16)
        return size_hint

    def _draw_red(self, top, painter):
        """Draw emojis.

        Arguments
        ---------
        top: int
            top of the line to draw the emoji
        painter: QPainter
            QPainter instance
        """
        painter.setPen(QColor("white"))
        font_height = self.editor.fontMetrics().height()
        painter.drawText(
            0,
            top,
            self.sizeHint().width(),
            font_height,
            int(Qt.AlignRight | Qt.AlignBottom),
            "👀",
        )

    def paintEvent(self, event):
        """Override Qt method.
        Paint emojis.
        """
        super().paintEvent(event)
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.editor.sideareas_color)
        for top, __, __ in self.editor.visible_blocks:
            self._draw_red(top, painter)


# =============================================================================
# ---- Tests
# =============================================================================
def test_basic_initialization(editor_plugin):
    """Test Editor plugin initialization."""
    editor = editor_plugin

    # Assert that editor exists
    assert editor is not None


@pytest.mark.parametrize(
    'last_focused_filename, expected_current_filename',
    [('other_file.py', 'file1.py'),
     ('file1.py', 'file1.py'),
     ('file2.py', 'file2.py'),
     ('file4.py', 'file4.py')
     ])
def test_setup_open_files(editor_plugin_open_files, last_focused_filename,
                          expected_current_filename):
    """Test Editor plugin open files setup.

    Test that the file order is preserved during the Editor plugin setup and
    that the current file correspond to the last focused file.
    """
    editor_factory = editor_plugin_open_files
    editor, expected_filenames, expected_current_filename = (
        editor_factory(last_focused_filename, expected_current_filename))

    current_filename = editor.get_current_editorstack().get_current_filename()
    current_filename = osp.normcase(current_filename)
    assert current_filename == expected_current_filename
    filenames = editor.get_current_editorstack().get_filenames()
    filenames = [osp.normcase(f) for f in filenames]
    assert filenames == expected_filenames


def test_restore_open_files(qtbot, editor_plugin_open_files):
    """Test restoring of opened files without Projects plugin"""
    editor_factory = editor_plugin_open_files
    editor, expected_filenames, expected_current_filename = (
        editor_factory(None, None))

    # Pre-condition: Projects plugin is disabled
    assert editor.get_plugin(Plugins.Projects, error=False) is None

    # `expected_filenames` is modified. A copy is required because
    # `expected_filenames` and `editor.get_conf("filesnames")` are the same
    # object.
    expected_filenames = expected_filenames.copy()
    assert expected_filenames is not editor.get_conf("filenames")
    for i in range(2):
        filename = expected_filenames.pop()
        editor.close_file_from_name(filename)

    # Create editor window to check its restored
    editor.get_widget().create_new_window()

    # Close editor and check that opened files are saved
    editor.on_close()
    filenames = [osp.normcase(f) for f in editor.get_conf("filenames")]
    assert filenames == expected_filenames

    # “Re-open” editor and check the opened files are restored
    editor.setup_open_files(close_previous_files=True)
    filenames = editor.get_current_editorstack().get_filenames()
    filenames = [osp.normcase(f) for f in filenames]
    assert filenames == expected_filenames

    # Check editor windows are restored too
    assert len(editor.get_widget().editorwindows) == 1


def test_setup_open_files_cleanprefs(editor_plugin_open_files):
    """Test that Editor successfully opens files if layout is not defined.

    Regression test for spyder-ide/spyder#8458.
    """
    editor_factory = editor_plugin_open_files
    editor, expected_filenames, expected_current_filename = (
        editor_factory(None, None))

    filenames = editor.get_current_editorstack().get_filenames()
    filenames = [osp.normcase(f) for f in filenames]
    assert filenames == expected_filenames
    current_filename = editor.get_current_editorstack().get_current_filename()
    current_filename = osp.normcase(current_filename)
    assert current_filename == expected_current_filename


def test_open_untitled_files(editor_plugin_open_files):
    """
    Test for checking the counter of the untitled files is starting
    correctly when there is one or more `untitledx.py` files saved.

    Regression test for spyder-ide/spyder#7831
    """
    editor_factory = editor_plugin_open_files
    editor, expected_filenames, expected_current_filename = (
        editor_factory(None, None))

    editor.new()
    filenames = editor.get_current_editorstack().get_filenames()
    new_filename = filenames[-1]
    assert 'untitled5.py' in new_filename


def test_renamed_tree(editor_plugin, mocker):
    """Test editor.renamed_tree().

    This tests that the file renaming functions are called correctly,
    but does not test that all the renaming happens in File Explorer,
    Project Explorer, and Editor widget as those aren't part of the plugin.
    """
    editor = editor_plugin
    editor_main_widget = editor.get_widget()
    mocker.patch.object(editor_main_widget, 'get_filenames')
    mocker.patch.object(editor_main_widget, 'renamed')
    if os.name == "nt":
        filenames = [r'C:\test\directory\file1.py',
                     r'C:\test\directory\file2.txt',
                     r'C:\home\spyder\testing\file3.py',
                     r'C:\test\directory\file4.rst']
        expected = [r'C:\test\dir\file1.py',
                    r'C:\test\dir\file2.txt',
                    r'C:\home\spyder\testing\file3.py',
                    r'C:\test\dir\file4.rst']
        sourcedir = r'C:\test\directory'
        destdir = r'C:\test\dir'
    else:
        filenames = ['/test/directory/file1.py',
                     '/test/directory/file2.txt',
                     '/home/spyder/testing/file3.py',
                     '/test/directory/file4.rst']
        expected = ['/test/dir/file1.py',
                    '/test/dir/file2.txt',
                    '/home/spyder/testing/file3.py',
                    '/test/dir/file4.rst']
        sourcedir = '/test/directory'
        destdir = '/test/dir'

    editor_main_widget.get_filenames.return_value = filenames

    editor_main_widget.renamed_tree(sourcedir, destdir)
    assert editor_main_widget.renamed.call_count == 3
    for file in [0, 1, 3]:
        editor_main_widget.renamed.assert_any_call(
            source=filenames[file],
            dest=expected[file]
        )


def test_no_template(editor_plugin):
    """
    Test that new files can be opened when no template is found.
    """
    editor = editor_plugin

    # Move template to another file to simulate the lack of it
    template = editor.get_widget().TEMPLATE_PATH
    shutil.move(template, osp.join(osp.dirname(template), 'template.py.old'))

    # Open a new file
    editor.new()

    # Get contents
    code_editor = editor.get_widget().get_focus_widget()
    contents = code_editor.get_text('sof', 'eof')

    # Assert contents are empty
    assert not contents

    # Revert template back
    shutil.move(osp.join(osp.dirname(template), 'template.py.old'), template)


def test_editor_has_autosave_component(editor_plugin):
    """Test that Editor includes an AutosaveForPlugin."""
    editor = editor_plugin
    assert isinstance(editor.get_widget().autosave, AutosaveForPlugin)


def test_autosave_component_do_autosave(editor_plugin, mocker):
    """Test that AutosaveForPlugin's do_autosave() calls the current editor
    stack's autosave_all()."""
    editor = editor_plugin
    editorStack = editor.get_current_editorstack()
    mocker.patch.object(editorStack.autosave, 'autosave_all')
    editor.get_widget().autosave.do_autosave()
    assert editorStack.autosave.autosave_all.called


def test_editorstacks_share_autosave_data(editor_plugin, qtbot):
    """Check that two EditorStacks share the same autosave data."""
    editor = editor_plugin.get_widget()
    editor.editorsplitter.split()
    assert len(editor.editorstacks) == 2
    autosave1 = editor.editorstacks[0].autosave
    autosave2 = editor.editorstacks[1].autosave
    assert autosave1.name_mapping is autosave2.name_mapping
    assert autosave1.file_hashes is autosave2.file_hashes


# The mock_RecoveryDialog fixture needs to be called before setup_editor, so
# it needs to be mentioned first
def test_editor_calls_recoverydialog_exec_if_nonempty(
    mock_RecoveryDialog, editor_plugin
):
    """
    Check that the editor tries to exec a recovery dialog before the main
    window is visible.
    """
    editor_plugin.before_mainwindow_visible()
    assert mock_RecoveryDialog.return_value.exec_if_nonempty.called


def test_closing_editor_plugin_stops_autosave_timer(editor_plugin):
    editor = editor_plugin
    assert editor.get_widget().autosave.timer.isActive()
    editor.get_widget().close()
    assert not editor.get_widget().autosave.timer.isActive()


def test_renamed_propagates_to_autosave(editor_plugin_open_files, mocker):
    """Test that editor.renamed() propagates info to autosave component if,
    and only if, renamed file is open in editor.

    Regression test for spyder-ide/spyder#11348"""
    editor_factory = editor_plugin_open_files
    editor, expected_filenames, expected_current_filename = (
        editor_factory(None, None))

    editorstack = editor.get_current_editorstack()
    mocker.patch.object(editorstack, 'rename_in_data')
    mocker.patch.object(editorstack.autosave, 'file_renamed')

    # Test renaming a file that is not opened in the editor
    editor.renamed('nonexisting', 'newname')
    assert not editorstack.autosave.file_renamed.called

    # Test renaming a file that is opened in the editor
    filename = editorstack.get_filenames()[0]
    editor.renamed(filename, 'newname')
    assert editorstack.autosave.file_renamed.called


def test_go_to_prev_next_cursor_position(editor_plugin, python_files):
    """
    Test the previous and next cursor position feature of the Editor.

    Regression test for spyder-ide/spyder#8000.
    """
    filenames, tmpdir = python_files
    main_widget = editor_plugin.get_widget()
    editorstack = editor_plugin.get_current_editorstack()

    expected_cursor_undo_history = []
    assert main_widget.cursor_undo_history == expected_cursor_undo_history
    # Load the Python test files (4).
    editor_plugin.load(filenames)
    # Open a new file.
    editor_plugin.new()
    # Go to the third file.
    editorstack.set_stack_index(2)
    # Move the cursor within the third file. Note that this new position is
    # not added to the cursor position history.
    editorstack.get_current_editor().set_cursor_position(5)
    # Note that we use the filenames from the editor to define the expected
    # results because those returned by the python_files fixture are
    # normalized, so this would cause issues when assessing the results.
    filenames = editor_plugin.get_filenames()
    expected_cursor_undo_history = [
        (filenames[0], 0),
        (filenames[-1], len(editorstack.data[-1].get_source_code())),
        (filenames[2], 5)
        ]
    for history, expected_history in zip(main_widget.cursor_undo_history,
                                         expected_cursor_undo_history):
        assert history[0] == expected_history[0]
        # history[1] is a tuple of editor.all_cursor(s)
        # only a single cursor is expected for this test
        assert history[1][0].position() == expected_history[1]

    # Navigate to previous and next cursor positions.

    # The last entry in the cursor position history is overridden by the
    # current cursor position when going to previous or next cursor position,
    # so we need to update the last item of the expected_cursor_undo_history.
    expected_cursor_undo_history[-1] = (filenames[2], 5)

    cursor_index_moves = [-1, 1, 1, -1, -1, -1, 1, -1]
    expected_cursor_pos_indexes = [1, 2, 2, 1, 0, 0, 1, 0]
    for move, index in zip(cursor_index_moves, expected_cursor_pos_indexes):
        if move == -1:
            main_widget.go_to_previous_cursor_position()
        elif move == 1:
            main_widget.go_to_next_cursor_position()
        assert len(main_widget.cursor_undo_history) - 1 == index
        assert (editor_plugin.get_current_filename(),
                editor_plugin.get_current_editor().get_position('cursor')
                ) == expected_cursor_undo_history[index]

    for history, expected_history in zip(main_widget.cursor_undo_history,
                                         expected_cursor_undo_history[:1]):
        assert history[0] == expected_history[0]
        assert history[1][0].position() == expected_history[1]
    for history, expected_history in zip(main_widget.cursor_redo_history,
                                         expected_cursor_undo_history[:0:-1]):
        assert history[0] == expected_history[0]
        assert history[1][0].position() == expected_history[1]

    # So we are now expected to be at index 0 in the cursor position history.
    # From there, we go to the fourth file.
    editorstack.set_stack_index(3)

    # We expect that our last action caused the cursor position history to
    # be stripped from the current cursor position index and that the
    # new cursor position is added at the end of the cursor position history.
    expected_cursor_undo_history = expected_cursor_undo_history[:1]
    expected_cursor_undo_history.append((filenames[3], 0))

    for history, expected_history in zip(main_widget.cursor_undo_history,
                                         expected_cursor_undo_history):
        assert history[0] == expected_history[0]
        assert history[1][0].position() == expected_history[1]
    assert main_widget.cursor_redo_history == []


def test_cursor_history_is_bounded(editor_plugin, python_files):
    """The cursor position history keeps only its last entries."""
    filenames, __ = python_files
    main_widget = editor_plugin.get_widget()
    editor_plugin.load(filenames[0])
    editor = editor_plugin.get_current_editor()
    length = main_widget.CURSOR_HISTORY_LENGTH
    line_count = length + 50
    editor.set_text('\n' * line_count)

    for line in range(line_count):
        editor.go_to_line(line + 1)

    def current_line():
        return editor.textCursor().blockNumber()

    assert len(main_widget.cursor_undo_history) == length

    # Go back to the oldest entry, stay there and return to the last one
    for __ in range(length + 5):
        main_widget.go_to_previous_cursor_position()
    assert current_line() == line_count - length

    for __ in range(length + 5):
        main_widget.go_to_next_cursor_position()
    assert current_line() == line_count - 1
    assert len(main_widget.cursor_undo_history) == length
    assert main_widget.cursor_redo_history == []


def test_open_and_close_lsp_requests(editor_plugin_open_files, mocker):
    """
    Test that we send the right LSP requests when opening and closing
    files.
    """
    # Patch methods whose calls we want to check
    mocker.patch.object(CodeEditor, "document_did_open")
    mocker.patch.object(CodeEditor, "notify_close")

    # Create files
    editor_factory = editor_plugin_open_files
    editor, expected_filenames, expected_current_filename = (
        editor_factory(None, None))

    # Assert that we called document_did_open once per file
    assert CodeEditor.document_did_open.call_count == 5

    # Generate a vertical split
    editorstack = editor.get_current_editorstack()
    editorstack.sig_split_vertically.emit()

    # Assert the current codeeditor has is_cloned as True
    codeeditor = editor.get_current_editor()
    assert codeeditor.is_cloned

    # Assert the number of calls to document_did_open is exactly the
    # same as before.
    assert CodeEditor.document_did_open.call_count == 5

    # Close cloned editor to verify that notify_close is called from it.
    assert CodeEditor.notify_close.call_count == 0
    editorstack = editor.get_current_editorstack()
    editorstack.close_file()
    assert CodeEditor.notify_close.call_count == 2

    # Assert focus is left in the cloned editorstack
    assert editorstack.get_current_editor().is_cloned

    # Close cloned editorstack to verify that notify_close is not called
    editorstack.close_split()
    assert CodeEditor.notify_close.call_count == 2


def test_documents_request_resends_open_documents(
    editor_plugin_open_files, mocker
):
    """
    A documents request sends didOpen once per open file, while a capabilities
    change sends None.
    """
    editor, expected_filenames, _ = editor_plugin_open_files(None, None)
    editor.get_current_editorstack().sig_split_vertically.emit()

    class LanguageServicesSignals(QObject):
        sig_capabilities_changed = Signal(object, object)
        sig_documents_requested = Signal(object)
        sig_language_stopped = Signal(object)
        sig_diagnostics = Signal(object)
        sig_open_file_requested = Signal(str)

    language_services = LanguageServicesSignals()
    original_get_plugin = editor.get_plugin
    mocker.patch.object(
        editor,
        "get_plugin",
        side_effect=lambda name, error=True: (
            language_services
            if name == Plugins.LanguageServices
            else original_get_plugin(name, error)
        ),
    )
    requests_target = editor.get_widget().language_services
    editor.on_language_services_available()
    editor.get_widget().set_language_services(requests_target)
    mocker.patch.object(CodeEditor, "document_did_open")

    language_services.sig_capabilities_changed.emit(
        Language.PYTHON, lsp.ServerCapabilities()
    )
    assert CodeEditor.document_did_open.call_count == 0

    language_services.sig_documents_requested.emit(Language.PYTHON)
    assert CodeEditor.document_did_open.call_count == len(expected_filenames)


def test_open_documents_are_read_from_the_original_editors(
    editor_plugin_open_files,
):
    editor, _, _ = editor_plugin_open_files(None, None)
    editor.get_current_editorstack().sig_split_vertically.emit()
    widget = editor.get_widget()

    codeeditor = next(
        finfo.editor
        for editorstack in widget.editorstacks
        for finfo in editorstack.data
        if not finfo.editor.is_cloned
    )
    codeeditor.set_text("first\nsecond")
    codeeditor.set_eol_chars(eol_chars="\r\n")
    uri = codeeditor.document_uri
    document = widget.get_open_document(uri)
    assert document.text == "first\r\nsecond"
    assert (document.uri, document.language_id) == (uri, "python")
    assert document.version == codeeditor.text_version
    assert widget.get_open_document_line(uri, 1) == "second"
    assert widget.get_open_document_line(uri, 2) is None
    assert widget.get_open_document("file:///not_open.py") is None
    assert widget.get_open_document_line("file:///not_open.py", 0) is None


@pytest.mark.parametrize('os_name', ['nt', 'mac', 'posix'])
def test_toggle_eol_chars(editor_plugin, python_files, qtbot, os_name):
    """
    Check that changing eol chars from the 'Convert end-of-line characters'
    menu works as expected.
    """
    filenames, tmpdir = python_files
    editorstack = editor_plugin.get_current_editorstack()

    # Load a test file
    fname = filenames[0]
    editor_plugin.load(fname)
    qtbot.wait(500)
    codeeditor = editor_plugin.get_current_editor()

    # Ensure the editor's current eol differs from the target one, so that
    # toggling actually changes it (and thus marks the document as modified).
    # Without this the test is order-dependent: it only passes when a previous
    # parametrization saved the file with a non-matching eol, and fails when
    # run in isolation on a platform whose native eol equals os_name.
    other_eol = '\r\n' if os_name != 'nt' else '\n'
    codeeditor.set_eol_chars(eol_chars=other_eol)
    codeeditor.document().setModified(False)

    # Change to a different eol, save and check that file has the right eol.
    editor_plugin.get_widget().toggle_eol_chars(os_name, True)
    assert codeeditor.document().isModified()
    editorstack.save()
    with open(fname, mode='r', newline='') as f:
        text = f.read()
    assert get_eol_chars(text) == get_eol_chars_from_os_name(os_name)


@pytest.mark.order(1)
@pytest.mark.parametrize('os_name', ['nt', 'mac', 'posix'])
def test_save_with_preferred_eol_chars(editor_plugin, python_files, qtbot,
                                       os_name):
    """Check that saving files with preferred eol chars works as expected."""
    filenames, tmpdir = python_files
    editorstack = editor_plugin.get_current_editorstack()
    eol_lookup = {'posix': 'LF', 'nt': 'CRLF', 'mac': 'CR'}

    # Check default options value are set
    qtbot.waitUntil(
        lambda:
            not editorstack.convert_eol_on_save
            and editorstack.convert_eol_on_save_to == 'LF'
    )


    # Load a test file
    fname = filenames[0]
    editor_plugin.load(fname)
    qtbot.wait(500)
    codeeditor = editor_plugin.get_current_editor()

    # Set options
    editor_plugin.set_conf('convert_eol_on_save', True)
    editor_plugin.set_conf('convert_eol_on_save_to', eol_lookup[os_name])
    qtbot.waitUntil(
        lambda:
            editorstack.convert_eol_on_save
            and editorstack.convert_eol_on_save_to == eol_lookup[os_name]
    )

    # Set file as dirty, save it and check that it has the right eol.
    codeeditor.document().setModified(True)
    editorstack.save()
    with open(fname, mode='r', newline='') as f:
        text = f.read()
    assert get_eol_chars(text) == get_eol_chars_from_os_name(os_name)


def test_save_with_os_eol_chars(editor_plugin, mocker, qtbot, tmpdir):
    """Check that saving new files uses eol chars according to OS."""
    editorstack = editor_plugin.get_current_editorstack()

    # Mock output of save file dialog.
    fname = osp.join(tmpdir, 'test_eol_chars.py')
    mocker.patch.object(editor_module, 'getsavefilename')
    editor_module.getsavefilename.return_value = (fname, '')

    # Load new, empty file
    editor_plugin.new()
    qtbot.wait(500)
    codeeditor = editor_plugin.get_current_editor()

    # Write some blank lines on it.
    for __ in range(3):
        qtbot.keyClick(codeeditor, Qt.Key_Return)

    # Save file and check that it has the right eol.
    editorstack.save()
    with open(fname, mode='r', newline='') as f:
        text = f.read()

    assert get_eol_chars(text) == os.linesep


def test_export_with_formatting(editor_plugin, mocker, qtbot, tmp_path):
    """Check that exporting with formatting works as expected."""
    editorstack = editor_plugin.get_current_editorstack()

    fname_full_path = tmp_path / "rich_text_test.py"
    
    with open(fname_full_path, "w", encoding="utf-8") as f:
        f.write(
            "# -*- coding: utf-8 -*-\n"
            "print('string with non ascii: μ Δ ⇇')\n"
            "x = {'value requiring html escape': '& / \\'}"
        )

    rtf_fname = str(fname_full_path.with_suffix(".rtf"))
    html_fname = str(fname_full_path.with_suffix(".html"))
    
    mocker.patch.object(editor_module, 'getsavefilename')

    # Load a test file
    editor_plugin.load(str(fname_full_path))
    qtbot.wait(500)
    
    #export to rtf
    editor_module.getsavefilename.return_value = (rtf_fname, '')
    editorstack.export_rtf()
    qtbot.wait(500)
    
    # check generated file
    assert pathlib.Path(rtf_fname).is_file()
    with open(rtf_fname, mode='rb') as f:
        text = f.read()
    # assert rtf file has some colors used
    assert b"{\\colortbl;" in text and b"\\cf3 " in text
    # assert rtf encoding of non ascii
    assert b"string with non ascii: \\u956? \\u916?" in text
    
    #export to html
    editor_module.getsavefilename.return_value = (html_fname, '')
    editorstack.export_html()
    
    # check generated file
    assert pathlib.Path(html_fname).is_file()
    with open(html_fname, mode='r', encoding="utf-8") as f:
        text = f.read()
    # assert html file has some colors used
    assert 'style="color:#' in text and 'style="background-color:#' in text
    # assert html encoding
    assert '&#x27;' in text and '&amp;' in text and '⇇' in text
    
    # test rich text and plain text are being placed on clipboard
    codeeditor = editor_plugin.get_current_editor()
    codeeditor.selectAll()
    codeeditor.copy()
    cb = QApplication.clipboard()
    data = cb.mimeData()
    assert data.hasHtml() and data.hasText()


@pytest.mark.skipif(
    sys.platform.startswith("linux") and running_in_ci(),
    reason="Segfaults on Linux and CIs"
)
def test_editorstacks_and_windows(editor_plugin, qtbot):
    """
    Check that editor stacks and windows are removed from the list maintained
    for them in the editor when closing editor windows and split editors. Also
    check that splits work as expected in editor windows.

    This is a regression test for spyder-ide/spyder#20144.
    """
    # Create empty file
    editor_plugin.new()

    # Create editor window
    editor_window = editor_plugin.get_widget().create_new_window()
    qtbot.wait(500)  # To check visually that the window was created

    # Check split in window is performed without errors and has the right attrs
    editor_window.editorwidget.editorstacks[0].versplit_action.trigger()
    assert len(editor_window.editorwidget.editorstacks) == 2
    assert len(editor_plugin.get_widget().editorstacks) == 3
    assert editor_window.editorwidget.editorstacks[1].new_window

    # Close split in window and check focus is given to the current editor
    # in the main stack of the window
    editor_window.editorwidget.editorstacks[1].close_split()
    qtbot.waitUntil(
        lambda: len(editor_window.editorwidget.editorstacks) == 1,
        timeout=20000
    )
    assert len(editor_plugin.get_widget().editorstacks) == 2
    assert (
        editor_window.editorwidget.editorstacks[0].get_current_editor()
        is QApplication.focusWidget()
    )

    # This is not done automatically by Qt when running our tests (don't know
    # why), but it's done in normal usage. So we need to do it manually
    editor_window.editorwidget.editorstacks[0].deleteLater()

    # Close editor window
    editor_window.close()
    qtbot.wait(500)  # Wait for bit so window objects are actually deleted

    # Check the window objects were removed
    assert len(editor_plugin.get_widget().editorstacks) == 1
    assert len(editor_plugin.get_widget().editorwindows) == 0

    # Split editor and check the focus is given to the cloned editorstack
    editor_plugin.get_widget().editorsplitter.split()
    qtbot.wait(500)  # To check visually that the split was done
    assert editor_plugin.get_current_editor().is_cloned

    # Close editorstack
    editor_plugin.get_current_editorstack().close()
    qtbot.wait(500)  # Wait for bit so the editorstack is actually deleted
    assert len(editor_plugin.get_widget().editorstacks) == 1


def test_register_run_metadata(editor_plugin):
    """
    Check that run metadata is registered for Python files and deregistered for
    non-Python ones on renames.

    This is a regression test for spyder-ide/spyder#22630.
    """
    # Add run config for Python files
    widget = editor_plugin.get_widget()
    widget.supported_run_configurations = {
        "py": {RunContext.File, RunContext.Selection, RunContext.Cell}
    }

    # Create empty file
    editor_plugin.new()

    # Check the file was registered to be run
    editorstack = editor_plugin.get_current_editorstack()
    filename = editorstack.get_filenames()[0]
    assert filename in widget.file_per_id.values()

    # Rename file to a type that can't be run
    editor_plugin.renamed(filename, 'foo.md')

    # Check the file is no longer available to be run
    filename = editorstack.get_filenames()[0]
    assert filename not in widget.file_per_id.values()
    assert widget.file_per_id == {}


@pytest.mark.parametrize(
    "position",
    [
        PanelPosition.LEFT,
        PanelPosition.RIGHT,
        PanelPosition.TOP,
        PanelPosition.BOTTOM,
        PanelPosition.FLOATING,
    ],
)
def test_add_panel(editor_plugin, position, qtbot):
    """Test adding an external panel to the editor."""
    # Add panel
    editor_plugin.add_panel(EmojiPanel, position=position)

    # Create empty file
    editor_plugin.new()
    editor = editor_plugin.get_current_editor()

    # Verify the panel was added
    new_panel = editor.panels.get(EmojiPanel)
    assert new_panel is not None

    # Verify that the panel is shown in other files
    editor_plugin.new(fname="foo.py", text="hola = 3\n")
    editor2 = editor_plugin.get_current_editor()

    new_panel = editor2.panels.get(EmojiPanel)
    assert new_panel is not None

    # Remove created file to prevent issues with other tests
    editor_plugin.get_widget().close_file()
    os.remove(osp.join(getcwd_or_home(), "foo.py"))


def test_debugger_panel_visibility(editor_plugin, mocker, tmp_path):
    """Test debugger panel is shown/hidden after file renames."""
    # Create empty file
    editor_plugin.new()
    editor = editor_plugin.get_current_editor()

    # Check panel is visible because all new files are Python ones
    debugger_panel = editor.panels.get(DebuggerPanel)
    assert debugger_panel.isVisible()

    # Rename to a non-Python file and check the panel is hidden
    editorstack = editor_plugin.get_current_editorstack()
    mocker.patch.object(
        editorstack, "select_savename", return_value=str(tmp_path / 'foo.txt')
    )
    assert editorstack.save_as() is True
    assert not debugger_panel.isVisible()

    # Rename to a Python file and check the panel is shown again
    py_fname = tmp_path / 'foo.py'
    mocker.patch.object(
        editorstack, "select_savename", return_value=str(py_fname)
    )
    assert editorstack.save_as() is True
    assert debugger_panel.isVisible()


@pytest.mark.skipif(
    sys.platform.startswith("linux") or os.name == 'nt' and running_in_ci(),
    reason="Segfaults on Linux/Windows and CIs"
)
def test_outline_visibility_in_editor_window(editor_plugin, qtbot):
    """Check that the outline is shown/hidden as expected in editor windows."""
    # Create empty file
    editor_plugin.new()
    widget = editor_plugin.get_widget()

    # Create editor window
    editor_window = widget.create_new_window()
    qtbot.wait(1000)  # To check visually that the window was created

    # Check Outline is visible (the default)
    assert editor_window.editorwidget.outlineexplorer.width() > 0

    # Hide Outline
    editor_window.toggle_outline_action.trigger()
    assert not editor_plugin.get_conf("show_outline_in_editor_window")
    assert editor_window.editorwidget.outlineexplorer.width() == 0

    # Close window and create new one
    editor_window.close()
    editor_window = widget.create_new_window()

    # Check Outline is not visible because it was closed above and we should
    # preserve that state for new windows
    assert editor_window.editorwidget.outlineexplorer.width() == 0

    # Show Outline
    editor_window.toggle_outline_action.trigger()
    assert editor_plugin.get_conf("show_outline_in_editor_window")
    assert editor_window.editorwidget.outlineexplorer.width() > 0

    # Close window and create new one
    editor_window.close()
    editor_window = widget.create_new_window()

    # Check Outline is visible this time
    assert editor_window.editorwidget.outlineexplorer.width() > 0


def test_split_does_not_set_the_color_scheme_again(
    editor_plugin, python_files, mocker, monkeypatch
):
    """The files of a split take the color scheme of the original ones."""
    selected = editor_plugin.get_conf("selected", section="appearance")
    scheme = "spyder_themes.spyder/light"
    assert selected != scheme

    editor_plugin.set_conf("selected", scheme, section="appearance")
    try:
        widget = editor_plugin.get_widget()
        editor_plugin.update_font()
        editor_plugin.load(python_files[0])
        set_color_scheme = mocker.spy(CodeEditor, "set_color_scheme")

        # The splitter must do the same as in the application
        with monkeypatch.context() as context:
            context.delenv("SPYDER_PYTEST")
            widget.get_current_editorstack().sig_split_vertically.emit()

        assert set_color_scheme.call_count == 0
    finally:
        editor_plugin.set_conf("selected", selected, section="appearance")

    def get_colors(editor):
        return [
            editor.palette().base().color().name(),
            editor.currentline_color.name(),
            editor.currentcell_color.name(),
            editor.sideareas_color.name(),
            *(
                selection.format.background().color().name()
                for key in ("current_line", "current_cell")
                for selection in editor.get_extra_selections(key)
            ),
        ]

    original, split = widget.editorstacks
    assert split.get_stack_count() == len(python_files[0])
    for original_finfo, finfo in zip(original.data, split.data):
        assert finfo.editor.is_cloned
        assert get_colors(finfo.editor) == get_colors(original_finfo.editor)


def test_load_resolves_real_paths_once(editor_plugin, python_files, mocker):
    """Opening several files resolves the real path of each one once."""
    fixpath = mocker.spy(editor_module, "fixpath")
    editor_plugin.load(python_files[0])
    paths = [call.args[0] for call in fixpath.call_args_list]
    assert len(paths) == len(set(paths))
    filenames = [osp.normcase(f) for f in editor_plugin.get_filenames()]
    assert filenames == python_files[0]


def test_run_metadata_of_known_file_is_not_saved(editor_plugin, mocker):
    """The id of a file is saved the first time that the file is opened."""
    widget = editor_plugin.get_widget()
    set_conf = mocker.spy(widget, "set_conf")
    widget.register_file_run_metadata("known.py")
    assert set_conf.call_count == 1
    file_id = widget.id_per_file["known.py"]

    widget.deregister_file_run_metadata("known.py")
    widget.register_file_run_metadata("known.py")
    assert set_conf.call_count == 1
    assert widget.id_per_file["known.py"] == file_id


if __name__ == "__main__":
    pytest.main(['-x', osp.basename(__file__), '-vv', '-rw'])
