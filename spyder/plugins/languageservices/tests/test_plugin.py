# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the LanguageServices plugin."""

import threading
from types import SimpleNamespace

from lsprotocol import types as lsp
import pytest

from spyder.api.asyncdispatcher import AsyncDispatcher
from spyder.api.plugins import Plugins
from spyder.config.manager import CONF
from spyder.plugins.languageservices.api.errors import (
    InvalidProviderOptionsError,
)
from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.api.policies import (
    preferred_formatter,
    with_formatter,
)
from spyder.plugins.languageservices.api.preferences import (
    Category,
    Checkbox,
    Combobox,
    LineEdit,
    Option,
    Spinbox,
    TextEdit,
)
from spyder.plugins.languageservices.api.provider import (
    LanguageServicesProvider,
)
from spyder.plugins.languageservices.plugin import (
    LanguageServices,
    dispatch,
    wait_for,
)
from spyder.plugins.languageservices.services import LANGUAGE_SERVICES_LOOP


URI = "file:///plugin_test.py"


def run(coro_func, *args):
    return AsyncDispatcher(
        loop=LANGUAGE_SERVICES_LOOP, early_return=False, timeout=10
    )(coro_func)(*args)


class EchoProvider(LanguageServicesProvider):
    NAME = "echo"
    PRIORITY = 50
    CONF_DEFAULTS = [("greeting", "hi"), ("count", 1)]
    CONF_VERSION = "0.1.0"

    def __init__(self, plugin, config=None):
        super().__init__(plugin, config)
        self.running = False

    def supported_languages(self):
        return frozenset({Language.PYTHON})

    def capabilities(self, language):
        return lsp.ServerCapabilities(
            completion_provider=lsp.CompletionOptions()
        )

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = False

    async def completion(self, params):
        return [lsp.CompletionItem(label=self.get_conf("greeting"))]


@pytest.fixture
def provider(language_services, qtbot):
    provider = language_services.register_provider(EchoProvider)
    qtbot.waitUntil(lambda: language_services.is_provider_started("echo"))

    yield provider

    language_services.unregister_provider("echo")


def test_plugin_loads_without_providers(language_services):
    assert language_services.provider_names() == []
    assert language_services.supported_languages() == frozenset()
    assert not language_services.is_language_supported(Language.PYTHON)


def test_documents_are_read_from_the_editor_in_the_qt_thread(
    language_services, provider, monkeypatch
):
    threads = []

    def get_document(uri):
        threads.append(threading.current_thread())
        return lsp.TextDocumentItem(uri, "python", 1, "ab\n")

    def get_line(uri, line):
        threads.append(threading.current_thread())
        raise ValueError(f"line {line}")

    item = lsp.TextDocumentItem(URI, "python", 1, "ab\n")
    api = language_services.services_api
    run(api.open_document, lsp.DidOpenTextDocumentParams(item))
    widget = SimpleNamespace(
        get_open_document=get_document, get_open_document_line=get_line
    )
    editor = SimpleNamespace(get_widget=lambda: widget)
    monkeypatch.setattr(
        language_services, "get_plugin", {Plugins.Editor: editor}.get
    )
    language_services.on_editor_available()
    reader = provider.plugin.document_reader

    assert wait_for(dispatch(reader.get_document)(URI)) == item
    with pytest.raises(ValueError, match="line 3"):
        wait_for(dispatch(reader.get_line)(URI, 3))
    assert threads == [threading.main_thread()] * 2

    language_services.on_editor_teardown()
    assert wait_for(dispatch(reader.get_document)(URI)) is None
    run(
        api.close_document,
        lsp.DidCloseTextDocumentParams(lsp.TextDocumentIdentifier(URI)),
    )


