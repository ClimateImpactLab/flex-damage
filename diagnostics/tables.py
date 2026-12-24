"""Tables of the diagnostics pages as markdown strings."""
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
            ["5th to 95th of the 19 quantiles", *both(lambda x: f"all {F(_q(x)[0])}" if _q(x)[0] == _q(x)[1]
                                                       else f"{F(_q(x)[0])} to {F(_q(x)[1])}")],
            ["band of the unit class", *both(lambda x: _band(x.get("gamma_band")))],
            ["distance outside the band (SE)", *both(lambda x: F((x.get("gamma_band") or {}).get("distance_se") or 0.0))],
            ["flag (more than 3 SE outside)", *both(lambda x: "yes" if (x.get("gamma_band") or {}).get("flag") else "no")],
            ["R2 of the gamma regression", *both(lambda x: F(x.get("r_squared")))],
            ["rows of the gamma regression", *both(lambda x: f"{x.get('n_obs', 0):,}")],
            ["groups of the fixed effect", *both(lambda x: f"{x.get('n_fe_groups', 0):,}")]]
    if any(x.get("gamma_fitted") for x in g.values()):
        fit = lambda key: (lambda x: F((x.get("gamma_fitted") or {}).get(key)) if x.get("gamma_fitted") else "")
        rows.insert(1, ["gamma_fitted: gamma fitted on the rows of this fit, beside the one in the files",
                        *both(fit("gamma"))])
        rows.insert(2, ["gamma_fitted: its clustered standard error", *both(fit("gamma_se"))])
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


def _link(slug):
    from datasets import BY_SLUG
    return f"[{BY_SLUG[slug].title}]({slug}.md)"


def t_draws(table):
    """Gamma fitted on means and on every draw, by dataset and fit, and whether the fit on every draw holds the gamma
    and the quantiles of the fit on means."""
    rows = []
    for _, r in table.iterrows():
        holds = "yes" if r.same_gamma and r.same_quantiles else ("gamma only" if r.same_gamma else "no")
        rows.append([_link(r.slug), "regions" if r.resolution == "ir" else "countries",
                     F(r.gamma_means) + (" (fixed at " + F(r.gamma_files) + ")" if r.config_fixed else ""),
                     F(r.se_means), F(r.gamma_draws), F(r.se_draws), F(r.gamma_draws - r.gamma_means), holds])
    return md(["Dataset", "Fit", "Gamma fitted on means", "SE", "Gamma fitted on every draw", "SE", "Difference",
               "Files on every draw hold the gamma and quantiles on means"], rows,
              ["l", "l", "r", "r", "r", "r", "r", "c"])


def _name(text):
    """A dataset name that stays on one line in a table (the docs style sets .fd-name to nowrap)."""
    return f'<span class="fd-name">{text}</span>'


def t_sources(fits):
    """Gamma fitted on the outcome and on each source of its deviation, with its clustered standard error."""
    from figures_overview import FIT_STYLE, SHORT_NAME
    rows = []
    for n in dict.fromkeys(fits.dataset):
        p = fits[fits.dataset == n].set_index("fitted_on")
        cells = [f"{F(p.loc[k, 'gamma'])} ({F(p.loc[k, 'se'])})" if k in p.index else "" for k in FIT_STYLE]
        rows.append([_name(SHORT_NAME.get(n, n))] + cells)
    return md(["Dataset"] + [v[0] for v in FIT_STYLE.values()], rows)


def t_errors(table):
    """Median over the regions of zeta and eta fitted on every draw over those fitted on means."""
    rows = []
    for slug in dict.fromkeys(table.slug):
        z = table[(table.slug == slug) & (table.term == "zeta")].iloc[0]
        e = table[(table.slug == slug) & (table.term == "eta")].iloc[0]
        rows.append([_link(slug), f"{z.regions:,}", F(z["median"]), f"{F(z.q25)} to {F(z.q75)}", F(e["median"]),
                     f"{F(e.q25)} to {F(e.q75)}"])
    return md(["Dataset", "Regions", "zeta, median ratio", "zeta, 25 to 75%", "eta, median ratio", "eta, 25 to 75%"],
              rows)


SPEC_ROWS = [   # step, resolution, input; specs not listed go to the row of the other steps
    ("ir_means", "Fit", "Impact region", "Means"), ("country_means", "Fit", "Country", "Means"),
    ("country_draws", "Fit", "Country", "Every draw"), ("ir_draws", "Fit", "Impact region", "Every draw"),
    ("build", "Build of draws folders", "Impact region", "Every draw"),
    ("build_country", "Build of country tables", "Country", "Every draw"),
    ("build_means", "Build of tables on means", "Impact region, country", "Means"),
    ("other", "Checksums and other steps", "", ""),
]
FIT_SPECS = {k: (res, inp) for k, step, res, inp in SPEC_ROWS if step == "Fit"}


def spec_of(table):
    """The row of Table 1 of each attempt."""
    s = table.spec.astype(str)
    return s.where(s.isin([k for k, *_ in SPEC_ROWS]), "other")


