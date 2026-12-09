# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Mixin to expose the text cursor position to Windows assistive technologies.

Windows Magnifier (and other tools that follow the "text cursor") track the
Win32 system caret, created with ``CreateCaret`` and moved with
``SetCaretPos``. Qt draws its own cursor and only creates an invisible system
caret when its input panel is shown, which doesn't happen reliably in
``CodeEditor``. Besides, with Qt 5 that caret is placed without the viewport
offset, i.e. too far to the left by the width of the line number area.

This mixin creates an invisible system caret when the editor gets focus,
keeps it on the text cursor and destroys it when focus is lost.

See spyder-ide/spyder#21620.
"""

# Standard library imports
from __future__ import annotations
import ctypes
import os

# Third party imports
from qtpy.QtCore import QTimer
from qtpy.QtGui import QGuiApplication


# The system caret only exists on Windows
SYSTEM_CARET_SUPPORTED = os.name == 'nt'

if SYSTEM_CARET_SUPPORTED:
    from ctypes import wintypes

    _user32 = ctypes.WinDLL('user32', use_last_error=True)
    _gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)

    # Explicit signatures are required to pass 64-bit handles correctly
    _user32.CreateCaret.argtypes = [
        wintypes.HWND, wintypes.HBITMAP, ctypes.c_int, ctypes.c_int
    ]
    _user32.CreateCaret.restype = wintypes.BOOL
    _user32.ShowCaret.argtypes = [wintypes.HWND]
    _user32.ShowCaret.restype = wintypes.BOOL
    _user32.SetCaretPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCaretPos.restype = wintypes.BOOL
    _user32.DestroyCaret.argtypes = []
    _user32.DestroyCaret.restype = wintypes.BOOL
    _gdi32.CreateBitmap.argtypes = [
        ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p
    ]
    _gdi32.CreateBitmap.restype = wintypes.HBITMAP
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteObject.restype = wintypes.BOOL


class SystemCaretMixin:
    """
    Mixin to keep an invisible Win32 system caret on the text cursor.

    It does nothing on other operating systems.
    """

    def init_system_caret(self):
        """Initialize attributes and connect signals for the system caret."""
        self._system_caret_bitmap = None
        self._system_caret_height = 0
        self._system_caret_created = False

        if not SYSTEM_CARET_SUPPORTED:
            return

        # Coalesce several requests in a single update, done after Qt has
        # finished processing the current event (e.g. scrolling).
        self._system_caret_timer = QTimer(self)
        self._system_caret_timer.setSingleShot(True)
        self._system_caret_timer.setInterval(0)
        self._system_caret_timer.timeout.connect(
            self._update_system_caret
        )

        self.focus_changed.connect(self._on_system_caret_focus_changed)
        self.cursorPositionChanged.connect(self._schedule_system_caret_update)
        self.verticalScrollBar().valueChanged.connect(
            self._schedule_system_caret_update
        )
        self.horizontalScrollBar().valueChanged.connect(
            self._schedule_system_caret_update
        )

        # Qt moves the system caret by itself when the cursor rectangle
        # changes. With Qt 5 it uses a wrong position, so we always update it
        # again after Qt does it.
        QGuiApplication.inputMethod().cursorRectangleChanged.connect(
            self._schedule_system_caret_update
        )

    # ---- Private API
    def _system_caret_geometry(self):
        """
        Return the caret position and height in physical pixels.

        The position is relative to the client area of the top-level window,
        which is what ``SetCaretPos`` expects.

        Returns
        -------
        tuple of int
            ``(x, y, height)``.
        """
        window = self.window()
        ratio = self.devicePixelRatioF()
        rect = self.cursorRect()  # In viewport coordinates
        top_left = self.viewport().mapTo(window, rect.topLeft())
        return (
            round(top_left.x() * ratio),
            round(top_left.y() * ratio),
            max(2, round(rect.height() * ratio))
        )

    def _on_system_caret_focus_changed(self):
        """Create or destroy the system caret when focus changes."""
        if self.hasFocus():
            # Force the creation of a new caret
            self._system_caret_height = 0
            self._schedule_system_caret_update()
        else:
            self._system_caret_timer.stop()
            self._destroy_system_caret()

    def _schedule_system_caret_update(self, *args):
        """Update the system caret once the current event is processed."""
        if self.hasFocus():
            self._system_caret_timer.start()

    def _update_system_caret(self):
        """Create the system caret if needed and move it to the cursor."""
        if not self.hasFocus():
            return

        x, y, height = self._system_caret_geometry()

        if height != self._system_caret_height:
            hwnd = int(self.window().winId())

            # A monochrome bitmap with all its bits set to zero gives an
            # invisible caret (it's drawn with XOR), like Qt does.
            bitmap = _gdi32.CreateBitmap(2, height, 1, 1, None)
            if not _user32.CreateCaret(hwnd, bitmap, 0, 0):
                _gdi32.DeleteObject(bitmap)
                return

            _user32.ShowCaret(hwnd)
            self._delete_system_caret_bitmap()
            self._system_caret_bitmap = bitmap
            self._system_caret_height = height
            self._system_caret_created = True

        _user32.SetCaretPos(x, y)

    def _destroy_system_caret(self):
        """Destroy the system caret if this editor created it."""
        if not self._system_caret_created:
            return

        _user32.DestroyCaret()
        self._delete_system_caret_bitmap()
        self._system_caret_height = 0
        self._system_caret_created = False

    def _delete_system_caret_bitmap(self):
        """Free the bitmap used by the previous system caret."""
        if self._system_caret_bitmap:
            _gdi32.DeleteObject(self._system_caret_bitmap)
            self._system_caret_bitmap = None
