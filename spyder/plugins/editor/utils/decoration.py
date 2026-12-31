# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) 2013-2016 Colin Duquesnoy and others (see pyqode/AUTHORS.rst)
# Copyright (c) 2016- Spyder Project Contributors (see AUTHORS.txt)
#
# Distributed under the terms of the MIT License
# (see NOTICE.txt in the Spyder root directory for details)
# -----------------------------------------------------------------------------

"""
Contains the text decorations manager.

Adapted from pyqode/core/managers/decorations.py of the
`PyQode project <https://github.com/pyQode/pyQode>`_.
Original file:
<https://github.com/pyQode/pyqode.core/blob/master/pyqode/core/managers/decorations.py>
"""

# Standard library imports
from bisect import bisect_left, bisect_right
from operator import itemgetter

# Third party imports
from qtpy.QtCore import QObject, QTimer, Slot
from qtpy.QtGui import QTextCharFormat

# Local imports
from spyder.plugins.editor.api.decoration import DRAW_ORDERS, TextDecoration
from spyder.plugins.editor.api.manager import Manager


# Timeout to avoid almost simultaneous calls to update decorations, which
# introduces a lot of sluggishness in the editor.
UPDATE_TIMEOUT = 15  # milliseconds


def order_function(sel):
    end = sel.cursor.selectionEnd()
    start = sel.cursor.selectionStart()
    return sel.draw_order, -(end - start)


class SpanDecorations:
    """
    Decorations of the spans that a search finds in the text of an editor.

    Only the spans in a range of lines get a decoration, because Qt updates
    all the cursors of a document on every edit.
    """

    def __init__(self, editor, key, find_spans, color):
        """
        Parameters
        ----------
        editor: TextEditBaseWidget
            Editor that shows the decorations.
        key: str
            Kind of the decorations.
        find_spans: callable
            Function without arguments that returns the sorted start and end
            positions of the spans. It is called again after an edit.
        color: QColor
            Background color of the decorations.
        """
        self._editor = editor
        self._key = key
        self._find_spans = find_spans
        self._color = color
        self._spans = []
        self._revision = None
        self._lines = None
        self._decorations = []

    def get_decorations(self, first, last):
        """Get the decorations of the spans between two block numbers."""
        document = self._editor.document()
        revision = document.revision()
        if (revision, (first, last)) == (self._revision, self._lines):
            return self._decorations

        if revision != self._revision:
            self._spans = self._find_spans()

        self._revision = revision
        self._lines = (first, last)

        start = document.findBlockByNumber(first).position()
        last_block = document.findBlockByNumber(last)
        if last_block.isValid():
            end = last_block.position() + last_block.length()
        else:
            end = document.characterCount()

        self._decorations = []
        for start_pos, end_pos in self._spans[
            bisect_left(self._spans, start, key=itemgetter(1)):
            bisect_right(self._spans, end, key=itemgetter(0))
        ]:
            decoration = TextDecoration(
                document,
                start_pos,
                end_pos,
                draw_order=DRAW_ORDERS['on_top'],
                kind=self._key,
            )
            decoration.set_background(self._color)
            self._decorations.append(decoration)

        return self._decorations


