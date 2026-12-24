"""Figures D0 to D12 of a dataset page. Each function takes a sitedata.Dataset and returns a matplotlib figure.

Values are in the units of the files times the display scale of the dataset (deaths per person shown per
100,000, log yield shown times 100). Maps use Equal Earth, transparent background, classified colours.
"""
from __future__ import annotations

from functools import lru_cache

import cartopy.crs as ccrs
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from scipy.stats import norm

import figstyle as fs
import sitedata as sd
from datasets import GAMMA_BANDS, headline_scenario, headline_text

PROJ = ccrs.EqualEarth()
BLUE, ORANGE, VERM, GREEN = (fs.OKABE_ITO[k] for k in ("blue", "orange", "vermillion", "green"))
T_RANGE = np.linspace(0, 6, 121)


# ---------------------------------------------------------------- map helpers
@lru_cache(maxsize=1)
def _coast():
    """The outline of the land, from the country geometry of the data."""
    import sitedata as sd

    g = sd._geometry("country")
    g = g[g.geometry.representative_point().y > -60]
    return g.dissolve().boundary.to_crs(PROJ)


@lru_cache(maxsize=8)
def _projected(key, geometry_id):
    return _GEOM[key].to_crs(PROJ)


_GEOM = {}


def projected(ns):
    key = ("ir" if sd.is_ir(ns.resolution) else "country", ns.real)
    _GEOM[key] = ns.geometry
    return _projected(key, id(ns.geometry))


def map_panel(ax, ns, values, cmap, norm, hatch=None, edges=None):
    """values: Series indexed by region. Units without a value are drawn as no estimate."""
    g = projected(ns)
    v = values.reindex(g.region.to_numpy()).to_numpy(dtype=float)
    lw = 0.1 if (edges if edges is not None else not sd.is_ir(ns.resolution)) else 0.0
    gg = g.assign(v=v)
    gg[np.isfinite(v)].plot(ax=ax, column="v", cmap=cmap, norm=norm, linewidth=lw, edgecolor=fs.GREY["border"])
    if (~np.isfinite(v)).any():
        gg[~np.isfinite(v)].plot(ax=ax, color=fs.GREY["nodata"], linewidth=0)
    if hatch is not None:
        h = pd.Series(hatch).reindex(g.region.to_numpy()).fillna(False).to_numpy(dtype=bool)
        if h.any():
            gg[h].plot(ax=ax, facecolor="none", edgecolor=fs.GREY["coast"], hatch="//////", linewidth=0)
    _coast().plot(ax=ax, color=fs.GREY["coast"], linewidth=0.3)
    ax.set_global()
    ax.set_rasterized(True)
    ax.spines["geo"].set_linewidth(0.4)
    ax.spines["geo"].set_edgecolor(fs.GREY["ref"])


def colorbar(fig, ax, cmap, norm, ticks, label, below=0.06, frac=0.7, extend="both"):
    pos = ax.get_position()
    cax = fig.add_axes([pos.x0 + (1 - frac) / 2 * pos.width, pos.y0 - below, frac * pos.width, bar_height(fig)])
    cb = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="horizontal",
                      extend=extend, ticks=ticks)
    cb.outline.set_linewidth(0.4)
    cb.ax.tick_params(length=2, width=0.4, labelsize=6)
    cb.set_label(label, labelpad=2, fontsize=6.5)
    return cb


def bar_height(fig, mm=2.2):
    """Height of a colour bar as a fraction of the figure, the same 2.2 mm in every figure."""
    return mm / (fig.get_figheight() / fs.MM)


def map_grid(nrows, ncols, height_mm, top=0.99, bottom=0.12, hspace=0.16, wspace=0.02, left=0.01, right=0.99):
    fig = plt.figure(figsize=(fs.COL2, height_mm * fs.MM))
    w = (right - left - wspace * (ncols - 1)) / ncols
    h = (top - bottom - hspace * (nrows - 1)) / nrows
    axes = [[fig.add_axes([left + c * (w + wspace), top - (r + 1) * h - r * hspace, w, h], projection=PROJ)
             for c in range(ncols)] for r in range(nrows)]
    return fig, axes


def letter(ax, l, x=0.0, y=0.98):
    ax.text(x, y, l, transform=ax.transAxes, fontsize=8, fontweight="bold", va="top", ha="left")


# ---------------------------------------------------------------- units
def short_code(code, n=14):
    """Region codes of agglomerations run to 30 characters; the full code is in the interactive version."""
    return code if len(code) <= n else code[:n - 3] + "..."


def disp(spec, x):
    return x * spec.scale


def per_gamma(spec, what):
    return f"{what} ({spec.display_unit.replace(' a year', '').replace(' a day', '')}"


def damage_label(spec, w="+2"):
    return f"{fs.cap(spec.display_unit)} at {w} " + fs.DEG_C


def coef_label(spec, sym, power=""):
    u = spec.display_unit.replace(" a year", "").replace(" a day", "")
    return f"{sym} ({u} per " + fs.DEG_C + power + r", per (USD per person)$^{\gamma}$)"


# ---------------------------------------------------------------- D0, D12: damage maps
def damage_values(d, ns, run="unconstrained", warming=2.0, income="own"):
    med = ns.med if run == "unconstrained" else ns.med_c
    y = ns.context.set_index("region").gdppc if income == "own" else pd.Series(10_000.0, index=med.index)
    return disp(d.spec, d.damage(med, warming, y))


