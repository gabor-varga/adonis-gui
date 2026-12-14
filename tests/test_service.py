# SPDX-License-Identifier: MIT
"""Test module for the service layer of the ADONIS GUI."""

import copy
import ctypes
import importlib.util
import multiprocessing
import tempfile
import time
import unittest

from midas.design.adonis import config

from adonis_gui import service
from adonis_gui.service import FieldKind, JobStatus
from adonis_gui.service._worker import _OutputCapture, readable_path


def example(name: str) -> dict:
    """Returns an example configuration as plain data."""
    return service.load_yaml(service.examples()[name].read_text())


def spec(model, name: str) -> service.FieldSpec:
    """Returns the description of a field of a model."""
    return next(s for s in service.describe(model) if s.name == name)


def _write_holding_the_gil(queue, lines: int):
    """Writes lines to the standard output from C while holding the GIL, as GODOT does."""
    events = []
    capture = _OutputCapture(lambda event, data: events.append(data))
    capture.start()
    libc = ctypes.PyDLL(None)  # a PyDLL keeps the GIL during its calls
    line = b"x" * 99 + b"\n"
    for _ in range(lines):
        libc.write(1, line, len(line))
    capture.stop()
    queue.put(len(events))


class DescribeTest(unittest.TestCase):
    """The descriptions of the configuration models."""

    def test_top_level(self):
        """The top level of the configuration: sections, families, lists and data."""
        specs = {s.name: s for s in service.describe(config.SimulatorConfig)}
        self.assertEqual(
            [
                "environment",
                "vehicle",
                "aerodynamic_models",
                "initial",
                "target",
                "flight_phases",
                "optimiser",
            ],
            list(specs),
        )
        self.assertEqual(FieldKind.MODEL, specs["environment"].kind)
        self.assertEqual(FieldKind.FAMILY, specs["initial"].kind)
        self.assertTrue(specs["initial"].required)
        self.assertFalse(specs["target"].required)
        self.assertEqual(FieldKind.LIST, specs["flight_phases"].kind)
        self.assertEqual(FieldKind.FAMILY, specs["flight_phases"].item.kind)
        self.assertEqual(FieldKind.MAPPING, specs["aerodynamic_models"].kind)
        self.assertEqual(FieldKind.DATA, specs["optimiser"].kind)

    def test_fields(self):
        """Quantities with their dimension, families, references and parameters."""
        stage = spec(config.VehicleConfig, "stages").item.model
        dry_mass = spec(stage, "dry_mass")
        self.assertEqual(FieldKind.QUANTITY, dry_mass.kind)
        self.assertEqual("kg", dry_mass.dimension.unit)
        self.assertEqual("Dry mass", dry_mass.title)
        self.assertIsNone(dry_mass.dimension.check("100 kg"))
        self.assertIsNotNone(dry_mass.dimension.check("100 s"))

        root = spec(config.SimulatorConfig, "flight_phases").item.model
        self.assertEqual(["Coast", "Event", "Powered"], service.family_types(root))
        powered = service.lookup_type(root, "Powered")
        stages = spec(powered, "active_stages")
        self.assertEqual(FieldKind.LIST, stages.kind)
        self.assertEqual(FieldKind.REFERENCE, stages.item.kind)
        self.assertEqual("stage", stages.item.reference)
        aerodynamic_model = spec(powered, "aerodynamic_model")
        self.assertEqual(FieldKind.REFERENCE, aerodynamic_model.kind)
        self.assertEqual("aerodynamic_model", aerodynamic_model.reference)
        self.assertIs(config.AerodynamicModelConfig, aerodynamic_model.model)

        delta_time = service.lookup_type(spec(powered, "stop_condition").model, "DeltaTime")
        self.assertEqual(FieldKind.PARAMETER, spec(delta_time, "dt").kind)
        self.assertFalse(spec(delta_time, "dt").dimension.is_epoch)

        # The epoch of an arrival is a parameter with an epoch for its value
        epoch = spec(config.ArrivalInterfacePointConfig, "epoch")
        self.assertEqual(FieldKind.PARAMETER, epoch.kind)
        self.assertTrue(epoch.dimension.is_epoch)
        self.assertEqual("epoch", epoch.dimension.label)

    def test_help_and_defaults(self):
        """Help on a model and the data of new models and families."""
        root = spec(config.SimulatorConfig, "flight_phases").item.model
        powered = service.lookup_type(root, "Powered")
        info = service.model_help(powered)
        self.assertTrue(info.summary)
        data = service.default_model_data(powered)
        self.assertEqual({"type": "Vertical"}, {"type": data["steering_law"]["type"]})
        self.assertEqual("DeltaTime", data["stop_condition"]["type"])
        new = service.default_data(spec(config.SimulatorConfig, "initial"))
        self.assertEqual("Surface", new["type"])
        self.assertEqual("Earth", new["config"]["body"])


