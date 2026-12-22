"""
Parameter export: Regional results to standardized CSV + JSON files.

Output files (per sector/subsector):
    {sector}__{subsector}__regional_parameters.csv   13-column parameter file
    {sector}__{subsector}__global_results.json       gamma estimation results
    {sector}__{subsector}__metadata.json             run configuration and statistics

With sector.layer set, the names are {sector}__{subsector}__{layer}__...

CSV format (13 columns, one row per region x gamma quantile):
    region      : VARCHAR   region identifier
    gamma       : DOUBLE    gamma quantile value used
    alpha       : DOUBLE    linear temperature coefficient
    beta        : DOUBLE    quadratic temperature coefficient
    sigma11     : DOUBLE    variance of alpha
    sigma12     : DOUBLE    covariance of alpha, beta
    sigma22     : DOUBLE    variance of beta
    rho         : DOUBLE    correlation with global residuals
    zeta        : DOUBLE    slope of |residuals| vs T, through the origin
    eta         : DOUBLE    spread of |residuals| around zeta * T
    rsqr1       : DOUBLE    R^2 of regional polynomial fit
    rsqr2       : DOUBLE    R^2 of error term fit
    quantile    : DOUBLE    probability of the gamma quantile of the row

quantile is written when output.quantile_column is set, as in every config of
release 2.0.0; without it the file has the first 12 columns.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Union

import pandas as pd

from .. import __version__
from ..config import RunConfig

logger = logging.getLogger(__name__)

# Standard column order for output CSV
PARAMETER_COLUMNS = [
    "region",
    "gamma",
    "alpha",
    "beta",
    "sigma11",
    "sigma12",
    "sigma22",
    "rho",
    "zeta",
    "eta",
    "rsqr1",
    "rsqr2",
]

# Optional 13th column, the probability of the gamma quantile of the row
QUANTILE_COLUMN = "quantile"


def export_parameters(
    regional_results: pd.DataFrame,
    global_results: Dict,
    config: RunConfig,
    output_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Path]:
    """
    Export estimation results to standardized CSV and JSON files.

    Creates three output files:

    - ``{sector}__{subsector}__regional_parameters.csv`` - 12-column parameter file
    - ``{sector}__{subsector}__global_results.json`` - Gamma estimation results
    - ``{sector}__{subsector}__metadata.json`` - Run configuration and statistics

    Parameters
    ----------
    regional_results : pandas.DataFrame
        Regional parameters for all gamma quantiles.
    global_results : dict
        Global estimation results from estimate_gamma().
    config : RunConfig
        Pipeline configuration.
    output_dir : str or Path, optional
        Output directory. Defaults to config.output.parameters_dir.

    Returns
    -------
    dict
        Paths to output files:

        - csv : Path - Regional parameters CSV
        - global_json : Path - Global results JSON
        - metadata_json : Path - Run metadata JSON
    """
    if output_dir is None:
        output_dir = Path(config.output.parameters_dir)
    else:
        output_dir = Path(output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)

    # Generate output filename base: sector__subsector
    filename_base = config.output_filename_base

    # Define paths
    csv_path = output_dir / f"{filename_base}__regional_parameters.csv"
    global_json_path = output_dir / f"{filename_base}__global_results.json"
    metadata_json_path = output_dir / f"{filename_base}__metadata.json"

    # Ensure all required columns exist
    df = regional_results.copy()

    columns = list(PARAMETER_COLUMNS)
    if config.output.quantile_column:
        columns.append(QUANTILE_COLUMN)

    missing = [col for col in columns if col not in df.columns]
    if missing:
        raise ValueError(f"Regional results are missing columns: {missing}")

    # Count the quantiles by their probability where the rows have it,
    # since a fixed gamma has the same value in every quantile
    if QUANTILE_COLUMN in df.columns:
        n_quantiles = df[QUANTILE_COLUMN].nunique()
    else:
        n_quantiles = df["gamma"].nunique()

    # Select and order columns
    df = df[columns]

    # Write CSV
    df.to_csv(csv_path, index=False, float_format="%.10g")

    n_regions = df["region"].nunique()

    # Rows whose fit sits on a constraint, where the regional step marked them
    n_constrained_rows = None
    n_constrained_regions = None
    if "constrained" in regional_results.columns:
        on_constraint = regional_results["constrained"].astype(bool)
        n_constrained_rows = int(on_constraint.sum())
        n_constrained_regions = int(regional_results.loc[on_constraint, "region"].nunique())

    # Regions whose residuals do not vary, where the error step marked them
    n_no_variation_regions = None
    if "no_variation" in regional_results.columns:
        flat = regional_results["no_variation"].fillna(False).astype(bool)
        n_no_variation_regions = int(regional_results.loc[flat, "region"].nunique())
    n_rows = len(df)

    logger.info(f"Exported {n_rows} rows ({n_regions} regions × {n_quantiles} quantiles) to {csv_path}")

    # Write global results JSON
    global_results_data = {
        "gamma": global_results.get("gamma"),
        "gamma_se": global_results.get("gamma_se"),
        "gamma_se_iid": global_results.get("gamma_se_iid"),
        "gamma_se_hc1": global_results.get("gamma_se_hc1"),
        "gamma_se_clustered": global_results.get("gamma_se_clustered"),
        "r_squared": global_results.get("r_squared"),
        "n_obs": global_results.get("n_obs"),
        "n_fe_groups": global_results.get("n_fe_groups"),
        "gamma_quantiles": global_results.get("gamma_quantiles", []),
    }
    # Keys that exist only when an option of the gamma step is set
    for key in ("gamma_fitted", "gamma_comparison", "gamma_band"):
        if key in global_results:
            global_results_data[key] = global_results[key]

    with open(global_json_path, "w") as f:
        json.dump(global_results_data, f, indent=2, default=str)

    logger.info(f"Exported global results to {global_json_path}")

    # Prepare metadata
    metadata = {
        "flexdamage_version": __version__,
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "run": {
            "name": config.run.name,
            "description": config.run.description,
        },
        "sector": config.sector.model_dump(exclude_none=True),
        "data": {
            "source": config.data.source,
            "columns": {
                "y": config.data.columns.y,
                "temperature": config.data.columns.temperature,
                "income": config.data.columns.income,
                "weight": config.data.columns.weight,
                "scenario_columns": config.data.columns.scenario_columns,
                "cluster": config.data.columns.cluster,
                "comparison_temperature": config.data.columns.comparison_temperature,
            },
            "income_is_log": config.data.income_is_log,
            # Only where the config sets it, as the pipeline does not read collapse_mc
            "collapse_mc": (
                config.data.collapse_mc if "collapse_mc" in config.data.model_fields_set else None
            ),
            "temperature_reference_period": list(config.data.temperature_reference_period),
            "comparison_temperature_reference_period": (
                config.data.comparison_temperature_reference_period
            ),
        },
        "estimation": {
            "formula": config.estimation.formula,
            "gamma_method": config.estimation.gamma.method,
            "temperature_bins": config.estimation.gamma.temperature_bins,
            "n_quantiles": config.estimation.gamma.n_quantiles,
            "min_observations": config.estimation.regional.min_observations,
            "trim_percentile": config.estimation.gamma.trim_percentile,
            "include_sign_in_fe": config.estimation.gamma.include_sign_in_fe,
            "gamma_backend": global_results.get("backend"),
            "gamma_dependent": global_results.get("dependent"),
            "gamma_fixed": config.estimation.gamma.fixed,
            "gamma_fixed_se": config.estimation.gamma.fixed_se,
            "gamma_bounds_class": config.estimation.gamma.bounds.unit_class,
            "gamma_cluster": global_results.get("cluster"),
            "gamma_n_zero_dropped": global_results.get("n_zero_dropped"),
            "gamma_negative_weight_share": global_results.get("negative_weight_share"),
            "ridge_lambda": config.estimation.regional.ridge_lambda,
            "constraint_preset": config.estimation.constraint_preset,
            "constraints": _constraints_for_metadata(config),
        },
        "output": {"quantile_column": config.output.quantile_column},
        "output_stats": {
            "n_regions": n_regions,
            "n_gamma_quantiles": n_quantiles,
            "n_rows": n_rows,
            "n_constrained_rows": n_constrained_rows,
            "n_constrained_regions": n_constrained_regions,
            "n_no_variation_regions": n_no_variation_regions,
        },
        "summary_statistics": _compute_summary_stats(df),
    }

    # Write metadata JSON
    with open(metadata_json_path, "w") as f:
        json.dump(metadata, f, indent=2, default=str)

    logger.info(f"Exported metadata to {metadata_json_path}")

    # Write per-sector README documenting units, methodology, file layout
    readme_path = output_dir / f"{filename_base}__README.md"
    readme_path.write_text(_render_readme(filename_base, metadata, global_results_data))
    logger.info(f"Exported README to {readme_path}")

    return {
        "csv": csv_path,
        "global_json": global_json_path,
        "metadata_json": metadata_json_path,
        "readme": readme_path,
    }


def _constraints_for_metadata(config: RunConfig) -> list:
    """Return the bounds of the fit, or its rules with the rules preset."""
    estimation = config.estimation
    if estimation.constraint_preset == "rules":
        return [rule.model_dump(exclude_none=True) for rule in estimation.constraints.rules]
    return [
        {"parameter": c.parameter, "type": c.type, "value": c.value}
        for c in estimation.constraint_bounds
    ]


def _constraint_line(constraint: Dict) -> str:
    """Return the README line of a bound or of a rule."""
    if "id" in constraint:
        details = ", ".join(
            f"{key} {value}" for key, value in constraint.items() if key not in ("id", "type")
        )
        line = f"  - {constraint['id']}: {constraint['type']}"
        return line + (f" ({details})" if details else "")
    return (
        f"  - {constraint.get('parameter')}: {constraint.get('type')} {constraint.get('value')}"
    )


def _render_readme(filename_base: str, metadata: Dict, global_results: Dict) -> str:
    """Build a Markdown README summarising units, methodology, and file layout
    so an external user opening the parameter bundle has full context without
    having to read the codebase."""
    sec = metadata.get("sector", {})
    data = metadata.get("data", {})
    est = metadata.get("estimation", {})
    out = metadata.get("output_stats", {})
    name = sec.get("name", "?")
    sub = sec.get("subsector", "?")
    resolution = sec.get("resolution", "ir")
    units = sec.get("units", "(missing, please file an issue)")
    units_desc = sec.get("units_description", "(missing, please file an issue)")
    period_start, period_end = data.get("temperature_reference_period", (1986, 2005))
    formula = est.get("formula", "alpha * T + beta * T**2")
    constraints = est.get("constraints", [])
    n_reg = out.get("n_regions", "?")
    n_q = out.get("n_gamma_quantiles", "?")
    gamma = global_results.get("gamma")
    gamma_se = global_results.get("gamma_se")
    r2 = global_results.get("r_squared")

    fitted = global_results.get("gamma_fitted")
    if fitted:
        given_se = f" with SE {gamma_se:.4g}" if gamma_se else ""
        gamma_line = (
            f"- **Gamma:** {gamma:.6g}, fixed by the config{given_se} "
            f"(fitted: {fitted['gamma']:.6g}, SE: {fitted['gamma_se']:.4g})"
        )
    else:
        se_text = f" (SE: {gamma_se:.4g})" if gamma_se else ""
        gamma_line = f"- **Globally-fitted gamma:** {gamma:.6g}{se_text}"

    band = global_results.get("gamma_band")
    if band:
        if band["distance_se"] == 0:
            where = "gamma inside its expected range"
        elif band["distance_se"] is None:
            where = "gamma outside its expected range"
        else:
            where = f"gamma {band['distance_se']:.1f} standard errors outside its expected range"
        if band["class"] == "open":
            where = "no expected range"
        flagged = " (flagged)" if band["flag"] else ""
        gamma_line += f"\n- **Unit class:** {band['class']}, {where}{flagged}"

    quantile_name = ""
    quantile_row = ""
    if metadata.get("output", {}).get("quantile_column"):
        quantile_name = ", quantile"
        quantile_row = (
            "\n| `quantile` | Probability of the gamma quantile of this row. | dimensionless |"
        )

    constraint_lines = "\n".join(_constraint_line(c) for c in constraints) or "  (none)"

    return f"""# {name.title()} ({sub}): flexible damage function parameters

