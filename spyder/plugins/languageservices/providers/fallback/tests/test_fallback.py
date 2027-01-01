# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the fallback provider."""

import asyncio
import json
import os.path as osp

from lsprotocol import types as lsp
import pytest

from spyder.plugins.languageservices.api.languages import Language
from spyder.plugins.languageservices.providers.fallback import tokenizer
from spyder.plugins.languageservices.providers.fallback.provider import (
    FallbackProvider,
    TokenIndex,
)
from spyder.plugins.languageservices.providers.fallback.tokenizer import (
    get_words,
    is_prefix_valid,
)
from spyder.plugins.languageservices.services import LanguageServicesAPI
from spyder.utils.test import FakeLanguageServices


DATA_PATH = osp.join(osp.dirname(osp.abspath(__file__)), "data")
TOKENS_FILE = osp.join(DATA_PATH, "tokens.json")

# Extension -> Pygments lexer name of the sample files
EXTENSION_MAP = {
    "c": "C",
    "cpp": "C++",
    "css": "CSS",
    "erl": "Erlang",
    "ex": "Elixir",
    "html": "HTML",
    "java": "Java",
    "jl": "Julia",
    "md": "Markdown",
    "py": "Python",
    "R": "R",
}

TEST_FILE = """
# This is a test file
a = 2
"""


@pytest.fixture
def expected_tokens():
    with open(TOKENS_FILE) as f:
        return json.load(f)


def test_get_words():
    tokens = get_words("foo bar123 baz car456", 5, "python")
    assert set(tokens) == {"foo", "baz", "car456"}


@pytest.mark.parametrize("ext", list(EXTENSION_MAP))
def test_tokenize(expected_tokens, ext):
    filename = f"example.{ext}"
    with open(osp.join(DATA_PATH, filename)) as f:
        contents = f.read()
    index = TokenIndex(contents, EXTENSION_MAP[ext])
    tokens = {
        item.insert_text for item in index.completions(len(contents), "")
    }
    assert set(expected_tokens[filename]) <= tokens


def test_completions_build_items_only_for_matching_words(monkeypatch):
    built = []
    item_class = lsp.CompletionItem

    def record_item(*args, **kwargs):
        item = item_class(*args, **kwargs)
        built.append(item)
        return item

    monkeypatch.setattr(lsp, "CompletionItem", record_item)
    text = "quux beta Quuxes gamma quux delta\nqu"
    index = TokenIndex(text, "python")

    items = index.completions(len(text), "qu")

    labels = [item.label for item in items]
    assert labels[-2:] == ["quux", "Quuxes"]
    assert all("qu" in label.lower() for label in labels)
    assert built == items


def did_open(uri, text):
    return lsp.DidOpenTextDocumentParams(
        text_document=lsp.TextDocumentItem(
            uri=uri, language_id="python", version=1, text=text
        )
    )


def completion_at(uri, line, character):
    return lsp.CompletionParams(
        text_document=lsp.TextDocumentIdentifier(uri),
        position=lsp.Position(line, character),
    )


