# API Reference

This page documents the Python interface of the FlexDamage estimation pipeline.

---

## Pipeline

### `FlexDamagePipeline`

```python
from flexdamage.pipeline import FlexDamagePipeline

pipeline = FlexDamagePipeline("configs/agriculture_corn.yaml")
result = pipeline.run()
```

This class runs the whole estimation of one config, in these steps:

1. Standardize source data into a parquet file with a fixed layout.
2. Estimate the global income elasticity, gamma.
3. Fit regional polynomials for each gamma quantile.
4. Compute error structure parameters.
5. Export results to CSV and JSON.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `config_path` | `str` or `Path` | Path to the YAML configuration file |

**Attributes:**

| Name | Type | Description |
|------|------|-------------|
| `config` | `RunConfig` | Configuration, after validation |
| `config_path` | `Path` | Path to the configuration file |

#### `run() -> dict`

Runs the whole estimation and returns a summary. Steps:

1. Standardize input data.
2. Estimate gamma with a fixed-effects regression.
3. Fit regional polynomials for each gamma quantile.
4. Compute error terms rho, zeta and eta.
5. Export parameters to CSV and JSON.

**Returns:**

| Key | Type | Description |
|-----|------|-------------|
| `gamma` | `float` | Point estimate of income elasticity |
| `gamma_se` | `float` | Standard error of gamma |
| `n_regions` | `int` | Number of regions fitted |
| `n_observations` | `int` | Number of rows in the fit |
| `output_csv` | `str` | Path of the CSV file written |
| `output_global_json` | `str` | Path of the global results JSON |
| `timings` | `dict` | Time taken by each step |

---

## Data Preparation

### `standardize(config, output_path=None) -> str` {#standardize}

```python
from flexdamage.build.standardize import standardize

parquet_path = standardize(config)
```

Turns source data into a standardized parquet file.

Input can be zarr, parquet or CSV. Output always has the same column names,
so later estimation steps read one layout whatever the source.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `config` | `RunConfig` | Configuration, with column mappings and source data path |
| `output_path` | `str` or `Path`, optional | Where to write the standardized parquet. With None, a temporary file is created |

**Returns:**

`str` - Path to the standardized parquet file.

**Output columns (always present):**

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region code |
| `year` | `int` | Year |
| `y` | `float` | Outcome |
| `T` | `float` | Temperature anomaly, in degrees C |
| `log_income` | `float` | Natural log of GDP per capita |
| `w` | `float` | Population weight |
| `sdev` | `float` or `None` | Standard deviation over Monte Carlo draws |
| `scenario` | `str` or `None` | Scenario code |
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

Writes the draws folder of one sector and layer. This folder is the input of
a fit by impact region on every draw. Command `flexdamage-build` calls this
function.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `sector` | `str` | `labor`, `mortality`, `agriculture`, `agriculture_value` or `energy` |
| `layer` | `str` | `physical` or `valued` |
| `store` | `str` or `Path` | Sector projection store |
| `climate` | `str` or `Path` | Temperature file |
| `econ` | `str` or `Path` | Income store |
| `weights` | `str` or `Path` | Folder of climate model weight tables |
| `out` | `str` or `Path` | Draws folder to write |
| `years` | `tuple` of `int`, optional | First and last year. When not given, the sector's years |
| `absent_as_zero` | `bool` | Gives weight 0 to a climate model the weight tables do not list |
| `workers` | `int` | Number of processes that check leaves |
| `prices` | `str` or `Path`, optional | Price file, for a layer that is valued at prices |

**Returns:**

`dict` - Folder entry, as written to `draws.json`.

**Raises:**

`ValueError` when a climate model that has a weight has no leaf to use in a
scenario. The message names the scenarios and models.

---

### `draws_tasks(config) -> list` {#draws_tasks}

```python
from flexdamage.build.draws import draws_tasks

tasks = draws_tasks(config)
```

Returns round tasks for a config with `data.format: draws`. Each task is one
climate model in one scenario. A task streams its leaves' rows from
projection files. The function raises `ValueError` when columns named in the
config do not match the draws folder.

---

## Estimation