**Resolution:** {resolution.title()}
**Generated:** {metadata.get("generated_at", "(unknown)")}
**flexdamage version:** {metadata.get("flexdamage_version", "?")}

## Damage function

```
D(T, Y) = ({formula}) * Y^gamma
```

- **D**: outcome (units below).
- **T**: global mean temperature anomaly in degrees Celsius, relative to the {period_start} to {period_end} climatology.
- **Y**: GDP per capita, **2019 USD PPP** per person (`gdppc` of the CIL store `integration-econ-bc39.zarr`).
- **alpha**, **beta**: region-specific coefficients in this CSV.
- **gamma**: globally-fitted income elasticity (single value for this run, see `__global_results.json`).

## Outcome variable

- **Units:** `{units}`
- **Description:** {units_desc}

## Files in this bundle

| File | Contents |
|------|----------|
| `{filename_base}__regional_parameters.csv` | One row per (region, gamma quantile). Columns: region, gamma, alpha, beta, sigma11, sigma12, sigma22, rho, zeta, eta, rsqr1, rsqr2{quantile_name}. |
| `{filename_base}__global_results.json` | Globally-fitted gamma plus standard errors and 19 quantile values. |
| `{filename_base}__metadata.json` | Run configuration and summary statistics. |
| `{filename_base}__README.md` | This file. |

