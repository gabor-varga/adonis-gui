# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""The jobs of an editor, run in a worker process.

A job gets the document (the YAML data of a configuration) and the :class:`RunSettings`, and sends
events to a queue: the lines that GODOT, the solver and the loggers write (``"log"``), the
evaluations of an optimisation (``"progress"``) and at the end its result (``"result"``) or what
went wrong (``"error"``). Results are plain data (the trajectories those of
:meth:`midas.design.adonis.PostProcessor.sample`), so that they can be sent to another process.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ._document import _document_path, _parse_model_path, format_path, get_at

__all__ = [
    "JOB_KINDS",
    "RunSettings",
    "run_job",
]

JOB_KINDS = ("evaluate", "optimise", "export")
"""The kinds of jobs: propagate the trajectory, optimise it, or write its plots and files."""


@dataclass(frozen=True)
class RunSettings:
    """The settings of a job, besides the configuration.

    Attributes
    ----------
    universe : str | None
        Path of a GODOT universe file. By default a minimal universe around the central body, see
        :func:`~midas.design.adonis.cli.default_universe_config`.
    output_dir : str | None
        Directory for the GODOT files of the Simulator (``tra.yml``, ``pro.yml``, ...), and for the
        plots of an export. Required for an export, no files are written without it.
    steps : int
        Number of time steps of the sampled trajectories.
    """

    universe: Optional[str] = None
    output_dir: Optional[str] = None
    steps: int = 500


Emit = Callable[[str, Any], None]

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# GODOT's information and debug lines, about ten for every propagation, are left out
_GODOT_CHATTER = re.compile(r"^(INFO|DEBUG)\s*\(\s*\d+\)")


class _OutputCapture:
    """Sends what the process writes to its standard output and error to the events, by line.

    The file descriptors are redirected, so the output of GODOT and the solvers (C++) is caught as
    well as Python's. They go to a temporary file, which a thread reads as it grows: writing to a
    file never blocks, whereas a pipe that is full would block a writer that holds the GIL, and
    the reader needs the GIL to empty it.
    """

    _INTERVAL = 0.1

    def __init__(self, emit: Emit):
        """Initializes the capture, which :meth:`start` starts."""
        self._emit = emit
        self._saved: List[int] = []
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._path: Optional[str] = None
        self._stream = None

    def start(self):
        """Redirects the standard output and error to the file and starts reading it."""
        sys.stdout.flush()
        sys.stderr.flush()
        fd, self._path = tempfile.mkstemp(prefix="adonis-job-", suffix=".log")
        self._stream = open(self._path, "rb")  # closed by the reader
        try:
            # The open descriptors keep the file, and a job that is ended leaves nothing behind
            os.unlink(self._path)
            self._path = None
        except OSError:  # an open file cannot be removed on some platforms
            pass
        self._saved = [os.dup(1), os.dup(2)]
        os.dup2(fd, 1)
        os.dup2(fd, 2)
        os.close(fd)
        _unbuffered_c_stdout()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        pending = b""
        with self._stream as stream:
            while True:
                stopping = self._stop.is_set()
                data = stream.read()
                if data:
                    *lines, pending = (pending + data).split(b"\n")
                    for raw in lines:
                        self._send(raw)
                elif stopping:
                    break
                else:
                    self._stop.wait(self._INTERVAL)
        if pending:
            self._send(pending)

    def _send(self, raw: bytes):
        line = _ANSI.sub("", raw.decode("utf-8", "replace")).rstrip()
        if line and not _GODOT_CHATTER.match(line):
            self._emit("log", line)

    def stop(self):
        """Restores the standard output and error, and sends what is left to read."""
        sys.stdout.flush()
        sys.stderr.flush()
        _flush_c_stdout()
        os.dup2(self._saved[0], 1)
        os.dup2(self._saved[1], 2)
        for fd in self._saved:
            os.close(fd)
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        if self._path is not None:
            os.unlink(self._path)
            self._path = None


