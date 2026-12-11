# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""Forms of the editor, rendered from the description of the configuration models."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence

from nicegui import ui

from ._session import Session
from .service import (
    DocPath,
    FieldKind,
    FieldSpec,
    default_data,
    default_model_data,
    describe,
    dump_yaml,
    family_types,
    format_path,
    load_yaml,
    lookup_type,
    model_help,
    parameter_data,
    parameter_parts,
)

__all__ = [
    "Form",
    "with_algorithm",
]

_MISSING = object()

# Kinds shown as one input in the grid of a form; the others take the whole width
_SIMPLE = {
    FieldKind.TEXT,
    FieldKind.NUMBER,
    FieldKind.INTEGER,
    FieldKind.BOOL,
    FieldKind.CHOICE,
    FieldKind.QUANTITY,
}

_BODIES = ["Sun", "Mercury", "Venus", "Earth", "Moon", "Mars", "Jupiter", "Saturn"]

_SOLVERS = ["ipopt", "worhp", "snopt", "nlopt", "optgra", "lunopt"]

# A metis problem has no Hessians: LUNOPT converges with their differences, not with the
# limited-memory BFGS updates its default method takes for such a problem
_LUNOPT_ARGUMENTS = {"method": "differences"}

_OPTIMISER_FIELDS = ("algorithm", "verbosity", "con_tol", "max_restarts", "raise_evolve_exceptions")


def _text(value: Any) -> str:
    if value is None or value is _MISSING:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _number_or_text(text: str) -> Any:
    """Returns a number for a number without a unit, else the text."""
    try:
        number = float(text)
    except ValueError:
        return text
    return (
        int(number)
        if number.is_integer() and "." not in text and "e" not in text.lower()
        else number
    )


def _is_table(model) -> bool:
    """True for a model whose fields are all lists of quantities, shown as a table."""
    specs = describe(model)
    return bool(specs) and all(
        s.kind == FieldKind.LIST and s.item.kind == FieldKind.QUANTITY for s in specs
    )


