# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright © Spyder Project Contributors
#
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)
# -----------------------------------------------------------------------------

"""
Tests for the Spyder `help` plugn, `help.py`.
"""

# Standard library imports
from unittest.mock import Mock

# Third party imports
from qtpy.QtCore import QUrl
from qtpy.QtWidgets import QMainWindow
from qtpy.QtWebEngineWidgets import WEBENGINE
import pytest
from flaky import flaky

# Local imports
from spyder.config.manager import CONF
from spyder.plugins.help.plugin import Help
from spyder.plugins.help.utils.sphinxify import generate_context, sphinxify
from spyder.utils.markdown import extract_docstring_from_markdown
from spyder.utils.theme_manager import THEME_MANAGER


# =============================================================================
# Fixtures
# =============================================================================
@pytest.fixture
def help_plugin(qtbot):
    """Help plugin fixture"""

    class MainMock(QMainWindow):
        def __getattr__(self, attr):
            if attr == 'ipyconsole' or attr == 'editor':
                return None
            else:
                return Mock()

    window = MainMock()
    help_plugin = Help(parent=window, configuration=CONF)
    help_widget = help_plugin.get_widget()
    webview = help_widget.rich_text.webview._webview

    window.setCentralWidget(help_widget)
    help_plugin.on_mainwindow_visible()

    if WEBENGINE:
        help_widget._webpage = webview.page()
        with qtbot.waitSignal(help_widget._webpage.loadFinished):
            window.show()
    else:
        help_widget._webpage = webview.page().mainFrame()
        window.show()

    qtbot.addWidget(window)
    return help_plugin


# =============================================================================
# Utility functions
# =============================================================================
def check_text(widget, text, qtbot):
    """Check if some text is present in a widget."""
    if WEBENGINE:
        with qtbot.waitCallback(timeout=20000) as cb:
            widget.toHtml(cb)
        return text in cb.args[0]
    else:
        return text in widget.toHtml()


def default_info_response():
    """Default response when asking for info."""
    return dict(name='', argspec='', note='', docstring='', calltip='',
                obj_text='')


# =============================================================================
# Tests
# =============================================================================
def test_plugin_at_startup(help_plugin, qtbot):
    """Check how the plugin should be displayed at startup."""
    help_widget = help_plugin.get_widget()

    # Check we show the intro message
    assert help_widget.rich_text.isVisible()

    qtbot.waitUntil(
        lambda: check_text(
            help_widget._webpage,
            "you can get help of any object",
            qtbot,
        ),
        timeout=20000,
    )

    # Check state of widgets in Help's toolbar
    help_toolbar = help_widget.get_main_toolbar()
    object_combo_action = help_toolbar.action_for_widget(
        help_widget.object_combo
    )
    object_edit_action = help_toolbar.action_for_widget(
        help_widget.object_edit
    )

    assert object_combo_action.isVisible()
    assert not object_edit_action.isVisible()

    # Check source combobox
    assert help_widget.source_is_console()


@flaky(max_runs=3)
def test_no_docs_message(help_plugin, qtbot):
    """
    Test that no docs message is shown when instrospection plugins
    can't get any info.
    """
    help_plugin.set_editor_doc(default_info_response())
    qtbot.waitUntil(
        lambda: check_text(
            help_plugin.get_widget()._webpage,
            "No documentation available",
            qtbot,
        ),
        timeout=20000,
    )


@flaky(max_runs=3)
def test_no_further_docs_message(help_plugin, qtbot):
    """
    Test that no further docs message is shown when instrospection
    plugins can get partial info.
    """
    info = default_info_response()
    info['name'] = 'foo'
    info['argspec'] = '(x, y)'

    help_plugin.set_editor_doc(info)
    qtbot.waitUntil(
        lambda: check_text(
            help_plugin.get_widget()._webpage,
            "No further documentation available",
            qtbot,
        ),
        timeout=20000,
    )


def test_help_opens_when_show_tutorial_unit(help_plugin):
    """
    'Show tutorial' opens the help plugin if closed.

    Test fix for spyder-ide/spyder#6317.
    """
    help_plugin.switch_to_plugin = Mock()
    help_plugin.show_tutorial()
    assert help_plugin.switch_to_plugin.call_count == 1


def test_disable_show_source_on_close(help_plugin):
    """Check we disable the 'Show source' action when the plugin is closed."""
    widget = help_plugin.get_widget()

    # Enable show_source and check options are set as expected
    widget.show_source_action.setChecked(True)
    assert help_plugin.get_conf("show_source")
    assert help_plugin.get_conf("plain_mode")
    assert not help_plugin.get_conf("rich_mode")

    # Simulate the plugin was closed
    help_plugin.on_close()

    # Check options were set as expected
    assert not help_plugin.get_conf("show_source")
    assert not help_plugin.get_conf("plain_mode")
    assert help_plugin.get_conf("rich_mode")