def lead_breaks(d, ns):
    vals = [damage_values(d, ns, r, 2.0, i) for r in (("unconstrained", "constrained") if hasattr(ns, "med_c") else ("unconstrained",))
            for i in ("own", "ref")]
    return fs.symmetric_breaks(np.concatenate([v.to_numpy() for v in vals]))


def lead_map(d, ns, run, income, breaks):
    v = damage_values(d, ns, run, 2.0, income)
    fig, axes = map_grid(1, 1, 104, top=0.99, bottom=0.15, left=0.01, right=0.99)
    cmap, norm = fs.damage_cmap(d.spec.sector, breaks)
    map_panel(axes[0][0], ns, v, cmap, norm)
    colorbar(fig, axes[0][0], cmap, norm, breaks[::2], damage_label(d.spec), below=0.06, frac=0.5)
    return fig


def damage_maps(d, ns):
    vals = {w: damage_values(d, ns, "unconstrained", w, "own") for w in (1.0, 2.0, 3.0)}
    breaks = fs.symmetric_breaks(vals[3.0].to_numpy())
    cmap, norm = fs.damage_cmap(d.spec.sector, breaks)
    fig, axes = map_grid(1, 3, 52, bottom=0.25)
    for i, (w, v) in enumerate(vals.items()):
        map_panel(axes[0][i], ns, v, cmap, norm)
        letter(axes[0][i], "abc"[i])
        axes[0][i].set_title(f"+{w:g} " + fs.DEG_C, fontsize=7, pad=1)
    colorbar(fig, axes[0][1], cmap, norm, breaks[::2], fs.cap(d.spec.display_unit),
             below=0.1, frac=1.4)
    return fig


# ---------------------------------------------------------------- D1: gamma
def gamma_panel(d, nss):
    """nss: {resolution: namespace}."""
    spec = d.spec
    fig, ax = plt.subplots(figsize=(fs.COL1, 68 * fs.MM))
    fig.subplots_adjust(left=0.05, right=0.97, bottom=0.36, top=0.97)
    lo, hi = GAMMA_BANDS[spec.unit_class]
    gs = [ns.global_results for ns in nss.values()]
    centers = [g["gamma"] for g in gs]
    spread = max([g["gamma_se"] for g in gs] + [0.01])
    x0, x1 = min(centers) - 5 * spread, max(centers) + 5 * spread
    # every quantile tick and fitted diamond inside the axis, with room for its marker
    marks = [v for g in gs for v in (g.get("gamma_quantiles") or [])]
    marks += [g["gamma_fitted"]["gamma"] for g in gs if g.get("gamma_fitted")]
    if marks:
        x0, x1 = min(x0, min(marks) - spread), max(x1, max(marks) + spread)
    if lo is not None or hi is not None:
        x0, x1 = min(x0, (lo if lo is not None else x0) - spread), max(x1, (hi if hi is not None else x1) + spread)
    x = np.linspace(x0, x1, 400)
    if spec.unit_class != "open":
        a, b = (lo if lo is not None else x0), (hi if hi is not None else x1)
        ax.axvspan(a, b, color=fs.GREY["band"], lw=0, zorder=0)
    top = 0
    for (res, ns), ls in zip(nss.items(), ("-", (0, (3, 1.5)))):
        g = ns.global_results
        q = g.get("gamma_quantiles") or [g["gamma"]] * 19
        name = "Impact regions" if res == "ir" else "Countries"
        if g["gamma_se"] > 0:
            yv = norm.pdf(x, g["gamma"], g["gamma_se"])
            ax.plot(x, yv, color="black", lw=1.0, ls=ls, label=name)
            top = max(top, yv.max())
        else:
            ax.axvline(g["gamma"], color="black", lw=1.0, ls=ls, label=f"{name}, fixed")
    if top == 0:
        top = 1.0
    for (res, ns), yy in zip(nss.items(), (-0.06, -0.12)):
        g = ns.global_results
        q = g.get("gamma_quantiles") or [g["gamma"]] * 19
        ax.plot(q, [yy * top] * len(q), "|", color="black", ms=4, mew=0.6, clip_on=False)
        f = g.get("gamma_fitted")
        if f:
            ax.plot(f["gamma"], yy * top, "D", mfc="white", mec="black", ms=3, mew=0.6, clip_on=False, zorder=3)
        band = g.get("gamma_band") or {}
        if band.get("flag"):
            ax.text(max(q), yy * top, f"  {band.get('distance_se', 0):.1f} SE outside", va="center", fontsize=6)
    ax.set_ylim(-0.17 * top, top * 1.08)
    ax.set_xlim(x0, x1)
    ax.set_yticks([])
    ax.spines["left"].set_visible(False)
    ax.axhline(0, color=fs.GREY["text"], lw=0.5)
    ax.set_xlabel("Income elasticity, " + r"$\gamma$")
    h = [Line2D([], [], color="black", lw=1, label="Impact regions"),
         Line2D([], [], color="black", lw=1, ls=(0, (3, 1.5)), label="Countries"),
         Line2D([], [], color="black", marker="|", lw=0, ms=4, label="19 quantiles (rows)")]
    if any(ns.global_results.get("gamma_fitted") for ns in nss.values()):
        h.append(Line2D([], [], color="black", marker="D", mfc="white", lw=0, ms=3, label="Fitted, beside the fixed"))
    if spec.unit_class != "open":
        h.append(Patch(color=fs.GREY["band"], label=f"Band of the {spec.unit_class} class"))
    ax.legend(handles=h, loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=2, fontsize=6, handlelength=1.4,
              columnspacing=1.0)
    return fig


