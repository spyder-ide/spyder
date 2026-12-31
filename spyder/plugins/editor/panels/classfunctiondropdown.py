# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)
"""
A Class and Function Dropdown Panel for Spyder.
"""

# Third party imports
from intervaltree import IntervalTree
from lsprotocol import types as lsp
from qtpy.QtCore import QSize, Qt, Slot
from qtpy.QtWidgets import QHBoxLayout

# Local imports
from spyder.api.translations import _
from spyder.api.widgets.comboboxes import SpyderComboBoxWithIcons
from spyder.plugins.editor.api.panel import Panel
from spyder.utils.icon_manager import ima
from spyder.utils.stylesheet import AppStyle


def _symbol_range(symbol):
    """Return the lsp.Range of a DocumentSymbol or SymbolInformation."""
    if isinstance(symbol, lsp.SymbolInformation):
        return symbol.location.range
    return symbol.range


class ClassFunctionDropdown(Panel):
    """
    Class and Function/Method Dropdowns Widget.

    Parameters
    ----------
    editor : :class:`spyder.plugins.editor.widgets.codeeditor.CodeEditor`
        The editor to act on.
    """

    def __init__(self):
        super().__init__()

        # Internal data
        self._tree = IntervalTree()
        self._data = None
        self.classes = []
        self.funcs = []

        # Widgets
        self._class_cb = None
        self._method_cb = None

    @property
    def class_cb(self):
        """Combobox with the classes of the file."""
        self._ensure_comboboxes()
        return self._class_cb

    @property
    def method_cb(self):
        """Combobox with the functions and methods of the file."""
        self._ensure_comboboxes()
        return self._method_cb

    def _ensure_comboboxes(self):
        """Create the comboboxes if they don't exist yet."""
        if self._class_cb is not None:
            return

        self._class_cb = SpyderComboBoxWithIcons(self)
        self._method_cb = SpyderComboBoxWithIcons(self)

        # Widget setup
        self._class_cb.addItem(_('<None>'), 0)
        self._method_cb.addItem(_('<None>'), 0)

        # The layout
        hbox = QHBoxLayout()
        hbox.addWidget(self._class_cb)
        hbox.addWidget(self._method_cb)
        hbox.setSpacing(2 * AppStyle.MarginSize)
        hbox.setContentsMargins(*((AppStyle.MarginSize,) * 4))
        self.setLayout(hbox)

        # Signals
        self._class_cb.activated.connect(self.combobox_activated)
        self._method_cb.activated.connect(self.combobox_activated)

    def on_install(self, editor):
        """Manages install setup of the pane."""
        super().on_install(editor)
        # Define the editor
        self._editor = editor

        # Connect signals to the editor
        self._editor.sig_cursor_position_changed.connect(
            self._handle_cursor_position_change_event
        )

    def _getVerticalSize(self):
        """Get the default height of a QComboBox."""
        return self.class_cb.height() + 2 * AppStyle.MarginSize

    @Slot(int, int)
    def _handle_cursor_position_change_event(self, linenum, column):
        self.update_selected(linenum)

    def sizeHint(self):
        """Override Qt method."""
        return QSize(0, self._getVerticalSize())

    def setVisible(self, visible):
        """Create the comboboxes before the panel is shown."""
        if visible:
            self._ensure_comboboxes()
        super().setVisible(visible)

    def showEvent(self, event):
        """
        Update contents in case there is available data and the widget hasn't
        been updated.
        """
        self._ensure_comboboxes()
        if self._data is not None and self.classes == [] and self.funcs == []:
            self.update_data(self._data, force=True)
        super().showEvent(event)

    def combobox_activated(self):
        """Move the cursor to the selected definition."""
        sender = self.sender()
        item = sender.itemData(sender.currentIndex())

        if item:
            line = _symbol_range(item).start.line + 1
            self.editor.go_to_line(line)

        if sender == self.class_cb:
            self.method_cb.setCurrentIndex(0)

    def update_selected(self, linenum):
        """Updates the dropdowns to reflect the current class and function."""
        if self._class_cb is None:
            return

        possible_parents = list(sorted(self._tree[linenum]))
        for iv in possible_parents:
            item = iv.data
            kind = item.kind

            if kind in [lsp.SymbolKind.Class]:
                # Update class combobox
                for idx in range(self.class_cb.count()):
                    if self.class_cb.itemData(idx) == item:
                        self.class_cb.setCurrentIndex(idx)
                        break
                else:
                    self.class_cb.setCurrentIndex(0)
            elif kind in [lsp.SymbolKind.Function, lsp.SymbolKind.Method]:
                # Update func combobox
                for idx in range(self.method_cb.count()):
                    if self.method_cb.itemData(idx) == item:
                        self.method_cb.setCurrentIndex(idx)
                        break
                else:
                    self.method_cb.setCurrentIndex(0)
            else:
                continue

        if len(possible_parents) == 0:
            self.class_cb.setCurrentIndex(0)
            self.method_cb.setCurrentIndex(0)

    def populate(self, combobox, data, add_parents=False):
        """
        Populate the given ``combobox`` with the class or function names.

        Parameters
        ----------
        combobox : :class:`spyder.api.widgets.comboboxes.SpyderComboBox`
            The combobox to populate
        data : list of :class:`dict`
            The data to populate with. There should be one list element per
            class or function definition in the file.
        add_parents : bool
            Add parents to name to create a fully qualified name.

        Returns
        -------
        None
        """
        combobox.clear()
        combobox.addItem(_('<None>'), 0)
        model = combobox.model()
        item = model.item(0)
        item.setFlags(Qt.NoItemFlags)

        cb_data = []
        for item in data:
            fqn = item.name

            # Create a list of fully-qualified names if requested
            if add_parents:
                r = _symbol_range(item)
                begin = r.start.line
                end = r.end.line
                possible_parents = sorted(self._tree.overlap(begin, end + 1),
                                          reverse=True)
                for iv in possible_parents:
                    if iv.data is item:
                        continue

                    # Check if it is a real parent
                    p_item = iv.data
                    p_r = _symbol_range(p_item)
                    p_begin = p_r.start.line
                    p_end = p_r.end.line
                    if p_begin <= begin and p_end >= end:
                        fqn = p_item.name + "." + fqn

            cb_data.append((fqn, item))

        for fqn, item in cb_data:
            # Set the icon (See: editortools.py)
            icon = None
            name = item.name
            if item.kind in [lsp.SymbolKind.Class]:
                icon = ima.icon('class')
            else:
                if name.startswith('__'):
                    icon = ima.icon('private2')
                elif name.startswith('_'):
                    icon = ima.icon('private1')
                else:
                    icon = ima.icon('method')

            # Add the combobox item
            if icon is not None:
                combobox.addItem(icon, fqn, item)
            else:
                combobox.addItem(fqn, item)

        line, __ = self._editor.get_cursor_line_column()
        self.update_selected(line)

    def set_data(self, data):
        """Set data in internal attribute to use it when necessary."""
        self._data = data

    def update_data(self, data, force=False):
        """Update and process symbol data."""
        if not force and data == self._data:
            return

        self._data = data
        self._tree.clear()
        self.classes = []
        self.funcs = []

        for item in data:
            r = _symbol_range(item)
            line_start = r.start.line
            line_end = r.end.line
            kind = item.kind

            block = self._editor.document().findBlockByLineNumber(line_start)
            line_text = line_text = block.text() if block else ''

            # The symbol finder returns classes in import statements as well
            # so we filter them out
            if line_start != line_end and ' import ' not in line_text:
                self._tree[line_start:line_end + 1] = item

                if kind in [lsp.SymbolKind.Class]:
                    self.classes.append(item)
                elif kind in [lsp.SymbolKind.Function, lsp.SymbolKind.Method]:
                    self.funcs.append(item)

        self.class_cb.clear()
        self.method_cb.clear()
        self.populate(self.class_cb, self.classes, add_parents=False)
        self.populate(self.method_cb, self.funcs, add_parents=True)