@flaky(max_runs=3)
def test_markdown_doc_rendered(help_plugin, qtbot):
    """Markdown docs from language servers are rendered to HTML."""
    info = default_info_response()
    info['name'] = 'ReactNode'
    info['docstring'] = (
        "```python\ndef foo(x: int) -> str\n```\n\n"
        "Does **something** with `x`."
    )
    info['is_markdown'] = True

    help_plugin.set_editor_doc(info)
    # The code fence renders as a code block with the box and the colors
    # that code has in the pages made by Sphinx (which expects reST and
    # would show the backticks as text instead).
    keyword = THEME_MANAGER.get_color_scheme("spyder")["keyword"][0]
    qtbot.waitUntil(
        lambda: check_text(
            help_plugin.get_widget()._webpage,
            '<div class="highlight"><pre class="literal-block"',
            qtbot,
        ),
        timeout=20000,
    )
    assert check_text(
        help_plugin.get_widget()._webpage,
        f'<span style="color:{keyword}">def</span>',
        qtbot,
    )
    assert check_text(
        help_plugin.get_widget()._webpage,
        "<strong>something</strong>",
        qtbot,
    )


def test_markdown_doc_is_kept_when_a_sphinx_page_ends_later(
    help_plugin, qtbot
):
    help_widget = help_plugin.get_widget()
    sphinx_info = default_info_response()
    sphinx_info.update(name="slow", docstring="Page of Sphinx.")
    markdown_info = default_info_response()
    markdown_info.update(
        name="fast", docstring="Page of **markdown**.", is_markdown=True
    )

    with qtbot.waitSignal(
        help_widget._sphinx_thread.html_ready, timeout=30000
    ):
        help_plugin.set_editor_doc(sphinx_info)
        help_plugin.set_editor_doc(markdown_info)

    # The page of the thread is set from a queued call.
    qtbot.wait(500)
    qtbot.waitUntil(
        lambda: check_text(help_widget._webpage, "Page of", qtbot),
        timeout=20000,
    )
    assert check_text(help_widget._webpage, "<strong>markdown</strong>", qtbot)

    # Two pages of Sphinx in a row are both shown.
    help_plugin.set_editor_doc(dict(sphinx_info))
    help_plugin.set_editor_doc(dict(sphinx_info, docstring="Second page."))
    qtbot.waitUntil(
        lambda: check_text(help_widget._webpage, "Second page.", qtbot),
        timeout=30000,
    )


def test_sphinx_pages_color_code_like_the_editor():
    """Code in the pages made by Sphinx has the colors of the editor."""
    scheme = THEME_MANAGER.get_color_scheme("spyder")

    def span(key, text):
        return f'<span style="color:{scheme[key][0]}">{text}</span>'

    docstring = (
        "Summary.\n\n"
        "Code::\n\n    for i in x:\n        pass\n\n"
        "Not code::\n\n    $ pip install is not for (x\n\n"
        ".. code-block:: c\n\n    return 0;\n\n"
        ">>> y = 3\n3 < 4\n"
    )
    page = sphinxify(docstring, generate_context(name="f"))
    blocks = page.split('<div class="highlight">')[1:]
    assert len(blocks) == 4
    normal = scheme["normal"][0]
    assert all(
        block.startswith(f'<pre class="literal-block" style="color:{normal}">')
        for block in blocks
    )

    # A block without a language is colored if it is valid Python.
    assert span("keyword", "for") in blocks[0]
    assert "<span" not in blocks[1]
    assert span("keyword", "return") in blocks[2]

    # In a doctest only the code after the prompts has colors.
    assert "&gt;&gt;&gt; y " in blocks[3]
    assert span("number", "3") in blocks[3]
    assert "3 &lt; 4" in blocks[3]

    # No Pygments markup is left.
    assert 'class="k"' not in page and 'class="gp"' not in page


@pytest.mark.parametrize(
    "url, filename, line",
    [
        ("file:///tmp/t.py#L137,9", "/tmp/t.py", 137),
        ("file:///tmp/My%20(dir)%20[x]/t.py#L8", "/tmp/My (dir) [x]/t.py", 8),
    ],
)
def test_link_to_source_opens_in_editor(
    help_plugin, qtbot, mocker, url, filename, line
):
    """Links to a line of a file are opened in the Editor and not in Help."""
    editor = Mock()
    mocker.patch.object(help_plugin, "get_plugin", return_value=editor)
    help_plugin.on_editor_available()

    rich_text = help_plugin.get_widget().rich_text
    load_url = mocker.patch.object(rich_text, "load_url")
    rich_text.sig_link_clicked.emit(QUrl(url))
    editor.load.assert_called_once()
    assert editor.load.call_args[0][:2] == (
        QUrl.fromLocalFile(filename).toLocalFile(), line
    )
    load_url.assert_not_called()

    # Links inside of the page are not links to a source.
    rich_text.sig_link_clicked.emit(QUrl("file:///css#Long-title"))
    editor.load.assert_called_once()
    load_url.assert_called_once()


def test_docstring_link_rendering(help_plugin, qtbot):
    """The links that a server adds to a docstring are shown by their name."""
    widget = help_plugin.get_widget()
    docstring = extract_docstring_from_markdown(
        "Added with [register](file:///tmp/t.py#L137,9)."
    )
    html = sphinxify(docstring, generate_context(name="Language"))
    assert 'href="file:///tmp/t.py#L137,9">register</a>.' in html

    help_data = {
        "obj_text": "", "name": "Language", "argspec": "", "note": "",
        "docstring": docstring, "path": "t.py",
    }
    rich_mode = widget.get_conf("rich_mode")
    widget.set_conf("rich_mode", False)
    try:
        widget.set_editor_doc(help_data)
    finally:
        widget.set_conf("rich_mode", rich_mode)
    text = widget.plain_text.editor.toPlainText()
    assert text.endswith("Added with register.")


if __name__ == "__main__":
    pytest.main()
