# adonis-gui

A web GUI for ADONIS, the launch and entry trajectory simulator of
[midas](https://midas.io.esa.int/midas/) (`midas.design.adonis`). Edit a configuration,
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

midas and GODOT are not on PyPI but in the package registry of midas, which needs a GitLab token
with the scope `read_api`.

```bash
export midas_registry=https://__token__:$GITLAB_TOKEN@gitlab.esa.int/api/v4/projects/4709/packages/pypi/simple
```

With uv, as a command in an environment of its own:

```bash
uv tool install --index $midas_registry "adonis-gui @ git+https://github.com/gabor-varga/adonis-gui@v0.1.0"
```

With pip, into the active environment:

```bash
pip install --extra-index-url $midas_registry "adonis-gui @ git+https://github.com/gabor-varga/adonis-gui@v0.1.0"
```

`@v0.1.0` is the release to install, see the
[releases](https://github.com/gabor-varga/adonis-gui/releases). They also have the wheel, for an
installation without git.

It needs Python 3.11 or later and `esa_midas` 1.9 or later (ADONIS with
`PostProcessor.sample`, `Simulator.problem_parameters` and the progress of `Simulator.optimise`).
midas brings GODOT.

The optimiser section offers two solvers, and takes the name of any other solver of midas:

- **LUNOPT**, the default, is installed with the GUI on Python 3.12 or later. Its default method
  takes limited-memory BFGS updates for ADONIS problems, which have no Hessians. Where it does not
  converge from an initial guess far from meeting the constraints (the vacuum ascent among the
  examples is such a case), the Hessians by differences of the gradient may, in more time:
  `constructor_arguments: {method: differences}` in the solver options.
- **WORHP**, as a backup or to cross-check a solution, needs its library and licence, and
  `pip install esa_midas[with_nonfree]`.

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

## Release

1. Run `pytest` with the midas release that the package requires. GitHub only lints and builds,
   since it cannot install midas.
2. Set the version, commit and tag it:

   ```bash
   uv version --frozen 0.1.0
   git commit -am "Release 0.1.0"
   git tag v0.1.0
   git push origin main v0.1.0
   ```

The tag starts the [release workflow](.github/workflows/release.yml): it checks that the tag is
the version of `pyproject.toml`, builds the package and publishes the wheel and the source
archive as a GitHub release. A version such as `0.1.0a1` or `0.1.0rc1` becomes a pre-release.

## Licence

[MIT License](LICENSE).
