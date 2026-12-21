# API Reference

Documentation for the FlexDamage estimation pipeline.

---

## Pipeline

### `FlexDamagePipeline`

```python
from flexdamage.pipeline import FlexDamagePipeline

pipeline = FlexDamagePipeline("configs/agriculture_corn.yaml")
result = pipeline.run()
```

Main pipeline orchestrator for flexible damage function estimation.

Coordinates the full estimation pipeline:

1. Standardize source data to fixed parquet format
2. Estimate global income elasticity (gamma)
3. Fit regional polynomials for each gamma quantile
4. Compute error structure parameters
5. Export results to CSV and JSON

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `config_path` | `str` or `Path` | Path to YAML configuration file |

**Attributes:**

| Name | Type | Description |
|------|------|-------------|
| `config` | `RunConfig` | Validated configuration object |
| `config_path` | `Path` | Path to the configuration file |

#### `run() -> dict`

Execute full estimation pipeline.

Runs the complete estimation workflow:

1. Standardize input data
2. Estimate gamma via fixed-effects regression
3. Fit regional polynomials for each gamma quantile
4. Compute error terms (rho, zeta, eta)
5. Export parameters to CSV and JSON

**Returns:**

| Key | Type | Description |
|-----|------|-------------|
| `gamma` | `float` | Point estimate of income elasticity |
| `gamma_se` | `float` | Standard error of gamma |
| `n_regions` | `int` | Number of regions processed |
| `n_observations` | `int` | Total observations |
| `output_csv` | `str` | Path to output CSV file |
| `output_global_json` | `str` | Path to global results JSON |
| `timings` | `dict` | Timing for each pipeline stage |

---

## Data Preparation

### `standardize(config, output_path=None) -> str` {#standardize}

```python
from flexdamage.build.standardize import standardize

parquet_path = standardize(config)
```

Transform source data into standardized parquet format.

Reads input data from any supported format (zarr, parquet, CSV) and produces
a standardized parquet file with fixed column names for downstream estimation.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `config` | `RunConfig` | Pipeline configuration with column mappings and data source path |
| `output_path` | `str` or `Path`, optional | Output path for standardized parquet. If None, creates a temp file |

**Returns:**

`str` - Path to the standardized parquet file.

**Output columns (always present):**

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region identifier |
| `year` | `int` | Year |
| `y` | `float` | Outcome variable |
| `T` | `float` | Temperature anomaly (°C) |
| `log_income` | `float` | Natural log of GDP per capita |
| `w` | `float` | Population weight |
| `sdev` | `float` or `None` | MC standard deviation |
| `scenario` | `str` or `None` | Scenario identifier |
| `y_sign` | `int` | Sign of y (+1 or -1) |

---

### `build_ir_draws(sector, layer, store, climate, econ, weights, out, ...) -> dict` {#build_ir_draws}

```python
from flexdamage.build.draws import build_ir_draws

entry = build_ir_draws(
    "labor", "physical", store, climate, econ, weights, "labor/physical/ir_draws/labor_ir_draws",
    workers=32,
)
print(entry["leaves_used"], entry["leaves_not_used"])
```

Write the draws folder of one sector and layer: the input of a fit by impact
region on every draw. The command `flexdamage-build` calls it.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `sector` | `str` | `labor`, `mortality`, `agriculture`, `agriculture_value` or `energy` |
| `layer` | `str` | `physical` or `valued` |
| `store` | `str` or `Path` | Projection store of the sector |
| `climate` | `str` or `Path` | Temperature file |
| `econ` | `str` or `Path` | Income store |
| `weights` | `str` or `Path` | Folder of the weights tables of the climate models |
| `out` | `str` or `Path` | Draws folder to write |
| `years` | `tuple` of `int`, optional | First and last year, those of the sector if not given |
| `absent_as_zero` | `bool` | Give the weight 0 to a climate model the weights tables do not list |
| `workers` | `int` | Processes that check the leaves |
| `prices` | `str` or `Path`, optional | Prices file, for a layer valued at prices |

**Returns:**

`dict` - The entry of the folder, as written to `draws.json`.

**Raises:**

