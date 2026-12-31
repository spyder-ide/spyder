# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for spyder.utils.markdown."""

from types import SimpleNamespace

import pytest
from qtpy.QtCore import QUrl

from spyder.api.highlighting.html import WAIT_TIMEOUT
from spyder.utils import markdown
from spyder.utils.markdown import (
    extract_docstring_from_markdown,
    extract_markdown_prose,
    get_source_position,
    markdown_to_html,
    markdown_to_plaintext,
    markdown_to_tooltip_html,
    remove_file_links,
)
from spyder.utils.palette import SpyderPalette
from spyder.utils.theme_manager import THEME_MANAGER


HOVER_MD = (
    "```python\n"
    "def foo(x: int) -> str\n"
    "```\n"
    "\n"
    "---\n"
    "\n"
    "Does **something** with `x`."
)


def test_tooltip_html_hover(qapp):
    html = markdown_to_tooltip_html(HOVER_MD)

    # Single line of HTML: the tooltip pipeline turns newlines into <br>.
    assert "\n" not in html

    # No markdown syntax left.
    assert "```" not in html
    assert "**" not in html

    # Code block is highlighted with inline styles.
    assert html.startswith("<pre ")
    assert "<span style=" in html

    # Emphasis and inline code are rendered with Qt-supported tags.
    assert "<strong>something</strong>" in html
    assert "<tt>x</tt>" in html
    assert "<code>" not in html


def test_tooltip_html_multiline_code_block(qapp):
    html = markdown_to_tooltip_html("```python\nif x:\n    y = 1\n```")

    # Line breaks and indentation inside code blocks are preserved.
    assert "<br>" in html
    assert "&nbsp;" in html


def test_code_block_uses_editor_color_scheme(qapp):
    scheme = THEME_MANAGER.get_color_scheme("spyder")
    keyword_color = scheme["keyword"][0]
    definition_color = scheme["definition"][0]

    html = markdown_to_tooltip_html("```python\ndef foo():\n    pass\n```")

    # `def` (keyword) and `foo` (definition) carry the editor scheme colors.
    assert keyword_color.lower() in html.lower()
    assert definition_color.lower() in html.lower()


def test_tooltip_html_unknown_language(qapp):
    html = markdown_to_tooltip_html("```not-a-language\nsome code\n```")
    assert "some code" in html
    assert "```" not in html


def test_tooltip_html_truncation(qapp):
    lines = ["```python"] + [f"line_{i} = {i}" for i in range(20)]
    html = markdown_to_tooltip_html("\n".join(lines), max_lines=5)

    assert "..." in html
    assert "line_4" in html
    assert "line_5" not in html

    # The fence cut open by the truncation is closed again, so the result
    # still contains exactly one well-formed code block.
    assert html.count("<pre ") == 1
    assert html.count("</pre>") == 1


def test_tooltip_html_truncation_counts_lines_of_content(qapp):
    # Fences, the thematic break and blank lines take no line of a tooltip.
    markdown = (
        "```python\ndef foo(\n    x\n)\n```\n---\n"
        "first  \n  \nsecond  \nthird  \n"
    )
    html = markdown_to_tooltip_html(markdown, max_lines=5)
    assert "first" in html and "second" in html
    assert "third" not in html
    assert "..." in html

    assert "..." not in markdown_to_tooltip_html(markdown, max_lines=6)


@pytest.mark.parametrize(
    "source, max_lines, lost",
    [
        # A fence in a list item is closed with its indentation.
        ("- item\n  ```\n  one\n  two\n  three\n  ```\n\nend", 3, "three"),
        # A line that starts with inline code opens no fence.
        ("```x``` one\ntwo\nthree", 2, "three"),
        # Three marks do not close a fence of four.
        ("````\none\n```\ntwo\nthree\n````\nend", 3, "three"),
        # A fence that would stay empty is left out.
        ("one\ntwo\n```\nthree\n```", 2, "three"),
        # A thematic break in code is a line of content.
        ("```\none\n---\nthree\n```", 2, "three"),
    ],
)
def test_tooltip_html_truncation_follows_code_fences(
    qapp, source, max_lines, lost
):
    html = markdown_to_tooltip_html(source, max_lines=max_lines)

    # The ellipsis is text after the code, which holds no empty block.
    assert html.count("<pre") == html.count("</pre>")
    assert "..." not in "".join(markdown._PRE_BLOCK_RE.findall(html))
    assert "..." in html and lost not in html
    assert "></pre>" not in html


def test_tooltip_html_code_block_style(qapp):
    markdown = "```python\nx = 1\n```"

    # Long lines of code wrap at the width of the tooltip.
    assert "white-space:pre-wrap" in markdown_to_tooltip_html(markdown)

    # Qt gives <pre> its own font, so the font of the code is set on it.
    html = markdown_to_tooltip_html(markdown, code_font="Some Mono")
    assert html.startswith("<pre ")
    assert "font-family:'Some Mono'" in html.split(">")[0]


