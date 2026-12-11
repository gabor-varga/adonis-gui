# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""Test module for the ADONIS GUI: its session, its figures and its page."""

import contextlib
import io
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from adonis_gui import _figures as figures
from adonis_gui import service
from adonis_gui._form import with_algorithm
from adonis_gui._session import Change, Session


class _NoJobs:
    """A job manager that is never asked to run anything."""

    running = []

    def shutdown(self):
        """Does nothing."""
        pass


class SessionTest(unittest.TestCase):
    """The document, its history and its file."""

    def setUp(self):
        """Starts a session on the ascent example."""
        self.session = Session(jobs=_NoJobs())
        self.changes = []
        self.session.listen(self.changes.append)
        self.session.new("ascent")

    def test_new_and_modified(self):
        """A new document is not saved and is checked."""
        self.assertEqual("ascent.yml", self.session.name)
        self.assertIsNone(self.session.path)
        self.assertEqual([], self.session.issues)
        self.assertEqual([Change.DOCUMENT, Change.FILE], self.changes)
        self.assertTrue(self.session.modified)  # not saved yet

        empty = Session(jobs=_NoJobs())
        empty.new()
        self.assertIn("vehicle", empty.document)
        self.assertTrue(empty.issues)  # the names are still to be given

    def test_edit_undo_redo(self):
        """Edits are checked, undone and redone; typing in a field is one step."""
        path = ("vehicle", "stages", 0, "dry_mass")
        self.session.set(path, "100 kgg")
        self.assertEqual(Change.VALUE, self.changes[-1])
        self.assertEqual([path], [issue.path for issue in self.session.issues])
        self.assertEqual([path], [issue.path for issue in self.session.issues_under(("vehicle",))])
        self.assertEqual([], self.session.issues_at(("vehicle",)))
        # Typing in one field is one step of the history
        self.session.set(path, "100 kg")
        self.session.set(path, "120 kg")
        self.assertTrue(self.session.can_undo)
        self.session.undo()
        self.assertEqual("100 kg", self.session.get(path))
        self.assertEqual(Change.DOCUMENT, self.changes[-1])
        self.assertFalse(self.session.can_undo)
        self.session.redo()
        self.assertEqual("120 kg", self.session.get(path))
        # None removes a key
        self.session.set(("vehicle", "stages", 0, "fuel"), None)
        self.assertNotIn("fuel", self.session.get(("vehicle", "stages", 0)))

    def test_lists_and_names(self):
        """Items are added, moved and removed; a renamed stage is renamed everywhere."""
        phases = ("flight_phases",)
        names = self.session.names()["flight_phase"]
        index = self.session.add_item(phases, {"type": "Coast", "config": {"name": "extra"}}, 1)
        self.assertEqual(1, index)
        self.assertEqual(Change.STRUCTURE, self.changes[-1])
        self.assertEqual("extra", self.session.names()["flight_phase"][1])
        self.assertEqual(2, self.session.move_item(phases, 1, 1))
        self.assertEqual("extra", self.session.names()["flight_phase"][2])
        self.assertEqual(2, self.session.move_item(phases, 2, 100))  # out of the list: no move
        self.session.remove_item(phases, 2)
        self.assertEqual(names, self.session.names()["flight_phase"])

        self.session.rename_stage(0, "core")
        self.assertEqual(["core"], self.session.names()["stage"])
        for phase in self.session.document["flight_phases"]:
            if phase["type"] == "Powered":
                self.assertEqual(["core"], phase["config"]["active_stages"])
        self.assertEqual([], self.session.issues)

    def test_rename_aerodynamic_model(self):
        """A renamed aerodynamic model is renamed in the phases."""
        self.session.new("mars_landing")
        self.session.rename_aerodynamic_model("parachute", "chute")
        self.assertEqual(["capsule", "chute"], self.session.names()["aerodynamic_model"])
        models = [
            p["config"].get("aerodynamic_model") for p in self.session.document["flight_phases"]
        ]
        self.assertIn("chute", models)
        self.assertNotIn("parachute", models)
        self.assertEqual([], self.session.issues)
        # A name that exists already is refused
        self.session.rename_aerodynamic_model("chute", "capsule")
        self.assertEqual(["capsule", "chute"], self.session.names()["aerodynamic_model"])

    def test_files(self):
        """Documents are saved, opened and uploaded."""
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                self.session.save()
            path = self.session.save(Path(folder) / "copy.yml")
            self.assertFalse(self.session.modified)
            self.assertEqual("copy.yml", self.session.name)
            self.session.set(("vehicle", "name"), "LV")
            self.assertTrue(self.session.modified)
            self.session.save()
            other = Session(jobs=_NoJobs())
            other.open(path)
            self.assertEqual("LV", other.get(("vehicle", "name")))
            self.assertFalse(other.modified)
            other.open_text("environment: {central_body: Mars}", "upload.yml")
            self.assertEqual("upload.yml", other.name)
            self.assertIsNone(other.path)
            with self.assertRaises(service.YamlError):
                other.open_text("[1, 2]", "list.yml")

    def test_replace(self):
        """The whole document is replaced and restored."""
        document = dict(self.session.document, vehicle={"name": "X", "stages": []})
        self.session.replace(document)
        self.assertEqual("X", self.session.get(("vehicle", "name")))
        self.assertTrue(self.session.issues)
        self.session.undo()
        self.assertEqual("SC", self.session.get(("vehicle", "name")))