### `estimate_gamma(con, config) -> dict` {#estimate_gamma}

```python
from flexdamage.estimation.gamma import estimate_gamma

global_results = estimate_gamma(con, config)
gamma = global_results["gamma"]
```

Estimates the global income elasticity, gamma, with a fixed-effects
regression.

It uses pyfixest, which handles many fixed effects quickly. Standard errors
are clustered two ways (Cameron, Gelbach & Miller 2011).

The regression is:

```
y = gamma * log_income + FE(region x temp_bin x sign) + FE(year) + epsilon
```

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `con` | `duckdb.DuckDBPyConnection` | Open DuckDB connection with the view 'standardized' |
| `config` | `RunConfig` | Configuration, with gamma estimation settings |

**Returns:**

| Key | Type | Description |
|-----|------|-------------|
| `gamma` | `float` | Point estimate of income elasticity |
| `gamma_se` | `float` | Clustered standard error |
| `gamma_se_iid` | `float` | Standard error assuming equal variance (IID) |
| `gamma_se_hc1` | `float` | HC1 standard error, without clustering |
| `gamma_se_clustered` | `float` | Two-way clustered standard error, equal to `gamma_se` |
| `gamma_quantiles` | `list` | 19 quantiles drawn from N(gamma, SE) |
| `r_squared` | `float` | R-squared of the fixed-effects regression |
| `n_obs` | `int` | Number of rows |
| `n_fe_groups` | `int` | Number of fixed-effect groups |

**Notes:**

A positive gamma indicates adaptation. Richer regions then suffer smaller
damages from the same change in temperature.

---

### `fit_regional_polynomials(con, gamma, config) -> DataFrame` {#fit_regional_polynomials}

```python
from flexdamage.estimation.regional import fit_regional_polynomials

regional_df = fit_regional_polynomials(con, gamma, config)
```

Fits the polynomial coefficients alpha and beta of every region.

For each region i, the model is:

```
y_norm = intercept + alpha_i * T + beta_i * T^2 + epsilon
```

Here `y_norm = y * Y^(-gamma)` is the outcome with the income effect taken
out.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `con` | `duckdb.DuckDBPyConnection` | Open DuckDB connection with the view 'standardized' |
| `gamma` | `float` | Income elasticity. The function is called once per quantile |
| `config` | `RunConfig` | Configuration, with constraints and other settings |

**Returns:**

`pandas.DataFrame` with columns:

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region code |
| `gamma` | `float` | Gamma value used |
| `alpha` | `float` | Linear temperature coefficient |
| `beta` | `float` | Quadratic temperature coefficient |
| `sigma11` | `float` | Variance of alpha |
| `sigma12` | `float` | Covariance of alpha and beta |
| `sigma22` | `float` | Variance of beta |
| `rsqr1` | `float` | R-squared of the polynomial fit |
| `n` | `int` | Number of rows |

**Notes:**

The fit is ordinary least squares on sufficient statistics, computed for all
regions at once, with no Python loop over regions. Constraints, such as
`beta <= 0` for agriculture, are applied after estimation.

---

### `compute_all_error_terms(con, regional_params, gamma, config) -> DataFrame` {#compute_all_error_terms}

```python
from flexdamage.estimation.errors import compute_all_error_terms

error_df = compute_all_error_terms(con, regional_params, gamma, config)
```

Computes error structure parameters, rho, zeta and eta, for every region.

These split the error so that Monte Carlo draws can be made from it:

```
epsilon = rho * u_global + zeta * T * v_scenario + eta * noise
```

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `con` | `duckdb.DuckDBPyConnection` | Open DuckDB connection with the view 'standardized' |
| `regional_params` | `pandas.DataFrame` | Regional parameters, with columns [region, intercept, alpha, beta] |
| `gamma` | `float` | Gamma value used to take the income effect out of the outcome |
| `config` | `RunConfig` | Configuration |

**Returns:**

`pandas.DataFrame` with columns:

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region code |
| `rho` | `float` | Correlation with global residuals |
| `zeta` | `float` | Error scale that grows with temperature |
| `eta` | `float` | Standard deviation of remaining noise |
| `rsqr2` | `float` | R-squared of the error model |

