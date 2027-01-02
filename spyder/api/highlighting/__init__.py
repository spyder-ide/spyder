# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Syntax highlighting based on tree-sitter.

:mod:`.tokens` names the token kinds that the color scheme can style.
:mod:`.grammars` loads tree-sitter grammars and their highlight queries.
:mod:`.document` parses a text incrementally and computes its tokens.
:mod:`.semantic` decodes the semantic tokens of language servers.
:mod:`.session` parses the text of a widget on a worker thread.
:mod:`.highlighter` writes the colors of the tokens in a ``QTextDocument``.
:mod:`.html` renders code as HTML with the colors of a scheme.
:mod:`.patterns` finds the links of a text.
"""