def _trajectory(start_lon: float = 170.0, steps: int = 20, radius: float = 6378.0) -> dict:
    """Returns a sampled trajectory like those of the service, without GODOT."""
    time = [10.0 * i for i in range(steps + 1)]
    lon = [((start_lon + 1.0 * i + 180.0) % 360.0) - 180.0 for i in range(steps + 1)]
    lat = [0.5 * i for i in range(steps + 1)]
    altitude = [float(i) for i in range(steps)] + [math.nan]
    xyz = [
        [radius + a if not math.isnan(a) else math.nan for a in altitude],
        [0.0] * (steps + 1),
        lat,
    ]
    return {
        "kind": "ascent",
        "time_label": "Time from launch [s]",
        "time": time,
        "quantities": {
            "altitude": {"label": "Altitude [km]", "values": altitude},
            "longitude": {"label": "Longitude [deg]", "values": lon},
            "latitude": {"label": "Latitude [deg]", "values": lat},
        },
        "phases": [
            {"name": "boost", "type": "Powered", "start": 0.0, "end": 100.0},
            {"name": "coast", "type": "Coast", "start": 100.0, "end": time[-1]},
        ],
        "body": {
            "name": "Earth",
            "radius": radius,
            "flattening": 0.0034,
            "axes": "ITRF",
            "image": None,
        },
        "position": {"inertial": xyz, "fixed": xyz},
        "final_state": {"time": time[-1]},
    }


class FiguresTest(unittest.TestCase):
    """The plotly figures of the results."""

    def setUp(self):
        """Creates the series of a run and of its initial guess."""
        self.series = [
            figures.Series(_trajectory(), "Run 1", figures.series_color(1)),
            figures.Series(
                _trajectory(160.0), "Run 1 initial guess", figures.series_color(1), "dash"
            ),
        ]

    def test_colours(self):
        """The colour of a run follows its number."""
        self.assertEqual(figures.SERIES_COLORS[0], figures.series_color(1))
        self.assertEqual(
            figures.SERIES_COLORS[0], figures.series_color(1 + len(figures.SERIES_COLORS))
        )

    def test_time(self):
        """Quantities over time, one panel each, with gaps and phase marks."""
        fig = figures.time_figure(self.series, ["altitude", "latitude"])
        self.assertEqual(4, len(fig.data))
        self.assertEqual(
            ["Altitude [km]", "Latitude [deg]"], [a.text for a in fig.layout.annotations[:2]]
        )
        self.assertIsNone(fig.data[0].y[-1])  # NaN is a gap
        self.assertIn("boost", [a.text for a in fig.layout.annotations])
        self.assertEqual("dash", fig.data[1].line.dash)

    def test_profile(self):
        """One quantity over another."""
        fig = figures.profile_figure(self.series[:1], "longitude", "altitude")
        self.assertEqual(1, len(fig.data))
        self.assertEqual("Longitude [deg]", fig.layout.xaxis.title.text)

    def test_ground_track(self):
        """Ground tracks are broken at the date line and zoomed on."""
        fig = figures.ground_track_figure(self.series[:1], "/image.jpg")
        track = fig.data[1]
        # The track crossing the date line is broken there
        self.assertIn(None, list(track.x))
        self.assertEqual("/image.jpg", fig.layout.images[0].source)
        width = fig.layout.xaxis.range[1] - fig.layout.xaxis.range[0]
        self.assertGreaterEqual(width, 10.0)
        self.assertEqual(([-180, 180], [-90, 90]), figures._zoom([], []))

    def test_trajectory(self):
        """A short trajectory is zoomed on in 3D."""
        fig = figures.trajectory_figure(self.series[:1], "inertial")
        self.assertEqual(["surface", "scatter3d"], [trace.type for trace in fig.data])
        # A short trajectory is zoomed on, a long one shows the whole body
        self.assertIsNotNone(fig.layout.scene.xaxis.range)
        self.assertIsNotNone(fig.layout.scene.camera.up)
        points = np.array([[7000.0, -7000.0], [0.0, 0.0], [0.0, 0.0]])
        self.assertIsNone(figures._scene_ranges(points, 6378.0))

    def test_convergence(self):
        """The objective and the residuals of an optimisation."""
        progress = [
            {
                "evaluation": i,
                "objective": float(i),
                "constraints": {"c": 10.0**-i},
                "refused": i == 2,
            }
            for i in range(1, 5)
        ]
        fig = figures.convergence_figure(progress)
        self.assertEqual(
            ["Objective", "c", "Failed propagation"], [trace.name for trace in fig.data]
        )
        self.assertIsNone(fig.data[0].y[1])
        self.assertEqual("log", fig.layout.yaxis2.type)


