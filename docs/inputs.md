# Inputs

The configs of the release, those under `configs/` that set `sector.layer`, read
their input tables from one folder on the Research Computing Center of the
University of Chicago:

```
/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/<sector>/<layer>/<resolution>/
```

The layer is `physical` or `valued` and the resolution is `ir` (impact regions)
or `country`. A config names its table by its path under `inputs/`, as in
`energy/physical/ir/<file>.parquet`, and not the folder itself:
[Pipeline](pipeline.md) says how a config is run.

`MANIFEST.json` at the top of the folder lists every file with
what built it, its rows, columns, units and sha256, and where it was copied
from. The tables are built from the projection outputs outside this repository
and are not distributed with the package, so running these configs needs
access to that folder.

## Builders of the tables

The scripts that built these tables are not part of the package. A copy of
each is kept beside the tables, in

```
/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/builders/
```

with `BUILD.md`, which gives for every table the steps that produced it, their
commands, the projection outputs they read and where its entry is in
`MANIFEST.json`. The scripts `scripts/build_*_input.py` of this repository
built the inputs of release 1.3.1. They do not build the tables of release
2.0.0.

The package builds these tables itself, from the projection store of the
sector, with the command that writes the draws folders
([below](#impact-region-datasets-on-every-draw)) and the same arguments:

```bash
flexdamage-build labor --layer physical --target means ... --out labor/physical/means
flexdamage-build labor --layer physical --target country-draws ... --out labor/physical/country_draws
```

`--target means` writes `ir_means.parquet` and `country_means.parquet`: one row
per scenario, year and region, the outcome of each climate model averaged over
its batches and then over the climate models with their weights. Where a
climate model has no value the others share its weight, and `n_models` counts
those that went in. `--target country-draws` writes `country_draws.parquet`: one
row per scenario, batch, climate model, year and country. The outcome of a
country is the mean of its impact regions weighted by population, or their sum
over the population of the country when the store holds totals. Mortality
physical and the crops take it from the files the projection aggregated
itself, which each leaf holds beside its own; a leaf without them is left out
of the tables by country. Agriculture valued keeps the trading group of each
region, and a country has the group most of its regions have. A row none of
whose outcomes has a value is not written. Each table has its entry beside
it, `<table>.manifest.json`, with its rows, columns, units and sources.

The growth model is in the column `model`, and the temperature as the
temperature file has it in `temperature_anomaly`. The tables on means hold the
numbers of the tables of release 2.0.0: to the last bit for labor, energy
physical and mortality physical by impact region, and to the rounding of the
sums for the others. Energy valued by country differs by the rounding of 32
bits, because the library values each region before it takes a mean. The rows
of 2.0.0 without a value are not in them.

The tables on means of energy valued are not those of release 2.0.0, which
priced the outcome in GJ at prices per kWh. The workflow of a release builds
them with `--target means`, as `inputs/energy/valued/ir/energy_ir_means.parquet`
and `inputs/energy/valued/country/energy_country_means.parquet`: their numbers
are those of 2.0.0 times 277.78, the kWh of a GJ, to the rounding of the sums.

## Rows and columns of a table

Each table has one row per scenario (RCP, SSP and economic model), year and
region. The outcome is the mean over climate models, each with its weight.
A dataset by country fitted on these means has `_country_means` in its name.
The configs name the columns they read:

| Column | Meaning |
|--------|---------|
| `region`, `year` | Region code and year. |
| `rcp`, `ssp` | The scenario. |
| outcome | One column per subsector, named in `data.columns.y` of its config. |
| `temperature_anomaly_2001_2010` | Global mean temperature anomaly relative to 2001 to 2010, the period the configs fit on. |
| `temperature_anomaly_1986_2005` | The same anomaly relative to 1986 to 2005, the period of release 1.3.1. |
| `gdppc` | GDP per capita, 2019 USD PPP per person, from the CIL store `integration-econ-bc39.zarr`. |
| `pop` | Population, the weight of the fit. |

Mortality by country names its outcome and temperature with the suffix
`_model_weighted`. Agriculture valued also has `trading_group`, the column
its standard error is clustered by.

## Country datasets on every draw

Each dataset by country comes twice. `<name>_country_means` is fitted on the
means described above. `<name>_country_draws` is fitted on every Monte Carlo
draw: one row per batch and climate model, with the temperature of the draw's
own climate model. Energy has no batches, so its rows are climate models.
This is the fit that release 1.3.1 published as `<name>_country`.

In a dataset on draws gamma is fixed at the value fitted on the means, and the
gamma fitted on the draws is kept beside it as `gamma_fitted` in
`global_results.json`. Its 19 quantiles all equal that value. With
`estimation.gamma.fixed_se` set to the standard error of the fit on the means,
they are the 19 quantiles of the dataset on means instead. Everything else in
its config is that of the dataset on means. Agriculture valued keeps SSP2 and
SSP3, as its dataset on means does.

The tables per draw are large and are not kept. The configs name them
`inputs/<sector>/<layer>/country_draws/<name>_country_draws.parquet`, where the
name is the sector, or the crop. The workflow of a release builds each from
the projection store with `flexdamage-build --target country-draws`, and
`MANIFEST.json` says what it was built from.

## Impact region datasets on every draw

A dataset named `<name>_draws` is fitted by impact region on every draw. With
24,378 regions, 90 years and several thousand draws its rows are 12 to 17
billion, too many to keep as a table. Its input is a draws folder instead: the
list of the leaves of the projection to read, and what else a row needs. The
fit reads the outcome from the leaves themselves and never stores the rows:
[Pipeline](pipeline.md#fits-on-every-draw) says how.

A leaf is one draw of the projection: a batch of the Monte Carlo, a scenario
(RCP), a climate model, a growth model and an SSP.

| Sector | Layer | A leaf | Outcome |
|--------|-------|--------|---------|
| labor | physical, valued | A folder of the projection tree, with the file of the projection and the one with the historical climate. | The first less the second, for all workers and for each risk group. The valued layer is a total of the region, put per person. |
| mortality | physical | A folder of the projection tree, with the projection, the one with the historical climate and the adaptation costs. | Deaths per person with full adaptation and the upper bound of its costs, less the historical climate. |
| mortality | valued | A member of the store of a batch: an RCP, a climate model, an SSP and a growth model. | Monetized deaths less those of the historical climate, plus the monetized costs, over the population. |
| agriculture | physical | A folder of the tree of a crop, with two files named after the crop. | The log change in yield, less the historical climate. |
| agriculture_value | valued | A folder of the valuation tree, with one file. | The change in welfare of the region, over its population. The trading group of each region is kept, to cluster by. |
| energy | physical, valued | A member of the median runs, in the tree of each fuel. Energy has no batches. | Each fuel less its historical climate, and their sum, in GJ per person. The valued layer is each fuel in kWh (277.78 kWh a GJ) times its price by country and year, which is per kWh. |

`flexdamage-build` writes the folder from the projection store of the sector,
the temperature file, the income store and the folder of the weights tables of
the climate models:

```bash
flexdamage-build labor --layer physical --target ir-draws \
    --store /path/to/projection/store \
    --climate /path/to/temperature.csv \
    --econ /path/to/income.zarr \
    --weights /path/to/weights/tables \
    --out labor/physical/ir_draws/labor_ir_draws --workers 32
```

`--years FIRST LAST` takes other years than those of the sector, and
`--prices FILE` gives the prices of a layer valued at prices. The folder has
no date in a name, and its files are these:

| File | What it holds |
|------|---------------|
| `leaves.parquet` | One row per leaf: its batch, RCP, climate model, growth model and SSP, where it is, whether it is used and why not, and its weight. |
| `temperature.parquet` | The temperature anomaly of each climate model and year, as the temperature file has it and relative to 2001 to 2010. |
| `economics.parquet` | GDP per capita and population by SSP, growth model, year and region. |
| `regions.parquet` | The regions in the order of the arrays of a leaf, with their country. |
| `prices.parquet` | The price of each fuel by country and year. Energy valued alone. |
| `draws.json` | The sector, layer, outcomes, units and years, the leaves used and left out by reason, and the sources with their sha256. |

A leaf is used when it has the files of its sector, its scenario is one the
sector fits, and its climate model has a temperature series. The module of
each sector, under `src/flexdamage/build/sectors/`, says what its leaves must
hold. The others stay in `leaves.parquet` with the reason, and `draws.json`
counts them by reason.

The weight of a row is the population of its region times the weight of its
leaf. The weight of a leaf is the weight of its climate model in the weights
table of its RCP, over the number of leaves of that model used in its scenario
(RCP, SSP and growth model): a model keeps its weight however many batches it
has. The build stops when a climate model with a weight has no leaf to use in
a scenario, and names the scenarios and the models. The weight of such a model
is not shared among the others. `--absent-as-zero` gives the weight 0 to a
climate model the tables do not list.

A config reads the folder with `data.format: draws`. `data.source` is the
folder, `columns.y` one of the outcomes listed in `draws.json`,
`columns.temperature` a column of `temperature.parquet`, and `columns.cluster`,
if any, a column of `regions.parquet` or of the leaves. The fit takes the sums
backend, and as for the country datasets on every draw gamma is fixed at the
value fitted on the means, with the gamma fitted on the draws kept as
`gamma_fitted`:

```yaml
data:
  source: labor/physical/ir_draws/labor_ir_draws
  format: draws
  columns:
    y: labor_combined
    temperature: temperature_anomaly_2001_2010
    income: gdppc
    weight: pop
    region: region
    year: year
    scenario_columns: [rcp, ssp]

estimation:
  gamma:
    backend: sums
    fixed: -0.2110501335763913
```

## Outcomes by sector and layer

| Sector | Layer | Units | Notes |
|--------|-------|-------|-------|
| mortality | physical | deaths per person per year | Full adaptation, with the upper bound of the adaptation costs. |
| mortality | valued | 2019 USD per person per year | |
| labor | physical | minutes per worker per day | All workers, high-risk workers and low-risk workers. Gamma is fixed at 0 for the two risk groups. |
| labor | valued | 2005 PPP USD per person per year | Gamma is fixed at 1 for the two risk groups. |
| energy | physical | GJ per person per year | Total, electricity and other fuels. The files of the projection label it `kWh/pc`; the values are GJ. |
| energy | valued | dollars per person per year | Prices per kWh that grow 1.4 percent a year, on the outcome put from GJ to kWh. The currency year of the prices is not established. |
| agriculture | physical | log change in yield | Eight crops. |
| agriculture_value | valued | dollars per person per year | Fitted on SSP2 and SSP3. SSP4 is left out because its valuation in the source data is not usable. |

Every config of the release fits gamma on the log of the absolute outcome
(`estimation.gamma.dependent: log_abs`) and names the unit class of its
outcome: `physical` for physical outcomes, `open` for physical energy and
`monetary` for the valued layers.

## Results

The configs fit the regions without constraints and write the result files of
every dataset to one flat folder,
`/project/cil/gcp/flex_damage_funcs/v2.0.0/parameters/unconstrained/`. This is
the main set of results of the release.

A second set, in `v2.0.0/parameters/constrained/`, comes from the same configs
with `estimation.constraints.preset` changed from `none` to `bounds`. That
applies the bound each config lists, the one release 1.3.1 put on beta: at
least 0 for mortality and energy, at most 0 for labor, agriculture and
agriculture valued. The metadata of a dataset names its preset and its
constraints. The gamma of a dataset is the same in both sets, since the
constraints act on the regional fit alone.

The folder `parameters/` one level up from `v2.0.0/` holds the output of the
run behind release 1.3.1 and is not changed.
