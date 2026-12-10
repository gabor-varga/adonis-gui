# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""The state of the editor: the document and its file, the history of changes, and the runs.

The session knows nothing about the GUI framework. The GUI changes the document through it and
listens to its changes (:meth:`Session.listen`).
"""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .service import (
    DocPath,
    Issue,
    Job,
    JobManager,
    JobStatus,
    RunSettings,
    defined_names,
    delete_at,
    dump_yaml,
    examples,
    get_at,
    load_yaml,
    set_at,
    validate,
)

__all__ = [
    "Change",
    "Run",
    "Session",
]


class Change:
    """What changed in a session, given to its listeners."""

    VALUE = "value"
    """A value of the document, the form keeps its fields."""
    STRUCTURE = "structure"
    """The structure of the document, e.g. a phase added: the forms are rebuilt."""
    DOCUMENT = "document"
    """The whole document, e.g. after opening a file or an undo."""
    FILE = "file"
    """The file of the document, or whether it is saved."""
    JOBS = "jobs"
    """A run started, progressed or ended."""
    SETTINGS = "settings"
    """The settings of the runs."""


@dataclass
class Run:
    """A run of the session: a job and what the editor shows of it.

    Attributes
    ----------
    job : :class:`~adonis_gui.service.Job`
        The job.
    label : str
        Its name, e.g. ``"Run 2: optimise ascent.yml"``.
    """

    job: Job
    label: str

    @property
    def number(self) -> int:
        """Number of the run, from 1."""
        return self.job.id

    @property
    def trajectories(self) -> Dict[str, Dict[str, Any]]:
        """The sampled trajectories of the run by name: ``final``, and ``initial`` if optimised."""
        result = self.job.result or {}
        if self.job.kind == "evaluate" and "trajectory" in result:
            return {"final": result["trajectory"]}
        out = {}
        if "initial" in result:
            out["initial"] = result["initial"]
        if "final" in result:
            out["final"] = result["final"]
        return out


_COALESCE_SECONDS = 1.5


@dataclass
class _Snapshot:
    document: Dict[str, Any]
    path: Optional[DocPath] = None
    time: float = field(default_factory=time.time)


class Session:
    """The document being edited, its file, its history, and the runs.

    Parameters
    ----------
    jobs : :class:`~adonis_gui.service.JobManager`, optional
        Runs the jobs, a new one by default.
    """

    def __init__(self, jobs: Optional[JobManager] = None):
        """Initializes an empty session."""
        self.document: Dict[str, Any] = {}
        self.path: Optional[Path] = None
        self.name: str = "untitled.yml"
        self.issues: List[Issue] = []
        self.settings = RunSettings()
        self.jobs = jobs or JobManager()
        self.runs: List[Run] = []
        self._saved_text = dump_yaml({})
        self._undo: List[_Snapshot] = []
        self._redo: List[_Snapshot] = []
        self._listeners: List[Callable[[str], None]] = []

    # ------------------------------------------------------------------------------------------
    # Listeners
    # ------------------------------------------------------------------------------------------

    def listen(self, listener: Callable[[str], None]) -> Callable[[], None]:
        """Calls ``listener`` with the :class:`Change` after every change, returns how to stop."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def _notify(self, change: str):
        for listener in list(self._listeners):
            listener(change)

    # ------------------------------------------------------------------------------------------
    # Files
    # ------------------------------------------------------------------------------------------

    def _load(self, document: Dict[str, Any], path: Optional[Path], name: str, saved: bool):
        self.document = document
        self.path = path
        self.name = name
        self._saved_text = dump_yaml(document) if saved else ""
        self._undo.clear()
        self._redo.clear()
        self._validate()
        self._notify(Change.DOCUMENT)
        self._notify(Change.FILE)

    def open(self, path) -> None:
        """Opens a configuration file.

        Raises
        ------
        :class:`~adonis_gui.service.YamlError`
            If the file is not a YAML mapping.
        OSError
            If the file cannot be read.
        """
        path = Path(path).expanduser().resolve()
        self._load(load_yaml(path.read_text()), path, path.name, saved=True)

    def open_text(self, text: str, name: str) -> None:
        """Opens the YAML text of a configuration that has no file yet, e.g. an upload."""
        self._load(load_yaml(text), None, name, saved=False)

    def new(self, example: Optional[str] = None) -> None:
        """Starts a new document.

        It is empty, or a copy of one of the :func:`~adonis_gui.service.examples`.
        """
        if example is None:
            from midas.design.adonis.config import SimulatorConfig

            from .service import default_model_data

            self._load(default_model_data(SimulatorConfig), None, "untitled.yml", saved=False)
        else:
            path = examples()[example]
            self._load(load_yaml(path.read_text()), None, f"{example}.yml", saved=False)

    def save(self, path=None) -> Path:
        """Saves the document, to its file or to ``path``.

        Raises
        ------
        ValueError
            If the document has no file and no path is given.
        """
        if path is not None:
            path = Path(path).expanduser().resolve()
        else:
            path = self.path
        if path is None:
            raise ValueError("The document has no file yet: give a path")
        text = self.yaml()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.path = path
        self.name = path.name
        self._saved_text = text
        self._notify(Change.FILE)
        return path

    def yaml(self) -> str:
        """The document as YAML text."""
        return dump_yaml(self.document)

    @property
    def modified(self) -> bool:
        """True if the document differs from its file."""
        return self.yaml() != self._saved_text

    # ------------------------------------------------------------------------------------------
    # Changes and history
    # ------------------------------------------------------------------------------------------

    def _validate(self):
        self.issues = validate(self.document)

    def _remember(self, path: Optional[DocPath]):
        """Records the document before a change.

        Edits of one value in quick succession (typing) are one step of the history.
        """
        now = time.time()
        last = self._undo[-1] if self._undo else None
        if (
            path is not None
            and last is not None
            and last.path == path
            and now - last.time < _COALESCE_SECONDS
        ):
            last.time = now
        else:
            self._undo.append(_Snapshot(copy.deepcopy(self.document), path, now))
            del self._undo[:-200]
        self._redo.clear()

    def _changed(self, change: str, file_was_modified: bool):
        self._validate()
        self._notify(change)
        if self.modified != file_was_modified:
            self._notify(Change.FILE)

    def get(self, path: DocPath, default: Any = None) -> Any:
        """Returns the value at a path of the document."""
        return get_at(self.document, path, default)

    def set(self, path: DocPath, value: Any, structure: bool = False) -> None:
        """Sets a value of the document, or removes it if ``value`` is None.

        Parameters
        ----------
        path : DocPath
            Path of the value.
        value : Any
            The new value, None to remove the key (a field back to its default).
        structure : bool, optional
            True if the change alters the structure (the forms are rebuilt).
        """
        if get_at(self.document, path, _MISSING) == value and value is not None:
            return
        modified = self.modified
        self._remember(None if structure else path)
        if value is None:
            delete_at(self.document, path)
        else:
            set_at(self.document, path, value)
        self._changed(Change.STRUCTURE if structure else Change.VALUE, modified)

    def replace(self, document: Dict[str, Any]) -> None:
        """Replaces the whole document, e.g. by the YAML editor or the optimised values."""
        if document == self.document:
            return
        modified = self.modified
        self._remember(None)
        self.document = copy.deepcopy(document)
        self._changed(Change.DOCUMENT, modified)

    @property
    def can_undo(self) -> bool:
        """True if there is a change to undo."""
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        """True if there is an undone change to redo."""
        return bool(self._redo)

    def undo(self) -> None:
        """Undoes the last change."""
        if not self._undo:
            return
        modified = self.modified
        self._redo.append(_Snapshot(copy.deepcopy(self.document)))
        self.document = self._undo.pop().document
        self._changed(Change.DOCUMENT, modified)

    def redo(self) -> None:
        """Redoes the last undone change."""
        if not self._redo:
            return
        modified = self.modified
        self._undo.append(_Snapshot(copy.deepcopy(self.document)))
        self.document = self._redo.pop().document
        self._changed(Change.DOCUMENT, modified)

    # ------------------------------------------------------------------------------------------
    # Lists and names
    # ------------------------------------------------------------------------------------------

    def add_item(self, path: DocPath, item: Any, index: Optional[int] = None) -> int:
        """Inserts an item into the list at ``path`` (at its end by default), returns its index."""
        items = list(self.get(path) or [])
        index = len(items) if index is None else index
        items.insert(index, item)
        self.set(path, items, structure=True)
        return index

    def remove_item(self, path: DocPath, index: int) -> None:
        """Removes an item from the list at ``path``."""
        items = list(self.get(path) or [])
        if 0 <= index < len(items):
            del items[index]
            self.set(path, items, structure=True)

    def move_item(self, path: DocPath, index: int, offset: int) -> int:
        """Moves an item of the list at ``path`` by ``offset`` places, returns its new index."""
        items = list(self.get(path) or [])
        target = index + offset
        if not (0 <= index < len(items) and 0 <= target < len(items)):
            return index
        items.insert(target, items.pop(index))
        self.set(path, items, structure=True)
        return target

    def names(self) -> Dict[str, List[str]]:
        """The names the document defines.

        See :func:`~adonis_gui.service.defined_names`.
        """
        return defined_names(self.document)

    def rename_stage(self, index: int, name: str) -> None:
        """Renames a stage and the references to it (active stages, jettisons, empty fuel)."""
        old = self.get(("vehicle", "stages", index, "name"))
        document = copy.deepcopy(self.document)
        set_at(document, ("vehicle", "stages", index, "name"), name)
        if old:
            _rename_references(document.get("flight_phases") or [], str(old), name)
        self.replace(document)

    def rename_aerodynamic_model(self, old: str, new: str) -> None:
        """Renames an aerodynamic model and the phases that refer to it."""
        models = self.get(("aerodynamic_models",)) or {}
        if old not in models or not new or new in models:
            return
        document = copy.deepcopy(self.document)
        document["aerodynamic_models"] = {
            (new if key == old else key): value for key, value in models.items()
        }
        for phase in document.get("flight_phases") or []:
            config = phase.get("config") if isinstance(phase, dict) else None
            if isinstance(config, dict) and config.get("aerodynamic_model") == old:
                config["aerodynamic_model"] = new
        self.replace(document)

    def issues_at(self, path: DocPath) -> List[Issue]:
        """The issues of exactly this path."""
        return [issue for issue in self.issues if issue.path == tuple(path)]

    def issues_under(self, path: DocPath) -> List[Issue]:
        """The issues of this path and of everything below it."""
        path = tuple(path)
        return [issue for issue in self.issues if issue.path[: len(path)] == path]

    # ------------------------------------------------------------------------------------------
    # Runs
    # ------------------------------------------------------------------------------------------

    def set_settings(self, settings: RunSettings) -> None:
        """Changes the settings of the runs."""
        self.settings = settings
        self._notify(Change.SETTINGS)

    def run(self, kind: str) -> Run:
        """Starts a job on the document.

        Raises
        ------
        ValueError
            If a job is already running (one at a time), or the kind is unknown.
        """
        if self.jobs.running:
            raise ValueError("A run is in progress: stop it or wait for it to end")
        job = self.jobs.submit(kind, self.document, self.settings)
        run = Run(job, f"Run {job.id}: {kind} {self.name}")
        self.runs.append(run)
        self._notify(Change.JOBS)
        return run

    @property
    def running(self) -> Optional[Run]:
        """The run in progress, if any."""
        return next((run for run in self.runs if run.job.running), None)

    def poll(self) -> bool:
        """Collects the events of the run in progress, returns True if anything changed."""
        changed = self.jobs.poll()
        if changed:
            self._notify(Change.JOBS)
        return bool(changed)

    def stop(self) -> None:
        """Cancels the run in progress."""
        run = self.running
        if run is not None:
            self.jobs.cancel(run.job)
            self._notify(Change.JOBS)

    def apply_optimised(self, run: Run) -> None:
        """Replaces the document by the optimised document of a run.

        Raises
        ------
        ValueError
            If the run is not a finished optimisation.
        """
        if run.job.kind != "optimise" or run.job.status != JobStatus.DONE:
            raise ValueError(f"{run.label} is not a finished optimisation")
        self.replace(run.job.result["document"])

    def restore(self, run: Run) -> None:
        """Replaces the document by the one a run was started with."""
        self.replace(run.job.document)

    def shutdown(self) -> None:
        """Cancels the run in progress."""
        self.jobs.shutdown()


_MISSING = object()


def _rename_references(phases: List[Any], old: str, new: str):
    """Renames the stage ``old`` in the active stages, jettisons and empty fuel conditions."""
    for phase in phases:
        config = phase.get("config") if isinstance(phase, dict) else None
        if not isinstance(config, dict):
            continue
        stages = config.get("active_stages")
        if isinstance(stages, list):
            config["active_stages"] = [new if s == old else s for s in stages]
        for key in ("event", "stop_condition"):
            envelope = config.get(key)
            inner = envelope.get("config") if isinstance(envelope, dict) else None
            if isinstance(inner, dict) and inner.get("stage") == old:
                inner["stage"] = new
