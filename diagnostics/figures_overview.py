"""Figures O1 to O5 of the overview page of a release."""
from __future__ import annotations

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

import figstyle as fs
import sitedata as sd
from datasets import SPECS
from figures_dataset import T_RANGE, disp

SECTOR_ORDER = ["mortality", "labor", "energy", "agriculture"]
LAYER_X = {"physical": (-0.62, 0.62), "valued": (-0.1, 1.6)}
BLUE, ORANGE = fs.OKABE_ITO["blue"], fs.OKABE_ITO["orange"]
CAT = [fs.OKABE_ITO[k] for k in ("blue", "orange", "green", "vermillion", "sky", "purple", "black")]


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
            col = CAT[j % 7] if len(specs) <= 7 else (CAT[j] if j < 4 else "#BDBDBD")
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
                        Patch(color="black", alpha=0.2, label="5 to 95% over the quantiles (first subsector)")],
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
        share = 100 * (D * m["pop"].to_numpy()[:, None]).sum(0) / (m["pop"] * m.gdppc).sum() * s.damage_sign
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


def bound_shares():
    """O4: share of units on the constraint in the constrained run, by dataset."""
    rows = []
    for s in SPECS:
        d = sd.Dataset(s.slug)
        for res in ("ir", "country"):
            try:
                ns, _ = d.get(res, ["constrained"])
            except sd.Missing:
                continue
            rows.append((s, res, 100 * _on_bound(ns.med_c), ns.real))
    names = list(dict.fromkeys(f"{s.sector.split('_')[0]}, {s.label}, {s.layer}" for s, *_ in rows))
    fig, ax = plt.subplots(figsize=(fs.COL1, 110 * fs.MM))
    fig.subplots_adjust(left=0.48, right=0.97, bottom=0.08, top=0.99)
    for s, res, share, real in rows:
        y = names.index(f"{s.sector.split('_')[0]}, {s.label}, {s.layer}")
        ax.plot(share, y + (-0.15 if res == "ir" else 0.15), "o", ms=3, mew=0.6, mec="black",
                mfc="black" if res == "ir" else "white")
    ax.set_yticks(range(len(names)), names, fontsize=6)
    ax.set_ylim(len(names) - 0.5, -0.5)
    ax.set_xlabel("Units on the bound, constrained run (%)")
    ax.set_xlim(0, max(r[2] for r in rows) * 1.1 + 1)
    ax.tick_params(axis="y", length=0)
    ax.legend(handles=[Line2D([], [], marker="o", lw=0, color="black", ms=3, label="Impact regions"),
                       Line2D([], [], marker="o", lw=0, mfc="white", mec="black", ms=3, label="Countries")],
              loc="upper center", bbox_to_anchor=(0.4, -0.06), ncol=2, fontsize=6)
    fig.subplots_adjust(bottom=0.11)
    return fig, [r[3] for r in rows], pd.DataFrame([(s.slug, res, sh) for s, res, sh, _ in rows],
                                                   columns=["slug", "resolution", "share_on_bound"])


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
        Line2D([], [], marker="D", color="black", lw=0, ms=2.8, label="Fixed by the config"),
        Line2D([], [], marker="o", color=fs.OKABE_ITO["vermillion"], lw=0.8, ms=3.2,
               label="* More than 3 SE outside the band"),
        Patch(color=fs.GREY["band"], label="Band of the unit class"),
    ]
    axes["valued"].legend(handles=handles, loc="upper left", bbox_to_anchor=(0.0, -0.32),
                          handlelength=1.6, borderaxespad=0, labelspacing=0.5)
    return fig
