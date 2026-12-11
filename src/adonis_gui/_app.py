# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""The page of the ADONIS GUI: the outline, the editor and the results of the runs."""

from __future__ import annotations

import copy
import datetime
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from midas.design.adonis.config import SimulatorConfig
from nicegui import app, events, ui

from ._figures import (
    Series,
    convergence_figure,
    ground_track_figure,
    profile_figure,
    series_color,
    time_figure,
    trajectory_figure,
)
from ._form import Form
from ._session import Change, Run, Session
from .service import (
    DocPath,
    JobStatus,
    RunSettings,
    YamlError,
    default_data,
    default_model_data,
    describe,
    dump_yaml,
    examples,
    family_types,
    format_path,
    load_yaml,
    lookup_type,
)

__all__ = [
    "Page",
]

_SPECS = {spec.name: spec for spec in describe(SimulatorConfig)}
_STAGES = next(spec for spec in describe(_SPECS["vehicle"].model) if spec.name == "stages")

_SECTION_INFO = {
    "environment": (
        "Environment",
        "public",
        "The central body, the third bodies and the atmosphere.",
    ),
    "vehicle": (
        "Vehicle",
        "rocket",
        "The vehicle and its stages, from the first to burn to the last.",
    ),
    "aero": ("Aerodynamic models", "air", "Drag models that flight phases name."),
    "initial": ("Initial point", "flag", "Where and when the trajectory starts."),
    "target": ("Target", "my_location", "The final conditions the optimiser aims for."),
    "phases": ("Flight phases", "timeline", "The phases of the flight, in their order."),
    "optimiser": ("Optimiser", "tune", "The solver of the optimisation and its options."),
}

_DEFAULT_TIME_QUANTITIES = ["altitude", "relative_speed", "relative_flight_path_angle", "mass"]

_STATUS = {
    JobStatus.RUNNING: ("Running", "autorenew", "primary"),
    JobStatus.DONE: ("Done", "check_circle", "positive"),
    JobStatus.FAILED: ("Failed", "error", "negative"),
    JobStatus.CANCELLED: ("Cancelled", "cancel", "grey-7"),
}

_TABS_PROPS = "dense inline-label align=left no-caps active-color=primary indicator-color=primary"

_KIND_LABELS = {"evaluate": "Propagate", "optimise": "Optimise", "export": "Export"}


def node_of(path: DocPath) -> str:
    """Returns the outline node that shows a path of the document."""
    if not path:
        return "environment"
    head = path[0]
    if head == "vehicle":
        return f"stage:{path[2]}" if len(path) > 2 and path[1] == "stages" else "vehicle"
    if head == "aerodynamic_models":
        return f"aero:{path[1]}" if len(path) > 1 else "aero"
    if head == "flight_phases":
        return f"phase:{path[1]}" if len(path) > 1 else "phases"
    return {
        "environment": "environment",
        "initial": "initial",
        "target": "target",
        "optimiser": "optimiser",
    }.get(str(head), "environment")


def path_of(node: str) -> DocPath:
    """Returns the path of the document an outline node shows."""
    if node.startswith("stage:"):
        return ("vehicle", "stages", int(node.split(":", 1)[1]))
    if node.startswith("aero:"):
        return ("aerodynamic_models", node.split(":", 1)[1])
    if node.startswith("phase:"):
        return ("flight_phases", int(node.split(":", 1)[1]))
    return {"aero": ("aerodynamic_models",), "phases": ("flight_phases",)}.get(node, (node,))


def _unique(name: str, taken: List[str]) -> str:
    if name not in taken:
        return name
    number = 2
    while f"{name}_{number}" in taken:
        number += 1
    return f"{name}_{number}"


def _format(value: Any, digits: int = 6) -> str:
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def _short(text: Any) -> str:
    """Returns a value with its unit, e.g. ``"99.80765922575678 s"``, to 7 significant digits."""
    number, _, unit = str(text).partition(" ")
    try:
        value = float(number)
    except ValueError:
        return str(text)
    return f"{value:.7g} {unit}".strip()


def _bounds(parameter: Dict[str, Any]) -> str:
    bounds = parameter.get("bounds")
    return f"{bounds[0]} to {bounds[1]}" if bounds else ""


