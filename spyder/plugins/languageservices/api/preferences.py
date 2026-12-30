# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Declarative preferences of language services providers.

A provider lists its options in
:attr:`~spyder.plugins.languageservices.api.provider.LanguageServicesProvider.CONF_OPTIONS`.
Each option names the :class:`Category` it belongs to. The plugin stores the
defaults and shows the option in the tab of that category, inside a group
titled after the provider that is disabled while the provider is.

An option raises :class:`InvalidProviderOptionsError` when it is created with
arguments its widget cannot show.
"""

from __future__ import annotations

# Standard library imports
import abc
import enum
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

# Third party imports
from qtpy.QtCore import Qt

# Local imports
from spyder.plugins.languageservices.api.errors import (
    InvalidProviderOptionsError,
)

if TYPE_CHECKING:
    from qtpy.QtWidgets import QWidget


class Category(str, enum.Enum):
    """Tab of the preferences page an option is shown in."""

    INTROSPECTION = "introspection"
    LINTING = "linting"
    FORMATTING = "formatting"
    ADVANCED = "advanced"


@dataclass(frozen=True)
class Row:
    """Widgets of one option."""

    field: QWidget
    """Widget the user edits, or a container of it."""

    control: QWidget
    """Widget holding the value."""

    label: QWidget | None = None
    """Label shown before ``field``. Without one ``field`` takes its place
    too."""

    help_label: QWidget | None = None


@dataclass(frozen=True)
class Option(abc.ABC):
    """Option of a provider and the widget editing it."""

    name: str
    """Option name in the provider's namespace."""

    default: Any

    label: str

    category: Category

    tip: str | None = field(default=None, kw_only=True)

    enabled_by: Mapping[str, Any] = field(default_factory=dict, kw_only=True)
    """Options of the same provider and the values they must hold for this
    one to be editable."""

    validate: Callable[[Any], str | None] | None = field(
        default=None, kw_only=True
    )
    """Returns the reason the entered value is not valid, if any."""

    def __post_init__(self):
        if not isinstance(self.name, str):
            raise InvalidProviderOptionsError(
                f"Option name {self.name!r} is not a string"
            )

        if not isinstance(self.category, Category):
            raise self._make_error(
                f"has category {self.category!r}, which is not a Category "
                "member"
            )

        if not isinstance(self.enabled_by, Mapping):
            raise self._make_error("needs a mapping as enabled_by")

        if self.name in self.enabled_by:
            raise self._make_error("is enabled by itself")

        if self.validate is not None and not callable(self.validate):
            raise self._make_error("needs a callable as validate")

        self._check_type("label", str)
        self._check_type("tip", str, optional=True)

    def _make_error(self, reason: str) -> InvalidProviderOptionsError:
        return InvalidProviderOptionsError(f"Option {self.name!r} {reason}")

    def _check_type(
        self, attribute: str, expected: type, optional: bool = False
    ) -> None:
        value = getattr(self, attribute)
        if optional and value is None:
            return

        if type(value) is not expected:
            raise self._make_error(
                f"has {attribute} {value!r}, which is not of type "
                f"{expected.__name__}"
            )

    @abc.abstractmethod
    def build(self, page) -> Row:
        """Create the widgets with the ``create_*`` methods of ``page``."""


@dataclass(frozen=True)
class Checkbox(Option):
    warning: str | None = field(default=None, kw_only=True)
    """Message shown when the user checks the box."""

    def __post_init__(self):
        super().__post_init__()
        self._check_type("default", bool)
        self._check_type("warning", str, optional=True)

    def build(self, page):
        widget = page.create_checkbox(
            self.label,
            self.name,
            tip=self.tip,
            msg_warning=self.warning,
            msg_if_enabled=True,
        )
        return Row(widget, widget.checkbox)


@dataclass(frozen=True)
class Combobox(Option):
    choices: Sequence[tuple[str, Any]] = field(default=(), kw_only=True)
    """``(text, value)`` pairs."""

    def __post_init__(self):
        super().__post_init__()
        if not isinstance(self.choices, (tuple, list)):
            raise self._make_error(
                f"has choices {self.choices!r}, which is not of type tuple "
                "or list"
            )

        for choice in self.choices:
            if (
                not isinstance(choice, (tuple, list))
                or len(choice) != 2
                or type(choice[0]) is not str
            ):
                raise self._make_error(
                    f"has choice {choice!r}, which is not a (text, value) "
                    "pair"
                )

            # The configuration reads a stored None as a missing option.
            if choice[1] is None:
                raise self._make_error(
                    f"has choice {choice!r}, which has no value"
                )

        if not any(
            type(value) is type(self.default) and value == self.default
            for _text, value in self.choices
        ):
            raise self._make_error(
                f"has default {self.default!r}, which is not the value of "
                "one of its choices"
            )

    def build(self, page):
        widget = page.create_combobox(
            self.label, self.choices, self.name, tip=self.tip
        )
        return Row(
            widget.combobox,
            widget.combobox,
            widget.label,
            getattr(widget, "help_label", None),
        )


@dataclass(frozen=True)
class LineEdit(Option):
    placeholder: str | None = field(default=None, kw_only=True)

    def __post_init__(self):
        super().__post_init__()
        self._check_type("default", str)
        self._check_type("placeholder", str, optional=True)

    def build(self, page):
        widget = page.create_lineedit(
            self.label,
            self.name,
            tip=self.tip,
            alignment=Qt.Horizontal,
            word_wrap=False,
            placeholder=self.placeholder,
        )
        return Row(
            widget.textbox,
            widget.textbox,
            widget.label,
            getattr(widget, "help_label", None),
        )


@dataclass(frozen=True)
class Spinbox(Option):
    minimum: int = field(default=0, kw_only=True)
    maximum: int = field(default=99, kw_only=True)

    def __post_init__(self):
        super().__post_init__()
        for attribute in ("default", "minimum", "maximum"):
            self._check_type(attribute, int)

        if not -(2**31) <= self.minimum <= self.maximum < 2**31:
            raise self._make_error(
                f"has bounds {self.minimum} and {self.maximum}, which do "
                "not fit 32 bits"
            )

        if not self.minimum <= self.default <= self.maximum:
            raise self._make_error(
                f"has default {self.default!r}, which is not between "
                f"{self.minimum} and {self.maximum}"
            )

    def build(self, page):
        widget = page.create_spinbox(
            self.label,
            None,
            self.name,
            min_=self.minimum,
            max_=self.maximum,
            step=1,
            tip=self.tip,
        )
        return Row(
            widget.spinbox,
            widget.spinbox,
            getattr(widget, "plabel", None),
            getattr(widget, "help_label", None),
        )


@dataclass(frozen=True)
class TextEdit(Option):
    def __post_init__(self):
        super().__post_init__()
        self._check_type("default", str)

    def build(self, page):
        widget = page.create_textedit(self.label, self.name, tip=self.tip)
        return Row(widget, widget.textbox)
