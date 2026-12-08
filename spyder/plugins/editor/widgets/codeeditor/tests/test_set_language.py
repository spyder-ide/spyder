# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for CodeEditor.set_language resolving languages via the registry."""

import pytest

from spyder.plugins.languageservices.api.languages import Language
from spyder.api.highlighting.session import IPYTHON


@pytest.fixture
def restore_language_registry():
    """Undo any ``Language.register`` done during the test."""
    before = set(Language._member_map_)
    yield

    added = [
        name for name in list(Language._member_map_) if name not in before
    ]

    for name in added:
        member = Language._member_map_.pop(name)
        Language._member_names_.remove(name)
        Language._value2member_map_.pop(member.value, None)
        type.__delattr__(Language, name)

    if added:
        try:
            type.__delattr__(Language, "_Language__index_cache")
        except AttributeError:
            pass


@pytest.mark.parametrize(
    "given, language, language_id, comment_string",
    [
        ("py", "Python", "python", "#"),
        ("Python", "Python", "python", "#"),
        ("python", "Python", "python", "#"),
        ("c", "Cpp", "cpp", "//"),
        ("Cpp", "Cpp", "cpp", "//"),
        ("f90", "Fortran", "fortran", "!"),
        ("md", "Markdown", "markdown", "#"),
    ],
)
def test_set_language_resolves_highlighted_languages(
    codeeditor, given, language, language_id, comment_string
):
    editor = codeeditor
    editor.set_language(given)
    assert editor.supported_language
    assert editor.language == language
    assert editor.highlighter.language_id == language_id
    assert editor.comment_string == comment_string


def test_ipython_reports_python(codeeditor):
    editor = codeeditor
    editor.set_language("ipy")
    assert editor.supported_language
    assert editor.language == "Python"
    assert editor.highlighter.language_id == IPYTHON
    assert editor.is_ipython()
    assert not editor.is_python()


def test_python_enables_cells(codeeditor):
    editor = codeeditor
    editor.supported_cell_language = False
    editor.set_language("py")
    assert editor.supported_cell_language


def test_cython_is_highlighted_without_cells(codeeditor):
    editor = codeeditor
    editor.supported_cell_language = False
    editor.set_language("pyx")
    assert editor.supported_language
    assert editor.language == "Cython"
    assert not editor.supported_cell_language


def test_language_without_comment_string_keeps_registry_name(codeeditor):
    # JSON is in the registry but the editor has no comment string for it.
    editor = codeeditor
    editor.set_language("json")
    assert not editor.supported_language
    assert editor.language == "JSON"
    assert editor.highlighter.language_id == "json"
    assert editor.is_json()


@pytest.mark.parametrize(
    "filename, language",
    [
        ("page.tsx", "TypeScript"),
        ("main.ts", "TypeScript"),
        ("widget.jsx", "JavaScript"),
        ("index.js", "JavaScript"),
    ],
)
def test_language_is_the_registry_name(codeeditor, filename, language):
    # Language services look languages up by the registry name.
    editor = codeeditor
    ext = filename.rsplit(".", 1)[1]
    editor.set_language(ext, filename)
    assert not editor.supported_language
    assert editor.language == language
    assert editor.highlighter.language_id == language.lower()


def test_file_extension_selects_a_grammar_for_unknown_languages(codeeditor):
    editor = codeeditor
    editor.set_language("toml", "pyproject.toml")
    assert editor.language == "Text"
    assert editor.highlighter.language_id == "toml"

    editor.set_language("ipynb", "notebook.ipynb")
    assert editor.is_json()


def test_unknown_language_is_text(codeeditor):
    editor = codeeditor
    editor.set_language("not-a-language")
    assert not editor.supported_language
    assert editor.language == "Text"


def test_dynamically_registered_language(
    codeeditor, restore_language_registry
):
    member = Language.register("ZZ Test Lang", ("zzq",), "zztest")
    assert Language.find(extension="zzq") is member

    editor = codeeditor
    editor.set_language("zzq")
    # There is no grammar for a registered language, so the editor shows
    # plain text rather than failing on the unknown member.
    assert not editor.supported_language
    assert editor.highlighter.language_id == "zztest"
    assert editor.highlighter.get_snapshot() is None