class PageTest(unittest.TestCase):
    """The helpers of the page."""

    def test_nodes(self):
        """Paths of the document map to the nodes of the outline and back."""
        from adonis_gui import _app

        for node in (
            "environment",
            "vehicle",
            "stage:1",
            "aero",
            "aero:chute",
            "initial",
            "target",
            "phases",
            "phase:3",
            "optimiser",
        ):
            self.assertEqual(node, _app.node_of(_app.path_of(node)))
        self.assertEqual(
            "phase:2",
            _app.node_of(("flight_phases", 2, "config", "stop_condition", "config", "dt")),
        )
        self.assertEqual("stage:0", _app.node_of(("vehicle", "stages", 0, "engine")))
        self.assertEqual("environment", _app.node_of(()))

    def test_formats(self):
        """Values, bounds and new names are formatted."""
        from adonis_gui import _app

        self.assertEqual("99.80766 s", _app._short("99.80765922575678 s"))
        self.assertEqual("ipopt", _app._short("ipopt"))
        self.assertEqual("10 s to 70 s", _app._bounds({"bounds": ["10 s", "70 s"]}))
        self.assertEqual("", _app._bounds({"bounds": None}))
        self.assertEqual("stage_2", _app._unique("stage", ["stage"]))

    def test_main(self):
        """The command line shows its help and refuses a missing file."""
        import adonis_gui as gui

        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            with self.assertRaises(SystemExit):
                gui.main(["--help"])
            with tempfile.TemporaryDirectory() as folder:
                self.assertEqual(1, gui.main([str(Path(folder) / "missing.yml"), "--no-browser"]))
        self.assertIn("adonis-gui", output.getvalue())
        self.assertIn("Cannot open", output.getvalue())


class OptimiserSectionTest(unittest.TestCase):
    """The solver of the optimiser section."""

    def test_with_algorithm(self):
        """LUNOPT gets the Hessians by differences, which another solver drops again."""
        section = {"algorithm": "ipopt", "verbosity": 0}
        lunopt = with_algorithm(section, "lunopt")
        self.assertEqual(
            {
                "algorithm": "lunopt",
                "verbosity": 0,
                "constructor_arguments": {"method": "differences"},
            },
            lunopt,
        )
        self.assertEqual({"algorithm": "ipopt", "verbosity": 0}, section)
        self.assertEqual(section, with_algorithm(lunopt, "ipopt"))

        # Arguments of the user are kept
        own = {"algorithm": "lunopt", "constructor_arguments": {"method": "exact"}}
        self.assertEqual(own, with_algorithm(own, "lunopt"))
        self.assertEqual({**own, "algorithm": "worhp"}, with_algorithm(own, "worhp"))


if __name__ == "__main__":
    unittest.main()