def _libc():
    try:
        return ctypes.CDLL(None)
    except OSError:  # not on every platform
        return None


def _unbuffered_c_stdout():
    """Makes C's stdout unbuffered, so that the lines of a solver arrive as they are written."""
    libc = _libc()
    try:
        stdout = ctypes.c_void_p.in_dll(libc, "stdout")
        libc.setvbuf(stdout, None, 2, 0)  # _IONBF
    except (AttributeError, ValueError, TypeError):
        pass


def _flush_c_stdout():
    libc = _libc()
    if libc is not None:
        try:
            libc.fflush(None)
        except AttributeError:
            pass


def _build(document: Dict[str, Any], settings: RunSettings, emit: Emit):
    """Returns the configuration and the Simulator of a document."""
    from godot import cosmos
    from midas.design.adonis.cli import default_universe_config
    from midas.design.adonis.config import SimulatorConfig

    config = SimulatorConfig.from_dict(document)
    if settings.universe:
        universe = cosmos.Universe(cosmos.util.load_yaml(str(settings.universe)))
        emit("log", f"Read universe {settings.universe}")
    else:
        universe = cosmos.Universe(default_universe_config(config.environment.central_body))
    if settings.output_dir:
        Path(settings.output_dir).mkdir(parents=True, exist_ok=True)
    simulator = config.build(universe, output_dir=settings.output_dir)
    return config, simulator


def readable_path(document: Dict[str, Any], path) -> str:
    """Returns a path of the document for people, with the names of the phases and stages.

    For example ``turn1 › steering law › turn rate`` for
    ``flight_phases[2].config.steering_law.config.turn_rate``.
    """
    parts: List[str] = []
    node: Any = document
    for key in path:
        node = get_at(node, (key,))
        if key == "config":
            continue
        if isinstance(key, int):
            # An item of a list is named by its name, else by its number
            name = get_at(node, ("config", "name")) or get_at(node, ("name",))
            list_name = parts.pop() if parts else ""
            parts.append(str(name) if name else f"{list_name} {key + 1}".strip())
        else:
            parts.append(str(key).replace("_", " "))
    return " › ".join(parts) or format_path(tuple(path))


def _sample(simulator, settings: RunSettings) -> Dict[str, Any]:
    """Returns the computed trajectory of a Simulator as plain data."""
    from midas.design.adonis import PostProcessor

    return PostProcessor(simulator, steps=settings.steps).sample()