class Form:
    """Renders forms of parts of the document of a session and shows the problems of each field.

    Parameters
    ----------
    session : :class:`~adonis_gui._session.Session`
        The session whose document the forms edit.
    """

    def __init__(self, session: Session):
        """Initializes the forms of a session."""
        self.session = session
        self._errors: Dict[DocPath, List[Callable[[Optional[str]], None]]] = {}
        self._absorbing: set = set()
        self._section: DocPath = ()
        self._own_only = False
        self._banner: Optional[ui.column] = None

    # ------------------------------------------------------------------------------------------
    # Errors
    # ------------------------------------------------------------------------------------------

    def reset(self, section: DocPath, own_only: bool = False):
        """Forgets the fields of the previous form; call before rendering a new one.

        Parameters
        ----------
        section : DocPath
            Path of the part of the document the form shows.
        own_only : bool, optional
            True to list in the banner only the problems of the section itself, not those of the
            parts below it, e.g. for a list whose items have forms of their own.
        """
        self._errors.clear()
        self._absorbing.clear()
        self._section = tuple(section)
        self._own_only = own_only
        self._banner = None

    def _register(self, path: DocPath, show: Callable[[Optional[str]], None], absorb: bool = False):
        """Shows the problems of a path at a field; ``absorb`` shows those below it as well."""
        self._errors.setdefault(tuple(path), []).append(show)
        if absorb:
            self._absorbing.add(tuple(path))

    def _field_of(self, path: DocPath) -> Optional[DocPath]:
        """Returns the registered path that shows the problems of a path, if any."""
        if path in self._errors:
            return path
        for length in range(len(path) - 1, 0, -1):
            if path[:length] in self._absorbing:
                return path[:length]
        return None

    def _input_error(self, element) -> Callable[[Optional[str]], None]:
        def show(message: Optional[str]):
            element.error = message

        return show

    def banner(self):
        """Renders the place of the problems of the form that no field shows.

        :meth:`show_errors` fills it.
        """
        self._banner = ui.column().classes("w-full gap-1")

    def show_errors(self):
        """Shows the current problems of the document at their fields and in the banner."""
        messages: Dict[DocPath, List[str]] = {}
        unshown = []
        for issue in self.session.issues_under(self._section):
            field = self._field_of(issue.path)
            if field is None:
                unshown.append(issue)
                continue
            where = format_path(issue.path[len(field) :])
            messages.setdefault(field, []).append(
                f"{where}: {issue.message}" if where else issue.message
            )
        for path, shows in self._errors.items():
            text = "; ".join(messages.get(path, [])) or None
            for show in shows:
                show(text)
        if self._banner is None:
            return
        self._banner.clear()
        if self._own_only:
            unshown = [issue for issue in unshown if issue.path == self._section]
        with self._banner:
            for issue in unshown:
                where = format_path(issue.path[len(self._section) :]) or "this section"
                with ui.row().classes("items-start gap-2 no-wrap text-negative"):
                    ui.icon("error_outline", size="18px")
                    ui.label(f"{where}: {issue.message}").classes("text-body2")

    # ------------------------------------------------------------------------------------------
    # Changes
    # ------------------------------------------------------------------------------------------

    def _set(self, path: DocPath, value: Any, structure: bool = False):
        self.session.set(tuple(path), value, structure=structure)

    # ------------------------------------------------------------------------------------------
    # Models
    # ------------------------------------------------------------------------------------------

    def help(self, model):
        """Renders a button with the help on a model: its summary and its YAML example."""
        info = model_help(model)
        if not info.summary and not info.example:
            return
        with ui.button(icon="help_outline").props("flat dense round size=sm color=grey-7"):
            with ui.menu().classes("q-pa-md").style("max-width: 560px"):
                if info.summary:
                    ui.label(info.summary).classes("text-body2")
                if info.example:
                    ui.label("Example").classes("text-caption text-grey-7 q-mt-sm")
                    ui.code(info.example, language="yaml").classes("w-full text-xs")

    def fields(self, model, path: DocPath, skip: Sequence[str] = ()):
        """Renders the fields of a model at a path of the document."""
        specs = [spec for spec in describe(model) if spec.name not in skip]
        if _is_table(model):
            self._table(specs, path)
            return
        group: List[FieldSpec] = []

        def flush():
            if group:
                with (
                    ui.element("div")
                    .classes("w-full grid gap-x-4 gap-y-1")
                    .style("grid-template-columns: repeat(auto-fill, minmax(230px, 1fr))")
                ):
                    for spec in group:
                        self.field(spec, path + (spec.name,))
                group.clear()

        for spec in specs:
            if (
                spec.kind in _SIMPLE
                or (spec.kind == FieldKind.REFERENCE and spec.model is None)
                or (
                    spec.kind == FieldKind.LIST
                    and spec.item.kind in (FieldKind.REFERENCE, FieldKind.TEXT)
                )
            ):
                group.append(spec)
            else:
                flush()
                self.field(spec, path + (spec.name,))
        flush()

    def field(self, spec: FieldSpec, path: DocPath):
        """Renders one field."""
        value = self.session.get(path, _MISSING)
        kind = spec.kind
        if kind == FieldKind.TEXT:
            self._text(spec, path, value)
        elif kind in (FieldKind.NUMBER, FieldKind.INTEGER):
            self._number(spec, path, value)
        elif kind == FieldKind.BOOL:
            self._bool(spec, path, value)
        elif kind == FieldKind.CHOICE:
            self._choice(spec, path, value)
        elif kind == FieldKind.QUANTITY:
            self._quantity(spec, path, value)
        elif kind == FieldKind.PARAMETER:
            self._parameter(spec, path, value)
        elif kind == FieldKind.REFERENCE:
            self._reference(spec, path, value)
        elif kind == FieldKind.MODEL:
            self._model(spec, path, value)
        elif kind == FieldKind.FAMILY:
            self.family(spec, path, value)
        elif kind == FieldKind.LIST:
            self._list(spec, path, value)
        else:
            self._data(spec, path, value)

    # ------------------------------------------------------------------------------------------
    # Simple fields
    # ------------------------------------------------------------------------------------------

    def _hint(self, spec: FieldSpec) -> str:
        parts = []
        if spec.dimension is not None and spec.dimension.unit:
            parts.append(f"{spec.dimension.label}, e.g. {spec.dimension.example}")
        if not spec.required:
            parts.append(
                f"default {_text(spec.default)}" if spec.default is not None else "optional"
            )
        return "; ".join(parts)

    def _text(self, spec: FieldSpec, path: DocPath, value: Any, on_value=None):
        element = ui.input(spec.title, value=_text(value)).props("dense outlined stack-label")
        if spec.required:
            element.props["placeholder"] = _NEW_PLACEHOLDER.get(spec.name, "")
        hint = self._hint(spec)
        if hint:
            element.props["hint"] = hint
        if spec.name in ("body", "central_body"):
            element.set_autocomplete(_BODIES)

        def changed(e):
            text = (e.value or "").strip()
            if on_value is not None:
                on_value(text)
            else:
                self._set(path, text if (text or spec.required) else None)

        element.on_value_change(changed)
        self._register(path, self._input_error(element))
        return element

    def _number(self, spec: FieldSpec, path: DocPath, value: Any):
        number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        element = ui.number(
            spec.title,
            value=number,
            placeholder=_text(spec.default) if spec.default is not None else None,
            format="%d" if spec.kind == FieldKind.INTEGER else None,
        ).props("dense outlined stack-label")

        def changed(e):
            if e.value is None:
                self._set(path, None if not spec.required else 0)
            else:
                self._set(path, int(e.value) if spec.kind == FieldKind.INTEGER else float(e.value))

        element.on_value_change(changed)
        self._register(path, self._input_error(element))

    def _bool(self, spec: FieldSpec, path: DocPath, value: Any):
        current = value if isinstance(value, bool) else bool(spec.default)
        element = ui.switch(spec.title, value=current)
        element.on_value_change(lambda e: self._set(path, bool(e.value)))

    def _choice(self, spec: FieldSpec, path: DocPath, value: Any):
        options = list(spec.choices)
        current = (
            _text(value)
            if value is not _MISSING
            else (_text(spec.default) if spec.default else None)
        )
        if current and current not in options:
            options.append(current)
        element = ui.select(options, label=spec.title, value=current).props(
            "dense outlined options-dense stack-label"
        )
        element.on_value_change(lambda e: self._set(path, e.value))
        self._register(path, self._input_error(element))

    def _quantity(self, spec: FieldSpec, path: DocPath, value: Any):
        element = ui.input(spec.title, value=_text(value)).props("dense outlined stack-label")
        # The example of a required quantity shows the expected unit; an optional one is empty
        if spec.required and spec.dimension is not None:
            element.props["placeholder"] = spec.dimension.example
        hint = self._hint(spec)
        if hint:
            element.props["hint"] = hint

        def changed(e):
            text = (e.value or "").strip()
            if not text:
                self._set(path, None if not spec.required else "")
            elif spec.dimension is None or not spec.dimension.unit:
                self._set(path, _number_or_text(text))
            else:
                self._set(path, text)

        element.on_value_change(changed)
        self._register(path, self._input_error(element))

    # ------------------------------------------------------------------------------------------
    # Parameters
    # ------------------------------------------------------------------------------------------

    def _parameter(self, spec: FieldSpec, path: DocPath, value: Any):
        absent = value is _MISSING or value is None
        parts = parameter_parts(None if absent else value)
        state = {"parts": parts}
        unit = spec.dimension.example if spec.dimension else ""
        epoch = spec.dimension is not None and spec.dimension.is_epoch

        with (
            ui.element("div")
            .classes("w-full grid gap-x-2 items-start q-mb-xs")
            .style(
                "grid-template-columns: 118px minmax(90px, 1.3fr) 68px minmax(70px, 1fr)"
                " minmax(70px, 1fr) minmax(60px, 0.8fr)"
            )
        ):
            with ui.column().classes("gap-0"):
                ui.label(spec.title).classes("text-body2 text-weight-medium q-mt-sm")
                caption = spec.dimension.label if spec.dimension else ""
                if not spec.required:
                    caption += ", optional" if caption else "optional"
                ui.label(caption).classes("text-caption text-grey-7")
            value_input = ui.input("Value", value=parts.value).props("dense outlined stack-label")
            if spec.required:
                value_input.props["placeholder"] = unit
            if epoch:
                # An epoch takes the whole row, its free switch, bounds and scale the next one
                value_input.style("grid-column: 2 / span 5")
                ui.element("div")
                ui.element("div")
            free = ui.switch("Free", value=parts.free).props("dense").classes("q-mt-sm")
            free.tooltip(
                "Free for the optimisation: the optimiser changes it between its lower and "
                "upper bounds"
            )
            lower = ui.input("Lower", value=parts.lower).props("dense outlined stack-label")
            upper = ui.input("Upper", value=parts.upper).props("dense outlined stack-label")
            scale = ui.input("Scale", value=parts.scale).props("dense outlined stack-label")
            extras = [lower, upper, scale]
            if epoch:
                # The bounds of an epoch are times from it, its scale a time
                for element, example in ((lower, "-6 hour"), (upper, "6 hour"), (scale, "600 s")):
                    element.props["placeholder"] = example
                    element.tooltip("A time from the epoch, e.g. " + example)

            def show_free(is_free: bool):
                for element in extras:
                    element.set_enabled(is_free)
                    element.classes(
                        remove="opacity-40" if is_free else "", add="" if is_free else "opacity-40"
                    )

            show_free(parts.free)

            def write(**changes):
                new = state["parts"].with_(**changes)
                state["parts"] = new
                if not new.value.strip():
                    self._set(path, None if not spec.required else "")
                    return
                self._set(path, parameter_data(new))

            value_input.on_value_change(lambda e: write(value=e.value or ""))
            lower.on_value_change(lambda e: write(lower=e.value or ""))
            upper.on_value_change(lambda e: write(upper=e.value or ""))
            scale.on_value_change(lambda e: write(scale=e.value or ""))

            def toggle(e):
                show_free(bool(e.value))
                write(free=bool(e.value))

            free.on_value_change(toggle)

        self._register(path, self._input_error(value_input), absorb=True)

    # ------------------------------------------------------------------------------------------
    # References
    # ------------------------------------------------------------------------------------------

    def _reference_select(self, spec: FieldSpec, path: DocPath, value: Any, label: str):
        names = self.session.names().get(spec.reference, [])
        current = _text(value) if isinstance(value, str) else None
        options = list(dict.fromkeys(names + ([current] if current else [])))
        element = ui.select(options, label=label, value=current).props(
            "dense outlined options-dense stack-label"
        )
        element.on_value_change(lambda e: self._set(path, e.value))
        self._register(path, self._input_error(element))
        return element

    def _reference(self, spec: FieldSpec, path: DocPath, value: Any):
        if spec.model is None:
            self._reference_select(spec, path, value, spec.title)
            return
        # A name, or a model given inline
        mode = (
            "none"
            if value is _MISSING or value is None
            else ("named" if isinstance(value, str) else "inline")
        )
        options = {"named": "By name", "inline": "Inline"}
        if not spec.required:
            options = {"none": "None", **options}
        with ui.card().classes("w-full q-pa-sm").props("flat bordered"):
            with ui.row().classes("items-center w-full gap-3"):
                ui.label(spec.title).classes("text-subtitle2")
                toggle = ui.toggle(options, value=mode).props("dense no-caps unelevated")

                def switch(e):
                    names = self.session.names().get(spec.reference, [])
                    if e.value == "none":
                        self._set(path, None, structure=True)
                    elif e.value == "named":
                        self._set(path, names[0] if names else "", structure=True)
                    else:
                        self._set(path, default_model_data(spec.model), structure=True)

                toggle.on_value_change(switch)
            if mode == "named":
                self._reference_select(spec, path, value, "Name").classes("w-64")
            elif mode == "inline":
                self.fields(spec.model, path)

    # ------------------------------------------------------------------------------------------
    # Nested models and families
    # ------------------------------------------------------------------------------------------

    def _absent(self, spec: FieldSpec, path: DocPath):
        """Renders a button that adds an optional section that is not in the document."""
        ui.button(
            f"Add {spec.title.lower()}",
            icon="add",
            on_click=lambda: self._set(path, default_data(spec), structure=True),
        ).props("flat dense no-caps color=primary")

    def _model(self, spec: FieldSpec, path: DocPath, value: Any):
        if value is _MISSING or value is None:
            if not spec.required:
                self._absent(spec, path)
                return
        with ui.card().classes("w-full q-pa-sm").props("flat bordered"):
            with ui.row().classes("items-center w-full"):
                ui.label(spec.title).classes("text-subtitle2")
                ui.space()
                if not spec.required:
                    ui.button(
                        icon="close", on_click=lambda: self._set(path, None, structure=True)
                    ).props("flat dense round size=sm").tooltip(f"Remove the {spec.title.lower()}")
            self.fields(spec.model, path)

    def family(
        self,
        spec: FieldSpec,
        path: DocPath,
        value: Any,
        title: Optional[str] = None,
        card: bool = True,
    ):
        """Renders a ``type`` + ``config`` envelope: a type selector and the fields of the type."""
        if value is _MISSING or value is None:
            if not spec.required:
                self._absent(spec, path)
                return
            value = {}
        type_name = value.get("type") if isinstance(value, dict) else None
        types = family_types(spec.model)
        model = None
        if type_name in types:
            model = lookup_type(spec.model, type_name)
        container = (
            ui.card().classes("w-full q-pa-sm").props("flat bordered")
            if card
            else ui.column().classes("w-full gap-2")
        )
        with container:
            with ui.row().classes("items-center w-full gap-3 no-wrap"):
                ui.label(title or spec.title).classes("text-subtitle2")
                options = list(types) + (
                    [type_name] if type_name and type_name not in types else []
                )
                select = (
                    ui.select(options, label="Type", value=type_name)
                    .props("dense outlined options-dense stack-label")
                    .classes("w-44")
                )
                select.on_value_change(lambda e: self._change_type(spec, path, e.value))
                self._register(path, self._input_error(select))
                self._register(path + ("type",), self._input_error(select))
                if model is not None:
                    self.help(model)
                ui.space()
                if not spec.required:
                    ui.button(
                        icon="close", on_click=lambda: self._set(path, None, structure=True)
                    ).props("flat dense round size=sm").tooltip(f"Remove the {spec.title.lower()}")
            if model is not None:
                self.fields(model, path + ("config",))

    def _change_type(self, spec: FieldSpec, path: DocPath, type_name: str):
        old = self.session.get(path) or {}
        if isinstance(old, dict) and old.get("type") == type_name:
            return
        model = lookup_type(spec.model, type_name)
        config = default_model_data(model)
        # Keep the values that the new type has as well, e.g. the name of a phase
        old_config = old.get("config") if isinstance(old, dict) else None
        if isinstance(old_config, dict):
            names = {s.name for s in describe(model)}
            for key, item in old_config.items():
                if key in names:
                    config[key] = item
        self._set(path, {"type": type_name, "config": config}, structure=True)

    # ------------------------------------------------------------------------------------------
    # Lists and tables
    # ------------------------------------------------------------------------------------------

    def _list(self, spec: FieldSpec, path: DocPath, value: Any):
        items = value if isinstance(value, list) else []
        item = spec.item
        if item.kind == FieldKind.REFERENCE:
            names = self.session.names().get(item.reference, [])
            options = list(dict.fromkeys(names + [str(v) for v in items]))
            element = ui.select(
                options, label=spec.title, value=[str(v) for v in items], multiple=True
            ).props("dense outlined use-chips options-dense stack-label")
            element.on_value_change(lambda e: self._set(path, list(e.value or [])))
            self._register(path, self._input_error(element))
            return
        if item.kind == FieldKind.TEXT:
            options = list(dict.fromkeys(_BODIES + [str(v) for v in items]))
            element = ui.select(
                options,
                label=spec.title,
                value=[str(v) for v in items],
                multiple=True,
                new_value_mode="add-unique",
                with_input=True,
            ).props("dense outlined use-chips options-dense stack-label")
            element.on_value_change(
                lambda e: self._set(
                    path, list(e.value or []) or (None if not spec.required else [])
                )
            )
            self._register(path, self._input_error(element))
            return
        if item.kind == FieldKind.QUANTITY:
            element = (
                ui.input(spec.title, value=", ".join(_text(v) for v in items))
                .props("dense outlined stack-label")
                .classes("w-full")
            )
            element.props["hint"] = "Comma-separated values"

            def changed(e):
                values = [
                    _number_or_text(t.strip()) for t in (e.value or "").split(",") if t.strip()
                ]
                self._set(path, values)

            element.on_value_change(changed)
            self._register(path, self._input_error(element))
            return
        # Lists of models or families, each item in a card
        with ui.column().classes("w-full gap-2"):
            ui.label(spec.title).classes("text-subtitle2")
            for index in range(len(items)):
                with ui.row().classes("w-full items-start no-wrap gap-1"):
                    with ui.column().classes("grow"):
                        self.field(
                            FieldSpec(
                                name=f"{spec.name} {index + 1}", kind=item.kind, model=item.model
                            ),
                            path + (index,),
                        )
                    ui.button(
                        icon="delete_outline",
                        on_click=lambda i=index: self.session.remove_item(path, i),
                    ).props("flat dense round size=sm")
            ui.button(
                f"Add to {spec.title.lower()}",
                icon="add",
                on_click=lambda: self.session.add_item(path, default_data(item)),
            ).props("flat dense no-caps")

    def _table(self, specs: List[FieldSpec], path: DocPath):
        """Renders a model of lists of quantities of equal length as a table, one row per index."""
        columns = {spec.name: self.session.get(path + (spec.name,)) or [] for spec in specs}
        rows = max((len(v) for v in columns.values()), default=0)
        with ui.column().classes("w-full gap-1"):
            with (
                ui.element("div")
                .classes("grid gap-x-2 gap-y-1 items-center")
                .style(
                    f"grid-template-columns: 28px repeat({len(specs)}, minmax(110px, 180px)) 32px"
                )
            ):
                ui.label("#").classes("text-caption text-grey-7")
                for spec in specs:
                    unit = spec.item.dimension.unit if spec.item.dimension else ""
                    ui.label(f"{spec.title}{f' [{unit}]' if unit else ''}").classes(
                        "text-caption text-weight-medium"
                    )
                ui.label("")
                for row in range(rows):
                    ui.label(str(row + 1)).classes("text-caption text-grey-7")
                    for spec in specs:
                        values = columns[spec.name]
                        unit = spec.item.dimension.unit if spec.item.dimension else ""
                        cell = ui.input(
                            value=_text(values[row]) if row < len(values) else ""
                        ).props("dense outlined")
                        cell.on_value_change(
                            lambda e, name=spec.name, r=row, plain=not unit: self._set_cell(
                                path + (name,), r, e.value, plain
                            )
                        )
                        self._register(path + (spec.name, row), self._input_error(cell))
                    ui.button(
                        icon="close", on_click=lambda r=row: self._remove_row(path, specs, r)
                    ).props("flat dense round size=sm")
            with ui.row().classes("gap-2"):
                ui.button("Add row", icon="add", on_click=lambda: self._add_row(path, specs)).props(
                    "flat dense no-caps"
                )

    def _set_cell(self, path: DocPath, row: int, text: str, dimensionless: bool):
        values = list(self.session.get(path) or [])
        while len(values) <= row:
            values.append("")
        text = (text or "").strip()
        values[row] = _number_or_text(text) if dimensionless else text
        self._set(path, values)

    def _add_row(self, path: DocPath, specs: List[FieldSpec]):
        value = dict(self.session.get(path) or {})
        for spec in specs:
            values = list(value.get(spec.name) or [])
            values.append(
                values[-1]
                if values
                else (
                    spec.item.dimension.example
                    if spec.item.dimension and spec.item.dimension.unit
                    else 0
                )
            )
            value[spec.name] = values
        self._set(path, value, structure=True)

    def _remove_row(self, path: DocPath, specs: List[FieldSpec], row: int):
        value = dict(self.session.get(path) or {})
        for spec in specs:
            values = list(value.get(spec.name) or [])
            if row < len(values):
                del values[row]
            value[spec.name] = values
        self._set(path, value, structure=True)

    # ------------------------------------------------------------------------------------------
    # Free-form data
    # ------------------------------------------------------------------------------------------

    def _data(self, spec: FieldSpec, path: DocPath, value: Any):
        self.yaml_block(spec.title, path, value if isinstance(value, dict) else {})

    def yaml_block(
        self, title: str, path: DocPath, value: Dict[str, Any], keep: Sequence[str] = ()
    ):
        """Renders a mapping of the document as YAML text, e.g. options of a solver.

        Parameters
        ----------
        title : str
            Label of the block.
        path : DocPath
            Path of the mapping.
        value : Dict[str, Any]
            The keys shown in the block.
        keep : Sequence[str], optional
            Keys of the mapping that are edited elsewhere and kept as they are.
        """
        ui.label(title).classes("text-subtitle2")
        text = dump_yaml(value) if value else ""
        editor = (
            ui.codemirror(text, language="YAML")
            .classes("w-full border rounded")
            .style("min-height: 120px")
        )
        message = ui.label("").classes("text-negative text-caption")

        def changed(e):
            try:
                data = load_yaml(e.value or "")
            except ValueError as error:
                message.set_text(str(error))
                return
            message.set_text("")
            current = self.session.get(path) or {}
            merged = {
                key: current[key] for key in keep if isinstance(current, dict) and key in current
            }
            merged.update(data)
            self._set(path, merged or None)

        editor.on_value_change(changed)

    def optimiser(self, path: DocPath = ("optimiser",)):
        """Renders the ``optimiser`` section: the solver, its main settings and its options."""
        value = self.session.get(path)
        if not isinstance(value, dict):
            with ui.column().classes("gap-2"):
                ui.label("No optimiser section: the default solver is used.").classes(
                    "text-body2 text-grey-8"
                )
                ui.button(
                    "Add an optimiser section",
                    icon="add",
                    on_click=lambda: self._set(
                        path, {"algorithm": "ipopt", "verbosity": 0}, structure=True
                    ),
                ).props("flat dense no-caps")
                return
        with (
            ui.element("div")
            .classes("w-full grid gap-x-4 gap-y-1")
            .style("grid-template-columns: repeat(auto-fill, minmax(200px, 1fr))")
        ):
            algorithm = value.get("algorithm")
            options = list(dict.fromkeys(_SOLVERS + ([algorithm] if algorithm else [])))
            select = ui.select(
                options,
                label="Algorithm",
                value=algorithm,
                new_value_mode="add-unique",
                with_input=True,
            ).props("dense outlined options-dense stack-label")
            select.on_value_change(lambda e: self._set_algorithm(path, e.value))
            self._register(path, self._input_error(select))
            self._register(path + ("algorithm",), self._input_error(select))
            for name, label, kind in (
                ("verbosity", "Verbosity", FieldKind.INTEGER),
                ("con_tol", "Constraint tolerance", FieldKind.NUMBER),
                ("max_restarts", "Restarts", FieldKind.INTEGER),
            ):
                self._number(
                    FieldSpec(name=label, kind=kind, required=False),
                    path + (name,),
                    value.get(name, _MISSING),
                )
            self._bool(
                FieldSpec(
                    name="Raise evolve exceptions",
                    kind=FieldKind.BOOL,
                    required=False,
                    default=False,
                ),
                path + ("raise_evolve_exceptions",),
                value.get("raise_evolve_exceptions", _MISSING),
            )
        others = {key: item for key, item in value.items() if key not in _OPTIMISER_FIELDS}
        self.yaml_block(
            "Solver options (constructor_arguments, numeric_options, integer_options, ...)",
            path,
            others,
            keep=_OPTIMISER_FIELDS,
        )
        ui.button(
            icon="delete_outline",
            text="Remove the optimiser section",
            on_click=lambda: self._set(path, None, structure=True),
        ).props("flat dense no-caps color=grey-8")

    def _set_algorithm(self, path: DocPath, algorithm: Optional[str]):
        """Sets the solver, with LUNOPT's method for adonis problems by default."""
        section = self.session.get(path) or {}
        new = with_algorithm(section, algorithm)
        if new.get("constructor_arguments") != section.get("constructor_arguments"):
            self._set(path, new, structure=True)  # the solver options change too
        else:
            self._set(path + ("algorithm",), algorithm)


def with_algorithm(section: Dict[str, Any], algorithm: Optional[str]) -> Dict[str, Any]:
    """Returns an ``optimiser`` section with another solver.

    LUNOPT gets the Hessians by differences of the gradient if the section has no constructor
    arguments, and another solver loses them again.

    Parameters
    ----------
    section : Dict[str, Any]
        The ``optimiser`` section.
    algorithm : str | None
        The solver.

    Returns
    -------
    Dict[str, Any]
        A new section.
    """
    new = {**section, "algorithm": algorithm}
    arguments = section.get("constructor_arguments")
    if algorithm == "lunopt" and arguments is None:
        new["constructor_arguments"] = dict(_LUNOPT_ARGUMENTS)
    elif algorithm != "lunopt" and arguments == _LUNOPT_ARGUMENTS:
        del new["constructor_arguments"]
    return new


# Placeholders of required text fields
_NEW_PLACEHOLDER = {
    "name": "a unique name",
    "epoch": "0.0 TDB",
    "axes": "ICRF",
    "central_body": "Earth",
    "body": "Earth",
}