`ValueError` when a climate model with a weight has no leaf to use in a
scenario. The message names the scenarios and the models.

---

### `draws_tasks(config) -> list` {#draws_tasks}

```python
from flexdamage.build.draws import draws_tasks

tasks = draws_tasks(config)
```

Return the tasks of the rounds for a config with `data.format: draws`: one per
climate model of each scenario. A task streams the rows of its leaves from the
projection files. It raises `ValueError` when the columns of the config do not
fit the draws folder.

---

## Estimation

### `estimate_gamma(con, config) -> dict` {#estimate_gamma}

```python
from flexdamage.estimation.gamma import estimate_gamma

global_results = estimate_gamma(con, config)
gamma = global_results["gamma"]
```

Estimate global income elasticity (gamma) via fixed-effects regression.

Uses pyfixest for fast high-dimensional fixed effects regression with two-way
clustered standard errors (Cameron, Gelbach & Miller 2011).

The regression model is:

```
y = gamma * log_income + FE(region x temp_bin x sign) + FE(year) + epsilon
```

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `con` | `duckdb.DuckDBPyConnection` | Active DuckDB connection with 'standardized' view |
| `config` | `RunConfig` | Pipeline configuration with gamma estimation settings |

**Returns:**

| Key | Type | Description |
|-----|------|-------------|
| `gamma` | `float` | Point estimate of income elasticity |
| `gamma_se` | `float` | Clustered standard error |
| `gamma_se_iid` | `float` | IID (homoskedastic) standard error |
| `gamma_se_hc1` | `float` | HC1 standard error, no clustering |
| `gamma_se_clustered` | `float` | Two-way clustered standard error, equal to `gamma_se` |
| `gamma_quantiles` | `list` | 19 quantiles from N(gamma, SE) |
| `r_squared` | `float` | R-squared of the FE regression |
| `n_obs` | `int` | Number of observations |
| `n_fe_groups` | `int` | Number of fixed effect groups |

**Notes:**

Positive gamma indicates adaptation: richer regions experience smaller damages
from the same temperature change.

---

### `fit_regional_polynomials(con, gamma, config) -> DataFrame` {#fit_regional_polynomials}

```python
from flexdamage.estimation.regional import fit_regional_polynomials

regional_df = fit_regional_polynomials(con, gamma, config)
```

Fit regional polynomial coefficients (alpha, beta) for all regions.

Fits the model for each region i:

```
y_norm = intercept + alpha_i * T + beta_i * T^2 + epsilon
```

where `y_norm = y * Y^(-gamma)` is the income-normalized outcome.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `con` | `duckdb.DuckDBPyConnection` | Active DuckDB connection with 'standardized' view |
| `gamma` | `float` | Income elasticity value (called once per quantile) |
| `config` | `RunConfig` | Pipeline configuration with constraints and settings |

**Returns:**

`pandas.DataFrame` with columns:

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region identifier |
| `gamma` | `float` | Gamma value used |
| `alpha` | `float` | Linear temperature coefficient |
| `beta` | `float` | Quadratic temperature coefficient |
| `sigma11` | `float` | Variance of alpha |
| `sigma12` | `float` | Covariance of alpha, beta |
| `sigma22` | `float` | Variance of beta |
| `rsqr1` | `float` | R-squared of polynomial fit |
| `n` | `int` | Number of observations |

**Notes:**

Uses vectorized OLS via sufficient statistics (no Python loops over regions).
Constraints (e.g., `beta <= 0` for agriculture) are applied post-estimation.

---

### `compute_all_error_terms(con, regional_params, gamma, config) -> DataFrame` {#compute_all_error_terms}

```python
from flexdamage.estimation.errors import compute_all_error_terms

error_df = compute_all_error_terms(con, regional_params, gamma, config)
```

Compute error structure parameters (rho, zeta, eta) for all regions.

Computes the error decomposition for Monte Carlo sampling:

```
epsilon = rho * u_global + zeta * T * v_scenario + eta * noise
```

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `con` | `duckdb.DuckDBPyConnection` | Active DuckDB connection with 'standardized' view |
| `regional_params` | `pandas.DataFrame` | Regional parameters with columns [region, intercept, alpha, beta] |
| `gamma` | `float` | Gamma value used for income normalization |
| `config` | `RunConfig` | Pipeline configuration |

