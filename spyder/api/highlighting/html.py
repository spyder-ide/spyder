# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Code colored as HTML with inline styles."""

from __future__ import annotations

# Standard library imports
import html
from concurrent.futures import TimeoutError as FutureTimeoutError

# Local imports
from spyder.api.highlighting.document import (
    SyntaxDocument,
    Token,
    normalize_newlines,
)
from spyder.api.highlighting.grammars import get_grammar
from spyder.api.highlighting.session import IPYTHON, SYNTAX_EXECUTOR
from spyder.api.highlighting.tokens import SCHEME_KEYS


LANGUAGE_ALIASES: dict[str, str] = {
    "bash": "shellscript",
    "c++": "cpp",
    "ipython": IPYTHON,
    "ipython3": IPYTHON,
    "js": "javascript",
    "md": "markdown",
    "py": "python",
    "py3": "python",
    "pycon": "python",
    "pycon3": "python",
    "python3": "python",
    "sh": "shellscript",
    "shell": "shellscript",
    "ts": "typescript",
    "yml": "yaml",
    "zsh": "shellscript",
}
"""Name given to a language in documents -> LSP ``languageId``."""

WAIT_TIMEOUT = 0.25
"""Seconds that :func:`code_to_html` waits for the syntax thread."""


PROMPT = ">>>"
CONTINUATION = "..."


def _compute_tokens(
    language_id: str, code: str, strict: bool
) -> list[list[Token]] | None:
    grammar_language = "python" if language_id == IPYTHON else language_id
    grammar = get_grammar(grammar_language)
    if grammar is None:
        return None

    document = SyntaxDocument(grammar, code)
    tokens = document.get_tokens(0, document.line_count)
    if strict and document.get_snapshot().tree.root_node.has_error:
        return None

    return tokens


def _split_prompts(code: str) -> tuple[str, list[str]] | None:
    """Code of a Python console transcript and the rest of every line.

    The code has one line per line of the transcript, without the prompt. A
    line of output is blank in it. The second value is the text that
    precedes the code in every line, which is the prompt or the whole line
    of output. ``None`` if the text does not start with a prompt.
    """
    if not code.lstrip().startswith(PROMPT):
        return None

    sources = []
    prefixes = []
    in_statement = False
    for line in code.split("\n"):
        text = line.lstrip()
        mark = text[:3]
        # "..." continues a statement. After output it is output too.
        in_statement = (
            mark == PROMPT or (mark == CONTINUATION and in_statement)
        ) and text[3:4] in ("", " ")
        cut = len(line) - len(text) + 4 if in_statement else len(line)
        prefixes.append(line[:cut])
        sources.append(line[cut:])

    return "\n".join(sources), prefixes


def _make_style(color_scheme: dict, kind: int) -> str:
    color, bold, italic = color_scheme[SCHEME_KEYS[kind]]
    style = f"color:{color}"
    if bold:
        style += ";font-weight:bold"
    if italic:
        style += ";font-style:italic"

    return style


def code_to_html(
    code: str,
    language: str,
    color_scheme: dict,
    strict: bool = False,
    timeout: float | None = None,
) -> str | None:
    """HTML of ``code`` with the colors of its syntax, as inline styles.

    The text is escaped and keeps its line breaks. It is not wrapped in an
    element. In a Python console transcript that starts with a ``>>>``
    prompt, only the code after the prompts is colored.

    Parameters
    ----------
    code: str
        Code to color.
    language: str
        LSP ``languageId`` or a common name of the language of the code.
    color_scheme: dict
        Color scheme, as :meth:`ThemeManager.get_color_scheme` returns it.
    strict: bool
        Whether code with syntax errors is left without colors.
    timeout: float | None
        Seconds to wait for the syntax thread. ``None`` is
        :data:`WAIT_TIMEOUT`.

    Returns
    -------
    str | None
        ``None`` if there is no grammar for the language, if the syntax
        thread is busy for longer than ``timeout``, or if
        ``strict`` is set and the code has syntax errors.
    """
    language_id = language.strip().lower()
    language_id = LANGUAGE_ALIASES.get(language_id, language_id)
    code = normalize_newlines(code)
    prefixes = None
    if language_id == "python":
        split = _split_prompts(code)
        if split is not None:
            code, prefixes = split

    future = SYNTAX_EXECUTOR.submit(_compute_tokens, language_id, code, strict)
    try:
        lines = future.result(WAIT_TIMEOUT if timeout is None else timeout)
    except FutureTimeoutError:
        future.cancel()
        return None

    if lines is None:
        return None

    parts = []
    for index, (text, tokens) in enumerate(zip(code.split("\n"), lines)):
        if prefixes is not None:
            parts.append(html.escape(prefixes[index]))

        # Token columns count UTF-16 code units.
        units = text.encode("utf-16-le", "surrogatepass")

        def piece(start, end):
            return html.escape(
                units[2 * start: 2 * end].decode("utf-16-le", "surrogatepass")
            )

        position = 0
        for start, length, kind in tokens:
            parts.append(piece(position, start))
            style = _make_style(color_scheme, kind)
            parts.append(
                f'<span style="{style}">{piece(start, start + length)}</span>'
            )
            position = start + length

        parts.append(piece(position, len(units) // 2))
        parts.append("\n")

    parts.pop()
    return "".join(parts)
