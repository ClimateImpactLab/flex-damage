"""
FlexDamage v3 Configuration Schema.

Pydantic models for YAML configuration with validation.
Key changes from v2:
- scenario_columns: List[str] replaces separate rcp/ssp
- income_is_log: bool indicates if income is pre-logged
- No conditional column handling; standardize.py handles all that
"""

from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# =============================================================================
# Basic Settings
# =============================================================================


class RunSettings(BaseModel):
    """Run identification."""

    name: str = Field(..., description="Unique run identifier")
    description: str = Field("", description="Human-readable description")


class SectorSettings(BaseModel):
    """Sector metadata."""

    name: str = Field(..., description="Sector name: agriculture, mortality, energy, labor")
    subsector: str = Field(..., description="Subsector: corn, heat, total, high_risk, etc.")
    layer: Optional[Literal["physical", "valued"]] = Field(
        None,
        description="Result layer: physical or valued. Named in the result files when set.",
    )
    units: str = Field(
        "physical",
        description="Output units (e.g. 'physical', 'monetary', 'portion', 'deaths per 100k')",
    )
    adaptation: str = Field(
        "na",
        description="Adaptation assumption (e.g. 'na', 'with_costs', 'without_costs', 'fulladapt')",
    )
    units_description: Optional[str] = Field(
        None, description="Free-form description of the units / scaling of the outcome variable"
    )
    source_variable: Optional[str] = Field(
        None, description="Name of the raw nc4 variable that feeds the y column"
    )
    source_nc4_main: Optional[str] = Field(
        None, description="Filename of the main (full-adapt) nc4 used upstream"
    )
    source_nc4_hist: Optional[str] = Field(
        None, description="Filename of the histclim nc4 used upstream"
    )
    methodology_ref: Optional[str] = Field(
        None, description="Pointer to the methodology doc / section used"
    )
    resolution: Optional[str] = Field(
        None,
        description="Spatial resolution: 'ir' (default), 'country', etc. Reports use this to pick the correct shapefile.",
    )


# =============================================================================
# Data Settings
# =============================================================================


class ColumnMapping(BaseModel):
    """
    Maps source column names to standard internal names.

    After standardize.py, all data has these fixed columns:
    region, year, y, T, log_income, w, sdev, scenario, y_sign, cluster, T_comparison
    """

    # Required columns
    y: str = Field(..., description="Outcome variable column name")
    temperature: str = Field(..., description="Temperature anomaly column name")
    income: str = Field(..., description="GDP per capita column name")
    weight: str = Field(..., description="Population weight column name")
    region: str = Field(..., description="Region identifier column name")
    year: str = Field(..., description="Year column name")

    # Optional columns
    sdev: Optional[str] = Field(
        None,
        description="Column with the standard deviation of the outcome across the members "
        "behind each row, in the units of the outcome. It is added to the error that zeta "
        "and eta describe (NULL if unavailable)",
    )
    cluster: Optional[str] = Field(
        None, description="Column to cluster the gamma standard error by (NULL if unavailable)"
    )
    comparison_temperature: Optional[str] = Field(
        None,
        description="Temperature anomaly column relative to another reference period, "
                    "for a second gamma fit (NULL if unavailable)",
    )

    # Scenario handling: combine multiple columns into single "scenario" string
    scenario_columns: List[str] = Field(
        default_factory=list,
        description="Columns to concatenate into scenario identifier (e.g., ['rcp', 'ssp'])",
    )


class DataSettings(BaseModel):
    """Data source configuration."""

    source: str = Field(
        ..., description="Path to source data (zarr, parquet, csv, nc4), or a draws folder"
    )
    format: Optional[str] = Field(
        None,
        description="Data format (auto-detected from extension if not specified). "
                    "draws reads the leaves of a projection through a draws folder, "
                    "with the sums backend",
    )

    columns: ColumnMapping = Field(..., description="Column name mappings")

    # Income transformation
    income_is_log: bool = Field(
        False,
        description="Set True if income column is already log-transformed",
    )

    # Reference period of the temperature anomaly
    temperature_reference_period: Tuple[int, int] = Field(
        (1986, 2005),
        description="First and last year of the period the temperature column is relative to. "
                    "It is written to the output files and must match the input",
    )

    comparison_temperature_reference_period: Optional[Tuple[int, int]] = Field(
        None,
        description="First and last year of the period the comparison temperature column "
                    "is relative to",
    )

    # Optional external socioeconomic data
    socioeconomic_source: Optional[str] = Field(
        None,
        description="Path to external GDP/pop data if needs joining",
    )

    # MC ensemble handling: when False (default), preserve every batch x GCM
    # draw as a separate observation in the input parquet. When True, collapse
    # to a per-(rcp, ssp, model) scenario mean. CLI flags on builders override.
    collapse_mc: bool = Field(
        False,
        description="If True, collapse batch+GCM Monte Carlo draws to scenario means before estimation",
    )

    @model_validator(mode="after")
    def validate_reference_period(self) -> "DataSettings":
        start, end = self.temperature_reference_period
        if start > end:
            raise ValueError("temperature_reference_period must be [first year, last year]")
        period = self.comparison_temperature_reference_period
        if (self.columns.comparison_temperature is None) != (period is None):
            raise ValueError("comparison_temperature and its reference period go together")
        if period is not None and period[0] > period[1]:
            raise ValueError(
                "comparison_temperature_reference_period must be [first year, last year]"
            )
        return self


