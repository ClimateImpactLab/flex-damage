"""The four figures of the guide pages, drawn once from illustrative numbers and kept as SVG files.

Run:  python figures_guide.py   (writes guide/figures/*.svg)

Every number here is made up to show the method; nothing is read from a release. The shapes follow the code of
the library: the function (alpha T + beta T^2) Y^gamma, gamma quantiles at 19 probabilities from 0.05 to 0.95 of a
normal with the fitted gamma and its standard error, the band of the unit class with a flag beyond 3 standard
errors, and the error terms rho, zeta and eta of estimation/errors.py.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, Patch
from scipy.stats import norm

import figstyle as fs

OUT = Path(__file__).resolve().parent / "guide" / "figures"
BLUE, VERM, ORANGE, GREEN = (fs.OKABE_ITO[k] for k in ("blue", "vermillion", "orange", "green"))
SKY, PURPLE = fs.OKABE_ITO["sky"], fs.OKABE_ITO["purple"]
GREY = fs.GREY["ref"]


def letter(ax, l, x=-0.16, y=1.04):
    ax.text(x, y, l, transform=ax.transAxes, fontsize=8, fontweight="bold", va="bottom")


def note(fig):
    fig.text(0.995, 0.005, "Illustrative numbers", fontsize=5.5, color=GREY, ha="right", va="bottom")


def shape_gamma():
    """(a) The response to warming at one income: alpha T + beta T^2, its turning point. (b) The role of gamma."""
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(fs.COL2, 64 * fs.MM))
    fig.subplots_adjust(left=0.08, right=0.98, bottom=0.2, top=0.88, wspace=0.32)
    T = np.linspace(0, 6, 121)
    cases = [(4.0, 1.0, BLUE, r"$\alpha > 0$, $\beta > 0$: convex"),
             (6.0, -0.6, ORANGE, r"$\alpha > 0$, $\beta < 0$: turns at 5 " + fs.DEG_C),
             (-3.0, 1.2, GREEN, r"$\alpha < 0$, $\beta > 0$: gains, then losses")]
    for a, b, col, lab in cases:
        a1.plot(T, a * T + b * T ** 2, color=col, lw=1.1, label=lab)
        tp = -a / (2 * b)
        if 0 < tp < 6:
            a1.plot(tp, a * tp + b * tp ** 2, "o", ms=3, color=col, mec="white", mew=0.5)
    a1.axhline(0, color=GREY, lw=0.5, ls=(0, (3, 2)))
    a1.set_xlim(0, 6)
    a1.set_xticks([0, 2, 4, 6])
    a1.set_xlabel("Warming above the reference period, T (" + fs.DEG_C + ")")
    a1.set_ylabel(r"$\alpha T + \beta T^2$ (outcome per $Y^{\gamma}$)")
    a1.set_title("The response to warming at a given income", loc="left", fontsize=7)
    a1.legend(loc="upper left", fontsize=6, handlelength=1.4)
    a1.text(0.03, 0.66, r"Dots: turning point $T^{*} = -\alpha / (2\beta)$", transform=a1.transAxes, fontsize=6,
            ha="left", color=GREY)
    letter(a1, "a")

    Y = np.logspace(np.log10(1_000), np.log10(100_000), 100)
    for g, col in ((-0.4, VERM), (0.0, GREY), (0.5, BLUE), (1.0, PURPLE)):
        a2.plot(Y, (Y / 10_000) ** g, color=col, lw=1.1, label=r"$\gamma$ = " + f"{g:g}")
    a2.set_xscale("log")
    a2.set_yscale("log")
    a2.set_xticks([1_000, 10_000, 100_000], ["1,000", "10,000", "100,000"])
    a2.set_yticks([0.1, 0.3, 1, 3, 10], ["0.1", "0.3", "1", "3", "10"])
    a2.minorticks_off()
    a2.axvline(10_000, color=GREY, lw=0.5, ls=(0, (3, 2)))
    a2.set_xlabel("Income per person, Y (USD)")
    a2.set_ylabel("Damage relative to Y = 10,000 USD")
    a2.set_title(r"Income scales the response by $Y^{\gamma}$", loc="left", fontsize=7)
    a2.legend(loc="upper left", fontsize=6, handlelength=1.4)
    a2.text(0.98, 0.04, r"slope on log axes = $\gamma$, the income elasticity", transform=a2.transAxes, fontsize=6,
            ha="right", color=GREY)
    letter(a2, "b")
    note(fig)
    return fig


def quantiles_band():
    """The 19 gamma quantiles of a normal, and the band of the unit class with the 3 SE flag."""
    fig, axes = plt.subplots(1, 2, figsize=(fs.COL2, 60 * fs.MM))
    fig.subplots_adjust(left=0.06, right=0.98, bottom=0.22, top=0.84, wspace=0.18)
    probs = np.linspace(0.05, 0.95, 19)
    cases = [("Monetary layer: band 0 to 1", 0.32, 0.06, (0.0, 1.0), (-0.1, 1.1)),
             ("Physical layer: band up to 0", 0.21, 0.05, (None, 0.0), (-0.25, 0.45))]
    for i, (ax, (title, g, se, (lo, hi), xl)) in enumerate(zip(axes, cases)):
        x = np.linspace(*xl, 600)
        ax.axvspan(lo if lo is not None else xl[0], hi if hi is not None else xl[1], color=fs.GREY["band"], lw=0)
        pdf = norm.pdf(x, g, se)
        ax.plot(x, pdf, color="black", lw=0.9)
        q = norm.ppf(probs, g, se)
        ax.vlines(q, 0, norm.pdf(q, g, se), color=BLUE, lw=0.6)
        ax.plot(q, np.zeros_like(q), "|", color=BLUE, ms=5, mew=0.8)
        ax.plot([g], [norm.pdf(g, g, se)], "o", ms=3, color=BLUE)
        ax.set_xlim(*xl)
        ax.set_ylim(0, pdf.max() * 1.35)
        ax.set_yticks([])
        ax.spines["left"].set_visible(False)
        ax.set_xlabel(r"$\gamma$")
        ax.set_title(title, loc="left", fontsize=7)
        if hi is not None and g > hi:
            dist = (g - hi) / se
            ax.annotate("", xy=(hi, pdf.max() * 1.12), xytext=(g, pdf.max() * 1.12),
                        arrowprops=dict(arrowstyle="<->", lw=0.6, color=VERM))
            ax.text((g + hi) / 2, pdf.max() * 1.17, f"{dist:.1f} SE outside: flagged (above 3)", color=VERM,
                    fontsize=6, ha="center")
        else:
            ax.text(g, pdf.max() * 1.12, "inside the band: distance 0, not flagged", fontsize=6, ha="center")
        letter(ax, "ab"[i], x=-0.04)
    fig.legend(handles=[Patch(color=fs.GREY["band"], label="Band of the unit class"),
                        Line2D([], [], color="black", lw=0.9, label=r"Normal with the fitted $\gamma$ and its SE"),
                        Line2D([], [], color=BLUE, lw=0.6, marker="|", ms=5,
                               label="The 19 quantiles, probabilities 0.05 to 0.95")],
               loc="upper center", ncol=3, fontsize=6.5, bbox_to_anchor=(0.5, 1.0))
    note(fig)
    return fig


def region_fit():
    """A region's fit and its error terms: the curve, zeta and eta, and rho against the global residual."""
    rng = np.random.default_rng(7)
    years = np.arange(2015, 2100)
    fig, (a1, a2, a3) = plt.subplots(1, 3, figsize=(fs.COL2, 62 * fs.MM))
    fig.subplots_adjust(left=0.07, right=0.98, bottom=0.2, top=0.86, wspace=0.42)
    alpha, beta, zeta, eta, rho = 3.0, 0.8, 0.9, 0.6, 0.7
    Ts, Es, Gs = [], [], []
    for rcp, dt, col in (("RCP 4.5", 0.018, BLUE), ("RCP 8.5", 0.042, VERM)):
        T = np.clip(dt * (years - 2010) + rng.normal(0, 0.12, len(years)), 0, None)
        g = np.convolve(rng.normal(0, 1, len(years) + 6), np.ones(7) / 7, "valid")[: len(years)] * 2.2
        u = rho * g + np.sqrt(1 - rho ** 2) * rng.normal(0, 1, len(years))
        e = (zeta * T + eta) * u
        y = alpha * T + beta * T ** 2 + e
        a1.scatter(T, y, s=2.5, color=col, alpha=0.6, lw=0, label=rcp)
        Ts.append(T); Es.append(e); Gs.append(g)
    T, E, G = np.concatenate(Ts), np.concatenate(Es), np.concatenate(Gs)
    tt = np.linspace(0, T.max(), 60)
    a1.plot(tt, alpha * tt + beta * tt ** 2, color="black", lw=1.0, label="Regional fit")
    a1.set_xlabel("Warming, T (" + fs.DEG_C + ")")
    a1.set_ylabel(r"Outcome divided by $Y^{\gamma}$")
    a1.set_title("Fit of the region", loc="left", fontsize=7)
    a1.legend(loc="upper left", fontsize=6, markerscale=2, handlelength=1.2)
    letter(a1, "a")

    a2.scatter(T, np.abs(E), s=2.5, color=GREY, alpha=0.6, lw=0)
    z_hat = float((T * np.abs(E)).sum() / (T * T).sum())
    eta_hat = float(np.std(np.abs(E) - z_hat * T, ddof=1))
    a2.plot(tt, z_hat * tt, color=ORANGE, lw=1.1, label=r"$\zeta T$, slope through 0")
    a2.fill_between(tt, z_hat * tt - eta_hat, z_hat * tt + eta_hat, color=ORANGE, alpha=0.2, lw=0,
                    label=r"$\pm\,\eta$, spread around it")
    a2.set_xlabel("Warming, T (" + fs.DEG_C + ")")
    a2.set_ylabel("Size of the residual")
    a2.set_title(r"$\zeta$ and $\eta$, the growth of the error", loc="left", fontsize=7)
    a2.legend(loc="upper left", fontsize=6, handlelength=1.2)
    a2.set_ylim(bottom=0)
    letter(a2, "b")

    r = np.corrcoef(E, G)[0, 1]
    a3.scatter(G, E, s=2.5, color=PURPLE, alpha=0.6, lw=0)
    k = np.polyfit(G, E, 1)
    gg = np.linspace(G.min(), G.max(), 10)
    a3.plot(gg, np.polyval(k, gg), color="black", lw=0.8)
    a3.axhline(0, color=GREY, lw=0.5, ls=(0, (3, 2)))
    a3.axvline(0, color=GREY, lw=0.5, ls=(0, (3, 2)))
    a3.set_xlabel("Global residual, same year and scenario")
    a3.set_ylabel("Residual of the region")
    a3.set_title(r"$\rho$: moving with the global residual", loc="left", fontsize=7)
    a3.text(0.04, 0.92, r"$\rho$ = " + f"{r:.2f}", transform=a3.transAxes, fontsize=6.5)
    letter(a3, "c")
    note(fig)
    return fig