def test_tooltip_html_headings_keep_the_text_size(qapp):
    html = markdown_to_tooltip_html("# Title\n\nParameters\n----------\ntext")
    assert "<h1>" not in html and "<h2>" not in html
    assert "<b>Title</b>" in html
    assert "<b>Parameters</b>" in html


def test_tooltip_html_link_color(qapp):
    html = markdown_to_tooltip_html("[f](file:///t.py#L1,1)\n\n`<a href=`")
    color = f"color:{SpyderPalette.TIP_TITLE_COLOR}"
    assert f'<a style="{color}" href="file:///t.py#L1,1">f</a>' in html
    assert "<tt>&lt;a href=</tt>" in html


# Pyrefly does not encode the parentheses and brackets of a path.
@pytest.mark.parametrize("path", ["/tmp/t.py", "/tmp/My%20(dir)%20[x]/t.py"])
def test_links_to_types(qapp, path):
    """The links after a docstring are shown in tooltips but not in Help."""
    hover = "```python\n(variable) x: Foo\n```\n---\none  \ntwo  \nthree"
    footer = f"Go to [Foo](file://{path}#L8,7) | [int](file:///b.pyi#L4,7)"
    markdown = f"{hover}\n\n{footer}"

    # They don't count as lines of content.
    for max_lines in (2, 4, None):
        html = markdown_to_tooltip_html(markdown, max_lines=max_lines)
        assert ("..." in html) == ("three" not in html) == (max_lines == 2)
        assert ">Foo</a> | <a" in html
        assert html.endswith(">int</a></p>")

    assert extract_docstring_from_markdown(markdown) == (
        "(variable) x: Foo\n\none\ntwo\nthree"
    )
    assert extract_docstring_from_markdown(
        f"```python\n(variable) x: Foo\n```\n\n{footer}"
    ) == "(variable) x: Foo"

    # A docstring can end with its own links.
    docstring = "Go to [the docs](https://example.org)"
    assert "example.org" in extract_docstring_from_markdown(docstring)


def test_plaintext(qapp):
    plain = markdown_to_plaintext(HOVER_MD)
    assert "def foo(x: int) -> str" in plain
    assert "Does something with x." in plain
    assert "```" not in plain
    assert "**" not in plain


def test_extract_markdown_prose():
    # A signature-only hover has no prose.
    assert extract_markdown_prose("```python\ntest()\n```\n") == ""
    assert extract_markdown_prose("~~~python\ntest()\n~~~\n") == ""

    # A thematic break is one line.
    assert extract_markdown_prose("a\n\n-\n-\n-") == "a\n\n-\n-\n-"

    # Fences, thematic breaks and escapes are removed from the prose.
    assert extract_markdown_prose(HOVER_MD) == "Does **something** with `x`."

    # pylsp escapes markdown punctuation in docstrings.
    prose = extract_markdown_prose(
        "```python\nint(x=0)\n```\n\n\nreturn x.\\_\\_int\\_\\_()."
    )
    assert prose == "return x.__int__()."


def test_extract_docstring_from_markdown():
    # What pyrefly sends for a function with a numpydoc docstring.
    markdown = (
        "```python\n(function) walk: def walk(\n    top: str\n) -> Iterator\n"
        "```\n---\n"
        "Directory tree generator.  \n  \n"
        "Parameters  \n----------  \ntop : str  \n"
        "&nbsp;&nbsp;&nbsp;&nbsp;Where to start, e.g. \\_private.  \n  \n"
        "Examples  \n--------  \n"
        "```python  \n>>> walk('a\\_b')  \n```  \n['a\\_b']  \n"
    )
    assert extract_docstring_from_markdown(markdown) == (
        "(function) walk: def walk(\n    top: str\n) -> Iterator\n\n"
        "Directory tree generator.\n\n"
        # The underline of a section is not taken for a thematic break.
        "Parameters\n----------\ntop : str\n"
        "    Where to start, e.g. _private.\n\n"
        # The doctest stays next to its output, and code keeps its
        # backslashes.
        "Examples\n--------\n>>> walk('a\\_b')\n['a_b']"
    )
    assert extract_docstring_from_markdown("plain") == "plain"


def test_extract_docstring_turns_links_into_rest():
    """Help renders the docstring with Sphinx, which needs reST links."""
    # Pyrefly does not encode the parentheses and brackets of a path.
    url = "file:///tmp/My%20(dir)%20[x]/t.py#L14,9"
    markdown = (
        "```python\n(class) Foo: type[Foo]\n```\n---\n"
        f"With [register]({url}). Also [\\_priv]({url})s, `Foo` and [Foo].  \n"
        "[docs](https://example.org/a_(b)_)  \n"
        f"```python  \n>>> x = [Foo](1)  # [register]({url})  \n```  \n"
    )
    docstring = extract_docstring_from_markdown(markdown)
    assert docstring == (
        "(class) Foo: type[Foo]\n\n"
        f"With `register <{url}>`__. Also `_priv <{url}>`__\\ s, "
        "`Foo` and [Foo].\n"
        "`docs <https://example.org/a_(b)\\_>`__\n"
        ">>> x = [Foo](1)  # register"
    )

    # The text of Help without rich text shows the names only.
    assert remove_file_links(docstring) == (
        "(class) Foo: type[Foo]\n\n"
        "With register. Also _privs, `Foo` and [Foo].\n"
        "`docs <https://example.org/a_(b)\\_>`__\n"
        ">>> x = [Foo](1)  # register"
    )