# ---------------------------------------------------------------- D2, D3: alpha and beta
def alpha_beta(d, ns, run):
    spec = d.spec
    med = ns.med if run == "unconstrained" else ns.med_c
    both = [ns.med] + ([ns.med_c] if hasattr(ns, "med_c") else [])
    a_b = fs.symmetric_breaks(np.concatenate([disp(spec, m.alpha).to_numpy() for m in both]))
    b_b = fs.symmetric_breaks(np.concatenate([disp(spec, m.beta).to_numpy() for m in both]))
    fig, axes = map_grid(1, 2, 64, bottom=0.24)
    hatch = None
    if run == "constrained":
        hatch = (med.beta.abs() < 1e-15) & (med.sigma22 == 0)
    for i, (col, br, lab) in enumerate((("alpha", a_b, coef_label(spec, r"$\alpha$")),
                                        ("beta", b_b, coef_label(spec, r"$\beta$", r"$^2$")))):
        cmap, norm = fs.damage_cmap(spec.sector, br)
        map_panel(axes[0][i], ns, disp(spec, med[col]), cmap, norm, hatch=hatch if col == "beta" else None)
        colorbar(fig, axes[0][i], cmap, norm, br[::2], lab, below=0.07)
        letter(axes[0][i], "ab"[i])
    return fig


# ---------------------------------------------------------------- D4, D4b: curves
def _curve_rows(params, code):
    return params[params.region == code].sort_values("gamma")


def curves(d, nss, income_mode="own"):
    """Two rows: the six sample impact regions, then their countries. Band over the 19 quantiles."""
    spec = d.spec
    rows = [(res, ns) for res, ns in nss.items()]
    fig, axes = plt.subplots(len(rows), 6, figsize=(fs.COL2, 50 * len(rows) * fs.MM), squeeze=False)
    fig.subplots_adjust(left=0.075, right=0.995, bottom=0.1 if len(rows) > 1 else 0.2, top=0.82, wspace=0.42,
                        hspace=0.85)
    for r, (res, ns) in enumerate(rows):
        samples = d.samples(ns)
        inc = ns.context.set_index("region").gdppc
        for c in range(6):
            ax = axes[r][c]
            if c >= len(samples):
                ax.set_visible(False)
                continue
            name, code = samples[c]
            y = float(inc.get(code, np.nan)) if income_mode == "own" else 10_000.0
            for params, color, ls, band in ((ns.params, BLUE, "-", True),
                                            (getattr(ns, "params_c", None), ORANGE, (0, (4, 2)), False)):
                if params is None:
                    continue
                p = _curve_rows(params, code)
                if p.empty:
                    continue
                Dq = disp(spec, (p.alpha.to_numpy()[:, None] * T_RANGE + p.beta.to_numpy()[:, None] * T_RANGE ** 2)
                          * y ** p.gamma.to_numpy()[:, None])
                if band:
                    ax.fill_between(T_RANGE, Dq.min(0), Dq.max(0), color=color, alpha=0.22, lw=0)
                ax.plot(T_RANGE, Dq[len(Dq) // 2], color=color, lw=1.0, ls=ls)
            ax.axhline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)), zorder=0)
            ax.set_xlim(0, 6)
            ax.set_xticks([0, 2, 4, 6])
            ax.tick_params(labelsize=6)
            title = name if res == "ir" else name.split(",")[-1].strip() + " (country)"
            ax.set_title(f"{title}\n{short_code(code)}, {y:,.0f} USD", fontsize=6, loc="left", pad=2, linespacing=1.2)
            ax.text(-0.32, 1.12, "abcdefghijkl"[r * 6 + c], transform=ax.transAxes, fontsize=8, fontweight="bold",
                    va="bottom")
        axes[r][0].set_ylabel(fs.cap(spec.display_unit).replace(" a ", "\na "), fontsize=6.5)
    fig.supxlabel("Warming relative to 2001 to 2010 (" + fs.DEG_C + ")", y=0.01, fontsize=7)
    h = [Line2D([], [], color=BLUE, lw=1, label="Unconstrained, median " + r"$\gamma$"),
         Patch(color=BLUE, alpha=0.22, label="5 to 95% over the 19 " + r"$\gamma$" + " quantiles"),
         Line2D([], [], color=ORANGE, lw=1, ls=(0, (4, 2)), label="Constrained, median " + r"$\gamma$")]
    fig.legend(handles=h, loc="upper center", bbox_to_anchor=(0.5, 1.0), ncol=3, fontsize=6.5, columnspacing=2.0)
    return fig


def curve_distribution(d, ns):
    spec = d.spec
    ctx = ns.context.set_index("region")
    fig, ax = plt.subplots(figsize=(fs.COL1, 58 * fs.MM))
    fig.subplots_adjust(left=0.17, right=0.97, bottom=0.2, top=0.97)
    for med, color, ls, bands in ((ns.med, BLUE, "-", True), (getattr(ns, "med_c", None), ORANGE, (0, (4, 2)), False)):
        if med is None:
            continue
        common = med.index.intersection(ctx.index)
        m, y, w = med.loc[common], ctx.gdppc.loc[common].to_numpy(), ctx["pop"].loc[common].to_numpy()
        D = disp(spec, (m.alpha.to_numpy()[:, None] * T_RANGE + m.beta.to_numpy()[:, None] * T_RANGE ** 2)
                 * y[:, None] ** m.gamma.to_numpy()[:, None])
        order = np.argsort(D, axis=0)
        ws = w[order]
        cw = np.cumsum(ws, axis=0) / w.sum()
        Ds = np.take_along_axis(D, order, axis=0)

        def wq(p):
            idx = (cw < p).sum(axis=0).clip(0, len(w) - 1)
            return Ds[idx, np.arange(len(T_RANGE))]
        if bands:
            ax.fill_between(T_RANGE, wq(0.05), wq(0.95), color=color, alpha=0.18, lw=0)
            ax.fill_between(T_RANGE, wq(0.25), wq(0.75), color=color, alpha=0.35, lw=0)
        ax.plot(T_RANGE, wq(0.5), color=color, lw=1.1, ls=ls)
    ax.axhline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax.set_xlim(0, 6)
    ax.set_xlabel("Warming relative to 2001 to 2010 (" + fs.DEG_C + ")")
    ax.set_ylabel(fs.cap(spec.display_unit))
    h = [Line2D([], [], color=BLUE, lw=1.1, label="Median, unconstrained"),
         Patch(color=BLUE, alpha=0.35, label="50%"), Patch(color=BLUE, alpha=0.18, label="90%"),
         Line2D([], [], color=ORANGE, lw=1.1, ls=(0, (4, 2)), label="Median, constrained")]
    ax.legend(handles=h, loc="upper left", fontsize=6, handlelength=1.5)
    return fig


