# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the pyrefly provider, against a real ``pyrefly lsp``."""

import asyncio
import sys

from lsprotocol import types as lsp
import pytest

from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.api.provider import ProviderStatus
from spyder.plugins.languageservices.api.uri import path_as_uri
from spyder.plugins.languageservices.providers.pyrefly.config import (
    generate_pyrefly_config,
)
from spyder.plugins.languageservices.providers.pyrefly.provider import (
    PyreflyProvider,
    _collapse_overloads,
    _remove_repeated_name,
)
from spyder.plugins.languageservices.services import LanguageServicesAPI
from spyder.utils.test import wait_until


pytestmark = pytest.mark.order(3)


def test_generate_pyrefly_config():
    values = {
        ("pythonpath_manager", "spyder_pythonpath"): ["/extra"],
        (None, "type_checking_mode"): "strict",
        ("language_services", "enable_code_snippets"): False,
    }

    def get_conf(option, default=None, section=None):
        return values.get((section, option), default)

    config = generate_pyrefly_config(get_conf, "/env/bin/python")
    assert config.stdio and config.args == "lsp"
    assert config.languages == ("python",)
    assert config.configurations == {
        "python": {
            "pythonPath": "/env/bin/python",
            "analysis": {"completeFunctionParens": False},
            "pyrefly": {
                "extraSearchPaths": ["/extra"],
                "typeCheckingMode": "strict",
            },
        }
    }

    default = generate_pyrefly_config(lambda o, d=None, section=None: d, "/py")
    assert default.configurations["python"]["analysis"] == {
        "completeFunctionParens": True
    }
    assert default.configurations["python"]["pyrefly"] == {
        "extraSearchPaths": [],
        "typeCheckingMode": "auto",
    }


def test_collapse_overloads():
    markdown = (
        "```python\n(function) f: \n@overload\n"
        "def f[T: (str, bytes)](\n"
        "    top      : T,\n"
        "    separator: str          = 'a  : (  b',\n"
        "    callback : ((\n    str,\n    int\n) -> int) | None = None,\n"
        "    /\n"
        ") -> T: ...\n"
        "def f(a: int) -> int: ...\n"
        "%s"
        "```\n---\nThe docstring.\n\ndef f(  a ): pass"
    )
    collapsed = (
        "```python\n(function) f: def f[T: (str, bytes)](top: T, "
        "separator: str = 'a  : (  b', "
        "callback: ((str, int) -> int) | None = None, /) -> T: ...\n"
        "# +%s\n"
        "```\n---\nThe docstring.\n\ndef f(  a ): pass"
    )
    assert _collapse_overloads(markdown % "") == collapsed % "1 overload"
    assert (
        _collapse_overloads(markdown % "def f(\n    b: str\n) -> str: ...\n")
        == collapsed % "2 overloads"
    )

    single = "```python\n(function) f: def f(\n    a : int\n) -> int: ...\n```"
    assert _collapse_overloads(single) == single


@pytest.mark.parametrize(
    "definition, expected",
    [
        (
            "(method) f: def f(self: A) -> B: ...",
            "(method) def f(self: A) -> B: ...",
        ),
        (
            "(function) f: def f[T: (str, bytes)](\n    a: T\n) -> T: ...",
            "(function) def f[T: (str, bytes)](\n    a: T\n) -> T: ...",
        ),
        (
            "(function) f: async def f() -> None: ...",
            "(function) async def f() -> None: ...",
        ),
        # The name in front is not the one of the function.
        (
            "(class) partial: def __new__(a: int) -> partial: ...",
            "(class) partial: def __new__(a: int) -> partial: ...",
        ),
        (
            "(function) f: def f2() -> None: ...",
            "(function) f: def f2() -> None: ...",
        ),
        ("(variable) x: Foo", "(variable) x: Foo"),
    ],
)
def test_remove_repeated_name(definition, expected):
    markdown = "```python\n%s\n```\n---\n(method) f: def f(self)"
    assert _remove_repeated_name(markdown % definition) == markdown % expected


def test_pyrefly_hover_of_overloaded_method(tmp_path):
    api = LanguageServicesAPI()
    provider = api.register_provider(PyreflyProvider)
    uri = path_as_uri(str(tmp_path / "test.py"))

    async def scenario():
        await api.start_provider(provider.NAME)
        await api.start_language(Language.PYTHON)
        await api.open_document(
            lsp.DidOpenTextDocumentParams(
                text_document=lsp.TextDocumentItem(
                    uri=uri,
                    language_id="python",
                    version=1,
                    text='x = "".format',
                )
            )
        )
        hover = await api.hover(
            lsp.HoverParams(
                text_document=lsp.TextDocumentIdentifier(uri),
                position=lsp.Position(0, 9),
            )
        )
        await api.stop_provider(provider.NAME)
        return hover.contents.value.splitlines()

    lines = asyncio.run(scenario())
    assert lines[0] == "```python"
    assert lines[1].startswith("(method) def format(self: ")
    assert lines[1].endswith(": ...")
    assert lines[2:5] == ["# +1 overload", "```", "---"]
    assert lines[5].startswith("S.format(*args, **kwargs) -> str")


