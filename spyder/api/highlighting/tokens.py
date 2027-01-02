# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Token kinds shared by every source of syntax coloring.

Tree-sitter captures and LSP semantic tokens are both reduced to a
:class:`TokenKind`. Each kind is styled by the color scheme key of the same
name (see :data:`SCHEME_KEYS`).
"""

from __future__ import annotations

# Standard library imports
import enum
from collections.abc import Iterable


class TokenKind(enum.IntEnum):
    """Kind of a highlighted span. The value indexes :data:`SCHEME_KEYS`."""

    NORMAL = 0
    KEYWORD = 1
    BUILTIN = 2
    DEFINITION = 3
    COMMENT = 4
    STRING = 5
    NUMBER = 6
    INSTANCE = 7
    MAGIC = 8
    SYMBOL = 9
    FUNCTION = 10
    TYPE = 11
    PARAMETER = 12
    PROPERTY = 13
    DECORATOR = 14
    NAMESPACE = 15
    CONSTANT = 16
    OPERATOR = 17
    ESCAPE = 18


SCHEME_KEYS: tuple[str, ...] = tuple(kind.name.lower() for kind in TokenKind)
"""Color scheme key of every :class:`TokenKind`, indexed by its value."""


_CAPTURE_KINDS: dict[str, TokenKind | None] = {
    # Color scheme keys are valid capture names.
    **{key: TokenKind(index) for index, key in enumerate(SCHEME_KEYS)},
    "none": TokenKind.NORMAL,
    "embedded": TokenKind.NORMAL,
    "variable": None,
    "variable.builtin": TokenKind.BUILTIN,
    "variable.parameter": TokenKind.PARAMETER,
    "variable.member": TokenKind.PROPERTY,
    "field": TokenKind.PROPERTY,
    "attribute": TokenKind.PROPERTY,
    "character": TokenKind.STRING,
    "string.escape": TokenKind.ESCAPE,
    "string.special.key": TokenKind.PROPERTY,
    "string.special.symbol": TokenKind.CONSTANT,
    "float": TokenKind.NUMBER,
    "boolean": TokenKind.CONSTANT,
    "include": TokenKind.KEYWORD,
    "conditional": TokenKind.KEYWORD,
    "repeat": TokenKind.KEYWORD,
    "exception": TokenKind.KEYWORD,
    "storageclass": TokenKind.KEYWORD,
    "preproc": TokenKind.KEYWORD,
    "define": TokenKind.KEYWORD,
    "label": TokenKind.KEYWORD,
    "tag": TokenKind.KEYWORD,
    "tag.attribute": TokenKind.PROPERTY,
    "tag.delimiter": TokenKind.SYMBOL,
    "method": TokenKind.FUNCTION,
    "function.builtin": TokenKind.BUILTIN,
    "function.macro": TokenKind.MAGIC,
    "constructor": TokenKind.TYPE,
    "type.builtin": TokenKind.BUILTIN,
    "module": TokenKind.NAMESPACE,
    "punctuation": TokenKind.SYMBOL,
    "punctuation.special": TokenKind.ESCAPE,
    "markup.heading": TokenKind.DEFINITION,
    "markup.raw": TokenKind.STRING,
    "markup.link": TokenKind.PROPERTY,
    "markup.list": TokenKind.KEYWORD,
    "markup.quote": TokenKind.COMMENT,
    "markup.strong": TokenKind.KEYWORD,
    "markup.italic": TokenKind.INSTANCE,
    "text.title": TokenKind.DEFINITION,
    "text.literal": TokenKind.STRING,
    "text.uri": TokenKind.PROPERTY,
    "text.reference": TokenKind.PROPERTY,
    "text.emphasis": TokenKind.INSTANCE,
    "text.strong": TokenKind.KEYWORD,
    "spell": None,
    "nospell": None,
    "conceal": None,
}
"""Capture name -> kind. ``None`` leaves the text as it is."""


def get_capture_kind(name: str) -> TokenKind | None:
    """Kind of the tree-sitter capture ``name``, or ``None`` to ignore it.

    A dotted name falls back to its parents, so ``keyword.control.import``
    is a keyword. Names starting with ``_`` are private to the query.
    """
    if name.startswith("_"):
        return None

    while True:
        if name in _CAPTURE_KINDS:
            return _CAPTURE_KINDS[name]

        name, dot, _ = name.rpartition(".")
        if not dot:
            return None


_SEMANTIC_TYPES: dict[str, TokenKind | None] = {
    "namespace": TokenKind.NAMESPACE,
    "module": TokenKind.NAMESPACE,
    "type": TokenKind.TYPE,
    "class": TokenKind.TYPE,
    "enum": TokenKind.TYPE,
    "interface": TokenKind.TYPE,
    "struct": TokenKind.TYPE,
    "typeParameter": TokenKind.TYPE,
    "parameter": TokenKind.PARAMETER,
    "selfParameter": TokenKind.INSTANCE,
    "clsParameter": TokenKind.INSTANCE,
    "variable": None,
    "property": TokenKind.PROPERTY,
    "enumMember": TokenKind.CONSTANT,
    "event": TokenKind.PROPERTY,
    "function": TokenKind.FUNCTION,
    "method": TokenKind.FUNCTION,
    "macro": TokenKind.MAGIC,
    "keyword": TokenKind.KEYWORD,
    "modifier": TokenKind.KEYWORD,
    "comment": TokenKind.COMMENT,
    "string": TokenKind.STRING,
    "number": TokenKind.NUMBER,
    "regexp": TokenKind.STRING,
    "operator": TokenKind.OPERATOR,
    "decorator": TokenKind.DECORATOR,
    "builtinConstant": TokenKind.CONSTANT,
}
"""LSP semantic token type -> kind. ``None`` keeps the syntax coloring."""

SEMANTIC_TOKEN_TYPES: tuple[str, ...] = tuple(_SEMANTIC_TYPES)
"""Token types of the legend that language services use."""

SEMANTIC_TOKEN_MODIFIERS: tuple[str, ...] = (
    "declaration",
    "definition",
    "readonly",
    "defaultLibrary",
    "selfParameter",
)
"""Token modifiers of the legend that language services use."""

_DEFINING_MODIFIERS = frozenset({"declaration", "definition"})
_DEFINED_TYPES = frozenset({"function", "method", "class"})


def get_semantic_token_kind(
    token_type: str, modifiers: Iterable[str] = ()
) -> TokenKind | None:
    """Kind of an LSP semantic token, or ``None`` to keep the syntax kind."""
    modifiers = frozenset(modifiers)

    if token_type in _DEFINED_TYPES and modifiers & _DEFINING_MODIFIERS:
        return TokenKind.DEFINITION

    if "selfParameter" in modifiers:
        return TokenKind.INSTANCE

    kind = _SEMANTIC_TYPES.get(token_type)
    if "defaultLibrary" in modifiers and kind in (
        TokenKind.FUNCTION,
        TokenKind.TYPE,
        None,
    ):
        return TokenKind.BUILTIN

    if token_type == "variable" and "readonly" in modifiers:
        return TokenKind.CONSTANT

    return kind
