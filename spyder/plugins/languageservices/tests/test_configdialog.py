# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the Language services preferences page."""

from unittest.mock import Mock

from lsprotocol import types as lsp
from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QGroupBox,
    QMainWindow,
    QMessageBox,
    QVBoxLayout,
)
import pytest

from spyder.api.preferences import SpyderPreferencesTab
from spyder.config.manager import CONF
from spyder.plugins.editor.plugin import Editor
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.api.policies import with_formatter
from spyder.plugins.languageservices.api.preferences import (
    Category,
    Checkbox,
    Combobox,
    LineEdit,
    Spinbox,
)
from spyder.plugins.languageservices.api.provider import (
    LanguageServicesProvider,
)
from spyder.plugins.languageservices.plugin import LanguageServices
from spyder.plugins.languageservices.providers.lsp.config import ServerConfig
from spyder.plugins.languageservices.providers.lsp.provider import (
    LanguageServerClientProvider,
)
from spyder.plugins.languageservices.widgets.policies import (
    ProviderOrderList,
    RequestPolicyTable,
)
from spyder.plugins.preferences.tests.conftest import config_dialog  # noqa


class MainWindowMock(QMainWindow):
    sig_setup_finished = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.statusbar = Mock()
        self.console = Mock()


class TabbedTab(SpyderPreferencesTab):
    TITLE = "Tabbed"

    def __init__(self, parent):
        super().__init__(parent)

        self.box = self.create_checkbox("Flag", "flag")
        layout = QVBoxLayout()
        layout.addWidget(self.box)
        self.setLayout(layout)

    def apply_settings(self):
        self.set_option("manual", "applied")
        return {"manual"}


def odd_reason(value):
    return "must be even." if value % 2 else None


class TabbedProvider(LanguageServicesProvider):
    NAME = "tabbed"
    TITLE = "Tabbed"
    CONF_OPTIONS = [
        Checkbox("lint", True, "Lint", Category.LINTING),
        LineEdit(
            "codes", "", "Codes:", Category.LINTING, enabled_by={"lint": True}
        ),
        Spinbox("level", 2, "Level:", Category.LINTING, validate=odd_reason),
        Spinbox("depth", 1, "", Category.LINTING),
        Combobox(
            "style",
            "a",
            "Style:",
            Category.FORMATTING,
            choices=(("A", "a"), ("B", "b")),
        ),
    ]
    CONF_DEFAULTS = [("flag", False), ("manual", "")]
    CONF_TABS = [TabbedTab]

    def supported_languages(self):
        return frozenset({Language.PYTHON})

    def capabilities(self, language):
        return lsp.ServerCapabilities(document_formatting_provider=True)

    def validate_conf(self, values):
        if values["style"] == "b" and not values["lint"]:
            return "Style B needs linting."

        return None


CATEGORY_TABS = ["Introspection", "Linting", "Code formatting"]


def provider_conf(provider, option):
    return CONF.get(
        "language_services", ("providers", provider, "values", option)
    )


@pytest.fixture
def restore_policies():
    yield
    CONF.set(
        "language_services",
        "request_policies",
        CONF.get_default("language_services", "request_policies"),
    )


