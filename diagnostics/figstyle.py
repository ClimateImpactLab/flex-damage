"""Figure style of the flexdamage docs.

Sizes follow Nature's figure specification: 89 mm for one column, 183 mm for two,
sans-serif text of 5 to 7 pt, bold lowercase panel letters of 8 pt, no titles inside
the image. Every figure is drawn at its print size and shown on the site at one
common scale, so 7 pt text has the same size in every figure.

Palettes are colourblind safe: Okabe-Ito for categories, ColorBrewer RdBu for signed
quantities (red on the damaging side of the sector), YlGnBu for magnitudes.
"""
from __future__ import annotations

import re

import matplotlib as mpl
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap

MM = 1 / 25.4
COL1 = 89 * MM
COL2 = 183 * MM

OKABE_ITO = {
    "blue": "#0072B2", "orange": "#E69F00", "green": "#009E73", "vermillion": "#D55E00",
    "sky": "#56B4E9", "purple": "#CC79A7", "yellow": "#F0E442", "black": "#000000",
}
RDBU10 = ["#67001F", "#B2182B", "#D6604D", "#F4A582", "#FDDBC7",
          "#D1E5F0", "#92C5DE", "#4393C3", "#2166AC", "#053061"]
YLGNBU9 = ["#FFFFD9", "#EDF8B1", "#C7E9B4", "#7FCDBB", "#41B6C4",
           "#1D91C0", "#225EA8", "#253494", "#081D58"]
GREY = {"ref": "#7F7F7F", "band": "#EDEDED", "coast": "#4D4D4D", "border": "#BDBDBD",
        "text": "#222222", "nodata": "#D9D9D9"}

# +1 where a positive outcome is a damage, -1 where a negative one is
DAMAGE_SIGN = {"mortality": +1, "energy": +1, "labor": -1, "agriculture": -1}

DEG_C = r"$^{\circ}$C"

RC = {
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"],
    "font.size": 7, "axes.labelsize": 7, "axes.titlesize": 7,
    "xtick.labelsize": 6.5, "ytick.labelsize": 6.5,
    "legend.fontsize": 6.5, "legend.frameon": False,
    "axes.linewidth": 0.5, "axes.spines.top": False, "axes.spines.right": False,
    "axes.labelpad": 2.5, "axes.titlepad": 3, "axes.grid": False,
    "axes.formatter.useoffset": False,
    "axes.edgecolor": GREY["text"], "axes.labelcolor": GREY["text"], "text.color": GREY["text"],
    "xtick.color": GREY["text"], "ytick.color": GREY["text"],
    "xtick.major.width": 0.5, "ytick.major.width": 0.5,
    "xtick.major.size": 2.5, "ytick.major.size": 2.5,
    "xtick.direction": "out", "ytick.direction": "out",
    "lines.linewidth": 1.0, "lines.markersize": 3.5, "patch.linewidth": 0.5,
    "figure.dpi": 150, "savefig.dpi": 300, "savefig.transparent": True,
    "figure.facecolor": "none", "axes.facecolor": "none",
    "pdf.fonttype": 42, "svg.fonttype": "none", "mathtext.default": "regular",
    "mathtext.fontset": "custom", "mathtext.rm": "sans", "mathtext.it": "sans:italic", "mathtext.bf": "sans:bold",
    "mathtext.cal": "sans", "mathtext.sf": "sans", "mathtext.tt": "monospace",
}


def use():
    mpl.rcParams.update(RC)


def panel_label(ax, letter, x=-0.02, y=1.02):
    ax.text(x, y, letter, transform=ax.transAxes, ha="right", va="bottom",
            fontsize=8, fontweight="bold")