def test_provider_registration_and_config(language_services, provider):
    assert language_services.provider_names() == ["echo"]
    assert provider.running
    assert language_services.is_language_supported(Language.PYTHON)

    # Defaults were merged into the plugin's configuration namespace
    stored = CONF.get("language_services", ("providers", "echo"))
    assert stored["values"] == {"greeting": "hi", "count": 1}
    assert stored["enable"] is True
    assert provider.get_conf("greeting") == "hi"

    provider.set_conf("greeting", "hello")
    assert CONF.get(
        "language_services", ("providers", "echo", "values", "greeting")
    ) == "hello"


def test_completion_request_through_plugin(language_services, provider, qtbot):
    run(
        language_services.services_api.open_document,
        lsp.DidOpenTextDocumentParams(
            text_document=lsp.TextDocumentItem(
                uri=URI, language_id="python", version=1, text="x\n"
            )
        ),
    )
    params = lsp.CompletionParams(
        text_document=lsp.TextDocumentIdentifier(URI),
        position=lsp.Position(0, 0),
    )

    # Coroutine API
    result = run(language_services.services_api.completion, params)
    assert [i.label for i in result.items] == ["hi"]

    # Qt future API
    results = []

    @AsyncDispatcher.QtSlot
    def on_done(future):
        results.append(future.result())

    future = language_services.completion(params)
    future.connect(on_done)
    qtbot.waitUntil(lambda: bool(results))
    assert [i.label for i in results[0].items] == ["hi"]
    assert results[0].items[0].data["provider"] == "echo"

    run(
        language_services.services_api.close_document,
        lsp.DidCloseTextDocumentParams(lsp.TextDocumentIdentifier(URI)),
    )


def test_enable_toggle_starts_and_stops(language_services, provider, qtbot):
    language_services.set_conf(("providers", "echo", "enable"), False)
    language_services.after_configuration_update(
        [("providers", "echo", "enable")]
    )
    qtbot.waitUntil(lambda: not language_services.is_provider_started("echo"))
    assert not provider.running

    language_services.set_conf(("providers", "echo", "enable"), True)
    language_services.after_configuration_update([("providers", "echo")])
    qtbot.waitUntil(lambda: language_services.is_provider_started("echo"))
    assert provider.running


def test_merge_default_configurations():
    class P(LanguageServicesProvider):
        NAME = "p"
        CONF_DEFAULTS = [("a", 1), ("b", 2)]
        CONF_VERSION = "0.1.0"

    confs = {}
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry == {
        "version": "0.1.0",
        "values": {"a": 1, "b": 2},
        "defaults": {"a": 1, "b": 2},
        "enable": True,
        "enable_default": True,
    }

    # User value survives a new option and an unchanged version
    entry["values"]["a"] = 10
    P.CONF_DEFAULTS = [("a", 1), ("b", 2), ("c", 3)]
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["values"] == {"a": 10, "b": 2, "c": 3}

    # Minor bump overwrites values whose default changed
    P.CONF_DEFAULTS = [("a", 5), ("b", 2), ("c", 3)]
    P.CONF_VERSION = "0.2.0"
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["values"]["a"] == 5 and entry["version"] == "0.2.0"

    # Major bump removes dropped options
    P.CONF_DEFAULTS = [("a", 5)]
    P.CONF_VERSION = "1.0.0"
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["values"] == {"a": 5} and entry["defaults"] == {"a": 5}

    # Declared options are stored with their defaults
    P.CONF_OPTIONS = [Checkbox("d", True, "D", Category.LINTING)]
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["values"] == {"a": 5, "d": True}


def test_merge_keeps_disabled_by_default():
    class P(LanguageServicesProvider):
        NAME = "p"
        ENABLED_BY_DEFAULT = False

    confs = {}
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["enable"] is False

    # The user's choice survives later merges
    entry["enable"] = True
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["enable"] is True

    # An entry stored without the key gets the provider's default
    del entry["enable"]
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["enable"] is False


