# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Editor widget export helper functions for rich text
"""

from __future__ import annotations

# Standard library imports
import html
from inspect import cleandoc
from io import StringIO
from itertools import groupby

# Third party imports
from qtpy.QtGui import QColor, QTextCharFormat, QTextCursor
import rtfunicode  # noqa F401 this registers a new encoding for str.encode


HTML_TEMPLATE = cleandoc("""
     <!DOCTYPE html>
     <html>
     <head></head>
     <body>
     <pre{}><code>{}</code></pre>
     </body>
     </html>
"""
)


class NewLine:
    """NewLine flag"""


def yield_spans(
    cursor: QTextCursor, normal_format: QTextCharFormat
) -> tuple[QTextCharFormat | None, str | NewLine]:
    """
    Generator to break up text into spans of equal formatting.

    Handle partial spans at beginning and end of the selection.
    Emit newline flags separately (between blocks) from text.
    Text that no format range of the block layout covers gets
    ``normal_format``. Where format ranges overlap, the last one applies.
    """

    if not cursor.hasSelection():
        return

    selection_start = cursor.selectionStart()
    selection_end = cursor.selectionEnd()
    block = cursor.document().findBlock(selection_start)
    first_block = True  # for emitting NewLine between blocks
    while block.isValid() and block.position() <= selection_end:
        if not first_block:
            yield None, NewLine()

        first_block = False

        # Positions and format ranges count UTF-16 code units.
        units = block.text().encode("utf-16-le", "surrogatepass")
        start = max(selection_start - block.position(), 0)
        end = min(selection_end - block.position(), len(units) // 2)

        f_ranges = block.layout().formats()
        range_indexes = [-1] * (end - start)
        for index, f_range in enumerate(f_ranges):
            s_start = max(f_range.start, start)
            s_end = min(f_range.start + f_range.length, end)
            if s_start < s_end:
                range_indexes[s_start - start:s_end - start] = (
                    [index] * (s_end - s_start)
                )

        s_start = start
        for index, group in groupby(range_indexes):
            s_end = s_start + len(list(group))
            s_text = units[2 * s_start:2 * s_end].decode(
                "utf-16-le", "surrogatepass"
            )
            if index < 0:
                yield normal_format, s_text
            else:
                yield f_ranges[index].format, s_text

            s_start = s_end

        block = block.next()


def format_to_style(char_format: QTextCharFormat) -> str:
    """
	Convert the style properties of a :class:`QTextCharFormat` to CSS.

    Gather the foreground color, font-style, and font-weight from a
    QTextCharFormat, and generate the contents of a CSS ``style=`` tag
    for a ``<span>`` HTML element.
    """

    color = char_format.foreground().color().name()
    font = char_format.font()
    style = "italic" if font.italic() else "normal"
    weight = "bold" if font.bold() else "normal"
    return f"color:{color};font-style: {style};font-weight: {weight}"


def selection_to_html(
    cursor: QTextCursor, normal_format: QTextCharFormat, bg_color: str = ""
) -> str:
    """
    Create an HTML document from a QTextCursor selection.
    
    Includes rich-text syntax highlighting. Text without a format range
    gets ``normal_format``.
    """

    sio = StringIO()
    if bg_color:
        pre_style = f" style=\"background-color:{bg_color};\""
    else:
        pre_style = ""

    for s_format, span in yield_spans(cursor, normal_format):
        if isinstance(span, NewLine):
            sio.write("\n")
        else:
            s_text = html.escape(span)
            style = format_to_style(s_format)
            sio.write(f"<span style=\"{style}\">{s_text}</span>")
    _html = HTML_TEMPLATE.format(pre_style, sio.getvalue())

    return _html


def format_to_rtf(char_format: QTextCharFormat) -> tuple[str, str]:
    """
	Gather style from a :class:`QTextCharFormat` and convert it to RTF.

    Gathers the foreground color, font-style, and font-weight from a
    :class:`QTextCharFormat`, and generate the correct RTF control words.
    """

    color = char_format.foreground().color()
    r, g, b = color.red(), color.green(), color.blue()
    color_string = f"\\red{r}\\green{g}\\blue{b};"
    font = char_format.font()
    style = "\\i" if font.italic() else "\\i0"
    weight = "\\b" if font.bold() else "\\b0"
    return color_string, f"{style}{weight}"


def selection_to_rtf(
    cursor: QTextCursor, normal_format: QTextCharFormat, bg_color: str = ""
) -> bytes:
    """
    Create an RTF document from a :class:`QTextCursor` selection.
    
    Includes rich text syntax highlighting. Text without a format range
    gets ``normal_format``. The RTF document uses its font.
    """

    color_table = []
    font = normal_format.font()
    font_size = font.pointSize()
    font_table = f"{{\\fonttbl\\f0\\fmodern\\fcharset0 {font.family()};}}"
    sio = StringIO()

    for s_format, span in yield_spans(cursor, normal_format):
        if isinstance(span, NewLine):
            sio.write("\\\n")
        else:
            s_text = span.encode("rtfunicode").decode("ascii")
            s_text.replace("\t", "\\tab ")
            color, style = format_to_rtf(s_format)
            if color not in color_table:
                color_table.append(color)
            color_index = color_table.index(color) + 1
            sio.write(f"{style}\\cf{color_index} {s_text}")

    # notes on rtf format
    # https://latex2rtf.sourceforge.net/rtfspec.html
    color = QColor(bg_color)
    r,g,b = color.red(), color.green(), color.blue()
    color_table.append(f"\\red{r}\\green{g}\\blue{b};")
    bg_color_index = len(color_table)
    color_table = f"{{\\colortbl;{''.join(color_table)}}}"
    header = (
        f"{{\\rtf1{font_table}{color_table}\n"
        f"\\f0\\fs{font_size*2}\\shading\\cbpat{bg_color_index} "
    )
    sio.write("}") #footer

    return (header + sio.getvalue()).encode("ascii")
