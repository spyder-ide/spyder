# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Language services provider running python-lsp-server for Python."""

from __future__ import annotations

# Standard library imports
import logging
import re

# Local imports
from spyder.api.asyncdispatcher import AsyncDebounce
from spyder.api.config.decorators import on_conf_change
from spyder.api.translations import _
from spyder.config.base import running_under_pytest
from spyder.plugins.languageservices.api.preferences import (
    Category,
    Checkbox,
    Combobox,
    LineEdit,
    Spinbox,
    TextEdit,
)
from spyder.plugins.languageservices.api.provider import ProviderStatus
from spyder.plugins.languageservices.plugin import dispatch
from spyder.plugins.languageservices.providers.lsp.provider import (
    LanguageServerClientProvider,
)
from spyder.plugins.languageservices.providers.pylsp.config import (
    LOCALHOST,
    PRELOAD_MODULES,
    PYLSP_SERVER_NAME,
    generate_pylsp_config,
)
from spyder.utils.misc import check_connection_port


logger = logging.getLogger(__name__)

_FLAKE8 = {"linter": "flake8"}
_RUFF = {"linter": "ruff"}
_TCP = {"advanced/enabled": True, "advanced/stdio": False}
_INTERNAL = {"advanced/enabled": True, "advanced/external": False}


def _all_compile(value: str) -> bool:
    for pattern in value.split(","):
        try:
            re.compile(pattern.strip())
        except re.error:
            return False

    return True


def _invalid_inclusion(value: str) -> str | None:
    if _all_compile(value):
        return None

    return _(
        "File patterns listed for matching should be valid regular "
        "expressions"
    )


def _invalid_exclusion(value: str) -> str | None:
    if _all_compile(value):
        return None

    return _(
        "Directory patterns listed for exclusion should be valid regular "
        "expressions"
    )


def _of(linter: str, label: str) -> str:
    """Label of an option of one of the linters pylsp can use."""
    return f"{linter} - {label}"