def test_html_render(qapp):
    html = markdown_to_html(HOVER_MD)

    # Standard HTML for a web view: code block structure and newlines kept.
    assert '<pre><code class="language-python">' in html
    assert "<strong>something</strong>" in html
    assert "```" not in html


def test_links(qapp):
    # Language servers link to local files.
    html = markdown_to_html("[x](file:///home/x/y.ts#L328%2C5)")
    assert '<a href="file:///home/x/y.ts#L328%2C5">x</a>' in html

    # Dangerous protocols never become anchors.
    assert "<a href=" not in markdown_to_html("[x](javascript:alert(1))")


def test_images_of_local_files_are_not_loaded(qapp):
    for renderer in (markdown_to_html, markdown_to_tooltip_html):
        html = renderer("![a *b*](file:///dev/zero) ![c](https://x.org/c.png)")
        assert "file:" not in html and "a b" in html
        assert html.count("<img") == 1


@pytest.mark.parametrize("fragment", ["L328,5", "L328%2C5"])
def test_source_position_of_a_link(fragment):
    url = QUrl(f"file:///home/x/y.ts#{fragment}")
    assert get_source_position(url) == (url.toLocalFile(), 328, 4)

    assert get_source_position(QUrl("file:///home/x/y.ts#L7")) == (
        url.toLocalFile(), 7, 0
    )
    assert get_source_position(QUrl("file:///home/x/y.ts#top")) is None
    assert get_source_position(QUrl("https://x.org/y.ts#L7")) is None


def test_raw_html_escaped(qapp):
    # Server content must never inject markup: the Help pane is a full
    # browser engine and tooltips render rich text.
    hostile = 'before <script>alert(1)</script> <img src=x onerror=alert(1)>'
    for renderer in (markdown_to_html, markdown_to_tooltip_html):
        html = renderer(hostile)
        assert "<script" not in html
        assert "<img" not in html
        assert "&lt;script&gt;" in html


TWO_BLOCKS = "```python\nx = 1\n```\n\ntext\n\n```python\ny = 2\n```"


def test_code_blocks_share_the_time_to_wait_for_colors(qapp, monkeypatch):
    now = [100.0]
    waits = []

    def wait_in_vain(code, language, scheme, timeout=WAIT_TIMEOUT):
        waits.append(timeout)
        now[0] += timeout
        return None

    clock = SimpleNamespace(monotonic=lambda: now[0])
    monkeypatch.setattr(markdown, "time", clock, raising=False)
    monkeypatch.setattr(markdown, "_colored_blocks", {}, raising=False)
    monkeypatch.setattr(markdown, "code_to_html", wait_in_vain)

    html = markdown_to_tooltip_html(TWO_BLOCKS)

    assert "x = 1" in html and "y = 2" in html
    assert len(waits) == 2
    assert sum(waits) == pytest.approx(WAIT_TIMEOUT)


def test_colored_code_blocks_are_kept(qapp, monkeypatch):
    scheme = dict(THEME_MANAGER.get_color_scheme("spyder"))
    answers = []
    colored = []

    def color_code(code, language, scheme, timeout=None):
        colored.append(code)
        return answers.pop(0)

    monkeypatch.setattr(markdown, "_colored_blocks", {}, raising=False)
    monkeypatch.setattr(markdown, "code_to_html", color_code)
    monkeypatch.setattr(
        THEME_MANAGER, "get_color_scheme", lambda name: dict(scheme)
    )

    def render():
        return markdown_to_html("```python\nx = 1\n```")

    # A block that got no colors in time is colored the next time.
    answers.extend([None, "<i>first</i>", "<i>second</i>"])
    assert "x = 1" in render()
    assert "first" in render()
    assert "first" in render()
    assert len(colored) == 2

    scheme["keyword"] = ("#010203", False, False)
    assert "second" in render()


def test_only_the_last_colored_code_blocks_are_kept(qapp, monkeypatch):
    monkeypatch.setattr(markdown, "_colored_blocks", {})
    monkeypatch.setattr(markdown, "_MAX_COLORED_BLOCKS", 2)

    for number in range(4):
        markdown_to_html(f"```python\nx = {number}\n```")

    kept = [code for code, *_ in markdown._colored_blocks]
    assert kept == ["x = 2\n", "x = 3\n"]