class Page:
    """The page of one browser tab, on the session shared by all tabs.

    Parameters
    ----------
    session : :class:`~adonis_gui._session.Session`
        The session.
    """

    def __init__(self, session: Session):
        """Initializes the page, which :meth:`build` builds."""
        self.session = session
        self.form = Form(session)
        self.node = "environment"
        self.current: Optional[int] = None  # the run whose details are shown
        self.compare: List[int] = []  # other runs shown in the plots
        self.show_initial = True
        self.time_names = list(_DEFAULT_TIME_QUANTITIES)
        self.profile_axes = ("downrange", "altitude")
        self.frame = "inertial"
        self._editor_tab = "form"
        self._results_tab = "summary"
        self._dirty_results: set = set()
        self._value_changed = False
        self._jobs_changed = False
        self._yaml_pending: Optional[Tuple[str, float]] = None
        self._yaml_own = False
        self._yaml_stale = False
        self._yaml_invalid = False
        self._log_lines = 0
        self._log_run: Optional[int] = None
        self._progress_drawn = 0.0
        self._optimisation_view: Optional[Tuple[int, Any, Any, Any]] = None
        self._statuses: Dict[int, str] = {}
        self._images: Dict[str, str] = {}
        if session.runs:
            self.current = session.runs[-1].number

    # ------------------------------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------------------------------

    def build(self):
        """Builds the page."""
        ui.colors(primary="#1f63b5")
        ui.query(".nicegui-content").classes("p-0 gap-0")
        ui.page_title(f"ADONIS – {self.session.name}")
        self._header()
        with (
            ui.splitter(value=50, limits=(28, 75))
            .classes("w-full")
            .style("height: calc(100vh - 52px)") as splitter
        ):
            with splitter.before:
                self._editor()
            with splitter.after:
                self._results()
        self._client = ui.context.client
        stop = self.session.listen(self._on_change)
        self._client.on_delete(stop)
        ui.timer(0.25, self._tick)
        self._refresh_header()
        self._refresh_outline()
        self._render_section()
        self._refresh_results()

    # ------------------------------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------------------------------

    def _header(self):
        with (
            ui.header()
            .classes("items-center gap-2 py-1 px-3 bg-white text-grey-10")
            .style("border-bottom: 1px solid #e0e0e0; height: 52px")
        ):
            ui.label("ADONIS").classes("text-h6 text-weight-bold text-primary q-mr-sm")
            self.file_label = ui.label().classes("text-body1 text-grey-9")
            with ui.button("New", icon="note_add").props("flat dense no-caps"):
                with ui.menu():
                    ui.menu_item(
                        "Empty configuration",
                        on_click=lambda: self._guard(lambda: self.session.new()),
                    )
                    ui.separator()
                    for name in examples():
                        ui.menu_item(
                            f"Example: {name}",
                            on_click=lambda n=name: self._guard(lambda: self.session.new(n)),
                        )
            ui.button("Open", icon="folder_open", on_click=self._open_dialog).props(
                "flat dense no-caps"
            )
            self.save_button = ui.button("Save", icon="save", on_click=self._save).props(
                "flat dense no-caps"
            )
            ui.button("Save as", icon="save_as", on_click=self._save_as_dialog).props(
                "flat dense no-caps"
            )
            ui.button(icon="download", on_click=self._download).props("flat dense round").tooltip(
                "Download the YAML"
            )
            ui.separator().props("vertical")
            self.undo_button = ui.button(icon="undo", on_click=self.session.undo).props(
                "flat dense round"
            )
            self.undo_button.tooltip("Undo")
            self.redo_button = ui.button(icon="redo", on_click=self.session.redo).props(
                "flat dense round"
            )
            self.redo_button.tooltip("Redo")
            ui.separator().props("vertical")
            self.problems = ui.button().props("flat dense no-caps")
            with self.problems:
                self.problems_menu = ui.menu().props("max-width=640px")
            ui.space()
            self.run_status = ui.row().classes("items-center gap-2 no-wrap")
            self.propagate_button = ui.button(
                "Propagate", icon="play_arrow", on_click=lambda: self._start("evaluate")
            ).props("unelevated dense no-caps")
            self.propagate_button.tooltip("Propagate the trajectory of the configuration")
            self.optimise_button = ui.button(
                "Optimise", icon="auto_graph", on_click=lambda: self._start("optimise")
            ).props("unelevated dense no-caps")
            self.optimise_button.tooltip("Optimise the free parameters to reach the target")
            self.export_button = ui.button(
                "Export", icon="image", on_click=lambda: self._start("export")
            ).props("outline dense no-caps")
            self.export_button.tooltip(
                "Write the GODOT files and the plots to the output directory"
            )
            self.stop_button = ui.button("Stop", icon="stop", on_click=self.session.stop).props(
                "unelevated dense no-caps color=negative"
            )
            ui.button(icon="settings", on_click=self._settings_dialog).props(
                "flat dense round"
            ).tooltip("Settings of the runs")

    def _refresh_header(self):
        session = self.session
        self.file_label.set_text(f"{session.name}{' •' if session.modified else ''}")
        ui.page_title(f"ADONIS – {session.name}")
        self.save_button.set_enabled(session.path is not None)
        self.undo_button.set_enabled(session.can_undo)
        self.redo_button.set_enabled(session.can_redo)
        issues = session.issues
        if issues:
            self.problems.props("color=negative icon=error_outline")
            self.problems.set_text(f"{len(issues)} problem{'s' if len(issues) > 1 else ''}")
        else:
            self.problems.props("color=positive icon=check_circle")
            self.problems.set_text("Valid")
        self.problems_menu.clear()
        with self.problems_menu:
            if not issues:
                ui.menu_item("The configuration is valid").props("disable")
            for issue in issues[:50]:
                node = node_of(issue.path)
                ui.menu_item(
                    f"{format_path(issue.path) or 'configuration'}: {issue.message}",
                    on_click=lambda n=node: self._select(n),
                ).classes("text-body2")
        running = session.running
        self.stop_button.set_visibility(running is not None)
        for button in (self.propagate_button, self.optimise_button, self.export_button):
            button.set_enabled(running is None)
        self._refresh_run_status()

    def _refresh_run_status(self):
        self.run_status.clear()
        run = self.session.running
        if run is None:
            return
        job = run.job
        with self.run_status:
            ui.spinner(size="sm")
            text = f"{_KIND_LABELS[job.kind]}: {job.duration:.0f} s"
            if job.kind == "optimise" and job.progress:
                text += f", evaluation {job.progress[-1]['evaluation']}"
            ui.label(text).classes("text-body2 text-grey-9")

    # ------------------------------------------------------------------------------------------
    # Files
    # ------------------------------------------------------------------------------------------

    async def _guard(self, action):
        """Runs an action that replaces the document, after asking if it has unsaved changes."""
        if self.session.modified:
            with ui.dialog() as dialog, ui.card():
                ui.label(f"{self.session.name} has unsaved changes.").classes("text-body1")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat no-caps")
                    ui.button("Discard them", on_click=lambda: dialog.submit(True)).props(
                        "unelevated no-caps color=negative"
                    )
            if not await dialog:
                return
        try:
            action()
        except (OSError, ValueError) as error:
            ui.notify(str(error), type="negative", multi_line=True)
            return
        self.node = "environment"
        self._render_section()

    async def _open_dialog(self):
        with ui.dialog() as dialog, ui.card().classes("w-[560px]"):
            ui.label("Open a configuration").classes("text-h6")
            path = ui.input("Path of a YAML file", value=str(Path.cwd()) + os.sep).classes("w-full")
            path.props("autofocus")
            ui.label("or upload one").classes("text-caption text-grey-7")

            async def uploaded(e: events.UploadEventArguments):
                text = await e.file.text()
                dialog.submit(("text", text, e.file.name))

            ui.upload(on_upload=uploaded, auto_upload=True).props(
                "accept=.yml,.yaml flat bordered"
            ).classes("w-full")
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat no-caps")
                ui.button("Open", on_click=lambda: dialog.submit(("path", path.value, None))).props(
                    "unelevated no-caps"
                )
            path.on("keydown.enter", lambda: dialog.submit(("path", path.value, None)))
        choice = await dialog
        if not choice:
            return
        kind, value, name = choice
        if kind == "path":
            await self._guard(lambda: self.session.open(value))
        else:
            await self._guard(lambda: self.session.open_text(value, name or "upload.yml"))

    def _save(self):
        if self.session.path is None:
            return self._save_as_dialog()
        try:
            path = self.session.save()
        except (OSError, ValueError) as error:
            ui.notify(str(error), type="negative")
            return None
        ui.notify(f"Saved {path}", type="positive")
        return None

    async def _save_as_dialog(self):
        default = self.session.path or Path.cwd() / self.session.name
        with ui.dialog() as dialog, ui.card().classes("w-[560px]"):
            ui.label("Save the configuration as").classes("text-h6")
            path = ui.input("Path", value=str(default)).classes("w-full").props("autofocus")
            path.on("keydown.enter", lambda: dialog.submit(path.value))
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat no-caps")
                ui.button("Save", on_click=lambda: dialog.submit(path.value)).props(
                    "unelevated no-caps"
                )
        target = await dialog
        if not target:
            return
        target = Path(target).expanduser()
        if target.exists() and target.resolve() != self.session.path:
            with ui.dialog() as confirm, ui.card():
                ui.label(f"{target} exists. Replace it?")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: confirm.submit(False)).props(
                        "flat no-caps"
                    )
                    ui.button("Replace", on_click=lambda: confirm.submit(True)).props(
                        "unelevated no-caps color=negative"
                    )
            if not await confirm:
                return
        try:
            saved = self.session.save(target)
        except (OSError, ValueError) as error:
            ui.notify(str(error), type="negative")
            return
        ui.notify(f"Saved {saved}", type="positive")

    def _download(self):
        ui.download.content(self.session.yaml(), self.session.name, "application/yaml")

    async def _settings_dialog(self):
        settings = self.session.settings
        with ui.dialog() as dialog, ui.card().classes("w-[600px]"):
            ui.label("Settings of the runs").classes("text-h6")
            universe = ui.input("GODOT universe file", value=settings.universe or "").classes(
                "w-full"
            )
            universe.props["hint"] = "Empty for a minimal universe around the central body"
            output = ui.input("Output directory", value=settings.output_dir or "").classes("w-full")
            output.props["hint"] = "For the GODOT files of the runs and the plots of an export"
            steps = ui.number(
                "Time steps of the plots", value=settings.steps, min=10, max=20000, format="%d"
            )
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=lambda: dialog.submit(None)).props("flat no-caps")
                ui.button(
                    "Apply",
                    on_click=lambda: dialog.submit(
                        RunSettings(
                            universe=(universe.value or "").strip() or None,
                            output_dir=(output.value or "").strip() or None,
                            steps=int(steps.value or 500),
                        )
                    ),
                ).props("unelevated no-caps")
        new = await dialog
        if new is not None:
            self.session.set_settings(new)

    # ------------------------------------------------------------------------------------------
    # Editor
    # ------------------------------------------------------------------------------------------

    def _editor(self):
        with ui.row().classes("w-full h-full no-wrap gap-0"):
            with (
                ui.column()
                .classes("h-full gap-0 bg-grey-1")
                .style(
                    "width: 230px; min-width: 230px; border-right: 1px solid #e0e0e0;"
                    " overflow-y: auto"
                )
            ):
                ui.label("Configuration").classes("text-overline text-grey-7 q-px-md q-pt-sm")
                self.tree = (
                    ui.tree([], on_select=self._on_tree_select)
                    .classes("w-full q-px-xs")
                    .props("dense no-transition selected-color=primary")
                )
                self.tree.add_slot(
                    "default-header",
                    r"""
                    <div class="row items-center no-wrap" style="gap: 6px">
                      <q-icon :name="props.node.icon" size="18px" class="text-grey-7" />
                      <span :class="props.node.muted ? 'text-grey-6' : ''">
                        {{ props.node.label }}
                      </span>
                      <q-badge v-if="props.node.issues" color="negative" rounded>
                        {{ props.node.issues }}
                      </q-badge>
                    </div>
                    """,
                )
            with ui.column().classes("h-full grow gap-0").style("min-width: 0"):
                with (
                    ui.tabs(value="form", on_change=self._on_editor_tab)
                    .props(_TABS_PROPS)
                    .classes("w-full text-grey-8")
                    .style("border-bottom: 1px solid #e0e0e0") as tabs
                ):
                    ui.tab("form", label="Form", icon="edit_note")
                    ui.tab("yaml", label="YAML", icon="code")
                with (
                    ui.tab_panels(tabs, value="form")
                    .props("animated=false")
                    .classes("w-full grow")
                    .style("overflow-y: auto")
                ):
                    with ui.tab_panel("form").classes("q-pa-md"):
                        self.form_area = ui.column().classes("w-full gap-3")
                    with ui.tab_panel("yaml").classes("q-pa-none"):
                        self.yaml_message = ui.label("").classes(
                            "text-negative text-body2 q-px-md q-pt-sm"
                        )
                        self.yaml_editor = (
                            ui.codemirror(
                                self.session.yaml(), language="YAML", on_change=self._on_yaml_change
                            )
                            .classes("w-full")
                            .style("height: calc(100vh - 140px)")
                        )

    def _on_editor_tab(self, e):
        self._editor_tab = e.value
        if e.value == "yaml":
            if not self._yaml_invalid:
                self._sync_yaml(force=True)
            return
        self._apply_yaml(now=True)
        if self._yaml_invalid:
            ui.notify(
                "The YAML is not valid: the form shows the last valid configuration, the YAML "
                "tab keeps your text until the form changes the configuration",
                type="warning",
                multi_line=True,
            )
        if self._yaml_stale:
            self._yaml_stale = False
            self._render_section()

    # ------------------------------------------------------------------------------------------
    # Outline
    # ------------------------------------------------------------------------------------------

    def _nodes(self) -> List[Dict[str, Any]]:
        session = self.session
        counts: Dict[str, int] = {}
        for issue in session.issues:
            node = node_of(issue.path)
            counts[node] = counts.get(node, 0) + 1

        def node(node_id, label=None, icon=None, children=None, muted=False):
            title, default_icon, _ = _SECTION_INFO.get(node_id, (node_id, "circle", ""))
            item = {
                "id": node_id,
                "label": label or title,
                "icon": icon or default_icon,
                "issues": counts.get(node_id, 0),
                "muted": muted,
            }
            if children is not None:
                item["children"] = children
            return item

        stages = session.get(("vehicle", "stages")) or []
        models = session.get(("aerodynamic_models",)) or {}
        phases = session.get(("flight_phases",)) or []
        return [
            node("environment"),
            node(
                "vehicle",
                label=f"Vehicle {session.get(('vehicle', 'name')) or ''}".strip(),
                children=[
                    node(f"stage:{i}", label=str(s.get("name") or f"stage {i + 1}"), icon="layers")
                    for i, s in enumerate(stages)
                    if isinstance(s, dict)
                ],
            ),
            node(
                "aero",
                children=[node(f"aero:{name}", label=str(name), icon="air") for name in models]
                if isinstance(models, dict)
                else [],
                muted=not models,
            ),
            node("initial", label=f"Initial: {session.get(('initial', 'type')) or '?'}"),
            node(
                "target",
                label=f"Target: {session.get(('target', 'type'))}"
                if session.get(("target",))
                else "No target",
                muted=not session.get(("target",)),
            ),
            node(
                "phases",
                children=[
                    node(
                        f"phase:{i}",
                        label=f"{i + 1}. {(p.get('config') or {}).get('name') or '?'}",
                        icon={
                            "Powered": "local_fire_department",
                            "Coast": "trending_flat",
                            "Event": "bolt",
                        }.get(p.get("type"), "circle"),
                    )
                    for i, p in enumerate(phases)
                    if isinstance(p, dict)
                ],
            ),
            node("optimiser", muted=not session.get(("optimiser",))),
        ]

    def _valid_node(self, node: str) -> str:
        ids = set()

        def walk(nodes):
            for n in nodes:
                ids.add(n["id"])
                walk(n.get("children", []))

        walk(self._nodes())
        if node in ids:
            return node
        if node.startswith("stage:"):
            return "vehicle"
        if node.startswith("aero:"):
            return "aero"
        if node.startswith("phase:"):
            return "phases"
        return "environment"

    def _refresh_outline(self):
        self.tree.props["nodes"] = self._nodes()
        self.tree.expand()
        self.tree.props["selected"] = self.node

    def _on_tree_select(self, e):
        if e.value is None:  # a click on the selected node unselects it
            self.tree.props["selected"] = self.node
            return
        if e.value != self.node:
            self._select(e.value)

    def _select(self, node: str):
        self.node = self._valid_node(node)
        self.tree.props["selected"] = self.node
        self._render_section()

    # ------------------------------------------------------------------------------------------
    # Sections of the form
    # ------------------------------------------------------------------------------------------

    def _title(self, title: str, subtitle: str = "", icon: Optional[str] = None):
        with ui.row().classes("items-center gap-2 no-wrap"):
            if icon:
                ui.icon(icon, size="24px").classes("text-primary")
            ui.label(title).classes("text-h6")
        if subtitle:
            ui.label(subtitle).classes("text-body2 text-grey-7 -mt-2")

    def _render_section(self):
        self.node = self._valid_node(self.node)
        if self._editor_tab == "yaml":
            self._yaml_stale = True
            return
        node = self.node
        path = path_of(node)
        own_only = node in ("vehicle", "aero", "phases")
        self.form.reset(path, own_only=own_only)
        self.form_area.clear()
        with self.form_area:
            if node in _SECTION_INFO and node not in ("aero", "phases", "vehicle"):
                title, icon, subtitle = _SECTION_INFO[node]
                self._title(title, subtitle, icon)
            self.form.banner()
            if node == "environment":
                self.form.fields(_SPECS["environment"].model, path)
            elif node == "vehicle":
                self._vehicle()
            elif node.startswith("stage:"):
                self._stage(int(node.split(":")[1]))
            elif node == "aero":
                self._aero_list()
            elif node.startswith("aero:"):
                self._aero_model(node.split(":", 1)[1])
            elif node in ("initial", "target"):
                spec = _SPECS[node]
                self.form.family(spec, path, self.session.get(path), title="Type", card=False)
            elif node == "phases":
                self._phase_list()
            elif node.startswith("phase:"):
                self._phase(int(node.split(":")[1]))
            elif node == "optimiser":
                self.form.optimiser(path)
        self.form.show_errors()

    def _list_row(
        self,
        label: str,
        caption: str,
        node: str,
        path: DocPath,
        index: int,
        count: int,
        issues: int,
    ):
        with (
            ui.row()
            .classes("w-full items-center no-wrap gap-2 q-py-xs")
            .style("border-bottom: 1px solid #eeeeee")
        ):
            ui.button(label, on_click=lambda: self._select(node)).props(
                "flat dense no-caps align=left"
            ).classes("text-body1")
            ui.label(caption).classes("text-body2 text-grey-7")
            if issues:
                ui.badge(str(issues), color="negative").props("rounded")
            ui.space()
            up = ui.button(icon="arrow_upward", on_click=lambda: self._move(path, index, -1)).props(
                "flat dense round size=sm"
            )
            up.set_enabled(index > 0)
            down = ui.button(
                icon="arrow_downward", on_click=lambda: self._move(path, index, 1)
            ).props("flat dense round size=sm")
            down.set_enabled(index < count - 1)
            ui.button(icon="content_copy", on_click=lambda: self._duplicate(path, index)).props(
                "flat dense round size=sm"
            ).tooltip("Duplicate")
            ui.button(
                icon="delete_outline", on_click=lambda: self.session.remove_item(path, index)
            ).props("flat dense round size=sm").tooltip("Remove")

    def _issues_count(self, path: DocPath) -> int:
        return len(self.session.issues_under(path))

    def _move(self, path: DocPath, index: int, offset: int):
        self.session.move_item(path, index, offset)

    def _duplicate(self, path: DocPath, index: int):
        items = self.session.get(path) or []
        item = copy.deepcopy(items[index])
        names = [
            str(n)
            for n in (
                self.session.names().get("flight_phase", []) + self.session.names().get("stage", [])
            )
        ]
        config = (
            item.get("config")
            if isinstance(item, dict) and isinstance(item.get("config"), dict)
            else item
        )
        if isinstance(config, dict) and config.get("name"):
            config["name"] = _unique(f"{config['name']}_copy", names)
        self.session.add_item(path, item, index + 1)

    # --- vehicle ---

    def _vehicle(self):
        self._title("Vehicle", _SECTION_INFO["vehicle"][2], "rocket")
        name = next(spec for spec in describe(_SPECS["vehicle"].model) if spec.name == "name")
        self.form.field(name, ("vehicle", "name"))
        path = ("vehicle", "stages")
        stages = self.session.get(path) or []
        ui.label("Stages").classes("text-subtitle1 q-mt-sm")
        for index, stage in enumerate(stages):
            if not isinstance(stage, dict):
                continue
            engine = (
                (stage.get("engine") or {}).get("type")
                if isinstance(stage.get("engine"), dict)
                else None
            )
            caption = f"dry {stage.get('dry_mass', '?')}, fuel {stage.get('fuel', '0 kg')}"
            caption += f", {engine} engine" if engine else ", no engine"
            self._list_row(
                str(stage.get("name") or f"stage {index + 1}"),
                caption,
                f"stage:{index}",
                path,
                index,
                len(stages),
                self._issues_count(path + (index,)),
            )

        def add():
            names = self.session.names().get("stage", [])
            stage = default_data(_STAGES.item)
            stage["name"] = _unique(f"stage{len(names) + 1}", names)
            self.session.add_item(path, stage)

        ui.button("Add a stage", icon="add", on_click=add).props("flat dense no-caps")

    def _name_input(self, label: str, value: str, commit):
        """An input of a name that is renamed when it is left, since references follow it."""
        element = ui.input(label, value=value).props("dense outlined stack-label").classes("w-64")
        element.props["hint"] = "Renamed everywhere when you leave the field"

        def done():
            text = (element.value or "").strip()
            if text and text != value:
                commit(text)

        element.on("blur", done)
        element.on("keydown.enter", done)
        return element

    def _stage(self, index: int):
        path = ("vehicle", "stages", index)
        stage = self.session.get(path) or {}
        with ui.row().classes("w-full items-center"):
            self._title(
                f"Stage {index + 1}", "A stage of the vehicle: its masses and its engine.", "layers"
            )
            ui.space()
            ui.button(
                "Remove",
                icon="delete_outline",
                on_click=lambda: self.session.remove_item(("vehicle", "stages"), index),
            ).props("flat dense no-caps color=grey-8")
        name = self._name_input(
            "Name", str(stage.get("name") or ""), lambda new: self.session.rename_stage(index, new)
        )
        self.form._register(path + ("name",), self.form._input_error(name))
        self.form.fields(_STAGES.item.model, path, skip=["name"])

    # --- aerodynamic models ---

    def _aero_list(self):
        self._title("Aerodynamic models", _SECTION_INFO["aero"][2], "air")
        path = ("aerodynamic_models",)
        models = self.session.get(path) or {}
        if not models:
            ui.label("No aerodynamic models: the vehicle flies without drag.").classes(
                "text-body2 text-grey-7"
            )
        for name, model in models.items() if isinstance(models, dict) else []:
            area = model.get("area", "?") if isinstance(model, dict) else "?"
            with (
                ui.row()
                .classes("w-full items-center no-wrap gap-2")
                .style("border-bottom: 1px solid #eeeeee")
            ):
                ui.button(str(name), on_click=lambda n=name: self._select(f"aero:{n}")).props(
                    "flat dense no-caps"
                ).classes("text-body1")
                ui.label(f"area {area}").classes("text-body2 text-grey-7")
                issues = self._issues_count(path + (name,))
                if issues:
                    ui.badge(str(issues), color="negative").props("rounded")
                ui.space()
                ui.button(
                    icon="delete_outline", on_click=lambda n=name: self._remove_aero(n)
                ).props("flat dense round size=sm").tooltip("Remove")

        def add():
            names = self.session.names().get("aerodynamic_model", [])
            name = _unique("drag", names)
            data = dict(models) if isinstance(models, dict) else {}
            data[name] = default_data(_SPECS["aerodynamic_models"].item)
            self.session.set(path, data, structure=True)
            self._select(f"aero:{name}")

        ui.button("Add an aerodynamic model", icon="add", on_click=add).props("flat dense no-caps")

    def _remove_aero(self, name: str):
        models = dict(self.session.get(("aerodynamic_models",)) or {})
        models.pop(name, None)
        self.session.set(("aerodynamic_models",), models or None, structure=True)

    def _aero_model(self, name: str):
        path = ("aerodynamic_models", name)
        with ui.row().classes("w-full items-center"):
            self._title(
                f"Aerodynamic model {name}",
                "The reference area and the drag coefficient over Mach.",
                "air",
            )
            ui.space()
            ui.button(
                "Remove", icon="delete_outline", on_click=lambda: self._remove_aero(name)
            ).props("flat dense no-caps color=grey-8")

        def rename(new: str):
            if new in self.session.names().get("aerodynamic_model", []):
                ui.notify(f"There is an aerodynamic model {new} already", type="warning")
                return
            self.session.rename_aerodynamic_model(name, new)
            self._select(f"aero:{new}")

        self._name_input("Name", name, rename)
        self.form.fields(_SPECS["aerodynamic_models"].item.model, path)

    # --- flight phases ---

    def _phase_types(self) -> List[str]:
        return family_types(_SPECS["flight_phases"].item.model)

    def _add_phase(self, type_name: str, index: Optional[int] = None):
        root = _SPECS["flight_phases"].item.model
        config = default_model_data(lookup_type(root, type_name))
        names = self.session.names().get("flight_phase", [])
        config["name"] = _unique(type_name.lower(), names)
        stages = self.session.names().get("stage", [])
        if "active_stages" in config and stages:
            config["active_stages"] = stages[:1]
        new = self.session.add_item(
            ("flight_phases",), {"type": type_name, "config": config}, index
        )
        self._select(f"phase:{new}")

    def _add_phase_button(self, index: Optional[int] = None, label: str = "Add a phase"):
        with ui.button(label, icon="add").props("flat dense no-caps"):
            with ui.menu():
                for type_name in self._phase_types():
                    ui.menu_item(type_name, on_click=lambda t=type_name: self._add_phase(t, index))

    def _phase_list(self):
        self._title("Flight phases", _SECTION_INFO["phases"][2], "timeline")
        path = ("flight_phases",)
        phases = self.session.get(path) or []
        for index, phase in enumerate(phases):
            if not isinstance(phase, dict):
                continue
            config = phase.get("config") or {}
            stop = (config.get("stop_condition") or {}) if isinstance(config, dict) else {}
            caption = phase.get("type", "?")
            if isinstance(stop, dict) and stop.get("type"):
                caption += f", until {stop['type']}"
            if isinstance(config, dict) and config.get("active_stages"):
                caption += f", stages {', '.join(map(str, config['active_stages']))}"
            self._list_row(
                f"{index + 1}. {config.get('name') or '?'}",
                caption,
                f"phase:{index}",
                path,
                index,
                len(phases),
                self._issues_count(path + (index,)),
            )
        self._add_phase_button()

    def _phase(self, index: int):
        path = ("flight_phases", index)
        count = len(self.session.get(("flight_phases",)) or [])
        with ui.row().classes("w-full items-center gap-1"):
            self._title(f"Flight phase {index + 1} of {count}", "", "timeline")
            ui.space()
            up = ui.button(icon="arrow_upward", on_click=lambda: self._move_phase(index, -1)).props(
                "flat dense round"
            )
            up.set_enabled(index > 0)
            up.tooltip("Move up")
            down = ui.button(
                icon="arrow_downward", on_click=lambda: self._move_phase(index, 1)
            ).props("flat dense round")
            down.set_enabled(index < count - 1)
            down.tooltip("Move down")
            ui.button(
                icon="content_copy", on_click=lambda: self._duplicate(("flight_phases",), index)
            ).props("flat dense round").tooltip("Duplicate")
            self._add_phase_button(index + 1, "Insert after")
            ui.button(
                icon="delete_outline",
                on_click=lambda: self.session.remove_item(("flight_phases",), index),
            ).props("flat dense round").tooltip("Remove")
        self.form.family(
            _SPECS["flight_phases"].item, path, self.session.get(path), title="Type", card=False
        )

    def _move_phase(self, index: int, offset: int):
        new = self.session.move_item(("flight_phases",), index, offset)
        self._select(f"phase:{new}")

    # ------------------------------------------------------------------------------------------
    # YAML
    # ------------------------------------------------------------------------------------------

    def _on_yaml_change(self, e):
        if self._yaml_own:
            return
        self._yaml_pending = (e.value or "", time.time())

    def _apply_yaml(self, now: bool = False):
        """Applies the text of the YAML editor once it has not changed for a moment."""
        if self._yaml_pending is None or (not now and time.time() - self._yaml_pending[1] < 0.6):
            return
        text = self._yaml_pending[0]
        self._yaml_pending = None
        try:
            data = load_yaml(text)
        except YamlError as error:
            self._yaml_invalid = True
            self.yaml_message.set_text(str(error))
            self.yaml_editor.decorations = (
                [{"kind": "line", "line": error.line, "class": "bg-red-100"}] if error.line else []
            )
            return
        self._yaml_invalid = False
        self.yaml_message.set_text("")
        self.yaml_editor.decorations = []
        self._yaml_own = True
        try:
            self.session.replace(data)
        finally:
            self._yaml_own = False

    def _sync_yaml(self, force: bool = False):
        """Shows the document in the YAML editor, unless it is being edited there."""
        if self._yaml_pending is not None:
            return
        if not force and self._editor_tab != "yaml":
            return
        self._yaml_invalid = False
        text = self.session.yaml()
        if text != self.yaml_editor.value:
            self._yaml_own = True
            try:
                self.yaml_editor.set_value(text)
            finally:
                self._yaml_own = False
        self.yaml_message.set_text("")
        self.yaml_editor.decorations = []

    # ------------------------------------------------------------------------------------------
    # Changes of the session
    # ------------------------------------------------------------------------------------------

    def _on_change(self, change: str):
        # The change may come from an element that it deletes, e.g. the button removing an item,
        # or from another page of the session: work in the context of this page
        with self._client.content:
            self._react(change)

    def _react(self, change: str):
        if change == Change.VALUE:
            self._value_changed = True
            self._yaml_invalid = False
        elif change in (Change.STRUCTURE, Change.DOCUMENT):
            self._refresh_outline()
            if not self._yaml_own:
                self._yaml_invalid = False
                self._render_section()
                self._sync_yaml()
            else:
                self._yaml_stale = True
            self._refresh_header()
        elif change == Change.FILE:
            self._refresh_header()
        elif change == Change.JOBS:
            # The runs are polled outside of the page: its timer shows the changes
            self._jobs_changed = True

    def _tick(self):
        if self._jobs_changed:
            self._jobs_changed = False
            self._on_jobs()
        elif self.session.running is not None:
            self._refresh_run_status()
        self._apply_yaml()
        if self._value_changed:
            self._value_changed = False
            self.form.show_errors()
            self._refresh_outline()
            self._refresh_header()
            self._sync_yaml()

    # ------------------------------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------------------------------

    async def _start(self, kind: str):
        if kind == "export" and not self.session.settings.output_dir:
            ui.notify("An export needs an output directory: set it in the settings", type="warning")
            await self._settings_dialog()
            if not self.session.settings.output_dir:
                return
        try:
            run = self.session.run(kind)
        except ValueError as error:
            ui.notify(str(error), type="warning")
            return
        self.current = run.number
        self.compare = [n for n in self.compare if n != run.number]
        self._refresh_header()
        if kind == "optimise":
            self._results_tab = "optimisation"
            self.results_tabs.set_value("optimisation")
        elif kind == "export":
            self._results_tab = "summary"
            self.results_tabs.set_value("summary")
        self._refresh_results()

    def _run(self, number: Optional[int]) -> Optional[Run]:
        return next((run for run in self.session.runs if run.number == number), None)

    def _on_jobs(self):
        self._refresh_header()
        finished = []
        for run in self.session.runs:
            previous = self._statuses.get(run.number)
            if previous != run.job.status:
                self._statuses[run.number] = run.job.status
                if previous == JobStatus.RUNNING or (previous is None and not run.job.running):
                    finished.append(run)
        if finished:
            for run in finished:
                job = run.job
                label, _, color = _STATUS[job.status]
                message = f"{run.label}: {label.lower()}"
                if job.status == JobStatus.FAILED and job.error:
                    message += f" – {job.error.get('message', '')}"
                done = job.status == JobStatus.DONE
                summary = (job.result or {}).get("summary") if done else None
                if summary is not None and not summary.get("feasible"):
                    message += " – not feasible"
                    if summary.get("error"):
                        message += f", the solver reported an error: {summary['error']}"
                    color = "warning"
                ui.notify(
                    message,
                    type={"positive": "positive", "negative": "negative", "warning": "warning"}.get(
                        color, "info"
                    ),
                )
            self._refresh_results()
            return
        current = self._run(self.current)
        if current is not None and current.job.running:
            self._refresh_log()
            if self._results_tab == "optimisation" and time.time() - self._progress_drawn > 1.0:
                if self._optimisation_view is None:
                    self._render_optimisation()
                else:
                    self._update_optimisation()

    # ------------------------------------------------------------------------------------------
    # Results
    # ------------------------------------------------------------------------------------------

    def _results(self):
        with ui.column().classes("w-full h-full gap-0").style("min-width: 0"):
            with (
                ui.row()
                .classes("w-full items-center gap-3 q-px-md q-py-xs no-wrap")
                .style("border-bottom: 1px solid #e0e0e0; min-height: 52px")
            ):
                self.run_select = (
                    ui.select({}, label="Run", on_change=self._on_run_select)
                    .props("dense outlined options-dense stack-label")
                    .classes("w-72")
                )
                self.compare_select = (
                    ui.select(
                        {}, label="Compare with", multiple=True, on_change=self._on_compare_select
                    )
                    .props("dense outlined options-dense use-chips stack-label")
                    .classes("grow")
                )
                self.initial_switch = ui.switch(
                    "Initial guess", value=self.show_initial, on_change=self._on_initial
                )
                self.initial_switch.tooltip(
                    "Show the initial guess of optimisations as dashed lines"
                )
            with (
                ui.tabs(value=self._results_tab, on_change=self._on_results_tab)
                .props(_TABS_PROPS + " outside-arrows mobile-arrows")
                .classes("w-full text-grey-8")
                .style("border-bottom: 1px solid #e0e0e0") as tabs
            ):
                self.results_tabs = tabs
                for name, label in (
                    ("summary", "Summary"),
                    ("time", "Time"),
                    ("profile", "Profile"),
                    ("ground", "Ground track"),
                    ("space", "3D"),
                    ("optimisation", "Optimisation"),
                    ("log", "Log"),
                    ("runs", "Runs"),
                ):
                    ui.tab(name, label=label)
            with (
                ui.tab_panels(tabs, value=self._results_tab, keep_alive=False)
                .props("animated=false")
                .classes("w-full grow")
                .style("overflow-y: auto")
            ):
                self.panels: Dict[str, ui.column] = {}
                for name in (
                    "summary",
                    "time",
                    "profile",
                    "ground",
                    "space",
                    "optimisation",
                    "runs",
                ):
                    with ui.tab_panel(name).classes("q-pa-md"):
                        self.panels[name] = ui.column().classes("w-full gap-3")
                with ui.tab_panel("log").classes("q-pa-sm"):
                    self.log = (
                        ui.log(max_lines=20000)
                        .classes("w-full text-xs")
                        .style("height: calc(100vh - 170px)")
                    )

    def _on_results_tab(self, e):
        self._results_tab = e.value
        if e.value in self._dirty_results:
            self._render_results_tab(e.value)

    def _on_run_select(self, e):
        if e.value is not None and e.value != self.current:
            self.current = e.value
            self.compare = [n for n in self.compare if n != e.value]
            self._refresh_results()

    def _on_compare_select(self, e):
        value = [n for n in (e.value or []) if n != self.current]
        if value != self.compare:
            self.compare = value
            self._refresh_results(only=("time", "profile", "ground", "space"))

    def _on_initial(self, e):
        self.show_initial = bool(e.value)
        self._refresh_results(only=("time", "profile", "ground", "space"))

    def _refresh_results(self, only: Optional[Tuple[str, ...]] = None):
        runs = self.session.runs
        if self.current is None and runs:
            self.current = runs[-1].number
        options = {run.number: run.label for run in reversed(runs)}
        self.run_select.set_options(options, value=self.current)
        compare_options = {
            run.number: f"Run {run.number}"
            for run in reversed(runs)
            if run.trajectories and run.number != self.current
        }
        self.compare = [n for n in self.compare if n in compare_options]
        self.compare_select.set_options(compare_options, value=self.compare)
        names = only or ("summary", "time", "profile", "ground", "space", "optimisation", "runs")
        self._dirty_results.update(names)
        if self._results_tab in self._dirty_results:
            self._render_results_tab(self._results_tab)
        if only is None:
            self._refresh_log(reset=True)

    def _render_results_tab(self, name: str):
        self._dirty_results.discard(name)
        {
            "summary": self._render_summary,
            "time": self._render_time,
            "profile": self._render_profile,
            "ground": self._render_ground,
            "space": self._render_space,
            "optimisation": self._render_optimisation,
            "runs": self._render_runs,
        }.get(name, lambda: None)()

    def _series(self) -> List[Series]:
        out = []
        for number in [self.current] + self.compare:
            run = self._run(number)
            if run is None:
                continue
            trajectories = run.trajectories
            color = series_color(run.number)
            optimised = run.job.kind == "optimise"
            if "final" in trajectories:
                out.append(
                    Series(
                        trajectories["final"],
                        f"Run {run.number}{' optimised' if optimised else ''}",
                        color,
                    )
                )
            if optimised and self.show_initial and "initial" in trajectories:
                out.append(
                    Series(
                        trajectories["initial"], f"Run {run.number} initial guess", color, "dash"
                    )
                )
        return out

    def _no_trajectory(self, panel) -> bool:
        """Shows why there is nothing to plot, returns True if so."""
        run = self._run(self.current)
        if run is None:
            with panel:
                ui.label("No runs yet: propagate or optimise the configuration.").classes(
                    "text-body1 text-grey-7"
                )
            return True
        if not self._series():
            with panel:
                if run.job.running:
                    with ui.row().classes("items-center gap-2"):
                        ui.spinner()
                        ui.label(f"{run.label} is in progress.").classes("text-body1 text-grey-7")
                else:
                    ui.label(f"{run.label} has no trajectory to show.").classes(
                        "text-body1 text-grey-7"
                    )
            return True
        return False

    def _plot(self, fig):
        height = fig.layout.height or 450
        ui.plotly(fig).classes("w-full").style(f"height: {height}px")

    def _quantity_options(self) -> Dict[str, str]:
        options: Dict[str, str] = {}
        for s in self._series():
            for name, quantity in s.trajectory["quantities"].items():
                options.setdefault(name, quantity["label"])
        return options

    def _render_time(self):
        panel = self.panels["time"]
        panel.clear()
        if self._no_trajectory(panel):
            return
        options = self._quantity_options()
        names = [n for n in self.time_names if n in options] or list(options)[:1]
        with panel:

            def changed(e):
                self.time_names = list(e.value or [])
                self._render_time()

            ui.select(
                options, value=names, multiple=True, label="Quantities", on_change=changed
            ).props("dense outlined use-chips options-dense stack-label").classes("w-full")
            self._plot(time_figure(self._series(), names))

    def _render_profile(self):
        panel = self.panels["profile"]
        panel.clear()
        if self._no_trajectory(panel):
            return
        options = self._quantity_options()
        x, y = self.profile_axes
        x = x if x in options else next(iter(options))
        y = y if y in options else next(iter(options))
        with panel:
            with ui.row().classes("w-full gap-3"):

                def set_x(e):
                    self.profile_axes = (e.value, self.profile_axes[1])
                    self._render_profile()

                def set_y(e):
                    self.profile_axes = (self.profile_axes[0], e.value)
                    self._render_profile()

                ui.select(options, value=y, label="Vertical axis", on_change=set_y).props(
                    "dense outlined options-dense stack-label"
                ).classes("w-64")
                ui.select(options, value=x, label="Horizontal axis", on_change=set_x).props(
                    "dense outlined options-dense stack-label"
                ).classes("w-64")
            self._plot(profile_figure(self._series(), x, y))

    def _image_url(self, path: Optional[str]) -> Optional[str]:
        if not path or not os.path.isfile(path):
            return None
        if path not in self._images:
            self._images[path] = app.add_static_file(
                local_file=path,
                url_path=f"/adonis/images/{len(self._images)}/{os.path.basename(path)}",
            )
        return self._images[path]

    def _render_ground(self):
        panel = self.panels["ground"]
        panel.clear()
        if self._no_trajectory(panel):
            return
        series = self._series()
        body = series[0].trajectory["body"]
        with panel:
            ui.label(f"Ground track over {body['name']}").classes("text-subtitle1")
            self._plot(ground_track_figure(series, self._image_url(body.get("image"))))

    def _render_space(self):
        panel = self.panels["space"]
        panel.clear()
        if self._no_trajectory(panel):
            return
        series = self._series()
        body = series[0].trajectory["body"]
        with panel:

            def set_frame(e):
                self.frame = e.value
                self._render_space()

            ui.toggle(
                {"inertial": "Inertial (ICRF)", "fixed": f"Body-fixed ({body['axes']})"},
                value=self.frame,
                on_change=set_frame,
            ).props("dense no-caps unelevated")
            self._plot(trajectory_figure(series, self.frame))

    # --- summary ---

    def _table(self, rows: List[Tuple[str, ...]], header: Optional[Tuple[str, ...]] = None):
        with ui.element("table").classes("text-body2").style("border-collapse: collapse"):
            if header:
                with ui.element("tr"):
                    for cell in header:
                        self._cell(cell, header=True)
            for row in rows:
                with ui.element("tr"):
                    for cell in row:
                        self._cell(cell)

    def _cell(self, text: str, header: bool = False):
        with (
            ui.element("th" if header else "td")
            .classes(
                "text-left q-pr-lg "
                + ("text-grey-7 text-weight-medium q-pb-xs" if header else "q-py-xs")
            )
            .style("border-bottom: 1px solid #eeeeee; vertical-align: top")
        ):
            ui.label(text)

    def _status_chip(self, status: str):
        label, icon, color = _STATUS[status]
        ui.chip(label, icon=icon, color=color, text_color="white").props("dense square")

    def _render_summary(self):
        panel = self.panels["summary"]
        panel.clear()
        run = self._run(self.current)
        with panel:
            if run is None:
                ui.label("No runs yet.").classes("text-h6 text-grey-8")
                ui.label(
                    "Edit the configuration on the left, then Propagate to compute its "
                    "trajectory, or Optimise to solve for its free parameters. Export writes the "
                    "GODOT files and the plots."
                ).classes("text-body1 text-grey-7")
                return
            job = run.job
            with ui.row().classes("items-center gap-3"):
                ui.label(run.label).classes("text-h6")
                self._status_chip(job.status)
                started = datetime.datetime.fromtimestamp(job.started).strftime("%H:%M:%S")
                ui.label(f"started {started}, {job.duration:.1f} s").classes(
                    "text-body2 text-grey-7"
                )
            with ui.row().classes("gap-2"):
                ui.button(
                    "Restore its configuration",
                    icon="restore",
                    on_click=lambda: self.session.restore(run),
                ).props("outline dense no-caps").tooltip(
                    "Replace the configuration by the one this run was started with"
                )
                if job.kind == "optimise" and job.status == JobStatus.DONE:
                    ui.button(
                        "Apply the optimised values",
                        icon="done_all",
                        on_click=lambda: self._apply_optimised(run),
                    ).props("unelevated dense no-caps")
                    ui.button(
                        "Download the optimised YAML",
                        icon="download",
                        on_click=lambda: ui.download.content(
                            dump_yaml(job.result["document"]),
                            f"optimised_{self.session.name}",
                            "application/yaml",
                        ),
                    ).props("outline dense no-caps")
            if job.running:
                with ui.row().classes("items-center gap-2"):
                    ui.spinner()
                    ui.label("In progress, see the log for its output.").classes(
                        "text-body1 text-grey-7"
                    )
                return
            if job.status == JobStatus.FAILED and job.error:
                self._error_card(job.error)
                return
            if job.status == JobStatus.CANCELLED:
                ui.label("The run was stopped.").classes("text-body1 text-grey-7")
                return
            result = job.result or {}
            if "summary" in result:
                self._optimisation_summary(result["summary"])
            if result.get("parameters"):
                self._parameters_table(result["parameters"], optimised=job.kind == "optimise")
            final = run.trajectories.get("final")
            if final:
                self._trajectory_summary(final)
            if job.kind == "evaluate" and not result.get("has_target"):
                ui.label("The configuration has no target, so it cannot be optimised.").classes(
                    "text-body2 text-grey-7"
                )
            if "files" in result:
                self._export_summary(result["files"])

    def _apply_optimised(self, run: Run):
        self.session.apply_optimised(run)
        ui.notify("The optimised values are in the configuration", type="positive")

    def _error_card(self, error: Dict[str, str]):
        with ui.card().classes("w-full").props("flat bordered"):
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.icon("error", color="negative", size="24px")
                ui.label(error.get("type", "Error")).classes("text-subtitle1 text-weight-medium")
            ui.label(error.get("message", "")).classes("text-body1").style("white-space: pre-wrap")
            if error.get("details") and error["details"] != error.get("message"):
                ui.label(error["details"]).classes("text-body2 text-grey-8").style(
                    "white-space: pre-wrap; font-family: monospace"
                )
            if error.get("traceback"):
                with ui.expansion("Traceback").classes("w-full").props("dense"):
                    ui.label(error["traceback"]).classes("text-caption").style(
                        "white-space: pre; font-family: monospace; overflow-x: auto"
                    )

    def _optimisation_summary(self, summary: Dict[str, Any]):
        feasible = summary.get("feasible")
        with ui.card().classes("w-full").props("flat bordered"):
            with ui.row().classes("items-center gap-2"):
                ui.icon(
                    "check_circle" if feasible else "warning",
                    color="positive" if feasible else "warning",
                    size="24px",
                )
                ui.label("Feasible" if feasible else "Not feasible").classes(
                    "text-subtitle1 text-weight-medium"
                )
                ui.label(
                    f"{summary.get('algorithm') or 'default solver'}, "
                    f"{summary.get('duration', 0.0):.1f} s"
                ).classes("text-body2 text-grey-7")
            if summary.get("error"):
                with ui.row().classes("items-start gap-2 no-wrap"):
                    ui.icon("error", color="negative", size="20px")
                    ui.label(f"The solver reported an error: {summary['error']}").classes(
                        "text-body2 text-negative"
                    )
            rows = [("Objective", _format(summary.get("objective")))]
            rows += [
                (f"Residual of {name}", f"{value:.3g}")
                for name, value in summary.get("constraints", {}).items()
            ]
            self._table(rows)

    def _parameters_table(self, parameters: List[Dict[str, Any]], optimised: bool):
        ui.label("Free parameters").classes("text-subtitle1")
        if optimised:
            rows = [
                (p["label"], _short(p.get("initial", "")), _short(p["value"]), _bounds(p))
                for p in parameters
            ]
            self._table(rows, ("Parameter", "Initial", "Optimised", "Bounds"))
        else:
            rows = [(p["label"], _short(p["value"]), _bounds(p)) for p in parameters]
            self._table(rows, ("Parameter", "Value", "Bounds"))

    def _trajectory_summary(self, trajectory: Dict[str, Any]):
        state = trajectory.get("final_state", {})
        units = {
            "time": "s",
            "altitude": "km",
            "latitude": "deg",
            "longitude": "deg",
            "speed": "km/s",
            "flight_path_angle": "deg",
            "heading": "deg",
            "mass": "kg",
        }
        with ui.row().classes("w-full gap-8 items-start"):
            with ui.column().classes("gap-1"):
                ui.label("Final state, relative to the rotating body").classes("text-subtitle1")
                self._table(
                    [
                        (
                            name.replace("_", " ").capitalize(),
                            f"{_format(value)} {units.get(name, '')}".strip(),
                        )
                        for name, value in state.items()
                    ]
                )
            with ui.column().classes("gap-1"):
                ui.label("Flight phases").classes("text-subtitle1")
                self._table(
                    [
                        (
                            p["name"],
                            p["type"],
                            f"{p['start']:.2f}",
                            f"{p['end']:.2f}",
                            f"{p['end'] - p['start']:.2f}",
                        )
                        for p in trajectory.get("phases", [])
                    ],
                    ("Phase", "Type", "Start [s]", "End [s]", "Duration [s]"),
                )

    def _export_summary(self, files: List[str]):
        images = [f for f in files if f.lower().endswith(".png")]
        others = [f for f in files if f not in images]
        ui.label(f"{len(files)} files in {self.session.settings.output_dir}").classes(
            "text-subtitle1"
        )
        with (
            ui.element("div")
            .classes("w-full grid gap-3")
            .style("grid-template-columns: repeat(auto-fill, minmax(260px, 1fr))")
        ):
            for path in images:
                with ui.card().classes("q-pa-xs").props("flat bordered"):
                    url = self._image_url(path)
                    if url:
                        ui.image(url).classes("w-full")
                    ui.label(os.path.relpath(path, self.session.settings.output_dir)).classes(
                        "text-caption"
                    )
        if others:
            with ui.expansion(f"{len(others)} other files").props("dense").classes("w-full"):
                for path in others:
                    ui.label(path).classes("text-caption")

    # --- optimisation ---

    def _render_optimisation(self):
        self._dirty_results.discard("optimisation")
        self._progress_drawn = time.time()
        self._optimisation_view = None
        panel = self.panels["optimisation"]
        panel.clear()
        run = self._run(self.current)
        with panel:
            if run is None or run.job.kind != "optimise":
                ui.label("Select an optimisation run to follow its convergence.").classes(
                    "text-body1 text-grey-7"
                )
                return
            job = run.job
            with ui.row().classes("items-center gap-3"):
                ui.label(run.label).classes("text-subtitle1")
                self._status_chip(job.status)
                stats = ui.label().classes("text-body2 text-grey-7")
            if job.status == JobStatus.DONE and job.result:
                self._optimisation_summary(job.result["summary"])
            if not job.progress:
                if job.running:
                    with ui.row().classes("items-center gap-2"):
                        ui.spinner()
                        ui.label("Propagating the initial guess…").classes("text-body1 text-grey-7")
                stats.set_text(f"{job.duration:.1f} s")
                return
            plot = (
                ui.plotly(convergence_figure(job.progress)).classes("w-full").style("height: 560px")
            )
            parameters = ui.column().classes("w-full gap-1")
        self._optimisation_view = (run.number, stats, plot, parameters)
        self._update_optimisation()

    def _update_optimisation(self):
        """Updates the convergence of the optimisation in progress in place, keeping the zoom."""
        run = self._run(self.current)
        view = self._optimisation_view
        if run is None or view is None or view[0] != run.number:
            self._render_optimisation()
            return
        self._progress_drawn = time.time()
        _, stats, plot, parameters = view
        progress = run.job.progress
        refused = sum(1 for p in progress if p["refused"])
        text = f"{len(progress)} evaluations, {run.job.duration:.1f} s"
        stats.set_text(text + (f", {refused} failed propagations" if refused else ""))
        plot.update_figure(convergence_figure(progress))
        parameters.clear()
        last = progress[-1]
        with parameters:
            ui.label(f"Parameters at evaluation {last['evaluation']}").classes("text-subtitle1")
            self._table(
                [(name, _short(value)) for name, value in last["parameters"].items()],
                ("Parameter", "Value"),
            )

    # --- log and runs ---

    def _refresh_log(self, reset: bool = False):
        run = self._run(self.current)
        if run is None:
            self.log.clear()
            self._log_run, self._log_lines = None, 0
            return
        if reset or self._log_run != run.number:
            self.log.clear()
            self._log_run, self._log_lines = run.number, 0
        lines = run.job.log
        for line in lines[self._log_lines :]:
            self.log.push(line)
        self._log_lines = len(lines)

    def _render_runs(self):
        panel = self.panels["runs"]
        panel.clear()
        with panel:
            if not self.session.runs:
                ui.label("No runs yet.").classes("text-body1 text-grey-7")
                return
            for run in reversed(self.session.runs):
                job = run.job
                with (
                    ui.row()
                    .classes("w-full items-center no-wrap gap-3 q-py-xs")
                    .style("border-bottom: 1px solid #eeeeee")
                ):
                    ui.element("div").style(
                        "width: 12px; height: 12px; border-radius: 6px; "
                        f"background: {series_color(run.number)}"
                    )
                    with ui.column().classes("gap-0 grow"):
                        ui.label(run.label).classes("text-body1")
                        ui.label(self._run_result_text(run)).classes("text-body2 text-grey-7")
                    self._status_chip(job.status)
                    ui.label(f"{job.duration:.1f} s").classes("text-body2 text-grey-7")
                    ui.button("Show", on_click=lambda n=run.number: self._show_run(n)).props(
                        "flat dense no-caps"
                    )

    def _run_result_text(self, run: Run) -> str:
        job = run.job
        if job.status == JobStatus.FAILED:
            return (job.error or {}).get("message", "failed").splitlines()[0][:120]
        result = job.result or {}
        if "summary" in result:
            summary = result["summary"]
            feasible = "feasible" if summary["feasible"] else "not feasible"
            return f"{feasible}, objective {_format(summary['objective'])}"
        final = run.trajectories.get("final")
        if final:
            state = final.get("final_state", {})
            altitude, mass = _format(state.get("altitude"), 5), _format(state.get("mass"), 6)
            return f"final altitude {altitude} km, mass {mass} kg"
        if "files" in result:
            return f"{len(result['files'])} files"
        return ""

    def _show_run(self, number: int):
        self.current = number
        self.compare = [n for n in self.compare if n != number]
        self.results_tabs.set_value("summary")
        self._refresh_results()
