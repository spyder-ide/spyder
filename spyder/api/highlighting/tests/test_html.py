# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for code colored as HTML."""

# Standard library imports
import threading

# Third party imports
from qtpy.QtGui import QTextDocument

# Local imports
from spyder.api.highlighting import html as syntax_html
from spyder.api.highlighting.html import code_to_html
from spyder.api.highlighting.session import SYNTAX_EXECUTOR


SCHEME = {
    key: (f"#0000{index:02x}", key == "definition", key == "string")
    for index, key in enumerate(syntax_html.SCHEME_KEYS)
}


def color(key):
    return SCHEME[key][0]


def test_tokens_become_styled_spans():
    result = code_to_html("def f():\n    return 1", "python", SCHEME)
    first, second = result.split("\n")
    assert first.startswith(
        f'<span style="color:{color("keyword")}">def</span> '
        f'<span style="color:{color("definition")};font-weight:bold">f</span>'
    )
    assert second.startswith("    <span")
    assert f'<span style="color:{color("number")}">1</span>' in second


def test_text_is_escaped_and_keeps_its_characters(qapp):
    code = "x = '<b>' + \"\U0001d4b3&\" # <i>\ny < z"
    result = code_to_html(code, "python", SCHEME)
    assert "<b>" not in result and "<i>" not in result
    assert (
        f'<span style="color:{color("string")};font-style:italic">'
        "&quot;\U0001d4b3&amp;&quot;</span>"
    ) in result

    # The text that a rich text widget shows is the code.
    document = QTextDocument()
    document.setHtml(f"<pre>{result}</pre>")
    assert document.toPlainText() == code


def test_names_of_languages():
    python = code_to_html("x = 1", "python", SCHEME)
    assert python == code_to_html("x = 1", " Py ", SCHEME)
    assert "<span" in code_to_html("%timeit 1", "ipython", SCHEME)
    assert "<span" in code_to_html("ls -l | wc", "sh", SCHEME)
    assert code_to_html("x = 1", "no such language", SCHEME) is None


def test_transcript_colors_only_the_code_after_the_prompts(qapp):
    transcript = (
        ">>> for i in x:\n"
        "...     print(i)\n"
        "...\n"
        "1 < 2\n"
        "...\n"
        ">>> y = 3"
    )
    lines = code_to_html(transcript, "python", SCHEME).split("\n")
    keyword = f'<span style="color:{color("keyword")}">'
    assert lines[0].startswith(f"&gt;&gt;&gt; {keyword}for</span>")
    assert lines[1].startswith("...     <span")
    # Output has no colors, even when it looks like a continuation.
    assert lines[2:5] == ["...", "1 &lt; 2", "..."]
    assert f'<span style="color:{color("number")}">3</span>' in lines[5]

    document = QTextDocument()
    document.setHtml(f"<pre>{chr(10).join(lines)}</pre>")
    assert document.toPlainText() == transcript

    # A name of the transcript language gives the same result.
    assert code_to_html(transcript, "pycon", SCHEME) == "\n".join(lines)


def test_strict_leaves_code_with_syntax_errors_uncolored():
    assert code_to_html("x = 1", "python", SCHEME, strict=True) is not None
    output = "array([1, 2]) is not for (x"
    assert code_to_html(output, "python", SCHEME) is not None
    assert code_to_html(output, "python", SCHEME, strict=True) is None
    transcript = ">>> x = (1\n2"
    assert code_to_html(transcript, "python", SCHEME, strict=True) is None


def test_busy_syntax_thread_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(syntax_html, "WAIT_TIMEOUT", 0.01)
    release = threading.Event()
    for _ in range(SYNTAX_EXECUTOR._max_workers):
        SYNTAX_EXECUTOR.submit(release.wait)
    try:
        assert code_to_html("x = 1", "python", SCHEME) is None
    finally:
        release.set()

    monkeypatch.undo()
    assert code_to_html("x = 1", "python", SCHEME) is not None
