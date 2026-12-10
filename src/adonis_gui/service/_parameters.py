# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""The parts of a parameter in a document, for an editor.

A parameter is written in one of three forms (see
:class:`~midas.design.adonis.config.ParameterConfig`): a fixed value (``"20 s"``), the shorthand
of a free one (``"70 s @ [10 s, 70 s] | 100 s"``) or a mapping. :func:`parameter_parts` splits any
of them into the value, whether it is free, the bounds and the scale, and :func:`parameter_data`
writes the parts back, in the form they came in where it can express them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

__all__ = [
    "ParameterParts",
    "parameter_data",
    "parameter_parts",
]

# The shorthand of a free parameter, "<value> [@ [<lower>, <upper>]] [| <scale>]", as
# midas.design.adonis.config.ParameterConfig reads it
_SHORTHAND = re.compile(
    r"""^\s*(?P<value>[^@|\[\]]+?)\s*
        (?:@\s*\[\s*(?P<lower>[^,\[\]]+?)\s*,\s*(?P<upper>[^,\[\]]+?)\s*\])?\s*
        (?:\|\s*(?P<scale>[^@|\[\]]+?))?\s*$""",
    re.VERBOSE,
)


@dataclass(frozen=True)
class ParameterParts:
    """A parameter split into its parts, as text.

    Attributes
    ----------
    value : str
        The value, e.g. ``"70 s"``.
    free : bool
        True if the parameter is free for optimisation.
    lower : str
        The lower bound, empty if there are no bounds.
    upper : str
        The upper bound, empty if there are no bounds.
    scale : str
        The scale, empty if there is none.
    form : str
        The form the parameter was given in: ``"scalar"``, ``"shorthand"`` or ``"mapping"``.
    """

    value: str = ""
    free: bool = False
    lower: str = ""
    upper: str = ""
    scale: str = ""
    form: str = "scalar"

    def with_(self, **changes) -> "ParameterParts":
        """Returns a copy with some parts changed."""
        return replace(self, **changes)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value)) if abs(value) < 1e15 else str(value)
    return str(value).strip()


def parameter_parts(data: Any) -> ParameterParts:
    """Splits the YAML data of a parameter into its parts.

    Data that is not a parameter (e.g. a mapping without a value) gives what can be read of it.

    Parameters
    ----------
    data : Any
        The value of a parameter in the document.

    Returns
    -------
    :class:`ParameterParts`
        Its parts.
    """
    if isinstance(data, dict):
        bounds = data.get("bounds") or ["", ""]
        bounds = list(bounds) + ["", ""]
        return ParameterParts(
            value=_text(data.get("value")),
            free=bool(data.get("free", True)),
            lower=_text(bounds[0]),
            upper=_text(bounds[1]),
            scale=_text(data.get("scale")),
            form="mapping",
        )
    if isinstance(data, str) and ("@" in data or "|" in data):
        match = _SHORTHAND.match(data)
        if match:
            return ParameterParts(
                value=_text(match["value"]),
                free=True,
                lower=_text(match["lower"]),
                upper=_text(match["upper"]),
                scale=_text(match["scale"]),
                form="shorthand",
            )
        return ParameterParts(value=data, free=True, form="shorthand")
    return ParameterParts(value=_text(data), form="scalar")


def _token(text: str) -> Any:
    """Returns a number for a number without a unit, else the text."""
    try:
        number = float(text)
    except ValueError:
        return text
    return int(number) if number.is_integer() and "." not in text and "e" not in text else number


def parameter_data(parts: ParameterParts) -> Any:
    """Writes the parts of a parameter as YAML data.

    A mapping stays a mapping. Otherwise a fixed parameter is written as its value and a free one
    in the shorthand. Bounds are written only if both are given.

    Parameters
    ----------
    parts : :class:`ParameterParts`
        The parts.

    Returns
    -------
    Any
        The value of the parameter in the document.
    """
    bounded = bool(parts.lower.strip() and parts.upper.strip())
    if parts.form == "mapping":
        data: dict = {"value": _token(parts.value.strip())}
        if bounded:
            data["bounds"] = [_token(parts.lower.strip()), _token(parts.upper.strip())]
        if parts.scale.strip():
            data["scale"] = _token(parts.scale.strip())
        if not parts.free:
            data["free"] = False
        return data
    if not parts.free:
        return _token(parts.value.strip())
    text = parts.value.strip()
    if bounded:
        text += f" @ [{parts.lower.strip()}, {parts.upper.strip()}]"
    if parts.scale.strip():
        text += f" | {parts.scale.strip()}"
    if not bounded and not parts.scale.strip():
        # The shorthand of a free parameter needs a bound or a scale, the mapping does not
        return {"value": _token(text)}
    return text
