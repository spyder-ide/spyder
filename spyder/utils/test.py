# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests utilities."""

# Standard library imports
import asyncio
import time

# Third party imports
from qtpy.QtCore import Qt
from qtpy.QtWidgets import QMessageBox, QApplication

def close_message_box(qtbot):
    """
    Closes QMessageBox's that can appear when testing.

    You can use this with QTimer to close a QMessageBox.
    Before calling anything that may show a QMessageBox call:
    QTimer.singleShot(1000, lambda: close_message_box(qtbot))
    """
    top_level_widgets = QApplication.topLevelWidgets()
    for w in top_level_widgets:
        if isinstance(w, QMessageBox):
            qtbot.keyClick(w, Qt.Key_Enter)


def process_events_until(condition, timeout):
    """
    Process events until `condition()` is true.

    Raises TimeoutError when it is still false after `timeout` ms.

    This replaces `qtbot.waitUntil` when the code under test processes events
    in a nested loop. The Cocoa event dispatcher drops a `QEventLoop.quit`
    called from a timer in a nested loop, so the loop of `qtbot.waitUntil`
    never returns.
    """
    deadline = time.monotonic() + timeout / 1000
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(f"{condition} still false after {timeout} ms")

        QApplication.processEvents()
        time.sleep(0.01)


def process_events_for(duration):
    """
    Process events for `duration` ms.

    Use this instead of `qtbot.wait` in the cases described in
    `process_events_until`.
    """
    deadline = time.monotonic() + duration / 1000
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


async def wait_until(predicate, timeout=60):
    """
    Wait until `predicate()` is true, checking every 50 ms.

    Raises TimeoutError when it is still false after `timeout` seconds.
    """
    for _ in range(int(timeout * 20)):
        if predicate():
            return
        await asyncio.sleep(0.05)

    raise TimeoutError("Condition not met")
