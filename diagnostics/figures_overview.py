"""Figures of the overview page of a release."""
from __future__ import annotations

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import to_rgb
from matplotlib.legend_handler import HandlerTuple
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter
from matplotlib.patches import Patch

import figstyle as fs
import sitedata as sd
from datasets import SPECS
from figures_dataset import T_RANGE, disp

SECTOR_ORDER = ["mortality", "labor", "energy", "agriculture"]
LAYER_X = {"physical": (-0.7, 0.7), "valued": (-0.3, 1.3)}   # wide enough for every 5th to 95th line
BLUE, ORANGE = fs.OKABE_ITO["blue"], fs.OKABE_ITO["orange"]
CAT = [fs.OKABE_ITO[k] for k in ("blue", "orange", "green", "vermillion", "sky", "purple", "black")]
CAT8 = CAT + ["#8C510A"]   # an eighth colour, brown, for the eight crops of agriculture


def _global_curve(spec, params, ctx):
    """Population weighted mean of the regional damage at each warming, by gamma quantile (rows)."""
    p = params.merge(ctx[["region", "pop", "gdppc"]], on="region")
    out = []
    for q, s in p.groupby("quantile" if "quantile" in p.columns else "gamma"):
        D = (s.alpha.to_numpy()[:, None] * T_RANGE + s.beta.to_numpy()[:, None] * T_RANGE ** 2) \
            * s.gdppc.to_numpy()[:, None] ** s.gamma.to_numpy()[:, None]
        out.append(disp(spec, (D * s["pop"].to_numpy()[:, None]).sum(0) / s["pop"].sum()))
    return np.array(out)


