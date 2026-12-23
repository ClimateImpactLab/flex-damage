# Pipeline

## Running

One config:

```bash
python scripts/run.py configs/agriculture/corn.yaml
```

The configs of a release, those that set `sector.layer`, hold no fixed path.
`data.source` is the path of the table under the inputs folder
(`agriculture/physical/ir/corn_ir_weighted.parquet`), and the output folders
are `results` and `parameters`. All three are read from the folder the command
is given from, so one of these configs is run by hand from a folder that links
the inputs:

```bash
mkdir run && cd run
ln -s /project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/agriculture agriculture
python ../scripts/run.py ../configs/agriculture/corn.yaml
```

## Running a release

A release is every dataset of `configs/` fitted in two runs, `unconstrained`
and `constrained`, then checked, set beside the earlier release and packed.
The folder `workflow/` does it with one command of
[Snakemake](https://snakemake.readthedocs.io), which submits one Slurm job per
step and keeps a record of each.

### The steps

| Rule | For each | What it does |
|---|---|---|
| `link_input` | input table on means | links the table of the earlier release into `inputs/` |
| `build_means` | table on means that is not of the earlier release | builds the table from the leaves of the projection store of a sector, and keeps the record of the builder |
| `build_country_draws` | table by country on every draw | builds the table from the leaves of the projection store of a sector, and keeps the record of the builder |
| `build_draws` | draws folder | lists and checks the leaves of the projection store of a sector and writes the folder the fits on every draw by impact region read |
| `hash_input` | input table or draws folder | computes its sha256 and stops if it is not the one of the `MANIFEST.json` of the earlier release |
| `manifest` | release | writes `inputs/MANIFEST.json` |
| `variant` | dataset and run | writes the config of the fit: the config of the repository with the inputs folder, the folder of the fit and the constraints of the run |
| `fit` | dataset and run | runs the pipeline and writes `fit.json`, the record of the fit |
| `finalize` | release | places the files of every fit in `parameters/<run>/` |
| `check` | release | checks the files, their names, the version and the gamma of each dataset in both runs. A dataset on draws must have the gamma, the standard error and the quantiles of its dataset on means |
| `compare` | release | writes the largest difference of every quantity from the earlier release |
| `archive` | release | builds the two archives, their readme and their manifest |
| `record` | release | gathers the time and memory of every job, the versions and the table of the datasets |

A dataset fitted on every draw takes its gamma and its standard error from the
same dataset fitted on means in the same run, so that fit comes first. The
workflow writes them over `estimation.gamma.fixed` and `fixed_se` of its
config, so its 19 quantiles of gamma are those of the dataset on means. The
values in a config of the repository are read only by a fit run outside the
workflow.

By country, a fit on every draw reads a table per draw, which
`build_country_draws` writes under `inputs/` from the projection store of the
sector, with `flexdamage-build --target country-draws`: one table a sector and
a layer, and one a crop. The table is removed when the fits that read it have
ended. The record of its builder is kept, and `MANIFEST.json` says from it what
the table was built from: the store, the leaves used and left out, and the
sources with their sha256. The tables on means are those of release 2.0.0,
linked and checked against its `MANIFEST.json`, but for those of energy valued.
A table on means named `<name>_ir_means.parquet` or
`<name>_country_means.parquet` is built by `build_means` from the projection
store, with `flexdamage-build --target means`, and kept, and `MANIFEST.json`
says what it was built from as it does for a table on every draw. The tables
of energy valued are built so because release 2.0.0 priced the outcome in GJ
at prices per kWh: [Units](units.md) gives the conversion.

By impact region, a fit on every draw reads a draws folder (`data.format:
draws`), which `build_draws` writes under `inputs/` from the projection store
of the sector. The folder lists the leaves of the store with their temperature,
income and population. It does not hold their rows: the fit reads them from the
store, with a pool of workers on one node, in rounds it keeps in a run folder
until it has ended, so that a job submitted again goes on from its last round.

A sector has one folder a layer, which its datasets share, and agriculture one
a crop. The folder of energy valued also holds the fuel prices it is valued at,
and the one of agriculture valued the trading group of each region, which its
fit clusters by. `MANIFEST.json` lists the files of each folder, its sources
with their sha256, and the weights a sector lays over the tables of the climate
models.

### The two environments

Snakemake and its Slurm plugin run in one Python environment
(`snakemake==9.27.2`, `snakemake-executor-plugin-slurm==2.8.0`). The fits run
in the environment of the release, with the dependencies of the package at the
versions the parameters are fitted with. The key `python` names the Python of
that environment, and every command of a rule runs with it. They are apart
because the plugin asks for a newer numpy than the one of the release.

### The config

`workflow/config/release.yaml` says what is made and where. A key of its first
level can also be given on the command line, after `--config`.

| Key | Meaning |
|---|---|
| `version` | version of the release; `check` asks that the files were written by it |
| `place` | folder of the release |
| `work` | folder of what is not published: the config and the folder of each fit |
| `runs` | the two runs and the constraint preset of each |
| `sectors`, `subsectors`, `samples`, `resolutions`, `formats` | the datasets to make; empty means all. `samples` is `means` or `draws`, `resolutions` is `ir` or `country`, `formats` is `table` or `folder` (a dataset by impact region on every draw reads a draws folder) |
| `python` | Python of the release environment |
| `inputs.reference` | inputs folder of the earlier release, which the tables on means are linked to, but for those the workflow builds |
| `climate`, `climate_sha256` | temperature file the draws folders are built from, and the sha256 it must have |
| `build` | what else the draws folders are built from: `econ` and `weights`, shared by the sectors, and under `build.<sector>` the `store` of the sector. A value under a sector, or under `build.<sector>.<layer>`, replaces the shared one. `{name}` in a store is the name of the folder without `_ir_draws`, the crop for agriculture. The tables the workflow builds take the values of their sector and layer. `prices` is the price file of a layer valued at prices; `years` and `absent_as_zero` are passed to the builder when given |
| `keep_rounds` | `true` keeps the run folder of the fits that read a draws folder |
| `compare` | parameters folder of the earlier release, the tolerances, and `strict` to fail when a dataset is outside them |
| `commit` | commit of the library, for a copy of the repository without git |

### The commands

On Midway, from the root of the repository, inside `tmux`:

```bash
P="--workflow-profile workflow/profiles/midway"
C="python=/path/to/release-env/bin/python samples=means"

# The table of the jobs, with the CPUs, memory, time and partition of each. Nothing is submitted
snakemake jobs --quiet all $P --config $C

# The jobs Snakemake would submit. Nothing is submitted
snakemake -n $P --config $C

# The release
snakemake $P --config $C
```

One sector or one dataset, into a folder of its own:

```bash
snakemake $P --config $C sectors=energy subsectors=total place=/path/to/test/place work=/path/to/test/work
```

`--config` takes every word that follows it, so a target such as `jobs` goes
before it.

The draws folders of a release with datasets by impact region on every draw
are built from the temperature file `climate` names, which must have the
sha256 of `climate_sha256`. A folder is not built from a file with another
sha256, and a folder that was built from one stops the release at its entry,
before the fits that read it. Where the file is elsewhere, its copy is given
as `climate=/path/to/temperature.csv`. `MANIFEST.json` has the path and the
sha256 of the file each folder was built from.

The same command again runs only what is missing: after a failure, or after a
stop, the fits that ended are kept. A table or a config that changed runs its
fits again, and what follows them. A change of the code does not: remove the
`fit.json` of a fit to have it run again.

The small release of the tests runs on a laptop in a few minutes, on made-up
tables, into `test-release/`. It leaves out the datasets that read a draws
folder, which is built from a projection store:

```bash
snakemake --cores 4 --configfile workflow/config/test.yaml
```

### What a job asks

`workflow/config/resources.yaml` holds the CPUs, memory and time limit of every
rule, with entries for the datasets that need more, and the workers of the
fits that read a draws folder. A job goes to the first of
the partitions `caslake`, `cil` and `amd` that holds its CPUs and its memory,
with the account `cil` and a QOS equal to the partition.

A job killed for its memory is submitted again with 1.5 times the memory, up to
the largest node, three attempts in all. A job that fails for another reason is
not run again: its log says why.

### Where things are

Under `place`:

| Path | What |
|---|---|
| `inputs/` | the tables and the draws folders, and `MANIFEST.json` with the sha256 of each |
| `parameters/<run>/` | the four files of every dataset |
| `release/` | the two archives, `README.md` and `manifest.json` |
| `logs/<rule>/` | one log per job. Each attempt starts with its node, Slurm job, partition, CPUs and memory, and ends with the exit code, the seconds and the peak memory |
| `benchmarks/<rule>/` | the time and memory of each job, as Snakemake measures them |
| `record/check.txt` | what the check found |
| `record/compare_largest.tsv` | one line per quantity: its largest difference from the earlier release, the dataset that has it, and its tolerance |
| `record/compare.tsv` | the same by dataset and run |
| `record/provenance/<run>/<dataset>.json` | the record of each fit: the sha256 of its input, config and files, the commit, the versions of the packages, the Slurm job, the gamma, the regions, the time and the memory |
| `record/benchmarks.tsv`, `versions.json`, `datasets.tsv` | every job in one table, the versions of the run, and the datasets |

Under `work`: `variants/` (the config of each fit), `fits/` (the folder of
each fit, with its `fit.json` and, while it runs, the run folder `rounds/` of
a fit that reads a draws folder), `jobs.tsv` and `.snakemake/`, where Snakemake
keeps its own files and the output of the Slurm jobs. The log of each launch
is in `.snakemake/log/` of the folder the command is given from.

The report of a run, one HTML file with the jobs, their times and the tables of
the checks. A path that is not absolute is taken under `work`:

```bash
snakemake --report report.html $P --config $C
```

## Step by step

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

With `estimation.gamma.backend: sums` the same regression is solved from sums.
Both fixed effects are constant inside a cell, a group in a year, so the fit
needs seven sums per cell and not the rows. Gamma and its standard errors are
those of pyfixest up to the tolerance of its demeaning.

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

## Fits on every draw

A dataset by impact region on every draw has 12 to 17 billion rows. Every step
of the estimation depends on the rows only through sums, so with the sums
backend the rows are read in tasks that never hold them: a task turns its rows
into a small table of partial sums with one query, and a reduce adds the
partials of all the tasks and solves. The estimation is four such rounds, each
needing the result of the one before:

| Round | What its map sums | What its reduce gives |
|---|---|---|
| a | the count of the rows by the size of the outcome, the weighted means by year and scenario, the sums of the temperature by region | the rows of the trim, the global means |
| b | the sums of the gamma regression by cell | the trim threshold, gamma and its standard errors |
| c | the sums of the regional fit by region and gamma quantile | the regional curves, the HC1 standard error of gamma |
| d | the sums of the residuals by region and gamma quantile | the error terms |

The numbers are those of the steps above: the rounds change how the rows are
read, not what is fitted.

A config with `data.format: draws` reads a draws folder
([Inputs](inputs.md#impact-region-datasets-on-every-draw)). Its tasks are the
climate models of each scenario: a task reads the leaves of its climate model
one after the other from the projection files and hands them to DuckDB with
their temperature, income and population. No table of rows is written. A
config that reads a table can take the sums backend too: its table is one
task.

```bash
# The whole fit, with 32 processes that map tasks at the same time
flexdamage-rounds run config.yaml --run-dir /path/to/run --workers 32

# Rounds a and b and the map of round c, which fits that differ only in their
# constraints can share
flexdamage-rounds sums config.yaml --run-dir /path/to/run --workers 32

# One map or one reduce, as a job of an array would run it
flexdamage-rounds map config.yaml --run-dir /path/to/run --round a --task rcp45__CCSM4
flexdamage-rounds reduce config.yaml --run-dir /path/to/run --round a
```

`scripts/run.py` runs such a config as any other, with one worker and in a
temporary run folder.

The run folder holds, for each round, the partial of every task with its
record, the reduced tables and `result.json`. A round whose result is there
with the same settings is not run again, nor is the map of a task whose
partial is there and whose files did not change, so a run that stopped goes on
from where it was. The reduce stops when a partial is missing, when the files
of a task changed between two rounds, or when the rounds do not count the same
rows. Rounds a and b and the map of round c do not depend on the constraints,
so fits that differ only in their constraints can share them in one run
folder, each with its own folder for the reduce of round c and for round d.

One node holds a dataset. Each worker has its threads and its share of the
memory, and fewer workers run when the memory cannot give each 4 GB. With 33
workers on 64 CPUs a dataset of 12 to 17 billion rows takes 11 to 19 minutes
and 115 to 160 GB at its peak, and a dataset of energy, which has no batches,
less than 2 minutes.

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