**Returns:**

`pandas.DataFrame` with columns:

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region identifier |
| `rho` | `float` | Correlation with global residual process |
| `zeta` | `float` | Temperature-dependent error scale |
| `eta` | `float` | Residual noise standard deviation |
| `rsqr2` | `float` | R-squared of error model fit |

---

### `Rounds(config, tasks, run_dir, workers=1, keep=False)` {#Rounds}

```python
from flexdamage.build.draws import draws_tasks
from flexdamage.estimation.rounds import Rounds

rounds = Rounds(config, draws_tasks(config), "/path/to/run", workers=32)
global_results = rounds.gamma()
tables = rounds.regional()
```

The estimation of one config in rounds over the partial sums of its tasks,
the sums backend. `FlexDamagePipeline` uses it when the config sets
`estimation.gamma.backend: sums`, and the command `flexdamage-rounds` runs it
or one of its steps.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `config` | `RunConfig` | Pipeline configuration |
| `tasks` | `list` | Tasks that together hold every row once: those of `draws_tasks`, or a `TableTask` on a standardized parquet |
| `run_dir` | `str` or `Path` | Run folder, kept between runs |
| `workers` | `int` | Processes that map tasks at the same time |
| `keep` | `bool` | Keep the partials of round b after its reduce |

**Methods:**

| Method | What it does |
|--------|--------------|
| `gamma()` | Runs rounds a and b and returns the results of the gamma step, with the keys of `estimate_gamma` |
| `regional(gamma_quantiles=None)` | Runs rounds c and d and returns one table of regional parameters with their error terms per gamma value |
| `sums()` | Runs rounds a and b and the map of round c, which fits with other constraints can share |
| `map(round_name, task_name)` | Maps one task of one round |
| `reduce(round_name)` | Adds the partials of one round, solves, and writes its tables and `result.json` |
| `counts()` | Returns the rows and the regions of the tasks |

---

## Export

### `export_parameters(regional_results, global_results, config, output_dir=None) -> dict`

```python
from flexdamage.export.parameters import export_parameters

paths = export_parameters(regional_results, global_results, config)
print(f"CSV: {paths['csv']}")
```

Export estimation results to standardized CSV and JSON files.

Creates three output files:

- `{sector}__{subsector}__regional_parameters.csv` - 12-column parameter file
- `{sector}__{subsector}__global_results.json` - Gamma estimation results
- `{sector}__{subsector}__metadata.json` - Run configuration and statistics

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `regional_results` | `pandas.DataFrame` | Regional parameters for all gamma quantiles |
| `global_results` | `dict` | Global estimation results from estimate_gamma() |
| `config` | `RunConfig` | Pipeline configuration |
| `output_dir` | `str` or `Path`, optional | Output directory. Defaults to config.output.parameters_dir |

**Returns:**

`dict` with keys `csv`, `global_json`, `metadata_json` containing paths to output files.

**CSV columns (12 total):**

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region identifier |
| `gamma` | `float` | Gamma quantile value used |
| `alpha` | `float` | Linear temperature coefficient |
| `beta` | `float` | Quadratic temperature coefficient |
| `sigma11` | `float` | Variance of alpha |
| `sigma12` | `float` | Covariance of alpha, beta |
| `sigma22` | `float` | Variance of beta |
| `rho` | `float` | Correlation with global residuals |
| `zeta` | `float` | Slope of \|residuals\| vs T |
| `eta` | `float` | Std dev of residual noise |
| `rsqr1` | `float` | R² of regional polynomial fit |
| `rsqr2` | `float` | R² of error term fit |

---

## Configuration

### `load_config(path) -> RunConfig`

```python
from flexdamage.config import load_config

config = load_config("configs/agriculture_corn.yaml")
print(config.run.name)
```

Load and validate a YAML configuration file.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `path` | `str` or `Path` | Path to YAML configuration file |

**Returns:**

`RunConfig` - Validated configuration object with nested attributes for
`run`, `data`, `estimation`, `output`, and `execution` settings.