@pytest.fixture
def tabbed_entry_point(mocker):
    entry_point = Mock()
    entry_point.load.return_value = TabbedProvider
    mocker.patch(
        "spyder.plugins.languageservices.plugin.entry_points",
        return_value=[entry_point],
    )


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices]]],
    indirect=True,
)
def test_config_dialog(tabbed_entry_point, restore_policies, config_dialog):
    configpage = config_dialog.get_page()
    assert configpage

    titles = [
        configpage.tabs.tabText(i) for i in range(configpage.tabs.count())
    ]
    assert titles == ["General", *CATEGORY_TABS, "Tabbed", "Advanced"]

    tab = next(t for t in configpage.provider_tabs)
    assert not tab.box.checkbox.isChecked()
    tab.box.checkbox.click()
    configpage.save_to_conf()
    configpage.apply_callback()

    assert CONF.get(
        "language_services", ("providers", "tabbed", "values", "flag")
    ) is True
    assert CONF.get(
        "language_services", ("providers", "tabbed", "values", "manual")
    ) == "applied"
    assert "flag" not in CONF.options("language_services")

    # Request policy table round-trips through the configuration. Formatting is
    # an exclusive feature, so its providers cell is a single-provider selector
    # (index 0 is "Automatic", index 1 the first provider). The formatter of
    # the Formatting tab follows it and sets range formatting too.
    configpage.set_modified(False)
    table = configpage.policies_table
    row = table._methods.index("textDocument/formatting")
    table.cellWidget(row, table.COL_PROVIDERS).setCurrentIndex(1)
    assert configpage.is_modified
    assert configpage.formatting_options.current_formatter() == "tabbed"
    configpage.save_to_conf()
    configpage.apply_callback()

    policy = {"enabled": True, "providers": ["tabbed"], "timeout_ms": 30000}
    assert CONF.get("language_services", "request_policies") == {
        "formatting": policy,
        "range_formatting": policy,
    }


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices]]],
    indirect=True,
)
def test_declared_options(tabbed_entry_point, config_dialog, mocker):
    configpage = config_dialog.get_page()

    # Defaults of the declared options are stored with the others
    assert provider_conf("tabbed", "level") == 2
    assert provider_conf("tabbed", "flag") is False

    # One group per category the provider has options in
    assert [g.title() for g in configpage.provider_groups["tabbed"]] == [
        "Tabbed",
        "Tabbed",
    ]
    for index, count in ((1, 0), (2, 1), (3, 1)):
        tab = configpage.tabs.widget(index)
        groups = [
            g for g in configpage.provider_groups["tabbed"]
            if tab.isAncestorOf(g)
        ]
        assert len(groups) == count

    rows = configpage.provider_rows["tabbed"]
    assert list(rows) == ["lint", "codes", "level", "depth", "style"]

    # A spinbox without a label has no label widget
    assert rows["level"].label is not None
    assert rows["depth"].label is None

    # An option follows the options that enable it
    assert rows["codes"].field.isEnabled()
    rows["lint"].control.setChecked(False)
    assert not rows["codes"].field.isEnabled()
    assert not rows["codes"].label.isEnabled()

    # Values that cannot be applied together
    critical = mocker.patch.object(QMessageBox, "critical")
    rows["style"].control.setCurrentIndex(1)
    assert not configpage.is_valid()
    assert critical.call_args.args[1:] == ("Tabbed", "Style B needs linting.")
    rows["lint"].control.setChecked(True)
    assert configpage.is_valid()

    # A value that is not valid on its own
    rows["level"].control.setValue(3)
    assert not configpage.is_valid()
    assert critical.call_args.args[1:] == ("Tabbed", "Level: must be even.")
    rows["level"].control.setValue(4)
    assert configpage.is_valid()

    rows["codes"].control.setText("E1")
    configpage.save_to_conf()
    assert provider_conf("tabbed", "codes") == "E1"
    assert provider_conf("tabbed", "level") == 4
    assert provider_conf("tabbed", "style") == "b"

    # The options of a disabled provider cannot be edited and are not
    # validated
    rows["level"].control.setValue(3)
    configpage.enable_boxes["tabbed"].setChecked(False)
    assert not any(
        g.isEnabled() for g in configpage.provider_groups["tabbed"]
    )
    assert configpage.is_valid()


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices]]],
    indirect=True,
)
def test_options_of_every_provider(
    tabbed_entry_point, restore_policies, config_dialog
):
    configpage = config_dialog.get_page()
    table = configpage.policies_table
    configpage.set_modified(False)

    # Go to definition and calltips are the enable switches of their request
    # policies
    assert configpage.definition_box.isChecked()
    configpage.definition_box.setChecked(False)
    assert not table.enabled_box("definition").isChecked()
    table.enabled_box("signature_help").setChecked(False)
    assert not configpage.calltips_box.isChecked()
    assert configpage.is_modified

    # The formatter is the provider preferred by both formatting policies
    assert configpage.formatting_options.combobox.itemText(1) == "Tabbed"
    configpage.formatting_options.set_formatter("tabbed")
    assert (
        table.provider_selector("range_formatting").currentData() == "tabbed"
    )

    # Docstring style is a plugin option
    assert not configpage.docstring_convention.isEnabled()
    configpage.docstring_style_check.checkbox.click()
    assert configpage.docstring_convention.isEnabled()

    configpage.save_to_conf()
    configpage.apply_callback()

    policies = CONF.get("language_services", "request_policies")
    assert policies["definition"]["enabled"] is False
    assert policies["signature_help"]["enabled"] is False
    assert policies["formatting"]["providers"] == ["tabbed"]
    assert policies["range_formatting"]["providers"] == ["tabbed"]
    assert CONF.get("language_services", "pydocstyle") is True
    CONF.set("language_services", "pydocstyle", False)


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices, Editor]]],
    indirect=True,
)
def test_formatting_options_mirror_the_editor_page(
    tabbed_entry_point, restore_policies, config_dialog
):
    services_page = config_dialog.get_page(0)
    editor_page = config_dialog.get_page(1)
    ours = services_page.formatting_options
    theirs = editor_page.formatting_options

    index = theirs.combobox.findData("tabbed")
    assert index > 0
    theirs.combobox.setCurrentIndex(index)
    assert ours.current_formatter() == "tabbed"
    selector = services_page.policies_table.provider_selector("formatting")
    assert selector.currentData() == "tabbed"


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices, Editor]]],
    indirect=True,
)
def test_apply_stores_values_edited_on_the_other_page(
    tabbed_entry_point, restore_policies, config_dialog
):
    services_page = config_dialog.get_page(0)
    editor_page = config_dialog.get_page(1)
    ours = services_page.formatting_options
    theirs = editor_page.formatting_options
    line_length = CONF.get("editor", "line_length")

    try:
        ours.combobox.setCurrentIndex(ours.combobox.findData("tabbed"))
        ours.line_length.spinbox.setValue(101)
        ours.format_on_save.checkbox.click()
        editor_page.apply_changes()
        policies = CONF.get("language_services", "request_policies")
        assert policies["formatting"]["providers"] == ["tabbed"]
        assert CONF.get("editor", "line_length") == 101
        assert CONF.get("editor", "format_on_save") is True

        theirs.edge_line.checkbox.click()
        services_page.apply_changes()
        assert CONF.get("editor", "edge_line") is False
    finally:
        CONF.set("editor", "line_length", line_length)
        CONF.set("editor", "format_on_save", False)
        CONF.set("editor", "edge_line", True)