class TextDecorationsManager(Manager, QObject):
    """
    Manages the collection of TextDecoration that have been set on the editor
    widget.
    """
    def __init__(self, editor):
        super().__init__(editor)
        self._decorations = {"misc": []}

        # Sources of the decorations that are created only near the view.
        self._span_decorations = {}

        # Timer to not constantly update decorations.
        self.update_timer = QTimer(self)
        self.update_timer.setSingleShot(True)
        self.update_timer.setInterval(UPDATE_TIMEOUT)
        self.update_timer.timeout.connect(
            self._update)

    def add(self, decorations, key="misc"):
        """
        Add text decorations on a CodeEditor instance.

        Don't add duplicated decorations, and order decorations according
        draw_order and the size of the selection.

        Args:
            decorations (sourcecode.api.TextDecoration) (could be a list)
        Returns:
            int: Amount of decorations added.
        """
        if key != "misc" and self._decorations.get(key) is None:
            self._decorations[key] = []

        current_decorations = self._decorations[key]
        added = 0

        if isinstance(decorations, list):
            not_repeated = set(decorations) - set(current_decorations)
            current_decorations.extend(list(not_repeated))
            self._decorations[key] = current_decorations
            added = len(not_repeated)
        elif decorations not in current_decorations:
            self._decorations[key].append(decorations)
            added = 1

        if added > 0:
            self.update()
        return added

    def add_key(self, key, decorations):
        """Add decorations to key."""
        self._span_decorations.pop(key, None)
        self._decorations[key] = decorations
        self.update()

    def add_spans(self, key, find_spans, color):
        """
        Add decorations to key for the spans near the view.

        See SpanDecorations for the parameters.
        """
        spans = SpanDecorations(self.editor, key, find_spans, color)
        self.add_key(
            key, spans.get_decorations(*self.editor.get_buffer_block_numbers())
        )
        self._span_decorations[key] = spans

    def remove(self, decoration, key="misc"):
        """
        Removes a text decoration from the editor.

        :param decoration: Text decoration to remove
        :type decoration: spyder.api.TextDecoration
        update: Bool: should the decorations be updated immediately?
            Set to False to avoid updating several times while removing
            several decorations
        """
        try:
            self._decorations[key].remove(decoration)
            self.update()
            return True
        except (ValueError, KeyError):
            return False

    def remove_key(self, key):
        """Remove key"""
        self._span_decorations.pop(key, None)
        try:
            del self._decorations[key]
            self.update()
        except KeyError:
            pass

    def get(self, key, default=None):
        """Get a key from decorations."""
        return self._decorations.get(key, default)

    def clear(self):
        """Removes all text decoration from the editor."""
        self._span_decorations = {}
        self._decorations = {"misc": []}
        self.update()

    def update(self):
        """
        Update decorations.

        This starts a timer to update decorations only after
        UPDATE_TIMEOUT has passed. That avoids multiple calls to
        _update in a very short amount of time.
        """
        self.update_timer.start()

    @Slot()
    def _update(self):
        """Update editor extra selections with added decorations.

        NOTE: Update TextDecorations to use editor font, using a different
        font family and point size could cause unwanted behaviors.
        """
        editor = self.editor
        if editor is None:
            return

        try:
            font = editor.font()

            # Get the current visible block numbers
            first, last = editor.get_buffer_block_numbers()

            for key, spans in self._span_decorations.items():
                self._decorations[key] = spans.get_decorations(first, last)

            # Update visible decorations
            visible_decorations = []
            for decoration in self._sorted_decorations():
                need_update_sel = False
                cursor = decoration.cursor
                sel_start = cursor.selectionStart()
                # This is required to update extra selections from the point
                # an initial selection was made.
                # Fixes spyder-ide/spyder#14282
                if sel_start is not None:
                    doc = cursor.document()
                    block_nb_start = doc.findBlock(sel_start).blockNumber()
                    need_update_sel = first <= block_nb_start <= last

                block_nb = decoration.cursor.block().blockNumber()
                if (first <= block_nb <= last or need_update_sel or
                        decoration.kind == 'current_cell'):
                    visible_decorations.append(decoration)
                    try:
                        decoration.format.setFont(
                            font, QTextCharFormat.FontPropertiesSpecifiedOnly)
                    except (TypeError, AttributeError):  # Qt < 5.3
                        decoration.format.setFontFamily(font.family())
                        decoration.format.setFontPointSize(font.pointSize())

            editor.setExtraSelections(visible_decorations)
        except RuntimeError:
            # This is needed to fix spyder-ide/spyder#9173.
            return

    def __iter__(self):
        return iter(self._decorations)

    def __len__(self):
        return len(self._decorations)

    def _sorted_decorations(self):
        """Get all sorted decorations."""
        return sorted(
            [v for key in self._decorations
             for v in self._decorations[key]],
            key=order_function
        )