def test_merge_applies_changed_enable_default():
    class P(LanguageServicesProvider):
        NAME = "p"
        ENABLED_BY_DEFAULT = False

    # Entries stored before the key existed were created enabled
    confs = {
        "p": {"version": "0.1.0", "values": {}, "defaults": {}, "enable": True}
    }
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["enable"] is False
    assert entry["enable_default"] is False

    # The reset happens once: the user can enable the provider again
    entry["enable"] = True
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["enable"] is True

    # A provider that becomes enabled by default is turned on
    P.ENABLED_BY_DEFAULT = True
    entry["enable"] = False
    entry = LanguageServices._merge_default_configurations(P, confs)
    assert entry["enable"] is True


def test_disabled_by_default_provider_does_not_start(language_services, qtbot):
    class Dormant(EchoProvider):
        NAME = "dormant"
        ENABLED_BY_DEFAULT = False

    provider = language_services.register_provider(Dormant)
    try:
        assert not language_services.is_provider_enabled("dormant")
        assert not language_services.is_provider_started("dormant")
        assert not provider.running

        language_services.set_conf(("providers", "dormant", "enable"), True)
        language_services.after_configuration_update(
            [("providers", "dormant", "enable")]
        )
        qtbot.waitUntil(
            lambda: language_services.is_provider_started("dormant")
        )
        assert provider.running
    finally:
        language_services.unregister_provider("dormant")
        providers = CONF.get("language_services", "providers")
        providers.pop("dormant", None)
        CONF.set("language_services", "providers", providers)


def test_pylsp_provider_is_disabled_by_default():
    from spyder.plugins.languageservices.providers.pylsp import PylspProvider

    confs = {}
    entry = LanguageServices._merge_default_configurations(
        PylspProvider, confs
    )
    assert entry["enable"] is False


class FakeFormatter(LanguageServicesProvider):
    PRIORITY = 2

    def supported_languages(self):
        return frozenset({Language.PYTHON})

    def capabilities(self, language):
        return lsp.ServerCapabilities(
            document_formatting_provider=True,
            document_range_formatting_provider=True,
        )

    async def formatting(self, params):
        return [
            lsp.TextEdit(
                lsp.Range(lsp.Position(0, 0), lsp.Position(0, 0)), self.NAME
            )
        ]

    async def range_formatting(self, params):
        return await self.formatting(params)


class FormatterA(FakeFormatter):
    NAME = "formatter_a"


class FormatterB(FakeFormatter):
    NAME = "formatter_b"
    TITLE = "Formatter B"


class HoverOnly(LanguageServicesProvider):
    NAME = "hover_only"

    def supported_languages(self):
        return frozenset({Language.PYTHON})

    def capabilities(self, language):
        return lsp.ServerCapabilities(hover_provider=True)


class UnknownCapabilities(LanguageServicesProvider):
    NAME = "unknown_capabilities"

    def supported_languages(self):
        return frozenset({Language.PYTHON})

    def capabilities(self, language):
        return None