@pytest.fixture
def stored_split_formatters(request, tabbed_entry_point, restore_policies):
    """Store the formatting and the range formatting provider of the test."""
    formatting, range_formatting = request.param
    policy = {"enabled": True, "timeout_ms": 30000}
    CONF.set(
        "language_services",
        "request_policies",
        {
            "formatting": {**policy, "providers": [formatting]},
            "range_formatting": {**policy, "providers": [range_formatting]},
        },
    )


@pytest.mark.parametrize(
    "config_dialog", [[MainWindowMock, [], [LanguageServices]]], indirect=True
)
@pytest.mark.parametrize(
    "stored_split_formatters", [("unregistered", "tabbed")], indirect=True
)
def test_unregistered_formatter_keeps_range_formatter(
    stored_split_formatters, config_dialog
):
    table = config_dialog.get_page().policies_table
    assert table.provider_selector("formatting").currentData() is None
    assert table.provider_selector("range_formatting").currentData() == (
        "tabbed"
    )


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices, Editor]]],
    indirect=True,
)
@pytest.mark.parametrize(
    "stored_split_formatters", [("tabbed", "unregistered")], indirect=True
)
def test_editor_page_keeps_unchanged_formatters(
    stored_split_formatters, config_dialog
):
    editor_page = config_dialog.get_page(1)
    editor_page.formatting_options.line_length.spinbox.setValue(101)
    try:
        editor_page.apply_changes()
        policies = CONF.get("language_services", "request_policies")
        assert policies["range_formatting"]["providers"] == ["unregistered"]
    finally:
        CONF.set("editor", "line_length", 79)