---

### `Rounds(config, tasks, run_dir, workers=1, keep=False)` {#Rounds}

```python
from flexdamage.build.draws import draws_tasks
from flexdamage.estimation.rounds import Rounds

rounds = Rounds(config, draws_tasks(config), "/path/to/run", workers=32)
global_results = rounds.gamma()
tables = rounds.regional()
```

This class is the sums backend. It estimates one config in rounds, from its
tasks' partial sums, so rows never need to be in memory at once.
`FlexDamagePipeline` uses it when the config sets
`estimation.gamma.backend: sums`. Command `flexdamage-rounds` runs it in full
or one step at a time.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `config` | `RunConfig` | Configuration |
| `tasks` | `list` | Tasks that together hold every row exactly once: tasks of `draws_tasks`, or a `TableTask` on a standardized parquet |
| `run_dir` | `str` or `Path` | Run folder, kept from one run to the next |
| `workers` | `int` | Number of processes that map tasks at the same time |
| `keep` | `bool` | Keeps round b partial sums after its reduce |

**Methods:**

| Method | Action |
|--------|--------------|
| `gamma()` | Runs rounds a and b. Returns gamma step results, with `estimate_gamma` keys |
| `regional(gamma_quantiles=None)` | Runs rounds c and d. Returns, for each gamma value, one table of regional parameters with their error terms |
| `sums()` | Runs rounds a and b and the map of round c. Fits that differ only in constraints can share these |
| `map(round_name, task_name)` | Maps one task of one round |
| `reduce(round_name)` | Adds up one round's partial sums, solves, and writes its tables and `result.json` |
| `counts()` | Returns task rows and regions |

---

## Export

### `export_parameters(regional_results, global_results, config, output_dir=None) -> dict`

```python
from flexdamage.export.parameters import export_parameters

paths = export_parameters(regional_results, global_results, config)
print(f"CSV: {paths['csv']}")
```

Writes estimation results to CSV and JSON files with a fixed layout.

It writes three files:

- `{sector}__{subsector}__regional_parameters.csv`, the parameters, in 13 columns.
- `{sector}__{subsector}__global_results.json`, gamma estimation results.
- `{sector}__{subsector}__metadata.json`, run configuration and statistics.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `regional_results` | `pandas.DataFrame` | Regional parameters for all gamma quantiles |
| `global_results` | `dict` | Global results, from estimate_gamma() |
| `config` | `RunConfig` | Configuration |
| `output_dir` | `str` or `Path`, optional | Folder to write to. By default, config.output.parameters_dir |

**Returns:**

`dict` with keys `csv`, `global_json` and `metadata_json`, which hold the paths of files written.

**CSV columns (13 with `output.quantile_column`, 12 without):**

| Column | Type | Description |
|--------|------|-------------|
| `region` | `str` | Region code |
| `gamma` | `float` | Gamma quantile value used |
| `alpha` | `float` | Linear temperature coefficient |
| `beta` | `float` | Quadratic temperature coefficient |
| `sigma11` | `float` | Variance of alpha |
| `sigma12` | `float` | Covariance of alpha and beta |
| `sigma22` | `float` | Variance of beta |
| `rho` | `float` | Correlation with global residuals |
| `zeta` | `float` | Slope of \|residuals\| against T |
| `eta` | `float` | Spread of \|residuals\| around zeta * T |
| `rsqr1` | `float` | R-squared of the regional polynomial fit |
| `rsqr2` | `float` | R-squared of the error term fit |
| `quantile` | `float` | Probability of the row's gamma quantile (with `output.quantile_column`) |

---

## Configuration

### `load_config(path) -> RunConfig`

```python
from flexdamage.config import load_config

config = load_config("configs/agriculture_corn.yaml")
print(config.run.name)
```

Reads a YAML configuration file and checks it.

**Parameters:**

| Name | Type | Description |
|------|------|-------------|
| `path` | `str` or `Path` | Path to the YAML configuration file |

**Returns:**

`RunConfig` - Configuration, after validation. Its attributes `run`, `data`,
`estimation`, `output` and `execution` hold each section's settings.
