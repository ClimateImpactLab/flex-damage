"""Data layer of the diagnostics: the files of one dataset page, by resolution.

A figure asks for the parts it needs (for example parameters, context and geometry by impact region). A part that
is not in the data folder raises Missing, and the page shows that figure as not available.
"""
from __future__ import annotations

import json
from functools import lru_cache
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd

import paths
from datasets import BY_SLUG, SPECS, Spec

RUNS = ("unconstrained", "constrained")
RESOLUTIONS = ("ir", "ir_draws", "country", "draws")
RES_TEXT = {"ir": "Impact regions", "ir_draws": "Impact regions, fitted on every draw",
            "country": "Countries, fitted on means", "draws": "Countries, fitted on every draw"}
UNITS = {"ir": ("impact region", "impact regions"), "ir_draws": ("impact region", "impact regions"),
         "country": ("country", "countries"), "draws": ("country", "countries")}
# a fit on every draw and the fit on means of the same units, whose gamma and quantiles it takes
TWIN = {"ir_draws": "ir", "draws": "country"}


def is_ir(resolution):
    """The fit is by impact region, on means or on every draw."""
    return resolution in ("ir", "ir_draws")
# The six sample regions, found by the coordinates of their city in the geometry
SAMPLE_CITIES = [("Chicago", "USA", 41.88, -87.63), ("New Delhi", "IND", 28.61, 77.21),
                 ("Sao Paulo", "BRA", -23.55, -46.63), ("Lagos", "NGA", 6.52, 3.38),
                 ("Beijing", "CHN", 39.90, 116.40), ("Stockholm", "SWE", 59.33, 18.07)]
COUNTRY_NAMES = {"USA": "United States", "IND": "India", "BRA": "Brazil", "NGA": "Nigeria", "CHN": "China",
                 "SWE": "Sweden"}


def _extract(table):
    return lambda b: [f"extract/unconstrained/{b}__{table}.parquet"]


# where each part lives, relative to the data folder
PARTS = {
    "parameters": lambda b: [f"parameters/unconstrained/{b}__regional_parameters.csv",
                             f"parameters/unconstrained/{b}__global_results.json",
                             f"parameters/unconstrained/{b}__metadata.json"],
    "constrained": lambda b: [f"parameters/constrained/{b}__regional_parameters.csv",
                              f"parameters/constrained/{b}__metadata.json"],
    "context": _extract("context_2050_ssp2"),
    "fit": _extract("fit_2080_2099"),
    "global_means": _extract("global_means"),
    "residual_bins": _extract("residual_bins"),
    "rows": _extract("rows_selected"),
}
GEOMETRY = {"ir": ("geometry/ir/new_shapefile.shp", "hierid"),
            "country": ("geometry/country/country_shapefile.shp", None)}
PART_TEXT = {"parameters": "result files", "constrained": "constrained run", "context": "2050 SSP2 incomes",
             "fit": "fit check extract", "global_means": "global means", "residual_bins": "binned residuals",
             "rows": "rows of the best and worst regions", "geometry": "geometry"}


class Missing(Exception):
    """A part a figure needs is not in the data folder. `what` names it in words, for the page; the message adds
    the files, for the log only."""

    def __init__(self, what, detail=""):
        super().__init__(f"{what} ({detail})" if detail else what)
        self.what = what


def _median(params):
    if "quantile" in params.columns:
        m = params[np.isclose(params["quantile"], 0.5)]
    else:
        g = params.gamma.median()
        m = params[np.isclose(params.gamma, params.gamma.iloc[(params.gamma - g).abs().argmin()])]
    return m.set_index("region")


@lru_cache(maxsize=None)
def _csv(path):
    with open(path, "rb") as f:
        gz = f.read(2) == b"\x1f\x8b"
    return pd.read_csv(path, compression="gzip" if gz else None)


@lru_cache(maxsize=None)
def _parquet(path):
    return pd.read_parquet(path)


@lru_cache(maxsize=None)
def _json(path):
    return json.loads(open(path).read())


def geometry_file(resolution):
    rel, _ = GEOMETRY["ir" if is_ir(resolution) else "country"]
    return paths.DATA / rel


@lru_cache(maxsize=2)
def _geometry(kind):
    path = geometry_file(kind)
    if not path.exists():
        raise Missing("the geometry", str(path))
    g = gpd.read_file(path)
    if kind == "ir":
        g = g.rename(columns={"hierid": "region"})
    else:  # the column of the country codes is the one that looks like ISO3 codes
        cands = [c for c in g.columns if c != "geometry" and g[c].astype(str).str.fullmatch(r"[A-Z]{3}").mean() > 0.9]
        g = g.rename(columns={cands[0]: "region"})
    return g[["region", "geometry"]].to_crs(4326)