class DocumentTest(unittest.TestCase):
    """Reading, changing and validating documents."""

    def test_yaml(self):
        """YAML text to data and back, with the line of a syntax error."""
        data = example("ascent")
        self.assertEqual(data, service.load_yaml(service.dump_yaml(data)))
        # In the layout midas writes
        simulator_config = config.SimulatorConfig.from_dict(data)
        self.assertEqual(
            simulator_config.to_yaml_string(), service.dump_yaml(simulator_config.to_dict())
        )
        with self.assertRaises(service.YamlError) as context:
            service.load_yaml("a: [\nb: 1")
        self.assertEqual(2, context.exception.line)
        with self.assertRaises(service.YamlError):
            service.load_yaml("- a list")

    def test_paths(self):
        """Values at paths of a document are read, set and removed."""
        data = {}
        service.set_at(data, ("vehicle", "stages"), [{"name": "a"}])
        service.set_at(data, ("vehicle", "stages", 0, "fuel"), "10 kg")
        self.assertEqual("10 kg", service.get_at(data, ("vehicle", "stages", 0, "fuel")))
        self.assertEqual("x", service.get_at(data, ("vehicle", "stages", 3), "x"))
        service.delete_at(data, ("vehicle", "stages", 0, "fuel"))
        self.assertEqual({"vehicle": {"stages": [{"name": "a"}]}}, data)
        self.assertEqual(
            "vehicle.stages[0].name", service.format_path(("vehicle", "stages", 0, "name"))
        )

    def test_examples_are_valid(self):
        """The examples are valid."""
        self.assertLessEqual({"ascent", "mars_entry", "mars_landing"}, set(service.examples()))
        for name in service.examples():
            with self.subTest(name):
                self.assertEqual([], service.validate(example(name)))
                self.assertEqual([], service.validate(service.example_data(name)))

    def test_example_titles(self):
        """The examples have titles, those of a newer midas at the end with their names."""
        names = list(service.examples())
        self.assertLess(names.index("mars_landing"), names.index("ascent"))
        self.assertEqual("Vacuum ascent", service.example_title("ascent"))
        self.assertEqual("new_case", service.example_title("new_case"))

    @unittest.skipUnless(importlib.util.find_spec("lunopt"), "lunopt is not installed")
    def test_example_solver(self):
        """The examples are optimised with LUNOPT, the vacuum ascent with full BFGS updates."""
        self.assertEqual(
            {"algorithm": "lunopt", "verbosity": 0},
            service.example_data("mars_landing")["optimiser"],
        )
        self.assertEqual(
            {"method": "quasi-newton", "quasi_newton_update": "bfgs"},
            service.example_data("ascent")["optimiser"]["constructor_arguments"],
        )
        self.assertNotIn("optimiser", service.example_data("mars_entry"))

    def test_issues(self):
        """The problems of a document are at the paths of their values."""

        def issues(change):
            data = example("ascent")
            change(data)
            return [(issue.path, issue.message) for issue in service.validate(data)]

        found = issues(lambda d: d["vehicle"]["stages"][0].update(dry_mass="100 kgg"))
        self.assertEqual([("vehicle", "stages", 0, "dry_mass")], [path for path, _ in found])

        found = issues(lambda d: d["initial"]["config"].pop("lon"))
        self.assertEqual([(("initial", "config", "lon"), "Field required")], found)

        found = issues(lambda d: d["flight_phases"][0].update(type="Foo"))
        self.assertEqual([("flight_phases", 0)], [path for path, _ in found])
        self.assertIn("Available types: Coast, Event, Powered", found[0][1])

        found = issues(lambda d: d["flight_phases"][0]["config"].update(active_stages=["nope"]))
        self.assertEqual([("flight_phases", 0)], [path for path, _ in found])
        self.assertIn("Unknown stage 'nope'", found[0][1])

        dt = "100 s @ [10 m, 100 s] | 100 s"
        found = issues(
            lambda d: d["flight_phases"][2]["config"]["stop_condition"]["config"].update(dt=dt)
        )
        self.assertEqual(
            [("flight_phases", 2, "config", "stop_condition", "config", "dt")],
            [p for p, _ in found],
        )

    def test_start_outside_bounds(self):
        """A free parameter whose value is outside its bounds is a problem, a fixed one is not."""
        law = ("flight_phases", 2, "config", "steering_law", "config")
        data = example("ascent")
        service.set_at(data, law + ("initial_angle", "value"), "10 deg")
        rate = "0.7 deg/s @ [-0.5 deg/s, 0.5 deg/s] | 0.1 deg/s"
        service.set_at(data, law + ("turn_rate",), rate)
        found = [(issue.path, issue.message) for issue in service.validate(data)]
        self.assertEqual([law + ("initial_angle",), law + ("turn_rate",)], [p for p, _ in found])
        self.assertEqual(
            "The value 10 deg is outside the bounds [45 deg, 100 deg]: an optimisation cannot "
            "start from it",
            found[0][1],
        )

        service.set_at(data, law + ("initial_angle", "free"), False)
        service.set_at(data, law + ("turn_rate",), "0.7 deg/s")
        self.assertEqual([], service.validate(data))

        # The bounds of an epoch are times from it: they have to contain zero
        data = example("mars_landing")
        path = ("initial", "config", "epoch")
        service.set_at(data, path, "2030-01-01T00:00:00 TDB @ [1 hour, 6 hour] | 600 s")
        found = [(issue.path, issue.message) for issue in service.validate(data)]
        self.assertEqual(
            [
                (
                    path,
                    "The bounds [1 hour, 6 hour] of the epoch do not contain it, the times from "
                    "it: an optimisation cannot start from it",
                )
            ],
            found,
        )
        service.set_at(data, path, "2030-01-01T00:00:00 TDB @ [-1 hour, 6 hour] | 600 s")
        self.assertEqual([], service.validate(data))

    def test_names(self):
        """The names a document defines, which references name."""
        names = service.defined_names(example("mars_landing"))
        self.assertEqual(["shell"], names["stage"])
        self.assertEqual(["capsule", "parachute"], names["aerodynamic_model"])
        self.assertEqual(["entry", "descent"], names["flight_phase"])

    def test_readable_path(self):
        """Paths with the names of phases and stages."""
        data = example("ascent")
        path = ("flight_phases", 2, "config", "steering_law", "config", "turn_rate")
        self.assertEqual("turn1 › steering law › turn rate", readable_path(data, path))
        self.assertEqual(
            "vehicle › main › fuel", readable_path(data, ("vehicle", "stages", 0, "fuel"))
        )
        self.assertEqual("target › sma", readable_path(data, ("target", "config", "sma")))