# ---------------------------------------------------------------- D5: error terms
def error_maps(d, ns):
    spec = d.spec
    med = ns.med
    fig, axes = map_grid(2, 2, 118, bottom=0.1, hspace=0.2)
    items = [("zeta", r"$\zeta$", fs.YLGNBU9, None), ("eta", r"$\eta$", fs.YLGNBU9, None),
             ("rho", r"$\rho$ (no unit)", fs.PUOR10, (-1, 1)), ("rsqr1", "rsqr1, R2 of the regional fit", fs.YLGNBU9, (0, 1))]
    for i, (col, lab, colors, rng) in enumerate(items):
        ax = axes[i // 2][i % 2]
        v = med[col].astype(float)
        if col in ("zeta", "eta"):
            v = disp(spec, v)
            br = fs.sequential_breaks(v.abs().to_numpy(), q=0.9)
            u = spec.display_unit.replace(" a year", "").replace(" a day", "")
            lab = f"{lab} ({u} per " + fs.DEG_C + r", per (USD per person)$^{\gamma}$)" if col == "zeta" else \
                f"{lab} ({u}, per (USD per person)$^{{\\gamma}}$)"
            ext = "max"
        elif col == "rho":
            br = np.linspace(-1, 1, 11)
            ext = "neither"
        else:
            br = np.linspace(0, 1, 9)
            ext = "neither"
        cmap, norm = fs.classified(br, colors)
        map_panel(ax, ns, v, cmap, norm)
        colorbar(fig, ax, cmap, norm, br[::2], lab, below=0.045, extend=ext)
        letter(ax, "abcd"[i])
    return fig


def global_residuals(d, ns):
    """Residuals of the quadratic fit of the global weighted means, by year and scenario."""
    spec = d.spec
    g = ns.global_means.copy()
    gam = ns.global_results["gamma"]
    g["norm"] = g.projection / g.gdppc ** gam
    X = np.column_stack([np.ones(len(g)), g.temperature, g.temperature ** 2])
    coef, *_ = np.linalg.lstsq(X, g.norm.to_numpy(), rcond=None)
    g["res"] = disp(spec, (g.norm - X @ coef) * g.gdppc ** gam)
    fig, ax = plt.subplots(figsize=(fs.COL1, 55 * fs.MM))
    fig.subplots_adjust(left=0.17, right=0.97, bottom=0.2, top=0.96)
    for (rcp, ssp, model), s in g.groupby(["rcp", "ssp", "model"]):
        ax.plot(s.year, s.res, color=BLUE if rcp == "rcp45" else VERM, lw=0.4, alpha=0.6)
    sm = g.groupby("year").res.mean().rolling(9, center=True, min_periods=1).mean()
    ax.plot(sm.index, sm.values, color="black", lw=1.1)
    ax.axhline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax.set_xlabel("Year")
    ax.set_ylabel("Residual of the global fit\n(" + spec.display_unit + ")")
    ax.legend(handles=[Line2D([], [], color=BLUE, lw=0.6, label="RCP 4.5 scenarios"),
                       Line2D([], [], color=VERM, lw=0.6, label="RCP 8.5 scenarios"),
                       Line2D([], [], color="black", lw=1.1, label="Mean, 9-year smooth")],
              loc="lower left", fontsize=6, ncol=1)
    return fig


# ---------------------------------------------------------------- D6: constrained against unconstrained
def constraint_fig(d, ns):
    spec = d.spec
    mu, mc = ns.med, ns.med_c
    on = (mc.beta.abs() < 1e-15) & (mc.sigma22 == 0)
    ctx = ns.context.set_index("region").gdppc
    change = disp(spec, d.damage(mc, 2.0, ctx) - d.damage(mu, 2.0, ctx))
    fig = plt.figure(figsize=(fs.COL2, 118 * fs.MM))
    ax1 = fig.add_axes([0.01, 0.56, 0.48, 0.42], projection=PROJ)
    ax2 = fig.add_axes([0.51, 0.56, 0.48, 0.42], projection=PROJ)
    cm1, n1 = fs.classified(np.array([-0.5, 0.5, 1.5]), ["#E8E8E8", ORANGE])
    map_panel(ax1, ns, on.astype(float), cm1, n1)
    letter(ax1, "a")
    ax1.legend(handles=[Patch(color=ORANGE, label=f"On the bound ({spec.bound_text})"),
                        Patch(color="#E8E8E8", label="Off the bound")],
               loc="lower left", bbox_to_anchor=(0.02, -0.12), fontsize=6, frameon=False, ncol=2)
    br = fs.symmetric_breaks(change[on].to_numpy() if on.any() else change.to_numpy())
    cm2, n2 = fs.damage_cmap(spec.sector, br)
    map_panel(ax2, ns, change, cm2, n2)
    colorbar(fig, ax2, cm2, n2, br[::2], "Change of damage at +2 " + fs.DEG_C + ", constrained minus unconstrained", below=0.035)
    letter(ax2, "b")
    ax3 = fig.add_axes([0.08, 0.09, 0.38, 0.33])
    x, y = disp(spec, mu.alpha), disp(spec, mc.alpha.reindex(mu.index))
    lim = np.nanquantile(np.abs(np.concatenate([x, y])), 0.99)
    ax3.hexbin(x, y, gridsize=45, extent=(-lim, lim, -lim, lim), bins="log", cmap="Greys", mincnt=1, linewidths=0)
    ax3.plot([-lim, lim], [-lim, lim], color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax3.set_xlabel(r"$\alpha$, unconstrained")
    ax3.set_ylabel(r"$\alpha$, constrained")
    ax3.text(-0.17, 1.02, "c", transform=ax3.transAxes, fontsize=8, fontweight="bold")
    ax4 = fig.add_axes([0.6, 0.09, 0.37, 0.33])
    b = mu.beta
    shares = [(b > 0).mean(), (b == 0).mean(), (b < 0).mean()]
    names = [r"$\beta$ > 0", r"$\beta$ = 0", r"$\beta$ < 0"]
    wrong = 0 if spec.bound == "min" else 2   # the sign the constraint removes
    colors = ["#BDBDBD"] * 3
    colors[2 if spec.bound == "min" else 0] = ORANGE
    ax4.barh(names, [100 * s for s in shares], color=colors, height=0.6)
    for i, s in enumerate(shares):
        ax4.text(100 * s + 1, i, f"{100 * s:.0f}%", va="center", fontsize=6.5)
    ax4.set_xlim(0, 110)
    ax4.set_xlabel("Share of units, unconstrained run (%)")
    ax4.invert_yaxis()
    ax4.text(-0.22, 1.02, "d", transform=ax4.transAxes, fontsize=8, fontweight="bold")
    return fig


# ---------------------------------------------------------------- D8: fit against the projections
def scenario_label(rcp, ssp, model):
    return f"{rcp[3]}.{rcp[4]} {ssp} {model}"


def fit_stats(fit, spec):
    rows = []
    for (rcp, ssp, model), s in fit.groupby(["rcp", "ssp", "model"]):
        s = s[np.isfinite(s.projection) & np.isfinite(s.emulator)]
        rows.append(dict(rcp=rcp, ssp=ssp, model=model, n=len(s), corr=s.projection.corr(s.emulator),
                         rmse=float(np.sqrt(((disp(spec, s.emulator - s.projection)) ** 2).mean())),
                         sign=100 * float((np.sign(s.projection) == np.sign(s.emulator)).mean())))
    return pd.DataFrame(rows)


def fit_dots(d, nss):
    spec = d.spec
    fig, axes = plt.subplots(3, 1, figsize=(fs.COL2, 92 * fs.MM), sharex=True)
    fig.subplots_adjust(left=0.12, right=0.99, bottom=0.2, top=0.97, hspace=0.18)
    # one place per scenario of any resolution: a resolution may lack a scenario another has
    stats = {res: fit_stats(ns.fit, spec) for res, ns in nss.items()}
    scenarios = sorted({k for st in stats.values() for k in st[["rcp", "ssp", "model"]].itertuples(index=False, name=None)})
    order = [scenario_label(*k) for k in scenarios]
    lead = scenario_label(*headline_key(next(iter(nss.values())).fit), "").strip()
    for res, st in stats.items():
        st["x"] = [scenarios.index(k) for k in st[["rcp", "ssp", "model"]].itertuples(index=False, name=None)]
        face = "black" if res == "ir" else "white"
        for ax, col in zip(axes, ("corr", "rmse", "sign")):
            ax.plot(st.x, st[col], "o", mfc=face, mec="black", ms=3.5, mew=0.7, lw=0,
                    label="Impact regions" if res == "ir" else "Countries")
    for ax, lab in zip(axes, ("Correlation", "RMSE", "Sign agreement (%)")):
        ax.set_ylabel(lab, fontsize=6.5)
        ax.tick_params(labelsize=6)
    hl = [i for i, l in enumerate(order) if l.startswith(lead)]
    for ax in axes:
        for i in hl:
            ax.axvspan(i - 0.45, i + 0.45, color=fs.GREY["band"], lw=0, zorder=0)
    axes[-1].set_xticks(range(len(order)), order, rotation=60, ha="right", fontsize=6)
    axes[0].legend(loc="lower left", fontsize=6, ncol=2)
    for i, ax in enumerate(axes):
        ax.text(-0.1, 1.0, "abc"[i], transform=ax.transAxes, fontsize=8, fontweight="bold", va="top")
    return fig


def headline_key(fit):
    """The (rcp, ssp) a fit table leads with: RCP 8.5 SSP3, or the SSP that stands in where it has no SSP3."""
    return headline_scenario(set(zip(fit.rcp, fit.ssp)))


def headline_words(fit):
    return headline_text(headline_key(fit))


def headline(fit):
    rcp, ssp = headline_key(fit)
    h = fit[(fit.rcp == rcp) & (fit.ssp == ssp)]
    return h.groupby("region")[["projection", "emulator"]].mean()


def fit_maps(d, ns):
    spec = d.spec
    h = headline(ns.fit)
    emu, proj = disp(spec, h.emulator), disp(spec, h.projection)
    diff = emu - proj
    fig, axes = map_grid(1, 3, 56, bottom=0.3, wspace=0.01)
    br = fs.symmetric_breaks(np.concatenate([emu, proj]))
    cmap, norm = fs.damage_cmap(spec.sector, br)
    map_panel(axes[0][0], ns, emu, cmap, norm)
    map_panel(axes[0][1], ns, proj, cmap, norm)
    pos0, pos1 = axes[0][0].get_position(), axes[0][1].get_position()
    cax = fig.add_axes([pos0.x0 + 0.1 * pos0.width, pos0.y0 - 0.13, pos1.x1 - pos0.x0 - 0.2 * pos0.width, bar_height(fig)])
    cb = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="horizontal", extend="both",
                      ticks=br[::2])
    cb.outline.set_linewidth(0.4)
    cb.ax.tick_params(length=2, width=0.4, labelsize=6)
    cb.set_label(fs.cap(spec.display_unit) + ", mean of 2080 to 2099", fontsize=6.5)
    brd = fs.symmetric_breaks(diff.to_numpy())
    cmd, nd = fs.classified(brd, fs.PUOR10)
    map_panel(axes[0][2], ns, diff, cmd, nd, hatch=np.sign(emu) != np.sign(proj))
    colorbar(fig, axes[0][2], cmd, nd, brd[::2], "Emulator minus projection (hatched: signs differ)", below=0.13, frac=0.8)
    for i, t in enumerate(("Emulator", "Projection", "Difference")):
        letter(axes[0][i], "abc"[i])
        axes[0][i].set_title(t, fontsize=7, pad=1)
    return fig


def fit_scatter_bins(d, ns):
    spec = d.spec
    f = ns.fit
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(fs.COL2, 70 * fs.MM))
    fig.subplots_adjust(left=0.08, right=0.98, bottom=0.2, top=0.95, wspace=0.3)
    x, y = disp(spec, f.projection), disp(spec, f.emulator)
    ok = np.isfinite(x) & np.isfinite(y)
    lim = np.nanquantile(np.abs(np.concatenate([x[ok], y[ok]])), 0.995)
    hb = ax1.hexbin(x[ok], y[ok], gridsize=50, extent=(-lim, lim, -lim, lim), bins="log", cmap="Greys", mincnt=1,
                    linewidths=0)
    ax1.plot([-lim, lim], [-lim, lim], color=VERM, lw=0.6, ls=(0, (3, 2)))
    ax1.set_xlabel("Projection, mean of 2080 to 2099")
    ax1.set_ylabel("Emulator")
    ax1.set_title(fs.cap(spec.display_unit), fontsize=6.5, loc="left")
    ax1.text(-0.2, 1.02, "c", transform=ax1.transAxes, fontsize=8, fontweight="bold")
    b = ns.residual_bins.sort_values("bin")
    xb = b["bin"] + 0.125
    ax2.fill_between(xb, disp(spec, b.q05), disp(spec, b.q95), color=BLUE, alpha=0.18, lw=0, step="mid")
    ax2.fill_between(xb, disp(spec, b.q25), disp(spec, b.q75), color=BLUE, alpha=0.35, lw=0, step="mid")
    ax2.step(xb, disp(spec, b.q50), where="mid", color=BLUE, lw=1.0)
    ax2.axhline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax2.set_xlabel("Warming relative to 2001 to 2010 (" + fs.DEG_C + "), bins of 0.25")
    ax2.set_ylabel("Projection minus emulator")
    ax2.legend(handles=[Line2D([], [], color=BLUE, lw=1, label="Median"), Patch(color=BLUE, alpha=0.35, label="50%"),
                        Patch(color=BLUE, alpha=0.18, label="90%")], loc="upper left", fontsize=6)
    ax2.text(-0.2, 1.02, "d", transform=ax2.transAxes, fontsize=8, fontweight="bold")
    return fig