def global_curves():
    """O2: global damage against warming by sector, physical layer, both runs."""
    groups = {"mortality": [], "labor": [], "energy": [], "agriculture": []}
    for s in SPECS:
        if s.layer == "physical":
            groups[s.sector].append(s)
    fig, axes = plt.subplots(1, 4, figsize=(fs.COL2, 62 * fs.MM))
    fig.subplots_adjust(left=0.07, right=0.99, bottom=0.2, top=0.8, wspace=0.42)
    provs = []
    for i, (sector, specs) in enumerate(groups.items()):
        ax = axes[i]
        for j, s in enumerate(specs):
            d = sd.Dataset(s.slug)
            try:
                ns, prov = d.get("ir", ["context", "constrained"])
            except sd.Missing:
                continue
            provs.append(ns.real)
            ctx = ns.context
            cu = _global_curve(s, ns.params, ctx)
            col = CAT8[j % len(CAT8)]
            if j == 0:
                ax.fill_between(T_RANGE, cu.min(0), cu.max(0), color=col, alpha=0.2, lw=0)
            ax.plot(T_RANGE, cu[len(cu) // 2], color=col, lw=1.0, label=s.label)
            cc = _global_curve(s, ns.params_c, ctx)
            ax.plot(T_RANGE, cc[len(cc) // 2], color=col, lw=0.8, ls=(0, (3, 1.5)))
        ax.axhline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
        ax.set_xlim(0, 6)
        ax.set_xticks([0, 2, 4, 6])
        ax.set_title(sector.capitalize(), loc="left", fontsize=7, pad=2)
        ax.set_ylabel(fs.cap(specs[0].display_unit).replace(" a ", "\na "), fontsize=6.5)
        ax.legend(fontsize=5.5, loc="best", handlelength=1.2, ncol=1 if len(specs) < 5 else 2, columnspacing=0.6)
        ax.text(-0.35, 1.12, "abcd"[i], transform=ax.transAxes, fontsize=8, fontweight="bold")
    fig.supxlabel("Global warming relative to 2001 to 2010 (" + fs.DEG_C + ")", y=0.02, fontsize=7)
    fig.legend(handles=[Line2D([], [], color="black", lw=1, label="Unconstrained, median " + r"$\gamma$"),
                        Line2D([], [], color="black", lw=0.8, ls=(0, (3, 1.5)), label="Constrained"),
                        Patch(color="black", alpha=0.2, label="5 to 95% over quantiles (first subsector)")],
               loc="upper center", ncol=3, fontsize=6.5, bbox_to_anchor=(0.5, 1.0))
    return fig, provs


def valued_share():
    """O3: valued damages as a share of GDP, by sector, and their sum."""
    pick = [("mortality", "allcause"), ("labor", "combined"), ("energy", "total"), ("agriculture_value", "combined_main_spec")]
    fig, ax = plt.subplots(figsize=(fs.COL1, 62 * fs.MM))
    fig.subplots_adjust(left=0.17, right=0.97, bottom=0.2, top=0.96)
    total = np.zeros_like(T_RANGE)
    provs = []
    for i, (sec, sub) in enumerate(pick):
        s = next(x for x in SPECS if x.sector == sec and x.subsector == sub and x.layer == "valued")
        try:
            ns, _ = sd.Dataset(s.slug).get("ir", ["context"])
        except sd.Missing:
            continue
        provs.append(ns.real)
        m = ns.med.join(ns.context.set_index("region")[["pop", "gdppc"]], how="inner")
        D = (m.alpha.to_numpy()[:, None] * T_RANGE + m.beta.to_numpy()[:, None] * T_RANGE ** 2) \
            * m.gdppc.to_numpy()[:, None] ** m.gamma.to_numpy()[:, None]
        # GDP per person is in 2019 USD PPP: a layer in 2005 dollars is converted to 2019 USD first
        share = 100 * (D * m["pop"].to_numpy()[:, None]).sum(0) / (m["pop"] * m.gdppc).sum() * s.damage_sign
        share = share * s.to_2019_usd
        total += share
        ax.plot(T_RANGE, share, color=CAT[i], lw=1.0, label=f"{sec.split('_')[0]}, {s.label}")
    ax.plot(T_RANGE, total, color="black", lw=1.4, label="Sum")
    ax.axhline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax.set_xlim(0, 6)
    ax.set_xlabel("Global warming relative to 2001 to 2010 (" + fs.DEG_C + ")")
    ax.set_ylabel("Damage (% of GDP, positive is a loss)")
    ax.legend(fontsize=6, loc="upper left")
    return fig, provs


def _on_bound(med):
    return float(((med.beta.abs() < 1e-15) & (med.sigma22 == 0)).mean())


def bound_table():
    """Share of units on the bound in the constrained run, by dataset and resolution, in percent."""
    rows = []
    for s in SPECS:
        d = sd.Dataset(s.slug)
        for res in ("ir", "country"):
            try:
                ns, _ = d.get(res, ["constrained"])
            except sd.Missing:
                continue
            rows.append((s.slug, res, 100 * _on_bound(ns.med_c)))
    return pd.DataFrame(rows, columns=["slug", "resolution", "share_on_bound"])


def bound_shares(table=None):
    """O4: share of units on the constraint in the constrained run, by dataset. Markers are never clipped: the
    axis starts below 0 and ends above 100."""
    table = bound_table() if table is None else table
    if table.empty:
        raise sd.Missing("the constrained fits")
    from datasets import BY_SLUG

    def name(slug):
        s = BY_SLUG[slug]
        return f"{s.sector.split('_')[0]}, {unit_label(s.label, s.layer)}"

    names = list(dict.fromkeys(name(slug) for slug in table.slug))
    fig, ax = plt.subplots(figsize=(fs.COL1, 114 * fs.MM))
    fig.subplots_adjust(left=0.48, right=0.97, bottom=0.14, top=0.99)
    for r in table.itertuples():
        y = names.index(name(r.slug)) + (-0.15 if r.resolution == "ir" else 0.15)
        ax.plot(r.share_on_bound, y, "o", ms=3, mew=0.6, mec="black", mfc="black" if r.resolution == "ir" else "white",
                clip_on=False, zorder=3)
    ax.set_yticks(range(len(names)), names, fontsize=6)
    ax.set_ylim(len(names) - 0.5, -0.5)
    ax.set_xlim(-4, 104)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.set_xlabel("Units on bound, constrained run (%)")
    ax.tick_params(axis="y", length=0)
    ax.legend(handles=[Line2D([], [], marker="o", lw=0, color="black", ms=3, label="Impact regions"),
                       Line2D([], [], marker="o", lw=0, mfc="white", mec="black", ms=3, label="Countries")],
              loc="upper center", bbox_to_anchor=(0.45, -0.09), ncol=2, fontsize=6, frameon=False)
    return fig


def _rows(table, layer):
    """Row positions with a header row before each sector. Returns (rows, headers)."""
    sub = table[table.layer == layer]
    rows, headers, y = [], [], 0
    for sector in SECTOR_ORDER:
        s = sub[sub.sector == sector]
        if s.empty:
            continue
        headers.append((y, sector))
        y += 1
        for name in dict.fromkeys(s.subsector):
            rows.append((y, s[s.subsector == name]))
            y += 1
    return rows, headers, y


def gamma_forest(table):
    """Gamma of every dataset, physical and valued side by side, with the band of its class."""
    fig = plt.figure(figsize=(fs.COL2, 100 * fs.MM))
    left, right, top, bottom, gap = 0.155, 0.985, 0.94, 0.10, 0.15
    width = (right - left - gap) / 2
    phys_rows, phys_head, n_phys = _rows(table, "physical")
    val_rows, val_head, n_val = _rows(table, "valued")
    pitch = (top - bottom) / n_phys
    axes = {
        "physical": fig.add_axes([left, bottom, width, top - bottom]),
        "valued": fig.add_axes([left + width + gap, top - pitch * n_val, width, pitch * n_val]),
    }
    for letter, (layer, ax) in zip("ab", axes.items()):
        rows, heads, n = (phys_rows, phys_head, n_phys) if layer == "physical" else (val_rows, val_head, n_val)
        x0, x1 = LAYER_X[layer]
        for y, d in rows:
            cls = d.unit_class.iloc[0]
            lo, hi = {"physical": (x0, 0.0), "monetary": (0.0, 1.0)}.get(cls, (None, None))
            if lo is not None:
                ax.add_patch(plt.Rectangle((lo, y - 0.45), hi - lo, 0.9, color=fs.GREY["band"], lw=0, zorder=0))
            else:
                ax.text(x0 + 0.02 * (x1 - x0), y, "no band", ha="left", va="center", fontsize=6, color=fs.GREY["ref"])
            for _, r in d.iterrows():
                dy = -0.17 if r.resolution == "ir" else 0.17
                color = fs.OKABE_ITO["vermillion"] if r.flag else "black"
                if not r.fixed:
                    ax.plot([r.q05, r.q95], [y + dy] * 2, color=color, lw=0.8, solid_capstyle="butt")
                marker = "D" if r.fixed else "o"
                face = color if r.resolution == "ir" else "white"
                ax.plot(r.gamma, y + dy, marker=marker, ms=3.2 if not r.fixed else 2.8,
                        mfc=face, mec=color, mew=0.7, zorder=3)
                if r.flag:
                    ax.text(r.q95 + 0.015 * (x1 - x0), y + dy, "*", va="center", fontsize=7)
        ax.axvline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)), zorder=1)
        if layer == "valued":
            ax.axvline(1, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)), zorder=1)
        ax.set_xlim(x0, x1)
        ax.set_ylim(n - 0.5, -0.5)
        ax.set_yticks([y for y, _ in rows], [d.subsector.iloc[0] for _, d in rows])
        ax.tick_params(axis="y", length=0, pad=3)
        ax.spines["left"].set_visible(False)
        for y, sector in heads:
            ax.text(-0.02, y, sector.capitalize(), transform=ax.get_yaxis_transform(),
                    ha="right", va="center", fontweight="bold")
        label = "Income elasticity, " + r"$\gamma$"
        ax.set_xlabel(f"{label} ({layer} layer)")
        fs.panel_label(ax, letter, x=-0.30 if layer == "physical" else -0.33)

    handles = [
        Line2D([], [], marker="o", color="black", mfc="black", lw=0.8, ms=3.2, label="Impact regions"),
        Line2D([], [], marker="o", color="black", mfc="white", lw=0.8, ms=3.2, label="Countries"),
        Line2D([], [], marker="D", color="black", lw=0, ms=2.8, label="Fixed by config"),
        Line2D([], [], marker="o", color=fs.OKABE_ITO["vermillion"], lw=0.8, ms=3.2,
               label="* More than 3 SE outside band"),
        Patch(color=fs.GREY["band"], label="Unit-class band"),
    ]
    axes["valued"].legend(handles=handles, loc="upper left", bbox_to_anchor=(0.0, -0.32),
                          handlelength=1.6, borderaxespad=0, labelspacing=0.5)
    return fig


