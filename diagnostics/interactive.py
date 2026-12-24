"""Interactive versions of the figures marked (i): plotly, same classes, palettes and units as the static figure.

Every map points to one shared GeoJSON of its resolution by URL, written once beside them, so each figure file
holds values only. They go in the data archive, not on the site; a browser opens them from a local web server. Exterior rings are written clockwise, the order plotly's spherical drawing expects.
"""
from __future__ import annotations


import numpy as np
import plotly.graph_objects as go
from matplotlib.colors import to_hex
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.polygon import orient

import figstyle as fs
import paths
import sitedata as sd
from figures_dataset import T_RANGE, disp, headline, headline_words

OUT = paths.DATA_OUT / "interactive"
CONFIG = {"displaylogo": False, "modeBarButtonsToRemove": ["select2d", "lasso2d", "toImage"]}
FONT = dict(family="Helvetica, Arial, sans-serif", size=12, color="#222222")


def _clockwise(g):
    if isinstance(g, Polygon):
        return orient(g, sign=-1.0)
    if isinstance(g, MultiPolygon):
        return MultiPolygon([orient(p, sign=-1.0) for p in g.geoms])
    return g


def geojson_name(ns):
    kind = "ir" if sd.is_ir(ns.resolution) else "country"
    name = f"geo_{kind}.json"
    path = OUT / name
    if not path.exists():
        OUT.mkdir(parents=True, exist_ok=True)
        g = ns.geometry[["region", "geometry"]].copy()
        tol = 0.05 if kind == "ir" else 0.08
        g["geometry"] = g.geometry.simplify(tol, preserve_topology=True).apply(_clockwise)
        path.write_text(g.to_json(drop_id=True, to_wgs84=True))
    return name


def _scale(cmap, n):
    out = []
    for i in range(n):
        c = to_hex(cmap(i))
        out += [[i / n, c], [(i + 1) / n, c]]
    return out


def choropleth(ns, values, breaks, cmap, label, filename, extra=None, unit=""):
    """values: Series by region. extra: {name: Series} shown on hover."""
    v = values.dropna()
    lo, hi = float(breaks[0]), float(breaks[-1])
    custom = [v.index.to_numpy(), v.to_numpy()]
    hover = "<b>%{customdata[0]}</b><br>%{customdata[1]:.4g} " + unit
    for i, (k, s) in enumerate((extra or {}).items()):
        custom.append(s.reindex(v.index).to_numpy())
        hover += f"<br>{k}: %{{customdata[{i + 2}]:.4g}}"
    fig = go.Figure(go.Choropleth(
        geojson=geojson_name(ns), featureidkey="properties.region", locations=v.index, z=v.clip(lo, hi),
        zmin=lo, zmax=hi, colorscale=_scale(cmap, cmap.N), marker_line_width=0.2 if not sd.is_ir(ns.resolution) else 0,
        marker_line_color="#BDBDBD", customdata=np.stack(custom, axis=1), hovertemplate=hover + "<extra></extra>",
        colorbar=dict(title=dict(text=label, side="bottom"), orientation="h", thickness=10, len=0.55,
                      tickvals=list(breaks[::2]), y=-0.04, yanchor="top", outlinewidth=0.4)))
    fig.update_geos(projection_type="equal earth", showframe=True, framecolor="#7F7F7F", framewidth=0.5,
                    showcoastlines=True, coastlinecolor="#4D4D4D", coastlinewidth=0.4, showland=False,
                    showocean=False, bgcolor="rgba(0,0,0,0)")
    fig.update_layout(margin=dict(l=10, r=10, t=10, b=90), height=620, paper_bgcolor="rgba(0,0,0,0)", font=FONT)
    return _write(fig, filename)


def curves(d, nss, filename, income_mode="own"):
    spec = d.spec
    fig = go.Figure()
    colors = [fs.OKABE_ITO[k] for k in ("blue", "orange", "green", "vermillion", "sky", "purple")]
    for res, ns in nss.items():
        inc = ns.context.set_index("region").gdppc
        for i, (name, code) in enumerate(d.samples(ns)):
            y = float(inc.get(code, np.nan)) if income_mode == "own" else 10_000.0
            for params, dash, run in ((ns.params, "solid", "unconstrained"), (getattr(ns, "params_c", None), "dash", "constrained")):
                if params is None:
                    continue
                p = params[params.region == code].sort_values("gamma")
                if p.empty:
                    continue
                D = disp(spec, (p.alpha.to_numpy()[:, None] * T_RANGE + p.beta.to_numpy()[:, None] * T_RANGE ** 2)
                         * y ** p.gamma.to_numpy()[:, None])[len(p) // 2]
                label = (name if res == "ir" else name.split(",")[-1].strip() + " (country)") + f", {run}"
                fig.add_trace(go.Scatter(x=T_RANGE, y=D, mode="lines", name=label,
                                         line=dict(color=colors[i % 6], dash=dash, width=2 if res == "ir" else 1),
                                         hovertemplate=f"<b>{label}</b><br>{code}, {y:,.0f} USD<br>"
                                                       "%{x:.1f} C: %{y:.4g} " + spec.display_unit + "<extra></extra>"))
    fig.update_layout(xaxis_title="Warming relative to 2001 to 2010 (C)", yaxis_title=spec.display_unit,
                      template="simple_white", height=560, font=FONT, legend=dict(font=dict(size=10)))
    return _write(fig, filename)


def scatter(d, ns, filename, n=4000):
    spec = d.spec
    h = headline(ns.fit)
    h = h.sample(min(n, len(h)), random_state=1)
    x, y = disp(spec, h.projection), disp(spec, h.emulator)
    lim = float(np.nanmax(np.abs(np.concatenate([x, y]))))
    fig = go.Figure([go.Scattergl(x=x, y=y, mode="markers", marker=dict(size=4, color="#0072B2", opacity=0.5),
                                  text=h.index, hovertemplate="<b>%{text}</b><br>projection %{x:.4g}<br>emulator %{y:.4g}"
                                                              "<extra></extra>"),
                     go.Scatter(x=[-lim, lim], y=[-lim, lim], mode="lines", line=dict(color="#D55E00", dash="dash"),
                                hoverinfo="skip")])
    fig.update_layout(xaxis_title=f"Projection, {headline_words(ns.fit)}, mean of 2080 to 2099 ({spec.display_unit})",
                      yaxis_title="Emulator", template="simple_white", height=600, showlegend=False, font=FONT)
    return _write(fig, filename)


def _write(fig, filename):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.write_html(OUT / filename, include_plotlyjs="directory", full_html=True, config=CONFIG)
    return f"interactive/{filename}"
