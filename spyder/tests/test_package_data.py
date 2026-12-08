# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the data files that setup.py puts in the package."""

# Standard library imports
import ast
import os
import os.path as osp

# Local imports
from spyder.api.highlighting.grammars import QUERIES_PATH

ROOT_PATH = osp.dirname(osp.dirname(osp.dirname(osp.abspath(__file__))))
SETUP_FPATH = osp.join(ROOT_PATH, "setup.py")


def get_setup_extlist():
    """Value of ``EXTLIST`` in setup.py."""
    with open(SETUP_FPATH, encoding="utf-8") as file:
        tree = ast.parse(file.read())

    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "EXTLIST"
        ):
            return ast.literal_eval(node.value)

    raise AssertionError("setup.py has no EXTLIST")


def test_highlight_queries_are_package_data():
    """The query files of the highlighter are installed with Spyder."""
    extlist = get_setup_extlist()
    queries = os.listdir(QUERIES_PATH)

    assert queries
    assert [
        name for name in queries if osp.splitext(name)[1] not in extlist
    ] == []
