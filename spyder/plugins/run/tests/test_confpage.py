# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) Spyder Project Contributors
#
# Licensed under the terms of the MIT License
# (see LICENSE.txt for details)
# -----------------------------------------------------------------------------

"""Tests for the Run config page."""

# Standard library imports
from types import SimpleNamespace
from unittest.mock import Mock

# Local imports
from spyder.api.plugin_registration.registry import PLUGIN_REGISTRY
from spyder.plugins.run.confpage import RunConfigPage


def test_executor_name_comes_from_registry(monkeypatch):
    """
    Check that the page gets the executor name from the plugin registry.
    """
    executor = Mock()
    executor.get_name.return_value = "Localized executor"
    get_plugin = Mock(return_value=executor)
    monkeypatch.setattr(PLUGIN_REGISTRY, "get_plugin", get_plugin)

    available_inputs = [("py", "file"), ("py", "cell")]
    page = SimpleNamespace(
        executor_combo=Mock(currentIndex=Mock(return_value=0)),
        executor_model=Mock(
            selected_executor=Mock(
                return_value=("executor", available_inputs)
            )
        ),
        plugin_container=SimpleNamespace(
            executor_model=SimpleNamespace(
                executor_configurations={
                    ("py", "file"): {"executor": "file_conf"},
                    ("py", "cell"): {"executor": "cell_conf"},
                }
            )
        ),
    )

    extensions, contexts, executor_name, executor_params = (
        RunConfigPage.get_executor_configurations(page)
    )

    get_plugin.assert_called_once_with("executor")
    assert executor_name == "Localized executor"
    assert extensions == ["py"]
    assert contexts == {"py": ["file", "cell"]}
    assert executor_params == {
        ("py", "file"): "file_conf",
        ("py", "cell"): "cell_conf",
    }
