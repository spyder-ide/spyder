# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Preferences page of the language services plugin."""

from __future__ import annotations

# Standard library imports
import functools
import inspect
import sys

# Third party imports
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

# Local imports
from spyder.api.preferences import PluginConfigPage
from spyder.api.translations import _
from spyder.widgets.config import BaseConfigTab
from spyder.plugins.languageservices.api.policies import FORMATTING_FEATURES
from spyder.plugins.languageservices.api.preferences import Category
from spyder.plugins.languageservices.api.provider import (
    ProviderConfigAccessor,
)
from spyder.plugins.languageservices.widgets.formatting import (
    FormattingOptions,
)
from spyder.plugins.languageservices.widgets.policies import (
    RequestPolicyTable,
)


CATEGORY_TITLES = {
    Category.INTROSPECTION: _("Introspection"),
    Category.LINTING: _("Linting"),
    Category.FORMATTING: _("Code formatting"),
    Category.ADVANCED: _("Advanced"),
}


def control_value(control: QWidget):
    """Value shown by the widget of an option."""
    if isinstance(control, QCheckBox):
        return control.isChecked()

    if isinstance(control, QComboBox):
        return control.currentData()

    if isinstance(control, QSpinBox):
        return control.value()

    if isinstance(control, QPlainTextEdit):
        return control.toPlainText()

    return control.text()


def control_changed(control: QWidget):
    """Signal emitted when the value shown by ``control`` changes."""
    if isinstance(control, QCheckBox):
        return control.toggled

    if isinstance(control, QComboBox):
        return control.currentIndexChanged

    if isinstance(control, QSpinBox):
        return control.valueChanged

    return control.textChanged


class ProviderTabHost(QWidget):
    """Creates the widgets of a provider's options and parents its tabs.

    :class:`~spyder.api.preferences.SpyderPreferencesTab` delegates every
    unknown attribute to its parent. This host forwards them to the plugin's
    config page while rewriting the ``option`` argument of ``create_*``
    calls and the ``get/set/remove_option`` accessors to the provider's
    configuration namespace, so provider options are declared as if they had
    a section of their own.
    """

    def __init__(self, page: PluginConfigPage, config: ProviderConfigAccessor):
        super().__init__(page)
        self.page = page
        self.config = config

        # The host is in no layout. Shown, it would cover a corner of the
        # page.
        self.hide()

    # Attribute names used by tabs that must resolve to this object.
    get_option = property(lambda self: self.config.get_conf)
    set_option = property(lambda self: self.config.set_conf)
    remove_option = property(lambda self: self.config.remove_conf)

    def wrap_options(self, options):
        """Prefix a set of option keys with the provider namespace."""
        return {self.config.wrap_option(option) for option in options}

    def __getattr__(self, name):
        target = getattr(self.page, name)
        if not name.startswith("create_") or not callable(target):
            return target

        parameters = inspect.signature(target).parameters
        if "option" not in parameters:
            return target

        position = list(parameters).index("option")

        @functools.wraps(target)
        def wrapper(*args, **kwargs):
            if kwargs.get("section") is None:
                if "option" in kwargs:
                    kwargs["option"] = self.config.wrap_option(kwargs["option"])
                elif len(args) > position:
                    args = list(args)
                    args[position] = self.config.wrap_option(args[position])

            widget = target(*args, **kwargs)
            if isinstance(widget, QWidget):
                widget.setParent(self)

            return widget

        return wrapper


