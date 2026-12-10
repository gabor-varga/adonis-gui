# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""The web GUI of ADONIS (:mod:`adonis_gui`).

A local web application to edit the configurations of ADONIS, the launch and entry trajectory
simulator of `midas <https://pypi.org/project/esa-midas/>`_ (:mod:`midas.design.adonis`),
propagate and optimise their trajectories, and look at the results. It runs on
`NiceGUI <https://nicegui.io>`_.

.. code-block:: bash

    adonis-gui ascent.yml          # opens the configuration in the browser
    adonis-gui --port 8090 --no-browser

The editor has forms built from the configuration models, with the problems of the
configuration shown at their fields, and a YAML view of the whole configuration. The runs work
in worker processes (:class:`~adonis_gui.service.JobManager`), so the editor stays
responsive and a run can be stopped. Their results are plotted with Plotly, and an export writes
the GODOT files and the plots of :meth:`~midas.design.adonis.PostProcessor.save`.

.. autosummary::
    :toctree: generated/

    main
"""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

__all__ = [
    "main",
]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="adonis-gui",
        description="Edit, propagate and optimise ADONIS configurations in the browser.",
    )
    parser.add_argument(
        "config", nargs="?", help="configuration to open, by default the ascent example"
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="address to listen on (default: %(default)s)"
    )
    parser.add_argument(
        "--port", type=int, default=8080, help="port to listen on (default: %(default)s)"
    )
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    parser.add_argument("--universe", help="GODOT universe file of the runs")
    parser.add_argument(
        "--output-dir", help="directory of the GODOT files and the plots of the runs"
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    """Runs the GUI until it is stopped (Ctrl+C).

    Parameters
    ----------
    argv : List[str], optional
        The arguments, by default those of the command line.

    Returns
    -------
    int
        The exit status.
    """
    args = _parser().parse_args(argv)
    from nicegui import app, ui

    from ._app import Page
    from ._session import Session
    from .service import RunSettings, examples

    session = Session()
    session.set_settings(RunSettings(universe=args.universe, output_dir=args.output_dir))
    try:
        if args.config:
            session.open(args.config)
        else:
            session.new("ascent" if "ascent" in examples() else None)
    except (OSError, ValueError) as error:
        print(f"Cannot open {args.config}: {error}", file=sys.stderr)
        return 1

    # One timer collects the events of the runs, also when no page is open
    app.timer(0.2, session.poll)
    app.on_shutdown(session.shutdown)
    ui.run(
        lambda: Page(session).build(),
        host=args.host,
        port=args.port,
        title="ADONIS",
        reload=False,
        show=not args.no_browser,
        show_welcome_message=False,
    )
    return 0