# --- fits on every draw ---------------------------------------------------------------------------------------------
SECTOR_COLOR = {"mortality": fs.OKABE_ITO["vermillion"], "labor": fs.OKABE_ITO["blue"],
                "energy": fs.OKABE_ITO["orange"], "agriculture": fs.OKABE_ITO["green"]}
Z95 = 1.959964


def unit_label(label, layer):
    """The subsector and layer of a dataset, without saying the layer twice (crops, valued)."""
    return label if label.endswith(layer) else f"{label}, {layer}"


def _name(r):
    return f"{r.sector}, {unit_label(r.subsector, r.layer)}"


def _ordered(table):
    """Rows in the order of the menu: sector, then layer, then subsector as the specs list them."""
    order = {s.slug: i for i, s in enumerate(SPECS)}
    return table.assign(_o=table.slug.map(order)).sort_values(["_o", "resolution"]).drop(columns="_o")


def gamma_draws(table):
    """Gamma fitted on means against gamma fitted on every draw, one point per dataset, with both standard errors."""
    if table.empty:
        raise sd.Missing("the fits on every draw")
    t = _ordered(table)
    fig = plt.figure(figsize=(fs.COL2, 112 * fs.MM))
    ax = fig.add_axes([0.075, 0.30, 0.36, 0.62])
    lo = min(t.gamma_means.min(), t.gamma_draws.min()) - 0.1
    hi = max(t.gamma_means.max(), t.gamma_draws.max()) + 0.1
    ax.plot([lo, hi], [lo, hi], color=fs.GREY["ref"], lw=0.6, ls=(0, (3, 2)), zorder=0)
    ax.axhline(0, color=fs.GREY["border"], lw=0.4, zorder=0)
    ax.axvline(0, color=fs.GREY["border"], lw=0.4, zorder=0)
    for _, r in t.iterrows():
        col = SECTOR_COLOR[r.sector]
        ir = r.resolution == "ir"
        marker = "s" if r.layer == "valued" else "o"
        ax.errorbar(r.gamma_means, r.gamma_draws, xerr=Z95 * r.se_means, yerr=Z95 * r.se_draws, fmt="none",
                    ecolor=col, elinewidth=0.6, capsize=0, zorder=2)
        ax.plot(r.gamma_means, r.gamma_draws, marker=marker, ms=3.4, mec=col, mew=0.7,
                mfc=col if ir else "white", lw=0, zorder=3)
    ax.set_xlim(lo, hi)
    ax.set_ylim(lo, hi)
    ax.set_aspect("equal")
    ax.set_xlabel(r"$\gamma$ fitted on means")
    ax.set_ylabel(r"$\gamma$ fitted on every draw")
    fig.text(0.005, 0.975, "a", fontsize=8, fontweight="bold", va="top")

    # (b) the difference by dataset, with the standard error of the difference
    bx = fig.add_axes([0.62, 0.08, 0.36, 0.86])
    names = list(dict.fromkeys(_name(r) for _, r in t.iterrows()))
    for _, r in t.iterrows():
        y = names.index(_name(r)) + (-0.17 if r.resolution == "ir" else 0.17)
        diff = r.gamma_draws - r.gamma_means
        se = float(np.hypot(r.se_draws, r.se_means))
        col = SECTOR_COLOR[r.sector]
        bx.plot([diff - Z95 * se, diff + Z95 * se], [y, y], color=col, lw=0.8, solid_capstyle="butt")
        bx.plot(diff, y, marker="s" if r.layer == "valued" else "o", ms=3.0, mec=col, mew=0.7,
                mfc=col if r.resolution == "ir" else "white", lw=0)
    bx.axvline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    bx.set_yticks(range(len(names)), names, fontsize=6)
    bx.set_ylim(len(names) - 0.5, -0.5)
    bx.tick_params(axis="y", length=0)
    bx.spines["left"].set_visible(False)
    bx.set_xlabel(r"$\gamma$ fitted on every draw minus $\gamma$ fitted on means")
    fig.text(0.40, 0.975, "b", fontsize=8, fontweight="bold", va="top")

    handles = [Line2D([], [], marker="o", lw=0, color=c, ms=3.4, label=s.capitalize())
               for s, c in SECTOR_COLOR.items() if s in set(t.sector)]
    handles += [Line2D([], [], marker="o", lw=0, color="black", ms=3.4, label="Impact regions"),
                Line2D([], [], marker="o", lw=0, mfc="white", mec="black", ms=3.4, label="Countries"),
                Line2D([], [], marker="o", lw=0, mfc="#9E9E9E", mec="#9E9E9E", ms=3.4, label="Physical layer"),
                Line2D([], [], marker="s", lw=0, mfc="#9E9E9E", mec="#9E9E9E", ms=3.4, label="Valued layer"),
                Line2D([], [], color=fs.GREY["ref"], lw=0.6, ls=(0, (3, 2)), label="Equal")]
    ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(-0.02, -0.17), ncol=3, handlelength=1.2,
              columnspacing=0.8, borderaxespad=0)
    return fig