# =============================================================================
# Estimation Settings
# =============================================================================


class GammaBounds(BaseModel):
    """Expected range of gamma, given the unit class of the outcome."""

    model_config = ConfigDict(populate_by_name=True)

    unit_class: Optional[Literal["physical", "monetary", "open"]] = Field(
        None,
        alias="class",
        description="Unit class of the outcome: physical (gamma expected below 0), "
                    "monetary (between 0 and 1) or open (no expected range)",
    )


class GammaSettings(BaseModel):
    """Gamma (income elasticity) estimation settings."""

    method: Literal["fixed_effects", "ols"] = Field(
        "fixed_effects",
        description="Estimation method: fixed_effects (R reference) or simple ols",
    )

    dependent: Literal["levels", "log_abs"] = Field(
        "levels",
        description="Dependent variable: the outcome in levels, or the log of its absolute value. "
                    "With log_abs gamma is an elasticity and rows with a zero outcome are dropped",
    )

    fixed: Optional[float] = Field(
        None,
        description="Gamma to use in the regional step in place of the fitted one, "
                    "which is still reported",
    )

    fixed_se: Optional[float] = Field(
        None,
        ge=0,
        allow_inf_nan=False,
        description="Standard error of the fixed gamma, which its quantiles are taken with. "
                    "Without it they all equal the fixed gamma",
    )

    backend: Literal["pyfixest", "fixest", "sums"] = Field(
        "pyfixest",
        description="Backend for fixed-effects regression: pyfixest (Python, default), "
                    "fixest (R via subprocess; ~50-200x faster on large data, requires R + fixest + data.table + jsonlite installed) or "
                    "sums (the exact solution from sums by group and year, the rows stay in DuckDB, "
                    "and the regional step runs on sums too)",
    )

    temperature_bins: float = Field(
        0.5,
        gt=0,
        description="Temperature bin width for FE groups (°C)",
    )

    cluster_se: bool = Field(
        True,
        description="Use two-way clustered SE (Cameron, Gelbach & Miller 2011)",
    )

    include_sign_in_fe: bool = Field(
        True,
        description="Include sign(y) in FE group construction (matches R reference)",
    )

    n_quantiles: int = Field(
        19,
        ge=1,
        description="Number of gamma quantiles to estimate (19 = vigintiles)",
    )

    trim_percentile: float = Field(
        0.05,
        ge=0.0,
        lt=1.0,
        description="Trim bottom X% of |y| values before estimation",
    )

    bounds: GammaBounds = Field(default_factory=GammaBounds)

    @model_validator(mode="after")
    def validate_dependent(self) -> "GammaSettings":
        if self.dependent == "log_abs" and not self.include_sign_in_fe:
            raise ValueError("dependent 'log_abs' requires include_sign_in_fe")
        if self.bounds.unit_class is not None and self.dependent != "log_abs":
            raise ValueError("bounds.class requires dependent 'log_abs'")
        if self.fixed_se is not None and self.fixed is None:
            raise ValueError("fixed_se requires fixed")
        return self


class RegionalSettings(BaseModel):
    """Regional polynomial estimation settings."""

    min_observations: int = Field(
        10,
        ge=1,
        description="Minimum observations per region",
    )

    ridge_lambda: float = Field(
        1e-8,
        ge=0,
        description="Ridge regularization for numerical stability",
    )


