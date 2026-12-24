#!/usr/bin/env python3
"""
Upload FlexDamage parameter database to Zenodo.

Creates a professional release with:
- README.md (visible on Zenodo page)
- manifest.json (machine-readable index)
- flexdamage-parameters-v{version}.zip (organized data)
- flexdamage-parameters-v{version}-constrained.zip, with --constrained-dir:
  the same datasets fitted with the preset bounds

Usage:
    # Build the ZIP with proper structure
    python scripts/zenodo_upload.py --build \
        --input-dir /path/to/parameters --version 1.0.0-alpha

    # Dry run (preview what would be uploaded)
    python scripts/zenodo_upload.py --sandbox --dry-run --version 1.0.0-alpha

    # Upload to sandbox as draft
    python scripts/zenodo_upload.py --sandbox --draft --version 1.0.0-alpha

    # Publish
    python scripts/zenodo_upload.py --sandbox --publish

    # Delete a draft
    python scripts/zenodo_upload.py --sandbox --delete 473052
"""

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import textwrap
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

def _load_env():
    """Load .env file for API tokens."""
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        for line in env_path.read_text().strip().split('\n'):
            if '=' in line and not line.startswith('#'):
                key, value = line.split('=', 1)
                os.environ.setdefault(key.strip(), value.strip())

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pandas as pd

from flexdamage import __version__
from flexdamage.utils import setup_logging

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

logger = logging.getLogger("zenodo_upload")

ZENODO_URL = "https://zenodo.org/api"
ZENODO_SANDBOX_URL = "https://sandbox.zenodo.org/api"
ZENODO_STATE_FILE = ".zenodo.json"

# Impact Regions shapefile (included in Zenodo ZIP)
IR_SHAPEFILE = Path("/project/cil/sacagawea_shares/gcp/climate/_spatial_data/world-combo-new-nytimes/new_shapefile.shp")

# Sector configurations (used for placeholder .gitkeep and sector READMEs;
# actual datasets are discovered from filenames via parse_input_filename).
SECTORS = {
    "agriculture": {
        "subsectors": ["corn", "rice", "soy", "sorghum", "cassava",
                       "wheat_combined", "wheat_spring", "wheat_winter"],
        "resolutions": ["ir"],
    },
    "agriculture_value": {
        "subsectors": ["combined_main_spec"],
        "resolutions": ["ir"],
    },
    "mortality": {
        "subsectors": ["allcause"],
        "resolutions": ["ir"],
    },
    "energy": {
        "subsectors": ["total", "electricity", "non_electricity"],
        "resolutions": ["ir"],
    },
    "labor": {
        "subsectors": ["combined", "high_risk", "low_risk"],
        "resolutions": ["ir"],
    },
}


# Suffixes of a subsector by country, the longest first. Each is a folder of the
# archive. The last two say what the dataset is fitted on.
COUNTRY_SUFFIXES = ("_country_unconstrained", "_country_means", "_country_draws", "_country")

# Suffix of a subsector by impact region fitted on every draw, and its folder of the archive
DRAWS_SUFFIX, DRAWS_FOLDER = "_draws", "ir_draws"

# What the folders named after what their datasets are fitted on hold
SAMPLE_FOLDERS = {
    "ir_draws": (
        "the datasets by impact region fitted on every draw, with gamma fixed at the "
        "value fitted on the means and the gamma fitted on the draws kept as "
        "gamma_fitted in global_results.json"
    ),
    "country_means": "the datasets by country fitted on the means over the Monte Carlo draws",
    "country_draws": (
        "the datasets by country fitted on every draw, with gamma fixed at the value "
        "fitted on the means and the gamma fitted on the draws kept as gamma_fitted "
        "in global_results.json"
    ),
}


# The two runs of a release and the constraint preset of each. The record has
# one archive for each: the main one, and a second one named after its run.
RUNS = {"unconstrained": "none", "constrained": "bounds"}


# The note of each release: what changed, or which code and environment wrote its files
RELEASE_NOTES = {
    "2.0.0": (
        "The files of this release were written by the code at commit 1c9eea4 of "
        "the repository, and the datasets by country on every draw by the code at "
        "366f12a, with Python 3.11.12, pyfixest 0.50.1, duckdb 1.5.2, numpy 2.4.4 "
        "and pandas 3.0.2. Version 2.0.0 of the package gives the same numbers. "
        "rho is 0 in the regions whose outcome has no variation."
    ),
    "2.1.0": (
        "Release 2.1.0 adds 23 fits by impact region on every Monte Carlo draw in "
        "each run. They take gamma and its uncertainty from the same dataset fitted "
        "on means, so only the regional curves and the error terms change. Fits by "
        "country on every draw now carry that uncertainty too: in 2.0.0 their 19 "
        "gamma quantiles were all equal, except for the labor risk groups, whose "
        "gamma is fixed. Fits on means match 2.0.0, except valued energy. Energy "
        "physical values are in GJ per person per year, not kWh as 2.0.0 said, and "
        "valued energy is now priced after converting GJ to kWh, so it is about 278 "
        "times larger than in 2.0.0. Income is in 2019 USD PPP per person."
    ),
}


def release_note(version: str) -> str:
    """Return the note of a release, or an empty string."""
    return RELEASE_NOTES.get(version, "")


def archive_name(version: str, run: Optional[str] = None) -> str:
    """Return the name of an archive, without .zip. The constrained run has its name in it."""
    suffix = "-constrained" if run == "constrained" else ""
    return f"flexdamage-parameters-v{version}{suffix}"


def run_text(version: str, run: Optional[str]) -> str:
    """Return the paragraph that says which run an archive holds, or an empty string."""
    if run == "unconstrained":
        return (
            "This archive holds the main run of the release: every region is fitted by\n"
            "least squares, without constraints. The same datasets fitted with the bound\n"
            f"of release 1.3.1 on beta are in {archive_name(version, 'constrained')}.zip\n"
            "of the same record."
        )
    if run == "constrained":
        return (
            "This archive holds the constrained run of the release: the regional fits\n"
            "take the bound of release 1.3.1 on beta, listed in the metadata of each\n"
            f"dataset. The main archive of the record, {archive_name(version)}.zip,\n"
            "holds the same datasets fitted without constraints."
        )
    return ""


def check_run(datasets: List[dict], run: str) -> None:
    """Raise ValueError unless every dataset was fitted with the constraint preset of the run."""
    preset = RUNS[run]
    others = [
        f"{d['csv_path'].name} ({d.get('constraint_preset')})"
        for d in datasets if d.get("constraint_preset") != preset
    ]
    if others:
        raise ValueError(
            f"The {run} run takes datasets fitted with the preset {preset}: " + ", ".join(others)
        )


def check_same_datasets(main: List[dict], second: List[dict]) -> None:
    """Raise ValueError unless the two runs hold the same datasets."""
    apart = sorted({dataset_dir(d) for d in main} ^ {dataset_dir(d) for d in second})
    if apart:
        raise ValueError("The two runs do not hold the same datasets: " + ", ".join(apart))