def _free_parameters(
    config, document: Dict[str, Any], simulator, shifts: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Returns the free parameters with their paths in the document.

    Their names are those of the optimisation problem, which the progress of an optimisation uses.
    An epoch moves by a time from it: its bounds are times from its current value. ``shifts``, if
    given, receives the epoch where the problem's value of each epoch, in seconds, is zero.
    """
    from midas.design.adonis.config import EpochParameterConfig, ParameterConfig

    names = {}
    for name, param in simulator.problem_parameters.items():
        names[id(param)] = name
        # The problem may pass an affine function of a user parameter, e.g. of an epoch's offset
        source = getattr(param, "source", None)
        if source is not None:
            names.setdefault(id(source), name)
    out = []
    for model_path, model in config.iter_children():
        epoch = isinstance(model, EpochParameterConfig)
        if not ((epoch or isinstance(model, ParameterConfig)) and model.is_free):
            continue
        runtime = model.runtime.offset if epoch else model.runtime
        bounds = model.current_bounds() if epoch else model.bounds
        path = _document_path(document, _parse_model_path(model_path))
        entry = {
            "name": names.get(id(runtime), ""),
            "path": list(path),
            "label": readable_path(document, path),
            "value": str(model.current_value()),
            "bounds": [str(b) for b in bounds] if bounds else None,
        }
        if epoch and entry["name"] and shifts is not None:
            value = simulator.problem_parameters[entry["name"]].value.si
            shifts[entry["name"]] = model.runtime.epoch - value
        out.append(entry)
    return out


def _parameter_text(value, shift=None) -> str:
    """Returns the text of a value of the problem, as an epoch if it has the epoch's shift."""
    if shift is None:
        return str(value)
    return (shift + value.si).calStr("TDB", 3)


def evaluate(document: Dict[str, Any], settings: RunSettings, emit: Emit) -> Dict[str, Any]:
    """Propagates the trajectory of a document.

    Returns
    -------
    Dict[str, Any]
        ``trajectory``: the sampled trajectory, ``parameters``: the free parameters, and
        ``has_target``.
    """
    config, simulator = _build(document, settings, emit)
    start = time.time()
    simulator.compute(False)
    emit("log", f"Propagated the trajectory in {time.time() - start:.2f} s")
    return {
        "trajectory": _sample(simulator, settings),
        "parameters": _free_parameters(config, document, simulator),
        "has_target": config.target is not None,
    }


def optimise(document: Dict[str, Any], settings: RunSettings, emit: Emit) -> Dict[str, Any]:
    """Optimises the trajectory of a document, as the command line ``adonis`` does.

    The solver is taken from the ``optimiser`` section, else the default of
    :meth:`~midas.design.adonis.Simulator.optimise`. Every evaluation is sent as a ``"progress"``
    event.

    Returns
    -------
    Dict[str, Any]
        ``initial`` and ``final``: the sampled trajectories before and after the optimisation,
        ``summary``: feasibility, objective, constraint residuals, and the error the solver
        reported (``error``, None without), ``parameters``: the free parameters before and
        after, ``document``: the document with the optimised values.

    Raises
    ------
    ValueError
        If the document has no target or no free parameters.
    """
    config, simulator = _build(document, settings, emit)
    if config.target is None:
        raise ValueError("The configuration has no target: there is nothing to optimise")
    simulator.compute(False)
    shifts: Dict[str, Any] = {}
    parameters = _free_parameters(config, document, simulator, shifts)
    if not parameters:
        raise ValueError("The configuration has no free parameters: there is nothing to optimise")
    initial = _sample(simulator, settings)
    solver_config = config.solver_config()
    algorithm = solver_config.algorithm if solver_config else "the default solver"
    emit("log", f"Optimising {len(parameters)} free parameters with {algorithm}")

    start = time.time()

    def progress(report):
        emit(
            "progress",
            {
                "evaluation": report.evaluation,
                "time": time.time() - start,
                "objective": float(report.objective),
                "constraints": {name: float(value) for name, value in report.constraints.items()},
                "parameters": {
                    name: _parameter_text(value, shifts.get(name))
                    for name, value in report.parameters.items()
                },
                "refused": report.refused,
            },
        )

    with _OptimiserErrors() as errors:
        result = simulator.optimise(solver_config, progress=progress)
    emit("log", f"Optimised in {time.time() - start:.1f} s, feasible: {result.feasible}")
    error = _optimiser_error(errors.messages, list(simulator.problem_parameters), parameters)
    simulator.compute(False)
    final_parameters = _free_parameters(config, document, simulator)
    for before, after in zip(parameters, final_parameters, strict=True):
        after["initial"] = before["value"]
    return {
        "initial": initial,
        "final": _sample(simulator, settings),
        "summary": {
            "feasible": bool(result.feasible),
            "objective": float(result.objective),
            "constraints": {name: float(value) for name, value in result.constraints.items()},
            "algorithm": solver_config.algorithm if solver_config else None,
            "duration": time.time() - start,
            "error": error,
        },
        "parameters": final_parameters,
        "document": config.to_dict(),
    }


class _OptimiserErrors(logging.Handler):
    """Collects the errors that midas logs during an optimisation.

    midas catches an error of the solver, logs it and returns an infeasible result at the initial
    guess, so the error is only known from the log.
    """

    def __init__(self):
        super().__init__(logging.ERROR)
        self.messages: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Keeps the message of the error, the one of its exception if it has one."""
        error = record.exc_info[1] if record.exc_info else None
        self.messages.append(str(error).strip() if error is not None else record.getMessage())

    def __enter__(self) -> "_OptimiserErrors":
        logging.getLogger("midas").addHandler(self)
        return self

    def __exit__(self, *exc) -> None:
        logging.getLogger("midas").removeHandler(self)


# pagmo's errors name the place in its source, the reason is on the line "what: ..."
_PAGMO_WHAT = re.compile(r"^what:\s*(.+)$", re.MULTILINE)
_PAGMO_INDEX = re.compile(r"\bat index (\d+)")


def _optimiser_error(
    messages: List[str], problem_names: List[str], parameters: List[Dict[str, Any]]
) -> Optional[str]:
    """Returns the reason the solver stopped with an error, None if it did not.

    A parameter that the solver names by its index in the decision vector is named by its label.
    """
    if not messages:
        return None
    message = messages[-1]
    what = _PAGMO_WHAT.search(message)
    if what:
        message = what.group(1).strip()
    labels = {p["name"]: p["label"] for p in parameters}

    def label(match: re.Match) -> str:
        index = int(match.group(1))
        if index < len(problem_names) and problem_names[index] in labels:
            return f"{match.group(0)} ({labels[problem_names[index]]})"
        return match.group(0)

    return _PAGMO_INDEX.sub(label, message)


def export(document: Dict[str, Any], settings: RunSettings, emit: Emit) -> Dict[str, Any]:
    """Writes the GODOT files of the trajectory of a document and its plots.

    The plots are those of :meth:`~midas.design.adonis.PostProcessor.save`, in ``plots`` under the
    output directory.

    Returns
    -------
    Dict[str, Any]
        ``files``: the paths of the files written.

    Raises
    ------
    ValueError
        If the settings have no output directory.
    """
    if not settings.output_dir:
        raise ValueError("An export needs an output directory")
    config, simulator = _build(document, settings, emit)
    simulator.compute(False)
    plots = simulator.post_process(os.path.join(settings.output_dir, "plots"))
    files = sorted(str(path) for path in Path(settings.output_dir).rglob("*") if path.is_file())
    emit("log", f"Wrote {len(plots)} plots and {len(files) - len(plots)} other files")
    return {"files": files}


_JOBS = {"evaluate": evaluate, "optimise": optimise, "export": export}


def _error(error: BaseException) -> Dict[str, str]:
    """Returns the message of an error, the line GODOT names as the cause, and the traceback."""
    from pydantic import ValidationError

    if isinstance(error, ValidationError):
        problems = [
            f"{'.'.join(str(key) for key in item['loc']) or 'configuration'}: {item['msg']}"
            for item in error.errors()
        ]
        text = "\n".join(problems)
    else:
        text = str(error).strip() or type(error).__name__
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    cause = next((line for line in lines if line.startswith("What")), None)
    message = cause or lines[0]
    tb = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    return {"type": type(error).__name__, "message": message, "details": text, "traceback": tb}


def run_job(kind: str, document: Dict[str, Any], settings: RunSettings, queue) -> None:
    """Runs a job and sends its events to a queue, the target of a worker process.

    Parameters
    ----------
    kind : str
        One of :data:`JOB_KINDS`.
    document : Dict[str, Any]
        The YAML data of the configuration.
    settings : :class:`RunSettings`
        The settings.
    queue : multiprocessing.Queue
        Receives ``(event, data)`` tuples, the last one ``("result", ...)`` or ``("error", ...)``.
    """

    def emit(event: str, data: Any):
        queue.put((event, data))

    capture = _OutputCapture(emit)
    capture.start()
    try:
        result = _JOBS[kind](document, settings, emit)
    except BaseException as error:  # everything goes back to the editor, also a KeyboardInterrupt
        capture.stop()
        emit("error", _error(error))
    else:
        capture.stop()
        emit("result", result)