def pipeline():
    """The steps of a run, from the inputs to the three files of each dataset."""
    fig = plt.figure(figsize=(fs.COL2, 62 * fs.MM))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 183)
    ax.set_ylim(0, 62)
    ax.axis("off")

    def box(x, y, w, h, title, body, col):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.5", lw=0.6,
                                    ec=col, fc="white"))
        ax.add_patch(FancyBboxPatch((x, y + h - 6), w, 6, boxstyle="round,pad=0,rounding_size=1.5", lw=0,
                                    fc=col, alpha=0.18))
        ax.text(x + 2, y + h - 3, title, fontsize=6.5, fontweight="bold", va="center")
        ax.text(x + 2, y + h - 8, body, fontsize=5.8, va="top", linespacing=1.35)

    def arrow(x0, y0, x1, y1):
        ax.annotate("", xy=(x1, y1), xytext=(x0, y0), arrowprops=dict(arrowstyle="-|>", lw=0.6, color=GREY,
                                                                     shrinkA=0, shrinkB=0, mutation_scale=6))

    h = 40
    y = 18
    box(2, y, 27, h, "Inputs", "Projections by\nregion, year and\nscenario (parquet):\noutcome, warming,\nincome, weight\n\nconfig (YAML)", GREY)
    box(34, y, 27, h, "1  Standardize", "Columns renamed\nto one schema,\nlog of income,\nrows without a\nfinite value left\nout", BLUE)
    box(66, y, 36, h, "2  Gamma", "Outcome (or the log of\nits absolute value) on\nlog income, fixed effects\nby sign x region x\nwarming bin, weighted,\nclustered\n\nband check of the unit\nclass; 19 quantiles", BLUE)
    box(107, y, 36, h, "3-5  Polynomials", "Global quadratic and its\nresiduals; then for each\ngamma quantile, in\nparallel: alpha, beta and\ntheir covariance by\nregion, with the\nconstraints of the run;\nerror terms rho, zeta,\neta; rsqr1, rsqr2", ORANGE)
    box(148, y, 33, h, "6  Output", "regional_parameters\n.csv (one row per\nregion and quantile)\n\nglobal_results.json\nmetadata.json\nREADME", GREEN)
    for x0, x1 in ((29, 34), (61, 66), (102, 107), (143, 148)):
        arrow(x0, y + h / 2, x1, y + h / 2)
    ax.text(2, 9, "One run per sector, subsector, layer and resolution (impact region or country), and per run "
                  "(unconstrained, constrained).", fontsize=6, color=GREY)
    return fig


def main():
    fs.use()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn in (("shape_gamma", shape_gamma), ("quantiles_band", quantiles_band), ("region_fit", region_fit),
                     ("pipeline", pipeline)):
        fig = fn()
        path = OUT / f"{name}.svg"
        fs.whole_markers(fig).savefig(path, metadata={"Creator": None, "Date": None, "Format": None, "Type": None})
        # ASCII only: Greek letters and the minus sign as XML character references
        path.write_bytes(fs.one_font(path.read_text(encoding="utf-8")).encode("ascii", "xmlcharrefreplace"))
        plt.close(fig)
        print("wrote", OUT / f"{name}.svg")


if __name__ == "__main__":
    main()
