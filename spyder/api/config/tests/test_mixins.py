# -----------------------------------------------------------------------------
# Copyright (c) 2026- Spyder Project Contributors
#
# Released under the terms of the MIT License
# (see LICENSE.txt in the project root directory for details)
# -----------------------------------------------------------------------------

"""Tests for the configuration mixins."""

# Standard library imports
import inspect

# Local imports
from spyder.api.config.decorators import on_conf_change
from spyder.api.config.mixins import SpyderConfigurationObserver


class Observer(SpyderConfigurationObserver):
    CONF_SECTION = "editor"

    @on_conf_change(option="wrap")
    def on_wrap(self, value):
        pass

    @on_conf_change(section="main", option=["a", "b"])
    def on_main_options(self, option, value):
        pass


class ChildObserver(Observer):
    @on_conf_change(option="line_numbers")
    def on_line_numbers(self, value):
        pass


OBSERVER_LISTENERS = {
    "editor": {"wrap": ["on_wrap"]},
    "main": {"a": ["on_main_options"], "b": ["on_main_options"]},
}


def test_class_is_inspected_once(mocker):
    """Only the first instance inspects the attributes of its class."""

    class NewObserver(Observer):
        pass

    first = NewObserver()
    getattr_static = mocker.spy(inspect, "getattr_static")
    second = NewObserver()

    assert getattr_static.call_count == 0
    for observer in (first, second):
        assert observer._configuration_listeners == OBSERVER_LISTENERS
        assert observer._multi_option_listeners == {"on_main_options"}


def test_listeners_are_not_shared():
    """A listener added to an instance is not added to others."""
    first = Observer()
    first.add_configuration_observer(print, "wrap")
    second = Observer()

    assert first._configuration_listeners["editor"]["wrap"] == [
        "on_wrap", print
    ]
    assert second._configuration_listeners == OBSERVER_LISTENERS


def test_child_class_has_its_own_observers():
    Observer()
    child = ChildObserver()

    assert child._configuration_listeners["editor"] == {
        "wrap": ["on_wrap"], "line_numbers": ["on_line_numbers"]
    }
    assert Observer()._configuration_listeners == OBSERVER_LISTENERS


def test_observers_of_an_instance():
    """Observers set as attributes of an instance are registered for it."""

    class NewObserver(Observer):
        def __init__(self, observer=None):
            if observer is not None:
                self.extra_observer = observer
            super().__init__()

    @on_conf_change(option="indent_guides")
    def observer(value):
        pass

    NewObserver()
    with_observer = NewObserver(observer)

    assert with_observer._configuration_listeners["editor"] == {
        "wrap": ["on_wrap"], "indent_guides": ["extra_observer"]
    }
    assert NewObserver()._configuration_listeners == OBSERVER_LISTENERS
