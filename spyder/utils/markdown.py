# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Markdown rendering for tooltips, calltips, hints and the Help pane."""

# Standard library imports
import functools
import html
import re
import time

# Third party imports
from markdown_it import MarkdownIt
from markdown_it.utils import OptionsDict
from qtpy.QtCore import QUrl
from qtpy.QtGui import QTextDocument

# Local imports
from spyder.api.highlighting.html import WAIT_TIMEOUT, code_to_html
from spyder.utils.palette import SpyderPalette
from spyder.utils.theme_manager import THEME_MANAGER


_PRE_BLOCK_RE = re.compile(r"<pre.*?</pre>", re.DOTALL)
_HEADING_RE = re.compile(r"<(/?)h[1-6]>")
_FENCE_MARKS = ("```", "~~~")
_FENCE_RE = re.compile(r"(?P<indent>[ \t]*)(?P<marks>`{3,}|~{3,})(?P<info>.*)")
_RULE_RE = re.compile(r"\s*([-*_])(\s*\1){2,}\s*")
# Doctests are also sent as code blocks, but they belong to the docstring.
_DEFINITION_BLOCK_RE = re.compile(r"\s*```\w*\s*\n(?!\s*>>>)")
_FILE_URL = r"file:\S+?#L\d+(?:,\d+)?"
_LINK_RE = re.compile(
    rf"(?P<before>\w)?\[(?P<text>[^\[\]]+)\]"
    rf"\((?P<url>{_FILE_URL}|https?://(?:[^\s()]|\([^\s()]*\))+)\)"
    r"(?P<after>(?=\w))?"
)
_FILE_LINK_RE = re.compile(rf"\[([^\[\]]+)\]\({_FILE_URL}\)")
_REST_FILE_LINK_RE = re.compile(
    rf"(?:(?<=\w)\\ )?`([^`<>]+) <{_FILE_URL}>`__(?:\\ (?=\w))?"
)
# Links to the types of a signature, which pyrefly adds as the last line of a
# hover. Their paths can contain parentheses but no spaces.
_TYPE_LINK = r"\[[^\]\n]*\]\(file:\S+\)"
_TYPE_LINKS_RE = re.compile(
    rf"^Go to {_TYPE_LINK}(?: \| {_TYPE_LINK})*\s*\Z", re.MULTILINE
)
_ESCAPED_RE = re.compile(r"\\([\\`*_{}\[\]()#+.!<>~-])")

# Qt separates blocks with a whole line, which is too much for a tooltip.
_BLOCK_MARGINS = "margin-top:0;margin-bottom:6px"


_MAX_COLORED_BLOCKS = 128
_colored_blocks = {}


def _highlight_code(code, language, _attrs, deadline):
    """
    Color a fenced code block with the editor color scheme.

    The block stays without colors if they are not ready at `deadline`, a
    time of `time.monotonic`. The last colored blocks are kept.
    """
    if not language:
        return ""

    scheme = THEME_MANAGER.get_color_scheme("spyder")
    key = (code, language, tuple(scheme.items()))
    colored = _colored_blocks.get(key)
    if colored is None:
        timeout = max(deadline - time.monotonic(), 0)
        colored = code_to_html(code, language, scheme, timeout=timeout)
        if colored is None:
            # markdown-it escapes the code itself when this returns no HTML.
            return ""

        if len(_colored_blocks) >= _MAX_COLORED_BLOCKS:
            del _colored_blocks[next(iter(_colored_blocks))]
        _colored_blocks[key] = colored

    return colored


@functools.lru_cache(maxsize=1)
def _make_parser():
    parser = (
        # html=False: the commonmark preset passes raw HTML through, and
        # server content ends up in a full browser engine (Help pane).
        MarkdownIt("commonmark", {"html": False})
        .enable("table")
        .enable("strikethrough")
    )

    # markdown-it drops file: links by default, but language servers use
    # them to point to local sources (e.g. the file that defines a type).
    default_validate = parser.validateLink
    parser.validateLink = (
        lambda url: url.startswith("file://") or default_validate(url)
    )
    parser.add_render_rule("image", _render_image)
    return parser


def _render_image(renderer, tokens, index, options, env):
    """
    Render an image, or only its text if it is a local file.

    Qt and the web view would read any file that a document names.
    """
    token = tokens[index]
    if str(token.attrGet("src")).startswith("file:"):
        return html.escape(
            renderer.renderInlineAsText(token.children, options, env)
        )

    return renderer.image(tokens, index, options, env)


