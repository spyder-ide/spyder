# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Semantic tokens of language servers.

Language services report semantic tokens with one legend,
:data:`SEMANTIC_TOKEN_TYPES` and :data:`SEMANTIC_TOKEN_MODIFIERS`, whatever
the legend of the server they come from. :func:`decode_semantic_tokens`
reduces them to the token kinds of the color scheme.

A server computes its tokens for one version of a text. :class:`SemanticLines`
keeps them in place while the text is edited, until the server sends new ones.
"""

from __future__ import annotations

# Standard library imports
from collections.abc import Sequence

# Local imports
from spyder.api.highlighting.document import Token
from spyder.api.highlighting.tokens import (
    SEMANTIC_TOKEN_MODIFIERS,
    SEMANTIC_TOKEN_TYPES,
    get_semantic_token_kind,
)


Replacement = tuple[int, int, int, int, int, int]
"""
``(start_line, start_character, end_line, end_character, new_end_line,
new_end_character)``: the text between the first two positions was replaced
by a text that ends at the third one. Characters are UTF-16 code units.
"""


def decode_semantic_tokens(
    data: Sequence[int],
    token_types: Sequence[str] = SEMANTIC_TOKEN_TYPES,
    token_modifiers: Sequence[str] = SEMANTIC_TOKEN_MODIFIERS,
) -> dict[int, list[Token]]:
    """Tokens by line of the ``data`` of an LSP ``SemanticTokens`` result.

    Tokens whose type leaves the syntax coloring as it is are left out.

    Raises
    ------
    ValueError
        If ``data`` is not a sequence of five integers per token.
    """
    if len(data) % 5:
        raise ValueError(
            f"Semantic tokens come in groups of 5 integers, not {len(data)}"
        )

    kinds: dict[tuple[int, int], int | None] = {}
    lines: dict[int, list[Token]] = {}
    line = character = 0
    for index in range(0, len(data), 5):
        delta_line, delta_start, length, type_index, modifier_bits = data[
            index : index + 5
        ]
        if delta_line:
            line += delta_line
            character = delta_start
        else:
            character += delta_start

        key = (type_index, modifier_bits)
        if key not in kinds:
            kind = None
            if 0 <= type_index < len(token_types):
                kind = get_semantic_token_kind(
                    token_types[type_index],
                    [
                        modifier
                        for bit, modifier in enumerate(token_modifiers)
                        if modifier_bits >> bit & 1
                    ],
                )
            kinds[key] = None if kind is None else int(kind)

        kind = kinds[key]
        if kind is not None and length > 0:
            lines.setdefault(line, []).append((character, length, kind))

    return lines


def translate_semantic_tokens(
    data: Sequence[int],
    token_types: Sequence[str],
    token_modifiers: Sequence[str],
) -> list[int]:
    """Express the ``data`` of a server with another legend in the common one.

    Types that the common legend does not have get an index past its end,
    which :func:`decode_semantic_tokens` ignores. Unknown modifiers are
    dropped.
    """
    if len(data) % 5:
        raise ValueError(
            f"Semantic tokens come in groups of 5 integers, not {len(data)}"
        )

    unknown = len(SEMANTIC_TOKEN_TYPES)
    types = [
        SEMANTIC_TOKEN_TYPES.index(name)
        if name in SEMANTIC_TOKEN_TYPES
        else unknown
        for name in token_types
    ]
    modifiers = [
        1 << SEMANTIC_TOKEN_MODIFIERS.index(name)
        if name in SEMANTIC_TOKEN_MODIFIERS
        else 0
        for name in token_modifiers
    ]
    bits_cache: dict[int, int] = {}

    translated = list(data)
    for index in range(3, len(translated), 5):
        type_index = translated[index]
        translated[index] = (
            types[type_index] if 0 <= type_index < len(types) else unknown
        )

        bits = translated[index + 1]
        if bits not in bits_cache:
            bits_cache[bits] = sum(
                mask
                for bit, mask in enumerate(modifiers)
                if bits >> bit & 1
            )
        translated[index + 1] = bits_cache[bits]

    return translated


class SemanticLines:
    """Semantic tokens of a text, by line."""

    def __init__(self):
        self._lines: dict[int, list[Token]] = {}

    def __bool__(self) -> bool:
        return bool(self._lines)

    def set(self, lines: dict[int, list[Token]]) -> None:
        self._lines = lines

    def clear(self) -> None:
        self._lines = {}

    def get_line(self, line: int) -> Sequence[Token]:
        return self._lines.get(line, ())

    def follow_replacement(self, replacement: Replacement) -> None:
        """Follow a replacement of text.

        Tokens that overlap the replaced range are dropped. The ones after
        it move with the text.
        """
        start_line, start, end_line, end, new_line, new_end = replacement
        lines = self._lines
        if not lines:
            return

        kept = [
            token
            for token in lines.get(start_line, ())
            if token[0] + token[1] <= start
        ]
        moved = [
            (character - end + new_end, length, kind)
            for character, length, kind in lines.get(end_line, ())
            if character >= end
        ]

        shift = new_line - end_line
        if shift or end_line != start_line:
            lines = {
                (line + shift if line > end_line else line): tokens
                for line, tokens in lines.items()
                if line < start_line or line > end_line
            }
            self._lines = lines
        else:
            lines.pop(start_line, None)

        if new_line == start_line:
            kept += moved
            moved = []

        if kept:
            lines[start_line] = kept
        if moved:
            lines[new_line] = moved
