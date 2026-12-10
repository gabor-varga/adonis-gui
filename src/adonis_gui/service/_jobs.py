# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""Jobs of an editor in worker processes.

Each job runs in its own process, started with ``spawn``: GODOT objects cannot be sent between
processes, a crash in GODOT or a solver does not take the editor down, and a job is cancelled by
ending its process (a solver cannot be interrupted otherwise). The editor calls
:meth:`JobManager.poll` regularly to collect the events of the running jobs.
"""

from __future__ import annotations

import copy
import itertools
import multiprocessing
import queue as _queue
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ._worker import JOB_KINDS, RunSettings, run_job

__all__ = [
    "Job",
    "JobManager",
    "JobStatus",
]


class JobStatus:
    """The states of a :class:`Job`."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Job:
    """A job and what it has sent so far.

    Attributes
    ----------
    id : int
        Number of the job, from 1.
    kind : str
        ``"evaluate"``, ``"optimise"`` or ``"export"``.
    document : Dict[str, Any]
        A copy of the document the job runs on.
    settings : :class:`~adonis_gui.service.RunSettings`
        Its settings.
    status : str
        One of the :class:`JobStatus` values.
    started : float
        Start time (seconds since the epoch).
    finished : float | None
        End time, None while it runs.
    log : List[str]
        Lines written by GODOT, the solver and the loggers.
    progress : List[Dict[str, Any]]
        The evaluations of an optimisation.
    result : Dict[str, Any] | None
        The result of a job that is done.
    error : Dict[str, str] | None
        What went wrong in a job that failed: ``message``, ``details``, ``traceback``.
    """

    id: int
    kind: str
    document: Dict[str, Any]
    settings: RunSettings
    status: str = JobStatus.RUNNING
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    log: List[str] = field(default_factory=list)
    progress: List[Dict[str, Any]] = field(default_factory=list)
    result: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, str]] = None

    @property
    def running(self) -> bool:
        """True while the job runs."""
        return self.status == JobStatus.RUNNING

    @property
    def duration(self) -> float:
        """Seconds since the start, or from the start to the end of a finished job."""
        return (self.finished or time.time()) - self.started


class JobManager:
    """Starts jobs in worker processes and collects their events.

    .. code-block:: python

        jobs = JobManager()
        job = jobs.submit("evaluate", document, RunSettings())
        while job.running:
            jobs.poll()
            time.sleep(0.1)
        trajectory = job.result["trajectory"]
    """

    def __init__(self):
        """Initializes a manager without jobs."""
        self._context = multiprocessing.get_context("spawn")
        self._ids = itertools.count(1)
        self._processes: Dict[int, Any] = {}
        self._queues: Dict[int, Any] = {}
        self.jobs: List[Job] = []

    def submit(self, kind: str, document: Dict[str, Any], settings: RunSettings) -> Job:
        """Starts a job.

        Parameters
        ----------
        kind : str
            ``"evaluate"``, ``"optimise"`` or ``"export"``.
        document : Dict[str, Any]
            The YAML data of the configuration, copied.
        settings : :class:`~adonis_gui.service.RunSettings`
            The settings.

        Returns
        -------
        :class:`Job`
            The running job.

        Raises
        ------
        ValueError
            If the kind is unknown.
        """
        if kind not in JOB_KINDS:
            raise ValueError(f"Unknown job '{kind}', expected one of {', '.join(JOB_KINDS)}")
        job = Job(next(self._ids), kind, copy.deepcopy(document), settings)
        events = self._context.Queue()
        process = self._context.Process(
            target=run_job,
            args=(kind, job.document, settings, events),
            name=f"adonis-{kind}-{job.id}",
            daemon=True,
        )
        process.start()
        self._processes[job.id] = process
        self._queues[job.id] = events
        self.jobs.append(job)
        return job

    def job(self, job_id: int) -> Optional[Job]:
        """Returns a job by its number."""
        return next((job for job in self.jobs if job.id == job_id), None)

    @property
    def running(self) -> List[Job]:
        """The jobs that are running."""
        return [job for job in self.jobs if job.running]

    def poll(self) -> List[Job]:
        """Collects the events of the running jobs, without waiting.

        Returns
        -------
        List[:class:`Job`]
            The jobs that received events or ended.
        """
        changed = []
        for job in self.running:
            received = self._drain(job)
            if job.running and not self._processes[job.id].is_alive():
                # The process may have sent its last events just before it ended
                time.sleep(0.05)
                self._drain(job)
                if job.running:
                    code = self._processes[job.id].exitcode
                    self._finish(
                        job,
                        JobStatus.FAILED,
                        error={
                            "type": "WorkerExit",
                            "message": "The worker process ended without a result "
                            f"(exit code {code})",
                            "details": "",
                            "traceback": "",
                        },
                    )
                received = True
            if received:
                changed.append(job)
        return changed

    def _drain(self, job: Job) -> bool:
        """Applies the events a running job has sent, returns True if there were any."""
        received = False
        while job.running:
            try:
                event, data = self._queues[job.id].get_nowait()
            except _queue.Empty:
                break
            received = True
            self._apply(job, event, data)
        return received

    def _apply(self, job: Job, event: str, data: Any):
        if event == "log":
            job.log.append(data)
        elif event == "progress":
            job.progress.append(data)
        elif event == "result":
            self._finish(job, JobStatus.DONE, result=data)
        elif event == "error":
            job.log.append(data.get("details") or data.get("message", ""))
            self._finish(job, JobStatus.FAILED, error=data)

    def _finish(self, job: Job, status: str, result=None, error=None):
        job.status = status
        job.finished = time.time()
        job.result = result
        job.error = error
        process = self._processes.pop(job.id, None)
        if process is not None:
            process.join(timeout=1.0)
        events = self._queues.pop(job.id, None)
        if events is not None:
            events.close()

    def cancel(self, job: Job) -> None:
        """Cancels a running job by ending its process. A finished job is left as it is."""
        if not job.running:
            return
        process = self._processes.get(job.id)
        if process is not None and process.is_alive():
            process.terminate()
            process.join(timeout=5.0)
            if process.is_alive():
                process.kill()
                process.join(timeout=5.0)
        self._finish(job, JobStatus.CANCELLED)

    def shutdown(self) -> None:
        """Cancels all running jobs."""
        for job in self.running:
            self.cancel(job)
