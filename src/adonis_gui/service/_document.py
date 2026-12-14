# SPDX-License-Identifier: MIT
"""The document an editor works on: the YAML data of a Simulator configuration.

The document is the plain data of the YAML file (mappings, lists, strings and numbers), edited in
place, so that it keeps the form the user gave each value in. :func:`validate` checks it with
:class:`~midas.design.adonis.config.SimulatorConfig` and reports every problem at its path in the
document.
"""

from __future__ import annotations

import copy
import importlib.util
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import midas.design.adonis
from midas.design.adonis.config import (
    EpochParameterConfig,
    ParameterConfig,
    SimulatorConfig,
    to_si,
)
from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.representer import SafeRepresenter

__all__ = [
    "DocPath",
    "Issue",
    "YamlError",
    "defined_names",
    "delete_at",
    "dump_yaml",
    "example_data",
    "example_title",
    "examples",
    "format_path",
    "get_at",
    "load_yaml",
    "set_at",
    "validate",
]


# The titles of the examples, in the order in which they are offered. An example of midas that is
# not listed here comes after them, with its file name.
_EXAMPLE_TITLES = {
    "ariane64_gto": "Ariane 64 to GTO",
    "mars_landing": "Mars arrival, entry and descent",
    "mars_entry": "Mars ballistic entry",
    "ascent": "Vacuum ascent",
    "ascent_boosters": "Vacuum ascent with a booster",
    "ascent_jettison": "Two-stage ascent with a fairing",
}

# LUNOPT's arguments for the examples where its default method does not converge: the start of the
# vacuum ascent is far from meeting the constraints. The Hessians by differences of the gradient get
# there; full BFGS updates are faster but do so with LUNOPT 0.24 only, not with 0.25.
_EXAMPLE_ARGUMENTS = {
    "ascent": {"method": "differences"},
}


class _Representer(SafeRepresenter):
    """YAML representer writing lists of scalars inline (``[main]``, ``[10 s, 70 s]``)."""

    def represent_list(self, data: list):
        """Represents a list, inline if it holds scalars only."""
        scalars = all(isinstance(x, (str, int, float, bool)) or x is None for x in data)
        return self.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=scalars or None)


_Representer.add_representer(list, _Representer.represent_list)


def _yaml() -> YAML:
    """Creates the YAML reader and writer of a document.

    It writes in the layout of :meth:`~midas.design.adonis.config.SimulatorConfig.to_yaml_string`:
    the keys in their order, lists of scalars inline and block sequences indented below their key.
    """
    yaml = YAML(typ="safe", pure=True)
    yaml.Representer = _Representer
    yaml.sort_base_mapping_type_on_output = False
    yaml.default_flow_style = False
    yaml.allow_unicode = True
    yaml.width = 100
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


DocPath = Tuple[Union[str, int], ...]
"""The path of a value in the document, e.g. ``("flight_phases", 0, "config", "name")``."""


@dataclass(frozen=True)
class Issue:
    """A problem of a document.

    Attributes
    ----------
    path : DocPath
        Path of the value the problem is about, ``()`` for the document as a whole.
    message : str
        Description of the problem.
    line : int | None
        Line of the YAML text, for a document that could not be read.
    """

    path: DocPath
    message: str
    line: Optional[int] = None


class YamlError(ValueError):
    """The YAML text of a configuration cannot be read.

    Attributes
    ----------
    line : int | None
        Line of the problem, from 1, None if unknown.
    """

    def __init__(self, message: str, line: Optional[int] = None):
        """Initializes the error with its message and line."""
        super().__init__(message)
        self.line = line


def load_yaml(text: str) -> Dict[str, Any]:
    """Reads the YAML text of a configuration.

    Parameters
    ----------
    text : str
        YAML text.

    Returns
    -------
    Dict[str, Any]
        The document, an empty one for an empty text.

    Raises
    ------
    :class:`YamlError`
        If the text is not YAML or not a mapping.
    """
    try:
        data = _yaml().load(text)
    except Exception as e:  # ruamel raises several types, all with a problem mark
        mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
        line = mark.line + 1 if mark is not None else None
        problem = getattr(e, "problem", None) or str(e)
        raise YamlError(
            f"Not valid YAML{f' (line {line})' if line else ''}: {problem}", line
        ) from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise YamlError("A configuration must be a mapping of sections (environment, vehicle, ...)")
    return data


