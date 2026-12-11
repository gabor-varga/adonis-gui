# adonis-gui

A web GUI for ADONIS, the launch and entry trajectory simulator of
[midas](https://pypi.org/project/esa-midas/) (`midas.design.adonis`). Edit a configuration,
propagate and optimise its trajectory, and compare the results, all in the browser.

## What it does

- **Editor**: forms built from the ADONIS configuration models (vehicle, aerodynamic models,
  initial interface point, target, flight phases, optimiser). Problems are shown at their fields
  and listed in an outline. A YAML view shows the whole configuration, with undo and redo, the
  examples of midas, and open, save and download.
- **Runs**: propagate, optimise (with the convergence drawn live, and a stop button) and export
  (the GODOT files and the plots of `PostProcessor.save`). Runs work in worker processes, so the
  editor stays responsive.
- **Results**: a summary of the final state and of the optimisation, plots over time, profiles,
  the ground track over the surface of the body, a 3D view, and the log. Several runs can be
  overlaid, and an optimised run can be applied back to the configuration.

## Install

```bash
pip install adonis-gui
```

It needs Python 3.11 or later and `esa_midas` 1.9 or later (ADONIS with
`PostProcessor.sample`, `Simulator.problem_parameters` and the progress of `Simulator.optimise`).
midas brings GODOT and the solvers. LUNOPT is an optional one of midas (Python 3.12 or later):
`pip install esa_midas[with_optional]`. Chosen in the optimiser section, it takes the Hessians
by differences of the gradient (`constructor_arguments: {method: differences}`), with which
it converges on ADONIS problems.

## Use

```bash
adonis-gui ascent.yml                  # opens a configuration in the browser
adonis-gui                             # starts from the ascent example of midas
adonis-gui --port 8090 --no-browser    # serve on another port
adonis-gui --universe universe.yml --output-dir run/
```

The GUI listens on 127.0.0.1 by default. Stop it with Ctrl+C.

## Develop

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e . pytest ruff
pytest                       # the tests propagate and optimise with midas: a few minutes
ruff check . && ruff format --check .
```

The package has two layers:

- `adonis_gui.service`: the editor's view of midas, without a GUI framework. It covers the
  description of the configuration models, the document with its validation, and the jobs in
  worker processes.
- `adonis_gui`: the NiceGUI page, the session (document, undo, runs) and the Plotly figures.

The package uses midas through its public API only, and GODOT directly where midas has no
wrapper (the universe of a run).

## Licence

[Mozilla Public License 2.0](LICENSE).
