# Pipeline

## Running

To fit one config, give it to the run script:

```bash
python scripts/run.py configs/agriculture/corn.yaml
```

Release configs are those that set `sector.layer`. They hold no fixed path.
Their `data.source` is the path of a table inside the inputs folder, such as
`agriculture/physical/ir/corn_ir_weighted.parquet`, and their output folders
are `results` and `parameters`. All three paths are relative to the folder
where the command runs. To run one of these configs by hand, run it from a
folder that links the inputs:

```bash
mkdir run && cd run
ln -s /project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/agriculture agriculture
python ../scripts/run.py ../configs/agriculture/corn.yaml
```

## Running a release

A release fits every dataset in `configs/` twice, once in run
`unconstrained` and once in run `constrained`. Results are then checked,
compared with the earlier release and packed into archives. The `workflow/`
folder does all of this with one
[Snakemake](https://snakemake.readthedocs.io) command. Snakemake submits one
Slurm job per step and keeps a record of every job.

### Steps

| Rule | Runs once for each | Action |
|---|---|---|
| `link_input` | input table on means | Links the earlier release's table into `inputs/`. |
| `build_means` | table on means not taken from the earlier release | Builds the table from the leaves of a sector's projection store. It keeps the builder's record. |
| `build_country_draws` | table by country on every draw | Builds the table from the leaves of a sector's projection store. It keeps the builder's record. |
| `build_draws` | draws folder | Lists and checks the leaves of a sector's projection store. It then writes the folder that fits by impact region on every draw read. |
| `hash_input` | input table or draws folder | Computes the input's sha256. It stops if the value differs from the one in the earlier release's `MANIFEST.json`. |
| `manifest` | release | Writes `inputs/MANIFEST.json`. |
| `variant` | dataset and run | Writes the fit config: the repository config with the inputs folder, fit folder and run constraints filled in. |
| `fit` | dataset and run | Runs the pipeline and writes `fit.json`, the fit record. |
| `finalize` | release | Places the files of every fit in `parameters/<run>/`. |
| `check` | release | Checks files, their names, the version and the gamma of each dataset in both runs. A dataset on draws must have the gamma, standard error and quantiles of the same dataset fitted on means. |
| `compare` | release | Writes, for every quantity, its largest difference from the earlier release. |
| `archive` | release | Builds both archives, with their readme and manifest. |
| `record` | release | Gathers time and memory of every job, package versions and the table of datasets. |

A dataset fitted on every draw takes its gamma and gamma standard error from
the same dataset fitted on means in the same run, so the fit on means runs
first. The workflow writes both values into `estimation.gamma.fixed` and
`fixed_se` of the config of the fit on every draw. Its 19 gamma quantiles are
then the same as those of the fit on means. Values written in a repository
config matter only when a fit runs outside the workflow.

By country, a fit on every draw reads a table with one row per draw. Rule
`build_country_draws` writes this table under `inputs/` from the sector's
projection store, with `flexdamage-build --target country-draws`. There is one
table per sector and layer, and for agriculture one per crop. Each table is
removed once the fits that read it have ended, because it is large and can be
built again. Its builder record is kept. From that record, `MANIFEST.json`
says what the table was built from: the store, which leaves were used and
which were left out, and the sources with their sha256. Tables on means are
those of release 2.0.0, linked into the release and checked against its
`MANIFEST.json`, except those of energy valued. Release 2.0.0 priced that
outcome in GJ at prices per kWh, so the workflow builds those tables again. A
table on means named `<name>_ir_means.parquet` or
`<name>_country_means.parquet` is built by `build_means` from the projection
store, with `flexdamage-build --target means`, and kept. `MANIFEST.json` says
what it was built from, as for a table on every draw. [Units](units.md) gives
the conversion.

By impact region, a fit on every draw reads a draws folder (`data.format:
draws`). Rule `build_draws` writes it under `inputs/` from the sector's
projection store. The folder lists the store's leaves with their temperature,
income and population, but does not hold their rows. The fit reads rows from
the store itself, with a pool of workers on one node. It works in rounds and
keeps each finished round in a run folder until the fit ends. A job submitted
again therefore goes on from its last round instead of starting over.

Each sector has one draws folder per layer, shared by its datasets.
Agriculture has one per crop. The energy valued folder also holds the fuel
prices used to value it. The agriculture valued folder holds each region's
trading group, because its fit clusters standard errors by trading group.
`MANIFEST.json` lists each folder's files and sources with their sha256. It
also lists the weights a sector puts on each climate model's table.

### Two environments

Snakemake and its Slurm plugin run in one Python environment
(`snakemake==9.27.2`, `snakemake-executor-plugin-slurm==2.8.0`). Fits run in a
second one, the release environment. It holds package dependencies at the
versions the parameters were fitted with. Key `python` names that
environment's Python, and every rule command runs with it. The two are kept
apart because the plugin needs a newer numpy than the release uses.

### Config

`workflow/config/release.yaml` says what the workflow makes and where it puts
it. Any first-level key can also be given on the command line, after
`--config`.

| Key | Meaning |
|---|---|
| `version` | Release version. `check` makes sure files were written by this version. |
| `place` | Release folder. |
| `work` | Folder for what stays out of the archives: each fit's config and folder. |
| `runs` | Both runs, each with its constraint preset. |
| `sectors`, `subsectors`, `samples`, `resolutions`, `formats` | Datasets to make. An empty value means all of them. `samples` is `means` or `draws`, `resolutions` is `ir` or `country`, and `formats` is `table` or `folder`. A dataset by impact region on every draw reads a draws folder. |
| `python` | Python of the release environment. |
| `inputs.reference` | Inputs folder of the earlier release. Tables on means are linked to it, except those the workflow builds. |
| `climate`, `climate_sha256` | Temperature file the draws folders are built from, and the sha256 it must have. |
| `build` | Other files the draws folders are built from. `econ` and `weights` are shared by all sectors, and `build.<sector>` gives each sector's `store`. A value under a sector, or under `build.<sector>.<layer>`, replaces the shared one. In a store, `{name}` stands for the folder name without `_ir_draws`, which is the crop for agriculture. `prices` is the price file of a layer valued at prices. Tables the workflow builds take the values of their sector and layer. `years` and `absent_as_zero` are passed to the builder when given. |
| `keep_rounds` | With `true`, a draws fit keeps its run folder after it ends. |
| `compare` | Parameters folder of the earlier release, and tolerances. With `strict`, the release fails when a dataset is outside them. |
| `commit` | Library commit, for a copy of the repository with no git history. |

### Commands

On Midway, run these from the repository root, inside `tmux` so the launch
survives a lost connection:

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

To make one sector or one dataset in a folder of its own:

```bash
snakemake $P --config $C sectors=energy subsectors=total place=/path/to/test/place work=/path/to/test/work
```

`--config` takes every word that follows it, so a target such as `jobs` must
come before it.

Draws folders are built from the temperature file that `climate` names. That
file must have the sha256 given in `climate_sha256`. The workflow will not
build a folder from a file with another sha256. If a folder was already built
from such a file, the release stops when it reaches that folder, before any
fit reads it. When the file is somewhere else, give its copy as
`climate=/path/to/temperature.csv`. `MANIFEST.json` records the path and
sha256 of the file each folder was built from.

Running the same command again runs only what is missing. After a failure or
a stop, finished fits are kept. When a table or config changes, its fits run
again, and so does every step after them. A code change does not trigger
this. To run a fit again after a code change, remove its `fit.json`.

Tests have a small release that runs on a laptop in a few minutes. It uses
made-up tables and writes into `test-release/`. It leaves out datasets that
read a draws folder, because a draws folder is built from a projection store:

```bash
snakemake --cores 4 --configfile workflow/config/test.yaml
```

### Resources of a job

`workflow/config/resources.yaml` holds the CPUs, memory and time limit of every
rule. It has extra entries for datasets that need more, and it sets the number
of workers for fits that read a draws folder. Each job goes to the first of
partitions `caslake`, `cil` and `amd` with room for its CPUs and memory. It
runs under account `cil`, with a QOS equal to the partition.

A job killed for running out of memory is submitted again with 1.5 times its
memory, up to the largest node. It gets three attempts in all. A job that
fails for any other reason is not run again, and its log says why.

### Folders of a release

Folder `place` holds what the release keeps:

| Path | Contents |
|---|---|
| `inputs/` | Tables and draws folders, and `MANIFEST.json` with the sha256 of each. |
| `parameters/<run>/` | Four files for every dataset. |
| `release/` | Both archives, `README.md` and `manifest.json`. |
| `logs/<rule>/` | One log for each job. Each attempt starts with its node, Slurm job, partition, CPUs and memory. It ends with the exit code, the seconds it took and its peak memory. |
| `benchmarks/<rule>/` | Time and memory of each job, as Snakemake measures them. |
| `record/check.txt` | Findings of the check. |
| `record/compare_largest.tsv` | One line per quantity: its largest difference from the earlier release, the dataset where it occurs, and the tolerance. |
| `record/compare.tsv` | Same comparison, by dataset and run. |
| `record/provenance/<run>/<dataset>.json` | Record of each fit. It holds the sha256 of its input, config and files, the commit, package versions, Slurm job, gamma, regions, time and memory. |
| `record/benchmarks.tsv`, `versions.json`, `datasets.tsv` | Every job in one table, versions used in the run, and the table of datasets. |

Folder `work` holds what stays out of the archives. `variants/` has each fit's
config. `fits/` has a folder per fit with its `fit.json`. While a fit that
reads a draws folder runs, its folder also holds run folder `rounds/`.
`jobs.tsv` is the table of jobs. In `.snakemake/`, Snakemake keeps its own
files and the output of Slurm jobs. Each launch's log is in `.snakemake/log/`
of the folder where the command ran.

Snakemake can also write a run report: one HTML file with the jobs, their
times and the check tables. A relative path is taken inside `work`:

```bash
snakemake --report report.html $P --config $C
```

## Step by step

### 1. Standardize

This step reads source data, which can be zarr, parquet or CSV. It writes a
parquet file with 11 columns and a fixed schema, so every later step reads the
same layout whatever the source. The YAML config maps source columns to the
standard ones:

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

Gamma comes from a fixed-effects regression, run with pyfixest:

$$\log N_{it} = \sum_k \theta_{i,k}(T_t) + \gamma \log Y_{it} + \delta_t$$

Fixed-effect groups combine the sign of y, the region and the temperature
bin, floor(T / 0.5), as in sign(y) $\times$ region $\times$ floor(T / 0.5).
Standard errors are clustered two ways, by group and by year. The step returns
19 gamma quantiles, drawn from $N(\hat{\gamma}, SE)$.

With `estimation.gamma.backend: sums`, the same regression is solved from
sums. A cell is one group in one year, and both fixed effects are constant
inside it. The fit therefore needs only seven sums per cell, not the rows
themselves. Gamma and its standard errors match pyfixest up to its demeaning
tolerance.

### 3. Regional polynomials (x19 parallel)

For each gamma quantile, DuckDB computes every region's sufficient statistics
with one GROUP BY. Numpy then solves a 3x3 system per region, which gives its
intercept, alpha and beta.

$$N_{it} / Y_{it}^{\gamma} = \delta_i + \alpha_i T_t + \beta_i T_t^2$$

Constraints on the coefficients are set in the config:

```yaml
estimation:
  constraints:
    - parameter: "beta"
      type: "max"
      value: 0        # beta <= 0 for agriculture
```

Constraints can also be written as a mapping with a preset:

- `none` fits each region by least squares.
- `bounds` applies bounds listed in the config (the sector's bound of
  release 1.3.1).
- `rules` applies shape rules written in the config.

The list above is the same as preset `bounds` with that list. A config with
`none` can keep its `bounds`. They are not applied, but changing the preset to
`bounds` fits the same config with them. Rules can apply to all regions or
only to groups of them:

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

Where a rule binds, the region has no variance along that rule, just as with
a bound. Metadata counts rows and regions that sit on a constraint, in
`n_constrained_rows` and `n_constrained_regions`.

### 4. Error terms

$\rho$, $\zeta$ and $\eta$ are computed in a single SQL pass. Some regions
have an outcome with no variation, such as a crop not grown there. Their
residuals have no correlation with global ones, so their $\rho$ is 0.
Metadata counts these regions in `n_no_variation_regions`.

### 5. Export

The result is a CSV with 13 columns and a metadata JSON. Rows are sorted by
region and, inside a region, by gamma quantile. The 13th column, `quantile`,
holds the probability of each row's gamma quantile. It is written when
`output.quantile_column: true`, which every release config sets. Without it,
the file has the other 12 columns. When `sector.layer` is `physical` or
`valued`, the layer follows the subsector in file names, as in
`mortality__allcause__valued__regional_parameters.csv`.

## Fits on every draw

A dataset by impact region on every draw has 8 to 16 billion rows. Energy has
half a billion, because it has no batches. Every estimation step depends on
the rows only through sums. With the sums backend, rows are therefore read in
tasks that never hold them all in memory. Each task turns its rows into a
small table of partial sums with one query. A reduce then adds up the partial
sums of all tasks and solves. Estimation takes four such rounds, and each
round needs the result of the one before:

| Round | Sums of its map | Result of its reduce |
|---|---|---|
| a | Row counts by outcome size, weighted means by year and scenario, and temperature sums by region. | Rows for the trim, and global means. |
| b | Sums of the gamma regression in each cell. | Trim threshold, gamma and its standard errors. |
| c | Sums of the regional fit for each region and gamma quantile. | Regional curves and the HC1 standard error of gamma. |
| d | Residual sums for each region and gamma quantile. | Error terms. |

Numbers are the same as in the steps above. Rounds change how rows are read,
not what is fitted.

A config with `data.format: draws` reads a draws folder
([Inputs](inputs.md#impact-region-datasets-on-every-draw)). Each of its tasks
is one climate model in one scenario. A task reads its climate model's leaves
one after another from the projection files. It hands them to DuckDB together
with their temperature, income and population. No table of rows is ever
written. A config that reads a table can use the sums backend too, and then
its whole table is one task.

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

`scripts/run.py` runs such a config like any other, with one worker and a
temporary run folder.

For each round, the run folder holds every task's partial sums with their
record, the reduced tables and `result.json`. A round is not run again when
its result is already there with the same settings. A task's map is not run
again when its partial sums are there and its files did not change. A run
that stopped therefore goes on from where it was. The reduce stops in three
cases: when a task's partial sums are missing, when a task's files changed
between two rounds, or when rounds do not count the same rows. Rounds a and b
and the map of round c do not depend on constraints. Fits that differ only in
their constraints can therefore share them in one run folder. Each fit then
has its own folder for the reduce of round c and for round d.

Each dataset runs on one node. Each worker has its own threads and its share
of memory. When memory cannot give every worker 4 GB, fewer workers run. The
reduce of round c and round d run once for each of the 19 gamma quantiles. In
release 2.1.0, each fit had 33 workers on 64 CPUs. A dataset of 8 to 16
billion rows took 14 to 70 minutes and 113 to 161 GB at its peak. An energy
dataset took 4 to 33 minutes and up to 77 GB. Each release's
[Computing resources](diagnostics/v2.1.0/resources.md) page gives time, core
hours and memory of each of its fits.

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