class Constraint(BaseModel):
    """
    Parameter constraint specification.

    Examples:
    - beta <= 0 (concavity for agriculture): parameter="beta", type="max", value=0
    - beta >= 0 (convexity for mortality): parameter="beta", type="min", value=0
    """

    parameter: Literal["alpha", "beta"] = Field(..., description="Parameter to constrain")
    type: Literal["max", "min", "bounds"] = Field(..., description="Constraint type")
    value: Optional[float] = Field(
        None, description="Boundary value for max/min constraints"
    )
    min: Optional[float] = Field(None, description="Lower bound for bounds constraint")
    max: Optional[float] = Field(None, description="Upper bound for bounds constraint")

    @model_validator(mode="after")
    def validate_constraint(self) -> "Constraint":
        if self.type in ("max", "min") and self.value is None:
            raise ValueError(f"Constraint type '{self.type}' requires 'value'")
        if self.type == "bounds" and self.min is None and self.max is None:
            raise ValueError("Constraint type 'bounds' requires 'min' and/or 'max'")
        return self


class ConstraintRule(BaseModel):
    """
    One rule on the shape of the regional curve alpha * T + beta * T^2.

    Examples:
    - convex curve: type="convex"
    - beta between -1 and 0: type="coef_bound", coefficient="beta", min=-1, max=0
    - damages that do not fall between 0 and 6 degrees: type="monotone",
      direction="increasing", range=[0, 6]
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., description="Name of the rule, unique in the config")
    type: Literal["coef_sign", "coef_bound", "monotone", "convex", "concave"] = Field(
        ..., description="Kind of rule"
    )
    coefficient: Optional[Literal["alpha", "beta"]] = Field(
        None, description="Coefficient of a coef_sign or coef_bound rule"
    )
    sign: Optional[Literal["positive", "negative"]] = Field(
        None, description="Sign of the coefficient in a coef_sign rule"
    )
    min: Optional[float] = Field(None, description="Lower bound of a coef_bound rule")
    max: Optional[float] = Field(None, description="Upper bound of a coef_bound rule")
    direction: Optional[Literal["increasing", "decreasing"]] = Field(
        None, description="Direction of a monotone rule"
    )
    range: Optional[Tuple[float, float]] = Field(
        None, description="Lowest and highest temperature a monotone rule holds over"
    )
    groups: Optional[List[str]] = Field(
        None, description="Region groups the rule applies to (all regions if not set)"
    )

    @model_validator(mode="after")
    def validate_rule(self) -> "ConstraintRule":
        needed = {
            "coef_sign": {"coefficient", "sign"},
            "coef_bound": {"coefficient"},
            "monotone": {"direction", "range"},
            "convex": set(),
            "concave": set(),
        }[self.type]
        allowed = needed | ({"min", "max"} if self.type == "coef_bound" else set())
        given = {
            name for name in ("coefficient", "sign", "min", "max", "direction", "range")
            if getattr(self, name) is not None
        }
        if needed - given:
            raise ValueError(f"Rule '{self.id}' of type '{self.type}' requires {sorted(needed)}")
        if given - allowed:
            extra = sorted(given - allowed)
            raise ValueError(f"Rule '{self.id}' of type '{self.type}' takes no {extra}")
        if self.type == "coef_bound" and self.min is None and self.max is None:
            raise ValueError(f"Rule '{self.id}' requires 'min' and/or 'max'")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"Rule '{self.id}' has 'min' above 'max'")
        if self.range is not None and self.range[0] > self.range[1]:
            raise ValueError(f"Rule '{self.id}' must give its range as [lowest, highest]")
        return self


class RegionGroups(BaseModel):
    """Table that gives the group of each region, for rules that apply to groups."""

    file: str = Field(..., description="Path to a CSV with one row per region")
    region_column: str = Field("region", description="Column with the region identifier")
    group_column: str = Field("group", description="Column with the group of the region")


class ConstraintRules(BaseModel):
    """
    Constraints of the regional fit, with a preset.

    - bounds: the bounds listed on a coefficient, applied as in the list form
    - none: least squares in each region, no constraint. Bounds can still be
      listed: they are not applied, and the same config fits with them under
      bounds
    - rules: least squares under the rules, which can differ by region group
    """

    model_config = ConfigDict(extra="forbid")

    preset: Literal["bounds", "none", "rules"] = Field(..., description="Kind of fit")
    bounds: List[Constraint] = Field(
        default_factory=list,
        description="Bounds of the bounds preset, kept and not applied with none",
    )
    rules: List[ConstraintRule] = Field(
        default_factory=list, description="Rules of the rules preset"
    )
    region_groups: Optional[RegionGroups] = Field(
        None, description="Groups of the regions, for rules that name groups"
    )

    @model_validator(mode="after")
    def validate_preset(self) -> "ConstraintRules":
        if self.preset == "rules" and self.bounds:
            raise ValueError(f"Preset '{self.preset}' takes no 'bounds'")
        if self.preset != "rules" and (self.rules or self.region_groups):
            raise ValueError(f"Preset '{self.preset}' takes no 'rules' or 'region_groups'")
        ids = [rule.id for rule in self.rules]
        if len(set(ids)) < len(ids):
            raise ValueError("Rule ids must be unique")
        if self.region_groups is None and any(rule.groups for rule in self.rules):
            raise ValueError("Rules that name groups require 'region_groups'")
        return self


class EstimationSettings(BaseModel):
    """Estimation configuration."""

    formula: str = Field(
        "alpha * T + beta * T**2",
        description="Functional form (for documentation; always quadratic)",
    )

    gamma: GammaSettings = Field(default_factory=GammaSettings)
    regional: RegionalSettings = Field(default_factory=RegionalSettings)
    constraints: Union[List[Constraint], ConstraintRules] = Field(
        default_factory=list,
        description="Constraints of the regional fit: a list of bounds on a coefficient, "
        "or a mapping with a preset (bounds, none or rules) and its rules",
    )

    @property
    def constraint_preset(self) -> str:
        """Preset of the constraints, bounds for the list form."""
        if isinstance(self.constraints, ConstraintRules):
            return self.constraints.preset
        return "bounds"

    @property
    def constraint_bounds(self) -> List[Constraint]:
        """Bounds on a coefficient that the bounds preset applies."""
        if isinstance(self.constraints, ConstraintRules):
            return self.constraints.bounds if self.constraints.preset == "bounds" else []
        return self.constraints


# =============================================================================
# Output Settings
# =============================================================================


class OutputSettings(BaseModel):
    """Output directory configuration."""

    results_dir: str = Field(..., description="Directory for results output")
    parameters_dir: str = Field(..., description="Directory for parameter CSV files")
    quantile_column: bool = Field(
        False,
        description="Write the probability of the gamma quantile of each row as a 13th column",
    )


# =============================================================================
# Execution Settings
# =============================================================================


class ExecutionSettings(BaseModel):
    """Parallelization and resource configuration."""

    workers: int = Field(
        0,
        ge=0,
        description="Number of parallel workers (0 = auto-detect based on cores/memory)",
    )

    memory_limit_gb: float = Field(
        200.0,
        gt=0,
        description="Total memory limit in GB, capped at the memory of the Slurm job when "
        "there is one. DuckDB gets three quarters of it and spills to disk beyond",
    )

    memory_per_worker_gb: float = Field(
        4.0,
        gt=0,
        description="Memory allocation per worker in GB",
    )


# =============================================================================
# Master Configuration
# =============================================================================


class RunConfig(BaseModel):
    """Master configuration container."""

    run: RunSettings
    sector: SectorSettings
    data: DataSettings
    estimation: EstimationSettings = Field(default_factory=EstimationSettings)
    output: OutputSettings
    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)

    @model_validator(mode="after")
    def validate_sums_backend(self) -> "RunConfig":
        if (
            self.estimation.gamma.backend == "sums"
            and self.data.columns.comparison_temperature is not None
        ):
            raise ValueError("backend 'sums' takes no comparison_temperature")
        if self.data.format == "draws" and self.estimation.gamma.backend != "sums":
            raise ValueError("data.format 'draws' requires estimation.gamma.backend 'sums'")
        return self

    @property
    def output_filename_base(self) -> str:
        """
        Generate standardized output filename prefix.

        Format: {sector}__{subsector}, or {sector}__{subsector}__{layer} when the layer is set
        Double underscore separates levels for Zenodo flat namespace.

        Examples:
            agriculture__corn
            agriculture__wheat_spring
            mortality__heat
            energy__total
            mortality__allcause__valued
        """
        base = f"{self.sector.name}__{self.sector.subsector}"
        if self.sector.layer is not None:
            base = f"{base}__{self.sector.layer}"
        return base


# =============================================================================
# Config Loading
# =============================================================================


def load_config(path: Union[str, Path]) -> RunConfig:
    """
    Load and validate configuration from YAML file.

    Parameters
    ----------
    path : str or Path
        Path to YAML configuration file.

    Returns
    -------
    RunConfig
        Validated configuration object.

    Raises
    ------
    FileNotFoundError
        If config file does not exist.
    pydantic.ValidationError
        If config file has invalid structure or values.

    Examples
    --------
    >>> config = load_config("configs/agriculture_corn.yaml")
    >>> print(config.sector.name)
    'agriculture'
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path, "r") as f:
        raw = yaml.safe_load(f)

    return RunConfig.model_validate(raw)
