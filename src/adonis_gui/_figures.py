# SPDX-License-Identifier: MPL-2.0
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a
# copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.
"""Plotly figures of sampled trajectories and of the progress of an optimisation.

The functions take the plain data of :meth:`~midas.design.adonis.PostProcessor.sample` and
of the optimisation jobs, so they need no GODOT and no GUI framework.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

__all__ = [
    "SERIES_COLORS",
    "Series",
    "convergence_figure",
    "ground_track_figure",
    "profile_figure",
    "time_figure",
    "trajectory_figure",
]

# Categorical colours in a fixed order that keeps adjacent series apart for colour-blind readers.
# A colour follows a run (its number), never its rank among the runs shown.
SERIES_COLORS = (
    "#257de0",  # blue
    "#f47230",  # orange
    "#00b894",  # aqua
    "#f2a600",  # yellow
    "#ee7fac",  # magenta
    "#008a17",  # green
    "#6a4ce2",  # violet
    "#ec4647",  # red
)

_TEXT = "#191919"
_TEXT_SECONDARY = "#666666"
_GRID = "#e6e6e6"
_PHASE_MARK = "#9c9c9c"
_FONT = dict(family="Inter, Roboto, Helvetica, Arial, sans-serif", size=12, color=_TEXT)


@dataclass(frozen=True)
class Series:
    """A sampled trajectory with how to draw it.

    Attributes
    ----------
    trajectory : Dict[str, Any]
        The data of :meth:`~midas.design.adonis.PostProcessor.sample`.
    name : str
        Name in the legend, e.g. ``"Run 3 optimised"``.
    color : str
        Colour of the lines.
    dash : str
        Plotly dash style, ``"solid"`` or ``"dash"`` (e.g. for the initial guess).
    """

    trajectory: Dict[str, Any]
    name: str
    color: str = SERIES_COLORS[0]
    dash: str = "solid"


def series_color(number: int) -> str:
    """Returns the colour of a run by its number, from 1."""
    return SERIES_COLORS[(number - 1) % len(SERIES_COLORS)]


def _layout(fig: go.Figure, legend: bool, height: Optional[int] = None) -> go.Figure:
    fig.update_layout(
        template="plotly_white",
        font=_FONT,
        margin=dict(l=60, r=20, t=40, b=45),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(color=_TEXT)),
        hoverlabel=dict(font=dict(family=_FONT["family"])),
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
    )
    if height:
        fig.update_layout(height=height)
    fig.update_xaxes(gridcolor=_GRID, zerolinecolor=_GRID, linecolor=_GRID, title_font_size=12)
    fig.update_yaxes(gridcolor=_GRID, zerolinecolor=_GRID, linecolor=_GRID, title_font_size=12)
    return fig


def _values(trajectory: Dict[str, Any], name: str) -> List[Optional[float]]:
    """Returns the values of a quantity, None where they are NaN (a gap in the line)."""
    values = trajectory["quantities"].get(name, {}).get("values", [])
    return [None if v is None or (isinstance(v, float) and math.isnan(v)) else v for v in values]


def _label(series: Sequence[Series], name: str) -> str:
    for s in series:
        quantity = s.trajectory["quantities"].get(name)
        if quantity:
            return quantity["label"]
    return name


def _mark_phases(fig: go.Figure, trajectory: Dict[str, Any], rows: int):
    """Marks the ends of the flight phases with dotted lines and names them on top."""
    duration = trajectory["time"][-1] if trajectory["time"] else 0.0
    close = 0.025 * duration
    last = -math.inf
    labels: Dict[float, List[str]] = {}
    for phase in trajectory["phases"]:
        end = phase["end"]
        if not 0.0 < end < duration:
            continue
        for row in range(1, rows + 1):
            fig.add_vline(x=end, line=dict(color=_PHASE_MARK, width=1, dash="dot"), row=row, col=1)
        if end - last > close:
            last = end
        labels.setdefault(last, []).append(phase["name"])
    for x, names in labels.items():
        fig.add_annotation(
            x=x,
            y=1.0,
            xref="x",
            yref="paper",
            text=", ".join(names),
            showarrow=False,
            textangle=-30,
            xanchor="left",
            yanchor="bottom",
            yshift=20,
            font=dict(size=10, color=_TEXT_SECONDARY),
        )


def time_figure(series: Sequence[Series], names: Sequence[str]) -> go.Figure:
    """Returns quantities over time, one panel per quantity with a common time axis.

    Parameters
    ----------
    series : Sequence[:class:`Series`]
        The trajectories, the first one gives the phase marks and the time label.
    names : Sequence[str]
        Names of the quantities.

    Returns
    -------
    plotly.graph_objects.Figure
        The figure.
    """
    names = list(names) or ["altitude"]
    # Each panel is titled above it: long labels do not fit along a short vertical axis
    fig = make_subplots(
        rows=len(names),
        cols=1,
        shared_xaxes=True,
        vertical_spacing=min(0.08, 0.3 / len(names)),
        subplot_titles=[_label(series, name) for name in names],
    )
    for annotation in fig.layout.annotations:
        annotation.update(x=0.0, xanchor="left", font=dict(size=12, color=_TEXT))
    for row, name in enumerate(names, start=1):
        for s in series:
            fig.add_trace(
                go.Scatter(
                    x=s.trajectory["time"],
                    y=_values(s.trajectory, name),
                    name=s.name,
                    legendgroup=s.name,
                    showlegend=row == 1 and len(series) > 1,
                    mode="lines",
                    line=dict(color=s.color, width=2, dash=s.dash),
                    hovertemplate=f"{s.name}<br>%{{x:.4g}} s: %{{y:.6g}}<extra></extra>",
                ),
                row=row,
                col=1,
            )
    if series:
        fig.update_xaxes(title_text=series[0].trajectory["time_label"], row=len(names), col=1)
        _mark_phases(fig, series[0].trajectory, len(names))
    fig.update_layout(hovermode="x")
    _layout(fig, legend=len(series) > 1, height=max(340, 230 * len(names)))
    fig.update_layout(margin=dict(t=95), legend=dict(y=1.0, yanchor="top", yref="container"))
    return fig


def profile_figure(series: Sequence[Series], x: str, y: str) -> go.Figure:
    """Returns one quantity over another, e.g. the altitude over the downrange.

    Parameters
    ----------
    series : Sequence[:class:`Series`]
        The trajectories.
    x : str
        Name of the quantity of the horizontal axis.
    y : str
        Name of the quantity of the vertical axis.

    Returns
    -------
    plotly.graph_objects.Figure
        The figure.
    """
    fig = go.Figure()
    for s in series:
        fig.add_trace(
            go.Scatter(
                x=_values(s.trajectory, x),
                y=_values(s.trajectory, y),
                name=s.name,
                mode="lines",
                line=dict(color=s.color, width=2, dash=s.dash),
                customdata=s.trajectory["time"],
                hovertemplate=f"{s.name}<br>%{{x:.6g}}, %{{y:.6g}}<br>t = %{{customdata:.4g}} s"
                "<extra></extra>",
            )
        )
    fig.update_xaxes(title_text=_label(series, x))
    fig.update_yaxes(title_text=_label(series, y))
    return _layout(fig, legend=len(series) > 1, height=480)


def _wrapped(longitudes: List[Optional[float]], latitudes: List[Optional[float]]):
    """Breaks a ground track where it crosses the date line, so no line runs across the map."""
    lon, lat = [], []
    previous = None
    for lo, la in zip(longitudes, latitudes, strict=True):
        if lo is not None and previous is not None and abs(lo - previous) > 180.0:
            lon.append(None)
            lat.append(None)
        lon.append(lo)
        lat.append(la)
        previous = lo if lo is not None else previous
    return lon, lat


def ground_track_figure(series: Sequence[Series], image_url: Optional[str] = None) -> go.Figure:
    """Returns the ground tracks on the surface image of the body.

    The view is zoomed on the tracks, at least 10 deg wide. The start of each track is a circle,
    the ends of the phases are small diamonds.

    Parameters
    ----------
    series : Sequence[:class:`Series`]
        The trajectories, around the same body.
    image_url : str, optional
        URL of the image of the surface, covering longitudes from -180 to 180 deg and latitudes
        from 90 to -90 deg.

    Returns
    -------
    plotly.graph_objects.Figure
        The figure.
    """
    fig = go.Figure()
    all_lon: List[float] = []
    all_lat: List[float] = []
    for s in series:
        trajectory = s.trajectory
        lon_values, lat_values = _values(trajectory, "longitude"), _values(trajectory, "latitude")
        lon, lat = _wrapped(lon_values, lat_values)
        # A light halo keeps the track visible over the surface image
        fig.add_trace(
            go.Scatter(
                x=lon,
                y=lat,
                mode="lines",
                line=dict(color="rgba(255,255,255,0.85)", width=6),
                showlegend=False,
                hoverinfo="skip",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=lon,
                y=lat,
                name=s.name,
                mode="lines",
                line=dict(color=s.color, width=2, dash=s.dash),
                hovertemplate=f"{s.name}<br>lon %{{x:.3f}} deg, lat %{{y:.3f}} deg<extra></extra>",
            )
        )
        valid = [
            (lo, la)
            for lo, la in zip(lon_values, lat_values, strict=True)
            if lo is not None and la is not None
        ]
        if valid:
            all_lon += [v[0] for v in valid]
            all_lat += [v[1] for v in valid]
            fig.add_trace(
                go.Scatter(
                    x=[valid[0][0]],
                    y=[valid[0][1]],
                    mode="markers",
                    marker=dict(size=9, color=s.color, line=dict(color="#ffffff", width=2)),
                    showlegend=False,
                    hovertemplate=f"{s.name} start<br>lon %{{x:.3f}} deg, lat %{{y:.3f}} deg"
                    "<extra></extra>",
                )
            )
        ends = _phase_end_points(trajectory, lon_values, lat_values)
        if ends:
            fig.add_trace(
                go.Scatter(
                    x=[e[1] for e in ends],
                    y=[e[2] for e in ends],
                    text=[e[0] for e in ends],
                    mode="markers",
                    marker=dict(
                        size=8, symbol="diamond", color=s.color, line=dict(color="#ffffff", width=1)
                    ),
                    showlegend=False,
                    hovertemplate="end of %{text}<br>lon %{x:.3f} deg, lat %{y:.3f} deg"
                    "<extra></extra>",
                )
            )
    if image_url:
        fig.add_layout_image(
            source=image_url,
            xref="x",
            yref="y",
            x=-180,
            y=90,
            sizex=360,
            sizey=180,
            sizing="stretch",
            layer="below",
            opacity=0.75,
        )
    x_range, y_range = _zoom(all_lon, all_lat)
    fig.update_xaxes(title_text="Longitude [deg]", range=x_range, showgrid=False, zeroline=False)
    fig.update_yaxes(
        title_text="Latitude [deg]", range=y_range, showgrid=False, zeroline=False, scaleanchor="x"
    )
    return _layout(fig, legend=len(series) > 1, height=520)


def _phase_end_points(trajectory, longitudes, latitudes):
    """Returns (phase, longitude, latitude) at the samples closest to the ends of the phases."""
    times = np.asarray(trajectory["time"])
    out = []
    for phase in trajectory["phases"][:-1]:
        if not times.size or not 0.0 <= phase["end"] <= times[-1]:
            continue
        index = int(np.argmin(np.abs(times - phase["end"])))
        if longitudes[index] is not None and latitudes[index] is not None:
            out.append((phase["name"], longitudes[index], latitudes[index]))
    return out


def _zoom(longitudes: List[float], latitudes: List[float]):
    """Returns the ranges of a view of the tracks, at least 10 deg wide, within the map."""
    if not longitudes:
        return [-180, 180], [-90, 90]
    lon0, lon1 = min(longitudes), max(longitudes)
    lat0, lat1 = min(latitudes), max(latitudes)
    width = max(10.0, 1.3 * (lon1 - lon0), 2.6 * (lat1 - lat0))
    if width >= 360.0:
        return [-180, 180], [-90, 90]
    centre_lon, centre_lat = 0.5 * (lon0 + lon1), 0.5 * (lat0 + lat1)
    half_lon, half_lat = 0.5 * width, 0.25 * width
    x = [max(-180.0, centre_lon - half_lon), min(180.0, centre_lon + half_lon)]
    y = [max(-90.0, centre_lat - half_lat), min(90.0, centre_lat + half_lat)]
    return x, y


def trajectory_figure(series: Sequence[Series], frame: str = "inertial") -> go.Figure:
    """Returns the trajectories in 3D around the body.

    Parameters
    ----------
    series : Sequence[:class:`Series`]
        The trajectories, around the same body.
    frame : str, optional
        ``"inertial"`` (ICRF) or ``"fixed"`` (the body-fixed axes).

    Returns
    -------
    plotly.graph_objects.Figure
        The figure.
    """
    fig = go.Figure()
    points = (
        np.concatenate(
            [np.asarray(s.trajectory["position"][frame], dtype=float) for s in series], axis=1
        )
        if series
        else np.zeros((3, 0))
    )
    points = points[:, np.all(np.isfinite(points), axis=0)]
    ranges = None
    if series:
        body = series[0].trajectory["body"]
        radius, flattening = body["radius"], body["flattening"]
        ranges = _scene_ranges(points, radius)
        u, v = _surface_grid(points, radius, ranges)
        polar = radius * (1.0 - flattening)
        colour = "#a9cdf5" if body["name"] == "Earth" else "#ecc4a4"
        fig.add_trace(
            go.Surface(
                x=radius * np.cos(v) * np.cos(u),
                y=radius * np.cos(v) * np.sin(u),
                z=polar * np.sin(v),
                surfacecolor=np.zeros_like(u),
                colorscale=[[0, colour], [1, colour]],
                showscale=False,
                opacity=0.85,
                hoverinfo="skip",
                name=body["name"],
                lighting=dict(ambient=0.7, diffuse=0.5, specular=0.05),
            )
        )
    for s in series:
        xyz = s.trajectory["position"][frame]
        fig.add_trace(
            go.Scatter3d(
                x=xyz[0],
                y=xyz[1],
                z=xyz[2],
                name=s.name,
                mode="lines",
                line=dict(color=s.color, width=5, dash=s.dash),
                customdata=s.trajectory["time"],
                hovertemplate=f"{s.name}<br>t = %{{customdata:.4g}} s<extra></extra>",
            )
        )
    axis = dict(
        title="", showbackground=False, gridcolor=_GRID, zerolinecolor=_GRID, showspikes=False
    )
    scene = dict(
        xaxis=dict(axis, title="x [km]"),
        yaxis=dict(axis, title="y [km]"),
        zaxis=dict(axis, title="z [km]"),
        aspectmode="data",
    )
    if ranges is not None:
        for name, (low, high) in zip(("xaxis", "yaxis", "zaxis"), ranges, strict=True):
            scene[name]["range"] = [low, high]
        scene["aspectmode"] = "cube"
        scene["camera"] = _local_camera(points)
    fig.update_layout(scene=scene)
    return _layout(fig, legend=len(series) > 1, height=560)


def _surface_grid(points: np.ndarray, radius: float, ranges):
    """Returns the longitudes and latitudes of the mesh of the body.

    The mesh covers all of the body, or for a zoomed view a fine patch under the trajectory.
    """
    if ranges is None:
        return np.meshgrid(np.linspace(0, 2 * np.pi, 145), np.linspace(-np.pi / 2, np.pi / 2, 73))
    lon = np.arctan2(points[1], points[0])
    lat = np.arctan2(points[2], np.hypot(points[0], points[1]))
    centre = math.atan2(np.mean(np.sin(lon)), np.mean(np.cos(lon)))
    lon = centre + np.angle(np.exp(1j * (lon - centre)))  # continuous across the date line
    margin = (ranges[0][1] - ranges[0][0]) / radius
    lon0, lon1 = lon.min() - margin, lon.max() + margin
    lat0, lat1 = max(lat.min() - margin, -np.pi / 2), min(lat.max() + margin, np.pi / 2)
    return np.meshgrid(np.linspace(lon0, lon1, 90), np.linspace(lat0, lat1, 90))


def _local_camera(points: np.ndarray) -> Dict[str, Any]:
    """Returns a camera that looks obliquely down on the trajectory, the body below it."""
    up = points.mean(axis=1)
    up = up / np.linalg.norm(up)
    side = np.cross(up, [0.0, 0.0, 1.0])
    if np.linalg.norm(side) < 1e-6:
        side = np.cross(up, [1.0, 0.0, 0.0])
    side = side / np.linalg.norm(side)
    eye = 1.9 * (0.6 * up + 0.8 * side)
    return dict(
        up=dict(x=float(up[0]), y=float(up[1]), z=float(up[2])),
        eye=dict(x=float(eye[0]), y=float(eye[1]), z=float(eye[2])),
    )


def _scene_ranges(points: np.ndarray, radius: float):
    """Returns the ranges of a cubic view around the points, or None to show the whole body.

    The view of a short trajectory, e.g. an ascent, is zoomed on it, a long one shows the body.
    """
    if points.shape[1] == 0:
        return None
    low, high = points.min(axis=1), points.max(axis=1)
    size = float(np.max(high - low))
    if size > 0.8 * radius:
        return None
    half = 0.5 * max(1.4 * size, 400.0)
    centre = 0.5 * (low + high)
    return [(float(c - half), float(c + half)) for c in centre]


def convergence_figure(progress: Sequence[Dict[str, Any]]) -> go.Figure:
    """Returns the objective and the constraint residuals over the evaluations of an optimisation.

    Parameters
    ----------
    progress : Sequence[Dict[str, Any]]
        The ``"progress"`` events of an optimisation job.

    Returns
    -------
    plotly.graph_objects.Figure
        Two panels: the objective, and the absolute residual of each constraint on a log scale.
        Points where the propagation failed are marked on the evaluation axis.
    """
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08)
    evaluations = [p["evaluation"] for p in progress]
    objective = [None if p["refused"] else p["objective"] for p in progress]
    fig.add_trace(
        go.Scatter(
            x=evaluations,
            y=objective,
            name="Objective",
            mode="lines",
            line=dict(color=SERIES_COLORS[0], width=2),
            hovertemplate="evaluation %{x}: %{y:.8g}<extra></extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )
    names: List[str] = []
    for p in progress:
        for name in p["constraints"]:
            if name not in names:
                names.append(name)
    for index, name in enumerate(names):
        values = []
        for p in progress:
            value = p["constraints"].get(name)
            ok = value is not None and not p["refused"] and not math.isnan(value)
            values.append(max(abs(value), 1e-16) if ok else None)
        fig.add_trace(
            go.Scatter(
                x=evaluations,
                y=values,
                name=name,
                mode="lines",
                line=dict(color=SERIES_COLORS[index % len(SERIES_COLORS)], width=2),
                hovertemplate=f"{name}<br>evaluation %{{x}}: %{{y:.3g}}<extra></extra>",
            ),
            row=2,
            col=1,
        )
    refused = [p["evaluation"] for p in progress if p["refused"]]
    if refused:
        fig.add_trace(
            go.Scatter(
                x=refused,
                y=[None] * len(refused),
                name="Failed propagation",
                mode="markers",
                marker=dict(symbol="x", size=8, color=_TEXT_SECONDARY),
            ),
            row=1,
            col=1,
        )
        for x in refused:
            fig.add_vline(x=x, line=dict(color=_PHASE_MARK, width=1, dash="dot"))
    fig.update_yaxes(title_text="Objective", row=1, col=1)
    fig.update_yaxes(title_text="|Residual|", type="log", exponentformat="power", row=2, col=1)
    fig.update_xaxes(title_text="Evaluation", row=2, col=1)
    fig.update_layout(hovermode="x")
    return _layout(fig, legend=bool(names), height=560)