def sample_folders_text(datasets: List[dict]) -> str:
    """Return a sentence on each folder named after a sample the datasets have, or an empty string."""
    resolutions = {d["resolution"] for d in datasets}
    return " ".join(
        f"{folder}/ holds {text}."
        for folder, text in SAMPLE_FOLDERS.items()
        if folder in resolutions
    )


def get_api_url(sandbox: bool) -> str:
    return ZENODO_SANDBOX_URL if sandbox else ZENODO_URL


def get_token(sandbox: bool) -> str:
    """Get API token from environment."""
    var_name = "ZENODO_SANDBOX_TOKEN" if sandbox else "ZENODO_TOKEN"
    token = os.environ.get(var_name)
    if not token:
        raise ValueError(
            f"Missing environment variable: {var_name}\n"
            f"Get your token from: {'sandbox.' if sandbox else ''}zenodo.org/account/settings/applications/"
        )
    return token


def load_state() -> dict:
    """Load persisted Zenodo state."""
    state_path = Path(ZENODO_STATE_FILE)
    if state_path.exists():
        with open(state_path) as f:
            return json.load(f)
    return {}


def save_state(state: dict) -> None:
    """Save Zenodo state."""
    with open(ZENODO_STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def compute_sha256(path: Path) -> str:
    """Compute SHA256 hash of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_sha256_bytes(data: bytes) -> str:
    """Compute SHA256 hash of bytes."""
    return hashlib.sha256(data).hexdigest()


def format_size(size_bytes: int) -> str:
    """Format file size for display."""
    if size_bytes >= 1_000_000_000:
        return f"{size_bytes / 1_000_000_000:.1f} GB"
    elif size_bytes >= 1_000_000:
        return f"{size_bytes / 1_000_000:.1f} MB"
    elif size_bytes >= 1_000:
        return f"{size_bytes / 1_000:.1f} KB"
    else:
        return f"{size_bytes} B"


def read_json(path: Path) -> dict:
    """Read a JSON file, naming the file if it cannot be parsed."""
    try:
        with open(path) as f:
            return json.load(f)
    except ValueError as e:
        raise ValueError(f"{path.name}: {e}") from e


def parse_input_filename(filename: str) -> Optional[Tuple[str, str]]:
    """
    Parse input filename to extract sector and subsector.

    Handles both formats:
    - New: agriculture__corn__regional_parameters.csv
    - Old: agriculture_corn_physical.csv
    """
    stem = Path(filename).stem

    # New format: sector__subsector__filetype
    if "__" in stem:
        parts = stem.split("__")
        if len(parts) >= 2:
            return parts[0], parts[1]

    # Old format: sector_subsector_units[_metadata]
    if stem.endswith("_metadata"):
        stem = stem[:-9]

    parts = stem.split("_")
    if len(parts) >= 2 and parts[0] in SECTORS:
        # Handle multi-word subsectors
        if parts[0] == "agriculture" and len(parts) >= 3:
            if parts[1] == "wheat" and parts[2] in ("spring", "winter", "combined"):
                return parts[0], f"{parts[1]}_{parts[2]}"
        return parts[0], parts[1]

    return None


def collect_datasets(input_dir: Path) -> List[dict]:
    """
    Collect all datasets from input directory.

    Returns list of dataset info with paths to CSV, global_results, metadata.
    The layer of a dataset is read from its name, and its resolution from
    the suffix of its subsector or, without a suffix, from its metadata.
    Raises ValueError if a dataset has no complete global results, if its CSV
    does not have one row per region and gamma quantile, if its name and its
    metadata describe different datasets, if two files are the same dataset
    in the archive, or if the datasets were written by different versions of
    the package, have different temperature reference periods, or differ in
    having a layer or the quantile column.
    """
    datasets = []
    seen = {}

    # Find all CSV files
    for csv_path in sorted(input_dir.glob("*.csv")):
        parsed = parse_input_filename(csv_path.name)
        if not parsed:
            continue

        sector, subsector = parsed

        # Skip variants we don't publish to Zenodo:
        #   * `_country_collapsed` is methodologically equivalent to `_country`
        #     for sectors with no MC dim (energy) and a noisy duplicate for
        #     sectors with MC (mortality / labor / agriculture). We ship the
        #     non-collapsed version as the country reference.
        if subsector.endswith("_country_collapsed"):
            continue

        # Resolution is encoded in the subsector suffix, and so is what a dataset
        # by country or on every draw is fitted on. We split it out so the zip lays
        # out cleanly as <sector>/{ir,ir_draws,country_means,country_draws}/<sub>/
        resolution, sub_clean = "ir", subsector
        for suffix in COUNTRY_SUFFIXES:
            if subsector.endswith(suffix):
                resolution, sub_clean = suffix[1:], subsector[: -len(suffix)]
                break
        else:
            if subsector.endswith(DRAWS_SUFFIX):
                resolution, sub_clean = DRAWS_FOLDER, subsector[: -len(DRAWS_SUFFIX)]

        # Find associated files
        stem = csv_path.stem
        layer = None

        # Try new format first
        if "__" in stem:
            parts = stem.split("__")
            # A layer follows the subsector in the name
            if len(parts) == 4 and parts[2] in ("physical", "valued"):
                layer = parts[2]
            base = "__".join(parts[:-1])
            global_path = input_dir / f"{base}__global_results.json"
            meta_path = input_dir / f"{base}__metadata.json"
        else:
            # Old format
            base = "_".join(stem.split("_")[:-1]) if "_physical" in stem else stem
            global_path = None  # Old format has no separate global_results, refused below
            meta_path = input_dir / f"{base}_metadata.json"
            if not meta_path.exists():
                # Try with _physical suffix
                meta_path = input_dir / f"{stem}_metadata.json"

        # The metadata must describe the dataset its file is named after.
        # Without a suffix in the subsector, it gives the resolution.
        meta = read_json(meta_path) if meta_path.exists() else {}
        described = meta.get("sector") if "__" in stem else None
        if not isinstance(described, dict):
            described = {}
        differ = [
            key for key, value in (("name", sector), ("subsector", subsector))
            if described.get(key, value) != value
        ]
        if (described.get("layer") or None) != layer and described:
            differ.append("layer")
        given = described.get("resolution")
        if given and sub_clean == subsector:
            resolution = given
        elif given and not resolution.startswith(given):
            differ.append("resolution")
        if differ:
            raise ValueError(
                f"{csv_path.name}: its name and its metadata differ in {', '.join(differ)}"
            )

        key = (sector, layer, sub_clean, resolution)
        if key in seen:
            # Another CSV of a dataset, or its file in the old format, is left out
            if seen[key] == base or "__" not in stem:
                continue
            raise ValueError(
                f"{csv_path.name} and {seen[key]} are the same dataset in the archive"
            )
        seen[key] = base

        # A dataset needs its own global results file, with gamma and its quantiles.
        # Files written by older versions have an empty list of quantiles.
        if not (global_path and global_path.exists()):
            raise ValueError(f"No global results file for {csv_path.name}")
        gr = read_json(global_path)
        if gr.get("gamma") is None or not gr.get("gamma_quantiles"):
            raise ValueError(f"{global_path.name} has no gamma or no gamma quantiles")
        gamma = gr.get("gamma")
        gamma_se = gr.get("gamma_se")
        r_squared = gr.get("r_squared")
        n_obs = gr.get("n_obs")

        # Count regions in the CSV itself, every region needs a row per quantile
        try:
            has_quantile = "quantile" in pd.read_csv(csv_path, nrows=0).columns
            params = pd.read_csv(
                csv_path, usecols=["region", "gamma"] + (["quantile"] if has_quantile else [])
            )
        except ValueError as e:
            raise ValueError(f"{csv_path.name}: {e}") from e
        rows_per_region = params.groupby("region").size()
        n_regions = len(rows_per_region)
        n_quantiles = len(gr["gamma_quantiles"])
        if not (rows_per_region == n_quantiles).all():
            raise ValueError(f"{csv_path.name} does not have {n_quantiles} rows for every region")
        # With the quantile column, every region has every probability once
        if has_quantile:
            probabilities = params.groupby("region")["quantile"].nunique()
            one_set = params["quantile"].nunique() == n_quantiles
            if not (one_set and (probabilities == n_quantiles).all()):
                raise ValueError(
                    f"{csv_path.name} does not have {n_quantiles} quantiles for every region"
                )

        # Version of the package that wrote this dataset, and its temperature reference period.
        # Files written before the period was recorded are relative to 1986 to 2005.
        written_by = meta.get("flexdamage_version")
        period = tuple(meta.get("data", {}).get("temperature_reference_period", (1986, 2005)))

        # Per-sub README sibling (e.g. mortality__allcause_country__README.md)
        readme_path = input_dir / f"{base}__README.md"

        datasets.append({
            "sector": sector,
            "subsector": sub_clean,
            "layer": layer,
            "resolution": resolution,
            "units": described.get("units"),
            "units_description": described.get("units_description"),
            "constraints": meta.get("estimation", {}).get("constraints"),
            "constraint_preset": meta.get("estimation", {}).get("constraint_preset"),
            "has_quantile": has_quantile,
            "csv_path": csv_path,
            "global_path": global_path,
            "meta_path": meta_path if meta_path.exists() else None,
            "readme_path": readme_path if readme_path.exists() else None,
            "gamma": gamma,
            "gamma_se": gamma_se,
            "r_squared": r_squared,
            "n_obs": n_obs,
            "n_regions": n_regions,
            "n_quantiles": n_quantiles,
            "flexdamage_version": written_by,
            "temperature_reference_period": period,
        })

    versions = sorted({str(d["flexdamage_version"]) for d in datasets})
    if len(versions) > 1:
        raise ValueError(f"Datasets were written by different versions: {', '.join(versions)}")

    periods = sorted({d["temperature_reference_period"] for d in datasets})
    if len(periods) > 1:
        raise ValueError(f"Datasets have different temperature reference periods: {periods}")

    without = [d["csv_path"].name for d in datasets if d["layer"] is None]
    if 0 < len(without) < len(datasets):
        raise ValueError(
            f"Some datasets have a layer and others have none: {', '.join(without)}"
        )

    without = [d["csv_path"].name for d in datasets if not d["has_quantile"]]
    if 0 < len(without) < len(datasets):
        raise ValueError(
            "Some datasets have the quantile column and others do not: " + ", ".join(without)
        )

    return datasets


def dataset_dir(d: dict) -> str:
    """Return the folder of a dataset in the archive, with its layer when it has one."""
    if d.get("layer"):
        return f"{d['sector']}/{d['layer']}/{d['resolution']}/{d['subsector']}"
    return f"{d['sector']}/{d['resolution']}/{d['subsector']}"


def reference_period(datasets: List[dict]) -> Tuple[int, int]:
    """Return the temperature reference period of the datasets, 1986 to 2005 if there are none."""
    if not datasets:
        return (1986, 2005)
    return datasets[0]["temperature_reference_period"]


def generate_readme(version: str, datasets: List[dict], run: Optional[str] = None) -> str:
    """Generate README.md content (pure ASCII only, no Unicode).

    With a run, the text says which of the two runs the archive holds.
    """
    period_start, period_end = reference_period(datasets)

    # The layout and the columns are named as the datasets have them
    organized = "spatial\nresolution"
    tree = """    |-- agriculture/
    |   |-- README.md
    |   |-- ir/
    |   |   |-- corn/
    |   |   |   |-- regional_parameters.csv
    |   |   |   |-- global_results.json
    |   |   |   |-- metadata.json
    |   |   |-- rice/
    |   |       |-- ...
    |   |-- country/
    |       |-- corn/
    |           |-- ..."""
    if any(d.get("layer") for d in datasets):
        organized = "layer (physical or valued) and spatial\nresolution"
        tree = """    |-- <sector>/
    |   |-- README.md
    |   |-- <layer>/
    |       |-- <resolution>/
    |           |-- <subsector>/
    |               |-- regional_parameters.csv
    |               |-- global_results.json
    |               |-- metadata.json"""
    n_columns = 12
    quantile_text = ""
    if any(d.get("has_quantile") for d in datasets):
        n_columns = 13
        quantile_text = " quantile is the probability of the\ngamma quantile of the row."
    # The folders of the datasets that say what they are fitted on
    country_text = sample_folders_text(datasets)
    if country_text:
        country_text = "\n\n" + "\n".join(textwrap.wrap(country_text, 76))
    run_paragraph = run_text(version, run)
    if run_paragraph:
        run_paragraph = "\n\n" + run_paragraph
    # The note of the release, for the releases that have one
    note = release_note(version)
    if note:
        run_paragraph += "\n\n" + "\n".join(textwrap.wrap(note, 76))

    return f"""# Flexible Damage Function Parameters for Climate Impact Assessment

Version {version}

## Abstract

Region-specific damage function parameters estimated from projected climate
impact data. A distinct emulation function is calibrated for each region,
with globally common income elasticities capturing the benefits of income-driven
adaptation. The damage function takes the form:

    D_it = (alpha_i * T_t + beta_i * T_t^2) * Y_it^gamma

where T is global mean temperature anomaly relative to the {period_start} to {period_end} climatology (degrees C),
Y is GDP per capita, and gamma is the income elasticity. Parameters are
provided at impact region and country resolution with 19 gamma quantiles
per region for uncertainty propagation.{run_paragraph}

## File Organization

The archive contains sector-specific subdirectories organized by {organized}:

    {archive_name(version, run)}/
    |-- README.md
    |-- manifest.json
    |-- shapefiles/
    |   |-- impact_regions.shp
    |   |-- impact_regions.shx
    |   |-- impact_regions.dbf
    |   |-- impact_regions.prj
{tree}{country_text}

## Shapefile

The shapefiles/ directory contains the Impact Regions shapefile for mapping
parameters to geographic locations. The 'hierid' field matches the 'region'
column in the parameter CSV files. Load with geopandas:

    import geopandas as gpd
    gdf = gpd.read_file("shapefiles/impact_regions.shp")

Each subsector directory contains three files:

1. regional_parameters.csv: Regional polynomial coefficients with {n_columns} columns
   and 19 rows per region (one per gamma quantile).

2. global_results.json: Results from income elasticity estimation including
   point estimate, standard error, R-squared, sample size, and 19 quantile values.

3. metadata.json: Run configuration including estimation settings, constraint
   specifications, and summary statistics.

## Variable Definitions

Each row in the regional parameters file contains {n_columns} fields: region identifies
the location, gamma is the income elasticity quantile, alpha and beta are the
linear and quadratic temperature coefficients. sigma11, sigma12, sigma22 form
the variance-covariance matrix of (alpha, beta). rho is the correlation with
global residuals. zeta and eta describe the temperature-dependent and residual
error scales. rsqr1 and rsqr2 measure the polynomial and error model fit.{quantile_text}

## Downloading via the Zenodo API

You can fetch this dataset programmatically with the Zenodo REST API. The
record's metadata (including a list of files and their direct URLs) is
available at:

    https://zenodo.org/api/records/<record_id>

Replace <record_id> with the numeric id of this version (visible in the URL
of the Zenodo landing page). Example with curl + jq:

    curl -s "https://zenodo.org/api/records/<record_id>" \\
      | jq -r '.files[] | "\\(.links.self) \\(.key)"' \\
      | while read url name; do curl -L -o "$name" "$url"; done

Or in Python:

    import requests
    r = requests.get("https://zenodo.org/api/records/<record_id>").json()
    for f in r["files"]:
        out = f["key"]
        print("downloading", out)
        with requests.get(f["links"]["self"], stream=True) as resp:
            resp.raise_for_status()
            with open(out, "wb") as fh:
                for chunk in resp.iter_content(8192):
                    fh.write(chunk)

The "concept DOI" (10.5281/zenodo.<concept_id>) always resolves to the
latest version; the "version DOI" pins to this specific release.

## License

CC-BY-4.0

## Contact

Climate Impact Lab: https://github.com/ClimateImpactLab/flex-damage
"""


def constraint_text(constraints: Optional[list]) -> str:
    """Return the constraints of a dataset as text, from its metadata."""
    if constraints is None:
        return "See metadata.json"
    signs = {"max": "<=", "min": ">="}
    parts = []
    for c in constraints:
        if "id" in c:
            parts.append(f"{c['id']}: {c['type']}")
        elif c.get("type") in signs and c.get("value") is not None:
            parts.append(f"{c.get('parameter')} {signs[c['type']]} {c['value']:g}")
        else:
            parts.append(f"{c.get('parameter')}: {c.get('type')}")
    return ", ".join(parts) or "none"


def shared_or_listed(sector_datasets: List[dict], texts: List[str], label: str = "") -> str:
    """Return the text all datasets share, or one line per dataset where they differ."""
    if len(set(texts)) == 1:
        return f"{label} {texts[0]}" if label else texts[0]
    listed = "\n".join(
        f"- `{dataset_dir(d).split('/', 1)[1]}/`: {text}" for d, text in zip(sector_datasets, texts)
    )
    return f"{label}\n\n{listed}" if label else listed


def generate_sector_readme(sector: str, datasets: List[dict]) -> str:
    """Generate ONE README per sector covering both IR and country resolutions
    in a compact non-repetitive way. Units are taken verbatim from the
    underlying projection-system nc4 attributes."""

    sector_datasets = [d for d in datasets if d["sector"] == sector]
    if not sector_datasets:
        return ""

    # Units string is the actual `units` attribute on the `rebased` variable
    # in the projection system's nc4 file (or its country-aggregated sibling
    # where that differs from the IR-level unit).
    sector_configs = {
        "agriculture": {
            "units": "log kg / Ha (log change in crop yield, rebased to 2005)",
            "outcome": "Log change in crop yield (kg per hectare) relative to a no-climate-change baseline",
            "constraint": "beta <= 0 (concavity, damages accelerate beyond optimum temperature)",
            "notes": [
                "Negative values indicate yield loss, positive values indicate gain",
            ],
        },
        "mortality": {
            "units": "deaths per 100,000 person-years",
            "outcome": "Excess all-cause all-age deaths per 100,000 person-years attributable to climate change (full adaptation including adaptation costs)",
            "constraint": "beta >= 0 (convexity, U-shaped response with adaptation costs)",
            "notes": [
                "All-cause all-age mortality with full-adaptation costs (Carleton et al. 2022 QJE)",
                "Positive values = excess deaths attributable to climate change",
            ],
        },
        "energy": {
            "units": "GJ per capita (rebased to 2005)",
            "outcome": "Change in energy consumption per capita driven by temperature anomaly",
            "constraint": "beta >= 0 (convexity)",
            "notes": [
                "Three subsectors: total, electricity, non_electricity",
                "Positive values = additional consumption attributable to climate change",
            ],
        },
        "labor": {
            "units": "minutes per worker per day",
            "outcome": "Change in productive minutes per worker per day attributable to heat exposure",
            "constraint": "beta <= 0 (concavity)",
            "notes": [
                "Three subsectors: combined (all workers), high_risk, low_risk",
                "Negative values = productivity loss; positive = small gains in some temperate countries",
                "Available SSPs: SSP2, SSP3, SSP4",
            ],
        },
    }

    config = sector_configs.get(sector, {"notes": []})
    units_line = f"**Units:** {config.get('units')}"

    # The texts of a sector with layers, or of one not listed above, are those of its metadata
    layered = any(d.get("layer") for d in sector_datasets)
    if layered or sector not in sector_configs:
        units_line = shared_or_listed(
            sector_datasets,
            [d.get("units") or "see metadata.json" for d in sector_datasets],
            label="**Units:**",
        )
        config = {
            "outcome": shared_or_listed(sector_datasets, [
                d.get("units_description") or "See metadata.json for sector-specific details"
                for d in sector_datasets
            ]),
            "constraint": shared_or_listed(
                sector_datasets, [constraint_text(d.get("constraints")) for d in sector_datasets]
            ),
            "notes": config["notes"],
        }

    # Subsector x Resolution table: every subsector once with both IR and
    # country numbers side by side so external users see the relationship at
    # Group datasets by subsector so the usage example below can pick one.
    by_sub = {}
    for d in sector_datasets:
        by_sub.setdefault(d["subsector"], {})[d["resolution"]] = d

    notes_text = "\n".join(f"- {n}" for n in config["notes"]) or "- See per-(sub, resolution) metadata.json for run details"
    period_start, period_end = reference_period(sector_datasets)
    ex_sub = sorted(by_sub)[0]  # an arbitrary subsector for the usage example
    ex_path = f"country/{ex_sub}"

    n_columns = 13 if any(d.get("has_quantile") for d in sector_datasets) else 12
    available = (
        "Available at two spatial resolutions: impact region (`ir/`) and country (`country/`)."
    )
    layout = f"""  ir/<subsector>/
    regional_parameters.csv   # {n_columns} columns, 19 rows per region
    global_results.json       # gamma + SE + 19 quantiles + R^2
    metadata.json             # run config + summary statistics
  country/<subsector>/
    regional_parameters.csv
    global_results.json
    metadata.json"""
    if layered:
        layers = sorted({d["layer"] for d in sector_datasets})
        resolutions = sorted({d["resolution"] for d in sector_datasets})
        available = (
            "Layers: " + ", ".join(f"`{name}/`" for name in layers) + ". "
            "Resolutions: " + ", ".join(f"`{name}/`" for name in resolutions) + "."
        )
        country_text = sample_folders_text(sector_datasets)
        if country_text:
            available += " " + country_text
        layout = f"""  <layer>/<resolution>/<subsector>/
    regional_parameters.csv   # {n_columns} columns, 19 rows per region
    global_results.json       # gamma + SE + 19 quantiles + R^2
    metadata.json             # run config + summary statistics"""
        # A country dataset for the usage example, the first by name, on means if there is one
        by_name = sorted(
            sector_datasets, key=lambda d: (d["resolution"] != "country_means", d["subsector"])
        )
        example = next((d for d in by_name if d["resolution"].startswith("country")), by_name[0])
        ex_path = dataset_dir(example).split("/", 1)[1]

    return f"""# {sector.title()}: flexible damage function parameters

## Outcome variable

{config['outcome']}

{units_line}

{available}

## Damage function

```
D(T, Y) = (alpha * T + beta * T^2) * Y^gamma
```

| Symbol | Meaning | Units |
|--------|---------|-------|
| D      | outcome | as above |
| T      | global mean temperature anomaly | degrees Celsius vs {period_start}-{period_end} climatology |
| Y      | GDP per capita | 2019 USD PPP per person (gdppc of integration-econ-bc39.zarr) |
| alpha  | linear coefficient | outcome-units / degC |
| beta   | quadratic coefficient | outcome-units / degC^2 |
| gamma  | global income elasticity | dimensionless |

## Constraint

{config['constraint']}

## Notes

{notes_text}

## File layout (per subsector / resolution)

```
{sector}/
{layout}
```

## Usage example

```python
import pandas as pd

# Pick the median-gamma row per region (single representative parameter set)
def median_gamma_rows(df):
    g = df["gamma"].median()
    d = df.copy()
    d["_dist"] = (d["gamma"] - g).abs()
    return (d.sort_values("_dist")
              .drop_duplicates(subset=["region"], keep="first")
              .drop(columns=["_dist"]))

df = pd.read_csv("{ex_path}/regional_parameters.csv")
df_med = median_gamma_rows(df)

# Compute impact at T=3C, Y=$60,000 (2019 USD PPP), region BRA
row = df_med[df_med["region"] == "BRA"].iloc[0]
T, Y = 3.0, 60_000
D = (row["alpha"] * T + row["beta"] * T**2) * Y ** row["gamma"]
print(f"D = {{D:.4g}}")
```
"""


def generate_manifest(
    version: str, datasets: List[dict], zip_contents: List[dict], run: Optional[str] = None
) -> dict:
    """Generate manifest.json. With a run, the manifest names it."""

    manifest = {
        "version": version,
        "flexdamage_version": __version__,
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "description": "Flexible damage function parameters for climate impact assessment",
        "license": "CC-BY-4.0",
        "datasets": [],
        "files": [],
        "statistics": {
            "total_datasets": len(datasets),
            "total_files": len(zip_contents),
            "sectors": list(set(d["sector"] for d in datasets)),
        },
    }
    if run:
        manifest["run"] = run
        manifest["constraint_preset"] = RUNS[run]

    # Add dataset summaries
    for d in sorted(datasets, key=lambda x: (x["sector"], x["subsector"])):
        manifest["datasets"].append({
            "sector": d["sector"],
            "subsector": d["subsector"],
            "layer": d.get("layer"),
            "resolution": d["resolution"],
            "path": f"{dataset_dir(d)}/",
            "gamma": d.get("gamma"),
            "gamma_se": d.get("gamma_se"),
            "r_squared": d.get("r_squared"),
            "n_obs": d.get("n_obs"),
            "n_regions": d.get("n_regions"),
            "n_quantiles": d.get("n_quantiles"),
            "flexdamage_version": d.get("flexdamage_version"),
        })

    # Add file details
    for f in zip_contents:
        manifest["files"].append({
            "path": f["archive_path"],
            "size_bytes": f["size"],
            "sha256": f["sha256"],
            "sector": f.get("sector"),
            "subsector": f.get("subsector"),
            "filetype": f.get("filetype"),
        })

    return manifest


def build_zip(
    input_dir: Path,
    version: str,
    output_dir: Path,
    datasets: List[dict],
    run: Optional[str] = None,
) -> Tuple[Path, List[dict], str]:
    """
    Build the structured ZIP file. With a run, its texts and its manifest name it.

    Returns (zip_path, zip_contents, manifest_json).
    """
    base_dir = archive_name(version, run)
    zip_path = output_dir / f"{base_dir}.zip"

    zip_contents = []

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # Add each dataset
        for d in datasets:
            sector = d["sector"]
            subsector = d["subsector"]
            dir_path = f"{base_dir}/{dataset_dir(d)}"

            # Add CSV
            if d["csv_path"]:
                archive_path = f"{dir_path}/regional_parameters.csv"
                content = d["csv_path"].read_bytes()
                zf.writestr(archive_path, content)
                zip_contents.append({
                    "archive_path": archive_path,
                    "size": len(content),
                    "sha256": compute_sha256_bytes(content),
                    "sector": sector,
                    "subsector": subsector,
                    "filetype": "regional_parameters",
                })

            # Add global_results.json
            if d["global_path"]:
                archive_path = f"{dir_path}/global_results.json"
                content = d["global_path"].read_bytes()
                zf.writestr(archive_path, content)
                zip_contents.append({
                    "archive_path": archive_path,
                    "size": len(content),
                    "sha256": compute_sha256_bytes(content),
                    "sector": sector,
                    "subsector": subsector,
                    "filetype": "global_results",
                })

            # Add metadata.json
            if d["meta_path"]:
                archive_path = f"{dir_path}/metadata.json"
                content = d["meta_path"].read_bytes()
                zf.writestr(archive_path, content)
                zip_contents.append({
                    "archive_path": archive_path,
                    "size": len(content),
                    "sha256": compute_sha256_bytes(content),
                    "sector": sector,
                    "subsector": subsector,
                    "filetype": "metadata",
                })

        # Per-(sector, sub, resolution) README inclusion removed. We ship a
        # single sector README that covers IR + country in one document,
        # generated below.

        # Add per-sector README files
        sectors_with_data = set(d["sector"] for d in datasets)
        for sector in sectors_with_data:
            sector_readme = generate_sector_readme(sector, datasets)
            if sector_readme:
                readme_path = f"{base_dir}/{sector}/README.md"
                zf.writestr(readme_path, sector_readme)
                zip_contents.append({
                    "archive_path": readme_path,
                    "size": len(sector_readme),
                    "sha256": compute_sha256_bytes(sector_readme.encode()),
                    "sector": sector,
                    "subsector": None,
                    "filetype": "sector_readme",
                })

        # Add top-level README to ZIP
        top_readme = generate_readme(version, datasets, run)
        top_readme_path = f"{base_dir}/README.md"
        zf.writestr(top_readme_path, top_readme)
        zip_contents.append({
            "archive_path": top_readme_path,
            "size": len(top_readme),
            "sha256": compute_sha256_bytes(top_readme.encode()),
            "sector": None,
            "subsector": None,
            "filetype": "readme",
        })

        # Create empty placeholder directories for future sectors. Skip
        # `agriculture_value` (agval): no empty folder is made for it. With
        # layers the resolution is one level further down, so none is made.
        layered = any(d.get("layer") for d in datasets)
        for sector, config in SECTORS.items():
            if layered or sector == "agriculture_value" or sector.startswith("agval"):
                continue
            for res in config["resolutions"]:
                placeholder_path = f"{base_dir}/{sector}/{res}/.gitkeep"
                if not any(c["archive_path"].startswith(f"{base_dir}/{sector}/{res}/")
                          for c in zip_contents):
                    zf.writestr(placeholder_path, "")

        # Add Impact Regions shapefile
        shapefile_added = False
        if IR_SHAPEFILE.exists():
            shapefile_dir = IR_SHAPEFILE.parent
            shapefile_stem = IR_SHAPEFILE.stem
            shapefile_extensions = [".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx"]
            for ext in shapefile_extensions:
                src_file = shapefile_dir / f"{shapefile_stem}{ext}"
                if src_file.exists():
                    archive_path = f"{base_dir}/shapefiles/impact_regions{ext}"
                    content = src_file.read_bytes()
                    zf.writestr(archive_path, content)
                    zip_contents.append({
                        "archive_path": archive_path,
                        "size": len(content),
                        "sha256": compute_sha256_bytes(content),
                        "sector": None,
                        "subsector": None,
                        "filetype": "shapefile",
                    })
                    shapefile_added = True
            logger.info(f"Added shapefile ({sum(1 for e in shapefile_extensions if (shapefile_dir / f'{shapefile_stem}{e}').exists())} files)")
        else:
            logger.warning(f"Shapefile not found: {IR_SHAPEFILE}")

        # Generate and add manifest.json inside zip
        manifest = generate_manifest(version, datasets, zip_contents, run)
        manifest_json = json.dumps(manifest, indent=2)
        manifest_path = f"{base_dir}/manifest.json"
        zf.writestr(manifest_path, manifest_json)
        zip_contents.append({
            "archive_path": manifest_path,
            "size": len(manifest_json),
            "sha256": compute_sha256_bytes(manifest_json.encode()),
            "sector": None,
            "subsector": None,
            "filetype": "manifest",
        })

    return zip_path, zip_contents, manifest_json


def zip_is_fresh(zip_path: Path, datasets: List[dict]) -> bool:
    """Check that the ZIP exists and is newer than every input file."""
    if not zip_path.exists():
        return False
    zip_mtime = zip_path.stat().st_mtime
    inputs = [p for d in datasets
              for p in (d["csv_path"], d["global_path"], d["meta_path"]) if p]
    return not any(p.stat().st_mtime > zip_mtime for p in inputs)


def ready_archive(
    input_dir: Path,
    version: str,
    output_dir: Path,
    datasets: List[dict],
    run: Optional[str] = None,
    rebuild: bool = False,
) -> Tuple[Path, List[dict], str]:
    """
    Return the archive of a run, built now unless a ZIP newer than every input is there.

    Returns (zip_path, zip_contents, manifest_json).
    """
    name = archive_name(version, run)
    expected_zip = output_dir / f"{name}.zip"
    if not rebuild and zip_is_fresh(expected_zip, datasets):
        size = format_size(expected_zip.stat().st_size)
        logger.info(f"Reusing existing ZIP: {expected_zip} ({size})")
        # The contents and the manifest are read back from the existing zip
        zip_contents = []
        with zipfile.ZipFile(expected_zip, "r") as zf:
            for entry in zf.namelist():
                info = zf.getinfo(entry)
                if not info.is_dir():
                    zip_contents.append({
                        "archive_path": entry,
                        "size": info.file_size,
                        "sha256": None,  # not computed again, the draft upload does not need it
                        "sector": None,
                        "subsector": None,
                        "filetype": None,
                    })
            manifest_json = zf.read(f"{name}/manifest.json").decode()
        return expected_zip, zip_contents, manifest_json

    logger.info("Building ZIP file...")
    zip_path, zip_contents, manifest_json = build_zip(input_dir, version, output_dir, datasets, run)
    logger.info(f"Created {zip_path} ({format_size(zip_path.stat().st_size)})")
    return zip_path, zip_contents, manifest_json


def build_zenodo_metadata(
    version: str, readme_content: str, datasets: List[dict], two_runs: bool = False
) -> dict:
    """Build Zenodo deposit metadata. With two runs, the description names both archives."""
    period_start, period_end = reference_period(datasets)

    description = (
        "Region-specific damage function parameters estimated from projected "
        "climate impact data. A distinct emulation function is calibrated for "
        "each region, with globally common income elasticities capturing the "
        "benefits of income-driven adaptation. The damage function takes the "
        "form D_it = (alpha_i * T_t + beta_i * T_t^2) * Y_it^gamma, where T "
        f"is global mean temperature anomaly relative to the {period_start} to {period_end} climatology (degrees C), "
        "Y is GDP per capita, and gamma is the income elasticity. Parameters "
        "are provided at impact region and country resolution with 19 gamma "
        "quantiles per region for uncertainty propagation."
    )
    if two_runs:
        description += (
            " The record has two archives of the same datasets: the main one, with "
            "every region fitted without constraints, and a second one, named "
            "constrained, with the bound of release 1.3.1 on beta."
        )

    return {
        "title": "Flexible Damage Function Parameters for Climate Impact Assessment",
        "description": description,
        "upload_type": "dataset",
        "version": version,
        "access_right": "open",
        "license": "cc-by-4.0",
        "creators": [
            {"name": "Climate Impact Lab"}
        ],
        "keywords": [
            "climate change",
            "damage functions",
            "integrated assessment models",
            "social cost of carbon",
            "agriculture",
            "climate economics",
            "econometrics",
        ],
        "related_identifiers": [],
        "notes": release_note(version),
    }


# Zenodo API functions

def delete_deposit(token: str, api_url: str, deposit_id: int) -> bool:
    """Delete an existing draft deposit."""
    response = requests.delete(
        f"{api_url}/deposit/depositions/{deposit_id}",
        params={"access_token": token},
    )
    if response.status_code == 204:
        return True
    elif response.status_code == 404:
        return False
    else:
        response.raise_for_status()
        return False


def create_deposit(token: str, api_url: str, metadata: dict) -> dict:
    """Create a new deposit on Zenodo."""
    response = requests.post(
        f"{api_url}/deposit/depositions",
        params={"access_token": token},
        json={"metadata": metadata},
        headers={"Content-Type": "application/json"},
    )
    response.raise_for_status()
    return response.json()


def create_new_version(token: str, api_url: str, parent_id: int) -> dict:
    """
    Create a new version of an existing PUBLISHED deposit, linked via concept DOI.

    Zenodo returns the new draft deposit object, including its bucket URL for
    uploading files. The new draft shares a concept DOI with `parent_id`, so
    once published, the concept DOI resolves to the latest version.
    """
    # Step 1: trigger newversion action on parent
    r = requests.post(
        f"{api_url}/deposit/depositions/{parent_id}/actions/newversion",
        params={"access_token": token},
    )
    r.raise_for_status()
    parent = r.json()
    # The new draft URL is in latest_draft
    draft_url = parent["links"]["latest_draft"]
    # Fetch it
    r2 = requests.get(draft_url, params={"access_token": token})
    r2.raise_for_status()
    draft = r2.json()
    # New drafts inherit the parent's files. Delete them so we can upload fresh.
    for f in draft.get("files", []):
        fid = f["id"]
        rd = requests.delete(
            f"{api_url}/deposit/depositions/{draft['id']}/files/{fid}",
            params={"access_token": token},
        )
        rd.raise_for_status()
    # Re-fetch to get an updated (empty-files) view
    r3 = requests.get(draft_url, params={"access_token": token})
    r3.raise_for_status()
    return r3.json()


def update_deposit_metadata(token: str, api_url: str, deposit_id: int, metadata: dict) -> dict:
    """Update metadata on an existing draft deposit."""
    r = requests.put(
        f"{api_url}/deposit/depositions/{deposit_id}",
        params={"access_token": token},
        json={"metadata": metadata},
        headers={"Content-Type": "application/json"},
    )
    r.raise_for_status()
    return r.json()


def upload_file_to_bucket(token: str, bucket_url: str, filename: str, data: bytes) -> dict:
    """Upload a file to a deposit bucket."""
    response = requests.put(
        f"{bucket_url}/{filename}",
        params={"access_token": token},
        data=data,
    )
    response.raise_for_status()
    return response.json()


def upload_file_from_path(token: str, bucket_url: str, file_path: Path, filename: str) -> dict:
    """Upload a file from disk to a deposit bucket."""
    with open(file_path, "rb") as f:
        response = requests.put(
            f"{bucket_url}/{filename}",
            params={"access_token": token},
            data=f,
        )
    response.raise_for_status()
    return response.json()


def publish_deposit(token: str, api_url: str, deposit_id: int) -> dict:
    """Publish a deposit."""
    response = requests.post(
        f"{api_url}/deposit/depositions/{deposit_id}/actions/publish",
        params={"access_token": token},
    )
    response.raise_for_status()
    return response.json()


def main():
    parser = argparse.ArgumentParser(
        description="Upload FlexDamage parameters to Zenodo",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    # Build ZIP only
    python scripts/zenodo_upload.py --build \\
        --input-dir /path/to/parameters --version 1.0.0-alpha

    # Preview upload
    python scripts/zenodo_upload.py --sandbox --dry-run --version 1.0.0-alpha \\
        --input-dir /path/to/parameters

    # Upload to sandbox
    python scripts/zenodo_upload.py --sandbox --draft --version 1.0.0-alpha \\
        --input-dir /path/to/parameters

    # Publish
    python scripts/zenodo_upload.py --sandbox --publish

    # Delete draft
    python scripts/zenodo_upload.py --sandbox --delete 473052
        """,
    )

    parser.add_argument("--sandbox", action="store_true",
                        help="Use Zenodo sandbox for testing")
    parser.add_argument("--build", action="store_true",
                        help="Build ZIP file only (no upload)")
    parser.add_argument("--draft", action="store_true",
                        help="Create/update draft without publishing")
    parser.add_argument("--publish", action="store_true",
                        help="Publish existing draft")
    parser.add_argument("--delete", type=int, metavar="ID",
                        help="Delete an existing draft deposit")
    parser.add_argument("--new-version-of", type=int, metavar="ID",
                        help="Create a new version linked to an existing published record. "
                             "Produces a draft that shares the concept DOI. Use with --draft.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview what would be uploaded")
    parser.add_argument("--version", type=str,
                        help="Version string (e.g., 1.0.0-alpha)")
    parser.add_argument("--input-dir", type=str, default="./parameters",
                        help="Directory containing parameter files")
    parser.add_argument("--constrained-dir", type=str,
                        help="Directory of the same datasets fitted with the preset bounds. "
                             "The record then has two archives: the main one from --input-dir, "
                             "fitted without constraints, and a second one named constrained")
    parser.add_argument("--output-dir", type=str, default=".",
                        help="Directory to write ZIP file")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Verbose logging")

    args = parser.parse_args()

    _load_env()
    setup_logging(level=logging.INFO if args.verbose else logging.WARNING)
    logger.setLevel(logging.INFO)

    # Validate arguments
    if not any([args.build, args.draft, args.publish, args.delete, args.dry_run]):
        parser.error("Must specify --build, --draft, --publish, --delete, or --dry-run")

    if (args.build or args.draft or args.dry_run) and not args.version:
        parser.error("--version required")

    # Handle delete
    if args.delete:
        if not HAS_REQUESTS:
            logger.error("requests library required: pip install requests")
            sys.exit(1)

        api_url = get_api_url(args.sandbox)
        token = get_token(args.sandbox)

        logger.info(f"Deleting deposit {args.delete}...")
        if delete_deposit(token, api_url, args.delete):
            print(f"Deleted deposit {args.delete}")
            state = load_state()
            if state.get("deposit_id") == args.delete:
                state.pop("deposit_id", None)
                save_state(state)
        else:
            print(f"Deposit {args.delete} not found")
        return

    # Handle publish
    if args.publish:
        if not HAS_REQUESTS:
            logger.error("requests library required: pip install requests")
            sys.exit(1)

        state = load_state()
        if not state.get("deposit_id"):
            logger.error("No draft to publish. Run with --draft first.")
            sys.exit(1)

        api_url = get_api_url(args.sandbox)
        token = get_token(args.sandbox)
        deposit_id = state["deposit_id"]

        logger.info(f"Publishing deposit {deposit_id}...")
        result = publish_deposit(token, api_url, deposit_id)

        print("\n" + "=" * 70)
        print("Published!")
        print("=" * 70)
        print(f"  DOI: {result.get('doi')}")
        print(f"  URL: {result['links']['html']}")
        print("=" * 70)

        state.pop("deposit_id", None)
        save_state(state)
        return

    # For build, draft, dry-run: need input directory
    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        logger.error(f"Input directory not found: {input_dir}")
        sys.exit(1)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Collect datasets
    try:
        datasets = collect_datasets(input_dir)
    except ValueError as e:
        logger.error(str(e))
        sys.exit(1)
    if not datasets:
        logger.error(f"No datasets found in {input_dir}")
        sys.exit(1)

    logger.info(f"Found {len(datasets)} datasets")

    # With a second folder the record has two archives: the main one, the
    # unconstrained run, and the same datasets fitted with the preset bounds
    run = None
    second = None
    if args.constrained_dir:
        constrained_dir = Path(args.constrained_dir)
        if not constrained_dir.is_dir():
            logger.error(f"Input directory not found: {constrained_dir}")
            sys.exit(1)
        run = "unconstrained"
        try:
            second = collect_datasets(constrained_dir)
            check_run(datasets, "unconstrained")
            check_run(second, "constrained")
            check_same_datasets(datasets, second)
        except ValueError as e:
            logger.error(str(e))
            sys.exit(1)

    # Generate README
    readme_content = generate_readme(args.version, datasets, run)

    # Build ZIP. Skip if a fresh one already exists (saves ~2 min on re-runs).
    # "Fresh" means the zip exists AND is newer than every input file.
    zip_path, zip_contents, manifest_json = ready_archive(
        input_dir, args.version, output_dir, datasets, run, rebuild=args.build
    )
    zip_size = zip_path.stat().st_size
    archives = [zip_path]
    if second is not None:
        second_zip, _, _ = ready_archive(
            constrained_dir, args.version, output_dir, second, "constrained", rebuild=args.build
        )
        archives.append(second_zip)

    # Build only
    if args.build:
        # Also write README and manifest to output dir
        readme_path = output_dir / "README.md"
        manifest_path = output_dir / "manifest.json"

        readme_path.write_text(readme_content)
        manifest_path.write_text(manifest_json)

        print("\n" + "=" * 70)
        print("Build Complete")
        print("=" * 70)
        for archive in archives:
            print(f"  ZIP: {archive} ({format_size(archive.stat().st_size)})")
        print(f"  README: {readme_path}")
        print(f"  Manifest: {manifest_path}")
        print(f"  Datasets: {len(datasets)}")
        print(f"  Files in ZIP: {len(zip_contents)}")
        print("=" * 70)
        return

    # Dry run
    if args.dry_run:
        print(f"\nDry run for version {args.version}")
        print("=" * 80)

        # Datasets table
        print(f"\nDatasets ({len(datasets)}):\n")
        print(f"  {'Sector':<12} {'Subsector':<15} {'Gamma':>8} {'SE':>8} {'R2':>7} {'Regions':>10}")
        print(f"  {'-'*12} {'-'*15} {'-'*8} {'-'*8} {'-'*7} {'-'*10}")
        for d in sorted(datasets, key=lambda x: (x["sector"], x["subsector"])):
            gamma = f"{d['gamma']:.4f}" if d.get("gamma") else "--"
            se = f"{d['gamma_se']:.4f}" if d.get("gamma_se") else "--"
            r2 = f"{d['r_squared']:.3f}" if d.get("r_squared") else "--"
            regions = f"{d['n_regions']:,}" if d.get("n_regions") else "--"
            print(f"  {d['sector']:<12} {d['subsector']:<15} {gamma:>8} {se:>8} {r2:>7} {regions:>10}")

        # Upload summary
        print(f"\nFiles to upload:\n")
        print(f"  {'File':<50} {'Size':>12}")
        print(f"  {'-'*50} {'-'*12}")
        print(f"  {'README.md':<50} {'~15 KB':>12}")
        print(f"  {'manifest.json':<50} {'~5 KB':>12}")
        for archive in archives:
            print(f"  {archive.name:<50} {format_size(archive.stat().st_size):>12}")
        print(f"  {'-'*50} {'-'*12}")

        # ZIP contents
        print(f"\nZIP contents ({len(zip_contents)} files):\n")
        for c in sorted(zip_contents, key=lambda x: x["archive_path"])[:20]:
            print(f"  {c['archive_path']:<60} {format_size(c['size']):>10}")
        if len(zip_contents) > 20:
            print(f"  ... and {len(zip_contents) - 20} more files")

        print("\n" + "=" * 80)
        base = "sandbox.zenodo.org" if args.sandbox else "zenodo.org"
        print(f"\nWould upload to: https://{base}")
        print("=" * 80)
        return

    # Draft upload
    if args.draft:
        if not HAS_REQUESTS:
            logger.error("requests library required: pip install requests")
            sys.exit(1)

        api_url = get_api_url(args.sandbox)
        token = get_token(args.sandbox)

        zenodo_metadata = build_zenodo_metadata(
            args.version, readme_content, datasets, two_runs=second is not None
        )

        if args.new_version_of:
            logger.info(f"Creating NEW VERSION of existing record {args.new_version_of}...")
            deposit = create_new_version(token, api_url, args.new_version_of)
            deposit_id = deposit["id"]
            # Apply updated metadata (version string, etc.)
            update_deposit_metadata(token, api_url, deposit_id, zenodo_metadata)
            logger.info(f"Linked to concept DOI of {args.new_version_of}. New draft id: {deposit_id}")
        else:
            logger.info("Creating Zenodo deposit (new record)...")
            deposit = create_deposit(token, api_url, zenodo_metadata)
            deposit_id = deposit["id"]

        bucket_url = deposit["links"]["bucket"]

        logger.info(f"Deposit ID: {deposit_id}")

        # Upload README
        logger.info("Uploading README.md...")
        upload_file_to_bucket(token, bucket_url, "README.md", readme_content.encode())

        # Upload manifest
        logger.info("Uploading manifest.json...")
        upload_file_to_bucket(token, bucket_url, "manifest.json", manifest_json.encode())

        # Upload ZIP, and the ZIP of the constrained run when there is one
        for archive in archives:
            logger.info(f"Uploading {archive.name} ({format_size(archive.stat().st_size)})...")
            upload_file_from_path(token, bucket_url, archive, archive.name)

        # Save state
        state = load_state()
        state["deposit_id"] = deposit_id
        state["sandbox"] = args.sandbox
        state["version"] = args.version
        state["uploaded_at"] = datetime.utcnow().isoformat()
        save_state(state)

        # Print result
        base_url = "sandbox.zenodo.org" if args.sandbox else "zenodo.org"
        print("\n" + "=" * 70)
        print("Draft Created")
        print("=" * 70)
        print(f"  Deposit ID: {deposit_id}")
        print(f"  Version: {args.version}")
        print(f"  Datasets: {len(datasets)}")
        print(f"  Review at: https://{base_url}/uploads/{deposit_id}")
        print(f"\n  To publish:")
        print(f"    python scripts/zenodo_upload.py {'--sandbox ' if args.sandbox else ''}--publish")
        print("=" * 70)


if __name__ == "__main__":
    main()