def dump_yaml(data: Dict[str, Any]) -> str:
    """Writes a document as YAML text, as :meth:`SimulatorConfig.to_yaml_string` does."""
    import io

    stream = io.StringIO()
    _yaml().dump(data, stream)
    return stream.getvalue()


def get_at(data: Any, path: DocPath, default: Any = None) -> Any:
    """Returns the value at a path of a document, ``default`` if there is none."""
    node = data
    for key in path:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return default
    return node


def set_at(data: Any, path: DocPath, value: Any) -> None:
    """Sets the value at a path of a document, creating the mappings on the way.

    Raises
    ------
    KeyError
        If the path is empty or goes through a value that is not a mapping or a list.
    """
    if not path:
        raise KeyError("Cannot set the document itself")
    node = data
    for key, next_key in zip(path[:-1], path[1:], strict=True):
        if isinstance(node, dict):
            if not isinstance(node.get(key), (dict, list)):
                node[key] = [] if isinstance(next_key, int) else {}
            node = node[key]
        elif isinstance(node, list) and isinstance(key, int):
            node = node[key]
        else:
            raise KeyError(f"Cannot set {format_path(path)}: {key!r} is not in a mapping or list")
    node[path[-1]] = value


def delete_at(data: Any, path: DocPath) -> None:
    """Removes the value at a path of a document, if there is one."""
    parent = get_at(data, path[:-1])
    if isinstance(parent, dict):
        parent.pop(path[-1], None)
    elif isinstance(parent, list) and isinstance(path[-1], int) and path[-1] < len(parent):
        del parent[path[-1]]


def format_path(path: DocPath) -> str:
    """Returns a path as in YAML error messages, e.g. ``flight_phases[0].config.name``."""
    text = ""
    for key in path:
        text += f"[{key}]" if isinstance(key, int) else (f".{key}" if text else str(key))
    return text


def _is_envelope(node: Any) -> bool:
    """True for the ``type`` + ``config`` envelope of a configuration family."""
    return isinstance(node, dict) and "type" in node and set(node) <= {"type", "config"}


# Keys of pydantic error locations that name a member of a union, not a key of the document
_UNION_TAG = re.compile(r"^(str|int|float|bool|list|dict|tuple|none)$|\[|^[A-Z]")


def _document_path(data: Any, loc: Tuple[Union[str, int], ...]) -> DocPath:
    """Returns the document path of a location of the configuration models.

    The models leave out the ``config`` level of the envelopes, and union members add tags.
    """
    path: List[Union[str, int]] = []
    node = data
    for key in loc:
        if isinstance(key, str) and _UNION_TAG.search(key):
            if not (isinstance(node, dict) and key in node):
                continue
        while _is_envelope(node) and key not in ("type", "config"):
            path.append("config")
            node = node.get("config")
        path.append(key)
        node = get_at(node, (key,))
    return tuple(path)


_MODEL_PATH = re.compile(r"(\w+)|\[(\d+)\]")


def _parse_model_path(text: str) -> Tuple[Union[str, int], ...]:
    """Returns the location of a model path of ``validate_references``, e.g. ``a.b[0].c``."""
    return tuple(int(index) if index else name for name, index in _MODEL_PATH.findall(text))


_PREFIX = re.compile(r"^(Value error|Assertion failed), ")


def _issues(data: Dict[str, Any], error: ValidationError) -> List[Issue]:
    issues = []
    for item in error.errors():
        if item["type"] == "string_type" and isinstance(item.get("input"), (dict, list)):
            # The name of a union of a name and a model given inline, which is clearly not meant
            continue
        message = _PREFIX.sub("", item["msg"])
        if message.startswith("Invalid references:"):
            # One error with a line '<model path>: <message>' for every invalid reference
            for line in message.splitlines()[1:]:
                where, _, what = line.partition(": ")
                loc = tuple(item["loc"]) + _parse_model_path(where)
                issues.append(Issue(_document_path(data, loc), what))
            continue
        issues.append(Issue(_document_path(data, tuple(item["loc"])), message))
    return issues


