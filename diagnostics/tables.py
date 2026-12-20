"""Tables T1 to T6 as markdown strings."""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

import figstyle as fs
import sitedata as sd
from figures_dataset import disp, fit_stats, headline, scenario_label

F = fs.fmt


def md(header, rows, align=None):
    align = align or ["l"] + ["r"] * (len(header) - 1)
    sep = "|" + "|".join({"l": ":---", "r": "---:", "c": ":---:"}[a] for a in align) + "|"
    out = ["| " + " | ".join(header) + " |", sep]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _q(gr):
    q = gr.get("gamma_quantiles") or [gr["gamma"]] * 19
    return q[0], q[-1]


def t2_gamma(nss, fixed):
    keys = []
    g = {r: ns.global_results for r, ns in nss.items()}
    def both(fn):
        return [fn(g[r]) for r in nss]
    rows = [["gamma", *both(lambda x: F(x["gamma"]))],
            ["standard error (two-way clustered, used for the quantiles)", *both(lambda x: F(x["gamma_se"]))],
            ["standard error, equal variance", *both(lambda x: F(x.get("gamma_se_iid")))],
            ["standard error, heteroskedasticity robust", *both(lambda x: F(x.get("gamma_se_hc1")))],
            ["5th to 95th of the 19 quantiles", *both(lambda x: "fixed" if fixed else f"{F(_q(x)[0])} to {F(_q(x)[1])}")],
            ["band of the unit class", *both(lambda x: _band(x.get("gamma_band")))],
            ["distance outside the band (SE)", *both(lambda x: F((x.get("gamma_band") or {}).get("distance_se") or 0.0))],
            ["flag (more than 3 SE outside)", *both(lambda x: "yes" if (x.get("gamma_band") or {}).get("flag") else "no")],
            ["gamma with the 1986 to 2005 temperature", *both(lambda x: F((x.get("gamma_comparison") or {}).get("gamma")))],
            ["R2 of the gamma regression", *both(lambda x: F(x.get("r_squared")))],
            ["rows of the gamma regression", *both(lambda x: f"{x.get('n_obs', 0):,}")],
            ["groups of the fixed effect", *both(lambda x: f"{x.get('n_fe_groups', 0):,}")]]
    if fixed:
        rows.insert(1, ["gamma fitted, beside the fixed one", *both(lambda x: F((x.get("gamma_fitted") or {}).get("gamma")))])
    return md(["Key of global_results.json", *[sd.RES_TEXT[r] for r in nss]], rows)


def _band(b):
    if not b:
        return "none"
    lo, hi = b.get("lower"), b.get("upper")
    if lo is None and hi is None:
        return f"{b.get('class')}: none"
    return f"{b.get('class')}: {'' if lo is None else F(lo)} to {'' if hi is None else F(hi)}".replace(": to", ": below")


def _sha(path, cache={}):
    if path not in cache:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(1 << 20), b""):
                h.update(blk)
        cache[path] = h.hexdigest()
    return cache[path]


def t2_files(d, nss):
    rows = []
    for r, ns in nss.items():
        m = ns.metadata
        data, est, st = m.get("data", {}), m.get("estimation", {}), m.get("output_stats", {})
        cols = data.get("columns", {})
        res = sd.RES_TEXT[r]
        rows += [[res, "temperature column and reference period",
                  f"`{cols.get('temperature')}`, {'-'.join(map(str, data.get('temperature_reference_period', [])))}"],
                 [res, "income and weight", f"`{cols.get('income')}` in levels, weight `{cols.get('weight')}`"],
                 [res, "gamma estimated on", f"{est.get('gamma_dependent')}, class {est.get('gamma_bounds_class')}"],
                 [res, "regions and rows", f"{st.get('n_regions', 0):,} regions, {st.get('n_rows', 0):,} rows"],
                 [res, "package version, generated", f"{m.get('flexdamage_version')}, {m.get('generated_at', '')[:10]}"]]
        for p in d.files("parameters", r):
            rows.append([res, f"`{p.name}`", f"{p.stat().st_size:,} bytes, sha256 `{_sha(str(p))[:16]}...`"])
    return md(["Fit", "Item", "Value"], rows, ["l", "l", "l"])


