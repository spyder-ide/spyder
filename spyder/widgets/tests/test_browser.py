# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
#

"""
Tests for browser.py
"""

# Test library imports
import pytest
from qtpy.QtCore import QUrl
from qtpy.QtWebEngineWidgets import WEBENGINE

# Local imports
from spyder.widgets.browser import FrameWebView, WebBrowser


@pytest.fixture
def browser(qtbot):
    """Set up WebBrowser."""
    WebBrowser.CONF_SECTION = ''
    widget = WebBrowser(None)
    widget.show()
    yield widget
    widget.webview.stop()
    widget.close()


def test_browser(browser):
    """Run web browser."""
    browser.set_home_url('https://www.google.com/')
    browser.go_home()
    assert browser


@pytest.mark.skipif(not WEBENGINE, reason="Only for WebEngine")
def test_load_page_from_clicked_link(qtbot, tmp_path):
    """
    A page can be loaded in response to a clicked link.

    Chromium aborts the process if that happens while it asks whether to
    follow the link.
    """
    target = tmp_path / "target.txt"
    target.write_text("The target")
    url = QUrl.fromLocalFile(str(target))

    FrameWebView.CONF_SECTION = ""
    view = FrameWebView(None)
    qtbot.addWidget(view)
    view.linkClicked.connect(view.load)
    view.show()
    page = view.web_widget.page()

    with qtbot.waitSignal(page.loadFinished, timeout=20000):
        view.setHtml(
            f'<a id="link" href="{url.toString()}">link</a>',
            QUrl.fromLocalFile(str(tmp_path / "base")),
        )

    # The navigation of the click itself is declined and finishes with False.
    with qtbot.waitSignal(
        page.loadFinished, timeout=20000, check_params_cb=lambda ok: ok
    ):
        page.runJavaScript("document.getElementById('link').click()")

    assert page.url() == url

    # A web view that is still alive when Python exits crashes Qt 6.
    view.close()
    with qtbot.waitSignal(view.destroyed):
        view.deleteLater()


if __name__ == "__main__":
    pytest.main()
