# Pipeline

## Running

```bash
python scripts/run.py configs/agriculture/corn.yaml
```

## What happens step by step

### 1. Standardize

Reads the source data (zarr, parquet, CSV) and produces an 11-column
parquet with fixed schema. Column mappings are defined in the YAML:

```yaml
data:
  source: "/path/to/data.zarr"
  columns:
    y: "log_yield_impact"
    temperature: "temperature_anomaly"
    income: "gdppc"
    income_is_log: false
    weight: "population"
    region: "region"
    year: "year"
```

### 2. Gamma estimation

Fixed-effects regression using pyfixest:

$$\log N_{it} = \sum_k \theta_{i,k}(T_t) + \gamma \log Y_{it} + \delta_t$$

FE groups: sign(y) $\times$ region $\times$ floor(T / 0.5).
Clustered SE: two-way by group and year.
Output: 19 quantiles from $N(\hat{\gamma}, SE)$.

### 3. Regional polynomials (x19 parallel)

For each gamma quantile, DuckDB computes sufficient statistics via
GROUP BY, numpy solves the 2x2 system per region.

$$N_{it} / Y_{it}^{\gamma} = \delta_i + \alpha_i T_t + \beta_i T_t^2$$

Constraints:

```yaml
estimation:
  constraints:
    - parameter: "beta"
      type: "max"
      value: 0        # beta <= 0 for agriculture
```

The constraints can also be a mapping with a preset:

- `none` fits each region by least squares.
- `bounds` applies the bounds listed in the config (the sector's bound of
  release 1.3.1).
- `rules` applies shape rules written in the config.

The list above is the same as `bounds` with that list. A config with `none`
can keep its `bounds`: they are not applied, and changing the preset to
`bounds` fits the same config with them. Rules can apply to all regions or to
groups of them:

```yaml
estimation:
  constraints:
    preset: rules
    region_groups:
      file: region_groups.csv   # columns region and group
    rules:
      - id: concave
        type: concave           # or convex
      - id: falls_with_warming
        type: monotone
        direction: decreasing
        range: [0.0, 6.0]       # degrees, both ends included
      - id: beta_range_hot
        type: coef_bound        # or coef_sign with sign: positive or negative
        coefficient: beta
        min: -1.0
        max: 0.0
        groups: [hot]
```

A region where a rule binds has no variance along that rule, as with a bound.
The metadata counts the rows and the regions that sit on a constraint
(`n_constrained_rows`, `n_constrained_regions`).

### 4. Error terms

$\rho$, $\zeta$, $\eta$ computed in a single SQL pass. A region whose outcome
has no variation, such as a crop that is not grown there, has residuals with
no correlation to the global ones. Its $\rho$ is 0, and the metadata counts
such regions (`n_no_variation_regions`).

### 5. Export

12-column CSV + metadata JSON. The rows are sorted by region and, inside a
region, by gamma quantile. With `output.quantile_column: true` a 13th column,
`quantile`, holds the probability of the gamma quantile of each row. With
`sector.layer` set to `physical` or `valued`, the layer follows the subsector
in the file names, as in `mortality__allcause__valued__regional_parameters.csv`.

## Configuration

```yaml
run:
  name: "agriculture_corn_ir"

sector:
  name: "agriculture"
  subsector: "corn"
  units: "log yield impact"

data:
  source: "/path/to/data.zarr"
  columns:
    y: "log_yield_impact"
    temperature: "temperature_anomaly"
    income: "gdppc"
    income_is_log: false
    weight: "population"
    region: "region"
    year: "year"
    scenario_columns: ["rcp", "ssp"]

estimation:
  gamma:
    temperature_bins: 0.5
    cluster_se: true
    include_sign_in_fe: true
    n_quantiles: 19
    trim_percentile: 0.05
  regional:
    min_observations: 10
  constraints:
    - parameter: "beta"
      type: "max"
      value: 0

output:
  results_dir: "/path/to/results"
  parameters_dir: "/path/to/parameters"

execution:
  workers: 0
  memory_limit_gb: 200
```