def test_pyrefly_serves_python(tmp_path):
    api = LanguageServicesAPI()
    provider = api.register_provider(PyreflyProvider)
    diagnostics = []
    api.sig_diagnostics.connect(diagnostics.append)
    uri = path_as_uri(str(tmp_path / "test.py"))

    def ident():
        return lsp.TextDocumentIdentifier(uri)

    async def scenario():
        await api.start_provider(provider.NAME)
        await api.start_language(Language.PYTHON)
        assert provider.server_status("pyrefly") is ProviderStatus.READY
        assert provider.get_server_configs()[0].configurations["python"][
            "pythonPath"
        ] == sys.executable

        capabilities = api.capabilities(Language.PYTHON)
        assert capabilities.completion_provider is not None
        assert capabilities.hover_provider
        assert capabilities.document_symbol_provider

        await api.open_document(
            lsp.DidOpenTextDocumentParams(
                text_document=lsp.TextDocumentItem(
                    uri=uri,
                    language_id="python",
                    version=1,
                    text="import os\nos.walk(top='.')\nx: int = 'a'\ny = o",
                )
            )
        )
        result = await api.completion(
            lsp.CompletionParams(
                text_document=ident(), position=lsp.Position(3, 5)
            )
        )
        items = result.items
        labels = [item.label for item in items]
        assert "os" in labels
        assert items[0].data["provider"] == provider.NAME
        assert all(item.insert_text or item.text_edit for item in items)

        hover = await api.hover(
            lsp.HoverParams(text_document=ident(), position=lsp.Position(1, 4))
        )
        assert isinstance(hover.contents, lsp.MarkupContent)
        assert hover.contents.kind == lsp.MarkupKind.Markdown
        assert hover.contents.value.startswith(
            "```python\n(function) def walk["
        )
        assert "Directory tree generator." in hover.contents.value

        # The signature of walk names types, which pyrefly links to at the
        # end of the hover.
        assert "\n\nGo to [" in hover.contents.value

        signature = await api.signature_help(
            lsp.SignatureHelpParams(
                text_document=ident(), position=lsp.Position(1, 8)
            )
        )
        assert signature.signatures and "walk" in signature.signatures[0].label

        doc = signature.signatures[0].documentation
        assert isinstance(doc, lsp.MarkupContent)
        assert doc.kind == lsp.MarkupKind.Markdown

        location = await api.definition(
            lsp.DefinitionParams(
                text_document=ident(), position=lsp.Position(1, 4)
            )
        )
        assert location and "os.py" in location[0].uri

        # Loose files get the automatic mode, which reports names but not
        # the assignment type error.
        await wait_until(
            lambda: any(
                d.code == "unknown-name"
                for params in diagnostics
                for d in params.diagnostics
            )
        )
        assert diagnostics[-1].diagnostics[0].source == "Pyrefly"

        # Interpreter changes travel through the configuration, without a
        # restart of the server.
        connection = provider._servers["pyrefly"].connection
        await provider.on_interpreter_changed("/other/python")
        assert provider._servers["pyrefly"].connection is connection
        assert (
            connection.configurations["python"]["pythonPath"]
            == "/other/python"
        )

        await api.stop_provider(provider.NAME)
        assert provider.server_status("pyrefly") is ProviderStatus.STOPPED

    asyncio.run(scenario())


def test_pyrefly_completes_calls_with_code_snippets(tmp_path):
    """Callables complete as an empty call while code snippets are enabled."""
    api = LanguageServicesAPI()
    provider = api.register_provider(PyreflyProvider)
    uri = path_as_uri(str(tmp_path / "test.py"))
    enabled = provider.get_conf(
        "enable_code_snippets", section="language_services"
    )

    def set_code_snippets(state):
        provider.set_conf(
            "enable_code_snippets", state, section="language_services"
        )

    async def wait_for_insert_text(expected):
        # A change of the option reaches the server asynchronously.
        for _ in range(200):
            result = await api.completion(
                lsp.CompletionParams(
                    text_document=lsp.TextDocumentIdentifier(uri),
                    position=lsp.Position(1, 7),
                )
            )
            items = result.items
            insert_text = next(
                i.insert_text for i in items if i.label == "getcwd"
            )
            if insert_text == expected:
                return

            await asyncio.sleep(0.05)

        raise TimeoutError(f"getcwd completes as {insert_text!r}")

    async def scenario():
        set_code_snippets(True)
        await api.start_provider(provider.NAME)
        await api.start_language(Language.PYTHON)
        await api.open_document(
            lsp.DidOpenTextDocumentParams(
                text_document=lsp.TextDocumentItem(
                    uri=uri,
                    language_id="python",
                    version=1,
                    text="import os\nos.getc",
                )
            )
        )
        await wait_for_insert_text("getcwd($0)")

        set_code_snippets(False)
        await wait_for_insert_text("getcwd")
        await api.stop_provider(provider.NAME)

    try:
        asyncio.run(scenario())
    finally:
        set_code_snippets(enabled)


if __name__ == "__main__":
    pytest.main()