class Dataset:
    def __init__(self, slug: str):
        self.spec: Spec = BY_SLUG[slug]

    def base(self, resolution):
        return {"ir": self.spec.base_ir, "ir_draws": self.spec.base_ir_draws, "country": self.spec.base_country,
                "draws": self.spec.base_draws}[resolution]

    def present(self, resolution):
        """The release has this fit: its result files of the main run are there."""
        return self.has("parameters", resolution)

    def files(self, part, resolution):
        return [paths.DATA / n for n in PARTS[part](self.base(resolution))]

    def has(self, part, resolution):
        if part == "geometry":
            return geometry_file(resolution).exists()
        return all(p.exists() for p in self.files(part, resolution))

    def get(self, resolution, needs):
        """The parts asked for. Returns (namespace, provenance); raises Missing if a part is not there."""
        needs = list(dict.fromkeys(["parameters"] + list(needs)))
        gone = [p for p in needs if not self.has(p, resolution)]
        lost = [f"{PART_TEXT[p]} ({', '.join(str(f) for f in self.files(p, resolution) if not f.exists())})"
                if p != "geometry" else f"geometry ({geometry_file(resolution)})"
                for p in needs if not self.has(p, resolution)]
        if lost:
            raise Missing(f"the {', '.join(PART_TEXT[p] for p in gone)} of {self.base(resolution)}", "; ".join(lost))
        ns = SimpleNamespace(resolution=resolution, real=True, spec=self.spec, provenance="real")
        for part in needs:
            if part == "geometry":
                ns.geometry = _geometry("ir" if is_ir(resolution) else "country")
                continue
            files = [str(f) for f in self.files(part, resolution)]
            if part == "parameters":
                ns.params = _csv(files[0])
                ns.med = _median(ns.params)
                ns.global_results = _json(files[1])
                ns.metadata = _json(files[2])
            elif part == "constrained":
                ns.params_c = _csv(files[0])
                ns.med_c = _median(ns.params_c)
                ns.metadata_c = _json(files[1])
            else:
                setattr(ns, part, _parquet(files[0]))
        return ns, ns.provenance

    # --- derived quantities, in file units --------------------------------------------------------------
    @staticmethod
    def damage(med, warming, income):
        """(alpha W + beta W^2) Y^gamma for each unit, median quantile."""
        y = income.reindex(med.index)
        return (med.alpha * warming + med.beta * warming ** 2) * y ** med.gamma

    def samples(self, ns):
        """The six sample units of a resolution: region codes found by city coordinates, or the ISO3 codes."""
        if not is_ir(ns.resolution):
            have = set(ns.med.index)
            return [(COUNTRY_NAMES[c], c) for _, c, _, _ in SAMPLE_CITIES if c in have]
        g = ns.geometry
        pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy([x[3] for x in SAMPLE_CITIES],
                                                           [x[2] for x in SAMPLE_CITIES]), crs=4326)
        hit = gpd.sjoin(pts, g.to_crs(4326), how="left", predicate="within")
        out = []
        for i, (city, iso, lat, lon) in enumerate(SAMPLE_CITIES):
            code = hit.iloc[i].region if i < len(hit) else None
            if not isinstance(code, str):  # on the coast or off a cell: the nearest unit of the country
                sub = g[g.region.str.startswith(iso)]
                if sub.empty:
                    continue
                c = sub.geometry.representative_point()
                code = sub.region.iloc[int(((c.x - lon) ** 2 + (c.y - lat) ** 2).argmin())]
            if code in ns.med.index:
                out.append((f"{city}, {COUNTRY_NAMES[iso]}", code))
        return out