@pytest.mark.parametrize(
    "create, reason",
    [
        (
            lambda: Option("lint", True, "Lint", Category.LINTING),
            "abstract",
        ),
        (
            lambda: Checkbox(("lint", "on"), True, "Lint", Category.LINTING),
            r"name \('lint', 'on'\) is not a string",
        ),
        (
            lambda: Checkbox("lint", True, "Lint", "linting"),
            "category 'linting', which is not a Category member",
        ),
        (
            lambda: Checkbox(
                "lint", True, "Lint", Category.LINTING, enabled_by=["mode"]
            ),
            "needs a mapping as enabled_by",
        ),
        (
            lambda: Checkbox(
                "lint", True, "Lint", Category.LINTING, enabled_by={"lint": 1}
            ),
            "is enabled by itself",
        ),
        (
            lambda: Checkbox(
                "lint", True, "Lint", Category.LINTING, validate="odd"
            ),
            "needs a callable as validate",
        ),
        (
            lambda: Checkbox("lint", True, 5, Category.LINTING),
            "label 5, which is not of type str",
        ),
        (
            lambda: Checkbox("lint", True, "Lint", Category.LINTING, tip=5),
            "tip 5, which is not of type str",
        ),
        (
            lambda: Checkbox(
                "lint", True, "Lint", Category.LINTING, warning=5
            ),
            "warning 5, which is not of type str",
        ),
        (
            lambda: Checkbox("lint", None, "Lint", Category.LINTING),
            "default None, which is not of type bool",
        ),
        (
            lambda: Checkbox("lint", "yes", "Lint", Category.LINTING),
            "default 'yes', which is not of type bool",
        ),
        (
            lambda: LineEdit("codes", None, "Codes", Category.LINTING),
            "default None, which is not of type str",
        ),
        (
            lambda: TextEdit("preload", ["numpy"], "Load", Category.LINTING),
            r"default \['numpy'\], which is not of type str",
        ),
        (
            lambda: LineEdit(
                "codes", "", "Codes", Category.LINTING, placeholder=5
            ),
            "placeholder 5, which is not of type str",
        ),
        (
            lambda: Spinbox("level", "5", "Level", Category.LINTING),
            "default '5', which is not of type int",
        ),
        (
            lambda: Spinbox("level", True, "Level", Category.LINTING),
            "default True, which is not of type int",
        ),
        (
            lambda: Spinbox(
                "level", 5, "Level", Category.LINTING, maximum="10"
            ),
            "maximum '10', which is not of type int",
        ),
        (
            lambda: Spinbox(
                "level", 5, "Level", Category.LINTING, maximum=2**40
            ),
            "bounds 0 and 1099511627776, which do not fit 32 bits",
        ),
        (
            lambda: Spinbox("port", 2087, "Port", Category.ADVANCED),
            "default 2087, which is not between 0 and 99",
        ),
        (
            lambda: Combobox(
                "mode", "a", "Mode", Category.LINTING, choices=("a", "b")
            ),
            r"choice 'a', which is not a \(text, value\) pair",
        ),
        (
            lambda: Combobox(
                "mode", "a", "Mode", Category.LINTING, choices=None
            ),
            "choices None, which is not of type tuple or list",
        ),
        (
            lambda: Combobox(
                "mode", "a", "Mode", Category.LINTING, choices=[(1, "a")]
            ),
            r"choice \(1, 'a'\), which is not a \(text, value\) pair",
        ),
        (
            lambda: Combobox(
                "mode",
                "a",
                "Mode",
                Category.LINTING,
                choices=[("Automatic", None), ("A", "a")],
            ),
            r"choice \('Automatic', None\), which has no value",
        ),
        (
            lambda: Combobox(
                "mode", "c", "Mode", Category.LINTING, choices=[("A", "a")]
            ),
            "default 'c', which is not the value of one of its choices",
        ),
        (
            lambda: Combobox(
                "mode", True, "Mode", Category.LINTING, choices=[("One", 1)]
            ),
            "default True, which is not the value of one of its choices",
        ),
    ],
)
def test_option_rejects_invalid_arguments(create, reason):
    with pytest.raises((InvalidProviderOptionsError, TypeError), match=reason):
        create()


@pytest.mark.parametrize(
    "options, defaults, reason",
    [
        (
            [("lint", True)],
            [],
            r"lists \('lint', True\), which is not an option",
        ),
        (
            [
                Checkbox("lint", True, "Lint", Category.LINTING),
                Checkbox("lint", False, "Lint again", Category.LINTING),
            ],
            [],
            "declares option 'lint' more than once",
        ),
        (
            [
                Checkbox(
                    "lint",
                    True,
                    "Lint",
                    Category.LINTING,
                    enabled_by={"mode": "strict"},
                )
            ],
            [("mode", "strict")],
            "enabled by 'mode', which is not one of its CONF_OPTIONS",
        ),
    ],
)
def test_register_provider_rejects_invalid_options(
    language_services, options, defaults, reason
):
    Provider = type(
        "Invalid",
        (LanguageServicesProvider,),
        {
            "NAME": "declaring",
            "CONF_OPTIONS": options,
            "CONF_DEFAULTS": defaults,
        },
    )
    with pytest.raises(InvalidProviderOptionsError, match=reason):
        language_services.register_provider(Provider)

    assert "declaring" not in language_services.provider_names()
    assert "declaring" not in language_services.get_conf("providers", {})