def fit_small_maps(d, ns):
    spec = d.spec
    f = ns.fit
    lead = headline_key(f)
    keys = [k for k, _ in f.groupby(["rcp", "ssp", "model"]) if (k[0], k[1]) != lead]
    diffs = {k: disp(spec, s.set_index("region").emulator - s.set_index("region").projection)
             for k, s in f.groupby(["rcp", "ssp", "model"]) if k in keys}
    br = fs.symmetric_breaks(np.concatenate([v.to_numpy() for v in diffs.values()]))
    cmap, norm = fs.classified(br, fs.PUOR10)
    ncols = 4
    nrows = int(np.ceil(len(keys) / ncols))
    height = 30 * nrows + 18
    fig, axes = map_grid(nrows, ncols, height, bottom=14 / height, hspace=4 / height, wspace=0.01, top=0.98)
    for i, k in enumerate(keys):
        ax = axes[i // ncols][i % ncols]
        map_panel(ax, ns, diffs[k], cmap, norm)
        ax.set_title(scenario_label(*k), fontsize=6, pad=1)
    for j in range(len(keys), nrows * ncols):
        axes[j // ncols][j % ncols].set_visible(False)
    cax = fig.add_axes([0.25, 7 / height, 0.5, bar_height(fig)])
    cb = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, orientation="horizontal", extend="both",
                      ticks=br[::2])
    cb.outline.set_linewidth(0.4)
    cb.ax.tick_params(length=2, width=0.4, labelsize=6)
    cb.set_label("Emulator minus projection, mean of 2080 to 2099 (" + spec.display_unit + ")", fontsize=6.5)
    return fig


# ---------------------------------------------------------------- D9: best and worst regions
def worst_fig(d, ns, criterion):
    spec = d.spec
    rows = ns.rows[ns.rows.criterion == criterion]
    units = sorted(dict.fromkeys(zip(rows.region, rows.kind)), key=lambda u: u[1] != "best")   # best first, as the caption says
    n = len(units)
    fig = plt.figure(figsize=(fs.COL2, (62 if n <= 3 else 112) * fs.MM))
    ncols = 3
    nrows = int(np.ceil(n / ncols))
    outer = fig.add_gridspec(nrows, ncols, left=0.08, right=0.99, bottom=0.12 if n <= 3 else 0.07,
                             top=0.74 if n <= 3 else 0.86, wspace=0.35, hspace=0.55)
    med = ns.med
    for i, (code, kind) in enumerate(units):
        inner = outer[i // ncols, i % ncols].subgridspec(2, 1, height_ratios=[3, 1], hspace=0.08)
        ax, axr = fig.add_subplot(inner[0]), fig.add_subplot(inner[1])
        r = rows[rows.region == code]
        m = med.loc[code]
        y_mean = r.gdppc.mean()
        emu_rows = (m.alpha * r.temperature + m.beta * r.temperature ** 2) * r.gdppc ** m.gamma
        for rcp, col in (("rcp45", BLUE), ("rcp85", VERM)):
            s = r[r.rcp == rcp]
            ax.scatter(s.temperature, disp(spec, s.projection), s=1.2, color=col, alpha=0.35, lw=0, rasterized=True)
            axr.scatter(s.temperature, disp(spec, s.projection - emu_rows[s.index]), s=1.2, color=col, alpha=0.35,
                        lw=0, rasterized=True)
        tt = np.linspace(0, r.temperature.max(), 60)
        ax.plot(tt, disp(spec, (m.alpha * tt + m.beta * tt ** 2) * y_mean ** m.gamma), color="black", lw=1.0)
        axr.axhline(0, color="black", lw=0.6)
        ax.set_title(f"{short_code(code)}, {kind}\nrsqr1 {m.rsqr1:.2f}", fontsize=6, loc="left", pad=2, linespacing=1.2)
        ax.tick_params(labelsize=6, labelbottom=False)
        axr.tick_params(labelsize=6)
        if i % ncols == 0:
            ax.set_ylabel(fs.cap(spec.display_unit.split(" a ")[0]), fontsize=6)
            axr.set_ylabel("Residual", fontsize=6)
        ax.text(-0.28, 1.08, "abcdef"[i], transform=ax.transAxes, fontsize=8, fontweight="bold", va="bottom")
    fig.supxlabel("Warming relative to 2001 to 2010 (" + fs.DEG_C + ")", y=0.0, fontsize=7)
    fig.legend(handles=[Line2D([], [], marker="o", lw=0, color=BLUE, ms=3, label="Projection, RCP 4.5"),
                        Line2D([], [], marker="o", lw=0, color=VERM, ms=3, label="Projection, RCP 8.5"),
                        Line2D([], [], color="black", lw=1, label="Emulator at the mean income of the rows")],
               loc="upper center", ncol=3, fontsize=6.5, bbox_to_anchor=(0.5, 1.0))
    return fig


# ---------------------------------------------------------------- D10: distributions
def distributions(d, nss):
    spec = d.spec
    cols = [("alpha", r"$\alpha$", True), ("beta", r"$\beta$", True), ("rho", r"$\rho$", False),
            ("zeta", r"$\zeta$", True), ("eta", r"$\eta$", True), ("rsqr1", "rsqr1", False), ("rsqr2", "rsqr2", False)]
    fig, axes = plt.subplots(2, 4, figsize=(fs.COL2, 80 * fs.MM))
    fig.subplots_adjust(left=0.06, right=0.99, bottom=0.12, top=0.95, wspace=0.35, hspace=0.6)
    for i, (col, lab, scaled) in enumerate(cols):
        ax = axes.flat[i]
        allv = np.concatenate([(disp(spec, ns.med[col]) if scaled else ns.med[col]).to_numpy(dtype=float) for ns in nss.values()])
        lo, hi = np.nanquantile(allv, [0.01, 0.99])
        if lo == hi:
            lo, hi = lo - 1, hi + 1
        bins = np.linspace(lo, hi, 41)
        for res, ns in nss.items():
            v = (disp(spec, ns.med[col]) if scaled else ns.med[col]).to_numpy(dtype=float)
            v = v[np.isfinite(v)]
            w = np.full(len(v), 100.0 / max(len(v), 1))
            if res == "ir":
                ax.hist(np.clip(v, lo, hi), bins=bins, weights=w, color="#BDBDBD", lw=0)
                ax.axvline(np.median(v), color="black", lw=0.8)
            else:
                ax.hist(np.clip(v, lo, hi), bins=bins, weights=w, histtype="step", color=BLUE, lw=0.8)
                ax.axvline(np.median(v), color=BLUE, lw=0.8, ls=(0, (3, 1.5)))
        ax.set_xlabel(lab + (" (display units)" if scaled else ""), fontsize=6.5)
        ax.tick_params(labelsize=6)
        ax.text(-0.25, 1.05, "abcdefg"[i], transform=ax.transAxes, fontsize=8, fontweight="bold")
        if i % 4 == 0:
            ax.set_ylabel("Share of units (%)", fontsize=6.5)
    axes.flat[7].axis("off")
    axes.flat[7].legend(handles=[Patch(color="#BDBDBD", label="Impact regions"),
                                 Line2D([], [], color=BLUE, lw=0.8, label="Countries"),
                                 Line2D([], [], color="black", lw=0.8, label="Median, regions"),
                                 Line2D([], [], color=BLUE, lw=0.8, ls=(0, (3, 1.5)), label="Median, countries")],
                        loc="center", fontsize=6.5)
    return fig


# ---------------------------------------------------------------- D11: shape of the curves
def shape_values(d, ns):
    med = ns.med
    ctx = ns.context.set_index("region").gdppc.reindex(med.index)
    nz = med.beta.abs() > 0
    tp = (-med.alpha / (2 * med.beta)).where(nz)
    s2 = disp(d.spec, (med.alpha + 4 * med.beta) * ctx ** med.gamma)
    s4 = disp(d.spec, (med.alpha + 8 * med.beta) * ctx ** med.gamma)
    return tp, s2, s4


def shape_fig(d, nss):
    spec = d.spec
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(fs.COL2, 62 * fs.MM))
    fig.subplots_adjust(left=0.08, right=0.98, bottom=0.22, top=0.95, wspace=0.28)
    bins = np.linspace(0, 6, 25)
    for res, ns in nss.items():
        tp, s2, s4 = shape_values(d, ns)
        inside = tp[(tp >= 0) & (tp <= 6)]
        w = np.full(len(inside), 100.0 / len(tp))
        if res == "ir":
            ax1.hist(inside, bins=bins, weights=w, color="#BDBDBD", lw=0, label="Impact regions")
        else:
            ax1.hist(inside, bins=bins, weights=w, histtype="step", color=BLUE, lw=0.8, label="Countries")
    ax1.set_xlabel("Turning point, " + r"$-\alpha / 2\beta$" + " (" + fs.DEG_C + ")")
    ax1.set_ylabel("Share of units (%)")
    ax1.legend(fontsize=6, loc="upper right")
    ax1.text(-0.15, 1.02, "a", transform=ax1.transAxes, fontsize=8, fontweight="bold")
    ns = nss["ir"]
    tp, s2, s4 = shape_values(d, ns)
    allv = np.concatenate([s2.dropna(), s4.dropna()])
    lo, hi = np.nanquantile(allv, [0.01, 0.99])
    b2 = np.linspace(lo, hi, 41)
    ax2.hist(s2.clip(lo, hi).dropna(), bins=b2, weights=np.full(s2.notna().sum(), 100 / len(s2)), histtype="step",
             color=BLUE, lw=0.9, label="+2 " + fs.DEG_C)
    ax2.hist(s4.clip(lo, hi).dropna(), bins=b2, weights=np.full(s4.notna().sum(), 100 / len(s4)), histtype="step",
             color=VERM, lw=0.9, ls=(0, (3, 1.5)), label="+4 " + fs.DEG_C)
    ax2.axvline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax2.set_xlabel("Slope at the region's 2050 income (" + spec.display_unit.split(" a ")[0] + " per " + fs.DEG_C + ")")
    ax2.set_ylabel("Share of impact regions (%)")
    ax2.legend(fontsize=6, loc="upper right")
    ax2.text(-0.15, 1.02, "b", transform=ax2.transAxes, fontsize=8, fontweight="bold")
    return fig


def errors_draws(d, pairs):
    """zeta (a) and eta (b) of each impact region, fitted on every draw against fitted on means, median gamma
    quantile, log axes, with the line of equality. pairs: sitedata.error_pairs."""
    fig, axes = plt.subplots(1, 2, figsize=(fs.COL2, 70 * fs.MM))
    fig.subplots_adjust(left=0.09, right=0.97, bottom=0.17, top=0.93, wspace=0.3)
    for ax, term, letter in zip(axes, ("zeta", "eta"), "ab"):
        x, y = pairs[f"{term}_means"], pairs[f"{term}_draws"]
        ok = (x > 0) & (y > 0) & np.isfinite(x) & np.isfinite(y)
        lx, ly = np.log10(x[ok]), np.log10(y[ok])
        lo = float(np.floor(min(lx.quantile(0.001), ly.quantile(0.001)) * 2) / 2)
        hi = float(np.ceil(max(lx.quantile(0.999), ly.quantile(0.999)) * 2) / 2)
        hb = ax.hexbin(lx.clip(lo, hi), ly.clip(lo, hi), gridsize=60, extent=(lo, hi, lo, hi), bins="log",
                       cmap="Greys", mincnt=1, linewidths=0, rasterized=True)
        ax.plot([lo, hi], [lo, hi], color=fs.OKABE_ITO["vermillion"], lw=0.7, ls=(0, (3, 2)))
        ratio = float(np.median(y[ok] / x[ok]))
        ax.text(0.03, 0.97, f"median ratio {fs.fmt(ratio)}\n{int(ok.sum()):,} regions", transform=ax.transAxes,
                va="top", fontsize=6)
        ticks = np.arange(np.ceil(lo), np.floor(hi) + 1)
        labels = [f"$10^{{{int(v)}}}$" for v in ticks]
        ax.set_xticks(ticks, labels)
        ax.set_yticks(ticks, labels)
        ax.set_xlim(lo, hi)
        ax.set_ylim(lo, hi)
        ax.set_aspect("equal")
        ax.set_xlabel(f"{term} fitted on means")
        ax.set_ylabel(f"{term} fitted on every draw")
        fs.panel_label(ax, letter, x=-0.22)
        cb = fig.colorbar(hb, ax=ax, fraction=0.046, pad=0.03)
        cb.set_label("Regions", fontsize=6)
        cb.ax.tick_params(labelsize=5.5)
    return fig