@pytest.fixture(params=["tabbed", "unregistered"])
def stored_formatter(request, tabbed_entry_point, restore_policies):
    policies = CONF.get("language_services", "request_policies")
    CONF.set(
        "language_services",
        "request_policies",
        with_formatter(policies, request.param),
    )


@pytest.mark.parametrize(
    "config_dialog",
    [
        [MainWindowMock, [], [LanguageServices, Editor]],
        [MainWindowMock, [], [Editor, LanguageServices]],
    ],
    indirect=True,
)
def test_formatting_options_load_unmodified(stored_formatter, config_dialog):
    for index in range(2):
        page = config_dialog.get_page(index)
        assert not page.is_modified
        assert not page.changed_options


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices, Editor]]],
    indirect=True,
)
def test_editor_page_applies_formatter_alone(
    tabbed_entry_point, restore_policies, config_dialog, qtbot
):
    editor_page = config_dialog.get_page(1)
    combobox = editor_page.formatting_options.combobox
    assert not editor_page.is_modified

    # The stored formatter is not registered and comes last
    qtbot.keyClick(combobox, Qt.Key_Up)
    assert combobox.currentData() == "tabbed"
    assert editor_page.is_modified

    editor_page.apply_changes()
    policies = CONF.get("language_services", "request_policies")
    assert policies["formatting"]["providers"] == ["tabbed"]
    assert policies["range_formatting"]["providers"] == ["tabbed"]


class OptInProvider(LanguageServicesProvider):
    NAME = "optin"
    TITLE = "Opt-in"
    PRIORITY = 0
    ENABLED_BY_DEFAULT = False
    CONF_OPTIONS = [Checkbox("lint", True, "Lint", Category.LINTING)]

    def supported_languages(self):
        return frozenset({Language.PYTHON})


@pytest.fixture
def grouped_entry_points(mocker):
    from spyder.plugins.languageservices.providers.pylsp import PylspProvider

    entry_points = []
    for Provider in (PylspProvider, OptInProvider, TabbedProvider):
        entry_point = Mock()
        entry_point.load.return_value = Provider
        entry_points.append(entry_point)

    mocker.patch(
        "spyder.plugins.languageservices.plugin.entry_points",
        return_value=entry_points,
    )


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices]]],
    indirect=True,
)
def test_provider_groups_order(grouped_entry_points, config_dialog):
    configpage = config_dialog.get_page()
    assert configpage.provider_names == ["optin", "pylsp", "tabbed"]

    # Groups follow the provider priority, whether or not the provider is
    # enabled. Only pylsp is moved, to the end.
    index = CATEGORY_TABS.index("Linting") + 1
    layout = configpage.tabs.widget(index).layout()
    groups = [layout.itemAt(i).widget() for i in range(layout.count())]
    titles = [g.title() for g in groups if isinstance(g, QGroupBox)]
    assert titles == ["Spyder", "Opt-in", "Tabbed", "pylsp"]


@pytest.fixture
def lsp_entry_point(mocker):
    entry_point = Mock()
    entry_point.load.return_value = LanguageServerClientProvider
    mocker.patch(
        "spyder.plugins.languageservices.plugin.entry_points",
        return_value=[entry_point],
    )


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices]]],
    indirect=True,
)
def test_lsp_servers_tab(lsp_entry_point, config_dialog):
    configpage = config_dialog.get_page()
    titles = [
        configpage.tabs.tabText(i) for i in range(configpage.tabs.count())
    ]
    assert titles == [
        "General",
        *CATEGORY_TABS,
        "Language servers",
        "Advanced",
    ]

    tab = next(iter(configpage.provider_tabs))
    config = ServerConfig(
        name="rust", cmd="rust-analyzer", languages=("rust",)
    )
    tab.table.source_model.servers = [config]
    tab.set_modified(True)
    configpage.save_to_conf()
    configpage.apply_callback()

    assert CONF.get(
        "language_services", ("providers", "lsp", "values", "servers")
    ) == {"rust": config.to_conf()}


