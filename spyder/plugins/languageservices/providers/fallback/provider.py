# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Fallback completion provider.

It completes with the words already written in the document and the keywords
Pygments knows for its language. And it serves every language.
"""

from __future__ import annotations

# Standard library imports
import asyncio
import logging

# Third party imports
from lsprotocol import types as lsp
from pygments.lexers import get_lexer_by_name

# Local imports
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.api.provider import (
    LanguageServicesProvider,
)
from spyder.plugins.languageservices.providers.fallback.tokenizer import (
    get_keywords,
    get_words,
    is_prefix_valid,
)
from spyder.utils.qstringhelpers import qstring_length


logger = logging.getLogger(__name__)

FALLBACK_COMPLETION = "Fallback"
"""``data["provider"]`` marker kept on items for the completion widget."""


def _offset_in_utf16(
    text: str, lines: list[str], position: lsp.Position
) -> int:
    """UTF-16 offset of ``position`` in ``text`` (Qt cursor semantics).

    ``lines`` are the lines of ``text`` with their terminators.
    """
    line_start = sum(map(len, lines[: position.line]))
    return qstring_length(text[:line_start]) + position.character


class TokenIndex:
    """Words and keywords of one document (pure computation)."""

    def __init__(self, text: str, language_id: str):
        self.text = text
        self.language_id = language_id

    def keywords(self) -> list[str]:
        try:
            return list(get_keywords(get_lexer_by_name(self.language_id)))
        except Exception:  # noqa: BLE001 - unknown lexer or lexer quirk
            return []

    def completions(
        self, offset: int, current_word: str | None
    ) -> list[lsp.CompletionItem]:
        """Items for the word at ``offset`` (UTF-16 units)."""
        if not is_prefix_valid(self.text, offset, self.language_id):
            return []

        needle = current_word.lower() if current_word else ""
        seen: set[str] = set()
        items = []

        def add(token: str, kind: lsp.CompletionItemKind):
            if token in seen or needle not in token.lower():
                return

            seen.add(token)
            items.append(
                lsp.CompletionItem(
                    label=token,
                    kind=kind,
                    insert_text=token,
                    sort_text=token,
                    filter_text=token,
                    data={"provider": FALLBACK_COMPLETION},
                )
            )

        for keyword in self.keywords():
            add(keyword, lsp.CompletionItemKind.Keyword)

        words = get_words(self.text, offset, self.language_id)
        for token in dict.fromkeys(words):
            add(token, lsp.CompletionItemKind.Text)

        return items


class FallbackProvider(LanguageServicesProvider):
    """Document words and Pygments keywords as completions."""

    NAME = "fallback"
    PRIORITY = 200

    def supported_languages(self) -> frozenset[Language]:
        return Language.all()

    def capabilities(self, language: Language) -> lsp.ServerCapabilities:
        return lsp.ServerCapabilities(
            completion_provider=lsp.CompletionOptions()
        )

    # ---- Completion ------------------------------------------------------
    async def completion(self, params: lsp.CompletionParams):
        uri = params.text_document.uri
        document = await self.plugin.document_reader.get_document(uri)
        if document is None:
            return None

        text = document.text
        index = TokenIndex(text, document.language_id)
        lines = text.splitlines(keepends=True)
        offset = _offset_in_utf16(text, lines, params.position)
        current_word = _word_before(lines, params.position)

        return await asyncio.to_thread(index.completions, offset, current_word)


def _word_before(lines: list[str], position: lsp.Position) -> str:
    line = lines[position.line] if position.line < len(lines) else ""
    prefix = "".join(line.splitlines())[: position.character]
    end = len(prefix)
    start = end

    # Like the editor's "current word" for completions, dots are part of
    # the word: "math.hy" only matches tokens containing that text.
    while start > 0 and (
        prefix[start - 1].isalnum() or prefix[start - 1] in "_."
    ):
        start -= 1

    return prefix[start:end]