def t3(d, nss):
    spec = d.spec
    rows = []
    for r, ns in nss.items():
        med = ns.med
        for col, scaled in (("alpha", True), ("beta", True), ("rho", False), ("zeta", True), ("eta", True),
                            ("rsqr1", False), ("rsqr2", False)):
            v = (disp(spec, med[col]) if scaled else med[col]).astype(float).dropna()
            rows.append([sd.RES_TEXT[r], col, F(v.mean()), F(v.median()), F(v.std()),
                         F(v.quantile(0.05)), F(v.quantile(0.95)), f"{len(v):,}"])
        if hasattr(ns, "context"):
            y = ns.context.set_index("region").gdppc.reindex(med.index)
            D3 = (med.alpha * 3 + med.beta * 9) * y ** med.gamma
            eta_d = med.eta * y ** med.gamma
            mv = 1 - np.nansum(eta_d ** 2) / np.nansum(D3 ** 2)
            rows.append([sd.RES_TEXT[r], "modelled variance at +3 C", F(mv), "", "", "",
                         "", ""])
    return md(["Fit", "Parameter", "Mean", "Median", "SD", "5th", "95th", "n"], rows,
              ["l", "l", "r", "r", "r", "r", "r", "r"])


def t4(ns):
    mc = ns.med_c
    on = (mc.beta.abs() < 1e-15) & (mc.sigma22 == 0)
    c = pd.DataFrame({"country": [i.split(".")[0] for i in mc.index], "on": on.to_numpy()})
    g = c.groupby("country").on.agg(["size", "sum"])
    g["share"] = g["sum"] / g["size"]
    g = g[g["size"] >= 5].sort_values(["share", "size"], ascending=False).head(20)
    rows = [[k, f"{int(r['size']):,}", f"{int(r['sum']):,}", f"{100 * r.share:.0f}%"] for k, r in g.iterrows()]
    return md(["Country", "Impact regions", "On the bound", "Share"], rows)


def t5(d, ns_rows, ns_fit):
    spec = d.spec
    med = ns_rows.med
    sel = ns_rows.rows[["region", "criterion", "kind"]].drop_duplicates()
    rows = []
    for _, s in sel[sel.criterion == "rsqr1"].iterrows():
        m = med.loc[s.region]
        rows.append([s.region, f"{s.kind} by rsqr1", F(disp(spec, m.alpha)), F(disp(spec, m.beta)), F(disp(spec, m.eta)),
                     F(m.rsqr1)])
    a = md(["Region", "Which", "alpha", "beta", "eta", "rsqr1"], rows)
    h = headline(ns_fit.fit)
    h["res"] = h.projection - h.emulator
    best, worst = h.res.abs().nsmallest(5).index, h.res.abs().nlargest(5).index
    rows = [[i, k, F(disp(spec, h.loc[i, "projection"])), F(disp(spec, h.loc[i, "emulator"])), F(disp(spec, h.loc[i, "res"]))]
            for k, idx in (("best", best), ("worst", worst)) for i in idx]
    b = md(["Region", "Fit", "Projection", "Emulator", "Projection minus emulator"], rows)
    return a, b


def t6(d, nss):
    rows = []
    for r, ns in nss.items():
        st = fit_stats(ns.fit, d.spec)
        for _, s in st.iterrows():
            rows.append([sd.RES_TEXT[r], scenario_label(s.rcp, s.ssp, s.model),
                         f"{s.n:,}", F(s["corr"]), F(s.rmse), f"{s.sign:.1f}%"])
    return md(["Fit", "Scenario", "n", "Correlation", "RMSE", "Sign agreement"], rows,
              ["l", "l", "r", "r", "r", "r"])


def t1(gam):
    from datasets import BY_SLUG
    rows = []
    for _, r in gam.iterrows():
        s = BY_SLUG[r.slug]
        link = f"[{s.title}]({r.slug}.md)"
        rows.append([link, "regions" if r.resolution == "ir" else "countries", r.unit_class,
                     "fixed " + F(r.gamma) if r.fixed else F(r.gamma), F(r.gamma_se),
                     "fixed" if r.fixed else f"{F(r.q05)} to {F(r.q95)}", F(r.distance_se), "yes" if r.flag else "",
                     f"{r.n_regions:,}", F(r.get("share_on_bound", np.nan)), F(r.r_squared)])
    return md(["Dataset", "Fit", "Class", "Gamma", "SE", "5 to 95%", "Outside (SE)", "Flag", "Units", "On the bound",
               "R2"], rows, ["l", "l", "l", "r", "r", "r", "r", "c", "r", "r", "r"])