def test_provider_order_list_reports_selection(qtbot):
    widget = ProviderOrderList(None, ["a", "b", "c"])
    qtbot.addWidget(widget)

    # Every provider checked in global order is the default. The selection is
    # empty.
    assert widget.providers() == ()

    # An explicit subset keeps its given order.
    widget.set_providers(("b", "a"))
    assert widget.providers() == ("b", "a")
    widget.set_providers(())
    assert widget.providers() == ()


def test_request_policy_table_merge_roundtrips(qtbot):
    table = RequestPolicyTable(None, ["a", "b"])
    qtbot.addWidget(table)
    table.load({})
    assert table.policies() == {}

    row = table._methods.index("textDocument/completion")
    table.cellWidget(row, table.COL_PROVIDERS).set_providers(("b",))
    assert table.policies()["completion"] == {
        "enabled": True,
        "providers": ["b"],
        "timeout_ms": None,
    }

    table._enabled_box(row).setChecked(False)
    assert table.policies()["completion"]["enabled"] is False


@pytest.fixture
def pylsp_entry_point(mocker):
    from spyder.plugins.languageservices.providers.pylsp import PylspProvider

    entry_point = Mock()
    entry_point.load.return_value = PylspProvider
    mocker.patch(
        "spyder.plugins.languageservices.plugin.entry_points",
        return_value=[entry_point],
    )


@pytest.mark.parametrize(
    "config_dialog",
    [[MainWindowMock, [], [LanguageServices]]],
    indirect=True,
)
def test_pylsp_options(pylsp_entry_point, config_dialog, mocker):
    configpage = config_dialog.get_page()
    titles = [
        configpage.tabs.tabText(i) for i in range(configpage.tabs.count())
    ]
    assert titles == ["General", *CATEGORY_TABS, "Advanced"]

    # pylsp has a group in every category, disabled with the provider
    groups = configpage.provider_groups["pylsp"]
    assert [g.title() for g in groups] == ["pylsp"] * 4
    assert not configpage.enable_boxes["pylsp"].isChecked()
    assert not configpage.plugin.is_provider_started("pylsp")
    assert not any(g.isEnabled() for g in groups)
    assert configpage.is_valid()

    configpage.enable_boxes["pylsp"].setChecked(True)
    assert all(g.isEnabled() for g in groups)

    # The options of the linters pylsp does not use cannot be edited
    rows = configpage.provider_rows["pylsp"]
    linter = rows["linter"].control
    assert linter.currentData() == "pyflakes"
    assert not rows["flake8/exclude"].field.isEnabled()
    assert not rows["ruff/exclude"].field.isEnabled()
    linter.setCurrentIndex(linter.findData("flake8"))
    assert rows["flake8/exclude"].field.isEnabled()
    assert not rows["ruff/exclude"].field.isEnabled()

    critical = mocker.patch.object(QMessageBox, "critical")
    rows["flake8/exclude"].control.setText("(")
    assert not configpage.is_valid()
    assert "regular expressions" in critical.call_args.args[2]
    rows["flake8/exclude"].control.setText("")

    formatter = rows["formatting"].control
    formatter.setCurrentIndex(formatter.findData("ruff"))
    assert not configpage.is_valid()
    assert "Ruff is selected as formatter" in critical.call_args.args[2]
    linter.setCurrentIndex(linter.findData("ruff"))
    assert configpage.is_valid()

    # The server address is entered only for a TCP server
    assert not rows["advanced/host"].field.isEnabled()
    rows["advanced/enabled"].control.setChecked(True)
    assert rows["advanced/host"].field.isEnabled()
    rows["advanced/stdio"].control.setChecked(True)
    assert not rows["advanced/host"].field.isEnabled()
    assert not rows["advanced/external"].field.isEnabled()
    rows["advanced/stdio"].control.setChecked(False)
    rows["advanced/enabled"].control.setChecked(False)

    configpage.enable_boxes["pylsp"].setChecked(False)
    configpage.save_to_conf()
    assert provider_conf("pylsp", "linter") == "ruff"
    assert provider_conf("pylsp", "formatting") == "ruff"
    CONF.set(
        "language_services", ("providers", "pylsp", "values", "linter"),
        "pyflakes",
    )
    CONF.set(
        "language_services", ("providers", "pylsp", "values", "formatting"),
        "black",
    )