FIT_STYLE = {   # fitted_on: (label, marker, colour)
    "scenario_means": ("Scenario means", "o", fs.OKABE_ITO["black"]),
    "model_means": ("Climate model means", "^", fs.OKABE_ITO["blue"]),
    "every_draw": ("Every draw", "D", fs.OKABE_ITO["vermillion"]),
    "deviation": ("Deviation from the scenario mean", "s", fs.OKABE_ITO["orange"]),
    "climate_models": ("Climate models", "v", fs.OKABE_ITO["sky"]),
    "monte_carlo": ("Monte Carlo", "P", fs.OKABE_ITO["green"]),
}
SOURCE_STYLE = {   # source of the deviation: (legend, colour, offset of its bar)
    "monte_carlo": ("Monte Carlo, against the climate model mean", fs.OKABE_ITO["green"], -0.18),
    "climate_models": ("Climate models, against the scenario mean", fs.OKABE_ITO["sky"], 0.18),
}
SHORT_NAME = {"mortality__allcause_draws__physical": "mortality, physical",
              "mortality__allcause_draws__valued": "mortality, valued",
              "labor__combined_draws__physical": "labor, all workers, physical",
              "agriculture__wheat_combined_draws__physical": "wheat, all, physical",
              "energy__total_draws__physical": "energy, total, physical",
              "energy__total_draws__valued": "energy, total, valued",
              "energy__electricity_draws__physical": "energy, electricity, physical"}


