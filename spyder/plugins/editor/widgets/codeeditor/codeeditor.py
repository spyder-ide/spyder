# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Editor widget based on QtGui.QPlainTextEdit
"""

# TODO: Try to separate this module from spyder to create a self
#       consistent editor module (Qt source code and shell widgets library)

# pylint: disable=C0103
# pylint: disable=R0903
# pylint: disable=R0911
# pylint: disable=R0201

# Standard library imports
from __future__ import annotations
from bisect import bisect_right
from collections.abc import Callable
import functools
import logging
from operator import itemgetter
import os
import os.path as osp
import re
import sys
from typing import TypedDict
import textwrap
from unicodedata import category

# Third party imports
import nbformat as nbformat
from nbconvert import PythonExporter as nbexporter
from packaging.version import parse
from qtpy import QT_VERSION
from qtpy.QtCore import (
    QEvent, Qt, QTimer, QUrl, Signal, Slot)
from qtpy.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPaintEvent,
    QPainter,
    QTextCharFormat,
    QTextCursor,
    QTextLayout,
    QTextOption,
)
from qtpy.QtWidgets import (
    QApplication,
    QMessageBox,
    QSplitter,
    QScrollBar,
    QWidget,
)
from spyder_kernels.utils.dochelpers import getobj

# Local imports
from spyder.api.translations import _
from spyder.config.base import running_under_pytest
from spyder.plugins.editor.api.decoration import TextDecoration
from spyder.plugins.editor.api.editorextension import EditorExtension
from spyder.plugins.editor.api.panel import Panel, PanelPosition
from spyder.plugins.editor.extensions import (CloseBracketsExtension,
                                              CloseQuotesExtension,
                                              DocstringWriterExtension,
                                              QMenuOnlyForEnter,
                                              EditorExtensionsManager,
                                              SnippetsExtension)
from spyder.plugins.editor.panels import (
    ClassFunctionDropdown, EdgeLine, FoldingPanel, IndentationGuide,
    LineNumberArea, PanelsManager, ScrollFlagArea)
from spyder.plugins.editor.utils.editor import (TextHelper, BlockUserData,
                                                get_file_language)
from spyder.plugins.editor.utils.kill_ring import QtKillRing
from spyder.plugins.editor.utils.matches import find_spans, find_word_spans
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.editor.widgets.gotoline import GoToLineDialog
from spyder.plugins.editor.widgets.base import TextEditBaseWidget
from spyder.plugins.editor.widgets.codeeditor.inline_completions_mixin import (
    InlineCompletionsMixin,
)
from spyder.plugins.editor.widgets.codeeditor.lsp_mixin import LSPMixin
from spyder.plugins.editor.widgets.codeeditor.multicursor_mixin import (
    MultiCursorMixin
)
from spyder.plugins.editor.widgets.codeeditor.stack_mixin import (
    EditsStackMixin,
)
from spyder.plugins.outlineexplorer.api import (OutlineExplorerData as OED,
                                                get_code_cell_name,
                                                is_cell_header)
from spyder.utils import encoding, sourcecode
from spyder.utils.clipboard_helper import CLIPBOARD_HELPER
from spyder.utils.icon_manager import ima
from spyder.utils.markdown import (
    extract_markdown_prose, get_source_position)
from spyder.api.highlighting.document import BRACKETS, UNPAIRED
from spyder.api.highlighting.grammars import get_language_id_for_filename
from spyder.api.highlighting.highlighter import SyntaxHighlighter
from spyder.api.highlighting.patterns import get_span
from spyder.api.highlighting.session import IPYTHON
from spyder.api.highlighting.tokens import TokenKind
from spyder.utils.palette import SpyderPalette
from spyder.utils.qthelpers import file_uri, mimedata2url, start_file
from spyder.utils.vcs import get_git_remotes, remote_to_url
from spyder.utils.qstringhelpers import qstring_length
from spyder.widgets.mixins import HINT_MAX_WIDTH


logger = logging.getLogger(__name__)


class CodeEditorActions:
    ClearAllOutput = 'clear_all_output_action'
    ConvertToPython = 'convert_to_python_action'
    GoToDefinition = 'go to definition'
    InspectCurrentObject = 'inspect current object'
    ZoomIn = 'zoom in 1'
    ZoomOut = 'zoom out'
    ZoomReset = 'zoom reset'
    Docstring = 'docstring'


class CodeEditorMenus:
    ContextMenu = 'context_menu'
    ReadOnlyMenu = 'read_only_menu'


class CodeEditorContextMenuSections:
    RunSection = "run_section"
    InspectSection = "inspect_section"
    UndoRedoSection = "undo_redo_section"
    EditSection = "edit_section"
    NbformatSection = "nbformat_section"
    ZoomSection = "zoom_section"
    RefactorCodeSection = "refactor_code_section"
    CopySection = "copy_section"


class DocstringContext(TypedDict):

    at_cursor_position: bool
    """
    Whether a docstring should be generated at the current cursor position.
    """


class CodeEditor(
    LSPMixin,
    MultiCursorMixin,
    InlineCompletionsMixin,
    EditsStackMixin,
    TextEditBaseWidget
):
    """Source Code Editor Widget based exclusively on Qt"""

    CONF_SECTION = 'editor'

    # Language name -> string that starts a comment.
    LANGUAGES = {
        Language.PYTHON.name: '#',
        Language.IPYTHON.name: '#',
        Language.CYTHON.name: '#',
        Language.FORTRAN77.name: 'c',
        Language.FORTRAN.name: '!',
        Language.IDL.name: ';',
        Language.DIFF.name: '',
        Language.GETTEXT.name: '#',
        Language.NSIS.name: '#',
        Language.HTML.name: '',
        Language.YAML.name: '#',
        Language.CPP.name: '//',
        Language.OPENCL.name: '//',
        Language.ENAML.name: '#',
        Language.MARKDOWN.name: '#',
    }

    CELL_LANGUAGES = (Language.PYTHON, Language.IPYTHON)

    CELL_SEPARATORS = ('#%%', '# %%', '# <codecell>', '# In[')

    TAB_ALWAYS_INDENTS = (
        Language.PYTHON,
        Language.IPYTHON,
        Language.CYTHON,
        Language.CPP,
        Language.OPENCL,
    )

    # Timeout to update decorations (through a QTimer) when a position
    # changed is detected in the vertical scrollbar or when releasing
    # the up/down arrow keys.
    UPDATE_DECORATIONS_TIMEOUT = 500  # milliseconds

    # Pause in the edits after which the syntax tree checks the cell headers
    CELL_CHECK_TIMEOUT = 300  # milliseconds

    # Custom signal to be emitted upon completion of the editor's paintEvent
    painted = Signal(QPaintEvent)

    # To have these attrs when early viewportEvent's are triggered
    edge_line = None
    indent_guides = None

    sig_filename_changed = Signal(str)
    sig_bookmarks_changed = Signal()
    go_to_definition = Signal(str, int, int)
    sig_cursor_position_changed = Signal(int, int)
    sig_new_file = Signal(str)
    sig_refresh_formatting = Signal()

    sig_show_object_info = Signal(bool)
    """
    Request showing an object's docstring in the Help plugin.

    Parameters
    ----------
    clicked: bool
        Whether the request is done when clicking the object's hover hint.
    """

    #: Signal emitted when the editor loses focus
    sig_focus_changed = Signal()

    #: Signal emitted when a key is pressed
    sig_key_pressed = Signal(QKeyEvent)

    #: Signal emitted when a key is released
    sig_key_released = Signal(QKeyEvent)

    #: Signal emitted when the jump position modifiers are pressed and the left
    #  button of the mouse is clicked
    sig_scrollflag_shortcut_click = Signal(QMouseEvent)

    #: Signal emitted when the jump position modifiers are pressed and the
    #  cursor moves over the editor
    sig_scrollflag_shortcut_move = Signal(QMouseEvent)

    #: Signal emitted when the cursor leaves the editor
    sig_leave_out = Signal()

    #: Signal emitted when the flags need to be updated in the scrollflagarea
    sig_flags_changed = Signal()

    #: Signal emitted when the syntax color theme of the editor.
    sig_theme_colors_changed = Signal(dict)

    #: Signal emitted when a new text is set on the widget
    new_text_set = Signal()

    # Used for testing. When the mouse moves with Ctrl/Cmd pressed and
    # a URI is found, this signal is emitted
    sig_uri_found = Signal(str)

    sig_file_uri_preprocessed = Signal(str)
    """
    This signal is emitted when the go to uri for a file has been
    preprocessed.

    Parameters
    ----------
    fpath: str
        The preprocessed file path.
    """

    # Signal with the info about the current completion item documentation
    # str: object name
    # str: object signature/documentation
    # bool: force showing the info
    # bool: the documentation is markdown
    sig_show_completion_object_info = Signal(str, str, bool, bool)

    # Used to indicate if text was inserted into the editor
    sig_text_was_inserted = Signal()

    # Used to indicate that text will be inserted into the editor
    sig_will_insert_text = Signal(str)

    # Used to indicate that a text selection will be removed
    sig_will_remove_selection = Signal(tuple, tuple)

    # Used to indicate that text will be pasted
    sig_will_paste_text = Signal(str)

    # Used to indicate that an undo operation will take place
    sig_undo = Signal()

    # Used to indicate that an undo operation will take place
    sig_redo = Signal()

    # Used to signal font change
    sig_font_changed = Signal()

    # Used to request saving a file
    sig_save_requested = Signal()

    # Used to signal that a text deletion was triggered
    sig_delete_requested = Signal()

    # Used to signal that the delayed check changed the cell headers
    sig_cells_changed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        extensions: list[type[EditorExtension]] | None = None,
        panels: list[tuple[type[Panel], PanelPosition]] | None = None,
        shortcuts: (
            list[tuple[str, Callable[[CodeEditor], None], str]] | None
        ) = None,
    ):
        TextEditBaseWidget.__init__(self, parent, class_parent=parent)
        EditsStackMixin.__init__(self)  # load after text edit (requires document)
        InlineCompletionsMixin.__init__(self)
        LSPMixin.__init__(self)

        # Editor extensions
        self.external_extensions = extensions
        if self.external_extensions is None:
            self.external_extensions = []

        # Panels
        self.external_panels = panels
        if self.external_panels is None:
            self.external_panels = []

        # Shortcuts
        self.external_shortcuts = shortcuts
        if self.external_shortcuts is None:
            self.external_shortcuts = []

        self.setFocusPolicy(Qt.StrongFocus)

        # Projects
        self.current_project_path = None

        # Caret (text cursor)
        self.init_multi_cursor()

        self.text_helper = TextHelper(self)
        self._panels = PanelsManager(self)
        self.editor_extensions = EditorExtensionsManager(self)

        # Mouse moving timer / Hover hints handling
        # See: mouseMoveEvent
        self.tooltip_widget.sig_help_requested.connect(
            self.show_object_info)
        self.tooltip_widget.sig_completion_help_requested.connect(
            self.show_completion_object_info)
        # Opening a file processes events, which must not happen while the
        # tooltip still handles the click.
        self.tooltip_widget.sig_link_clicked.connect(
            self.open_documentation_link, Qt.QueuedConnection)
        self._last_point = None
        self._last_hover_word = None
        self._last_hover_cursor = None
        self._timer_mouse_moving = QTimer(self)
        self._timer_mouse_moving.setInterval(350)
        self._timer_mouse_moving.setSingleShot(True)
        self._timer_mouse_moving.timeout.connect(self._handle_hover)

        # Timer to show the docstring popup after typing triple quotes.
        # See delayed_popup_docstring
        self._popup_docstring_text = ""
        self._popup_docstring_position = 0
        self._timer_popup_docstring = QTimer(self)
        self._timer_popup_docstring.setInterval(300)
        self._timer_popup_docstring.setSingleShot(True)
        self._timer_popup_docstring.timeout.connect(
            self._popup_docstring_saved)

        # Typing keys / handling for on the fly completions
        self._last_key_pressed_text = ''
        self._last_pressed_key = None

        # Handle completions hints
        self._completions_hint_idle = False
        self._timer_completions_hint = QTimer(self)
        self._timer_completions_hint.setSingleShot(True)
        self._timer_completions_hint.timeout.connect(
            self._set_completions_hint_idle)
        self.completion_widget.sig_hidden.connect(
            self._handle_completion_list_hidden
        )
        self.completion_widget.sig_completion_hint.connect(
            self.show_hint_for_completion)

        # Goto uri
        self._last_hover_pattern_key = None
        self._last_hover_pattern_text = None

        # Blanks enabled
        self.blanks_enabled = False

        # Underline errors and warnings
        self.underline_errors_enabled = True

        # Scrolling past the end of the document
        self.scrollpastend_enabled = False

        self.background = QColor('white')

        # Colors to be defined in _apply_highlighter_color_scheme()
        # Currentcell color and current line color are defined in base.py
        self.occurrence_color = None
        self.ctrl_click_color = None
        self.sideareas_color = None
        self.matched_p_color = None
        self.unmatched_p_color = None
        self.normal_color = None
        self.comment_color = None

        # The highlighter also provides the colors of the editor. Cloned
        # editors share the one of the editor they were cloned from.
        self.highlighter = None
        self._spyder_language = None
        self._syntax_language_id = None

        # Outline data of the cell headers. Shared with cloned editors.
        self._cell_list = []
        # Block data and message of the lines with a TODO comment. The first
        # list is shared with cloned editors, which show the same document.
        self._document_todos = []
        self._shown_todos = []
        # Outline data of the lines that start with a cell marker.
        self._cell_candidates = set()
        self._cell_check_timer = QTimer(self)
        self._cell_check_timer.setSingleShot(True)
        self._cell_check_timer.setInterval(self.CELL_CHECK_TIMEOUT)
        self._cell_check_timer.timeout.connect(self._schedule_cell_check)
        self.document().contentsChange.connect(self._update_cell_data)
        self.sig_cells_changed.connect(self._refresh_cells)
        self.color_scheme = self.get_conf(
            "selected",
            default="spyder_themes.spyder/dark",
            section="appearance",
        )
        self.highlight_current_line_enabled = False

        # Vertical scrollbar
        # This is required to avoid a "RuntimeError: no access to protected
        # functions or signals for objects not created from Python" in
        # Linux Ubuntu. See spyder-ide/spyder#5215.
        self.setVerticalScrollBar(QScrollBar())

        # Highlights and flag colors
        self.warning_color = SpyderPalette.COLOR_WARN_2
        self.error_color = SpyderPalette.COLOR_ERROR_1
        self.todo_color = SpyderPalette.GROUP_9
        self.breakpoint_color = SpyderPalette.ICON_3
        self.occurrence_color = QColor(SpyderPalette.GROUP_2).lighter(160)
        self.found_results_color = QColor(SpyderPalette.COLOR_OCCURRENCE_4)

        # Register panels
        self.register_panels()

        # Document id
        self.document_id = id(self)

        # Indicate occurrences of the selected word
        self.cursorPositionChanged.connect(self._cursor_position_changed)
        self.__find_args = {}
        self.__match_spans = None

        self.language = None
        self.supported_language = False
        self.supported_cell_language = False
        self.comment_string = None
        self._kill_ring = QtKillRing(self)

        # Block user data
        self.blockCountChanged.connect(self.update_bookmarks)

        # Mark occurrences timer
        self.occurrence_highlighting = None
        self.occurrence_timer = QTimer(self)
        self.occurrence_timer.setSingleShot(True)
        self.occurrence_timer.setInterval(1500)
        self.occurrence_timer.timeout.connect(self.mark_occurrences)
        self.occurrences = []

        # Update decorations
        self.update_decorations_timer = QTimer(self)
        self.update_decorations_timer.setSingleShot(True)
        self.update_decorations_timer.setInterval(
            self.UPDATE_DECORATIONS_TIMEOUT)
        self.update_decorations_timer.timeout.connect(
            self.update_decorations)
        self.verticalScrollBar().valueChanged.connect(
            lambda value: self.update_decorations_timer.start()
        )

        # Hide calltip when scrolling
        self.verticalScrollBar().valueChanged.connect(
            lambda value: self.hide_calltip()
        )

        # Mark found results
        self.textChanged.connect(self.__text_has_changed)
        self.found_results = []

        # Docstring
        self.writer_docstring = DocstringWriterExtension(self)
        self.menu_docstring= None

        # Tab key behavior
        self.tab_indents = None
        self.tab_mode = True  # see CodeEditor.set_tab_mode

        # Intelligent backspace mode
        self.intelligent_backspace = True

        # Automatic (on the fly) completions
        self.automatic_completions = True
        self.automatic_completions_after_chars = 3

        # Completions hint
        self.completions_hint = True
        self.completions_hint_after_ms = 500

        self.close_parentheses_enabled = True
        self.close_quotes_enabled = False
        self.add_colons_enabled = True
        self.auto_unindent_enabled = True

        # Mouse tracking
        self.setMouseTracking(True)
        self.__cursor_changed = False
        self._mouse_left_button_pressed = False
        self.ctrl_click_color = QColor(Qt.blue)

        # Init mouse_shortcuts to default values
        self.mouse_shortcuts = None
        self.set_mouse_shortcuts(None)

        self._bookmarks_blocks = {}
        self.bookmarks = []

        # Keyboard shortcuts
        self.register_shortcuts()

        # Paint event
        self.__visible_blocks = []  # Visible blocks, update with repaint
        self.painted.connect(self._draw_editor_cell_divider)

        # Line stripping
        self.last_change_position = None
        self.last_position = None
        self.last_auto_indent = None
        self.skip_rstrip = False
        self.strip_trailing_spaces_on_modify = True

        # Hover hints
        self.hover_hints_enabled = None

        # Register editor extensions
        self.register_extensions()

        # Some events should not be triggered during undo/redo
        # such as line stripping
        self.is_undoing = False
        self.is_redoing = False

        # Timer to Avoid too many calls to rehighlight.
        self._rehighlight_timer = QTimer(self)
        self._rehighlight_timer.setSingleShot(True)
        self._rehighlight_timer.setInterval(150)

    # ---- Hover/Hints
    # -------------------------------------------------------------------------
    def _should_display_hover(self, point):
        """Check if a hover hint should be displayed:"""
        if not self._mouse_left_button_pressed:
            return (self.hover_hints_enabled and point
                    and self.get_word_at(point))

    def _handle_hover(self):
        """Handle hover hint trigger after delay."""
        self._timer_mouse_moving.stop()
        pos = self._last_point

        # These are textual characters but should not trigger a completion
        # FIXME: update per language
        ignore_chars = ['(', ')', '.']

        if self._should_display_hover(pos):
            # --- Show Ctrl/Cmd click tooltips
            key, pattern_text, __ = self.get_pattern_at(pos)
            if pattern_text:
                ctrl_text = 'Cmd' if sys.platform == "darwin" else 'Ctrl'
                if key in ['file']:
                    hint_text = ctrl_text + ' + ' + _('click to open file')
                elif key in ['mail']:
                    hint_text = ctrl_text + ' + ' + _('click to send email')
                elif key in ['url']:
                    hint_text = ctrl_text + ' + ' + _('click to open url')
                else:
                    hint_text = ctrl_text + ' + ' + _('click to open')

                hint_text = '<span>&nbsp;{}&nbsp;</span>'.format(hint_text)

                self.show_tooltip(text=hint_text, at_point=pos)
                return

            # --- Show LSP hovers
            # This prevents requesting a new hover while trying to reach the
            # current one to click on it.
            if (
                self.tooltip_widget.is_hover()
                and self.tooltip_widget.is_hovered()
            ):
                return

            text = self.get_word_at(pos)
            cursor = self.cursorForPosition(pos)
            cursor_offset = cursor.position()
            line, col = cursor.blockNumber(), cursor.columnNumber()
            self._last_point = pos

            if text and self._last_hover_word != text:
                if all(char not in text for char in ignore_chars):
                    self._last_hover_word = text
                    self.request_hover(line, col, cursor_offset)
                else:
                    self.hide_tooltip()
        elif not self.is_completion_widget_visible():
            self.hide_tooltip()

    def blockuserdata_list(self):
        """Get the list of all user data in document."""
        block = self.document().firstBlock()
        while block.isValid():
            data = block.userData()
            if data:
                yield data
            block = block.next()

    def outlineexplorer_data_list(self):
        """Get the list of all user data in document."""
        for data in self.blockuserdata_list():
            if data.oedata:
                yield data.oedata

    # ---- Keyboard Shortcuts
    # -------------------------------------------------------------------------
    def create_cursor_callback(self, attr):
        """Make a callback for cursor move event type, (e.g. "Start")"""
        def cursor_move_event():
            cursor = self.textCursor()
            move_type = getattr(QTextCursor, attr)
            cursor.movePosition(move_type)
            self.setTextCursor(cursor)
        return cursor_move_event

    def register_shortcuts(self):
        """Register shortcuts for this widget."""
        shortcuts = (
            ('code completion', self.restrict_single_cursor(
                self.do_completion)),
            ('duplicate line down', self.duplicate_line_down),
            ('duplicate line up', self.duplicate_line_up),
            ('delete line', self.delete_line),
            ('move line up', self.move_line_up),
            ('move line down', self.move_line_down),
            ('go to new line', self.for_each_cursor(self.go_to_new_line)),
            ('go to definition', self.go_to_definition_from_cursor),
            ('toggle comment', self.for_each_cursor(self.toggle_comment)),
            ('blockcomment', self.for_each_cursor(self.blockcomment)),
            ('create_new_cell', self.for_each_cursor(self.create_new_cell)),
            ('unblockcomment', self.for_each_cursor(self.unblockcomment)),
            ('transform to uppercase', self.for_each_cursor(
                self.transform_to_uppercase)),
            ('transform to lowercase', self.for_each_cursor(
                self.transform_to_lowercase)),
            ('indent', self.for_each_cursor(lambda: self.indent(force=True))),
            ('unindent', self.for_each_cursor(
                lambda: self.unindent(force=True), False)),
            ('start of line', self.for_each_cursor(
                self.create_cursor_callback('StartOfLine'), False)),
            ('end of line', self.for_each_cursor(
                self.create_cursor_callback('EndOfLine'))),
            ('previous line', self.for_each_cursor(
                self.create_cursor_callback('Up'), False)),
            ('next line', self.for_each_cursor(
                self.create_cursor_callback('Down'))),
            ('previous char', self.for_each_cursor(
                self.create_cursor_callback('Left'), False)),
            ('next char', self.for_each_cursor(
                self.create_cursor_callback('Right'))),
            ('previous word', self.for_each_cursor(
                self.create_cursor_callback('PreviousWord'), False)),
            ('next word', self.for_each_cursor(
                self.create_cursor_callback('NextWord'))),
            ('kill to line end', self.restrict_single_cursor(
                self.kill_line_end)),
            ('kill to line start', self.restrict_single_cursor(
                self.kill_line_start)),
            ('yank', self.restrict_single_cursor(self._kill_ring.yank)),
            ('rotate kill ring', self.restrict_single_cursor(
                self._kill_ring.rotate)),
            ('kill previous word', self.restrict_single_cursor(
                self.kill_prev_word)),
            ('kill next word', self.restrict_single_cursor(
                self.kill_next_word)),
            ('start of document', self.clears_extra_cursors(
                self.create_cursor_callback('Start'))),
            ('end of document', self.clears_extra_cursors(
                self.create_cursor_callback('End'))),
            ('undo', self.undo),  # TODO multi-cursor (cursor positions?)
            ('redo', self.redo),  # TODO multi-cursor (cursor positions?)
            ('cut', self.cut),
            ('copy', self.copy),
            ('paste', self.paste),
            ('delete', self.delete),
            ('select all', self.clears_extra_cursors(self.selectAll)),
            ('docstring', self.for_each_cursor(
                self.writer_docstring.write_docstring_for_shortcut)),
            ('autoformatting', self.clears_extra_cursors(
                self.format_document_or_range)),
            ('scroll line down', self.scroll_line_down),
            ('scroll line up', self.scroll_line_up),
            ('enter array inline', self.clears_extra_cursors(
                self.enter_array_inline)),
            ('enter array table', self.clears_extra_cursors(
                self.enter_array_table)),
            ('add cursor up', self.add_cursor_up),
            ('add cursor down', self.add_cursor_down),
            (
                'fold or unfold current region',
                self.collapse_expand_current_region,
            ),
            ('fold all regions', self.collapse_all),
            ('unfold all regions', self.expand_all)
        )

        for name, callback in shortcuts:
            self.register_shortcut_for_widget(name=name, triggered=callback)

        for name, callback, plugin_name in self.external_shortcuts:
            self.register_shortcut_for_widget(
                name=name,
                triggered=functools.partial(callback, self),
                plugin_name=plugin_name,
            )

    def closeEvent(self, event):
        if hasattr(self, "update_folding_thread"):
            self.update_folding_thread.quit()
            self.update_folding_thread.wait()
        if hasattr(self, "update_diagnostics_thread"):
            self.update_diagnostics_thread.quit()
            self.update_diagnostics_thread.wait()
        if hasattr(self, "scrollflagarea"):
            # A child widget gets no close event.
            self.scrollflagarea.stop_flags_update()
        TextEditBaseWidget.closeEvent(self, event)

    def get_document_id(self):
        return self.document_id

    def set_as_clone(self, editor):
        """Set as clone editor"""
        # The original editor keeps the cell data of the shared document.
        self.document().contentsChange.disconnect(self._update_cell_data)
        if self.highlighter is not None:
            self.highlighter.close()

        self.setDocument(editor.document())
        self.document_id = editor.get_document_id()
        self.highlighter = editor.highlighter
        self.highlighter.add_view(self)
        self._cell_list = editor._cell_list
        self._document_todos = editor._document_todos
        self._refresh_cells()
        editor.sig_cells_changed.connect(self._refresh_cells)
        self.sig_document_sync_requested.connect(editor._flush_document_sync)
        self._rehighlight_timer.timeout.connect(
            self.highlighter.rehighlight)
        self.eol_chars = editor.eol_chars
        self._apply_highlighter_color_scheme()
        self.highlighter.sig_font_changed.connect(self.sync_font)

        # Underlines belong to each view, and the services publish the
        # diagnostics again only when they change.
        self._diagnostics = list(editor._diagnostics)
        self.update_decorations_timer.start()

    # ---- Widget setup and options
    # -------------------------------------------------------------------------
    def toggle_wrap_mode(self, enable):
        """Enable/disable wrap mode"""
        self.set_wrap_mode('word' if enable else None)

    def toggle_line_numbers(self, linenumbers=True, markers=False):
        """Enable/disable line numbers."""
        self.linenumberarea.setup_margins(linenumbers, markers)
        self.scrollflagarea.set_todo_enabled(markers)

    @property
    def panels(self):
        """
        Returns a reference to the
        :class:`spyder.widgets.panels.managers.PanelsManager`
        used to manage the collection of installed panels
        """
        return self._panels

    def register_panels(self):
        self.edge_line = self.panels.register(
            EdgeLine(),
            PanelPosition.FLOATING
        )
        self.indent_guides = self.panels.register(
            IndentationGuide(),
            PanelPosition.FLOATING
        )
        self.classfuncdropdown = self.panels.register(
            ClassFunctionDropdown(),
            PanelPosition.TOP,
        )
        self.scrollflagarea = self.panels.register(
            ScrollFlagArea(),
            PanelPosition.RIGHT
        )
        self.folding_panel = self.panels.register(FoldingPanel())
        self.linenumberarea = self.panels.register(LineNumberArea())

        # Set order for the left panels
        self.linenumberarea.order_in_zone = 2
        self.folding_panel.order_in_zone = 0  # Debugger panel is 1

        # Register third-party panels
        for PanelClass, position in self.external_panels:
            self.panels.register(PanelClass(), position)

        self.panels.refresh()

    def register_extensions(self):
        for ExtensionClass in self.external_extensions + [
            CloseBracketsExtension,
            CloseQuotesExtension,
            SnippetsExtension,
        ]:
            self.editor_extensions.add(ExtensionClass())

    def setup_editor(self,
                     linenumbers=True,
                     language=None,
                     markers=False,
                     font=None,
                     color_scheme=None,
                     wrap=False,
                     tab_mode=True,
                     strip_mode=False,
                     intelligent_backspace=True,
                     automatic_completions=True,
                     automatic_completions_after_chars=3,
                     completions_hint=True,
                     completions_hint_after_ms=500,
                     hover_hints=True,
                     code_snippets=True,
                     highlight_current_line=True,
                     highlight_current_cell=True,
                     occurrence_highlighting=True,
                     scrollflagarea=True,
                     edge_line=True,
                     edge_line_columns=(79,),
                     show_blanks=False,
                     underline_errors=True,
                     close_parentheses=True,
                     close_quotes=False,
                     add_colons=True,
                     auto_unindent=True,
                     indent_chars=" "*4,
                     tab_stop_width_spaces=4,
                     cloned_from=None,
                     filename=None,
                     occurrence_timeout=1500,
                     show_class_func_dropdown=False,
                     indent_guides=False,
                     scroll_past_end=False,
                     folding=True,
                     remove_trailing_spaces=False,
                     remove_trailing_newlines=False,
                     add_newline=False,
                     format_on_save=False,
                     multi_cursor_enabled=True,
                     mouse_shortcuts=None):
        """
        Set-up configuration for the CodeEditor instance.

        Usually the parameters here are related with a configurable preference
        in the Preference Dialog and Editor configurations:

        linenumbers: Enable/Disable line number panel. Default True.
        language: Set editor language for example python. Default None.
        markers: Enable/Disable markers panel. Used to show elements like
            Code Analysis. Default False.
        font: Base font for the Editor to use. Default None.
        color_scheme: Initial color scheme for the Editor to use. Default None.
        wrap: Enable/Disable line wrap. Default False.
        tab_mode: Enable/Disable using Tab as delimiter between word,
            Default True.
        strip_mode: strip_mode: Enable/Disable striping trailing spaces when
            modifying the file. Default False.
        intelligent_backspace: Enable/Disable automatically unindenting
            inserted text (unindenting happens if the leading text length of
            the line isn't module of the length of indentation chars being use)
            Default True.
        automatic_completions: Enable/Disable automatic completions.
            The behavior of the trigger of this the completions can be
            established with the two following kwargs. Default True.
        automatic_completions_after_chars: Number of charts to type to trigger
            an automatic completion. Default 3.
        completions_hint: Enable/Disable documentation hints for completions.
            Default True.
        completions_hint_after_ms: Number of milliseconds over a completion
            item to show the documentation hint. Default 500.
        hover_hints: Enable/Disable documentation hover hints. Default True.
        code_snippets: Enable/Disable code snippets completions. Default True.
        highlight_current_line: Enable/Disable current line highlighting.
            Default True.
        highlight_current_cell: Enable/Disable current cell highlighting.
            Default True.
        occurrence_highlighting: Enable/Disable highlighting of current word
            occurrence in the file. Default True.
        scrollflagarea : Enable/Disable flag area that shows at the left of
            the scroll bar. Default True.
        edge_line: Enable/Disable vertical line to show max number of
            characters per line. Customizable number of columns in the
            following kwarg. Default True.
        edge_line_columns: Number of columns/characters where the editor
            horizontal edge line will show. Default (79,).
        show_blanks: Enable/Disable blanks highlighting. Default False.
        underline_errors: Enable/Disable showing and underline to highlight
            errors. Default False.
        close_parentheses: Enable/Disable automatic parentheses closing
            insertion. Default True.
        close_quotes: Enable/Disable automatic closing of quotes.
            Default False.
        add_colons: Enable/Disable automatic addition of colons. Default True.
        auto_unindent: Enable/Disable automatically unindentation before else,
            elif, finally or except statements. Default True.
        indent_chars: Characters to use for indentation. Default " "*4.
        tab_stop_width_spaces: Enable/Disable using tabs for indentation.
            Default 4.
        cloned_from: Editor instance used as template to instantiate this
            CodeEditor instance. Default None.
        filename: Initial filename to show. Default None.
        occurrence_timeout : Timeout in milliseconds to start highlighting
            matches/occurrences for the current word under the cursor.
            Default 1500 ms.
        show_class_func_dropdown: Enable/Disable a Matlab like widget to show
            classes and functions available in the current file. Default False.
        indent_guides: Enable/Disable highlighting of code indentation.
            Default False.
        scroll_past_end: Enable/Disable possibility to scroll file passed
            its end. Default False.
        folding: Enable/Disable code folding. Default True.
        remove_trailing_spaces: Remove trailing whitespaces on lines.
            Default False.
        remove_trailing_newlines: Remove extra lines at the end of the file.
            Default False.
        add_newline: Add a newline at the end of the file if there is not one.
            Default False.
        format_on_save: Autoformat file automatically when saving.
            Default False.
        multi_cursor_enabled: Enable/Disable multi-cursor functionality.
            Default True
        mouse_shortcuts: Configure modifiers used for mouse click actions
            Default None
        """

        self.set_close_parentheses_enabled(close_parentheses)
        self.set_close_quotes_enabled(close_quotes)
        self.set_add_colons_enabled(add_colons)
        self.set_auto_unindent_enabled(auto_unindent)
        self.set_indent_chars(indent_chars)

        # Show/hide folding panel depending on parameter
        self.toggle_code_folding(folding)

        # Scrollbar flag area
        self.scrollflagarea.set_enabled(scrollflagarea)

        # Edge line
        self.edge_line.set_enabled(edge_line)
        self.edge_line.set_columns(edge_line_columns)

        # Indent guides
        self.toggle_identation_guides(indent_guides)
        if self.indent_chars == '\t':
            self.indent_guides.set_indentation_width(
                tab_stop_width_spaces)
        else:
            self.indent_guides.set_indentation_width(len(self.indent_chars))

        # Blanks
        self.set_blanks_enabled(show_blanks)

        # Remove trailing whitespaces
        self.set_remove_trailing_spaces(remove_trailing_spaces)

        # Remove trailing newlines
        self.set_remove_trailing_newlines(remove_trailing_newlines)

        # Add newline at the end
        self.set_add_newline(add_newline)

        # Scrolling past the end
        self.set_scrollpastend_enabled(scroll_past_end)

        # Line number area and indent guides
        self.toggle_line_numbers(linenumbers, markers)

        # Lexer
        self.filename = filename
        self.set_language(language, filename)

        # Underline errors and warnings
        self.set_underline_errors_enabled(underline_errors)

        # Highlight current cell
        self.set_highlight_current_cell(highlight_current_cell)

        # Highlight current line
        self.set_highlight_current_line(highlight_current_line)

        # Occurrence highlighting
        self.set_occurrence_highlighting(occurrence_highlighting)
        self.set_occurrence_timeout(occurrence_timeout)

        # Tab always indents (even when cursor is not at the begin of line)
        self.set_tab_mode(tab_mode)

        # Intelligent backspace
        self.toggle_intelligent_backspace(intelligent_backspace)

        # Automatic completions
        self.toggle_automatic_completions(automatic_completions)
        self.set_automatic_completions_after_chars(
            automatic_completions_after_chars)

        # Completions hint
        self.toggle_completions_hint(completions_hint)
        self.set_completions_hint_after_ms(completions_hint_after_ms)

        # Hover hints
        self.toggle_hover_hints(hover_hints)

        # Code snippets
        self.toggle_code_snippets(code_snippets)

        # Autoformat on save
        self.toggle_format_on_save(format_on_save)

        if cloned_from is not None:
            self.is_cloned = True

            # This is required for the line number area
            self.setFont(font)

            # Needed to show code folding in cloned editors.
            # Fixes spyder-ide/spyder#23622
            cloned_from.sig_update_code_folding.connect(
                self.apply_code_folding
            )

            # Clone text and other properties
            self.set_as_clone(cloned_from)
            if cloned_from._folding_info is not None:
                self.apply_code_folding(cloned_from._folding_info)

            # Refresh panels
            self.panels.refresh()
        elif font is not None:
            self.set_font(font, color_scheme)
        elif color_scheme is not None:
            self.set_color_scheme(color_scheme)

        # Set tab spacing after font is set
        self.set_tab_stop_width_spaces(tab_stop_width_spaces)

        self.toggle_wrap_mode(wrap)

        # Class/Function dropdown will be disabled if we're not in a Python
        # file.
        self.classfuncdropdown.setVisible(show_class_func_dropdown
                                          and self.is_python_like())

        self.set_strip_mode(strip_mode)

        self.toggle_multi_cursor(multi_cursor_enabled)

        self.set_mouse_shortcuts(mouse_shortcuts)

    # ---- Set different attributes
    # -------------------------------------------------------------------------
    def set_folding_panel(self, folding):
        """Enable/disable folding panel."""
        self.folding_panel.setVisible(folding)

    def set_tab_mode(self, enable):
        """
        enabled = tab always indent
        (otherwise tab indents only when cursor is at the beginning of a line)
        """
        self.tab_mode = enable

    def set_strip_mode(self, enable):
        """
        Strip all trailing spaces if enabled.
        """
        self.strip_trailing_spaces_on_modify = enable

    def toggle_intelligent_backspace(self, state):
        self.intelligent_backspace = state

    def toggle_automatic_completions(self, state):
        self.automatic_completions = state

    def toggle_hover_hints(self, state):
        self.hover_hints_enabled = state

    def toggle_code_snippets(self, state):
        self.code_snippets = state

    def toggle_format_on_save(self, state):
        self.format_on_save = state

    def toggle_code_folding(self, state):
        self.code_folding = state
        self.set_folding_panel(state)
        if not state and self.indent_guides._enabled:
            self.code_folding = True

    def toggle_identation_guides(self, state):
        if state and not self.code_folding:
            self.code_folding = True
        self.indent_guides.set_enabled(state)

    def toggle_completions_hint(self, state):
        """Enable/disable completion hint."""
        self.completions_hint = state

    def set_automatic_completions_after_chars(self, number):
        """
        Set the number of characters after which auto completion is fired.
        """
        self.automatic_completions_after_chars = number

    def set_completions_hint_after_ms(self, ms):
        """
        Set the amount of time in ms after which the completions hint is shown.
        """
        self.completions_hint_after_ms = ms

    def set_close_parentheses_enabled(self, enable):
        """Enable/disable automatic parentheses insertion feature"""
        self.close_parentheses_enabled = enable
        bracket_extension = self.editor_extensions.get(CloseBracketsExtension)
        if bracket_extension is not None:
            bracket_extension.enabled = enable

    def set_close_quotes_enabled(self, enable):
        """Enable/disable automatic quote insertion feature"""
        self.close_quotes_enabled = enable
        quote_extension = self.editor_extensions.get(CloseQuotesExtension)
        if quote_extension is not None:
            quote_extension.enabled = enable

    def set_add_colons_enabled(self, enable):
        """Enable/disable automatic colons insertion feature"""
        self.add_colons_enabled = enable

    def set_auto_unindent_enabled(self, enable):
        """Enable/disable automatic unindent after else/elif/finally/except"""
        self.auto_unindent_enabled = enable

    def set_occurrence_highlighting(self, enable):
        """Enable/disable occurrence highlighting"""
        self.occurrence_highlighting = enable
        if not enable:
            self.clear_occurrences()

    def set_occurrence_timeout(self, timeout):
        """Set occurrence highlighting timeout (ms)"""
        self.occurrence_timer.setInterval(timeout)

    def set_underline_errors_enabled(self, state):
        """Toggle the underlining of errors and warnings."""
        self.underline_errors_enabled = state
        if not state:
            self.clear_extra_selections('code_analysis_underline')

    def set_highlight_current_line(self, enable):
        """Enable/disable current line highlighting"""
        self.highlight_current_line_enabled = enable
        if self.highlight_current_line_enabled:
            self.highlight_current_line()
        else:
            self.unhighlight_current_line()

    def set_highlight_current_cell(self, enable):
        """Enable/disable current line highlighting"""
        hl_cell_enable = enable and self.supported_cell_language
        self.highlight_current_cell_enabled = hl_cell_enable
        if self.highlight_current_cell_enabled:
            self.highlight_current_cell()
        else:
            self.unhighlight_current_cell()

    def set_language(self, language, filename=None):
        self.comment_string = ''
        self.language = 'Text'
        self.supported_language = False
        self.supported_cell_language = False
        self.has_cell_separators = False
        self.tab_indents = False
        language_id = None
        spyder_language = None

        if language is not None:
            spyder_language = (
                Language.find(name=language)
                or Language.find(extension=language)
            )
            if spyder_language is not None:
                self.language = (
                    'Python'
                    if spyder_language is Language.IPYTHON
                    else spyder_language.name
                )
                language_id = (
                    IPYTHON
                    if spyder_language is Language.IPYTHON
                    else spyder_language.language_id
                )

                if spyder_language.name in self.LANGUAGES:
                    self.supported_language = True
                    self.comment_string = self.LANGUAGES[spyder_language.name]

                    if spyder_language in self.CELL_LANGUAGES:
                        self.supported_cell_language = True
                        self.has_cell_separators = True

            self.tab_indents = spyder_language in self.TAB_ALWAYS_INDENTS

        if language_id is None and filename is not None:
            language_id = get_language_id_for_filename(filename)

        self._spyder_language = spyder_language
        self._set_highlighter(language_id)
        self.completion_widget.set_language(self.language)

    def _set_highlighter(self, language_id):
        """Color the text as the language ``language_id``."""
        self._syntax_language_id = language_id
        if self.highlighter is None:
            self.highlighter = SyntaxHighlighter(
                self.document(), self.font(), self.color_scheme, language_id
            )
            self.highlighter.add_view(self)
            self.highlighter.sig_font_changed.connect(self.sync_font)
            self.highlighter.sig_grammar_changed.connect(
                self._cell_check_timer.start
            )
            self._rehighlight_timer.timeout.connect(
                self.highlighter.rehighlight)
        else:
            self.highlighter.set_language(language_id)

        self._apply_highlighter_color_scheme()
        self._update_cell_data(0, 0, self.document().characterCount() - 1)

    def set_mouse_shortcuts(self, shortcuts):
        """Apply mouse_shortcuts from CONF"""
        ctrl = Qt.KeyboardModifier.ControlModifier
        alt = Qt.KeyboardModifier.AltModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        meta = Qt.KeyboardModifier.MetaModifier

        # Default values
        self.mouse_shortcuts = {
            'jump_to_position': alt,
            'goto_definition': ctrl,
            'add_remove_cursor': ctrl | alt,
            'column_cursor': ctrl | alt | shift
        }

        if shortcuts:
            for key, value in shortcuts.items():
                if not value:
                    self.mouse_shortcuts[key] = None
                    continue

                modifiers = Qt.KeyboardModifier.NoModifier
                if "ctrl" in value.lower():
                    modifiers |= ctrl
                if "alt" in value.lower():
                    modifiers |= alt
                if "shift" in value.lower():
                    modifiers |= shift
                if "meta" in value.lower():
                    modifiers |= meta

                self.mouse_shortcuts[key] = modifiers

    def sync_font(self):
        """Highlighter changed font, update."""
        self.setFont(self.highlighter.font)
        self.sig_font_changed.emit()

    def _update_cell_data(self, position, removed, added):
        """Keep the outline data of the cell headers in the changed lines.

        A line that starts with a cell marker is a cell header until the
        syntax tree shows that the marker is in a string.
        """
        document = self.document()
        block = document.findBlock(position)
        last = document.findBlock(position + added)
        if not last.isValid():
            last = document.lastBlock()
        last_number = last.blockNumber()

        while block.isValid() and block.blockNumber() <= last_number:
            data = block.userData()
            text = block.text()
            header = text.lstrip()
            if self.supported_cell_language and header.startswith(
                self.CELL_SEPARATORS
            ):
                oedata = OED(block)
                oedata.text = text.strip()
                # Group of '%' in the header. Each one after the second
                # nests the cell one level deeper.
                percents = re.search(r"%+|$", header).group()
                oedata.cell_level = max(len(percents) - 2, 0)
                oedata.fold_level = qstring_length(text) - qstring_length(
                    header
                )
                oedata.def_type = OED.CELL
                oedata.def_name = get_code_cell_name(text)

                if not isinstance(data, BlockUserData):
                    data = BlockUserData(self)
                    block.setUserData(data)

                if data.oedata is None or not data.oedata.update(oedata):
                    data.oedata = oedata
                    self._cell_list.append(oedata)
                data.cell_candidate = data.oedata
                self._cell_candidates.add(data.oedata)
            elif isinstance(data, BlockUserData):
                data.oedata = None
                data.cell_candidate = None

            block = block.next()

        self._cell_check_timer.start()

    def _schedule_cell_check(self):
        if self.highlighter is None:
            self._check_cells()
        else:
            self.highlighter.call_when_parsed(self._check_cells)

    def _check_cells(self):
        """Keep as cell headers the lines whose marker is a comment."""
        highlighter = self.highlighter
        snapshot = None if highlighter is None else highlighter.get_snapshot()
        changed = False
        for oedata in list(self._cell_candidates):
            block = oedata.block
            data = block.userData() if block.isValid() else None
            if (
                not isinstance(data, BlockUserData)
                or data.cell_candidate is not oedata
            ):
                self._cell_candidates.discard(oedata)
                continue

            text = block.text()
            # Inside the marker, past its first character.
            column = qstring_length(text) - qstring_length(text.lstrip()) + 1
            # Without a grammar the text alone decides.
            is_header = (
                snapshot is None
                or snapshot.get_context_at(block.blockNumber(), column)
                == TokenKind.COMMENT
            )
            if is_header and data.oedata is None:
                data.oedata = oedata
                self._cell_list.append(oedata)
                changed = True
            elif not is_header and data.oedata is oedata:
                data.oedata = None
                changed = True

        if changed:
            self.sig_cells_changed.emit()

    def _refresh_cells(self):
        """Show the cells of the current cell list."""
        self.current_cell = None
        self.highlight_current_cell()
        # The panels also draw the lines that separate the cells.
        self.update()

    def get_cell_list(self):
        """Get all cells."""
        # Filter out old cells
        self._cell_list[:] = [
            oedata
            for oedata in self._cell_list
            if oedata.is_valid() and oedata.def_type == oedata.CELL
        ]

        return sorted(
            {oedata.block.blockNumber(): oedata
             for oedata in self._cell_list}.items())

    def is_json(self):
        return self._syntax_language_id == 'json'

    def is_python(self):
        return self._spyder_language is Language.PYTHON

    def is_ipython(self):
        return self._spyder_language is Language.IPYTHON

    def is_python_or_ipython(self):
        return self.is_python() or self.is_ipython()

    def is_cython(self):
        return self._spyder_language is Language.CYTHON

    def is_enaml(self):
        return self._spyder_language is Language.ENAML

    def is_python_like(self):
        return (self.is_python() or self.is_ipython()
                or self.is_cython() or self.is_enaml())

    def intelligent_tab(self):
        """Provide intelligent behavior for Tab key press."""
        leading_text = self.get_text('sol', 'cursor')
        if not leading_text.strip() or leading_text.endswith('#'):
            # blank line or start of comment
            self.indent_or_replace()
        elif self.in_comment_or_string() and not leading_text.endswith(' '):
            # in a word in a comment
            self.do_completion()
        elif leading_text.endswith('import ') or leading_text[-1] == '.':
            # blank import or dot completion
            self.do_completion()
        elif (leading_text.split()[0] in ['from', 'import'] and
                ';' not in leading_text):
            # import line with a single statement
            #  (prevents lines like: `import pdb; pdb.set_trace()`)
            self.do_completion()
        elif leading_text[-1] in '(,' or leading_text.endswith(', '):
            self.indent_or_replace()
        elif leading_text.endswith(' '):
            # if the line ends with a space, indent
            self.indent_or_replace()
        elif re.search(r"[^\d\W]\w*\Z", leading_text, re.UNICODE):
            # if the line ends with a non-whitespace character
            self.do_completion()
        else:
            self.indent_or_replace()

    def intelligent_backtab(self):
        """Provide intelligent behavior for Shift+Tab key press"""
        leading_text = self.get_text('sol', 'cursor')
        if not leading_text.strip():
            # blank line
            self.unindent()
        elif self.in_comment_or_string():
            self.unindent()
        elif leading_text[-1] in '(,' or leading_text.endswith(', '):
            self.show_object_info()
        else:
            # if the line ends with any other character but comma
            self.unindent()

    def rehighlight(self):
        """Rehighlight the whole document."""
        if self.highlighter is not None:
            self.highlighter.rehighlight()

        if self.highlight_current_cell_enabled:
            self.highlight_current_cell()
        else:
            self.unhighlight_current_cell()

        if self.highlight_current_line_enabled:
            self.highlight_current_line()
        else:
            self.unhighlight_current_line()

    def trim_trailing_spaces(self):
        """Remove trailing spaces"""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.Start)
        while True:
            cursor.movePosition(QTextCursor.EndOfBlock)
            text = str(cursor.block().text())
            length = len(text)-len(text.rstrip())
            if length > 0:
                cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor,
                                    length)
                cursor.removeSelectedText()
            if cursor.atEnd():
                break
            cursor.movePosition(QTextCursor.NextBlock)
        cursor.endEditBlock()

    def trim_trailing_newlines(self):
        """Remove extra newlines at the end of the document."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.End)
        line = cursor.blockNumber()
        this_line = self.get_text_line(line)
        previous_line = self.get_text_line(line - 1)

        # Don't try to trim new lines for a file with a single line.
        # Fixes spyder-ide/spyder#16401
        if self.get_line_count() > 1:
            while this_line == '':
                cursor.movePosition(QTextCursor.PreviousBlock,
                                    QTextCursor.KeepAnchor)

                if self.add_newline:
                    if this_line == '' and previous_line != '':
                        cursor.movePosition(QTextCursor.NextBlock,
                                            QTextCursor.KeepAnchor)

                line -= 1
                if line == 0:
                    break

                this_line = self.get_text_line(line)
                previous_line = self.get_text_line(line - 1)

        if not self.add_newline:
            cursor.movePosition(QTextCursor.EndOfBlock,
                                QTextCursor.KeepAnchor)

        cursor.removeSelectedText()
        cursor.endEditBlock()

    def add_newline_to_file(self):
        """Add a newline to the end of the file if it does not exist."""
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.End)
        line = cursor.blockNumber()
        this_line = self.get_text_line(line)
        if this_line != '':
            cursor.beginEditBlock()
            cursor.movePosition(QTextCursor.EndOfBlock)
            cursor.insertText(self.get_line_separator())
            cursor.endEditBlock()

    def fix_indentation(self):
        """Replace tabs by spaces."""
        text_before = str(self.toPlainText())

        if self.indent_chars == '\t':
            indent_chars = ' ' * self.tab_stop_width_spaces
        else:
            indent_chars = self.indent_chars

        text_after = sourcecode.fix_indentation(text_before, indent_chars)
        if text_before != text_after:
            # We do the following rather than using self.setPlainText
            # to benefit from QTextEdit's undo/redo feature.
            self.selectAll()
            self.skip_rstrip = True
            self.insertPlainText(text_after)
            self.skip_rstrip = False

    def get_current_object(self):
        """Return current object (string) """
        source_code = str(self.toPlainText())
        offset = self.get_position('cursor')
        return sourcecode.get_primary_at(source_code, offset)

    def next_cursor_position(self, position=None,
                             mode=QTextLayout.SkipCharacters):
        """
        Get next valid cursor position.

        Adapted from:
        https://github.com/qt/qtbase/blob/5.15.2/src/gui/text/qtextdocument_p.cpp#L1361
        """
        cursor = self.textCursor()
        if cursor.atEnd():
            return position
        if position is None:
            position = cursor.position()
        else:
            cursor.setPosition(position)
        it = cursor.block()
        start = it.position()
        end = start + it.length() - 1
        if (position == end):
            return end + 1
        return it.layout().nextCursorPosition(position - start, mode) + start

    @Slot()
    def delete(self):
        """Remove selected text or next character."""
        self.textCursor().beginEditBlock()
        new_cursors = []
        self.multi_cursor_ignore_history = True
        self._is_moving_cursors = True
        for cursor in self.all_cursors:
            self.setTextCursor(cursor)
            self.sig_delete_requested.emit()
            new_cursors.append(self.textCursor())

        # Signal all cursors first to call FoldingPanel._expand_selection
        # before calling deleteChar. This fixes some issues with deletion
        # order invalidating FoldingPanel properties in the wrong order
        for cursor in new_cursors:
            cursor.deleteChar()
            self.setTextCursor(cursor)
        self.extra_cursors = new_cursors[:-1]
        self.merge_extra_cursors(True)
        self.textCursor().endEditBlock()
        self.multi_cursor_ignore_history = False
        self._is_moving_cursors = False
        self.cursorPositionChanged.emit()

    def delete_line(self):
        """Delete current line."""
        self.textCursor().beginEditBlock()
        self.multi_cursor_ignore_history = True
        self._is_moving_cursors = True
        cursors = []
        for cursor in self.all_cursors:
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            cursor.setPosition(start)
            cursor.movePosition(QTextCursor.StartOfBlock)
            while cursor.position() <= end:
                cursor.movePosition(QTextCursor.EndOfBlock,
                                    QTextCursor.KeepAnchor)
                if cursor.atEnd():
                    break
                cursor.movePosition(QTextCursor.NextBlock,
                                    QTextCursor.KeepAnchor)

            self.setTextCursor(cursor)

            # Text folding looks for sig_delete_requested to expand selection
            # to entire folded region.
            self.sig_delete_requested.emit()
            cursors.append(self.textCursor())

        new_cursors = []
        for cursor in cursors:
            self.setTextCursor(cursor)
            self.remove_selected_text()
            new_cursors.append(self.textCursor())

        self.extra_cursors = new_cursors[:-1]
        self.setTextCursor(new_cursors[-1])
        self.merge_extra_cursors(True)
        self.textCursor().endEditBlock()
        self.ensureCursorVisible()
        self.multi_cursor_ignore_history = False
        self._is_moving_cursors = False
        self.cursorPositionChanged.emit()

    # ---- Scrolling
    # -------------------------------------------------------------------------
    def scroll_line_down(self):
        """Scroll the editor down by one step."""
        vsb = self.verticalScrollBar()
        vsb.setValue(vsb.value() + vsb.singleStep())

    def scroll_line_up(self):
        """Scroll the editor up by one step."""
        vsb = self.verticalScrollBar()
        vsb.setValue(vsb.value() - vsb.singleStep())

    # ---- Find occurrences
    # -------------------------------------------------------------------------
    def _get_flagged_blocks(self, spans):
        """Get the block of each span and prepare it for the scroll flags."""
        blocks = []
        for start, __ in spans:
            block = self.document().findBlock(start)
            if not block.userData():
                # Add user data to check block validity
                block.setUserData(BlockUserData(self))
            blocks.append(block)

        return blocks

    def _update_occurrences(self, word):
        """
        Find the occurrences of a word and return the spans to highlight.

        A word that occurs once is not highlighted.
        """
        spans = find_word_spans(word, str(self.toPlainText()))
        self.occurrences = self._get_flagged_blocks(spans)
        return spans if len(spans) > 1 else []

    def _cursor_position_changed(self):
        """Cursor position has changed"""
        # Reject inline completions if there's any cursor change.
        # Note: This emulates the VSCode behavior.
        if self._inline_blocks:
            self.reject_inline_completions()

        if self._is_moving_cursors:
            # This edits the line that each cursor leaves
            self.strip_trailing_spaces()
            return

        line, column = self.get_cursor_line_column()
        self.sig_cursor_position_changed.emit(line, column)

        if self.highlight_current_cell_enabled:
            self.highlight_current_cell()
        else:
            self.unhighlight_current_cell()
        if self.highlight_current_line_enabled:
            self.highlight_current_line()
        else:
            self.unhighlight_current_line()
        if self.occurrence_highlighting:
            self.occurrence_timer.start()

        # Strip if needed
        self.strip_trailing_spaces()

    def clear_occurrences(self):
        """Clear occurrence markers"""
        self.occurrences = []
        self.clear_extra_selections('occurrences')
        self.sig_flags_changed.emit()

    def get_selection(self, cursor, foreground_color=None,
                      background_color=None, underline_color=None,
                      outline_color=None,
                      underline_style=QTextCharFormat.SingleUnderline):
        """Get selection."""
        if cursor is None:
            return

        selection = TextDecoration(cursor)
        if foreground_color is not None:
            selection.format.setForeground(foreground_color)
        if background_color is not None:
            selection.format.setBackground(background_color)
        if underline_color is not None:
            selection.format.setUnderlineColor(underline_color)
            selection.format.setUnderlineStyle(underline_style)
        if outline_color is not None:
            selection.set_outline(outline_color)
        return selection

    def highlight_selection(self, key, cursor, foreground_color=None,
                            background_color=None, underline_color=None,
                            outline_color=None,
                            underline_style=QTextCharFormat.SingleUnderline):

        selection = self.get_selection(
            cursor, foreground_color, background_color, underline_color,
            outline_color, underline_style)
        if selection is None:
            return
        extra_selections = self.get_extra_selections(key)
        extra_selections.append(selection)
        self.set_extra_selections(key, extra_selections)

    def mark_occurrences(self):
        """Marking occurrences of the currently selected word"""
        self.clear_occurrences()

        if not self.supported_language:
            return

        text = self.get_selected_text().strip()
        if not text:
            text = self.get_current_word()
        if text is None:
            return
        if (self.has_selected_text() and
                self.get_selected_text().strip() != text):
            return

        if (
            self.is_python_like()
            and (sourcecode.is_keyword(str(text))
            or str(text) == 'self')
        ):
            return

        # Highlighting all occurrences of word *text*
        self.decorations.add_spans(
            'occurrences',
            functools.partial(self._update_occurrences, text),
            self.occurrence_color,
        )
        self.sig_flags_changed.emit()

    # ---- Highlight found results
    # -------------------------------------------------------------------------
    def highlight_found_results(self, pattern, word=False, regexp=False,
                                case=False):
        """Highlight all found patterns"""
        self.__find_args = {
            'pattern': pattern,
            'word': word,
            'regexp': regexp,
            'case': case,
        }

        pattern = str(pattern)
        if not pattern:
            return

        spans = self._get_match_spans(pattern, word, regexp, case)
        if spans is None:
            return

        self.found_results = self._get_flagged_blocks(spans)
        self.decorations.add_spans(
            'find',
            functools.partial(
                self._get_match_spans, pattern, word, regexp, case
            ),
            self.found_results_color,
        )
        self.sig_flags_changed.emit()

    def _get_match_spans(self, pattern, word, regexp, case):
        """
        Get the spans of all the matches of a pattern in the text.

        They are kept until the text or the search change. The result is None
        if the regular expression is not valid.
        """
        key = (self.document().revision(), pattern, word, regexp, case)
        if self.__match_spans is None or self.__match_spans[0] != key:
            if not regexp:
                pattern = re.escape(pattern)
            pattern = r"\b%s\b" % pattern if word else pattern
            re_flags = re.MULTILINE if case else re.IGNORECASE | re.MULTILINE
            try:
                regobj = re.compile(pattern, flags=re_flags)
            except re.error:
                return None
            self.__match_spans = (
                key, find_spans(regobj, str(self.toPlainText()))
            )

        return self.__match_spans[1]

    def get_number_matches(self, pattern, source_text='', case=False,
                           regexp=False, word=False):
        """Reimplemented to reuse the matches that are highlighted."""
        if source_text or not pattern:
            return super().get_number_matches(
                pattern, source_text, case=case, regexp=regexp, word=word
            )

        spans = self._get_match_spans(str(pattern), word, regexp, case)
        return None if spans is None else len(spans)

    def get_match_number(self, pattern, case=False, regexp=False, word=False):
        """Reimplemented to reuse the matches that are highlighted."""
        if regexp or word or not pattern:
            # These can match differently in a text that ends at the cursor.
            return super().get_match_number(
                pattern, case=case, regexp=regexp, word=word
            )

        spans = self._get_match_spans(str(pattern), word, regexp, case)
        position = self.textCursor().position()
        return bisect_right(spans, position, key=itemgetter(1))

    def clear_found_results(self):
        """Clear found results highlighting"""
        self.found_results = []
        self.__match_spans = None
        self.clear_extra_selections('find')
        self.sig_flags_changed.emit()

    def __text_has_changed(self):
        """Text has changed, eventually clear found results highlighting"""
        self.last_change_position = self.textCursor().position()

        # The revision of the document does not change inside an edit block.
        self.__match_spans = None

        # If the change was on any of the lines were results were found,
        # rehighlight them.
        if self.found_results:
            self.highlight_found_results(**self.__find_args)

    def get_linenumberarea_width(self):
        """
        Return current line number area width.

        This method is left for backward compatibility (BaseEditMixin
        define it), any changes should be in LineNumberArea class.
        """
        return self.linenumberarea.get_width()

    def calculate_real_position(self, point):
        """Add offset to a point, to take into account the panels."""
        point.setX(point.x() + self.panels.margin_size(PanelPosition.LEFT))
        point.setY(point.y() + self.panels.margin_size(PanelPosition.TOP))
        return point

    def calculate_real_position_from_global(self, point):
        """Add offset to a point, to take into account the panels."""
        point.setX(point.x() - self.panels.margin_size(PanelPosition.LEFT))
        point.setY(point.y() + self.panels.margin_size(PanelPosition.TOP))
        return point

    def get_linenumber_from_mouse_event(self, event):
        """Return line number from mouse event"""
        block = self.firstVisibleBlock()
        line_number = block.blockNumber()
        top = self.blockBoundingGeometry(block).translated(
                                                    self.contentOffset()).top()
        bottom = top + self.blockBoundingRect(block).height()
        while block.isValid() and top < event.pos().y():
            block = block.next()
            if block.isVisible():  # skip collapsed blocks
                top = bottom
                bottom = top + self.blockBoundingRect(block).height()
            line_number += 1
        return line_number

    def select_lines(self, linenumber_pressed, linenumber_released):
        """Select line(s) after a mouse press/mouse press drag event"""
        find_block_by_number = self.document().findBlockByNumber
        move_n_blocks = (linenumber_released - linenumber_pressed)
        start_line = linenumber_pressed
        start_block = find_block_by_number(start_line - 1)

        cursor = self.textCursor()
        cursor.setPosition(start_block.position())

        # Select/drag downwards
        if move_n_blocks > 0:
            for n in range(abs(move_n_blocks) + 1):
                cursor.movePosition(
                    QTextCursor.MoveOperation.NextBlock,
                    QTextCursor.MoveMode.KeepAnchor
                )
        # Select/drag upwards or select single line
        else:
            cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
            for n in range(abs(move_n_blocks) + 1):
                cursor.movePosition(
                    QTextCursor.MoveOperation.PreviousBlock,
                    QTextCursor.MoveMode.KeepAnchor
                )

        # Account for last line case
        if linenumber_released == self.blockCount():
            cursor.movePosition(
                QTextCursor.MoveOperation.EndOfBlock,
                QTextCursor.MoveMode.KeepAnchor
            )
        else:
            cursor.movePosition(
                QTextCursor.MoveOperation.StartOfBlock,
                QTextCursor.MoveMode.KeepAnchor
            )

        self.setTextCursor(cursor)

    # ---- Code bookmarks
    # -------------------------------------------------------------------------
    def add_bookmark(self, slot_num, line=None, column=None):
        """Add bookmark to current block's userData."""
        if line is None:
            # Triggered by shortcut, else by spyder start
            line, column = self.get_cursor_line_column()
        block = self.document().findBlockByNumber(line)
        data = block.userData()
        if not data:
            data = BlockUserData(self)
        if slot_num not in data.bookmarks:
            data.bookmarks.append((slot_num, column))
        block.setUserData(data)
        self._bookmarks_blocks[id(block)] = block
        self.sig_bookmarks_changed.emit()

    def get_bookmarks(self):
        """Get bookmarks by going over all blocks."""
        bookmarks = {}
        pruned_bookmarks_blocks = {}
        for block_id in self._bookmarks_blocks:
            block = self._bookmarks_blocks[block_id]
            if block.isValid():
                data = block.userData()
                if data and data.bookmarks:
                    pruned_bookmarks_blocks[block_id] = block
                    line_number = block.blockNumber()
                    for slot_num, column in data.bookmarks:
                        bookmarks[slot_num] = [line_number, column]
        self._bookmarks_blocks = pruned_bookmarks_blocks
        return bookmarks

    def clear_bookmarks(self):
        """Clear bookmarks for all blocks."""
        self.bookmarks = {}
        for data in self.blockuserdata_list():
            data.bookmarks = []
        self._bookmarks_blocks = {}

    def set_bookmarks(self, bookmarks):
        """Set bookmarks when opening file."""
        self.clear_bookmarks()
        for slot_num, bookmark in bookmarks.items():
            self.add_bookmark(slot_num, bookmark[1], bookmark[2])

    def update_bookmarks(self):
        """Emit signal to update bookmarks."""
        self.sig_bookmarks_changed.emit()

    # ---- Code introspection
    # -------------------------------------------------------------------------
    def show_completion_object_info(self, name, signature, is_markdown=False):
        """Trigger show completion info in Help Pane."""
        force = True
        self.sig_show_completion_object_info.emit(
            name, signature, force, is_markdown
        )

    @Slot()
    def show_object_info(self):
        """Trigger a calltip"""
        self.sig_show_object_info.emit(True)

    @Slot(str)
    def open_documentation_link(self, link):
        """
        Open a link of the documentation shown in a tooltip.

        Text files are opened in the Editor and web pages in the browser.
        Other links are ignored because the documentation can come from any
        package.
        """
        url = QUrl(link)
        if url.isLocalFile():
            path = url.toLocalFile()
            if osp.isfile(path) and encoding.is_text_file(path):
                position = get_source_position(url) or (path, 1, 0)
                self.go_to_definition.emit(*position)
                return
        elif url.scheme() in ("http", "https"):
            start_file(link)
            return

        logger.warning("Link of the documentation not opened: %s", link)

    # ---- Blank spaces
    # -------------------------------------------------------------------------
    def set_blanks_enabled(self, state):
        """Toggle blanks visibility"""
        self.blanks_enabled = state
        option = self.document().defaultTextOption()
        option.setFlags(
            option.flags() | QTextOption.AddSpaceForLineAndParagraphSeparators
        )

        if self.blanks_enabled:
            option.setFlags(option.flags() | QTextOption.ShowTabsAndSpaces)
        else:
            option.setFlags(option.flags() & ~QTextOption.ShowTabsAndSpaces)

        self.document().setDefaultTextOption(option)

        if self.highlighter is not None:
            self.highlighter.set_blanks_dimmed(self.blanks_enabled)

    def set_scrollpastend_enabled(self, state):
        """
        Allow user to scroll past the end of the document to have the last
        line on top of the screen
        """
        self.scrollpastend_enabled = state
        self.setCenterOnScroll(state)
        self.setDocument(self.document())

    def resizeEvent(self, event):
        """Reimplemented Qt method to handle p resizing"""
        TextEditBaseWidget.resizeEvent(self, event)
        self.panels.resize()

    def showEvent(self, event):
        """Overrides showEvent to update the viewport margins."""
        super().showEvent(event)
        self.panels.refresh()

    # ---- Misc.
    # -------------------------------------------------------------------------
    def _apply_highlighter_color_scheme(self):
        """Apply color scheme from syntax highlighter to the editor"""
        hl = self.highlighter
        if hl is not None:
            self.set_palette(background=hl.get_background_color(),
                             foreground=hl.get_foreground_color())
            self.currentline_color = hl.get_currentline_color()
            self.currentcell_color = hl.get_currentcell_color()
            self.occurrence_color = hl.get_occurrence_color()
            self.ctrl_click_color = hl.get_ctrlclick_color()
            self.sideareas_color = hl.get_sideareas_color()
            self.comment_color = hl.get_comment_color()
            self.normal_color = hl.get_foreground_color()
            self.matched_p_color = hl.get_matched_p_color()
            self.unmatched_p_color = hl.get_unmatched_p_color()

            self.edge_line.update_color()
            self.indent_guides.update_color()

            self.sig_theme_colors_changed.emit(
                {'occurrence': self.occurrence_color})

    def apply_highlighter_settings(self, color_scheme=None):
        """Apply syntax highlighter settings"""
        if self.highlighter is not None:
            # Updating highlighter settings (font and color scheme)
            self.highlighter.setup_formats(self.font())
            if color_scheme is not None:
                self.set_color_scheme(color_scheme)
            else:
                self._rehighlight_timer.start()

    def set_font(self, font, color_scheme=None):
        """Set font"""
        # Note: why using this method to set color scheme instead of
        #       'set_color_scheme'? To avoid rehighlighting the document twice
        #       at startup.
        if color_scheme is not None:
            self.color_scheme = color_scheme
        self.setFont(font)
        self.panels.refresh()
        self.apply_highlighter_settings(color_scheme)

    def set_color_scheme(self, color_scheme):
        """Set color scheme for syntax highlighting"""
        self.color_scheme = color_scheme
        if self.highlighter is not None:
            # this calls self.highlighter.rehighlight()
            self.highlighter.set_color_scheme(color_scheme)
            self._apply_highlighter_color_scheme()
        if self.highlight_current_cell_enabled:
            self.highlight_current_cell()
        else:
            self.unhighlight_current_cell()
        if self.highlight_current_line_enabled:
            self.highlight_current_line()
        else:
            self.unhighlight_current_line()

    def set_text(self, text):
        """Set the text of the editor"""
        self.setPlainText(text)
        self.set_eol_chars(text=text)
        self.mark_diagnostics_again()

    def set_text_from_file(self, filename, language=None):
        """Set the text of the editor from file *fname*"""
        self.filename = filename
        text, _enc = encoding.read(filename)
        if language is None:
            language = get_file_language(filename, text)
        self.set_language(language, filename)
        self.set_text(text)

    def append(self, text):
        """Append text to the end of the text widget"""
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(text)

    def adjust_indentation(self, line, indent_adjustment):
        """Adjust indentation."""
        if indent_adjustment == 0 or line == "":
            return line
        using_spaces = self.indent_chars != '\t'

        if indent_adjustment > 0:
            if using_spaces:
                return ' ' * indent_adjustment + line
            else:
                return (
                    self.indent_chars
                    * (indent_adjustment // self.tab_stop_width_spaces)
                    + line)

        max_indent = self.get_line_indentation(line)
        indent_adjustment = min(max_indent, -indent_adjustment)

        indent_adjustment = (indent_adjustment if using_spaces else
                             indent_adjustment // self.tab_stop_width_spaces)

        return line[indent_adjustment:]

    @Slot()
    def paste(self):
        """
        Insert text or file/folder path copied from clipboard.

        Reimplement QPlainTextEdit's method to fix the following issue:
        on Windows, pasted text has only 'LF' EOL chars even if the original
        text has 'CRLF' EOL chars.
        The function also changes the clipboard data if they are copied as
        files/folders but does not change normal text data except if they are
        multiple lines. Since we are changing clipboard data we cannot use
        paste, which directly pastes from clipboard instead we use
        insertPlainText and pass the formatted/changed text without modifying
        clipboard content.
        """
        clipboard = QApplication.clipboard()
        text = str(clipboard.text())
        if self.extra_cursors:
            self.multi_cursor_paste(text)
            return

        if clipboard.mimeData().hasUrls():
            # Have copied file and folder urls pasted as text paths.
            # See spyder-ide/spyder#8644 for details.
            urls = clipboard.mimeData().urls()
            if all([url.isLocalFile() for url in urls]):
                if len(urls) > 1:
                    sep_chars = ',' + self.get_line_separator()
                    text = sep_chars.join('"' + url.toLocalFile().
                                          replace(osp.os.sep, '/')
                                          + '"' for url in urls)
                else:
                    # The `urls` list can be empty, so we need to check that
                    # before proceeding.
                    # Fixes spyder-ide/spyder#17521
                    if urls:
                        text = urls[0].toLocalFile().replace(osp.os.sep, '/')

        eol_chars = self.get_line_separator()
        if len(text.splitlines()) > 1:
            text = eol_chars.join((text + eol_chars).splitlines())

        # Align multiline text based on first line
        cursor = self.textCursor()
        cursor.beginEditBlock()

        # We use delete here instead of cursor.removeSelectedText so that
        # removing folded regions works as expected.
        if cursor.hasSelection():
            self.delete()

        cursor.setPosition(cursor.selectionStart())
        cursor.setPosition(cursor.block().position(),
                           QTextCursor.KeepAnchor)

        preceding_text = cursor.selectedText()
        first_line_selected, *remaining_lines = (text + eol_chars).splitlines()
        first_line = preceding_text + first_line_selected

        first_line_adjustment = 0

        # Dedent if automatic indentation makes code invalid
        # Minimum indentation = max of current and paster indentation
        if (self.is_python_like() and len(preceding_text.strip()) == 0
                and len(first_line.strip()) > 0):
            # Correct indentation
            desired_indent = self.find_indentation()
            if desired_indent:
                # minimum indentation is either the current indentation
                # or the indentation of the paster text
                desired_indent = max(
                    desired_indent,
                    self.get_line_indentation(first_line_selected),
                    self.get_line_indentation(preceding_text))
                first_line_adjustment = (
                    desired_indent - self.get_line_indentation(first_line))
                # Only dedent, don't indent
                first_line_adjustment = min(first_line_adjustment, 0)
                # Only dedent, don't indent
                first_line = self.adjust_indentation(
                    first_line, first_line_adjustment)

        # Fix indentation of multiline text based on first line
        if len(remaining_lines) > 0 and len(first_line.strip()) > 0:
            lines_adjustment = first_line_adjustment
            lines_adjustment += CLIPBOARD_HELPER.remaining_lines_adjustment(
                preceding_text)

            # Make sure the code is not flattened
            indentations = [
                self.get_line_indentation(line)
                for line in remaining_lines if line.strip() != ""]
            if indentations:
                max_dedent = min(indentations)
                lines_adjustment = max(lines_adjustment, -max_dedent)
            # Get new text
            remaining_lines = [
                self.adjust_indentation(line, lines_adjustment)
                for line in remaining_lines]

        text = eol_chars.join([first_line, *remaining_lines])

        self.skip_rstrip = True
        self.sig_will_paste_text.emit(text)
        cursor.removeSelectedText()
        cursor.insertText(text)
        cursor.endEditBlock()
        self.sig_text_was_inserted.emit()

        self.skip_rstrip = False

    def _save_clipboard_indentation(self):
        """
        Save the indentation corresponding to the clipboard data.

        Must be called right after copying.
        """
        cursor = self.textCursor()
        cursor.setPosition(cursor.selectionStart())
        cursor.setPosition(cursor.block().position(),
                           QTextCursor.KeepAnchor)
        preceding_text = cursor.selectedText()
        CLIPBOARD_HELPER.save_indentation(
            preceding_text, self.tab_stop_width_spaces)

    @Slot()
    def cut(self):
        """Reimplement cut to signal listeners about changes on the text."""
        if self.extra_cursors:
            self.multi_cursor_cut()
            return

        has_selected_text = self.has_selected_text()
        if not has_selected_text:
            self.select_current_line_and_sep()
        start, end = self.get_selection_start_end()
        self.sig_will_remove_selection.emit(start, end)
        self.sig_delete_requested.emit()
        TextEditBaseWidget.cut(self)
        self._save_clipboard_indentation()
        self.sig_text_was_inserted.emit()

    @Slot()
    def copy(self):
        """Reimplement copy to save indentation."""
        if self.extra_cursors:
            self.multi_cursor_copy()
            return

        TextEditBaseWidget.copy(self)
        self._save_clipboard_indentation()

    def undo(self, delete_inline_completions: bool = False):
        """
        Reimplementation of undo with additional functionality.

        Parameters
        ----------
        delete_inline_completion: bool, optional
            Whether this is called to delete an inline completion.
        """
        # Flush pending edits to undo immediately
        self._commit_pending_edit()
        if self.undo_stack.can_undo():
            if not delete_inline_completions:
                self.reject_inline_completions()
            self.skip_rstrip = True
            self.is_undoing = True
            try:
                super().undo()
                self.sig_undo.emit()
                self.sig_text_was_inserted.emit()
            finally:
                self.is_undoing = False
                self.skip_rstrip = False

    @Slot()
    def redo(self):
        """Reimplement redo to increase text version number."""
        self._commit_pending_edit()
        if self.undo_stack.can_redo():
            self.skip_rstrip = True
            self.is_redoing = True
            try:
                super().redo()
                self.sig_redo.emit()
                self.sig_text_was_inserted.emit()
            finally:
                self.is_redoing = False
                self.skip_rstrip = False

    # ---- High-level editor features
    # -------------------------------------------------------------------------
    @Slot()
    def center_cursor_on_next_focus(self):
        """QPlainTextEdit's "centerCursor" requires the widget to be visible"""
        self.centerCursor()
        self.focus_in.disconnect(self.center_cursor_on_next_focus)

    def go_to_line(self, line, start_column=0, end_column=0, word=''):
        """Go to line number *line* and eventually highlight it"""
        # handles go to warnings, todo, line number, definition, etc.
        self.clear_extra_cursors()
        self.text_helper.goto_line(line, column=start_column,
                                   end_column=end_column, move=True,
                                   word=word)

        # This is necessary to update decoratios after moving to `line` (some
        # tests fail without it).
        self.update_decorations_timer.start()

    def exec_gotolinedialog(self):
        """Execute the GoToLineDialog dialog box"""
        dlg = GoToLineDialog(self)
        if dlg.exec_():
            self.go_to_line(dlg.get_line_number())

    def hide_tooltip(self):
        """
        Hide the tooltip widget.

        The tooltip widget is a special QLabel that looks like a tooltip,
        this method is here so it can be hidden as necessary. For example,
        when the user leaves the Linenumber area when hovering over lint
        warnings and errors.
        """
        self._timer_mouse_moving.stop()
        self._last_hover_word = None
        self.clear_extra_selections('code_analysis_highlight')
        if (
            self.tooltip_widget.isVisible()
            and not self.tooltip_widget.is_hint()
        ):
            self.tooltip_widget.hide()

    def _set_completions_hint_idle(self):
        self._completions_hint_idle = True
        self.completion_widget.request_completion_hint()

    def show_hint_for_completion(
        self, word, documentation, is_markdown, at_point
    ):
        """Show hint for completion element."""
        if self.completions_hint and self._completions_hint_idle:
            documentation = documentation.replace(u'\xa0', ' ')
            completion_doc = {
                'name': word,
                'signature': documentation,
                'is_markdown': is_markdown,
            }

            if documentation and len(documentation) > 0:
                # This means that only the object's signature could be resolved
                # by the server, which won't update the hint contents.
                if is_markdown:
                    signature_only = not extract_markdown_prose(documentation)
                else:
                    signature_only = (
                        len(documentation.split('\n\n')) == 2
                        and documentation.startswith(word)
                    )
                if signature_only:
                    self.hide_tooltip()
                    return

                self.show_hint(
                    documentation,
                    inspect_word=word,
                    at_point=at_point,
                    completion_doc=completion_doc,
                    is_markdown=is_markdown,
                )
                self.tooltip_widget.move(at_point)
            else:
                self.hide_tooltip()
        else:
            self.hide_tooltip()

    def update_decorations(self):
        """Update decorations on the visible portion of the screen."""
        if self.underline_errors_enabled:
            self.underline_errors()

        if self.folding_supported and self.code_folding:
            self.highlight_folded_regions()

        # This is required to update decorations whether there are or not
        # underline errors in the visible portion of the screen.
        # See spyder-ide/spyder#14268.
        self.decorations.update()

    def show_code_analysis_results(self, line_number, block_data):
        """Show warning/error messages."""
        code_analysis = block_data.code_analysis
        msglist = []
        max_lines_msglist = 25
        sorted_code_analysis = sorted(code_analysis, key=lambda i: i[2])

        for src, code, sev, msg in sorted_code_analysis:
            if src == 'pylint' and '[' in msg and ']' in msg:
                # Remove extra redundant info from pylint messages
                msg = msg.split(']')[-1]

            msg = msg.strip()
            # Avoid messing TODO, FIXME
            # Prevent error if msg only has one element
            if len(msg) > 1:
                msg = msg[0].upper() + msg[1:]

            # Get individual lines following paragraph format and handle
            # symbols like '<' and '>' to not mess with br tags.
            # Note: Processing multiple paragraphs is necessary for language
            # servers other than Python (see spyder-ide/spyder#9670).
            msg = msg.replace('<', '&lt;').replace('>', '&gt;')
            paragraphs = msg.splitlines()
            new_paragraphs = []
            long_paragraphs = 0
            lines_per_message = 6
            for paragraph in paragraphs:
                new_paragraph = textwrap.wrap(paragraph, width=HINT_MAX_WIDTH)

                if lines_per_message > 2:
                    if len(new_paragraph) > 4:
                        new_paragraph = '<br>'.join(new_paragraph[:4]) + '...'
                        long_paragraphs += 1
                        lines_per_message -= 4
                    else:
                        new_paragraph = '<br>'.join(new_paragraph)
                        lines_per_message -= 1

                    new_paragraphs.append(new_paragraph)

            if len(new_paragraphs) > 1:
                # Define max lines taking into account that in the same
                # tooltip you can find multiple warnings and messages
                # and each one can have multiple lines
                max_lines = 5
                if long_paragraphs != 0:
                    max_lines_msglist -= max_lines * 2
                else:
                    max_lines_msglist -= max_lines
                msg = '<br>'.join(new_paragraphs[:max_lines]) + '<br>'
            else:
                msg = '<br>'.join(new_paragraphs)

            if max_lines_msglist >= 0:
                # Show message code in a new line so it's always visible.
                # Fixes spyder-ide/spyder#22113
                msglist.append(f'{msg}<br><i>Code: {src} - {code}</i>')

        if msglist:
            self.show_tooltip(
                title=_("Code analysis"),
                # The double <br> is necessary to add a line break between
                # multiple messages. That allows to parse them visually more
                # easily.
                text="<br><br>".join(msglist),
                at_line=line_number,
                with_html_format=True
            )
            self.highlight_line_warning(block_data)

    def highlight_line_warning(self, block_data):
        """Highlight errors and warnings in this editor."""
        self.clear_extra_selections('code_analysis_highlight')
        self.highlight_selection('code_analysis_highlight',
                                 block_data._selection(),
                                 background_color=block_data.color)
        self.linenumberarea.update()

    def get_current_warnings(self):
        """
        Get all warnings for the current editor and return
        a list with the message and line number.
        """
        block = self.document().firstBlock()
        line_count = self.document().blockCount()
        warnings = []
        while True:
            data = block.userData()
            if data and data.code_analysis:
                for warning in data.code_analysis:
                    warnings.append([warning[-1], block.blockNumber() + 1])
            # See spyder-ide/spyder#9924
            if block.blockNumber() + 1 == line_count:
                break
            block = block.next()
        return warnings

    def go_to_next_warning(self):
        """
        Go to next code warning message and return new cursor position.
        """
        block = self.textCursor().block()
        line_count = self.document().blockCount()
        for __ in range(line_count):
            line_number = block.blockNumber() + 1
            if line_number < line_count:
                block = block.next()
            else:
                block = self.document().firstBlock()

            data = block.userData()
            if data and data.code_analysis:
                line_number = block.blockNumber() + 1
                self.go_to_line(line_number)
                self.show_code_analysis_results(line_number, data)
                return self.get_position('cursor')

    def go_to_previous_warning(self):
        """
        Go to previous code warning message and return new cursor position.
        """
        block = self.textCursor().block()
        line_count = self.document().blockCount()
        for __ in range(line_count):
            line_number = block.blockNumber() + 1
            if line_number > 1:
                block = block.previous()
            else:
                block = self.document().lastBlock()

            data = block.userData()
            if data and data.code_analysis:
                line_number = block.blockNumber() + 1
                self.go_to_line(line_number)
                self.show_code_analysis_results(line_number, data)
                return self.get_position('cursor')

    def cell_list(self):
        """Get the outline explorer data for all cells."""
        for oedata in self.outlineexplorer_data_list():
            if oedata.def_type == OED.CELL:
                yield oedata

    def get_cell_code(self, cell):
        """
        Get cell code for a given cell.

        If the cell doesn't exist, raises an exception
        """
        selected_block = None
        if isinstance(cell, (str, bytes)):
            for oedata in self.cell_list():
                if oedata.def_name == cell:
                    selected_block = oedata.block
                    break
        else:
            if cell == 0:
                selected_block = self.document().firstBlock()
            else:
                cell_list = list(self.cell_list())
                if cell <= len(cell_list):
                    selected_block = cell_list[cell - 1].block

        if not selected_block:
            raise RuntimeError("Cell {} not found.".format(repr(cell)))

        cursor = QTextCursor(selected_block)
        text, _, off_pos, col_pos = self.get_cell_as_executable_code(cursor)
        return text

    def get_cell_code_and_position(self, cell):
        """
        Get code and position for a given cell.

        If the cell doesn't exist, raise an exception.
        """
        selected_block = None
        if isinstance(cell, (str, bytes)):
            for oedata in self.cell_list():
                if oedata.def_name == cell:
                    selected_block = oedata.block
                    break
        else:
            if cell == 0:
                selected_block = self.document().firstBlock()
            else:
                cell_list = list(self.cell_list())
                if cell <= len(cell_list):
                    selected_block = cell_list[cell - 1].block

        if not selected_block:
            raise RuntimeError("Cell {} not found.".format(repr(cell)))

        cursor = QTextCursor(selected_block)
        text, _, off_pos, col_pos = self.get_cell_as_executable_code(cursor)
        return text, off_pos, col_pos

    def get_cell_count(self):
        """Get number of cells in document."""
        return 1 + len(list(self.cell_list()))

    # ---- Tasks management
    # -------------------------------------------------------------------------
    def show_todo(self, line_number, data):
        """
        Show TODO tooltip when hovering their markers in the line number area.
        """
        self.show_tooltip(
            title=_("To do"),
            text=data.todo,
            at_line=line_number,
        )

    def process_todo(self, todo_results):
        """Process todo finder results"""
        todos = []
        for message, line_number in todo_results:
            block = self.document().findBlockByNumber(line_number - 1)
            if not block.isValid():
                # The results are of a text with more lines. setUserData on
                # an invalid block never frees the data under PySide.
                continue

            data = block.userData()
            if not data:
                data = BlockUserData(self)
                block.setUserData(data)
            todos.append((data, message))

        if todos != self._document_todos:
            for data, _message in self._document_todos:
                data.todo = ''
            for data, message in todos:
                data.todo = message
            self._document_todos[:] = todos

        if todos != self._shown_todos:
            self._shown_todos = todos
            self.linenumberarea.update()
            self.sig_flags_changed.emit()

    # ---- Comments/Indentation
    # -------------------------------------------------------------------------
    def add_prefix(self, prefix):
        """Add prefix to current line or selected line(s)"""
        cursor = self.textCursor()
        if self.has_selected_text():
            # Add prefix to selected line(s)
            start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()

            # Let's see if selection begins at a block start
            first_pos = min([start_pos, end_pos])
            first_cursor = self.textCursor()
            first_cursor.setPosition(first_pos)

            cursor.beginEditBlock()
            cursor.setPosition(end_pos)
            # Check if end_pos is at the start of a block: if so, starting
            # changes from the previous block
            if cursor.atBlockStart():
                cursor.movePosition(QTextCursor.PreviousBlock)
                if cursor.position() < start_pos:
                    cursor.setPosition(start_pos)
            move_number = self.__spaces_for_prefix()

            while cursor.position() >= start_pos:
                cursor.movePosition(QTextCursor.StartOfBlock)
                line_text = str(cursor.block().text())
                if (self.get_character(cursor.position()) == ' '
                        and '#' in prefix and not line_text.isspace()
                        or (not line_text.startswith(' ')
                            and line_text != '')):
                    cursor.movePosition(QTextCursor.Right,
                                        QTextCursor.MoveAnchor,
                                        move_number)
                    cursor.insertText(prefix)
                elif '#' not in prefix:
                    cursor.insertText(prefix)
                if cursor.blockNumber() == 0:
                    # Avoid infinite loop when indenting the very first line
                    break
                cursor.movePosition(QTextCursor.PreviousBlock)
                cursor.movePosition(QTextCursor.EndOfBlock)
            cursor.endEditBlock()
        else:
            # Add prefix to current line
            cursor.beginEditBlock()
            cursor.movePosition(QTextCursor.StartOfBlock)
            if (
                self.get_character(cursor.position()) in (' ', '\t')
                and '#' in prefix
            ):
                cursor.movePosition(QTextCursor.NextWord)
            cursor.insertText(prefix)
            cursor.endEditBlock()

    def __spaces_for_prefix(self):
        """Find the less indented level of text."""
        cursor = self.textCursor()
        if self.has_selected_text():
            # Add prefix to selected line(s)
            start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()

            # Let's see if selection begins at a block start
            first_pos = min([start_pos, end_pos])
            first_cursor = self.textCursor()
            first_cursor.setPosition(first_pos)

            cursor.beginEditBlock()
            cursor.setPosition(end_pos)
            # Check if end_pos is at the start of a block: if so, starting
            # changes from the previous block
            if cursor.atBlockStart():
                cursor.movePosition(QTextCursor.PreviousBlock)
                if cursor.position() < start_pos:
                    cursor.setPosition(start_pos)

            number_spaces = -1
            while cursor.position() >= start_pos:
                cursor.movePosition(QTextCursor.StartOfBlock)
                line_text = str(cursor.block().text())
                start_with_space = line_text.startswith(' ')
                left_number_spaces = self.__number_of_spaces(line_text)
                if not start_with_space:
                    left_number_spaces = 0
                if ((number_spaces == -1
                        or number_spaces > left_number_spaces)
                        and not line_text.isspace() and line_text != ''):
                    number_spaces = left_number_spaces
                if cursor.blockNumber() == 0:
                    # Avoid infinite loop when indenting the very first line
                    break
                cursor.movePosition(QTextCursor.PreviousBlock)
                cursor.movePosition(QTextCursor.EndOfBlock)
            cursor.endEditBlock()
        return number_spaces

    def remove_suffix(self, suffix):
        """
        Remove suffix from current line (there should not be any selection)
        """
        cursor = self.textCursor()
        cursor.setPosition(cursor.position() - qstring_length(suffix),
                           QTextCursor.KeepAnchor)
        if str(cursor.selectedText()) == suffix:
            cursor.removeSelectedText()

    def remove_prefix(self, prefix):
        """Remove prefix from current line or selected line(s)"""
        cursor = self.textCursor()
        if self.has_selected_text():
            # Remove prefix from selected line(s)
            start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()
            cursor.setPosition(start_pos)
            if not cursor.atBlockStart():
                cursor.movePosition(QTextCursor.StartOfBlock)
                start_pos = cursor.position()
            cursor.beginEditBlock()
            cursor.setPosition(end_pos)
            # Check if end_pos is at the start of a block: if so, starting
            # changes from the previous block
            if cursor.atBlockStart():
                cursor.movePosition(QTextCursor.PreviousBlock)
                if cursor.position() < start_pos:
                    cursor.setPosition(start_pos)

            cursor.movePosition(QTextCursor.StartOfBlock)
            old_pos = None
            while cursor.position() >= start_pos:
                new_pos = cursor.position()
                if old_pos == new_pos:
                    break
                else:
                    old_pos = new_pos
                line_text = str(cursor.block().text())
                self.__remove_prefix(prefix, cursor, line_text)
                cursor.movePosition(QTextCursor.PreviousBlock)
            cursor.endEditBlock()
        else:
            # Remove prefix from current line
            cursor.movePosition(QTextCursor.StartOfBlock)
            line_text = str(cursor.block().text())
            self.__remove_prefix(prefix, cursor, line_text)

    def __remove_prefix(self, prefix, cursor, line_text):
        """Handle the removal of the prefix for a single line."""
        cursor.movePosition(QTextCursor.Right,
                            QTextCursor.MoveAnchor,
                            line_text.find(prefix))
        # Handle prefix remove for comments with spaces
        if (prefix.strip() and line_text.lstrip().startswith(prefix + ' ')
                or line_text.startswith(prefix + ' ') and '#' in prefix):
            cursor.movePosition(QTextCursor.Right,
                                QTextCursor.KeepAnchor, len(prefix + ' '))
        # Check for prefix without space
        elif (prefix.strip() and line_text.lstrip().startswith(prefix)
                or line_text.startswith(prefix)):
            cursor.movePosition(QTextCursor.Right,
                                QTextCursor.KeepAnchor, len(prefix))
        cursor.removeSelectedText()

    def __even_number_of_spaces(self, line_text, group=0):
        """
        Get if there is a correct indentation from a group of spaces of a line.
        """
        spaces = re.findall(r'\s+', line_text)
        if len(spaces) - 1 >= group:
            return len(spaces[group]) % len(self.indent_chars) == 0

    def __number_of_spaces(self, line_text, group=0):
        """Get the number of spaces from a group of spaces in a line."""
        spaces = re.findall(r'\s+', line_text)
        if len(spaces) - 1 >= group:
            return len(spaces[group])

    def __get_brackets(self, line_text, closing_brackets=None):
        """
        Return unmatched opening brackets and left-over closing brackets.

        (str, []) -> ([(pos, bracket)], [bracket], comment_pos)

        Iterate through line_text to find unmatched brackets.

        Returns three objects as a tuple:
        1) bracket_stack:
            a list of tuples of pos and char of each unmatched opening bracket
        2) closing brackets:
            this line's unmatched closing brackets + arg closing_brackets.
            If this line ad no closing brackets, arg closing_brackets might
            be matched with previously unmatched opening brackets in this line.
        3) Pos at which a # comment begins. -1 if it doesn't.'
        """
        closing_brackets = [] if closing_brackets is None else closing_brackets

        # Remove inline comment and check brackets
        bracket_stack = []  # list containing this lines unmatched opening
        # same deal, for closing though. Ignore if bracket stack not empty,
        # since they are mismatched in that case.
        bracket_unmatched_closing = []
        comment_pos = -1
        deactivate = None
        escaped = False
        pos, c = None, None
        for pos, c in enumerate(line_text):
            # Handle '\' inside strings
            if escaped:
                escaped = False
            # Handle strings
            elif deactivate:
                if c == deactivate:
                    deactivate = None
                elif c == "\\":
                    escaped = True
            elif c in ["'", '"']:
                deactivate = c
            # Handle comments
            elif c == "#":
                comment_pos = pos
                break
            # Handle brackets
            elif c in ('(', '[', '{'):
                bracket_stack.append((pos, c))
            elif c in (')', ']', '}'):
                if bracket_stack and bracket_stack[-1][1] == \
                        {')': '(', ']': '[', '}': '{'}[c]:
                    bracket_stack.pop()
                else:
                    bracket_unmatched_closing.append(c)
        del pos, deactivate, escaped
        # If no closing brackets are left over from this line,
        # check the ones from previous iterations' prevlines
        if not bracket_unmatched_closing:
            for c in list(closing_brackets):
                if bracket_stack and bracket_stack[-1][1] == \
                        {')': '(', ']': '[', '}': '{'}[c]:
                    bracket_stack.pop()
                    closing_brackets.remove(c)
                else:
                    break
        del c
        closing_brackets = bracket_unmatched_closing + closing_brackets
        return (bracket_stack, closing_brackets, comment_pos)

    def fix_indent(self, *args, **kwargs):
        """Indent line according to the preferences"""
        if self.is_python_like():
            ret = self.fix_indent_smart(*args, **kwargs)
        else:
            ret = self.simple_indentation(*args, **kwargs)
        return ret

    def simple_indentation(self, forward=True, **kwargs):
        """
        Simply preserve the indentation-level of the previous line.
        """
        cursor = self.textCursor()
        block_nb = cursor.blockNumber()
        prev_block = self.document().findBlockByNumber(block_nb - 1)
        prevline = str(prev_block.text())

        indentation = re.match(r"\s*", prevline).group()
        # Unident
        if not forward:
            indentation = indentation[len(self.indent_chars):]

        cursor.insertText(indentation)
        return False  # simple indentation don't fix indentation

    def find_indentation(self, forward=True, cur_indent=None):
        """
        Find indentation (Python only, no text selection)

        forward=True: fix indent only if text is not enough indented
                      (otherwise force indent)
        forward=False: fix indent only if text is too much indented
                       (otherwise force unindent)

        max_blank_lines: maximum number of blank lines to search before giving
            up

        cur_indent: current indent. This is the indent before we started
            processing. E.g. when returning, indent before rstrip.

        Returns the indentation for the current line

        Assumes self.is_python_like() to return True
        """
        cursor = self.textCursor()
        block_nb = cursor.blockNumber()
        # find the line that contains our scope
        line_in_block = False
        visual_indent = False
        add_indent = 0  # How many levels of indent to add
        prevline = None
        prevtext = ""
        empty_lines = True

        closing_brackets = []
        for prevline in range(block_nb - 1, -1, -1):
            cursor.movePosition(QTextCursor.PreviousBlock)
            prevtext = str(cursor.block().text()).rstrip()

            bracket_stack, closing_brackets, comment_pos = self.__get_brackets(
                prevtext, closing_brackets)

            if not prevtext:
                continue

            if prevtext.endswith((':', '\\')):
                # Presume a block was started
                line_in_block = True  # add one level of indent to correct_indent

            if bracket_stack or not closing_brackets:
                break

            if prevtext.strip() != '':
                empty_lines = False

        if empty_lines and prevline is not None and prevline < block_nb - 2:
            # The previous line is too far, ignore
            prevtext = ''
            prevline = block_nb - 2
            line_in_block = False

        # splits of prevtext happen a few times. Let's just do it once
        words = re.split(r'[\s\(\[\{\}\]\)]', prevtext.lstrip())

        if line_in_block:
            add_indent += 1

        if prevtext:
            if bracket_stack:
                # Hanging indent
                if prevtext.endswith(('(', '[', '{')):
                    add_indent += 1
                    if words[0] in ('class', 'def', 'elif', 'except', 'for',
                                    'if', 'while', 'with'):
                        add_indent += 1
                    elif not (  # I'm not sure this block should exist here
                            (
                                self.tab_stop_width_spaces
                                if self.indent_chars == '\t' else
                                len(self.indent_chars)
                            ) * 2 < len(prevtext)):
                        visual_indent = True
                else:
                    # There's stuff after unmatched opening brackets
                    visual_indent = True
            elif (words[-1] in ('continue', 'break', 'pass',)
                  or words[0] == "return" and not line_in_block
                  ):
                add_indent -= 1

        if prevline:
            prevline_indent = self.get_block_indentation(prevline)
        else:
            prevline_indent = 0

        if visual_indent:  # can only be true if bracket_stack
            correct_indent = bracket_stack[-1][0] + 1
        elif add_indent:
            # Indent
            if self.indent_chars == '\t':
                correct_indent = prevline_indent + self.tab_stop_width_spaces * add_indent
            else:
                correct_indent = prevline_indent + len(self.indent_chars) * add_indent
        else:
            correct_indent = prevline_indent

        # TODO untangle this block
        if prevline and not bracket_stack and not prevtext.endswith(':'):
            if forward:
                # Keep indentation of previous line
                ref_line = block_nb - 1
            else:
                # Find indentation context
                ref_line = prevline
            if cur_indent is None:
                cur_indent = self.get_block_indentation(ref_line)
            is_blank = not self.get_text_line(ref_line).strip()
            trailing_text = self.get_text_line(block_nb).strip()
            # If brackets are matched and no block gets opened
            # Match the above line's indent and nudge to the next multiple of 4

            if cur_indent < prevline_indent and (trailing_text or is_blank):
                # if line directly above is blank or there is text after cursor
                # Ceiling division
                correct_indent = -(-cur_indent // len(self.indent_chars)) * \
                    len(self.indent_chars)
        return correct_indent

    def fix_indent_smart(self, forward=True, cur_indent=None):
        """
        Fix indentation (Python only, no text selection)

        forward=True: fix indent only if text is not enough indented
                      (otherwise force indent)
        forward=False: fix indent only if text is too much indented
                       (otherwise force unindent)

        max_blank_lines: maximum number of blank lines to search before giving
            up

        cur_indent: current indent. This is the indent before we started
            processing. E.g. when returning, indent before rstrip.

        Returns True if indent needed to be fixed

        Assumes self.is_python_like() to return True
        """
        cursor = self.textCursor()
        block_nb = cursor.blockNumber()
        indent = self.get_block_indentation(block_nb)

        correct_indent = self.find_indentation(forward, cur_indent)

        if correct_indent >= 0 and not (
                indent == correct_indent or
                forward and indent > correct_indent or
                not forward and indent < correct_indent
                ):
            # Insert the determined indent
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.StartOfBlock)
            if self.indent_chars == '\t':
                indent = indent // self.tab_stop_width_spaces
            cursor.setPosition(cursor.position()+indent, QTextCursor.KeepAnchor)
            cursor.removeSelectedText()
            if self.indent_chars == '\t':
                indent_text = (
                    '\t' * (correct_indent // self.tab_stop_width_spaces) +
                    ' ' * (correct_indent % self.tab_stop_width_spaces)
                )
            else:
                indent_text = ' '*correct_indent
            cursor.insertText(indent_text)
            return True
        return False

    def clear_all_output(self):
        """Removes all output in the ipynb format (Json only)"""
        try:
            nb = nbformat.reads(self.toPlainText(), as_version=4)
            if nb.cells:
                for cell in nb.cells:
                    if 'outputs' in cell:
                        cell['outputs'] = []
                    if 'prompt_number' in cell:
                        cell['prompt_number'] = None
            # We do the following rather than using self.setPlainText
            # to benefit from QTextEdit's undo/redo feature.
            self.selectAll()
            self.skip_rstrip = True
            self.insertPlainText(nbformat.writes(nb))
            self.skip_rstrip = False
        except Exception as e:
            QMessageBox.critical(self, _('Removal error'),
                           _("It was not possible to remove outputs from "
                             "this notebook. The error is:\n\n") + \
                             str(e))
            return

    def convert_notebook(self):
        """Convert an IPython notebook to a Python script in editor"""
        try:
            nb = nbformat.reads(self.toPlainText(), as_version=4)
            script = nbexporter().from_notebook_node(nb)[0]
        except Exception as e:
            QMessageBox.critical(self, _('Conversion error'),
                                 _("It was not possible to convert this "
                                 "notebook. The error is:\n\n") + \
                                 str(e))
            return
        self.sig_new_file.emit(script)

    def indent(self, force=False):
        """
        Indent current line or selection

        force=True: indent even if cursor is not a the beginning of the line
        """
        leading_text = self.get_text('sol', 'cursor')
        if self.has_selected_text():
            self.add_prefix(self.indent_chars)
        elif (force or not leading_text.strip() or
                (self.tab_indents and self.tab_mode)):
            if self.is_python_like():
                if not self.fix_indent(forward=True):
                    self.add_prefix(self.indent_chars)
            else:
                self.add_prefix(self.indent_chars)
        else:
            if len(self.indent_chars) > 1:
                length = len(self.indent_chars)
                self.insert_text(" "*(length-(len(leading_text) % length)))
            else:
                self.insert_text(self.indent_chars)

    def indent_or_replace(self):
        """Indent or replace by 4 spaces depending on selection and tab mode"""
        if (self.tab_indents and self.tab_mode) or not self.has_selected_text():
            self.indent()
        else:
            cursor = self.textCursor()
            if self.get_selected_text() == str(cursor.block().text()):
                self.indent()
            else:
                cursor1 = self.textCursor()
                cursor1.setPosition(cursor.selectionStart())
                cursor2 = self.textCursor()
                cursor2.setPosition(cursor.selectionEnd())
                if cursor1.blockNumber() != cursor2.blockNumber():
                    self.indent()
                else:
                    self.replace(self.indent_chars)

    def unindent(self, force=False):
        """
        Unindent current line or selection

        force=True: unindent even if cursor is not a the beginning of the line
        """
        if self.has_selected_text():
            if self.indent_chars == "\t":
                # Tabs, remove one tab
                self.remove_prefix(self.indent_chars)
            else:
                # Spaces
                space_count = len(self.indent_chars)
                leading_spaces = self.__spaces_for_prefix()
                remainder = leading_spaces % space_count
                if remainder:
                    # Get block on "space multiple grid".
                    # See spyder-ide/spyder#5734.
                    self.remove_prefix(" "*remainder)
                else:
                    # Unindent one space multiple
                    self.remove_prefix(self.indent_chars)
        else:
            leading_text = self.get_text('sol', 'cursor')
            if (force or not leading_text.strip() or
                    (self.tab_indents and self.tab_mode)):
                if self.is_python_like():
                    if not self.fix_indent(forward=False):
                        self.remove_prefix(self.indent_chars)
                elif leading_text.endswith('\t'):
                    self.remove_prefix('\t')
                else:
                    self.remove_prefix(self.indent_chars)

    @Slot()
    def toggle_comment(self):
        """Toggle comment on current line or selection"""
        cursor = self.textCursor()
        start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()
        cursor.setPosition(end_pos)
        last_line = cursor.block().blockNumber()
        if cursor.atBlockStart() and start_pos != end_pos:
            last_line -= 1
        cursor.setPosition(start_pos)
        first_line = cursor.block().blockNumber()
        # If the selection contains only commented lines and surrounding
        # whitespace, uncomment. Otherwise, comment.
        is_comment_or_whitespace = True
        at_least_one_comment = False
        for _line_nb in range(first_line, last_line+1):
            text = str(cursor.block().text()).lstrip()
            is_comment = text.startswith(self.comment_string)
            is_whitespace = (text == '')
            is_comment_or_whitespace *= (is_comment or is_whitespace)
            if is_comment:
                at_least_one_comment = True
            cursor.movePosition(QTextCursor.NextBlock)
        if is_comment_or_whitespace and at_least_one_comment:
            self.uncomment()
        else:
            self.comment()

    def is_comment(self, block):
        """Detect inline comments.

        Return True if the block is an inline comment.
        """
        if block is None:
            return False
        text = str(block.text()).lstrip()
        return text.startswith(self.comment_string)

    def comment(self):
        """Comment current line or selection."""
        self.add_prefix(self.comment_string + ' ')

    def uncomment(self):
        """Uncomment current line or selection."""
        blockcomment = self.unblockcomment()
        if not blockcomment:
            self.remove_prefix(self.comment_string)

    def __blockcomment_bar(self, compatibility=False):
        """Handle versions of blockcomment bar for backwards compatibility."""
        # Blockcomment bar in Spyder version >= 4
        blockcomment_bar = self.comment_string + ' ' + '=' * (
                                    79 - len(self.comment_string + ' '))
        if compatibility:
            # Blockcomment bar in Spyder version < 4
            blockcomment_bar = self.comment_string + '=' * (
                                    79 - len(self.comment_string))
        return blockcomment_bar

    def transform_to_uppercase(self):
        """Change to uppercase current line or selection."""
        cursor = self.textCursor()
        prev_pos = cursor.position()
        selected_text = str(cursor.selectedText())

        if len(selected_text) == 0:
            prev_pos = cursor.position()
            cursor.select(QTextCursor.WordUnderCursor)
            selected_text = str(cursor.selectedText())

        s = selected_text.upper()
        cursor.insertText(s)
        self.set_cursor_position(prev_pos)

    def transform_to_lowercase(self):
        """Change to lowercase current line or selection."""
        cursor = self.textCursor()
        prev_pos = cursor.position()
        selected_text = str(cursor.selectedText())

        if len(selected_text) == 0:
            prev_pos = cursor.position()
            cursor.select(QTextCursor.WordUnderCursor)
            selected_text = str(cursor.selectedText())

        s = selected_text.lower()
        cursor.insertText(s)
        self.set_cursor_position(prev_pos)

    def blockcomment(self):
        """Block comment current line or selection."""
        comline = self.__blockcomment_bar() + self.get_line_separator()
        cursor = self.textCursor()
        if self.has_selected_text():
            self.extend_selection_to_complete_lines()
            start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()
        else:
            start_pos = end_pos = cursor.position()
        cursor.beginEditBlock()
        cursor.setPosition(start_pos)
        cursor.movePosition(QTextCursor.StartOfBlock)
        while cursor.position() <= end_pos:
            cursor.insertText(self.comment_string + " ")
            cursor.movePosition(QTextCursor.EndOfBlock)
            if cursor.atEnd():
                break
            cursor.movePosition(QTextCursor.NextBlock)
            end_pos += len(self.comment_string + " ")
        cursor.setPosition(end_pos)
        cursor.movePosition(QTextCursor.EndOfBlock)
        if cursor.atEnd():
            cursor.insertText(self.get_line_separator())
        else:
            cursor.movePosition(QTextCursor.NextBlock)
        cursor.insertText(comline)
        cursor.setPosition(start_pos)
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.insertText(comline)
        cursor.endEditBlock()

    def unblockcomment(self):
        """Un-block comment current line or selection."""
        # Needed for backward compatibility with Spyder previous blockcomments.
        # See spyder-ide/spyder#2845.
        unblockcomment = self.__unblockcomment()
        if not unblockcomment:
            unblockcomment = self.__unblockcomment(compatibility=True)
        else:
            return unblockcomment

    def __unblockcomment(self, compatibility=False):
        """Un-block comment current line or selection helper."""
        def __is_comment_bar(cursor):
            return str(cursor.block().text()).startswith(
                self.__blockcomment_bar(compatibility=compatibility)
            )

        def __in_block_comment(cursor):
            cs = self.comment_string
            return str(cursor.block().text()).startswith(cs)
        # Finding first comment bar
        cursor1 = self.textCursor()
        if __is_comment_bar(cursor1):
            return
        while not __is_comment_bar(cursor1):
            if not __in_block_comment(cursor1):
                return False
            cursor1.movePosition(QTextCursor.PreviousBlock)
            if cursor1.blockNumber() == 0:
                break
        if not __is_comment_bar(cursor1):
            return False

        # Finding second comment bar
        cursor2 = QTextCursor(cursor1)
        cursor2.movePosition(QTextCursor.NextBlock)
        while not __is_comment_bar(cursor2) and __in_block_comment(cursor2):
            cursor2.movePosition(QTextCursor.NextBlock)
            if cursor2.block() == self.document().lastBlock():
                break
        if not __is_comment_bar(cursor2):
            return False
        # Removing block comment
        cursor3 = self.textCursor()
        cursor3.beginEditBlock()
        cursor3.setPosition(cursor1.position())
        cursor3.movePosition(QTextCursor.NextBlock)
        while cursor3.position() < cursor2.position():
            cursor3.movePosition(QTextCursor.NextCharacter,
                                 QTextCursor.KeepAnchor)
            if not cursor3.atBlockEnd():
                # standard commenting inserts '# ' but a trailing space on an
                # empty line might be stripped.
                if not compatibility:
                    cursor3.movePosition(QTextCursor.NextCharacter,
                                         QTextCursor.KeepAnchor)
            cursor3.removeSelectedText()
            cursor3.movePosition(QTextCursor.NextBlock)
        for cursor in (cursor2, cursor1):
            cursor3.setPosition(cursor.position())
            cursor3.select(QTextCursor.BlockUnderCursor)
            cursor3.removeSelectedText()
        cursor3.endEditBlock()
        return True

    def create_new_cell(self):
        firstline = '# %%' + self.get_line_separator()
        endline = self.get_line_separator()
        cursor = self.textCursor()
        if self.has_selected_text():
            self.extend_selection_to_complete_lines()
            start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()
            endline = self.get_line_separator() + '# %%'
        else:
            start_pos = end_pos = cursor.position()

        # Add cell comment or enclose current selection in cells
        cursor.beginEditBlock()
        cursor.setPosition(end_pos)
        cursor.movePosition(QTextCursor.EndOfBlock)
        cursor.insertText(endline)
        cursor.setPosition(start_pos)
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.insertText(firstline)
        cursor.endEditBlock()

    # ---- Kill ring handlers
    # Taken from Jupyter's QtConsole
    # Copyright (c) 2001-2015, IPython Development Team
    # Copyright (c) 2015-, Jupyter Development Team
    # -------------------------------------------------------------------------
    def kill_line_end(self):
        """Kill the text on the current line from the cursor forward"""
        cursor = self.textCursor()
        cursor.clearSelection()
        cursor.movePosition(QTextCursor.EndOfLine, QTextCursor.KeepAnchor)
        if not cursor.hasSelection():
            # Line deletion
            cursor.movePosition(QTextCursor.NextBlock,
                                QTextCursor.KeepAnchor)
        self._kill_ring.kill_cursor(cursor)
        self.setTextCursor(cursor)

    def kill_line_start(self):
        """Kill the text on the current line from the cursor backward"""
        cursor = self.textCursor()
        cursor.clearSelection()
        cursor.movePosition(QTextCursor.StartOfBlock,
                            QTextCursor.KeepAnchor)
        self._kill_ring.kill_cursor(cursor)
        self.setTextCursor(cursor)

    def _get_word_start_cursor(self, position):
        """Find the start of the word to the left of the given position. If a
           sequence of non-word characters precedes the first word, skip over
           them. (This emulates the behavior of bash, emacs, etc.)
        """
        document = self.document()
        position -= 1
        while (position and not
               self.is_letter_or_number(document.characterAt(position))):
            position -= 1
        while position and self.is_letter_or_number(
                document.characterAt(position)):
            position -= 1
        cursor = self.textCursor()
        cursor.setPosition(self.next_cursor_position())
        return cursor

    def _get_word_end_cursor(self, position):
        """Find the end of the word to the right of the given position. If a
           sequence of non-word characters precedes the first word, skip over
           them. (This emulates the behavior of bash, emacs, etc.)
        """
        document = self.document()
        cursor = self.textCursor()
        position = cursor.position()
        cursor.movePosition(QTextCursor.End)
        end = cursor.position()
        while (position < end and
               not self.is_letter_or_number(document.characterAt(position))):
            position = self.next_cursor_position(position)
        while (position < end and
               self.is_letter_or_number(document.characterAt(position))):
            position = self.next_cursor_position(position)
        cursor.setPosition(position)
        return cursor

    def kill_prev_word(self):
        """Kill the previous word"""
        position = self.textCursor().position()
        cursor = self._get_word_start_cursor(position)
        cursor.setPosition(position, QTextCursor.KeepAnchor)
        self._kill_ring.kill_cursor(cursor)
        self.setTextCursor(cursor)

    def kill_next_word(self):
        """Kill the next word"""
        position = self.textCursor().position()
        cursor = self._get_word_end_cursor(position)
        cursor.setPosition(position, QTextCursor.KeepAnchor)
        self._kill_ring.kill_cursor(cursor)
        self.setTextCursor(cursor)

    # ---- Autoinsertion of quotes/colons
    # -------------------------------------------------------------------------
    def _get_syntax_context(self, cursor):
        """
        Whether the cursor is in a string, a comment or neither.

        Returns ``TokenKind.STRING``, ``TokenKind.COMMENT`` or
        ``TokenKind.NORMAL``. The character after the cursor decides. At the
        end of a line, the character before it does.
        """
        block = cursor.block()
        character = cursor.position() - block.position()
        if cursor.atBlockEnd() and character > 0:
            character -= 1

        snapshot, line = self._find_parsed_line(block)
        if snapshot is None:
            return TokenKind.NORMAL

        return snapshot.get_context_at(line, character)

    def _find_parsed_line(self, block):
        """
        Get a parsed state that has the text of a block, and its line there.

        While a key is handled for several cursors, the state before the key
        is used for the line of each one until it is edited. The state of the
        text inside an edit block takes a parse.
        """
        if (
            self._key_line is not None
            and block == self._key_line[0]
            and self._is_key_line_unedited()
        ):
            snapshot = self.highlighter.get_snapshot_before_edit_block()
            return snapshot, self._key_line[1]

        return self.highlighter.get_snapshot(), block.blockNumber()

    def _in_string_before_cursor(self, cursor=None):
        """
        Is the character before the cursor, or before its selection, in a
        string?

        A lookup inside an edit block reads the whole text. Call this
        before the block. The current cursor is used if *cursor* is None.
        """
        cursor = self.textCursor() if cursor is None else QTextCursor(cursor)
        cursor.setPosition(cursor.selectionStart())
        if cursor.atBlockStart():
            return False

        cursor.movePosition(QTextCursor.PreviousCharacter)
        return self.in_string(cursor=cursor)

    def in_comment_or_string(self, cursor=None, position=None):
        """Is the cursor or position inside or next to a comment or string?

        If *cursor* is None, *position* is used instead. If *position* is also
        None, then the current cursor position is used.
        """
        if self.highlighter is None:
            return False

        if cursor is None:
            cursor = self.textCursor()
            if position:
                cursor.setPosition(position)

        return self._get_syntax_context(cursor) != TokenKind.NORMAL

    def __colon_keyword(self, text):
        stmt_kws = ['def', 'for', 'if', 'while', 'with', 'class', 'elif',
                    'except']
        whole_kws = ['else', 'try', 'except', 'finally']
        text = text.lstrip()
        words = text.split()
        if any([text == wk for wk in whole_kws]):
            return True
        elif len(words) < 2:
            return False
        elif any([words[0] == sk for sk in stmt_kws]):
            return True
        else:
            return False

    def __forbidden_colon_end_char(self, text):
        end_chars = [':', '\\', '[', '{', '(', ',']
        text = text.rstrip()
        if any([text.endswith(c) for c in end_chars]):
            return True
        else:
            return False

    def __has_colon_not_in_brackets(self, text, block):
        """
        Return whether a string has a colon which is not between brackets.
        This function returns True if the given string has a colon which is
        not between a pair of (round, square or curly) brackets. It assumes
        that the brackets in the string are balanced.
        """
        bracket_ext = self.editor_extensions.get(CloseBracketsExtension)
        for pos, char in enumerate(text):
            if (char == ':' and
                    not bracket_ext.unmatched_brackets_in_line(
                        text[:pos], block=block)):
                return True
        return False

    def __has_unmatched_opening_bracket(self, position):
        """
        Checks if there are any unmatched opening brackets before a position.
        """
        for brace in [']', ')', '}']:
            match = self.find_brace_match(position, brace, forward=False)
            if match is not None:
                return True
        return False

    def autoinsert_colons(self, cursor=None):
        """
        Decide if we want to autoinsert colons

        The current cursor is used if *cursor* is None.
        """
        bracket_ext = self.editor_extensions.get(CloseBracketsExtension)
        self.completion_widget.hide()
        if cursor is None:
            cursor = self.textCursor()

        block = cursor.block()
        line_text = block.text()
        if not cursor.atBlockEnd():
            return False
        elif self.in_comment_or_string(cursor=cursor):
            return False
        elif not self.__colon_keyword(line_text):
            return False
        elif self.__forbidden_colon_end_char(line_text):
            return False
        elif bracket_ext.unmatched_brackets_in_line(line_text, block=block):
            return False
        elif self.__has_colon_not_in_brackets(line_text, block):
            return False
        elif self.__has_unmatched_opening_bracket(cursor.position()):
            return False
        else:
            return True

    def next_char(self):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.NextCharacter,
                            QTextCursor.KeepAnchor)
        next_char = str(cursor.selectedText())
        return next_char

    def find_brace_match(self, position, brace, forward,
                         ignore_brace=None, stop=None):
        """
        Returns position of matching brace.

        Reimplemented to take the pair of a brace of the code from the
        syntax tree. A brace that the parser found no partner for has none.
        """
        document = self.document()
        if (
            ignore_brace is None
            and stop is None
            and self.highlighter is not None
            and forward == (brace in BRACKETS)
            and document.characterAt(position) == brace
        ):
            block = document.findBlock(position)
            snapshot, line = self._find_parsed_line(block)
            if snapshot is not None:
                column = position - block.position()
                match = snapshot.find_matching_bracket(line, column)
                if match == UNPAIRED:
                    return None

                if (
                    self._key_line is not None
                    and match is not None
                    and match[0] != line
                ):
                    # The number of the other line can be another one now
                    snapshot = self.highlighter.get_snapshot()
                    match = snapshot.find_matching_bracket(
                        block.blockNumber(), column
                    )
                    if match == UNPAIRED:
                        return None

                if match is not None:
                    match_line, character = match
                    return (
                        document.findBlockByNumber(match_line).position()
                        + character
                    )

        return super().find_brace_match(
            position, brace, forward, ignore_brace, stop
        )

    def in_comment(self, cursor=None, position=None):
        """Returns True if the given position is inside a comment.

        Parameters
        ----------
        cursor : QTextCursor, optional
            The position to check.
        position : int, optional
            The position to check if *cursor* is None. This parameter
            is ignored when *cursor* is not None.

        If both *cursor* and *position* are none, then the position returned
        by self.textCursor() is used instead.
        """
        if self.highlighter is None:
            return False

        if cursor is None:
            cursor = self.textCursor()
            if position is not None:
                cursor.setPosition(position)

        return self._get_syntax_context(cursor) == TokenKind.COMMENT

    def in_string(self, cursor=None, position=None):
        """Returns True if the given position is inside a string.

        Parameters
        ----------
        cursor : QTextCursor, optional
            The position to check.
        position : int, optional
            The position to check if *cursor* is None. This parameter
            is ignored when *cursor* is not None.

        If both *cursor* and *position* are none, then the position returned
        by self.textCursor() is used instead.
        """
        if self.highlighter is None:
            return False

        if cursor is None:
            cursor = self.textCursor()
            if position is not None:
                cursor.setPosition(position)

        return self._get_syntax_context(cursor) == TokenKind.STRING

    # ---- Folding
    # -------------------------------------------------------------------------
    def collapse_all(self):
        """Collapse all foldable regions."""
        self.folding_panel.collapse_all()

    def expand_all(self):
        """Expand all foldable regions."""
        self.folding_panel.expand_all()

    def collapse_expand_current_region(self):
        """Collapse or expand the foldable region around the cursor."""
        self.folding_panel.toggle_fold_around_cursor()

    # ---- Qt Event handlers
    # -------------------------------------------------------------------------
    def keyReleaseEvent(self, event):
        """Override Qt method."""
        self.sig_key_released.emit(event)
        key = event.key()
        direction_keys = {Qt.Key_Up, Qt.Key_Left, Qt.Key_Right, Qt.Key_Down}

        # Update decorations after releasing these keys because they don't
        # trigger the emission of the valueChanged signal in
        # verticalScrollBar.
        # See https://bugreports.qt.io/browse/QTBUG-25365, which should be
        # fixed in Qt 6.
        if key in {Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown}:
            self.update_decorations_timer.start()

        self._restore_editor_cursor_and_selections()
        super().keyReleaseEvent(event)
        event.ignore()

    def event(self, event):
        """Qt method override."""
        if event.type() == QEvent.ShortcutOverride:
            event.ignore()
            return False
        else:
            return super().event(event)

    def _handle_keypress_event(self, event):
        """Handle keypress events."""
        TextEditBaseWidget.keyPressEvent(self, event)

        # Trigger the following actions only if the event generates
        # a text change.
        text = str(event.text())
        if text:
            # The next three lines are a workaround for a quirk of
            # QTextEdit on Linux with Qt < 5.15, MacOs and Windows.
            # See spyder-ide/spyder#12663 and
            # https://bugreports.qt.io/browse/QTBUG-35861
            if (
                parse(QT_VERSION) < parse('5.15')
                or os.name == 'nt' or sys.platform == 'darwin'
            ):
                cursor = self.textCursor()
                cursor.setPosition(cursor.position())
                self.setTextCursor(cursor)
            self.sig_text_was_inserted.emit()

    def keyPressEvent(self, event):
        """Reimplement Qt method."""
        if self.completions_hint_after_ms > 0:
            self._completions_hint_idle = False
            self._timer_completions_hint.start(self.completions_hint_after_ms)
        else:
            self._set_completions_hint_idle()

        # Only set overwrite mode during key handling to allow correct painting
        # of multiple overwrite cursors. Must unset overwrite before return.
        self.setOverwriteMode(self.overwrite_mode)
        self.start_cursor_blink()  # reset cursor blink by reseting timer

        # Handle key press events when using extra cursors
        if self.extra_cursors:
            self.handle_multi_cursor_keypress(event)
            self.setOverwriteMode(False)
            return

        # Send the signal to the editor's extension.
        event.ignore()
        self.sig_key_pressed.emit(event)

        self._last_pressed_key = key = event.key()
        self._last_key_pressed_text = text = str(event.text())
        has_selection = self.has_selected_text()
        ctrl = event.modifiers() & Qt.ControlModifier
        shift = event.modifiers() & Qt.ShiftModifier

        if text:
            # Tab introduces "\t" as text
            if key != Qt.Key_Tab:
                self.reject_inline_completions()
            self.clear_occurrences()

        if key in {Qt.Key_Up, Qt.Key_Left, Qt.Key_Right, Qt.Key_Down}:
            self.hide_tooltip()

        if key in {Qt.Key_PageUp, Qt.Key_PageDown}:
            self.hide_tooltip()
            self.hide_calltip()

        if event.isAccepted():
            # The event was handled by one of the editor extension.
            self.setOverwriteMode(False)
            return

        if key in [Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt,
                   Qt.Key_Meta, Qt.KeypadModifier]:
            self.setOverwriteMode(False)
            # The user pressed only a modifier key.
            if event.modifiers() == self.mouse_shortcuts['goto_definition']:
                pos = self.mapFromGlobal(QCursor.pos())
                pos = self.calculate_real_position_from_global(pos)
                if self._handle_goto_uri_event(pos):
                    event.accept()
                    return

                if self._handle_goto_definition_event(pos):
                    event.accept()
                    return
            return

        # Explicitly handle undo/redo for custom undo stack
        if event.matches(QKeySequence.Undo):
            self.undo()
            event.accept()
            self.setOverwriteMode(False)
            return
        elif event.matches(QKeySequence.Redo):
            self.redo()
            event.accept()
            self.setOverwriteMode(False)
            return

        # ---- Handle hard coded and builtin actions
        operators = {'+', '-', '*', '**', '/', '//', '%', '@', '<<', '>>',
                     '&', '|', '^', '~', '<', '>', '<=', '>=', '==', '!='}
        delimiters = {',', ':', ';', '@', '=', '->', '+=', '-=', '*=', '/=',
                      '//=', '%=', '@=', '&=', '|=', '^=', '>>=', '<<=', '**='}

        if text not in self.auto_completion_characters:
            if text in operators or text in delimiters:
                self.completion_widget.hide()

        if key in (Qt.Key_Enter, Qt.Key_Return):
            if not shift and not ctrl:
                if (
                    self.add_colons_enabled and
                    self.is_python_like() and
                    self.autoinsert_colons()
                ):
                    in_string = (
                        self.strip_trailing_spaces_on_modify
                        and self._in_string_before_cursor()
                    )
                    self.textCursor().beginEditBlock()
                    self.insert_text(':' + self.get_line_separator())
                    if self.strip_trailing_spaces_on_modify:
                        self.fix_and_strip_indent(in_string=in_string)
                    else:
                        self.fix_indent()
                    self.textCursor().endEditBlock()
                elif self.is_completion_widget_visible():
                    self.select_completion_list()
                else:
                    in_string = (
                        self.strip_trailing_spaces_on_modify
                        and self._in_string_before_cursor()
                    )
                    self.textCursor().beginEditBlock()
                    cur_indent = self.get_block_indentation(
                        self.textCursor().blockNumber())
                    self._handle_keypress_event(event)

                    if self.strip_trailing_spaces_on_modify:
                        self.fix_and_strip_indent(
                            cur_indent=cur_indent, in_string=in_string
                        )
                    else:
                        self.fix_indent(cur_indent=cur_indent)
                    self.textCursor().endEditBlock()
        elif key == Qt.Key_Insert and not shift and not ctrl:
            self.overwrite_mode = not self.overwrite_mode
        elif key == Qt.Key_Backspace and not shift and not ctrl:
            if has_selection or not self.intelligent_backspace:
                self._handle_keypress_event(event)
            else:
                leading_text = self.get_text('sol', 'cursor')
                leading_length = len(leading_text)
                trailing_spaces = leading_length - len(leading_text.rstrip())
                trailing_text = self.get_text('cursor', 'eol')
                matches = ('()', '[]', '{}', '\'\'', '""')
                if (
                    not leading_text.strip() and
                    (leading_length > len(self.indent_chars))
                ):
                    if leading_length % len(self.indent_chars) == 0:
                        self.unindent()
                    else:
                        self._handle_keypress_event(event)
                elif trailing_spaces and not trailing_text.strip():
                    self.remove_suffix(leading_text[-trailing_spaces:])
                elif (
                    leading_text and
                    trailing_text and
                    (leading_text[-1] + trailing_text[0] in matches)
                ):
                    cursor = self.textCursor()
                    cursor.movePosition(QTextCursor.PreviousCharacter)
                    cursor.movePosition(QTextCursor.NextCharacter,
                                        QTextCursor.KeepAnchor, 2)
                    cursor.removeSelectedText()
                else:
                    self._handle_keypress_event(event)
        elif key == Qt.Key_Escape:
            self.reject_inline_completions()
            self._handle_keypress_event(event)
        elif key == Qt.Key_Home:
            self.stdkey_home(shift, ctrl)
        elif key == Qt.Key_End:
            # See spyder-ide/spyder#495: on MacOS X, it is necessary to
            # redefine this basic action which should have been implemented
            # natively
            self.stdkey_end(shift, ctrl)
        elif (
            text in self.auto_completion_characters and
            self.automatic_completions
        ):
            self.insert_text(text)
            if text == ".":
                if not self.in_comment_or_string():
                    text = self.get_text('sol', 'cursor')
                    last_obj = getobj(text)
                    prev_char = text[-2] if len(text) > 1 else ''
                    if (
                        prev_char in {')', ']', '}'} or
                        (last_obj and not last_obj.isdigit())
                    ):
                        # Completions should be triggered immediately when
                        # an autocompletion character is introduced.
                        self.do_completion(automatic=True)
            else:
                self.do_completion(automatic=True)
        elif (
            text in self.signature_completion_characters and
            not self.has_selected_text()
        ):
            self.insert_text(text)
            self.request_signature()
        elif (
            key == Qt.Key_Colon and
            not has_selection and
            self.auto_unindent_enabled
        ):
            leading_text = self.get_text('sol', 'cursor')
            if leading_text.lstrip() in ('else', 'finally'):
                ind = lambda txt: len(txt) - len(txt.lstrip())
                prevtxt = str(self.textCursor().block().previous().text())
                if self.language == 'Python':
                    prevtxt = prevtxt.rstrip()
                if ind(leading_text) == ind(prevtxt):
                    self.unindent(force=True)
            self._handle_keypress_event(event)
        elif (
            key == Qt.Key_Space and
            not shift and
            not ctrl and
            not has_selection and
            self.auto_unindent_enabled
        ):
            self.completion_widget.hide()
            leading_text = self.get_text('sol', 'cursor')
            if leading_text.lstrip() in ('elif', 'except'):
                ind = lambda txt: len(txt)-len(txt.lstrip())
                prevtxt = str(self.textCursor().block().previous().text())
                if self.language == 'Python':
                    prevtxt = prevtxt.rstrip()
                if ind(leading_text) == ind(prevtxt):
                    self.unindent(force=True)
            self._handle_keypress_event(event)
        elif key == Qt.Key_Tab and not ctrl:
            # Important note: <TAB> can't be called with a QShortcut because
            # of its singular role with respect to widget focus management
            if self._inline_blocks:
                self.accept_inline_completions()
            elif not has_selection and not self.tab_mode:
                self.intelligent_tab()
            else:
                # indent the selected text
                self.indent_or_replace()
        elif key == Qt.Key_Backtab and not ctrl:
            # Backtab, i.e. Shift+<TAB>, could be treated as a QShortcut but
            # there is no point since <TAB> can't (see above)
            if not has_selection and not self.tab_mode:
                self.intelligent_backtab()
            else:
                # indent the selected text
                self.unindent()
            event.accept()
        elif not event.isAccepted():
            self._handle_keypress_event(event)

        if not event.modifiers():
            # Accept event to avoid it being handled by the parent.
            # Modifiers should be passed to the parent because they
            # could be shortcuts
            event.accept()

        self.setOverwriteMode(False)

    def do_automatic_completions(self, after_pause=False):
        """Perform on the fly completions.

        An open completion list is refreshed. A new one is started only
        when there is none. After a deletion it is started once a sync
        window passes with no edit, which is when ``after_pause`` is true.
        """
        if self._refresh_completion_session():
            return

        if not self.automatic_completions or self.extra_cursors:
            return

        cursor = self.textCursor()
        pos = cursor.position()
        cursor.select(QTextCursor.WordUnderCursor)
        text = str(cursor.selectedText())

        key = self._last_pressed_key
        if key is not None:
            if key in [Qt.Key_Return, Qt.Key_Escape,
                       Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Space]:
                self._last_pressed_key = None
                return

        # Correctly handle completions when Backspace key is pressed.
        # We should not show the widget if deleting a space before a word.
        if key == Qt.Key_Backspace:
            cursor.setPosition(max(0, pos - 1), QTextCursor.MoveAnchor)
            cursor.select(QTextCursor.WordUnderCursor)
            prev_text = str(cursor.selectedText())
            cursor.setPosition(max(0, pos - 1), QTextCursor.MoveAnchor)
            cursor.setPosition(pos, QTextCursor.KeepAnchor)
            prev_char = cursor.selectedText()
            if prev_text == '' or prev_char in (u'\u2029', ' ', '\t'):
                return

        if key in (Qt.Key_Backspace, Qt.Key_Delete) and not after_pause:
            self._wait_for_pause_to_request_completions()
            return

        # Text might be after a dot '.'
        if text == '':
            cursor.setPosition(max(0, pos - 1), QTextCursor.MoveAnchor)
            cursor.select(QTextCursor.WordUnderCursor)
            text = str(cursor.selectedText())
            if text != '.':
                text = ''

        # WordUnderCursor fails if the cursor is next to a right brace.
        # If the returned text starts with it, we move to the left.
        if text.startswith((')', ']', '}')):
            cursor.setPosition(pos - 1, QTextCursor.MoveAnchor)
            cursor.select(QTextCursor.WordUnderCursor)
            text = str(cursor.selectedText())

        if (
            len(text) >= self.automatic_completions_after_chars
            and self._last_key_pressed_text
        ):
            # Variables can include numbers and underscores
            if not (
                text.isalpha() or
                text.isalnum() or
                '_' in text
                or '.' in text
            ):
                return

            # Perform completion on the fly. The Qt thread does not wait
            # for the syntax thread to parse the text that was typed.
            if self.highlighter is None:
                self._complete_outside_comment_or_string(pos)
            else:
                self.highlighter.call_when_parsed(
                    functools.partial(
                        self._complete_outside_comment_or_string, pos
                    )
                )

    def _complete_outside_comment_or_string(self, position):
        """Request completions if the cursor is still at ``position``."""
        if self.textCursor().position() != position:
            return

        # A completion that the user asked for here is waiting for its
        # answer. An automatic one would replace it.
        session = self._completion_session
        if (
            session is not None
            and session.items is None
            and not session.automatic
            and session.position == position
        ):
            return

        if not self.in_comment_or_string():
            self.do_completion(automatic=True)
            self._last_key_pressed_text = ''
            self._last_pressed_key = None

    def fix_and_strip_indent(self, *args, in_string=None, **kwargs):
        """
        Automatically fix indent and strip previous automatic indent.

        in_string is forwarded to self.strip_trailing_spaces. args and
        kwargs are forwarded to self.fix_indent
        """
        # Fix indent
        cursor_before = self.textCursor().position()
        # A change just occurred on the last line (return was pressed)
        if cursor_before > 0:
            self.last_change_position = cursor_before - 1
        self.fix_indent(*args, **kwargs)
        cursor_after = self.textCursor().position()
        # Remove previous spaces and update last_auto_indent
        nspaces_removed = self.strip_trailing_spaces(in_string)
        self.last_auto_indent = (cursor_before - nspaces_removed,
                                 cursor_after - nspaces_removed)

    def get_pattern_at(self, coordinates):
        """
        Return key, text and cursor for pattern (if found at coordinates).
        """
        return self.get_pattern_cursor_at(self.highlighter.patterns,
                                          coordinates)

    def get_pattern_cursor_at(self, pattern, coordinates):
        """
        Find pattern located at the line where the coordinate is located.

        This returns the actual match and the cursor that selects the text.
        """
        cursor, key, text = None, None, None
        break_loop = False

        # Check if the pattern is in line
        line = self.get_line_at(coordinates)

        for match in pattern.finditer(line):
            for key, value in list(match.groupdict().items()):
                if value:
                    start, end = get_span(match)

                    # Get cursor selection if pattern found
                    cursor = self.cursorForPosition(coordinates)
                    cursor.movePosition(QTextCursor.StartOfBlock)
                    line_start_position = cursor.position()

                    cursor.setPosition(line_start_position + start,
                                       QTextCursor.MoveMode.MoveAnchor)
                    start_rect = self.cursorRect(cursor)
                    cursor.setPosition(line_start_position + end,
                                       QTextCursor.MoveMode.MoveAnchor)
                    end_rect = self.cursorRect(cursor)
                    bounding_rect = start_rect.united(end_rect)

                    # Check coordinates are located within the selection rect
                    if bounding_rect.contains(coordinates):
                        text = line[start:end]
                        cursor.setPosition(line_start_position + start,
                                           QTextCursor.MoveMode.KeepAnchor)
                        break_loop = True
                        break

            if break_loop:
                break

        return key, text, cursor

    def _preprocess_file_uri(self, uri):
        """Format uri to conform to absolute or relative file paths."""
        fname = uri.replace('file://', '')
        if fname[-1] == '/':
            fname = fname[:-1]

        # ^/ is used to denote the current project root
        if fname.startswith("^/"):
            if self.current_project_path is not None:
                fname = osp.join(self.current_project_path, fname[2:])
            else:
                fname = fname.replace("^/", "~/")

        if fname.startswith("~/"):
            fname = osp.expanduser(fname)

        dirname = osp.dirname(osp.abspath(self.filename))
        if osp.isdir(dirname):
            if not osp.isfile(fname):
                # Maybe relative
                fname = osp.join(dirname, fname)

        self.sig_file_uri_preprocessed.emit(fname)

        return fname

    def _handle_goto_definition_event(self, pos):
        """Check if goto definition can be applied and apply highlight."""
        text = self.get_word_at(pos)
        if text and not sourcecode.is_keyword(str(text)):
            if not self.__cursor_changed:
                QApplication.setOverrideCursor(QCursor(Qt.PointingHandCursor))
                self.__cursor_changed = True
            cursor = self.cursorForPosition(pos)
            cursor.select(QTextCursor.WordUnderCursor)
            self.clear_extra_selections('ctrl_click')
            self.highlight_selection(
                'ctrl_click', cursor,
                foreground_color=self.ctrl_click_color,
                underline_color=self.ctrl_click_color,
                underline_style=QTextCharFormat.SingleUnderline)
            return True
        else:
            return False

    def _handle_goto_uri_event(self, pos):
        """Check if go to uri can be applied and apply highlight."""
        key, pattern_text, cursor = self.get_pattern_at(pos)
        if key and pattern_text and cursor:
            self._last_hover_pattern_key = key
            self._last_hover_pattern_text = pattern_text

            color = self.ctrl_click_color

            if key in ['file']:
                fname = self._preprocess_file_uri(pattern_text)
                if not osp.isfile(fname):
                    color = QColor(SpyderPalette.COLOR_ERROR_2)

            self.clear_extra_selections('ctrl_click')
            self.highlight_selection(
                'ctrl_click', cursor,
                foreground_color=color,
                underline_color=color,
                underline_style=QTextCharFormat.SingleUnderline)

            if not self.__cursor_changed:
                QApplication.setOverrideCursor(
                    QCursor(Qt.PointingHandCursor))
                self.__cursor_changed = True

            self.sig_uri_found.emit(pattern_text)
            return True
        else:
            self._last_hover_pattern_key = key
            self._last_hover_pattern_text = pattern_text
            return False

    def go_to_uri_from_cursor(self, uri):
        """Go to url from cursor and defined hover patterns."""
        key = self._last_hover_pattern_key
        full_uri = uri

        if key in ['file']:
            fname = self._preprocess_file_uri(uri)

            if osp.isfile(fname) and encoding.is_text_file(fname):
                # Open in editor
                self.go_to_definition.emit(fname, 0, 0)
            else:
                # Use external program
                fname = file_uri(fname)
                start_file(fname)
        elif key in ['mail', 'url']:
            if '@' in uri and not uri.startswith('mailto:'):
                full_uri = 'mailto:' + uri
            quri = QUrl(full_uri)
            QDesktopServices.openUrl(quri)
        elif key in ['issue']:
            # Issue URI
            repo_url = uri.replace('#', '/issues/')
            if uri.startswith(('gh-', 'bb-', 'gl-')):
                number = uri[3:]
                remotes = get_git_remotes(self.filename)
                remote = remotes.get('upstream', remotes.get('origin'))
                if remote:
                    full_uri = remote_to_url(remote) + '/issues/' + number
                else:
                    full_uri = None
            elif uri.startswith('gh:') or ':' not in uri:
                # Github
                repo_and_issue = repo_url
                if uri.startswith('gh:'):
                    repo_and_issue = repo_url[3:]
                full_uri = 'https://github.com/' + repo_and_issue
            elif uri.startswith('gl:'):
                # Gitlab
                full_uri = 'https://gitlab.com/' + repo_url[3:]
            elif uri.startswith('bb:'):
                # Bitbucket
                full_uri = 'https://bitbucket.org/' + repo_url[3:]

            if full_uri:
                quri = QUrl(full_uri)
                QDesktopServices.openUrl(quri)
            else:
                QMessageBox.information(
                    self,
                    _('Information'),
                    _('This file is not part of a local repository or '
                      'upstream/origin remotes are not defined!'),
                    QMessageBox.Ok,
                )
        self.hide_tooltip()
        return full_uri

    def line_range(self, position):
        """
        Get line range from position.
        """
        if position is None:
            return None
        if position >= self.document().characterCount():
            return None
        # Check if still on the line
        cursor = self.textCursor()
        cursor.setPosition(position)
        line_range = (cursor.block().position(),
                      cursor.block().position()
                      + cursor.block().length() - 1)
        return line_range

    def strip_trailing_spaces(self, in_string=None):
        """
        Strip trailing spaces if needed.

        Remove trailing whitespace on leaving a non-string line containing it.
        Return the number of removed spaces.

        in_string tells whether the line that the cursor left ends in a
        string. It is looked up when it is None. A lookup inside an edit
        block reads the whole text.
        """
        if not running_under_pytest():
            if not self.hasFocus():
                # Avoid problem when using split editor
                return 0
        # Update current position
        current_position = self.textCursor().position()
        last_position = self.last_position
        self.last_position = current_position

        if self.skip_rstrip:
            return 0

        line_range = self.line_range(last_position)
        if line_range is None:
            # Doesn't apply
            return 0

        def pos_in_line(pos):
            """Check if pos is in last line."""
            if pos is None:
                return False
            return line_range[0] <= pos <= line_range[1]

        if pos_in_line(current_position):
            # Check if still on the line
            return 0

        cursor = self.textCursor()
        cursor.setPosition(line_range[1])

        if self.last_auto_indent is None:
            text = cursor.block().text()
            if (
                not pos_in_line(self.last_change_position)
                or text == text.rstrip()
            ):
                # Nothing to strip, also if the line ends in a string
                return 0

        # Check if end of line in string
        if in_string is None and self.strip_trailing_spaces_on_modify:
            in_string = self.in_string(cursor=cursor)

        if not self.strip_trailing_spaces_on_modify or in_string:
            if self.last_auto_indent is None:
                return 0
            elif (self.last_auto_indent !=
                  self.line_range(self.last_auto_indent[0])):
                # line not empty
                self.last_auto_indent = None
                return 0
            line_range = self.last_auto_indent
            self.last_auto_indent = None
        elif not pos_in_line(self.last_change_position):
            # Should process if pressed return or made a change on the line:
            return 0

        cursor.setPosition(line_range[0])
        cursor.setPosition(line_range[1],
                           QTextCursor.KeepAnchor)
        # remove spaces on the right
        text = cursor.selectedText()
        strip = text.rstrip()
        # I think all the characters we can strip are in a single QChar.
        # Therefore there shouldn't be any length problems.
        N_strip = qstring_length(text[len(strip):])

        if N_strip > 0:
            # Select text to remove
            cursor.setPosition(line_range[1] - N_strip)
            cursor.setPosition(line_range[1],
                               QTextCursor.KeepAnchor)
            cursor.removeSelectedText()
            # Correct last change position
            self.last_change_position = line_range[1]
            self.last_position = self.textCursor().position()
            return N_strip
        return 0

    def duplicate_line_up(self):
        """Duplicate current line or selection"""
        # TODO: Selection anchor is wrong (selects original and new line) if
        # selection starts or ends at the beginning of a block (for extra
        # cursors only, main cursor is fine).
        self._unfold_lines()
        self.for_each_cursor(super().duplicate_line_up)()

    def duplicate_line_down(self):
        """Duplicate current line or selection"""
        self._unfold_lines()
        self.for_each_cursor(super().duplicate_line_down)()

    def _unfold_lines(self):
        """Unfold current line if folded for each cursor."""
        for cursor in self.all_cursors:
            # Unfold any folded code block before duplicating lines up/down
            fold_start_line = cursor.blockNumber() + 1
            block = cursor.block().next()

            if fold_start_line in self.folding_panel.folding_status:
                if self.folding_panel.folding_status[fold_start_line]:
                    self.folding_panel.toggle_fold_trigger(block)

    def move_line_up(self):
        """Move up current line or selected text"""
        self.__move_line_or_selection(after_current_line=False)

    def move_line_down(self):
        """Move down current line or selected text"""
        self.__move_line_or_selection(after_current_line=True)

    def __move_line_or_selection(self, after_current_line=True):
        # TODO: Multi-cursor implementation improperly handles moving multiple
        # cursors up against the start or end of the file (lines get swapped)
        self.textCursor().beginEditBlock()
        self.multi_cursor_ignore_history = True
        self._is_moving_cursors = True
        sorted_cursors = sorted(
            self.all_cursors,
            key=lambda cursor: cursor.position(),
            reverse=after_current_line
        )
        lines_to_move = set()
        one_cursor_per_line = []
        for cursor in sorted_cursors:
            line_number = cursor.block().blockNumber()
            if line_number in lines_to_move:
                continue
            else:
                one_cursor_per_line.append(cursor)
                lines_to_move.add(line_number)

        new_cursors = []
        for cursor in one_cursor_per_line:
            self.setTextCursor(cursor)

            # Unfold any folded code block before moving lines up/down
            fold_start_line = cursor.blockNumber() + 1
            block = cursor.block().next()

            if fold_start_line in self.folding_panel.folding_status:
                if self.folding_panel.folding_status[fold_start_line]:
                    self.folding_panel.toggle_fold_trigger(block)

            if after_current_line:
                # Unfold any folded region when moving lines down
                fold_start_line = cursor.blockNumber() + 2
                block = cursor.block().next().next()

                if fold_start_line in self.folding_panel.folding_status:
                    if self.folding_panel.folding_status[fold_start_line]:
                        self.folding_panel.toggle_fold_trigger(block)
            else:
                # Unfold any folded region when moving lines up
                block = cursor.block()
                offset = 0
                if self.has_selected_text():
                    (
                        (selection_start, _),
                        (selection_end),
                    ) = self.get_selection_start_end()
                    if selection_end != selection_start:
                        offset = 1
                fold_start_line = block.blockNumber() - 1 - offset

                # Find the innermost code folding region for the current pos
                enclosing_regions = sorted(list(
                    self.folding_panel.current_tree[fold_start_line]))

                folding_status = self.folding_panel.folding_status
                if len(enclosing_regions) > 0:
                    for region in enclosing_regions:
                        fold_start_line = region.begin
                        block = self.document().findBlockByNumber(
                            fold_start_line
                        )
                        if fold_start_line in folding_status:
                            fold_status = folding_status[fold_start_line]
                            if fold_status:
                                self.folding_panel.toggle_fold_trigger(block)

            self.move_line_or_selection(
                after_current_line=after_current_line
            )
            new_cursors.append(self.textCursor())

        self.extra_cursors = new_cursors[:-1]
        self.setTextCursor(new_cursors[-1])
        self.merge_extra_cursors(True)
        self.textCursor().endEditBlock()
        self.multi_cursor_ignore_history = False
        self._is_moving_cursors = False
        self.cursorPositionChanged.emit()

    def mouseMoveEvent(self, event):
        """Underline words when pressing <CONTROL>"""
        # Restart timer every time the mouse is moved
        # This is needed to correctly handle hover hints with a delay
        self._timer_mouse_moving.start()

        pos = event.pos()
        self._last_point = pos
        modifiers = event.modifiers()

        if modifiers == self.mouse_shortcuts['jump_to_position']:
            self.sig_scrollflag_shortcut_move.emit(event)
            event.accept()
            return

        if modifiers == self.mouse_shortcuts['goto_definition']:
            if self._handle_goto_uri_event(pos):
                event.accept()
                return

        if (
            self.go_to_definition_enabled and
            modifiers == self.mouse_shortcuts['goto_definition']
        ):
            if self._handle_goto_definition_event(pos):
                event.accept()
                return

        if self.__cursor_changed:
            self._restore_editor_cursor_and_selections()
        else:
            if (
                not self._should_display_hover(pos)
                and not self.is_completion_widget_visible()
            ):
                self.hide_tooltip()

        TextEditBaseWidget.mouseMoveEvent(self, event)

    def setPlainText(self, txt):
        """
        Extends setPlainText to emit the new_text_set signal.

        :param txt: The new text to set.
        :param mime_type: Associated mimetype. Setting the mime will update the
                          pygments lexer.
        :param encoding: text encoding
        """
        with self.suspend_undo_recording():
            super().setPlainText(txt)
        self.clear_undo_stack()
        self.new_text_set.emit()

    def focusOutEvent(self, event):
        """Extend Qt method"""
        self.sig_focus_changed.emit()
        self._restore_editor_cursor_and_selections()
        super().focusOutEvent(event)

    def leaveEvent(self, event):
        """Extend Qt method"""
        self.sig_leave_out.emit()
        self._restore_editor_cursor_and_selections()
        TextEditBaseWidget.leaveEvent(self, event)

    def mousePressEvent(self, event: QKeyEvent):
        """Override Qt method."""
        self.hide_tooltip()

        modifiers = event.modifiers()
        left_button = event.button() == Qt.LeftButton
        self._mouse_left_button_pressed = left_button

        # Handle adding cursors
        if (
            self.multi_cursor_enabled and left_button and
            modifiers == self.mouse_shortcuts['add_remove_cursor']
        ):
            self.add_remove_cursor(event)

        elif (
            self.multi_cursor_enabled and left_button and
            modifiers == self.mouse_shortcuts['column_cursor']
        ):
            self.add_column_cursor(event)

        # Handle jump (scrollflag click)
        elif (
            left_button
            and modifiers == self.mouse_shortcuts['jump_to_position']
        ):
            self.sig_scrollflag_shortcut_click.emit(event)

        # Handle goto definition
        elif (
            left_button
            and modifiers == self.mouse_shortcuts['goto_definition']
        ):
            self.clear_extra_cursors()
            TextEditBaseWidget.mousePressEvent(self, event)

            uri = self._last_hover_pattern_text
            if uri:
                self.go_to_uri_from_cursor(uri)
            else:
                cursor_for_pos = self.cursorForPosition(event.pos())
                self.go_to_definition_from_cursor(cursor_for_pos)

        else:
            if left_button:
                self.clear_extra_cursors()
            TextEditBaseWidget.mousePressEvent(self, event)

    def mouseReleaseEvent(self, event):
        """Override Qt method."""
        if event.button() == Qt.LeftButton:
            self._mouse_left_button_pressed = False

        TextEditBaseWidget.mouseReleaseEvent(self, event)

    def contextMenuEvent(self, event):
        """Reimplement Qt method"""
        for action_name in [
            CodeEditorActions.ClearAllOutput,
            CodeEditorActions.ConvertToPython,
        ]:
            action = self.get_action(action_name)
            action.setVisible(self.is_json())

        self.get_action(CodeEditorActions.GoToDefinition).setVisible(
            self.go_to_definition_enabled
        )
        self.get_action(CodeEditorActions.InspectCurrentObject).setVisible(
            self.enable_hover
        )

        # Check if a docstring is writable
        writer = self.writer_docstring
        writer.line_number_cursor = self.get_line_number_at(event.pos())
        result = writer.get_function_definition_from_first_line()

        docstring_action = self.get_action(CodeEditorActions.Docstring)
        docstring_action.setData(DocstringContext(at_cursor_position=True))

        if result:
            docstring_action.setEnabled(True)
        else:
            docstring_action.setEnabled(False)

        if self.isReadOnly():
            menu = self.get_menu(CodeEditorMenus.ReadOnlyMenu)
        else:
            menu = self.get_menu(CodeEditorMenus.ContextMenu)

        menu.popup(event.globalPos())
        event.accept()

    def _restore_editor_cursor_and_selections(self):
        """Restore the cursor and extra selections of this code editor."""
        if self.__cursor_changed:
            self.__cursor_changed = False
            QApplication.restoreOverrideCursor()
            self.clear_extra_selections('ctrl_click')
            self._last_hover_pattern_key = None
            self._last_hover_pattern_text = None

    # ---- Drag and drop
    # -------------------------------------------------------------------------
    def dragEnterEvent(self, event):
        """
        Reimplemented Qt method.

        Inform Qt about the types of data that the widget accepts.
        """
        logger.debug("dragEnterEvent was received")
        all_urls = mimedata2url(event.mimeData())
        if all_urls:
            # Let the parent widget handle this
            logger.debug("Let the parent widget handle this dragEnterEvent")
            event.ignore()
        else:
            logger.debug("Call TextEditBaseWidget dragEnterEvent method")
            self._drag_cursor = self.cursorForPosition(event.pos())
            TextEditBaseWidget.dragEnterEvent(self, event)

    def dragMoveEvent(self, event):
        """
        Reimplemented Qt method.

        Keep track of drag cursor while dragging
        """
        self._drag_cursor = self.cursorForPosition(event.pos())
        TextEditBaseWidget.dragMoveEvent(self, event)

    def dropEvent(self, event):
        """
        Reimplemented Qt method.

        Unpack dropped data and handle it.
        """
        logger.debug("dropEvent was received")
        self._drag_cursor = None
        if mimedata2url(event.mimeData()):
            logger.debug("Let the parent widget handle this")
            event.ignore()
        else:
            logger.debug("Call TextEditBaseWidget dropEvent method")
            TextEditBaseWidget.dropEvent(self, event)

    def dragLeaveEvent(self, event):
        """
        Reimplemented Qt method.

        Stop tracking of drag cursor when drag leaves
        """
        self._drag_cursor = None
        TextEditBaseWidget.dragLeaveEvent(self, event)
        # lost focus: need to manually paint to un-draw drag cursor
        self.viewport().update()

    # ---- Paint event
    # -------------------------------------------------------------------------
    def paintEvent(self, event):
        """Overrides paint event to update the list of visible blocks"""
        self.update_visible_blocks(event)
        TextEditBaseWidget.paintEvent(self, event)
        self.painted.emit(event)

    def update_visible_blocks(self, event):
        """Update the list of visible blocks/lines position"""
        self.__visible_blocks[:] = []
        block = self.firstVisibleBlock()
        blockNumber = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(
            self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        ebottom_bottom = self.height()

        while block.isValid():
            visible = bottom <= ebottom_bottom
            if not visible:
                break
            if block.isVisible():
                self.__visible_blocks.append((top, blockNumber+1, block))
            block = block.next()
            if block.isValid() and not block.isVisible():
                # Folded blocks have no lines, so the line where they start
                # belongs to the next visible block.
                block = self.document().findBlockByLineNumber(
                    block.firstLineNumber()
                )
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            blockNumber = block.blockNumber()

    def _draw_editor_cell_divider(self):
        """Draw a line on top of a define cell"""
        if self.supported_cell_language:
            cell_line_color = self.comment_color
            painter = QPainter(self.viewport())
            pen = painter.pen()
            pen.setStyle(Qt.SolidLine)
            pen.setBrush(cell_line_color)
            painter.setPen(pen)

            for top, line_number, block in self.visible_blocks:
                if is_cell_header(block):
                    painter.drawLine(0, top, self.width(), top)

    @property
    def visible_blocks(self):
        """
        Returns the list of visible blocks.

        Each element in the list is a tuple made up of the line top position,
        the line number (already 1 based), and the QTextBlock itself.

        :return: A list of tuple(top position, line number, block)
        :rtype: List of tuple(int, int, QtGui.QTextBlock)
        """
        return self.__visible_blocks

    def is_editor(self):
        return True

    def popup_docstring(self, prev_text, prev_pos):
        """Show the menu for generating docstring."""
        line_text = self.textCursor().block().text()
        if line_text != prev_text:
            return

        if prev_pos != self.textCursor().position():
            return

        writer = self.writer_docstring
        if writer.get_function_definition_from_below_last_line():
            point = self.cursorRect().bottomRight()
            point = self.calculate_real_position(point)
            point = self.mapToGlobal(point)

            docstring_action = self.get_action(CodeEditorActions.Docstring)
            docstring_action.setData(
                DocstringContext(at_cursor_position=False)
            )
            if self.menu_docstring is None:
                self.menu_docstring = QMenuOnlyForEnter(self)
                self.menu_docstring.addAction(docstring_action)

            self.menu_docstring.setActiveAction(docstring_action)
            self.menu_docstring.popup(point)

    def delayed_popup_docstring(self):
        """Show context menu for docstring.

        This method is called after typing '''. After typing ''', this function
        waits 300ms. If there was no input for 300ms, show the context menu.
        """
        # Note: we deliberately use a persistent timer connected to a bound
        # method instead of a per-call QTimer connected to a closure. PyQt
        # does not protect a closure connected to a signal from being
        # garbage-collected (the closure <-> editor reference cycle can be
        # collected while the C++ connection still points to it), which
        # leads to a hard crash when the timer fires. Bound methods are
        # tracked with weak references and disconnected automatically.
        self._popup_docstring_text = self.textCursor().block().text()
        self._popup_docstring_position = self.textCursor().position()
        self._timer_popup_docstring.start()

    def _popup_docstring_saved(self):
        """Show the docstring popup at the saved trigger position."""
        self.popup_docstring(
            self._popup_docstring_text, self._popup_docstring_position
        )

    def set_current_project_path(self, root_path=None):
        """
        Set the current active project root path.

        Parameters
        ----------
        root_path: str or None, optional
            Path to current project root path. Default is None.
        """
        self.current_project_path = root_path

    def is_letter_or_number(self, char):
        """
        Returns whether the specified unicode character is a letter or a
        number.
        """
        cat = category(char)
        return cat.startswith('L') or cat.startswith('N')


# =============================================================================
# Editor + Class browser test
# =============================================================================
class TestWidget(QSplitter):
    def __init__(self, parent):
        QSplitter.__init__(self, parent)
        self.editor = CodeEditor(self)
        self.editor.setup_editor(linenumbers=True, markers=True,
                                 tab_mode=False, font=QFont("Courier New", 10),
                                 show_blanks=True, color_scheme='Zenburn')
        self.addWidget(self.editor)
        self.setWindowIcon(ima.icon('spyder'))

    def load(self, filename):
        self.editor.set_text_from_file(filename)
        self.setWindowTitle("%s - %s (%s)" % (_("Editor"),
                                              osp.basename(filename),
                                              osp.dirname(filename)))
        self.editor.hide_tooltip()


def test(fname):
    from spyder.utils.qthelpers import qapplication
    app = qapplication(test_time=5)
    win = TestWidget(None)
    win.show()
    win.load(fname)
    win.resize(900, 700)
    sys.exit(app.exec_())


if __name__ == '__main__':
    if len(sys.argv) > 1:
        fname = sys.argv[1]
    else:
        fname = __file__
    test(fname)