def _render_markdown(text):
    """
    Render markdown to HTML with its code blocks colored.

    All the blocks together wait for their colors up to `WAIT_TIMEOUT`.
    """
    parser = _make_parser()
    highlight = functools.partial(
        _highlight_code, deadline=time.monotonic() + WAIT_TIMEOUT
    )
    options = OptionsDict({**parser.options, "highlight": highlight})
    env = {}
    return parser.renderer.render(parser.parse(text, env), options, env)


def _truncate_markdown(text, max_lines):
    """
    Cut markdown source to `max_lines` lines of content, keeping fences
    balanced.

    Blank lines, code fences and thematic breaks are not content: they take
    no line of the rendered text. The links to types at the end are kept and
    don't count either.
    """
    type_links = _TYPE_LINKS_RE.search(text)
    if type_links:
        text = text[:type_links.start()]
    kept = []
    count = 0
    # Indentation and marks that opened the code block of a line, and the
    # number of lines kept before them.
    fence = None
    for line in text.splitlines():
        match = _FENCE_RE.fullmatch(line)
        if fence is None and match and not (
            # The info string of a fence of backticks has none.
            match["marks"][0] == "`" and "`" in match["info"]
        ):
            fence = (match["indent"] + match["marks"], len(kept))
        elif (
            fence is not None
            and match
            and not match["info"].strip()
            and match["marks"].startswith(fence[0].strip())
        ):
            fence = None
        elif line.strip() and (fence or not _RULE_RE.fullmatch(line)):
            if count == max_lines:
                break
            count += 1
        kept.append(line)
    else:
        return text + (type_links[0] if type_links else "")

    if fence:
        marks, start = fence
        if start == len(kept) - 1:
            # The block would be empty.
            kept.pop()
        else:
            kept.append(marks)
    kept.extend(["", "..."])
    if type_links:
        kept.extend(["", type_links[0].strip()])
    return "\n".join(kept)


def _pre_block_to_qt(block, code_font):
    """Turn one rendered ``<pre>`` block into a single line of Qt-safe HTML."""
    # Unwrap the <code> element nested inside <pre>: Qt's rich text engine
    # doesn't support <code>.
    block = re.sub(r"(<pre[^>]*>)\s*<code[^>]*>", r"\1", block, count=1)
    block = re.sub(r"</code>\s*(</pre>)$", r"\1", block)

    match = re.match(r"(?s)^(<pre[^>]*>)(.*)(</pre>)$", block)
    if match is None:
        return block.replace("\n", "<br>")
    head, inner, tail = match.groups()

    inner = inner.strip("\n")
    inner = re.sub(
        r"(?m)^( +)", lambda m: "&nbsp;" * len(m.group(1)), inner
    )
    inner = inner.replace("\n", "<br>")

    # Long lines wrap instead of being cut at the width of the tooltip. Qt
    # gives <pre> its own font family, whatever the enclosing element sets.
    style = f"{_BLOCK_MARGINS};white-space:pre-wrap"
    if code_font:
        style += f";font-family:'{code_font}'"
    head = re.sub(r"^<pre", f'<pre style="{style}"', head)
    return head + inner + tail


def _make_qt_safe_html(rendered, code_font):
    """
    Normalize rendered markdown into a single line of HTML that survives the
    tooltip pipeline, which treats any remaining newline as a line break.
    """
    # Outside code blocks a newline is either a soft line break inside a
    # paragraph or formatting between block tags; a space renders correctly
    # for both.
    parts = []
    last = 0
    for match in _PRE_BLOCK_RE.finditer(rendered):
        parts.append(rendered[last:match.start()].replace("\n", " "))
        parts.append(_pre_block_to_qt(match.group(0), code_font))
        last = match.end()
    parts.append(rendered[last:].replace("\n", " "))
    result = "".join(parts).strip()

    # Inline code: Qt renders <tt>, not <code>.
    result = result.replace("<code>", "<tt>").replace("</code>", "</tt>")

    # The default blue of Qt can't be read on dark tooltips.
    result = result.replace(
        "<a href=", f'<a style="color:{SpyderPalette.TIP_TITLE_COLOR}" href='
    )

    # Qt draws the cells of a table without any space between them.
    result = result.replace("<table>", '<table cellpadding="3">')

    # Qt enlarges headings, which is out of proportion in a tooltip.
    result = _HEADING_RE.sub(
        lambda match: "</b></p>" if match.group(1) else "<p><b>", result
    )
    return result.replace("<p>", f'<p style="{_BLOCK_MARGINS}">')