def _duration(seconds):
    """A time a reader takes in at once: 44 s, 29 min, 5 h 13 min."""
    if not np.isfinite(seconds):
        return ""
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    h, m = divmod(round(s / 60), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def _span(values, fmt="{:g}"):
    v = sorted(set(values))
    return fmt.format(v[0]) if len(v) == 1 else f"{fmt.format(v[0])} to {fmt.format(v[-1])}"


def _gb(x):
    return f"{x:,.1f}" if np.isfinite(x) else ""


def launch_of(table):
    """The number of the launch of each Slurm job, 1 for the first launch of the workflow."""
    if "launch" not in table:
        return pd.Series(1, index=table.index)
    first = pd.to_datetime(table.start, errors="coerce").groupby(table.launch).min().sort_values()
    return table.launch.map({k: i + 1 for i, k in enumerate(first.index)})


def t_res_launches(table):
    """The launches of the workflow: when their Slurm jobs ran, how many, their IDs and core hours."""
    t = table.assign(n=launch_of(table), _s=pd.to_datetime(table.start), _e=pd.to_datetime(table.end))
    rows = []
    for n, s in t.groupby("n"):
        ids = s.job_id.astype(int)
        fits = int(s.spec.isin(FIT_SPECS).sum())
        rows.append([str(n), s._s.min().strftime("%Y-%m-%d %H:%M"), s._e.max().strftime("%Y-%m-%d %H:%M"),
                     f"{len(s):,}", f"{fits:,}", f"{ids.min()} to {ids.max()}", f"{s.core_hours.sum():,.0f}"])
    return md(["Launch", "First job started", "Last job ended", "Slurm jobs", "Fits", "Slurm job IDs", "Core hours"],
              rows, align=["l", "l", "l", "r", "r", "l", "r"])


def t_res_spec(table):
    """Table 1: the Slurm jobs of the run by specification, with a total row. Also the table of the appendix of
    the paper."""
    t = table.assign(row=spec_of(table))
    rows = []
    for key, step, res, inp in SPEC_ROWS:
        s = t[t.row == key]
        if s.empty:
            continue
        rows.append([step, res, inp, ", ".join(sorted(set(s.partition.astype(str)))), _span(s.cpus.astype(int)),
                     _span(s.mem_gb.astype(float).round(1)), f"{len(s):,}", _duration(s.elapsed_s.median()),
                     _duration(s.elapsed_s.max()), f"{s.core_hours.sum():,.0f}", _gb(s.peak_gb.max())])
    rows.append(["**Total**", "", "", "", "", "", f"**{len(t):,}**", "", _duration(t.elapsed_s.max()),
                 f"**{t.core_hours.sum():,.0f}**", _gb(t.peak_gb.max())])
    return md(["Step", "Resolution", "Input", "Partition", "CPUs per job", "Memory per job (GB)", "Jobs",
               "Median wall time", "Longest wall time", "Core hours", "Peak memory (GB)"], rows,
              align=["l", "l", "l", "l", "r", "r", "r", "r", "r", "r", "r"])


def fits_table(table):
    """One row per fit and launch: the launch, its Slurm job (the last attempt), dataset, run, resolution, input,
    partition, CPUs, and the wall time, core hours and peak memory of its attempts."""
    from datasets import BY_SLUG, SPECS
    f = table.assign(launch_n=launch_of(table))
    f = f[f.spec.isin(FIT_SPECS)].sort_values("attempt")
    if f.empty:
        raise sd.Missing("the resources of the fits")
    g = f.groupby(["launch_n", "spec", "slug", "run"], sort=False).agg(
        job_id=("job_id", "last"), partition=("partition", "last"), cpus=("cpus", "last"),
        wall_s=("elapsed_s", "sum"), core_hours=("core_hours", "sum"), peak_gb=("peak_gb", "max")).reset_index()
    order = {s.slug: i for i, s in enumerate(SPECS)}
    spec_order = {k: i for i, k in enumerate(FIT_SPECS)}
    g = g.assign(_d=g.slug.map(order), _s=g.spec.map(spec_order), _r=(g.run != "unconstrained").astype(int))
    g = g.sort_values(["launch_n", "_s", "_d", "_r"]).drop(columns=["_d", "_s", "_r"])
    return pd.DataFrame({
        "launch": g.launch_n.astype(int), "job_id": g.job_id.astype(int),
        "dataset": g.slug.map(lambda s: BY_SLUG[s].title if s in BY_SLUG else s),
        "slug": g.slug, "run": g.run, "resolution": g.spec.map(lambda k: FIT_SPECS[k][0]),
        "input": g.spec.map(lambda k: FIT_SPECS[k][1]), "partition": g.partition, "cpus": g.cpus.astype(int),
        "wall_time_s": g.wall_s.astype(int), "core_hours": g.core_hours.round(3), "peak_memory_gb": g.peak_gb.round(2)})


def t_res_fits(fits):
    """Table 2: one row per fit."""
    rows = [[str(r.launch), str(r.job_id), _name(r.dataset), r.run, r.resolution, r.input, r.partition, str(r.cpus),
             _duration(r.wall_time_s), F(r.core_hours), _gb(r.peak_memory_gb)] for r in fits.itertuples()]
    return md(["Launch", "Slurm job", "Dataset", "Run", "Resolution", "Input", "Partition", "CPUs", "Wall time",
               "Core hours", "Peak memory (GB)"], rows, align=["l", "l", "l", "l", "l", "l", "l", "r", "r", "r", "r"])


def t_res_storage(table):
    """Table 3: the data the run wrote and kept, by product, with a total row."""
    rows = [[r["product"], f"{int(r['files']):,}", F(r["bytes"] / 1e9), r["where"]] for _, r in table.iterrows()]
    rows.append(["**Total**", f"**{int(table.files.sum()):,}**", f"**{F(table.bytes.sum() / 1e9)}**", ""])
    return md(["Product", "Files", "Size (GB)", "Where"], rows, align=["l", "r", "r", "l"])