class PylspProvider(LanguageServerClientProvider):
    """pylsp (with ``pyls_spyder``) preconfigured from Spyder's Python
    preferences.

    Deprecated in favor of the pyrefly, ruff, black, autopep8 and
    cells
    providers, so it is disabled by default.

    The single server is named ``"pylsp"``. The ``advanced/*`` options
    replace the generic servers table.
    """

    NAME = "pylsp"
    TITLE = "pylsp"
    PRIORITY = 1
    ENABLED_BY_DEFAULT = False
    CONF_OPTIONS = [
        Checkbox(
            "jedi_definition/follow_imports",
            True,
            _("Follow imports when going to a definition"),
            Category.INTROSPECTION,
        ),
        TextEdit(
            "preload_modules",
            PRELOAD_MODULES,
            _(
                "Preload the following modules to make completion faster "
                "and more accurate:"
            ),
            Category.INTROSPECTION,
        ),
        Combobox(
            "linter",
            "pyflakes",
            _("Linter pylsp uses:"),
            Category.LINTING,
            choices=(
                ("Pyflakes", "pyflakes"),
                ("Flake8", "flake8"),
                ("Ruff", "ruff"),
                (_("Off"), "none"),
            ),
        ),
        LineEdit(
            "flake8/filename",
            "",
            _of("Flake8", _("Only check filenames matching these patterns:")),
            Category.LINTING,
            placeholder=_("Skip test files: (?!test_).*\\.py"),
            enabled_by=_FLAKE8,
            validate=_invalid_inclusion,
        ),
        LineEdit(
            "flake8/exclude",
            "",
            _of(
                "Flake8",
                _("Exclude files or directories matching these patterns:"),
            ),
            Category.LINTING,
            placeholder=_("Exclude all test files: (?!test_).*\\.py"),
            enabled_by=_FLAKE8,
            validate=_invalid_exclusion,
        ),
        LineEdit(
            "flake8/extendSelect",
            "",
            _of("Flake8", _("Show the following errors or warnings:")),
            Category.LINTING,
            placeholder=_("Example codes: E113, W391"),
            enabled_by=_FLAKE8,
        ),
        LineEdit(
            "flake8/extendIgnore",
            "E,W,C90",
            _of("Flake8", _("Ignore the following errors or warnings:")),
            Category.LINTING,
            placeholder=_("Example codes: E201, E303"),
            enabled_by=_FLAKE8,
        ),
        LineEdit(
            "ruff/exclude",
            "",
            _of(
                "Ruff",
                _("Exclude files or directories matching these patterns:"),
            ),
            Category.LINTING,
            placeholder=_("Exclude all test files: (?!test_).*\\.py"),
            enabled_by=_RUFF,
            validate=_invalid_exclusion,
        ),
        LineEdit(
            "ruff/extendSelect",
            "",
            _of("Ruff", _("Show the following errors or warnings:")),
            Category.LINTING,
            placeholder=_("Example codes: E113, W391"),
            enabled_by=_RUFF,
        ),
        LineEdit(
            "ruff/extendIgnore",
            "E",
            _of("Ruff", _("Ignore the following errors or warnings:")),
            Category.LINTING,
            placeholder=_("Example codes: E201, E303"),
            enabled_by=_RUFF,
        ),
        Combobox(
            "formatting",
            "black",
            _("Formatter pylsp uses:"),
            Category.FORMATTING,
            choices=(
                ("autopep8", "autopep8"),
                ("black", "black"),
                ("ruff", "ruff"),
            ),
        ),
        Checkbox(
            "advanced/enabled",
            False,
            _("Enable advanced settings"),
            Category.ADVANCED,
            warning=_(
                "<b>Modifying these options can break code completion!!</b>"
                "<br><br>"
                "If that's the case, please reset your Spyder preferences "
                "by going to the menu"
                "<br><br>"
                "<tt>Tools > Reset all preferences to default</tt>"
                "<br><br>"
                "instead of reporting a bug."
            ),
        ),
        LineEdit(
            "advanced/module",
            "pylsp",
            _("Module for the Python language server: "),
            Category.ADVANCED,
            enabled_by=_INTERNAL,
        ),
        LineEdit(
            "advanced/host",
            "127.0.0.1",
            _("Address the server binds to:"),
            Category.ADVANCED,
            enabled_by=_TCP,
        ),
        Spinbox(
            "advanced/port",
            2087,
            _("Port:"),
            Category.ADVANCED,
            minimum=1,
            maximum=65535,
            enabled_by=_TCP,
        ),
        Checkbox(
            "advanced/external",
            False,
            _("This is an external server"),
            Category.ADVANCED,
            enabled_by=_TCP,
        ),
        Checkbox(
            "advanced/stdio",
            False,
            _("Use stdio pipes to communicate with server"),
            Category.ADVANCED,
            enabled_by=_INTERNAL,
        ),
    ]
    CONF_DEFAULTS = [("show_lsp_down_warning", True)]
    CONF_VERSION = "2.0.0"
    CONF_TABS = []

    def validate_conf(self, values):
        if values["formatting"] == "ruff" and values["linter"] != "ruff":
            return _(
                "Since Ruff is selected as formatter, linting can only be "
                "provided by Ruff and it can't be disabled"
            )

        host, port = values["advanced/host"], values["advanced/port"]
        external = values["advanced/external"]
        if host not in LOCALHOST and not external:
            return _("A server on another host must be an external server.")

        if external:
            if self.running_server_address() == (host, port):
                return _(
                    "The address of the external server you are trying to "
                    "connect to is the same as the one of the current "
                    "internal server started by Spyder."
                    "<br><br>"
                    "Please provide a different address!"
                )

            if not check_connection_port(host, port):
                return _(
                    "It appears there is no {language} language server "
                    "listening at address:"
                    "<br><br>"
                    "<tt>{host}:{port}</tt>"
                    "<br><br>"
                    "Please verify that the provided information is correct "
                    "and try again."
                ).format(host=host, port=port, language="Python")

        return None

    def get_server_configs(self):
        return [generate_pylsp_config(self.get_conf, self._interpreter)]

    def running_server_address(self) -> tuple[str, int] | None:
        """``(host, port)`` of the pylsp server Spyder started, if any."""
        state = self._servers.get(PYLSP_SERVER_NAME)

        if state is None or state.connection is None or state.config.external:
            return None

        if state.status is not ProviderStatus.READY:
            return None

        return (state.config.host, state.connection.port)

    # ---- Configuration updates -------------------------------------------
    def _reconfigure(self):
        if not self._started:
            return

        dispatch(self.apply_server_configs)(self.get_server_configs())

    @on_conf_change(option="__section")
    def _on_options_changed(self, options):
        self._reconfigure()

    @on_conf_change(section="editor", option="line_length")
    def _on_line_length_changed(self, value):
        self._reconfigure()

    @on_conf_change(
        section="outline_explorer", option=["group_cells", "show_comments"]
    )
    def _on_outline_options_changed(self, option, value):
        self._reconfigure()

    @on_conf_change(section="language_services", option="enable_code_snippets")
    def _on_code_snippets_changed(self, value):
        self._reconfigure()

    @on_conf_change(
        section="language_services",
        option=["pydocstyle", "pydocstyle/convention"],
    )
    def _on_docstring_style_changed(self, option, value):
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

        logger.debug("pylsp interpreter changed to %s", interpreter)

        self._interpreter = interpreter
        await self._debounced_reconfigure()

    @AsyncDebounce(time=0.6, replace=True)
    async def _debounced_reconfigure(self):
        """
        Switching consoles of different environments in quick succession
        would otherwise restart the server for each of them.
        """
        await self.apply_server_configs(self.get_server_configs())
