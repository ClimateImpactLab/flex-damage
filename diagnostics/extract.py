#!/usr/bin/env python
"""Stage A of the docs site: what the pages need from the inputs, for every dataset of the release.

For each run (unconstrained, constrained) and each dataset base (for example agriculture__corn__physical,
agriculture__corn_country_means__physical or agriculture__corn_country_draws__physical) it reads the result files of
the run, finds the input and its columns in the dataset's metadata.json, and writes five small tables:

  <base>__context_2050_ssp2.parquet   region, population and GDP per person in 2050 under SSP2, the mean of the
                                      income models (and of the RCPs, which share them), for the lead map, the curves
                                      and the weights of the aggregates
  <base>__fit_2080_2099.parquet       by region, RCP, SSP and income model, the means over 2080 to 2099 of the
                                      projection, of the emulator at the median gamma quantile, of the temperature,
                                      of GDP per person and of population, with the number of rows
  <base>__global_means.parquet        by year, RCP, SSP and income model, the population weighted means of the
                                      projection, of the temperature and of GDP per person, and the population
  <base>__residual_bins.parquet       projection minus emulator over every row, by bin of 0.25 C: the 5th, 25th, 50th,
                                      75th and 95th percentiles and the number of rows
  <base>__rows_selected.parquet       every row of the 3 best and 3 worst regions by rsqr1, the 3 worst by eta at
                                      their 2050 income and the 3 worst by error in the headline scenario (12 regions)

in OUT/<run>/, and one manifest per run, extract_manifest.json, with the inputs read (as written in metadata.json and
resolved), their sizes and modification times, the rows of each table, the sha256 of each file written and the time
taken. The result files are not copied: they are brought to the Mac with rsync as they are.

A dataset fitted on every draw has no table of its rows to read: by country (<name>_country_draws) its tables were
removed when the release was closed, and by impact region (<name>_draws) its input is a draws folder, which lists the
leaves of the projection. So it is checked against the input of its twin fitted on means, in the same run
(<name>_country_means, or <name> by impact region): the projection averaged over the draws, with the twin's columns.
The manifest says so (input_of).

It reads only under INPUTS and PARAMETERS, writes only to OUT, and refuses a metadata.json whose input is not under
INPUTS as written (checked as written, not resolved). The emulator is (alpha T + beta T^2) Y^gamma with the row of quantile 0.5, as the files store it, rows with
GDP per person not above 0 left out (and counted).

Usage: extract.py --parameters ROOT --out DIR [--runs unconstrained constrained] [--datasets BASE ...]
Without --datasets, every <base>__metadata.json found in the run folder is used.
Exit: 0 done, 1 a dataset failed (the others are still written), 2 usage or a path outside the allowed places.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

INPUTS = os.environ.get("FD2_INPUTS", "/project/cil/gcp/flex_damage_funcs/v2.1.0/inputs")
PARAMETERS = os.environ.get("FD2_PARAMETERS", "/project/cil/gcp/flex_damage_funcs/v2.1.0/parameters")
RUNS = ("unconstrained", "constrained")
DRAWS = re.compile(r"^(?P<name>.+)_country_draws__(?P<layer>[a-z]+)$")
IR_DRAWS = re.compile(r"^(?P<name>.+)_draws__(?P<layer>[a-z]+)$")


def twin_of(base):
    """The dataset fitted on means whose input a dataset fitted on every draw is checked against, or None."""
    m = DRAWS.match(base)
    if m:
        return f"{m['name']}_country_means__{m['layer']}"
    m = IR_DRAWS.match(base)
    if m:
        return f"{m['name']}__{m['layer']}"
    return None
YEARS_FIT = (2080, 2099)
YEAR_CONTEXT = 2050


def inside(path, root):
    return Path(path).resolve().is_relative_to(Path(root).resolve())


def listed_under(path, root):
    """The path as written, made lexical (no links followed), is absolute and under root."""
    if not os.path.isabs(path):
        return None
    norm = os.path.normpath(path)
    root = os.path.normpath(root)
    return norm if norm == root or norm.startswith(root.rstrip(os.sep) + os.sep) else None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def connect():
    import duckdb

    con = duckdb.connect()
    cpus = int(os.environ.get("SLURM_CPUS_PER_TASK", "2"))
    mem_mb = int(os.environ.get("SLURM_MEM_PER_NODE", "8000"))
    con.execute(f"SET threads = {cpus}")
    con.execute(f"SET memory_limit = '{int(mem_mb * 0.8)}MB'")
    tmp = os.environ.get("TMPDIR")
    if tmp:
        con.execute(f"SET temp_directory = '{tmp}/duckdb_extract'")
    con.execute("SET preserve_insertion_order = false")
    return con, {"threads": cpus, "memory_limit_mb": int(mem_mb * 0.8)}


def q(name):
    """Quote a column name for SQL."""
    return '"' + name.replace('"', '""') + '"'


def extract(con, run_dir, out, base):
    meta_path = run_dir / f"{base}__metadata.json"
    csv_path = run_dir / f"{base}__regional_parameters.csv"
    gr_path = run_dir / f"{base}__global_results.json"
    for p in (meta_path, csv_path, gr_path):
        if not p.exists():
            raise FileNotFoundError(p)
    meta = json.loads(meta_path.read_text())
    twin = twin_of(base)
    if twin:   # the fit on every draw is checked against the input of its twin fitted on means
        meta = json.loads((run_dir / f"{twin}__metadata.json").read_text())
    data = meta["data"]
    written, cols = data["source"], data["columns"]
    source = listed_under(written, INPUTS)
    if source is None:
        raise PermissionError(f"input outside {INPUTS}: {written}")
    y, t, inc, w = (q(cols[k]) for k in ("y", "temperature", "income", "weight"))
    if data.get("income_is_log"):
        raise ValueError("income_is_log is true, which this extract does not handle")

    rec = {"base": base, "input": written, "input_realpath": os.path.realpath(source),
           "input_bytes": os.path.getsize(source),
           "input_mtime": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(source))),
           "columns": cols, "input_of": twin or base, "result_files": {}}
    for p in (meta_path, csv_path, gr_path):
        rec["result_files"][p.name] = {"bytes": p.stat().st_size, "sha256": sha256(p)}

    con.execute(f"CREATE OR REPLACE VIEW inp AS SELECT * FROM read_parquet('{source}')")
    names = {r[0] for r in con.execute("DESCRIBE inp").fetchall()}
    need = {cols[k] for k in ("y", "temperature", "income", "weight")} | {"region", "year", "rcp", "ssp", "model"}
    missing = sorted(need - names)
    if missing:
        raise KeyError(f"input lacks {missing}")

    # the median row of each region: the quantile column where the file has it, else the gamma of global_results
    con.execute(f"CREATE OR REPLACE VIEW par AS SELECT * FROM read_csv_auto('{csv_path}', header = true)")
    pcols = {r[0] for r in con.execute("DESCRIBE par").fetchall()}
    if "quantile" in pcols:
        where = "abs(quantile - 0.5) < 1e-9"
    else:
        g = json.loads(gr_path.read_text())["gamma"]
        where = f"abs(gamma - {g!r}) = (SELECT min(abs(gamma - {g!r})) FROM par)"
    con.execute(f"CREATE OR REPLACE TEMP TABLE med AS SELECT region, gamma, alpha, beta, eta, rsqr1 FROM par WHERE {where}")
    n_med, n_reg = con.execute("SELECT count(*), count(DISTINCT region) FROM med").fetchone()
    if n_med != n_reg:
        raise ValueError(f"{n_med} median rows for {n_reg} regions")
    rec["median_rows"] = n_med

    tables = {
        "context_2050_ssp2": f"""
            SELECT region, avg({w}) AS pop, avg({inc}) AS gdppc, count(DISTINCT model) AS n_models,
                   count(DISTINCT rcp) AS n_rcps
            FROM inp WHERE upper(ssp) = 'SSP2' AND year = {YEAR_CONTEXT}
            GROUP BY region ORDER BY region""",
        "fit_2080_2099": f"""
            SELECT i.region, i.rcp, i.ssp, i.model, count(*) AS n_rows,
                   avg(i.{y}) AS projection,
                   avg((m.alpha * i.{t} + m.beta * i.{t} * i.{t}) * pow(i.{inc}, m.gamma)) AS emulator,
                   avg(i.{t}) AS temperature, avg(i.{inc}) AS gdppc, avg(i.{w}) AS pop
            FROM inp i JOIN med m USING (region)
            WHERE i.year BETWEEN {YEARS_FIT[0]} AND {YEARS_FIT[1]} AND i.{inc} > 0
            GROUP BY i.region, i.rcp, i.ssp, i.model ORDER BY 1, 2, 3, 4""",
        "global_means": f"""
            SELECT year, rcp, ssp, model, sum({w}) AS pop,
                   sum({y} * {w}) / sum({w}) AS projection,
                   sum({t} * {w}) / sum({w}) AS temperature,
                   sum({inc} * {w}) / sum({w}) AS gdppc, count(*) AS n_rows
            FROM inp WHERE {w} > 0 GROUP BY year, rcp, ssp, model ORDER BY 1, 2, 3, 4""",
    }
    rec["rows_left_out_income"] = con.execute(
        f"SELECT count(*) FROM inp WHERE year BETWEEN {YEARS_FIT[0]} AND {YEARS_FIT[1]} AND NOT ({inc} > 0)"
    ).fetchone()[0]
    rec["regions_without_median_row"] = con.execute(
        "SELECT count(DISTINCT region) FROM inp WHERE region NOT IN (SELECT region FROM med)").fetchone()[0]
    tables["residual_bins"] = f"""
        WITH r AS (
            SELECT floor(i.{t} / 0.25) * 0.25 AS bin,
                   i.{y} - (m.alpha * i.{t} + m.beta * i.{t} * i.{t}) * pow(i.{inc}, m.gamma) AS residual
            FROM inp i JOIN med m USING (region) WHERE i.{inc} > 0)
        SELECT bin, quantile_cont(residual, 0.05) AS q05, quantile_cont(residual, 0.25) AS q25,
               quantile_cont(residual, 0.5) AS q50, quantile_cont(residual, 0.75) AS q75,
               quantile_cont(residual, 0.95) AS q95, count(*) AS n_rows
        FROM r WHERE isfinite(residual) GROUP BY bin ORDER BY bin"""
    rec["outputs"] = {}
    for name, sql in tables.items():
        path = out / f"{base}__{name}.parquet"
        con.execute(f"COPY ({sql}) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
        n = con.execute(f"SELECT count(*) FROM read_parquet('{path}')").fetchone()[0]
        rec["outputs"][path.name] = {"rows": n, "bytes": path.stat().st_size, "sha256": sha256(path)}

    # every row of the best and worst regions, chosen as the site does
    sel = select_regions(con, out, base)
    con.register("sel", sel)
    path = out / f"{base}__rows_selected.parquet"
    query = f"""SELECT s.region, s.criterion, s.kind, i.year, i.rcp, i.ssp, i.model,
                       i.{y} AS projection, i.{t} AS temperature, i.{inc} AS gdppc
                FROM inp i JOIN sel s USING (region) ORDER BY 1, 2, 4"""
    con.execute(f"COPY ({query}) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
    n = con.execute(f"SELECT count(*) FROM read_parquet('{path}')").fetchone()[0]
    rec["outputs"][path.name] = {"rows": n, "bytes": path.stat().st_size, "sha256": sha256(path)}
    return rec


def select_regions(con, out, base):
    """
    3 best and 3 worst by rsqr1, 3 worst by eta at the 2050 income, 3 worst by the error of the headline
    scenario: RCP 8.5 SSP3, or the SSP that stands in for it where the input has no SSP3.
    """
    import pandas as pd

    from datasets import headline_scenario

    med = con.execute("SELECT region, gamma, alpha, beta, eta, rsqr1 FROM med").df().set_index("region")
    eta = med.eta
    ctx = pd.read_parquet(out / f"{base}__context_2050_ssp2.parquet").set_index("region").gdppc
    fit = pd.read_parquet(out / f"{base}__fit_2080_2099.parquet")
    valid = med[(med.rsqr1 > 0.001) & (med.alpha.abs() > 0) & (med.beta.abs() > 0)]
    eta_d = (eta.reindex(valid.index) * ctx.reindex(valid.index) ** valid.gamma).dropna()
    rcp, ssp = fit.rcp.str.lower().str.replace(".", "", regex=False), fit.ssp.str.upper()
    lead = headline_scenario(set(zip(rcp, ssp)))
    h = fit[(rcp == lead[0]) & (ssp == lead[1])]
    h = h.groupby("region")[["projection", "emulator"]].mean()
    err = (h.projection - h.emulator).abs()
    rows = ([(r, "rsqr1", "best") for r in valid.rsqr1.nlargest(3).index]
            + [(r, "rsqr1", "worst") for r in valid.rsqr1.nsmallest(3).index]
            + [(r, "eta", "worst") for r in eta_d.nlargest(3).index]
            + [(r, "error", "worst") for r in err.nlargest(3).index])
    return pd.DataFrame(rows, columns=["region", "criterion", "kind"])


def find_bases(run_dir):
    suffix = "__metadata.json"
    return sorted(p.name[:-len(suffix)] for p in run_dir.glob("*" + suffix))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--parameters", default=PARAMETERS, help="folder with one subfolder per run")
    ap.add_argument("--out", required=True, help="folder to write to, outside the release place")
    ap.add_argument("--runs", nargs="+", default=list(RUNS), help="runs to extract")
    ap.add_argument("--datasets", nargs="+", default=None, help="dataset bases, default every metadata.json")
    a = ap.parse_args()
    root, out = Path(a.parameters), Path(a.out)
    if inside(out, root) or inside(out, PARAMETERS) or inside(out, INPUTS):
        print(f"REFUSED: {out} is inside the release place", file=sys.stderr)
        return 2
    for run in a.runs:
        if not (root / run).is_dir():
            print(f"REFUSED: no run folder {root / run}", file=sys.stderr)
            return 2
    con, settings = connect()
    status = 0
    for run in a.runs:
        run_dir, out_run = root / run, out / run
        out_run.mkdir(parents=True, exist_ok=True)
        bases = a.datasets if a.datasets else find_bases(run_dir)
        manifest = {"script": Path(__file__).name, "run": run, "run_dir": str(run_dir), "settings": settings,
                    "years_fit": YEARS_FIT, "year_context": YEAR_CONTEXT, "datasets": [], "failed": []}
        for base in bases:
            t0 = time.time()
            try:
                rec = extract(con, run_dir, out_run, base)
                rec["seconds"] = round(time.time() - t0, 1)
                manifest["datasets"].append(rec)
                print(f"DONE {run} {base}: " + ", ".join(f"{k} {v['rows']} rows" for k, v in rec["outputs"].items())
                      + f", {rec['seconds']} s", flush=True)
            except Exception as e:  # one dataset failing does not stop the others
                manifest["failed"].append({"base": base, "error": f"{type(e).__name__}: {e}"})
                print(f"FAILED {run} {base}: {type(e).__name__}: {e}", flush=True)
                status = 1
        (out_run / "extract_manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    return status


if __name__ == "__main__":
    sys.exit(main())
