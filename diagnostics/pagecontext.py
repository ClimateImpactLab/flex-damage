"""What a dataset page draws from, figure group by figure group, and the findings its captions state."""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache

import numpy as np

import figstyle as fs
import sitedata as sd
from figures_dataset import disp, fit_stats, headline, headline_key, headline_words, shape_values

F = fs.fmt


class Bundle(dict):
    """The namespaces of a page. A part that could not be read is kept as its Missing error and raised on use."""

    def __getitem__(self, key):
        v = super().__getitem__(key)
        if isinstance(v, sd.Missing):
            raise v
        return v


def _get(d, res, needs):
    try:
        return d.get(res, needs)[0]
    except sd.Missing as e:
        return e


@lru_cache(maxsize=None)
def bundles(slug):
    d = sd.Dataset(slug)
    b = Bundle(d=d)
    for res in sd.RESOLUTIONS:
        A = _get(d, res, ["context", "geometry"])
        C = _get(d, res, ["context", "geometry", "constrained"])
        b[f"A_{res}"], b[f"C_{res}"] = A, C
        # the curves show both runs where the constrained run is there
        b[f"K_{res}"] = A if isinstance(C, sd.Missing) else C
        b[f"F_{res}"] = _get(d, res, ["fit", "geometry"])
        b[f"B_{res}"] = _get(d, res, ["fit", "residual_bins"])
        b[f"R_{res}"] = _get(d, res, ["rows"])
    b["G_ir"] = _get(d, "ir", ["global_means"])
    return b


def avail(b, group):
    """{resolution: namespace} of a group (A, F, ...) for the fits that are there; Missing if none is."""
    out = {r: dict.get(b, f"{group}_{r}") for r in sd.RESOLUTIONS}
    out = {r: v for r, v in out.items() if v is not None and not isinstance(v, sd.Missing)}
    if not out:
        raise b[f"{group}_ir"] if isinstance(dict.get(b, f"{group}_ir"), sd.Missing) else sd.Missing(group)
    return out


def fingerprint(slug):
    """Changes when a file of the page appears or goes."""
    d = sd.Dataset(slug)
    parts = [f"{p}:{r}:{d.has(p, r)}" for p in list(sd.PARTS) + ["geometry"] for r in sd.RESOLUTIONS]
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


def _share_pop(values, ns):
    w = ns.context.set_index("region")["pop"].reindex(values.index)
    ok = values.notna() & w.notna()
    return float(w[ok & (values > 0)].sum() / w[ok].sum()) if ok.any() else np.nan


KEYS = ["D0", "D0c", "D1", "D2", "D3", "D3d", "D3i", "D2c", "D3c", "D3dc", "D3ic", "D4", "D4b", "D5", "D5d", "D5g",
        "D6", "D8a", "D10",
        "D11", "D12", "summary", "SCNnote"] + [f"{k}_{r}" for k in ("D8b", "D8cd", "D8e", "D9", "SCN")
                                                for r in sd.RESOLUTIONS]


def findings(slug):
    """The findings of the captions. A finding whose parts are missing is left empty, and so is its figure."""
    out = {k: "" for k in KEYS}
    b = bundles(slug)
    steps = [_f_lead, _f_gamma, _f_coef, _f_curves, _f_errors, _f_errors_draws, _f_constraint, _f_fit, _f_dist]
    steps += [(lambda b, o, r=r: o.update(_by_resolution(b, b["d"].spec, r))) for r in sd.RESOLUTIONS]
    for step in steps:
        try:
            step(b, out)
        except sd.Missing:
            pass
    if out["D1"] and out["D0"]:
        out["summary"] = " ".join(re.match(r"\*\*(.+?)\*\*", out[k]).group(1) for k in ("D1", "D0"))
    others = sorted({out[f"SCN_{r}"] for r in sd.RESOLUTIONS} - {"", out["SCN_ir"]})
    if out["SCN_ir"] and others:
        out["SCNnote"] = (f" This dataset has no scenario {out['SCN_ir']} by country, so its country tabs lead "
                          f"with {others[0]}.")
    return out


def _f_lead(b, out):
    d, spec = b["d"], b["d"].spec
    A = b["A_ir"]
    ctx = A.context.set_index("region").gdppc
    D2 = d.damage(A.med, 2.0, ctx) * spec.damage_sign
    out["D0"] = (f"**Two degrees of warming is a damage for {100 * _share_pop(D2, A):.0f} percent of the 2050 "
                 f"population.**")
    D1 = d.damage(A.med, 1.0, ctx).abs()
    D3 = d.damage(A.med, 3.0, ctx).abs()
    out["D12"] = (f"**Damage at 3 C is larger than at 1 C for {100 * _share_pop(D3 - D1, A):.0f} percent of the 2050 "
                  f"population.**")
    C = b["C_ir"]
    Dc = d.damage(C.med_c, 2.0, C.context.set_index("region").gdppc) * spec.damage_sign
    out["D0c"] = (f"**With the constraint, two degrees of warming is a damage for {100 * _share_pop(Dc, C):.0f} "
                  f"percent of the 2050 population.**")