def _darker(colour, by=0.35):
    """The colour mixed with black: the shade of the rows where a source is more than 3 times larger."""
    r, g, b = to_rgb(colour)
    return (r * (1 - by), g * (1 - by), b * (1 - by))


def gamma_sources(fits, shares):
    """Gamma fitted on the outcome and on each source of its deviation (a), and how often each source is larger
    than the mean it is measured from (b)."""
    names = [n for n in SHORT_NAME if n in set(fits.dataset)] + sorted(set(fits.dataset) - set(SHORT_NAME))
    fig = plt.figure(figsize=(fs.COL2, 80 * fs.MM))
    ax = fig.add_axes([0.20, 0.32, 0.44, 0.64])
    for i, n in enumerate(names):
        ax.axhline(i, color=fs.GREY["band"], lw=0.5, zorder=0)
        for _, r in fits[fits.dataset == n].iterrows():
            label, marker, col = FIT_STYLE[r.fitted_on]
            ax.plot([r.gamma - Z95 * r.se, r.gamma + Z95 * r.se], [i, i], color=col, lw=0.8, zorder=2)
            ax.plot(r.gamma, i, marker=marker, ms=3.6, mfc=col if r.fitted_on != "scenario_means" else "white",
                    mec=col, mew=0.7, lw=0, zorder=3)
    ax.axvline(0, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
    ax.set_yticks(range(len(names)), [SHORT_NAME.get(n, n) for n in names])
    ax.set_ylim(len(names) - 0.5, -0.5)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("Income elasticity, " + r"$\gamma$")
    fs.panel_label(ax, "a", x=-0.42)
    ax.legend(handles=[Line2D([], [], marker=m, lw=0, mec=c, mfc=c if k != "scenario_means" else "white", ms=3.6,
                              label=l) for k, (l, m, c) in FIT_STYLE.items()],
              loc="upper left", bbox_to_anchor=(-0.42, -0.17), ncol=3, handlelength=1.0, columnspacing=0.8,
              borderaxespad=0)

    bx = fig.add_axes([0.72, 0.32, 0.26, 0.64])
    for i, n in enumerate(names):
        for _, r in shares[shares.dataset == n].iterrows():
            _, col, dy = SOURCE_STYLE[r.source]
            bx.barh(i + dy, 100 * r.larger / r.rows, height=0.34, color=col, lw=0)
            bx.barh(i + dy, 100 * r.larger_3 / r.rows, height=0.34, color=_darker(col), lw=0)
    bx.set_yticks(range(len(names)), [""] * len(names))
    bx.set_ylim(len(names) - 0.5, -0.5)
    bx.tick_params(axis="y", length=0)
    bx.set_xlim(0, 100)
    bx.set_xlabel("Rows where it is larger\nthan its mean (%)")
    fs.panel_label(bx, "b", x=-0.08)
    handles = [Patch(color=c, label=l) for l, c, _ in SOURCE_STYLE.values()]
    handles.append(tuple(Patch(color=_darker(c)) for _, c, _ in SOURCE_STYLE.values()))
    labels = [l for l, _, _ in SOURCE_STYLE.values()] + ["more than 3 times larger"]
    bx.legend(handles, labels, handler_map={tuple: HandlerTuple(ndivide=None, pad=0)},
              loc="upper left", bbox_to_anchor=(-0.08, -0.23), handlelength=1.6, borderaxespad=0)
    return fig


def error_ratios(run="unconstrained"):
    """For each dataset by impact region with a fit on every draw: zeta and eta fitted on every draw over those
    fitted on means, by region, at the median gamma quantile. One row per dataset and term."""
    rows = []
    for s in SPECS:
        try:
            e = sd.error_pairs(s.slug, run)
        except sd.Missing:
            continue
        for term in ("zeta", "eta"):
            ok = (e[f"{term}_means"] > 0) & (e[f"{term}_draws"] > 0)
            r = (e[f"{term}_draws"] / e[f"{term}_means"])[ok]
            rows.append(dict(slug=s.slug, sector=s.sector if s.sector != "agriculture_value" else "agriculture",
                             subsector=s.label, layer=s.layer, resolution="ir", term=term, regions=int(ok.sum()),
                             q10=r.quantile(0.10), q25=r.quantile(0.25), median=r.median(),
                             q75=r.quantile(0.75), q90=r.quantile(0.90)))
    if not rows:
        raise sd.Missing("the fits on every draw by impact region")
    return pd.DataFrame(rows)


def errors_draws_all(table):
    """zeta and eta fitted on every draw over those fitted on means, by region: median, 25 to 75 and 10 to 90
    percent of the regions, one row per dataset."""
    t = _ordered(table)
    names = list(dict.fromkeys(_name(r) for _, r in t.iterrows()))
    fig, axes = plt.subplots(1, 2, figsize=(fs.COL2, 100 * fs.MM), sharey=True)
    fig.subplots_adjust(left=0.27, right=0.98, bottom=0.11, top=0.95, wspace=0.08)
    for ax, term, letter in zip(axes, ("zeta", "eta"), "ab"):
        for _, r in t[t.term == term].iterrows():
            y, col = names.index(_name(r)), SECTOR_COLOR[r.sector]
            ax.plot([r.q10, r.q90], [y, y], color=col, lw=0.6, alpha=0.6, solid_capstyle="butt")
            ax.plot([r.q25, r.q75], [y, y], color=col, lw=2.0, solid_capstyle="butt")
            ax.plot(r["median"], y, marker="o", ms=3.2, mfc="white", mec=col, mew=0.8, lw=0)
        ax.axvline(1, color=fs.GREY["ref"], lw=0.5, ls=(0, (3, 2)))
        ax.set_xscale("log")
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        ax.xaxis.set_minor_formatter(FuncFormatter(lambda v, _: f"{v:g}" if f"{v:g}"[0] in "25" else ""))
        ax.tick_params(axis="x", which="minor", labelsize=5.5)
        ax.set_xlabel(f"{term} fitted on every draw over {term} fitted on means")
        ax.set_title(term, loc="left", fontsize=7, pad=2)
        ax.tick_params(axis="y", length=0)
        ax.spines["left"].set_visible(False)
        fs.panel_label(ax, letter, x=-0.04 if letter == "b" else -0.62)
    axes[0].set_yticks(range(len(names)), names, fontsize=6)
    axes[0].set_ylim(len(names) - 0.5, -0.5)
    return fig