def validate(data: Dict[str, Any]) -> List[Issue]:
    """Validates a document.

    Parameters
    ----------
    data : Dict[str, Any]
        The document, which is not changed.

    Returns
    -------
    List[:class:`Issue`]
        The problems of the document at their paths, empty for a valid configuration. Besides
        what midas refuses, the free parameters whose value is outside their bounds, which midas
        propagates but cannot optimise.
    """
    try:
        config = SimulatorConfig.from_dict(copy.deepcopy(data))
    except ValidationError as e:
        return _issues(data, e)
    except (ValueError, TypeError, KeyError) as e:
        return [Issue((), str(e))]
    return _start_outside_bounds(data, config)


def _start_outside_bounds(data: Dict[str, Any], config: SimulatorConfig) -> List[Issue]:
    """Returns the free parameters whose value is outside their bounds.

    midas accepts them, but an optimisation cannot start from them: ipopt, for one, refuses an
    initial guess outside the bounds.
    """
    issues = []
    for model_path, model in config.iter_children():
        if isinstance(model, EpochParameterConfig) and model.is_free and model.bounds:
            # The bounds of an epoch are times from it
            lower, upper = model.bounds
            if not to_si(lower) <= 0.0 <= to_si(upper):
                message = f"The bounds [{lower}, {upper}] of the epoch do not contain it, the "
                message += "times from it: an optimisation cannot start from it"
            else:
                continue
        elif isinstance(model, ParameterConfig) and model.is_free and model.bounds:
            lower, upper = model.bounds
            if not to_si(lower) <= to_si(model.value) <= to_si(upper):
                message = f"The value {model.value} is outside the bounds [{lower}, {upper}]: "
                message += "an optimisation cannot start from it"
            else:
                continue
        else:
            continue
        issues.append(Issue(_document_path(data, _parse_model_path(model_path)), message))
    return issues


def defined_names(data: Dict[str, Any]) -> Dict[str, List[str]]:
    r"""Returns the names a document defines, which references can name.

    Parameters
    ----------
    data : Dict[str, Any]
        The document.

    Returns
    -------
    Dict[str, List[str]]
        The names of the ``"stage"``\\ s of the vehicle, of the ``"aerodynamic_model"``\\ s and
        of the ``"flight_phase"``\\ s, in their order.
    """

    def names(items) -> List[str]:
        return [
            str(get_at(item, ("config", "name")) or get_at(item, ("name",)) or "") for item in items
        ]

    stages = get_at(data, ("vehicle", "stages")) or []
    phases = get_at(data, ("flight_phases",)) or []
    models = get_at(data, ("aerodynamic_models",)) or {}
    return {
        "stage": [
            str(get_at(stage, ("name",)) or "") for stage in stages if isinstance(stage, dict)
        ],
        "aerodynamic_model": [str(name) for name in models] if isinstance(models, dict) else [],
        "flight_phase": names(phase for phase in phases if isinstance(phase, dict)),
    }


def examples() -> Dict[str, Path]:
    """Returns the example configurations of ADONIS by name, e.g. ``"ascent"``.

    They are the test configurations that come with :mod:`midas.design.adonis`, none if the
    installed midas has none.
    """
    folder = Path(midas.design.adonis.__file__).resolve().parent / "tests" / "config"
    paths = {path.stem: path for path in sorted(folder.glob("*.yml"))}
    names = [name for name in _EXAMPLE_TITLES if name in paths]
    return {name: paths[name] for name in dict.fromkeys(names + list(paths))}


def example_title(name: str) -> str:
    """Returns the title of an example, e.g. ``"Vacuum ascent"``, by default its name."""
    return _EXAMPLE_TITLES.get(name, name)


def example_data(name: str) -> Dict[str, Any]:
    """Returns the document of an example, with LUNOPT as its solver if that is installed.

    The files of midas name ipopt, as midas also runs where LUNOPT is not available.
    """
    data = load_yaml(examples()[name].read_text())
    optimiser = data.get("optimiser")
    if optimiser and optimiser.get("algorithm") == "ipopt" and importlib.util.find_spec("lunopt"):
        optimiser["algorithm"] = "lunopt"
        if name in _EXAMPLE_ARGUMENTS:
            optimiser["constructor_arguments"] = dict(_EXAMPLE_ARGUMENTS[name])
    return data