def symmetric_breaks(values, n_classes=10, q=0.98):
    """Round class breaks, symmetric around zero, covering the q quantile of |values|."""
    v = np.abs(np.asarray(values, dtype=float))
    v = v[np.isfinite(v)]
    vmax = np.quantile(v, q) if len(v) else 1.0
    half = n_classes // 2
    raw = vmax / half
    mag = 10 ** np.floor(np.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    return np.arange(-half, half + 1) * step


def damage_cmap(sector, breaks):
    """Classified RdBu with red on the damaging side of the sector."""
    n = len(breaks) - 1
    idx = np.linspace(0, len(RDBU10) - 1, n).round().astype(int)
    cols = [RDBU10[i] for i in idx]
    if DAMAGE_SIGN.get(sector, -1) > 0:
        cols = cols[::-1]
    cmap = ListedColormap(cols)
    cmap.set_over(cols[-1])
    cmap.set_under(cols[0])
    cmap.set_bad(GREY["nodata"])
    return cmap, BoundaryNorm(breaks, cmap.N)


PUOR10 = ["#7F3B08", "#B35806", "#E08214", "#FDB863", "#FEE0B6",
          "#D8DAEB", "#B2ABD2", "#8073AC", "#542788", "#2D004B"]


def classified(breaks, colors, under=None, over=None):
    """Classified colour map over the given breaks, sampling the colour list evenly."""
    n = len(breaks) - 1
    idx = np.linspace(0, len(colors) - 1, n).round().astype(int)
    cols = [colors[i] for i in idx]
    cmap = ListedColormap(cols)
    cmap.set_under(under or cols[0])
    cmap.set_over(over or cols[-1])
    cmap.set_bad(GREY["nodata"])
    return cmap, BoundaryNorm(breaks, cmap.N)


def sequential_breaks(values, n_classes=8, q=0.98):
    """Round breaks from 0 to the q quantile of the values (magnitudes)."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    vmax = np.quantile(v, q) if len(v) else 1.0
    raw = vmax / n_classes if vmax > 0 else 1.0
    mag = 10 ** np.floor(np.log10(raw))
    step = next(s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw)
    return np.arange(0, n_classes + 1) * step


def fmt(x, digits=3):
    """Compact number for captions and tables."""
    if x is None or not np.isfinite(x):
        return "n/a"
    ax = abs(x)
    if ax == 0:
        return "0"
    if 1e3 <= ax < 1e5:
        return f"{x:,.0f}"
    if ax >= 1e5 or ax < 1e-3:
        m, e = f"{x:.{digits - 1}e}".split("e")
        return f"{m} x 10^{int(e)}"
    return f"{x:.{digits}g}"


def cap(text):
    """Sentence case for an axis label, leaving units such as GJ as they are written."""
    return text if text.split(" ")[0] in ("GJ", "kWh") else text[:1].upper() + text[1:]


SANS = "'Helvetica', 'Arial', 'Liberation Sans', 'DejaVu Sans', sans-serif"
FONT = re.compile(r"font-family:\s*[^;\"]+")


def one_font(svg):
    """Every text of an SVG in the same sans-serif fonts. Matplotlib names the one font it found where the figure
    was made (Liberation Sans on Midway, STIXGeneral for a symbol it lacks), and a browser without that font falls
    back to a serif one."""
    return FONT.sub("font-family: " + SANS, svg)


def whole_markers(fig):
    """Markers at 0 or at an axis limit drawn whole. The markers of a line or a scatter whose points all lie within
    the limits of its axes, edges included, are not clipped by the axes; one with a point outside stays clipped, so
    nothing is drawn beyond the axes. Maps are left as they are."""
    from matplotlib.collections import PathCollection

    def within(ax, x, y):
        x, y = np.asarray(x, dtype=float).ravel(), np.asarray(y, dtype=float).ravel()
        ok = np.isfinite(x) & np.isfinite(y)
        if not ok.any():
            return False
        (x0, x1), (y0, y1) = sorted(ax.get_xlim()), sorted(ax.get_ylim())
        tx, ty = 1e-9 * (x1 - x0), 1e-9 * (y1 - y0)
        x, y = x[ok], y[ok]
        return bool(((x >= x0 - tx) & (x <= x1 + tx) & (y >= y0 - ty) & (y <= y1 + ty)).all())

    for ax in fig.axes:
        if ax.name != "rectilinear":
            continue
        for line in ax.get_lines():
            if line.get_marker() in (None, "", " ", "None", "none") or line.get_transform() != ax.transData:
                continue
            if len(line.get_xdata()) and within(ax, line.get_xdata(orig=False), line.get_ydata(orig=False)):
                line.set_clip_on(False)
        for coll in ax.collections:
            if not isinstance(coll, PathCollection) or coll.get_offset_transform() != ax.transData:
                continue
            xy = np.asarray(coll.get_offsets(), dtype=float).reshape(-1, 2)
            if len(xy) and within(ax, xy[:, 0], xy[:, 1]):
                coll.set_clip_on(False)
    return fig
