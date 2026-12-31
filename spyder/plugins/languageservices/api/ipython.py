# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Conversion of IPython code for tools that only read Python."""

from __future__ import annotations

# Standard library imports
import itertools

# Third party imports
from IPython.core.inputtransformer2 import TransformerManager


def ipython_to_python(code: str) -> str:
    """Python code equivalent to the IPython ``code``.

    Magics and shell commands become calls to ``get_ipython()``. Code with
    syntax errors is returned as it is.
    """
    # The transformer drops the empty lines at the start
    empty_lines = sum(
        1 for _ in itertools.takewhile(str.isspace, code.splitlines(True))
    )
    try:
        converted = TransformerManager().transform_cell(code)
    except SyntaxError:
        return code

    return "\n" * empty_lines + converted