def test_provider_completes_the_words_of_a_document():
    uri = "file:///test.py"
    plugin = FakeLanguageServices({uri: TEST_FILE})
    api = LanguageServicesAPI(plugin=plugin)
    provider = api.register_provider(FallbackProvider)

    async def scenario():
        await api.start_provider("fallback")
        assert provider.supported_languages() == frozenset(Language)
        await api.open_document(did_open(uri, TEST_FILE))

        # After "a = " there is no word under the cursor: every token
        items = (await api.completion(completion_at(uri, 2, 4))).items
        labels = {item.label for item in items}
        assert "args" not in labels
        assert "file" in labels  # word from the comment

        new_text = "\ndef func(args):\n    pass\n"
        plugin.document_reader.texts[uri] += new_text
        await api.change_document(
            lsp.DidChangeTextDocumentParams(
                text_document=lsp.VersionedTextDocumentIdentifier(
                    uri=uri, version=2
                ),
                content_changes=[
                    lsp.TextDocumentContentChangePartial(
                        range=lsp.Range(
                            lsp.Position(3, 0), lsp.Position(3, 0)
                        ),
                        text=new_text,
                    )
                ],
            )
        )

        items = (await api.completion(completion_at(uri, 6, 0))).items
        assert "args" in {item.label for item in items}
        assert all(item.data["provider"] == "fallback" for item in items)

        # Only words containing the word under the cursor are returned
        result = await api.completion(completion_at(uri, 2, 1))
        assert result is None or all(
            "a" in i.label.lower() for i in result.items
        )

        await api.close_document(
            lsp.DidCloseTextDocumentParams(lsp.TextDocumentIdentifier(uri))
        )
        del plugin.document_reader.texts[uri]
        assert await provider.completion(completion_at(uri, 2, 4)) is None

    asyncio.run(scenario())


def test_provider_finds_the_word_after_an_astral_character():
    uri = "file:///astral.py"
    text = "foobar = 1\nfoxtrot = 2\ns = '😀'; foo)\n"
    api = LanguageServicesAPI(plugin=FakeLanguageServices({uri: text}))
    api.register_provider(FallbackProvider)

    async def scenario():
        await api.start_provider("fallback")
        await api.open_document(did_open(uri, text))
        # "😀" takes two UTF-16 units, so "foo" ends at character 13.
        return (await api.completion(completion_at(uri, 2, 13))).items

    assert {item.label for item in asyncio.run(scenario())} == {"foobar"}


class CountingRegex:
    """Regex that counts the words that it gives one by one."""

    def __init__(self, regex):
        self.regex = regex
        self.count = 0

    def finditer(self, *args):
        for match in self.regex.finditer(*args):
            self.count += 1
            yield match


def test_prefix_check_reads_only_the_line_of_the_offset(monkeypatch):
    regex = CountingRegex(tokenizer.all_regex)
    monkeypatch.setattr(tokenizer, "all_regex", regex)
    line = "one two three\n"
    text = line * 1000
    offset = len(line) * 500 + len("one two")

    assert is_prefix_valid(text, offset, "python")
    assert regex.count == 2


@pytest.mark.parametrize(
    "text, valid",
    [
        # One letter per offset, from zero to one past the end.
        ("ab c.\n", "fttttftf"),
        ("x", "ftf"),
        ("a. bc", "ffftttf"),
        ("ñu é", "fttttf"),
        ("ab 😀 cd", "ftttftttf"),
        ("ab;c\n\nde", "fttffttttf"),
    ],
)
def test_prefix_is_valid_in_a_word_or_after_a_space(text, valid):
    assert "".join(
        "ft"[is_prefix_valid(text, offset, "python")]
        for offset in range(len(valid))
    ) == valid


def test_words_leave_out_the_one_at_the_offset(monkeypatch):
    monkeypatch.setattr(tokenizer, "WORDS_CHUNK_SIZE", 4)
    text = "foo bar\nbar año\r\n日本語 foo-bar\n"

    words = ["foo", "bar", "bar", "año", "日本語", "foo", "bar"]
    assert get_words(text) == words
    assert get_words(text, len("foo b"), "python") == ["foo"] + words[2:]
    assert get_words(text, len(text), "python") == words
    assert get_words(text, 0, "css") == words[1:5] + ["foo-bar"]


@pytest.mark.parametrize("comment", ["# ascii", "# año"])
def test_completions_after_a_comment(comment):
    uri = "file:///test.py"
    text = f"{comment}\nvalue = 1\r\nvalue_2 = va"
    plugin = FakeLanguageServices({uri: text})
    provider = FallbackProvider(plugin)

    labels = [
        item.label
        for item in asyncio.run(provider.completion(completion_at(uri, 2, 12)))
        if item.kind == lsp.CompletionItemKind.Text
    ]
    assert labels == ["value", "value_2"]
