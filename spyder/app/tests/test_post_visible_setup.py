# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the setup run after the main window is shown."""

import gc
from unittest.mock import MagicMock

import pytest

from spyder.app import mainwindow
from spyder.app.mainwindow import MainWindow


@pytest.fixture
def unfrozen_heap():
    gc.unfreeze()
    yield
    gc.unfreeze()


def test_post_visible_setup_freezes_startup_objects(
    qapp, monkeypatch, unfrozen_heap
):
    """Full collections while editing skip the objects made at startup."""
    monkeypatch.setattr(mainwindow, "start_bundle_check", lambda: None)
    monkeypatch.setattr(mainwindow, "PLUGIN_REGISTRY", [])
    window = MagicMock()
    window.splash = None

    MainWindow.post_visible_setup(window)

    assert gc.get_freeze_count() > 0
