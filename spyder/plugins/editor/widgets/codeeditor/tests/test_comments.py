# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""
Tests for the comment features
"""

# Third party imports
import pytest
from qtpy.QtGui import QTextCursor


# --- Helper methods
# -----------------------------------------------------------------------------
def toggle_comment(editor, single_line=True, start_line=1):
    """Toggle comment and return code."""
    editor.go_to_line(start_line)
    if single_line:
        editor.toggle_comment()
    else:
        editor.moveCursor(QTextCursor.End, mode=QTextCursor.KeepAnchor)
        editor.toggle_comment()
    text = editor.toPlainText()
    return str(text)


# --- Tests
# -----------------------------------------------------------------------------
def test_single_line_comment(codeeditor):
    """Test toggle comment in a single line."""
    editor = codeeditor
    text = ("#class a():\n"
            "#    self.b = 1\n"
            " #   print(self.b)\n"
            "#    \n"
            )
    editor.set_text(text)
    # Toggle comment without spaces from the prefix and manually inserted
    text = toggle_comment(editor)
    assert text == ("class a():\n"
                    "#    self.b = 1\n"
                    " #   print(self.b)\n"
                    "#    \n"
                    )
    # Toggle comment with space insertion
    text = toggle_comment(editor)
    assert text == ("# class a():\n"
                    "#    self.b = 1\n"
                    " #   print(self.b)\n"
                    "#    \n"
                    )
    # Toggle comment deleting the insert space
    text = toggle_comment(editor)
    assert text == ("class a():\n"
                    "#    self.b = 1\n"
                    " #   print(self.b)\n"
                    "#    \n"
                    )
    # Toggle comment with space at the right of prefix but manually inserted
    text = toggle_comment(editor, start_line=2)
    assert text == ("class a():\n"
                    "   self.b = 1\n"
                    " #   print(self.b)\n"
                    "#    \n"
                    )
    # Toggle comment with space insertion
    text = toggle_comment(editor, start_line=2)
    assert text == ("class a():\n"
                    "   # self.b = 1\n"
                    " #   print(self.b)\n"
                    "#    \n"
                    )
    # Toggle comment deleting inserted space
    text = toggle_comment(editor, start_line=2)
    assert text == ("class a():\n"
                    "   self.b = 1\n"
                    " #   print(self.b)\n"
                    "#    \n"
                    )
    # Toggle comment with space at the right and left of prefix
    # but manually inserted
    text = toggle_comment(editor, start_line=3)
    assert text == ("class a():\n"
                    "   self.b = 1\n"
                    "   print(self.b)\n"
                    "#    \n"
                    )


def test_selection_comment(codeeditor):
    """Test toggle comments with selection of more tha one line."""
    editor = codeeditor
    text = ("#class a():\n"
            "#    self.b = 1\n"
            " #   print(self.b)\n"
            "#    \n"
            )
    editor.set_text(text)
    # Toggle manually commented code
    text = toggle_comment(editor, single_line=False)
    assert text == ("class a():\n"
                    "   self.b = 1\n"
                    "   print(self.b)\n"
                    "   \n"
                    )
    # Toggle comment inserting prefix and space
    text = toggle_comment(editor, single_line=False)
    assert text == ("# class a():\n"
                    "#    self.b = 1\n"
                    "#    print(self.b)\n"
                    "   \n"
                    )
    # Toggle comment deleting inserted prefix and space
    text = toggle_comment(editor, single_line=False)
    assert text == ("class a():\n"
                    "   self.b = 1\n"
                    "   print(self.b)\n"
                    "   \n"
                    )
    # Test compatibility with Spyder 3 commenting structure
    text = ("#class a():\n"
            "#    self.b = 1\n"
            "#    print(self.b)\n"
            "#    \n"
            )
    editor.set_text(text)
    # Toggle comment deleting inserted prefix (without space)
    text = toggle_comment(editor, single_line=False)
    assert text == ("class a():\n"
                    "   self.b = 1\n"
                    "   print(self.b)\n"
                    "   \n"
                    )


def test_uncomment_stops_at_the_first_line_of_code(codeeditor, mocker):
    """Only the comments next to the cursor are searched for a bar."""
    editor = codeeditor
    editor.set_text("x = 1\n" * 500 + "# y = 2\n# z = 3\n")
    editor.go_to_line(502)
    get_bar = mocker.spy(editor, "_CodeEditor__blockcomment_bar")

    editor.uncomment()
    assert editor.toPlainText() == "x = 1\n" * 500 + "# y = 2\nz = 3\n"
    assert get_bar.call_count < 20


@pytest.mark.parametrize("line", [2, 3, 4, 5, 6, 7, 8, 9])
def test_uncomment_block_comment(codeeditor, line):
    """A block comment is removed from any of its lines except the bars."""
    editor = codeeditor
    bar = "# " + "=" * 77
    text = f"a = 1\n{bar}\n# b = 2\n#\n# c = 3\n{bar}\n# d = 4\ne = 5\n"
    editor.set_text(text)
    editor.go_to_line(line)

    editor.unblockcomment()
    if line in (3, 4, 5):
        text = "a = 1\nb = 2\n\nc = 3\n# d = 4\ne = 5\n"

    assert editor.toPlainText() == text


if __name__ == "__main__":
    pytest.main()