class ParameterTest(unittest.TestCase):
    """The parts of parameters and their YAML forms."""

    def test_forms(self):
        """Parameters as scalars, shorthands and mappings, and back."""
        parts = service.parameter_parts("70 s @ [10 s, 70 s] | 100 s")
        self.assertEqual(
            service.ParameterParts("70 s", True, "10 s", "70 s", "100 s", "shorthand"),
            parts,
        )
        self.assertEqual("70 s @ [10 s, 70 s] | 100 s", service.parameter_data(parts))

        parts = service.parameter_parts("20 s")
        self.assertFalse(parts.free)
        self.assertEqual("20 s", service.parameter_data(parts))
        # Freed without bounds: a mapping, which the validation asks to complete
        self.assertEqual({"value": "20 s"}, service.parameter_data(parts.with_(free=True)))
        self.assertEqual(
            "20 s @ [0 s, 30 s]",
            service.parameter_data(parts.with_(free=True, upper="30 s", lower="0 s")),
        )

        mapping = {"value": "100 s", "bounds": ["0 s", "200 s"], "scale": "100 s"}
        parts = service.parameter_parts(mapping)
        self.assertEqual("mapping", parts.form)
        self.assertEqual(mapping, service.parameter_data(parts))
        # A fixed mapping keeps its bounds, for when it is freed again
        fixed = service.parameter_data(parts.with_(free=False, value="50 s"))
        self.assertEqual(dict(mapping, value="50 s", free=False), fixed)
        document = example("ascent")
        document["flight_phases"][3]["config"]["stop_condition"]["config"]["dt"] = fixed
        self.assertEqual([], service.validate(document))

        self.assertEqual("", service.parameter_parts(None).value)


