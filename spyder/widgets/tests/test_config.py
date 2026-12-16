# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) Spyder Project Contributors
#
# Licensed under the terms of the MIT License
# (see LICENSE.txt for details)
# -----------------------------------------------------------------------------

"""Tests for the base config page widgets."""

# Standard library imports
from unittest.mock import Mock

# Local imports
from spyder.api.plugin_registration.registry import PLUGIN_REGISTRY
from spyder.api.plugins import Plugins
from spyder.widgets.config import SpyderConfigPage


def test_restart_uses_application_plugin(qtbot, monkeypatch):
    """Check that a config page restarts through the Application plugin."""
    application = Mock()
    get_plugin = Mock(return_value=application)
    monkeypatch.setattr(PLUGIN_REGISTRY, "get_plugin", get_plugin)

    page = SpyderConfigPage(None)
    qtbot.addWidget(page)
    page.restart()

    get_plugin.assert_called_once_with(Plugins.Application)
    application.restart.assert_called_once_with(close_immediately=True)