class LanguageServicesConfigPage(PluginConfigPage):
    """General options, provider switches, one tab per category of options
    and the tabs declared by providers.

    A category tab starts with the options that apply to every provider. The
    options a provider declares follow in a group titled after it, disabled
    while the provider is.
    """

    def __init__(self, plugin, parent):
        self.provider_tabs = {}
        self.provider_rows = {}
        self.provider_groups = {}
        self.enable_boxes = {}
        super().__init__(plugin, parent)

    def setup_page(self):
        newcb = self.create_checkbox
        plugin = self.plugin
        self.provider_names = plugin.provider_names()
        providers = [plugin.get_provider(n) for n in self.provider_names]

        # ---- Completions
        completions_group = QGroupBox(_("Completions"))
        completions_layout = QGridLayout()
        completions_layout.addWidget(
            newcb(
                _("Show completion details"),
                "completions_hint",
                section="editor",
            ),
            0,
            0,
        )
        completions_layout.addWidget(
            newcb(_("Enable code snippets"), "enable_code_snippets"), 1, 0
        )
        automatic = newcb(
            _("Show completions on the fly"),
            "automatic_completions",
            section="editor",
        )
        completions_layout.addWidget(automatic, 2, 0)
        completions_layout.addWidget(
            newcb(
                _("Use Enter to accept code completions"),
                "use_enter_for_completions",
                tip=_(
                    "If this option is disabled, completions will be accepted "
                    "with the Tab key only."
                ),
            ),
            3,
            0,
        )
        after_chars = self.create_spinbox(
            _("Show automatic completions after characters entered:"),
            None,
            "automatic_completions_after_chars",
            min_=1,
            step=1,
            tip=_("Default is 1"),
            section="editor",
        )
        completions_layout.addWidget(after_chars.plabel, 4, 0)
        completions_layout.addWidget(after_chars.spinbox, 4, 1)
        completions_layout.addWidget(after_chars.help_label, 4, 2)
        hint_idle = self.create_spinbox(
            _("Show completion details after keyboard idle (ms):"),
            None,
            "completions_hint_after_ms",
            min_=0,
            max_=10000,
            step=10,
            tip=_("Default is 500 milliseconds"),
            section="editor",
        )
        completions_layout.addWidget(hint_idle.plabel, 5, 0)
        completions_layout.addWidget(hint_idle.spinbox, 5, 1)
        completions_layout.addWidget(hint_idle.help_label, 5, 2)
        timeout = self.create_spinbox(
            _("Time to wait for a provider to answer (ms):"),
            None,
            "request_timeout_ms",
            min_=100,
            max_=60000,
            step=100,
            tip=_("Answers arriving after this timeout are discarded"),
        )
        completions_layout.addWidget(timeout.plabel, 6, 0)
        completions_layout.addWidget(timeout.spinbox, 6, 1)
        completions_layout.addWidget(timeout.help_label, 6, 2)
        completions_layout.setColumnStretch(3, 6)
        completions_group.setLayout(completions_layout)

        automatic.checkbox.toggled.connect(after_chars.plabel.setEnabled)
        automatic.checkbox.toggled.connect(after_chars.spinbox.setEnabled)

        # ---- Providers
        self.providers_group = QGroupBox(_("Providers"))
        providers_layout = QGridLayout()
        for row, provider in enumerate(providers):
            box = newcb(
                _("Enable {0} provider").format(provider.NAME),
                ("providers", provider.NAME, "enable"),
                default=provider.ENABLED_BY_DEFAULT,
            )
            self.enable_boxes[provider.NAME] = box.checkbox
            providers_layout.addWidget(box, row, 0)

        self.providers_group.setLayout(providers_layout)

        # ---- Request policies
        policies_group = QGroupBox(_("Requests"))
        policies_layout = QVBoxLayout()
        label = QLabel(
            _(
                "Choose how the answers of several providers are combined for "
                "each feature, or which provider answers it alone."
            )
        )
        label.setWordWrap(True)
        policies_layout.addWidget(label)
        self.policies_table = RequestPolicyTable(self, self.provider_names)
        self.policies_table.load(self.get_option("request_policies", {}))
        policies_layout.addWidget(self.policies_table)
        policies_group.setLayout(policies_layout)

        # ---- Options applying to every provider
        self.definition_box = self._policy_checkbox(
            _("Enable Go to definition"),
            "definition",
            _(
                "If enabled, left-clicking on an object name while "
                "pressing the {} key will go to that object's definition "
                "(if resolved)."
            ).format("Cmd" if sys.platform == "darwin" else "Ctrl"),
        )
        self.calltips_box = self._policy_checkbox(
            _("Show calltips"), "signature_help"
        )
        hover_hints_box = newcb(
            _("Enable hover hints"),
            "enable_hover_hints",
            section="editor",
            tip=_(
                "If enabled, hovering the mouse pointer over an object "
                "name will display that object's signature and/or "
                "docstring (if present)."
            ),
        )

        underline_errors_box = newcb(
            _("Underline errors and warnings"),
            "underline_errors",
            section="editor",
        )
        self.docstring_style_check = newcb(
            _("Enable docstring style linting"), "pydocstyle"
        )
        self.docstring_convention = self.create_combobox(
            _("Choose the convention used to lint docstrings: "),
            (("Numpy", "numpy"), ("PEP 257", "pep257"), ("Google", "google")),
            "pydocstyle/convention",
        )
        self.docstring_style_check.checkbox.toggled.connect(
            self.docstring_convention.setEnabled
        )

        self.formatting_options = FormattingOptions(self, plugin.formatters())
        selectors = [
            self.policies_table.provider_selector(feature)
            for feature in FORMATTING_FEATURES
        ]

        # A preferred provider that is not registered is automatic in the
        # table. Set before the selectors follow the combobox, which would
        # make the range formatting provider automatic too.
        self.formatting_options.set_formatter(selectors[0].currentData())

        for selector in selectors:
            self.formatting_options.combobox.currentIndexChanged.connect(
                lambda _index, selector=selector: selector.setCurrentIndex(
                    max(
                        selector.findData(
                            self.formatting_options.current_formatter()
                        ),
                        0,
                    )
                )
            )

        selectors[0].currentIndexChanged.connect(
            lambda _index: self.formatting_options.set_formatter(
                selectors[0].currentData()
            )
        )

        self.policies_table.sig_changed.connect(
            lambda: self.set_modified(True)
        )

        spyder_widgets = {
            Category.INTROSPECTION: [
                self.definition_box,
                self.calltips_box,
                hover_hints_box,
            ],
            Category.LINTING: [
                underline_errors_box,
                self.docstring_style_check,
                self.docstring_convention,
            ],
            Category.FORMATTING: [
                self.formatting_options.formatter,
                self.formatting_options.format_on_save,
                self.formatting_options.line_length,
                self.formatting_options.edge_line,
            ],
        }

        # ---- Tabs
        general_layout = QVBoxLayout()
        general_layout.setContentsMargins(0, 0, 0, 0)
        general_layout.addWidget(completions_group)
        general_layout.addWidget(self.providers_group)
        general_layout.addStretch(1)
        general_widget = QWidget(self)
        general_widget.setLayout(general_layout)
        self.create_tab(_("General"), general_widget)

        hosts = {p.NAME: ProviderTabHost(self, p.config) for p in providers}

        # pylsp is deprecated. Its options come after those of the others.
        # TODO: Remove when the pylsp provider is removed.
        grouped = sorted(providers, key=lambda p: p.NAME == "pylsp")
        for category, title in CATEGORY_TITLES.items():
            if category is Category.ADVANCED:
                for provider in providers:
                    for Tab in provider.CONF_TABS:
                        self._add_provider_tab(Tab, hosts[provider.NAME])

                widgets = [policies_group]
            else:
                spyder_group = QGroupBox("Spyder")
                spyder_layout = QVBoxLayout()
                for widget in spyder_widgets[category]:
                    spyder_layout.addWidget(widget)
                spyder_group.setLayout(spyder_layout)
                widgets = [spyder_group]

            for provider in grouped:
                group = self._provider_group(
                    provider, hosts[provider.NAME], category
                )
                if group is not None:
                    widgets.append(group)

            self.create_tab(title, widgets)

        for provider in providers:
            self._connect_enabled_by(provider)

    def load_from_conf(self):
        super().load_from_conf()
        self._update_enabled()

    # ---- Options applying to every provider
    def _policy_checkbox(self, text, feature, tip=None):
        """Checkbox widget mirroring the enable switch of ``feature`` in the
        request policies table."""
        widget = self.create_checkbox(text, None, tip=tip)
        # The value is stored inside request_policies, not in an option of
        # its own. Loading or saving an option named None raises.
        self.checkboxes.pop(widget.checkbox)

        table_box = self.policies_table.enabled_box(feature)
        box = widget.checkbox
        box.setChecked(table_box.isChecked())
        box.toggled.connect(table_box.setChecked)
        table_box.toggled.connect(box.setChecked)

        return widget

    # ---- Provider options
    def _provider_group(self, provider, host, category):
        """
        Groupbox with the options ``provider`` declares for ``category``,
        ``None`` without any.
        """
        options = [o for o in provider.CONF_OPTIONS if o.category is category]
        if not options:
            return None

        rows = self.provider_rows.setdefault(provider.NAME, {})
        layout = QGridLayout()
        for index, option in enumerate(options):
            row = rows[option.name] = option.build(host)
            if row.label is None:
                layout.addWidget(row.field, index, 0, 1, 2)
            else:
                layout.addWidget(row.label, index, 0)
                layout.addWidget(row.field, index, 1)

            if row.help_label is not None:
                layout.addWidget(row.help_label, index, 2)

        group = QGroupBox(provider.TITLE or provider.NAME)
        group.setLayout(layout)
        self.provider_groups.setdefault(provider.NAME, []).append(group)
        self.enable_boxes[provider.NAME].toggled.connect(group.setEnabled)
        return group

    def _connect_enabled_by(self, provider):
        rows = self.provider_rows.get(provider.NAME, {})
        controlling = set()
        for option in provider.CONF_OPTIONS:
            controlling.update(option.enabled_by)

        for name in controlling:
            control_changed(rows[name].control).connect(
                lambda *args, provider=provider: self._update_enabled_by(
                    provider
                )
            )

    def _update_enabled_by(self, provider):
        rows = self.provider_rows.get(provider.NAME, {})
        for option in provider.CONF_OPTIONS:
            if not option.enabled_by:
                continue

            enabled = all(
                control_value(rows[name].control) == value
                for name, value in option.enabled_by.items()
            )
            row = rows[option.name]
            for widget in (row.label, row.field, row.help_label):
                if widget is not None:
                    widget.setEnabled(enabled)

    def _update_enabled(self):
        """
        Set what the loaded values enable.

        A value equal to the initial state of its widget emits no change.
        """
        self.docstring_convention.setEnabled(
            self.docstring_style_check.checkbox.isChecked()
        )
        for name in self.provider_names:
            enabled = self.enable_boxes[name].isChecked()
            for group in self.provider_groups.get(name, []):
                group.setEnabled(enabled)

            self._update_enabled_by(self.plugin.get_provider(name))

    def _add_provider_tab(self, Tab, host):
        tab = Tab(host)
        self.provider_tabs[tab] = host
        self.create_tab(Tab.TITLE, tab)

    # ---- Validation
    def is_valid(self):
        if not super().is_valid():
            return False

        for name in self.provider_names:
            rows = self.provider_rows.get(name)
            if not rows or not self.enable_boxes[name].isChecked():
                continue

            provider = self.plugin.get_provider(name)
            values = {}
            for option in provider.CONF_OPTIONS:
                control = rows[option.name].control
                values[option.name] = control_value(control)
                if option.validate is None or not control.isEnabled():
                    continue

                reason = option.validate(values[option.name])
                if reason is not None:
                    self._report_invalid(provider, f"{option.label} {reason}")
                    return False

            reason = provider.validate_conf(values)
            if reason is not None:
                self._report_invalid(provider, reason)
                return False

        return True

    def _report_invalid(self, provider, reason):
        QMessageBox.critical(self, provider.TITLE or provider.NAME, reason)

    # ---- Apply
    def apply_settings(self):
        options = super().apply_settings() or set()
        policies = self.policies_table.policies()
        if policies != self.get_option("request_policies", {}):
            self.set_option("request_policies", policies)
            options |= {"request_policies"}

        return options

    def _apply_settings_tabs(self, options):
        """Namespace the options that provider tabs apply by hand."""
        for i in range(self.tabs.count()):
            layout = self.tabs.widget(i).layout()
            for j in range(layout.count()):
                widget = layout.itemAt(j).widget()
                if not isinstance(widget, BaseConfigTab):
                    continue

                applied = widget.apply_settings() or set()
                host = self.provider_tabs.get(widget)
                if host is not None:
                    applied = host.wrap_options(applied)

                options |= applied

        self.apply_settings(options)

    def enable_disable_plugin(self, state):
        self.providers_group.setEnabled(state)
        for index in range(1, self.tabs.count()):
            self.tabs.widget(index).setEnabled(state)
