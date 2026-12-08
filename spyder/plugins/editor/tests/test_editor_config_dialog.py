# -*- coding: utf-8 -*-
# ----------------------------------------------------------------------------
# Copyright © Spyder Project Contributors
#
# Licensed under the terms of the MIT License
# ----------------------------------------------------------------------------
"""Tests for plugin config dialog."""

from unittest.mock import Mock

# Test library imports
import pytest
from qtpy.QtWidgets import QMainWindow

# Local imports
from spyder.config.manager import CONF
from spyder.plugins.editor.plugin import Editor
from spyder.plugins.preferences.tests.conftest import config_dialog


class MainWindowMock(QMainWindow):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.register_shortcut = Mock()
        self.file_menu_actions = []
        self.file_toolbar_actions = []
        self.statusbar = Mock()
        self.new_instance = Mock()
        self.plugin_focus_changed = Mock()
        self.fallback_completions = Mock()
        self.ipyconsole = Mock()
        self.mainmenu = Mock()
        self.sig_setup_finished = Mock()
        self.switcher = Mock()


@pytest.mark.parametrize(
    'config_dialog',
    # [[MainWindowMock, [ConfigPlugins], [Plugins]]]
    [[MainWindowMock, [], [Editor]]],
    indirect=True)
def test_config_dialog(config_dialog):
    configpage = config_dialog.get_page()
    assert configpage
    configpage.save_to_conf()


@pytest.mark.parametrize(
    'config_dialog',
    [[MainWindowMock, [], [Editor]]],
    indirect=True)
def test_formatting_options(config_dialog):
    configpage = config_dialog.get_page()
    titles = [
        configpage.tabs.tabText(i) for i in range(configpage.tabs.count())
    ]
    assert "Code formatting" in titles

    # No formatter can be chosen without the language services
    options = configpage.formatting_options
    assert options.formatters == []
    assert options.formatter.isHidden()

    line_length = CONF.get('editor', 'line_length')
    policies = CONF.get('language_services', 'request_policies')
    try:
        options.line_length.spinbox.setValue(101)
        configpage.apply_changes()
        assert CONF.get('editor', 'line_length') == 101
        assert CONF.get('language_services', 'request_policies') == policies
    finally:
        CONF.set('editor', 'line_length', line_length)