def _band(gr):
    """(distance in standard errors, flag) of a gamma against the band of its class, from global_results.json."""
    band = gr.get("gamma_band") or {}
    return float(band.get("distance_se") or 0.0), bool(band.get("flag"))


def _band_words(d, flag):
    if flag:
        return f"{F(d)} standard errors outside the band of its class, flagged"
    if d > 0:
        return f"{F(d)} standard errors outside the band of its class, under the flag at 3"
    return "inside the band of its class"


def _f_gamma(b, out):
    spec = b["d"].spec
    gi, gc = b["A_ir"].global_results, b["A_country"].global_results
    if spec.fixed is not None:
        out["D1"] = f"**Gamma is fixed at {F(spec.fixed)} by the config, for every fit.**" + _draws_words(b)
        return
    if spec.unit_class == "open":
        lead = f"Gamma is {F(gi['gamma'])} by impact region and {F(gc['gamma'])} by country, in a class with no band"
    else:
        (di, fi), (dc, fc) = _band(gi), _band(gc)
        both = f"Gamma is {F(gi['gamma'])} by impact region and {F(gc['gamma'])} by country"
        if di == dc == 0:
            lead = f"{both}, inside the band of its class"
        elif di > 0 and dc > 0 and fi == fc:
            lead = (f"{both}, {F(di)} and {F(dc)} standard errors outside the band of its class, "
                    + ("flagged" if fi else "under the flag at 3"))
        else:
            lead = (f"Gamma is {F(gi['gamma'])} by impact region, {_band_words(di, fi)}, and {F(gc['gamma'])} by "
                    f"country, {_band_words(dc, fc)}")
    out["D1"] = f"**{lead}.**" + _draws_words(b)


def _draws_words(b):
    """The gamma fitted on every draw, which the fits on every draw keep beside the gamma of their fit on means."""
    said = []
    for res, where in (("ir_draws", "by impact region"), ("draws", "by country")):
        v = dict.get(b, f"A_{res}")
        if v is None or isinstance(v, sd.Missing):
            continue
        fitted = (v.global_results.get("gamma_fitted") or {}).get("gamma")
        if fitted is not None:
            said.append(f"{F(fitted)} {where}")
    if not said:
        return ""
    return (" Fits on every draw take the gamma and quantiles of their fit on means; fitted on every draw, gamma is "
            + " and ".join(said) + ".")


def _on_bound(med_c):
    return (med_c.beta.abs() < 1e-15) & (med_c.sigma22 == 0)


def _f_coef(b, out):
    for res, key in (("ir", "D2"), ("ir_draws", "D3i"), ("country", "D3"), ("draws", "D3d")):
        try:
            m = b[f"A_{res}"].med
            out[key] = (f"**alpha is above 0 in {100 * (m.alpha > 0).mean():.0f} percent of the "
                        f"{sd.UNITS[res][1]} and beta in {100 * (m.beta > 0).mean():.0f} percent.**")
            on = _on_bound(b[f"C_{res}"].med_c)
            out[key + "c"] = (f"**With the constraint, beta sits on its bound in {100 * on.mean():.0f} percent of "
                              f"the {sd.UNITS[res][1]}.**")
        except sd.Missing:
            pass


def _f_curves(b, out):
    d, spec = b["d"], b["d"].spec
    A, K = b["A_ir"], b["K_ir"]
    samples = d.samples(K)
    changed = 0
    if hasattr(K, "med_c"):
        changed = sum(1 for _, c in samples if c in K.med_c.index and
                      not np.isclose(K.med_c.loc[c, "beta"], K.med.loc[c, "beta"]))
        out["D4"] = (f"**Constraining beta changes the curve of {changed} of the {len(samples)} sample regions.**"
                     if changed else f"**Constraining beta leaves the curves of the {len(samples)} sample regions as "
                                     f"they are.**")
    else:
        out["D4"] = f"**Curves of {len(samples)} sample regions, unconstrained run.**"
    m = A.med.join(A.context.set_index("region")[["pop", "gdppc"]], how="inner")
    D4 = disp(spec, (m.alpha * 4 + m.beta * 16) * m.gdppc ** m.gamma)
    w = m["pop"] / m["pop"].sum()
    o = np.argsort(D4.to_numpy())
    cw = np.cumsum(w.to_numpy()[o])
    q = lambda p: D4.to_numpy()[o][min(np.searchsorted(cw, p), len(o) - 1)]
    out["D4b"] = (f"**At 4 C the population-weighted median region has {F(q(0.5))} {spec.display_unit}, and the middle "
                  f"90 percent spans {F(q(0.05))} to {F(q(0.95))}.**")


