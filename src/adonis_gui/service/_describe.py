# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""Description of the configuration models for an editor.

:func:`describe` reads the fields of a configuration model from their annotations: a quantity
with its dimension, a parameter, the name of a stage, a ``type`` + ``config`` family, a list, ...
An editor renders a form from these descriptions, and :func:`default_data` gives the YAML data of
a new item, e.g. of a flight phase added to the list.
"""

from __future__ import annotations

import enum
import inspect
import re
import typing
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple, Type, Union

import annotated_types
from midas.design.adonis.config import (
    ConfigModel,
    Dimension,
    EpochParameterConfig,
    ParameterConfig,
    PolymorphicConfig,
    Reference,
)
from pydantic import BaseModel

__all__ = [
    "DimensionSpec",
    "FieldKind",
    "FieldSpec",
    "ModelHelp",
    "default_data",
    "default_model_data",
    "describe",
    "family_types",
    "lookup_type",
    "model_help",
]


class FieldKind(str, enum.Enum):
    """The kind of a field, which decides how an editor shows it."""

    TEXT = "text"
    """A string."""
    NUMBER = "number"
    """A float."""
    INTEGER = "integer"
    """An integer."""
    BOOL = "bool"
    """A boolean."""
    CHOICE = "choice"
    """One of the strings of :attr:`FieldSpec.choices`."""
    QUANTITY = "quantity"
    """A fixed value with a unit, e.g. ``"100 kg"``, of the :attr:`FieldSpec.dimension`."""
    PARAMETER = "parameter"
    """A value that may be optimised, of the :attr:`FieldSpec.dimension`."""
    REFERENCE = "reference"
    """The name of a stage or an aerodynamic model, see :attr:`FieldSpec.reference`."""
    MODEL = "model"
    """A nested model, :attr:`FieldSpec.model`."""
    FAMILY = "family"
    """A ``type`` + ``config`` envelope of the family :attr:`FieldSpec.model`."""
    LIST = "list"
    """A list of :attr:`FieldSpec.item`."""
    MAPPING = "mapping"
    """A mapping of names to :attr:`FieldSpec.item`."""
    DATA = "data"
    """Free-form YAML data, e.g. the ``optimiser`` section."""


@dataclass(frozen=True)
class DimensionSpec:
    """The physical dimension of a quantity or a parameter.

    Attributes
    ----------
    label : str
        Name of the dimension, e.g. ``"time"``.
    unit : str
        A unit of the dimension, e.g. ``"s"``, empty for a dimensionless number.
    example : str
        An example input, e.g. ``"20 s"``.
    """

    label: str
    unit: str
    example: str

    @classmethod
    def of(cls, dimension: Dimension) -> "DimensionSpec":
        """Returns the description of a dimension of the configuration layer."""
        return cls(dimension.label, dimension.reference_unit, dimension.example)

    @property
    def is_epoch(self) -> bool:
        """True for the epoch of an epoch parameter, whose bounds and scale are times."""
        return self == _EPOCH

    def check(self, value: Any) -> Optional[str]:
        """Returns why a value does not have this dimension, None if it has it."""
        try:
            Dimension(self.unit, self.label, self.example).check(value)
        except ValueError as e:
            return str(e)
        return None


@dataclass(frozen=True)
class FieldSpec:
    """The description of a field of a configuration model.

    Attributes
    ----------
    name : str
        Name of the field, its key in the YAML.
    kind : :class:`FieldKind`
        Kind of the field.
    required : bool
        True if the field must be given.
    optional : bool
        True if the field may be None (left out).
    default : Any
        YAML data of the default of a field that is not required.
    dimension : :class:`DimensionSpec` | None
        Dimension of a quantity or a parameter, None if it accepts any unit.
    choices : Tuple[str, ...]
        Values of a choice.
    reference : str | None
        What a reference names: ``"stage"`` or ``"aerodynamic_model"``.
    model : Type | None
        The model of a nested model, the family root of a family, and for a reference the model
        that may be given instead of a name (an aerodynamic model given inline).
    item : :class:`FieldSpec` | None
        The items of a list or a mapping.
    min_items : int
        Minimum number of items of a list.
    """

    name: str
    kind: FieldKind
    required: bool = True
    optional: bool = False
    default: Any = None
    dimension: Optional[DimensionSpec] = None
    choices: Tuple[str, ...] = ()
    reference: Optional[str] = None
    model: Optional[type] = None
    item: Optional["FieldSpec"] = None
    min_items: int = 0

    @property
    def title(self) -> str:
        """The name of the field for a label, e.g. ``"Dry mass"``."""
        return _title(self.name)


@dataclass(frozen=True)
class ModelHelp:
    """Help on a configuration model.

    Attributes
    ----------
    summary : str
        First paragraph of the docstring of the runtime class it configures, or of the model.
    example : str
        The YAML example of the model's docstring, empty if it has none.
    """

    summary: str
    example: str


def _title(name: str) -> str:
    text = name.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _strip_optional(annotation) -> Tuple[Any, bool]:
    """Returns the annotation without ``None`` and whether ``None`` was allowed."""
    if typing.get_origin(annotation) is Union:
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) < len(typing.get_args(annotation)):
            return (args[0] if len(args) == 1 else Union[tuple(args)]), True
    return annotation, False


def _metadata(annotation) -> Tuple[Any, List[Any]]:
    """Returns the type of an ``Annotated`` annotation and its metadata."""
    if typing.get_origin(annotation) is typing.Annotated:
        base, *metadata = typing.get_args(annotation)
        return base, list(metadata)
    return annotation, []


# The value of an epoch parameter (EpochParameterConfig), whose bounds and scale are times
_EPOCH = DimensionSpec("epoch", "", "2030-01-01T00:00:00 TDB")


def _dimension(metadata: List[Any]) -> Optional[DimensionSpec]:
    """Returns the dimension checked by an ``AfterValidator`` of a quantity or a parameter."""
    for item in metadata:
        owner = getattr(getattr(item, "func", None), "__self__", None)
        if isinstance(owner, Dimension):
            return DimensionSpec.of(owner)
    return None


def _min_items(metadata: List[Any]) -> int:
    return next((m.min_length for m in metadata if isinstance(m, annotated_types.MinLen)), 0)


def _spec(name: str, annotation, metadata: List[Any], required: bool, default: Any) -> FieldSpec:
    """Returns the description of a field from its annotation."""
    annotation, optional = _strip_optional(annotation)
    annotation, more = _metadata(annotation)
    metadata = list(metadata) + more
    common = dict(name=name, required=required, optional=optional, default=default)
    reference = next((m for m in metadata if isinstance(m, Reference)), None)
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if reference is not None:
        return FieldSpec(kind=FieldKind.REFERENCE, reference=reference.kind, **common)
    if origin is Union:
        # A name or a model given inline, e.g. an aerodynamic model
        named = [a for a in args if any(isinstance(m, Reference) for m in _metadata(a)[1])]
        models = [a for a in args if inspect.isclass(a) and issubclass(a, ConfigModel)]
        if named and models:
            kind = next(m for m in _metadata(named[0])[1] if isinstance(m, Reference)).kind
            return FieldSpec(kind=FieldKind.REFERENCE, reference=kind, model=models[0], **common)
        if set(args) <= {str, int, float}:
            return FieldSpec(kind=FieldKind.QUANTITY, dimension=_dimension(metadata), **common)
        raise TypeError(f"Field '{name}' has an annotation that cannot be described: {annotation}")
    if origin in (list, List, tuple, Tuple):
        item = _spec(name, args[0], [], True, None)
        return FieldSpec(kind=FieldKind.LIST, item=item, min_items=_min_items(metadata), **common)
    if origin in (dict, Dict):
        if args[1] is Any:
            return FieldSpec(kind=FieldKind.DATA, **common)
        return FieldSpec(
            kind=FieldKind.MAPPING, item=_spec(name, args[1], [], True, None), **common
        )
    if origin is typing.Literal:
        return FieldSpec(kind=FieldKind.CHOICE, choices=tuple(str(a) for a in args), **common)
    if inspect.isclass(annotation):
        if issubclass(annotation, ParameterConfig):
            return FieldSpec(kind=FieldKind.PARAMETER, dimension=_dimension(metadata), **common)
        if issubclass(annotation, EpochParameterConfig):
            return FieldSpec(kind=FieldKind.PARAMETER, dimension=_EPOCH, **common)
        if issubclass(annotation, PolymorphicConfig):
            return FieldSpec(kind=FieldKind.FAMILY, model=annotation, **common)
        if issubclass(annotation, BaseModel):
            return FieldSpec(kind=FieldKind.MODEL, model=annotation, **common)
        if issubclass(annotation, enum.Enum):
            choices = tuple(str(member.value) for member in annotation)
            return FieldSpec(kind=FieldKind.CHOICE, choices=choices, **common)
        if annotation is bool:
            return FieldSpec(kind=FieldKind.BOOL, **common)
        if annotation is int:
            return FieldSpec(kind=FieldKind.INTEGER, **common)
        if annotation is float:
            return FieldSpec(kind=FieldKind.NUMBER, **common)
        if annotation is str:
            return FieldSpec(kind=FieldKind.TEXT, **common)
    if annotation is Any:
        return FieldSpec(kind=FieldKind.DATA, **common)
    raise TypeError(f"Field '{name}' has an annotation that cannot be described: {annotation}")


def _yaml_default(value: Any) -> Any:
    """Returns the YAML data of the default of a field."""
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, BaseModel):
        return value.model_dump()
    return value


@lru_cache(maxsize=None)
def _describe(model: type) -> Tuple[FieldSpec, ...]:
    specs = []
    for name, info in model.model_fields.items():
        required = info.is_required()
        default = None if required else _yaml_default(info.get_default(call_default_factory=True))
        specs.append(_spec(name, info.annotation, info.metadata, required, default))
    return tuple(specs)


def describe(model: Type[ConfigModel]) -> List[FieldSpec]:
    """Returns the descriptions of the fields of a configuration model, in their order.

    Parameters
    ----------
    model : Type[ConfigModel]
        A configuration model, for a family one of its registered types.

    Returns
    -------
    List[:class:`FieldSpec`]
        The fields of the model.

    Raises
    ------
    TypeError
        If the annotation of a field is not one that an editor can show.
    """
    return list(_describe(model))


def family_types(root: Type[PolymorphicConfig]) -> List[str]:
    """Returns the registered type names of a family, e.g. ``["Coast", "Event", "Powered"]``."""
    return root.available_types()


def lookup_type(root: Type[PolymorphicConfig], type_name: str) -> Type[PolymorphicConfig]:
    """Returns the model registered under a type name of a family.

    Raises
    ------
    ValueError
        If the family has no such type.
    """
    return root.lookup(type_name)


_CLASS_REFERENCE = re.compile(r":class:`~?(?P<path>[\w.]+)`")


def _first_paragraph(doc: Optional[str]) -> str:
    text = inspect.cleandoc(doc or "")
    paragraph = text.split("\n\n")[0]
    paragraph = _CLASS_REFERENCE.sub(lambda m: m["path"].rsplit(".", 1)[-1], paragraph)
    paragraph = re.sub(r":\w+:`~?([^`]+)`", lambda m: m[1].rsplit(".", 1)[-1], paragraph)
    return " ".join(paragraph.split())


def _example(doc: Optional[str]) -> str:
    text = inspect.cleandoc(doc or "")
    match = re.search(r"\.\. code-block:: yaml\n\n((?:[ \t]+.*\n?|\n)+)", text)
    return inspect.cleandoc(match[1]) if match else ""


@lru_cache(maxsize=None)
def model_help(model: type) -> ModelHelp:
    """Returns the help on a configuration model.

    The summary is taken from the runtime class that the model configures (``Configuration of
    :class:`~midas.design.adonis.X```), else from the model.

    Parameters
    ----------
    model : type
        A configuration model.

    Returns
    -------
    :class:`ModelHelp`
        Its summary and YAML example.
    """
    import midas.design.adonis as adonis

    doc = model.__doc__
    summary = _first_paragraph(doc)
    match = _CLASS_REFERENCE.search(inspect.cleandoc(doc or "").split("\n\n")[0])
    if match:
        runtime = getattr(adonis, match["path"].rsplit(".", 1)[-1], None)
        if runtime is not None and runtime.__doc__:
            summary = _first_paragraph(runtime.__doc__)
    return ModelHelp(summary, _example(doc))


# Placeholder values of new items, by field name, where the example of the dimension is not apt
_NEW_VALUES = {
    "central_body": "Earth",
    "body": "Earth",
    "axes": "ICRF",
    "epoch": "0.0 TDB",
    "name": "",
}


# Type of a new member of a family, where the first in alphabetical order is not the usual one
_PREFERRED_TYPES = {
    "InterfacePoint": "Surface",
    "FlightPhase": "Powered",
    "StopCondition": "DeltaTime",
    "SteeringLaw": "Vertical",
    "Engine": "Simple",
}


def default_data(spec: FieldSpec) -> Any:
    """Returns the YAML data of a new value of a field, e.g. for a required field of a new item.

    Quantities and parameters get the example of their dimension, families their first type.
    The data is a starting point for editing, not necessarily valid (an empty name is not).

    Parameters
    ----------
    spec : :class:`FieldSpec`
        The field.

    Returns
    -------
    Any
        The YAML data.
    """
    if spec.name in _NEW_VALUES and spec.kind == FieldKind.TEXT:
        return _NEW_VALUES[spec.name]
    if spec.kind in (FieldKind.QUANTITY, FieldKind.PARAMETER):
        if spec.name == "epoch":
            return _NEW_VALUES["epoch"]
        return spec.dimension.example if spec.dimension else "0"
    if spec.kind == FieldKind.TEXT:
        return ""
    if spec.kind == FieldKind.REFERENCE:
        return ""
    if spec.kind in (FieldKind.NUMBER, FieldKind.INTEGER):
        return 0
    if spec.kind == FieldKind.BOOL:
        return False
    if spec.kind == FieldKind.CHOICE:
        return spec.choices[0] if spec.choices else ""
    if spec.kind == FieldKind.MODEL:
        return default_model_data(spec.model)
    if spec.kind == FieldKind.FAMILY:
        types = family_types(spec.model)
        preferred = _PREFERRED_TYPES.get(spec.model.family_name)
        type_name = preferred if preferred in types else types[0]
        return {"type": type_name, "config": default_model_data(lookup_type(spec.model, type_name))}
    if spec.kind == FieldKind.LIST:
        return [default_data(spec.item) for _ in range(spec.min_items)]
    if spec.kind in (FieldKind.MAPPING, FieldKind.DATA):
        return {}
    raise ValueError(f"No default for a field of kind {spec.kind}")


def default_model_data(model: Type[ConfigModel]) -> Dict[str, Any]:
    """Returns the YAML data of a new model: its required fields, see :func:`default_data`."""
    return {spec.name: default_data(spec) for spec in describe(model) if spec.required}