@lru_cache(maxsize=1)
def all_gammas():
    """gamma of the 46 datasets fitted by impact region and by country on means, for the overview. The fits on
    every draw take the gamma of the fit on means, so they are left out."""
    rows = []
    for s in SPECS:
        d = Dataset(s.slug)
        for res in ("ir", "country"):
            try:
                ns, prov = d.get(res, [])
            except Missing:
                continue
            gr = ns.global_results
            band = gr.get("gamma_band", {}) or {}
            q = gr.get("gamma_quantiles") or [gr["gamma"]] * 19
            rows.append(dict(slug=s.slug, sector=s.sector if s.sector != "agriculture_value" else "agriculture",
                             subsector=s.label, layer=s.layer, resolution=res, unit_class=s.unit_class,
                             gamma=gr["gamma"], gamma_se=gr["gamma_se"], fixed=s.fixed is not None,
                             q05=q[0], q95=q[-1], distance_se=band.get("distance_se") or 0.0,
                             flag=bool(band.get("flag")), real=ns.real,
                             n_regions=ns.metadata["output_stats"]["n_regions"],
                             n_obs=gr.get("n_obs"), r_squared=gr.get("r_squared")))
    return pd.DataFrame(rows)


@lru_cache(maxsize=1)
def draws_gammas():
    """For each fit on every draw and its twin on means: the gamma fitted on means and its standard error, the gamma
    fitted on every draw and its clustered standard error, and whether the fit on every draw holds the gamma and the
    quantiles of its twin, as it should. One row per pair that the release has."""
    rows = []
    for s in SPECS:
        d = Dataset(s.slug)
        for draws, means in TWIN.items():
            try:
                nd, _ = d.get(draws, [])
                nm, _ = d.get(means, [])
            except Missing:
                continue
            gd, gm = nd.global_results, nm.global_results
            fitted = gd.get("gamma_fitted") or {}
            # a gamma the config fixes on means too (the labor risk groups) keeps its fitted value beside it
            means_fit = gm.get("gamma_fitted") or {"gamma": gm["gamma"], "gamma_se": gm["gamma_se"]}
            qd, qm = gd.get("gamma_quantiles") or [], gm.get("gamma_quantiles") or []
            rows.append(dict(
                slug=s.slug, sector=s.sector if s.sector != "agriculture_value" else "agriculture",
                subsector=s.label, layer=s.layer, resolution=means, unit_class=s.unit_class,
                config_fixed=s.fixed is not None,
                gamma_files=gm["gamma"], gamma_means=means_fit["gamma"], se_means=means_fit["gamma_se"],
                gamma_draws=fitted.get("gamma", np.nan), se_draws=fitted.get("gamma_se", np.nan),
                same_gamma=bool(np.isclose(gd["gamma"], gm["gamma"], rtol=0, atol=1e-12)),
                same_quantiles=len(qd) == len(qm) and bool(np.allclose(qd, qm, rtol=0, atol=1e-12)),
                n_obs_draws=gd.get("n_obs"), n_obs_means=gm.get("n_obs"),
                n_regions=nd.metadata["output_stats"]["n_regions"]))
    return pd.DataFrame(rows)


def _table(name, what):
    path = paths.HERE / name
    if not path.exists():
        raise Missing(what, str(path))
    return pd.read_csv(path, sep="\t", comment="#")


def gamma_parts():
    """Gamma of a few datasets by impact region on every draw, fitted on the outcome and on each source of its
    deviation from the scenario mean (gamma_parts.tsv)."""
    return _table("gamma_parts.tsv", "the table of the gamma fitted on each source of the deviation")


def gamma_shares():
    """How often each source of the deviation is larger than the mean it is measured from (gamma_shares.tsv)."""
    return _table("gamma_shares.tsv", "the table of the size of each source of the deviation")


def resources():
    """Time, core hours, CPU used and peak memory of every Slurm job of the release, one row per attempt, from sacct
    (resources.py writes record/resources.tsv in the data folder)."""
    path = paths.DATA / "record" / "resources.tsv"
    if not path.exists():
        raise Missing("the resources of the jobs", str(path))
    return pd.read_csv(path, sep="\t", keep_default_na=False, na_values=[""])


def storage():
    """Files and size on disk of each product of the release (storage.py writes record/storage.tsv)."""
    path = paths.DATA / "record" / "storage.tsv"
    if not path.exists():
        raise Missing("the sizes of the products", str(path))
    return pd.read_csv(path, sep="\t")


def error_pairs(slug, run="unconstrained"):
    """zeta and eta of each impact region at the median gamma quantile, fitted on means and on every draw."""
    d = Dataset(slug)
    nm, _ = d.get("ir", [] if run == "unconstrained" else ["constrained"])
    nd, _ = d.get("ir_draws", [] if run == "unconstrained" else ["constrained"])
    mm, md = (nm.med, nd.med) if run == "unconstrained" else (nm.med_c, nd.med_c)
    return mm[["zeta", "eta"]].join(md[["zeta", "eta"]], how="inner", lsuffix="_means", rsuffix="_draws")
