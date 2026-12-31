# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Language services provider running the Pyrefly server for Python."""

from __future__ import annotations

# Standard library imports
import logging
import re

# Third party imports
from lsprotocol import types as lsp

# Local imports
from spyder.api.config.decorators import on_conf_change
from spyder.config.base import running_under_pytest
from spyder.api.translations import _
from spyder.plugins.languageservices.api.preferences import Category, Combobox
from spyder.plugins.languageservices.plugin import dispatch
from spyder.plugins.languageservices.providers.lsp.provider import (
    LanguageServerClientProvider,
)
from spyder.plugins.languageservices.providers.pyrefly.config import (
    generate_pyrefly_config,
)

logger = logging.getLogger(__name__)

# Pyrefly decorates only the first overload.
_OVERLOADS = re.compile(
    r"\A(```python\n[^\n]*?) *\n@overload\n(.*?)\n```", re.DOTALL
)
_DEFINITION_START = re.compile(r"^(?=(?:async )?def )", re.MULTILINE)
_REPEATED_NAME = re.compile(
    r"\A(```python\n\([\w ]+\) )([^\s:]+): (?=(?:async )?def \2[\[(])"
)
_STRING_OR_SPACE = re.compile(
    r"""
    (?P<string>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")
    |(?P<padding>(?<=\()\s+|\s+(?=[:)]))
    |\s+
    """,
    re.VERBOSE,
)


def _join_signature_lines(signature: str) -> str:
    """Put a signature on one line, without the alignment of its parameters."""

    def replace(match):
        if match["string"]:
            return match["string"]
        return "" if match["padding"] else " "

    return _STRING_OR_SPACE.sub(replace, signature.strip())


def _collapse_overloads(markdown: str) -> str:
    """
    Reduce the overloads of a hover to the first one and a count of the rest.

    The tooltip of the editor shows a few lines, which the overloads would
    take from the docstring.
    """

    def replace(match):
        header, overloads = match.groups()
        first, *others = filter(None, _DEFINITION_START.split(overloads))
        lines = [f"{header} {_join_signature_lines(first)}"]
        if others:
            noun = "overload" if len(others) == 1 else "overloads"
            lines.append(f"# +{len(others)} {noun}")
        return "\n".join([*lines, "```"])

    return _OVERLOADS.sub(replace, markdown)


def _remove_repeated_name(markdown: str) -> str:
    """Turn ``(method) f: def f()`` into ``(method) def f()`` in a hover."""
    return _REPEATED_NAME.sub(r"\1", markdown)


def _simplify_hover_content(content):
    if isinstance(content, lsp.MarkupContent):
        markdown = _collapse_overloads(content.value)
        content.value = _remove_repeated_name(markdown)
    return content


def _fill_insert_text(item: lsp.CompletionItem) -> lsp.CompletionItem:
    # The LSP fallback for a missing insert text, made explicit for the
    # editor widgets that read the field.
    if item.insert_text is None and item.text_edit is None:
        item.insert_text = item.label

    return item


class PyreflyProvider(LanguageServerClientProvider):
    """
    Completion, hover, navigation, symbols and type checking of Python
    documents with Pyrefly, analyzing against the main interpreter.
    """

    NAME = "pyrefly"
    TITLE = "Pyrefly"
    PRIORITY = 0
    CONF_OPTIONS = [
        Combobox(
            "type_checking_mode",
            "auto",
            _("Type checking mode: "),
            Category.LINTING,
            choices=(
                (_("Automatic"), "auto"),
                (_("Off"), "off"),
                (_("Basic"), "basic"),
                (_("Default"), "default"),
                (_("Strict"), "strict"),
            ),
            tip=_(
                "Which type errors Pyrefly reports for files without a "
                "Pyrefly configuration of their own. Automatic runs full "
                "checks only inside projects."
            ),
        ),
    ]
    CONF_DEFAULTS = [("show_lsp_down_warning", True)]
    CONF_VERSION = "0.1.0"
    CONF_TABS = []

    def get_server_configs(self):
        return [generate_pyrefly_config(self.get_conf, self._interpreter)]

    # ---- Features --------------------------------------------------------
    async def hover(self, params):
        hover = await super().hover(params)
        if hover is not None:
            contents = hover.contents
            if isinstance(contents, list):
                hover.contents = [_simplify_hover_content(c) for c in contents]
            else:
                hover.contents = _simplify_hover_content(contents)
        return hover

    async def completion(self, params):
        result = await super().completion(params)
        if isinstance(result, lsp.CompletionList):
            result.items = [_fill_insert_text(item) for item in result.items]
        elif result is not None:
            result = [_fill_insert_text(item) for item in result]
        return result

    async def resolve_completion_item(self, item):
        resolved = await super().resolve_completion_item(item)
        return None if resolved is None else _fill_insert_text(resolved)

    def _reconfigure(self):
        if self._started:
            dispatch(self.apply_server_configs)(self.get_server_configs())

    @on_conf_change(option="__section")
    def _on_options_changed(self, options):
        self._reconfigure()

    @on_conf_change(section="language_services", option="enable_code_snippets")
    def _on_code_snippets_changed(self, value):
        self._reconfigure()

    @on_conf_change(
        section="pythonpath_manager",
        option=["spyder_pythonpath", "prioritize"],
    )
    def _on_pythonpath_options_changed(self, option, value):
        # The plugin forwards the change through on_pythonpath_changed. The
        # option observer only matters for self-contained tests.
        if running_under_pytest():
            self._reconfigure()

    async def on_pythonpath_changed(self, paths, prioritize):
        await self.apply_server_configs(self.get_server_configs())

    async def on_interpreter_changed(self, interpreter: str) -> None:
        if interpreter == self._interpreter:
            return

        logger.debug("pyrefly interpreter changed to %s", interpreter)
        self._interpreter = interpreter
        await self.apply_server_configs(self.get_server_configs())