def _f_errors(b, out):
    spec, A = b["d"].spec, b["A_ir"]
    out["D5"] = (f"**Regional fits explain a median {100 * A.med.rsqr1.median():.0f} percent of the variance, and their "
                 f"residuals move with the global residual (median rho {A.med.rho.median():.2f}).**")
    g = b["G_ir"].global_means.copy()
    gam = b["G_ir"].global_results["gamma"]
    g["norm"] = g.projection / g.gdppc ** gam
    X = np.column_stack([np.ones(len(g)), g.temperature, g.temperature ** 2])
    coef, *_ = np.linalg.lstsq(X, g.norm.to_numpy(), rcond=None)
    g["res"] = disp(spec, (g.norm - X @ coef) * g.gdppc ** gam)
    yr = g.groupby("year").res.mean()
    slope = np.polyfit(yr.index.to_numpy(dtype=float), yr.to_numpy(), 1)[0] * 10
    out["D5g"] = (f"**Residuals of the global fit drift by {F(slope)} per decade on average, against a spread of "
                  f"{F(g.res.std())} across years and scenarios, in {spec.display_unit}.**")


def _f_errors_draws(b, out):
    pairs = sd.error_pairs(b["d"].spec.slug)
    words = []
    for term in ("zeta", "eta"):
        x, y = pairs[f"{term}_means"], pairs[f"{term}_draws"]
        ok = (x > 0) & (y > 0)
        r = float(np.median(y[ok] / x[ok]))
        words.append(f"{term} {F(r)} times")
    out["D5d"] = (f"**Fitted on every draw, the median region has {words[0]} and {words[1]} the value fitted on "
                  f"means.**")


def _f_constraint(b, out):
    d, spec, C = b["d"], b["d"].spec, b["C_ir"]
    on = _on_bound(C.med_c)
    ch = disp(spec, d.damage(C.med_c, 2.0, C.context.set_index("region").gdppc)
              - d.damage(C.med, 2.0, C.context.set_index("region").gdppc))
    out["D6"] = (f"**Constraining beta puts {100 * on.mean():.0f} percent of the impact regions on the bound and moves "
                 f"damage at +2 C by up to {F(np.nanquantile(ch.abs(), 0.99))} {spec.display_unit} (99th percentile).**")


def _f_fit(b, out):
    spec = b["d"].spec
    st = fit_stats(b["F_ir"].fit, spec)
    out["D8a"] = (f"**Across the {len(st)} scenarios the correlation of emulator and projection by impact region ranges "
                  f"from {F(st['corr'].min())} to {F(st['corr'].max())}.**")


def _f_dist(b, out):
    d, spec, A = b["d"], b["d"].spec, b["A_ir"]
    out["D10"] = (f"**Half the impact regions have alpha above {F(disp(spec, A.med.alpha.median()))} and rsqr1 above "
                  f"{A.med.rsqr1.median():.2f}.**")
    tp, s2, s4 = shape_values(d, A)
    out["D11"] = (f"**{100 * ((tp >= 0) & (tp <= 6)).mean():.0f} percent of impact regions turn between 0 and 6 C, "
                  f"{100 * (tp.isna()).mean():.0f} percent have beta of 0, the rest turn outside.**")


def _by_resolution(b, spec, res):
    """Findings of D8 (b) to (e) and D9, which have one tab per resolution. Keys end in _ir, _country, _draws."""
    unit1, units = sd.UNITS[res]
    out = {}
    fit = b[f"F_{res}"].fit
    h = headline(fit)
    lead = headline_key(fit)
    out["SCN"] = headline_words(fit)
    out["D8b"] = (f"**In {out['SCN']}, 2080 to 2099, the emulator and the projection agree in sign in "
                  f"{100 * (np.sign(h.emulator) == np.sign(h.projection)).mean():.1f} percent of {units}.**")
    bins = b[f"B_{res}"].residual_bins.sort_values("bin")
    w0, w1 = bins.q95.iloc[1] - bins.q05.iloc[1], bins.q95.iloc[-1] - bins.q05.iloc[-1]
    out["D8cd"] = (f"**Residuals spread {'more' if w1 > w0 else 'less'} as warming grows: the 90 percent range is "
                   f"{F(disp(spec, bins.q95.iloc[1] - bins.q05.iloc[1]))} near 0.4 C and "
                   f"{F(disp(spec, bins.q95.iloc[-1] - bins.q05.iloc[-1]))} at the warmest bin.**")
    st = fit_stats(fit, spec)
    st2 = st[~((st.rcp == lead[0]) & (st.ssp == lead[1]))]
    worst = st2.loc[st2.rmse.idxmax()]
    out["D8e"] = (f"**Among the other scenarios the difference is largest in RCP {worst.rcp[3]}.{worst.rcp[4]} "
                  f"{worst.ssp} {worst.model}, RMSE {F(worst.rmse)}.**")
    rows = b[f"R_{res}"].rows
    worst_r = rows[(rows.criterion == "rsqr1") & (rows.kind == "worst")].region.unique()
    out["D9"] = (f"**Among the {units}, the three worst fits by rsqr1 have rsqr1 of "
                 f"{F(b[f'R_{res}'].med.loc[worst_r].rsqr1.max())} or less.**")
    return {f"{k}_{res}": v for k, v in out.items()}
