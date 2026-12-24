"""Test of extract.py on made-up files laid out as on Midway.

Run with pytest, or as  python diagnostics/tests/test_extract.py WORKDIR.
Two runs with five datasets each: one by impact region (the column names of the impact region configs), one by
country fitted on means (the `_model_weighted` names), one by country fitted on every draw, whose input is gone,
so it is checked against the input of its twin on means, one by impact region fitted on every draw, whose input is
a draws folder, checked against its twin by impact region, and one by country whose input has no SSP3, as spring and
winter wheat, so its worst regions by error are those of RCP 8.5 SSP2. The projection is made from known alpha, beta and gamma,
so the emulator must match it where the noise is zero, and the tables are checked against pandas. The runs differ
in beta (clipped at 0 in the constrained one), so their emulators differ.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "extract.py"
PROBS = np.round(np.arange(0.05, 0.951, 0.05), 2)
RUNS = ("unconstrained", "constrained")
YCOL, TCOL = "adjusted_mortality_ub", "temperature_anomaly_2001_2010"
MEANS, DRAWS = "agriculture__corn_country_means__physical", "agriculture__corn_country_draws__physical"
IR, IR_DRAWS = "agriculture__corn__physical", "agriculture__corn_draws__physical"
TWIN = {DRAWS: MEANS, IR_DRAWS: IR}
NO_SSP3 = "agriculture__wheat_spring_country_means__physical"
ALPHA_SHIFT = 0.25   # the fit on every draw differs from the fit on means by this much in alpha
# base: (y column, temperature column, gamma, noise)
DATASETS = {
    IR: (YCOL, TCOL, -0.44, 0.0),
    MEANS: (YCOL + "_model_weighted", TCOL + "_model_weighted", -0.40, 1e-4),
    NO_SSP3: (YCOL + "_model_weighted", TCOL + "_model_weighted", -0.30, 1e-4),
}
# the SSPs of an input with their income growth: SSP2 and SSP3 unless said here
SSPS = {NO_SSP3: (("SSP2", 0.02), ("SSP4", 0.015))}


def beta_of(reg, run):
    return reg.b.clip(lower=0) if run == "constrained" else reg.b


def write_run_files(root, base, reg, gamma, source, ycol, tcol, alpha_shift=0.0, seed=0):
    rng = np.random.default_rng(seed)
    qs = norm.ppf(PROBS, gamma, 0.01)
    per_region = pd.DataFrame({"region": reg.region, "eta": rng.uniform(0.01, 1, 40), "rsqr1": rng.uniform(0.05, 0.99, 40)})
    for run in RUNS:
        rdir = root / "parameters" / run
        rdir.mkdir(parents=True, exist_ok=True)
        par = pd.concat([pd.DataFrame({"region": reg.region, "gamma": g, "alpha": reg.a + alpha_shift + 0.1 * (g - gamma),
                                       "beta": beta_of(reg, run), "quantile": p}) for g, p in zip(qs, PROBS)])
        for c in ("sigma11", "sigma12", "sigma22", "rho", "zeta", "rsqr2"):
            par[c] = 0.0
        par = par.merge(per_region, on="region")
        par.to_csv(rdir / f"{base}__regional_parameters.csv", index=False, float_format="%.10g")
        (rdir / f"{base}__global_results.json").write_text(json.dumps({"gamma": gamma, "gamma_se": 0.01}))
        meta = {"data": {"source": str(source), "income_is_log": False,
                         "columns": {"y": ycol, "temperature": tcol, "income": "gdppc", "weight": "pop"}}}
        (rdir / f"{base}__metadata.json").write_text(json.dumps(meta))


def make(root, base, ycol, tcol, gamma, noise, seed):
    rng = np.random.default_rng(seed)
    regions = [f"R{i:03d}" for i in range(40)]
    rows = []
    for rcp, dt in (("rcp45", 0.02), ("rcp85", 0.045)):
        for ssp, gr in SSPS.get(base, (("SSP2", 0.02), ("SSP3", 0.01))):
            for model, k in (("high", 1.2), ("low", 1.0)):
                for year in range(2010, 2100):
                    rows.append((rcp, ssp, model, year, dt * (year - 2005), k * (1 + gr) ** (year - 2010)))
    scen = pd.DataFrame(rows, columns=["rcp", "ssp", "model", "year", "T", "g"])
    reg = pd.DataFrame({"region": regions, "a": rng.normal(0, 2, 40), "b": rng.normal(0, 0.3, 40),
                        "y0": rng.uniform(1_000, 50_000, 40), "pop": rng.uniform(1e4, 1e6, 40)})
    df = scen.merge(reg, how="cross")
    df["gdppc"] = df["y0"] * df["g"]
    df[ycol] = (df["a"] * df["T"] + df["b"] * df["T"] ** 2) * df["gdppc"] ** gamma + rng.normal(0, noise, len(df))
    df[tcol] = df["T"]
    df.loc[df.sample(5, random_state=1).index, "gdppc"] = 0.0  # rows that must be left out of the fit
    cols = ["region", "year", "rcp", "ssp", "model", ycol, tcol, "gdppc", "pop"]
    inp = root / "inputs" / "agriculture" / "physical" / f"{base}.parquet"
    inp.parent.mkdir(parents=True, exist_ok=True)
    df[cols].to_parquet(inp)
    write_run_files(root, base, reg, gamma, inp, ycol, tcol, seed=seed)
    return df, reg, inp


def run_script(env, out, *args):
    r = subprocess.run([sys.executable, str(SCRIPT), "--parameters", env["FD2_PARAMETERS"], "--out", str(out), *args],
                       env=env, capture_output=True, text=True)
    print(r.stdout, r.stderr)
    return r


def check(out, run, base, spec, df, reg, alpha_shift=0.0):
    ycol, tcol, gamma, noise = spec
    run_out = out / run
    ctx = pd.read_parquet(run_out / f"{base}__context_2050_ssp2.parquet")
    want = df[(df.ssp == "SSP2") & (df.year == 2050)].groupby("region")[["pop", "gdppc"]].mean()
    got = ctx.set_index("region")[["pop", "gdppc"]].sort_index()
    assert np.allclose(got.values, want.sort_index().values), "context"
    fit = pd.read_parquet(run_out / f"{base}__fit_2080_2099.parquet")
    sub = df[(df.year >= 2080) & (df.gdppc > 0)].copy()
    assert int(fit.n_rows.sum()) == len(sub), "rows of the fit"
    key = ["region", "rcp", "ssp", "model"]
    want = sub.groupby(key)[ycol].mean().sort_index()
    assert np.allclose(fit.set_index(key).projection.sort_index(), want), "projection"
    beta = beta_of(reg, run).set_axis(reg.region)
    sub["emu"] = ((sub.a + alpha_shift) * sub["T"] + sub.region.map(beta) * sub["T"] ** 2) * sub.gdppc ** gamma
    want = sub.groupby(key).emu.mean().sort_index()
    assert np.allclose(fit.set_index(key).emulator.sort_index(), want), "emulator of the run"
    if run == "unconstrained" and alpha_shift == 0:
        err = np.abs(fit.emulator - fit.projection).max()
        tol = 1e-9 if noise == 0 else 1e-3
        assert err < tol, f"emulator off by {err}"
    glob = pd.read_parquet(run_out / f"{base}__global_means.parquet")
    d = df[df["pop"] > 0]
    want = (d.assign(yw=d[ycol] * d["pop"]).groupby(["year", "rcp", "ssp", "model"])
            .apply(lambda x: x.yw.sum() / x["pop"].sum(), include_groups=False).sort_index())
    assert np.allclose(glob.set_index(["year", "rcp", "ssp", "model"]).projection.sort_index(), want), "global"
    bins = pd.read_parquet(run_out / f"{base}__residual_bins.parquet")
    assert int(bins.n_rows.sum()) == int((df.gdppc > 0).sum()), "rows of the bins"
    if run == "unconstrained" and noise == 0 and alpha_shift == 0:
        assert bins[["q05", "q95"]].abs().max().max() < 1e-9, "residuals of an exact emulator"
    sel = pd.read_parquet(run_out / f"{base}__rows_selected.parquet")
    assert sel.groupby(["criterion", "kind"]).region.nunique().to_dict() == {
        ("error", "worst"): 3, ("eta", "worst"): 3, ("rsqr1", "best"): 3, ("rsqr1", "worst"): 3}, "selection"
    pairs = sel[["region", "criterion"]].drop_duplicates()
    assert len(sel) == sum(len(df[df.region == r]) for r in pairs.region), "rows selected"
    assert list(sel.columns) == ["region", "criterion", "kind", "year", "rcp", "ssp", "model", "projection",
                                 "temperature", "gdppc"]


def main(work):
    work = Path(work)
    made = {b: make(work, b, *v, seed=i) for i, (b, v) in enumerate(DATASETS.items())}
    # the fit on every draw: its input was a link under inputs/.../country_draws, removed since
    df_m, reg_m, _ = made[MEANS]
    gone = work / "inputs" / "agriculture" / "physical" / "country_draws" / "corn_country_draws.parquet"
    write_run_files(work, DRAWS, reg_m, DATASETS[MEANS][2], gone, YCOL, TCOL, alpha_shift=ALPHA_SHIFT, seed=7)
    # by impact region on every draw: its input is a draws folder, which the extract does not read
    df_i, reg_i, _ = made[IR]
    folder = work / "inputs" / "agriculture" / "physical" / "ir_draws" / "corn_ir_draws"
    write_run_files(work, IR_DRAWS, reg_i, DATASETS[IR][2], folder, YCOL, TCOL, alpha_shift=ALPHA_SHIFT, seed=8)
    all_bases = list(DATASETS) + [DRAWS, IR_DRAWS]
    env = dict(os.environ, FD2_INPUTS=str(work / "inputs"), FD2_PARAMETERS=str(work / "parameters"),
               SLURM_CPUS_PER_TASK="2", SLURM_MEM_PER_NODE="4000")
    out = work / "out"
    r = run_script(env, out)
    assert r.returncode == 0, r.returncode

    for run in RUNS:
        for base, (df, reg, _) in made.items():
            check(out, run, base, DATASETS[base], df, reg)
        check(out, run, DRAWS, DATASETS[MEANS], df_m, reg_m, alpha_shift=ALPHA_SHIFT)
        check(out, run, IR_DRAWS, DATASETS[IR], df_i, reg_i, alpha_shift=ALPHA_SHIFT)
        # an input without SSP3: the three worst by error are those of RCP 8.5 SSP2
        fit = pd.read_parquet(out / run / f"{NO_SSP3}__fit_2080_2099.parquet")
        lead = fit[(fit.rcp == "rcp85") & (fit.ssp == "SSP2")].groupby("region")[["projection", "emulator"]].mean()
        sel = pd.read_parquet(out / run / f"{NO_SSP3}__rows_selected.parquet")
        assert set(sel[sel.criterion == "error"].region) == set(
            (lead.projection - lead.emulator).abs().nlargest(3).index), "worst by error without SSP3"
        man = json.loads((out / run / "extract_manifest.json").read_text())
        assert man["run"] == run and not man["failed"] and len(man["datasets"]) == len(all_bases)
        assert all(d["rows_left_out_income"] >= 1 for d in man["datasets"])
        assert sorted(p.name for p in (out / run).glob("*.parquet")) == sorted(
            f"{b}__{t}.parquet" for b in all_bases for t in
            ("context_2050_ssp2", "fit_2080_2099", "global_means", "residual_bins", "rows_selected"))
        for d in man["datasets"]:
            inp = made[TWIN.get(d["base"], d["base"])][2]
            assert d["input"] == str(inp) and d["input_realpath"] == os.path.realpath(inp)
            assert d["input_of"] == TWIN.get(d["base"], d["base"])
    draws = DRAWS
    # the two runs have different emulators
    f0, f1 = (pd.read_parquet(out / r_ / f"{draws}__fit_2080_2099.parquet") for r_ in RUNS)
    assert np.abs(f0.emulator.values - f1.emulator.values).max() > 1e-6, "runs differ"

    # a metadata.json whose input is outside the inputs as written (or climbs out of them) is refused, and the
    # other datasets still finish
    pdir = work / "parameters" / "unconstrained"
    for base, src in (("agriculture__corn__physical", "/etc/hosts"),
                      (MEANS, str(work / "inputs" / ".." / "elsewhere" / "x.parquet"))):
        bad = pdir / f"{base}__metadata.json"
        m = json.loads(bad.read_text())
        m["data"]["source"] = src
        bad.write_text(json.dumps(m))
    r = run_script(env, work / "out2", "--runs", "unconstrained")
    # the two fits on every draw read the input of their twins, refused as well
    assert r.returncode == 1 and r.stdout.count("PermissionError") == 4
    man = json.loads((work / "out2" / "unconstrained" / "extract_manifest.json").read_text())
    assert len(man["failed"]) == 4 and [d["base"] for d in man["datasets"]] == [NO_SSP3]
    assert not (work / "out2" / "constrained").exists()

    # an output folder inside the release place is refused
    for place in ("inputs", "parameters"):
        r = run_script(env, work / place / "x")
        assert r.returncode == 2
    assert not (work / "inputs" / "x").exists() and not (work / "parameters" / "x").exists()

    # a dataset with a missing result file is reported under failed, the others go on
    (work / "parameters" / "constrained" / f"{draws}__global_results.json").unlink()
    r = run_script(env, work / "out3", "--runs", "constrained", "--datasets", *all_bases)
    assert r.returncode == 1
    man = json.loads((work / "out3" / "constrained" / "extract_manifest.json").read_text())
    assert [f["base"] for f in man["failed"]] == [draws] and "FileNotFoundError" in man["failed"][0]["error"]
    assert len(man["datasets"]) == len(all_bases) - 1


def test_extract(tmp_path):
    main(tmp_path)


def test_headline_scenario():
    """The fit check leads with RCP 8.5 SSP3, with SSP2 where there is no SSP3, else with the first SSP."""
    sys.path.insert(0, str(HERE.parent))
    from datasets import headline_scenario, headline_text

    assert headline_scenario({("rcp45", "SSP2"), ("rcp85", "SSP2"), ("rcp85", "SSP3")}) == ("rcp85", "SSP3")
    assert headline_scenario({("rcp45", "SSP3"), ("rcp85", "SSP2"), ("rcp85", "SSP4")}) == ("rcp85", "SSP2")
    assert headline_scenario({("rcp85", "SSP5"), ("rcp85", "SSP4")}) == ("rcp85", "SSP4")
    assert headline_text(("rcp85", "SSP2")) == "RCP 8.5, SSP2"
    try:
        headline_scenario({("rcp45", "SSP3")})
    except ValueError:
        pass
    else:
        raise AssertionError("an input without RCP 8.5 has no headline scenario")


if __name__ == "__main__":
    main(sys.argv[1])
    test_headline_scenario()
    print("all checks passed")


def test_twin_of():
    sys.path.insert(0, str(SCRIPT.parent))
    import extract

    assert extract.twin_of(DRAWS) == MEANS
    assert extract.twin_of(IR_DRAWS) == IR
    assert extract.twin_of("labor__high_risk_draws__valued") == "labor__high_risk__valued"
    assert extract.twin_of(MEANS) is None and extract.twin_of(IR) is None