def test_formatting_policies_select_formatting_provider(
    language_services, restore_policies, qtbot
):
    # Black formats by default
    policies = CONF.get_default("language_services", "request_policies")
    assert preferred_formatter(policies) == "black"
    assert policies["range_formatting"]["providers"] == ["black"]

    for Provider in (FormatterA, FormatterB):
        language_services.register_provider(Provider)
        qtbot.waitUntil(
            lambda: language_services.is_provider_started(Provider.NAME)
        )
    assert language_services.formatters() == [
        ("formatter_a", "formatter_a"),
        ("Formatter B", "formatter_b"),
    ]

    # A disabled provider cannot be chosen
    language_services.set_conf(("providers", "formatter_b", "enable"), False)
    assert language_services.formatters() == [("formatter_a", "formatter_a")]
    language_services.set_conf(("providers", "formatter_b", "enable"), True)

    run(
        language_services.services_api.open_document,
        lsp.DidOpenTextDocumentParams(
            text_document=lsp.TextDocumentItem(
                uri=URI, language_id="python", version=1, text="x\n"
            )
        ),
    )
    options = lsp.FormattingOptions(tab_size=4, insert_spaces=True)
    formatting = lsp.DocumentFormattingParams(
        text_document=lsp.TextDocumentIdentifier(URI), options=options
    )
    range_formatting = lsp.DocumentRangeFormattingParams(
        text_document=lsp.TextDocumentIdentifier(URI),
        range=lsp.Range(lsp.Position(0, 0), lsp.Position(1, 0)),
        options=options,
    )

    def answering():
        edits = run(language_services.services_api.formatting, formatting)
        range_edits = run(
            language_services.services_api.range_formatting, range_formatting
        )
        return (
            None if edits is None else edits[0].new_text,
            None if range_edits is None else range_edits[0].new_text,
        )

    def prefer(name):
        policies = CONF.get("language_services", "request_policies")
        CONF.set(
            "language_services",
            "request_policies",
            with_formatter(policies, name),
        )

    # No provider of the default formatter is registered here, so the
    # highest priority one answers
    assert answering() == ("formatter_a", "formatter_a")

    # Other policy fields survive a formatter change
    CONF.set(
        "language_services",
        "request_policies",
        {"formatting": {"enabled": True, "providers": [], "timeout_ms": 1234}},
    )
    prefer("formatter_b")
    assert answering() == ("formatter_b", "formatter_b")
    policies = CONF.get("language_services", "request_policies")
    assert policies["formatting"]["timeout_ms"] == 1234
    assert preferred_formatter(policies) == "formatter_b"

    prefer("formatter_a")
    assert answering() == ("formatter_a", "formatter_a")

    prefer(None)
    policies = CONF.get("language_services", "request_policies")
    assert preferred_formatter(policies) is None

    run(
        language_services.services_api.close_document,
        lsp.DidCloseTextDocumentParams(lsp.TextDocumentIdentifier(URI)),
    )
    for Provider in (FormatterA, FormatterB):
        language_services.unregister_provider(Provider.NAME)


def test_formatters_need_python_formatting_capability(
    language_services, qtbot
):
    providers = (FormatterA, HoverOnly, UnknownCapabilities)
    for Provider in providers:
        language_services.register_provider(Provider)
        qtbot.waitUntil(
            lambda: language_services.is_provider_started(Provider.NAME)
        )

    try:
        assert language_services.formatters() == [
            ("formatter_a", "formatter_a")
        ]
    finally:
        for Provider in providers:
            language_services.unregister_provider(Provider.NAME)
