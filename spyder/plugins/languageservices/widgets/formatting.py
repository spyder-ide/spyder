# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Widgets of the code formatting options.

The Editor and the Language Services preferences both show them. They edit
the same configuration values, so each set of widgets mirrors what the user
enters in the others.
"""

from __future__ import annotations

# Third party imports
from qtpy.QtCore import QObject
from qtpy.QtWidgets import QHBoxLayout, QLabel, QWidget

# Local imports
from spyder.api.config.mixins import SpyderConfigurationAccessor
from spyder.api.translations import _
from spyder.api.widgets.comboboxes import SpyderComboBox
from spyder.plugins.languageservices.api.policies import (
    preferred_formatter,
    with_formatter,
)
from spyder.plugins.languageservices.api.provider import CONF_SECTION
from spyder.plugins.languageservices.widgets.policies import AUTO_PROVIDER

_instances: list[FormattingOptions] = []


class FormattingOptions(SpyderConfigurationAccessor, QObject):
    """Formatter, format on save, line length and edge line widgets.

    The formatter is the provider preferred by the formatting request
    policies. The other options belong to the ``editor`` section and are
    loaded and saved by ``page``.

    Parameters
    ----------
    page: spyder.widgets.config.SpyderConfigPage
        Page showing the widgets.
    formatters: list[tuple[str, str]]
        ``(title, provider name)`` of the providers that can format. Without
        any, no formatter can be chosen and :attr:`formatter` is hidden.
    """

    CONF_SECTION = CONF_SECTION

    def __init__(self, page, formatters: list[tuple[str, str]]):
        super().__init__(page)
        self.page = page
        self.formatters = formatters
        section = None if page.CONF_SECTION == "editor" else "editor"

        self.combobox = SpyderComboBox()
        self.combobox.addItem(AUTO_PROVIDER, None)
        for title, name in formatters:
            self.combobox.addItem(title, name)

        self.formatter = QWidget(page)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(_("Choose the code formatting provider: ")))
        layout.addWidget(self.combobox)
        layout.addStretch(1)
        self.formatter.setLayout(layout)
        self.formatter.setVisible(bool(formatters))
        self.set_formatter(
            preferred_formatter(self.get_conf("request_policies"))
        )

        self.format_on_save = page.create_checkbox(
            _("Autoformat files on save"),
            "format_on_save",
            tip=_(
                "If enabled, autoformatting will take place when saving a file"
            ),
            section=section,
        )
        self.line_length = page.create_spinbox(
            _("Maximum allowed line length:"),
            None,
            "line_length",
            min_=10,
            max_=500,
            step=1,
            tip=_("Default is 79"),
            section=section,
        )
        self.edge_line = page.create_checkbox(
            _("Show vertical line at that length"),
            "edge_line",
            section=section,
        )

        self.combobox.currentIndexChanged.connect(
            lambda: self._share_change(
                lambda: page.set_modified(True),
                lambda other: other.set_formatter(self.current_formatter()),
            )
        )
        for name, widget in (
            ("format_on_save", self.format_on_save.checkbox),
            ("edge_line", self.edge_line.checkbox),
        ):
            widget.toggled.connect(
                lambda checked, name=name: self._share_change(
                    lambda: page.has_been_modified(section, name),
                    lambda other: getattr(other, name).checkbox.setChecked(
                        checked
                    ),
                )
            )
        self.line_length.spinbox.valueChanged.connect(
            lambda value: self._share_change(
                lambda: page.has_been_modified(section, "line_length"),
                lambda other: other.line_length.spinbox.setValue(value),
            )
        )

        _instances.append(self)
        self.destroyed.connect(lambda: _instances.remove(self))

    def current_formatter(self) -> str | None:
        """Name of the chosen provider, ``None`` for the automatic choice."""
        return self.combobox.currentData()

    def set_formatter(self, name: str | None) -> None:
        index = 0 if name is None else self.combobox.findData(name)
        if index < 0:
            self.combobox.addItem(name, name)
            index = self.combobox.count() - 1

        self.combobox.setCurrentIndex(index)

    def save_formatter(self) -> None:
        """Store the chosen provider in the formatting request policies."""
        policies = self.get_conf("request_policies")
        name = self.current_formatter()
        if name != preferred_formatter(policies):
            self.set_conf(
                "request_policies", with_formatter(policies, name)
            )

    def _share_change(self, mark_page, copy_value) -> None:
        """Mark the page as modified and copy a changed value to the widgets
        of the other pages, which mark their own page in turn.

        A page that is loading shares nothing. Every page loads the same
        stored values.
        """
        if not self.page.is_loaded:
            return

        mark_page()
        for other in _instances:
            if other is not self:
                copy_value(other)