### Parameter columns (regional CSV)

| Column | Meaning | Units |
|--------|---------|-------|
| `region` | Hierarchical region code (resolution: {resolution}). | n/a |
| `gamma` | Income-elasticity quantile assigned to this row. | dimensionless |
| `alpha` | Linear-in-T coefficient. | `{units}` per degree Celsius, divided by Y^gamma |
| `beta` | Quadratic-in-T coefficient. | `{units}` per degree Celsius squared, divided by Y^gamma |
| `sigma11`, `sigma12`, `sigma22` | Variance of alpha, covariance of alpha and beta, variance of beta. | (alpha, beta) units squared |
| `rho` | Correlation between the residuals of this region and the global residuals. | dimensionless |
| `zeta` | Slope on T, fitted without intercept, of the absolute residual, or of sqrt(residual squared + (sdev / Y^gamma) squared) where the input has `sdev`. | `{units}` per degree Celsius, divided by Y^gamma |
| `eta` | Standard deviation of the same error around `zeta * T`. | `{units}`, divided by Y^gamma |
| `rsqr1` | R-squared of the polynomial fit of this region. | dimensionless |
| `rsqr2` | R-squared of the fit of `zeta`. | dimensionless |{quantile_row}

## Estimation summary

- **Regions:** {n_reg}
- **Gamma quantiles:** {n_q}
{gamma_line}
- **Global R²:** {r2:.4f}{'' if r2 is None else ''}
- **Constraints applied:**
{constraint_lines}
"""



def _compute_summary_stats(df: pd.DataFrame) -> Dict:
    """
    Compute summary statistics for parameter distributions.

    Returns dict with mean, median, std, min, max for key parameters.
    """
    stats = {}

    for col in ["alpha", "beta", "rho", "zeta", "eta", "rsqr1", "rsqr2"]:
        if col in df.columns:
            s = df[col].dropna()
            if len(s) > 0:
                stats[col] = {
                    "mean": float(s.mean()),
                    "median": float(s.median()),
                    "std": float(s.std()),
                    "min": float(s.min()),
                    "max": float(s.max()),
                    "n_valid": int(len(s)),
                }

    return stats


def load_parameters(path: Union[str, Path]) -> pd.DataFrame:
    """
    Load parameter CSV file.

    Args:
        path: Path to parameter CSV

    Returns:
        DataFrame with 12 columns, or 13 when the file has the quantile column
    """
    df = pd.read_csv(path)

    # Validate columns
    missing = set(PARAMETER_COLUMNS) - set(df.columns)
    if missing:
        logger.warning(f"Missing columns in {path}: {missing}")

    return df


def load_global_results(path: Union[str, Path]) -> Dict:
    """
    Load global results JSON file.

    Args:
        path: Path to global results JSON

    Returns:
        Global results dict with gamma, gamma_se, r_squared, etc.
    """
    with open(path, "r") as f:
        return json.load(f)


def load_metadata(path: Union[str, Path]) -> Dict:
    """
    Load metadata JSON file.

    Args:
        path: Path to metadata JSON

    Returns:
        Metadata dict
    """
    with open(path, "r") as f:
        return json.load(f)


def extract_global_results_from_metadata(metadata_path: Union[str, Path]) -> Dict:
    """
    Extract global results from old-format metadata JSON.

    Used for migrating old files that embedded global_results in metadata.

    Args:
        metadata_path: Path to old metadata JSON

    Returns:
        Global results dict
    """
    metadata = load_metadata(metadata_path)

    # Old format had global_results embedded in metadata
    if "global_results" in metadata:
        gr = metadata["global_results"]
        return {
            "gamma": gr.get("gamma"),
            "gamma_se": gr.get("gamma_se"),
            "gamma_se_iid": gr.get("gamma_se_iid"),
            "gamma_se_hc1": gr.get("gamma_se_hc1"),
            "gamma_se_clustered": gr.get("gamma_se_clustered"),
            "r_squared": gr.get("r_squared"),
            "n_obs": gr.get("n_obs"),
            "n_fe_groups": gr.get("n_fe_groups"),
            "gamma_quantiles": [],  # Old format didn't save quantiles
        }

    return {}
