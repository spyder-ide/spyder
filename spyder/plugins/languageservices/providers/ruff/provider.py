# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Language services provider running the Ruff server for Python."""

from __future__ import annotations

# Third party imports
from lsprotocol import types as lsp

# Local imports
from spyder.api.asyncdispatcher import AsyncDebounce
from spyder.api.config.decorators import on_conf_change
from spyder.api.translations import _
from spyder.plugins.languageservices.api.preferences import (
    Category,
    Checkbox,
    LineEdit,
)
from spyder.plugins.languageservices.plugin import dispatch
from spyder.plugins.languageservices.providers.lsp.provider import (
    LanguageServerClientProvider,
)
from spyder.plugins.languageservices.providers.ruff.config import (
    generate_ruff_config,
)


class RuffProvider(LanguageServerClientProvider):
    """Linting, code actions and formatting of Python documents with Ruff.

    Formatting is always offered. It answers when the formatting request
    policies select Ruff, that is when Ruff is the chosen formatter. Hover is
    not forwarded: Ruff only explains ``noqa`` codes with it and panics on a
    position past the end of the document, which the editor sends when the
    mouse is below the last line.
    """

    NAME = "ruff"
    TITLE = "Ruff"
    PRIORITY = 3
    CONF_OPTIONS = [
        Checkbox("lint", True, _("Enable linting"), Category.LINTING),
        LineEdit(
            "extend_select",
            "",
            _("Show the following errors or warnings:"),
            Category.LINTING,
            placeholder=_("Example codes: E113, W391"),
            enabled_by={"lint": True},
        ),
        LineEdit(
            "ignore",
            "",
            _("Ignore the following errors or warnings:"),
            Category.LINTING,
            placeholder=_("Example codes: E201, E303"),
            enabled_by={"lint": True},
        ),
    ]
    CONF_DEFAULTS = [("show_lsp_down_warning", True)]
    CONF_VERSION = "0.1.0"
    CONF_TABS = []
    STATUS_BAR_CLASSES = []

    def get_server_configs(self):
        return [generate_ruff_config(self.get_conf)]

    def capabilities(self, language):
        capabilities = super().capabilities(language)
        if capabilities is not None:
            capabilities.hover_provider = None

        return capabilities

    async def hover(self, params: lsp.HoverParams):
        return None

    @on_conf_change(option="__section")
    def _on_options_changed(self, options):
        self._reconfigure()

    @on_conf_change(section="editor", option="line_length")
    def _on_line_length_changed(self, value):
        self._reconfigure()

    @on_conf_change(
        section="language_services",
        option=["pydocstyle", "pydocstyle/convention"],
    )
    def _on_docstring_style_changed(self, option, value):
        self._reconfigure()

    def _reconfigure(self):
        if self._started:
            dispatch(self._debounced_apply)()

    @AsyncDebounce(time=0.3, replace=True)
    async def _debounced_apply(self):
        """
        Applying preferences notifies one option at a time. Each would restart
        the server.
        """
        await self.apply_server_configs(self.get_server_configs())
