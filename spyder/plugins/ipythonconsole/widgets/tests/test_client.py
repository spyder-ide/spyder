# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the client widget of the IPython console."""

# Standard library imports
import gc
from unittest.mock import MagicMock

# Local imports
from spyder.plugins.ipythonconsole.widgets.client import ClientWidget


def test_close_client_unfreezes_startup_objects(request):
    """A closed console can be collected although it was made at startup."""
    client = MagicMock()
    client.shellwidget.is_debugging.return_value = False
    request.addfinalizer(gc.unfreeze)
    gc.freeze()

    ClientWidget.close_client(client, is_last_client=True)

    assert gc.get_freeze_count() == 0