def markdown_to_tooltip_html(text, max_lines=None, code_font=None):
    """
    Render markdown to HTML suitable for Spyder's tooltip/calltip widgets.

    The result contains no newline characters and only tags Qt's rich text
    engine understands, so it can be embedded directly in the tooltip
    templates. If `max_lines` is given, the markdown source is truncated to
    that many lines of content (with an ellipsis) before rendering.
    `code_font` is the font family of code blocks.
    """
    if max_lines:
        text = _truncate_markdown(text, max_lines)
    return _make_qt_safe_html(_render_markdown(text), code_font)


def extract_markdown_prose(text):
    """
    Prose part of a markdown document: fenced code blocks and thematic
    breaks removed, backslash escapes undone.

    An empty result means the document only carries code (e.g. a
    signature-only hover).
    """
    prose = re.sub(r"(```|~~~).*?(\1|\Z)", "", text, flags=re.DOTALL)
    prose = re.sub(r"(?m)^[ \t]*([-*_])([ \t]*\1){2,}[ \t]*$", "", prose)
    prose = _ESCAPED_RE.sub(r"\1", prose)
    return prose.strip()


def starts_with_definition(text):
    """
    Check if markdown documentation starts with a code block that defines the
    documented object.
    """
    return _DEFINITION_BLOCK_RE.match(text) is not None


def _link_to_rest(match):
    """Write a markdown link in reST."""
    text = match["text"].replace("`", "")
    # reST takes a final underscore for the name of another link.
    url = re.sub(r"_$", r"\\_", match["url"])

    # An escaped space separates a link from the letters next to it.
    before = "" if match["before"] is None else match["before"] + "\\ "
    after = "" if match["after"] is None else "\\ "
    return f"{before}`{text} <{url}>`__{after}"


def remove_file_links(docstring):
    """
    Replace with their text the links to files that
    `extract_docstring_from_markdown` leaves in a docstring.
    """
    return _REST_FILE_LINK_RE.sub(r"\1", docstring)


def extract_docstring_from_markdown(text):
    """
    Plain text of a docstring that a language server wrapped in markdown.

    Servers such as pyrefly send the signature in a code block, a thematic
    break and the docstring, which they escape and break line by line but
    otherwise leave as written. The result is the signature, a blank line
    and the docstring with its own markup (e.g. reST) intact. Markdown links
    are written in reST, except the ones to files in code blocks, which are
    replaced with their text. The links to types at the end are left out.
    """
    text = _TYPE_LINKS_RE.sub("", text)
    lines = []
    in_fence = False
    after_fence = False
    for line in text.split("\n"):
        if line.strip().startswith(_FENCE_MARKS):
            in_fence = not in_fence
            after_fence = not in_fence
            continue

        if after_fence and _RULE_RE.fullmatch(line):
            line = ""
        elif in_fence:
            line = _FILE_LINK_RE.sub(r"\1", line.rstrip())
        else:
            line = html.unescape(line.rstrip()).replace("\xa0", " ")
            line = _ESCAPED_RE.sub(r"\1", line)
            line = _LINK_RE.sub(_link_to_rest, line)

        after_fence = False
        lines.append(line)

    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def get_source_position(url):
    """
    Position that a link to a source file points to.

    Parameters
    ----------
    url: QUrl
        Link that a language server adds to the documentation, such as
        ``file:///path/file.py#L137,9``.

    Returns
    -------
    tuple of (str, int, int) or None
        Path of the file, line that starts at one and column that starts at
        zero. It is None if the link has no line of a local file.
    """
    position = re.fullmatch(
        r"L(\d+)(?:,(\d+))?", url.fragment(QUrl.FullyDecoded)
    )
    if position is None or not url.isLocalFile():
        return None

    line, column = position.groups(default="1")
    return url.toLocalFile(), int(line), int(column) - 1


def markdown_to_html(text):
    """
    Render markdown to HTML for a full-fledged web view.

    Unlike `markdown_to_tooltip_html`, the result is standard HTML: code
    blocks keep their ``<pre><code>`` structure (with inline styles) and
    newlines are preserved.
    """
    return _render_markdown(text)


def markdown_to_plaintext(text):
    """Extract the plain text of a markdown document."""
    document = QTextDocument()
    document.setHtml(markdown_to_tooltip_html(text))
    return document.toPlainText()