class OutputCaptureTest(unittest.TestCase):
    """The output of the jobs."""

    def test_large_output_holding_the_gil(self):
        """Much output written while the GIL is held does not block the writer."""
        context = multiprocessing.get_context("spawn")
        queue = context.Queue()
        process = context.Process(target=_write_holding_the_gil, args=(queue, 10000))
        process.start()
        try:
            self.assertEqual(10000, queue.get(timeout=60.0))
        finally:
            process.join(timeout=5.0)
            if process.is_alive():
                process.kill()


class JobsTest(unittest.TestCase):
    """Jobs in worker processes."""

    def setUp(self):
        """Creates a job manager."""
        self.jobs = service.JobManager()

    def tearDown(self):
        """Stops the jobs still running."""
        self.jobs.shutdown()

    def wait(self, job, timeout=300.0, until=None):
        """Collects the events of a job until it ends, or until a condition holds."""
        start = time.time()
        while job.running and time.time() - start < timeout:
            self.jobs.poll()
            if until is not None and until(job):
                return
            time.sleep(0.05)

    def test_evaluate(self):
        """A propagation gives the sampled trajectory and the free parameters."""
        job = self.jobs.submit("evaluate", example("ascent"), service.RunSettings(steps=50))
        self.assertIn(job, self.jobs.running)
        self.wait(job)
        self.assertEqual(JobStatus.DONE, job.status, job.error)
        trajectory = job.result["trajectory"]
        self.assertEqual(51, len(trajectory["time"]))
        self.assertEqual("ascent", trajectory["kind"])
        self.assertEqual(
            ["vertical", "pitchover", "turn1", "coast1", "turn2", "coast2"],
            [p["name"] for p in trajectory["phases"]],
        )
        self.assertEqual(51, len(trajectory["quantities"]["altitude"]["values"]))
        self.assertEqual(3, len(trajectory["position"]["inertial"]))
        self.assertTrue(job.result["has_target"])
        self.assertEqual(8, len(job.result["parameters"]))
        self.assertTrue(any("Propagated" in line for line in job.log))

    def test_universe_file(self):
        """A run reads its universe from a file when the settings name one."""
        from pathlib import Path

        from midas.design.adonis.cli import default_universe_config

        with tempfile.TemporaryDirectory() as folder:
            universe = Path(folder) / "universe.yml"
            universe.write_text(service.dump_yaml(default_universe_config("Mars")))
            job = self.jobs.submit(
                "evaluate", example("mars_entry"), service.RunSettings(universe=str(universe))
            )
            self.wait(job)
        self.assertEqual(JobStatus.DONE, job.status, job.error)
        self.assertIn(f"Read universe {universe}", job.log)
        self.assertEqual("MarsIAU2015", job.result["trajectory"]["body"]["axes"])

        job = self.jobs.submit(
            "evaluate", example("mars_entry"), service.RunSettings(universe="/no/such/file.yml")
        )
        self.wait(job)
        self.assertEqual(JobStatus.FAILED, job.status)

    def test_optimise(self):
        """An optimisation reports its progress and gives the optimised document."""
        document = example("mars_landing")
        job = self.jobs.submit("optimise", document, service.RunSettings(steps=50))
        self.wait(job)
        self.assertEqual(JobStatus.DONE, job.status, job.error)
        result = job.result
        self.assertTrue(result["summary"]["feasible"])
        self.assertIsNone(result["summary"]["error"])
        self.assertTrue(job.progress)
        self.assertEqual(
            {"evaluation", "time", "objective", "constraints", "parameters", "refused"},
            set(job.progress[0]),
        )
        self.assertEqual({"initial", "final", "summary", "parameters", "document"}, set(result))
        self.assertEqual([], service.validate(result["document"]))
        self.assertNotEqual(
            document["initial"]["config"]["b_angle"],
            result["document"]["initial"]["config"]["b_angle"],
        )

        # The epoch of the arrival is free: its progress is an epoch, and it moves with its bounds
        epoch = next(p for p in result["parameters"] if p["name"] == "arrival_epoch")
        self.assertEqual(["initial", "config", "epoch"], epoch["path"])
        self.assertEqual("2030-01-01T00:00:00 TDB", epoch["initial"])
        self.assertTrue(epoch["value"].startswith("2029-12-31T23:46:"))
        self.assertEqual(2, len(epoch["bounds"]))
        self.assertNotEqual("-6 hour", epoch["bounds"][0])
        self.assertTrue(epoch["bounds"][0].endswith(" hour"))
        progress = job.progress[0]["parameters"]["arrival_epoch"]
        self.assertEqual("2030-01-01T00:00:00.000 TDB", progress)
        self.assertTrue(job.progress[-1]["parameters"]["arrival_epoch"].startswith("2029-12-31"))
        # Without a target there is nothing to optimise
        job = self.jobs.submit("optimise", example("mars_entry"), service.RunSettings(steps=50))
        self.wait(job)
        self.assertEqual(JobStatus.FAILED, job.status)
        self.assertIn("no target", job.error["message"])

    @unittest.skipUnless(importlib.util.find_spec("lunopt"), "lunopt is not installed")
    def test_optimise_lunopt(self):
        """LUNOPT optimises the landing with its default method."""
        document = service.example_data("mars_landing")
        job = self.jobs.submit("optimise", document, service.RunSettings(steps=10))
        self.wait(job)
        self.assertEqual(JobStatus.DONE, job.status, job.error)
        summary = job.result["summary"]
        self.assertEqual("lunopt", summary["algorithm"])
        self.assertTrue(summary["feasible"])
        self.assertIsNone(summary["error"])
        self.assertAlmostEqual(600.0, summary["objective"], places=6)
        self.assertTrue(job.progress)

    def test_optimiser_error(self):
        """The error that stops the solver is in the summary, with the parameter it names."""
        document = example("ascent")
        law = ("flight_phases", 2, "config", "steering_law", "config")
        service.set_at(document, law + ("initial_angle", "value"), "10 deg")
        job = self.jobs.submit("optimise", document, service.RunSettings(steps=10))
        self.wait(job)
        self.assertEqual(JobStatus.DONE, job.status, job.error)
        summary = job.result["summary"]
        self.assertFalse(summary["feasible"])
        self.assertEqual(
            "the value of the initial guess at index 2 (turn1 › steering law › initial angle) "
            "is outside the problem's bounds",
            summary["error"],
        )

    def test_failure_and_cancel(self):
        """A failed job reports its error, a cancelled one stops."""
        document = copy.deepcopy(example("ascent"))
        document["flight_phases"][0]["config"]["active_stages"] = ["nope"]
        job = self.jobs.submit("evaluate", document, service.RunSettings())
        self.wait(job)
        self.assertEqual(JobStatus.FAILED, job.status)
        self.assertEqual("ValidationError", job.error["type"])
        self.assertIn("Unknown stage 'nope'", job.error["details"])

        job = self.jobs.submit("optimise", example("ascent"), service.RunSettings())
        self.wait(job, until=lambda j: bool(j.progress))
        self.assertTrue(job.running)
        self.jobs.cancel(job)
        self.assertEqual(JobStatus.CANCELLED, job.status)
        self.assertFalse(self.jobs.running)

    def test_export(self):
        """An export writes the GODOT files and the plots to the output directory."""
        job = self.jobs.submit("export", example("mars_entry"), service.RunSettings())
        self.wait(job)
        self.assertEqual(JobStatus.FAILED, job.status)
        self.assertIn("output directory", job.error["message"])
        with tempfile.TemporaryDirectory() as folder:
            job = self.jobs.submit(
                "export", example("mars_entry"), service.RunSettings(output_dir=folder)
            )
            self.wait(job)
            self.assertEqual(JobStatus.DONE, job.status, job.error)
            files = job.result["files"]
            self.assertTrue(any(f.endswith("altitude.png") for f in files))
            self.assertTrue(any(f.endswith("tra.yml") for f in files))


if __name__ == "__main__":
    unittest.main()
