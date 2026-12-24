# Inputs

Release configs are those under `configs/` that set `sector.layer`. They read
their input tables from one folder on the cluster of the Research Computing
Center of the University of Chicago:

```
/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/<sector>/<layer>/<resolution>/
```

Layer is `physical` or `valued`. Resolution is `ir` for impact regions or
`country`. The release workflow links these tables into the new release's
`inputs/` folder. It also builds there the draws folders that datasets by
impact region on every draw read (`<sector>/<layer>/ir_draws/`). A config
names its table by its path inside `inputs/`, as in
`energy/physical/ir/<file>.parquet`, and not by the full folder. This keeps
configs free of paths that only exist on one machine.
[Pipeline](pipeline.md) explains how to run a config.

`MANIFEST.json`, at the top of the folder, lists every file. For each file it
gives what built it, its rows, columns, units and sha256, and where it was
copied from. Tables are built from projection outputs, which live outside
this repository. They are not distributed with the package, so running these
configs needs access to that folder.

## Table builders

Scripts that built these tables are not part of the package. A copy of each
script is kept beside the tables, in

```
/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/builders/
```

together with `BUILD.md`. For every table, `BUILD.md` gives the steps that
produced it, their commands, the projection outputs they read and the table's
entry in `MANIFEST.json`. This repository's `scripts/build_*_input.py` built
the inputs of release 1.3.1. They do not build release 2.0.0 tables.

The package can also build these tables itself, from the sector's projection
store. It uses the same command and arguments as for draws folders
([below](#impact-region-datasets-on-every-draw)):

```bash
flexdamage-build labor --layer physical --target means ... --out labor/physical/means
flexdamage-build labor --layer physical --target country-draws ... --out labor/physical/country_draws
```

`--target means` writes `ir_means.parquet` and `country_means.parquet`. These
have one row per scenario, year and region. Each climate model's outcome is
first averaged over its batches. These averages are then averaged over
climate models, each with its weight. Where a climate model has no value,
other models share its weight, and `n_models` counts the models that went
in.

`--target country-draws` writes `country_draws.parquet`, which keeps every
draw. It has one row per scenario, batch, climate model, year and country. A
country's outcome is the mean of its impact regions, weighted by population.
When the store holds totals instead, it is their sum divided by the country's
population. For mortality physical and crops, the outcome by country comes
from files the projection aggregated itself, which each leaf holds beside its
own. A leaf without these files is left out of the country tables.
Agriculture valued keeps each region's trading group, and a country takes the
group most of its regions have. A row with no value in any of its outcomes is
not written. Each table has an entry beside it, `<table>.manifest.json`, with
its rows, columns, units and sources.

The growth model is in column `model`. Column `temperature_anomaly` holds the
temperature as the temperature file has it. Tables on means reproduce the
numbers of release 2.0.0 tables. For labor, energy physical and mortality
physical by impact region they match to the last bit. For the others they
match up to rounding of the sums. Energy valued by country differs by
rounding of 32-bit numbers, because the library values each region before it
takes a mean. Rows of 2.0.0 with no value are left out.

Tables on means of energy valued are not those of release 2.0.0, which priced
the outcome in GJ at prices per kWh. The release workflow builds them with
`--target means`, as `inputs/energy/valued/ir/energy_ir_means.parquet` and
`inputs/energy/valued/country/energy_country_means.parquet`. Their numbers are
those of 2.0.0 times 277.78, the kWh in a GJ, up to rounding of the sums.

## Rows and columns of a table

Each table has one row per scenario, year and region. A scenario is an RCP,
an SSP and an economic model. The outcome is the mean over climate models,
each with its weight. A dataset by country fitted on these means has
`_country_means` in its name. Each config names the columns it reads:

| Column | Meaning |
|--------|---------|
| `region`, `year` | Region code and year. |
| `rcp`, `ssp` | Scenario. |
| outcome | One column for each subsector. Its config names it in `data.columns.y`. |
| `temperature_anomaly_2001_2010` | Global mean temperature anomaly relative to 2001 to 2010. Configs fit on this one. |
| `temperature_anomaly_1986_2005` | Same anomaly relative to 1986 to 2005, the reference period of release 1.3.1. |
| `gdppc` | GDP per capita, in 2019 USD PPP per person, from the CIL store `integration-econ-bc39.zarr`. |
| `pop` | Population, the fit weight. |

Mortality by country names its outcome and temperature with suffix
`_model_weighted`. Agriculture valued also has `trading_group`, because its
standard error is clustered by trading group.

## Country datasets on every draw

Each dataset by country comes twice. `<name>_country_means` is fitted on the
means described above. `<name>_country_draws` is fitted on every Monte Carlo
draw instead. It has a row per batch and climate model, and each row takes
its own climate model's temperature. Energy has no batches, so each of its
rows is a climate model. Release 1.3.1 had this fit under the name
`<name>_country`.

A dataset on draws fixes gamma at the value fitted on means, so both fits
scale damages with income in the same way. The gamma the draws give by
themselves is still saved, as `gamma_fitted` in `global_results.json`. With a
fixed gamma alone, all 19 quantiles equal that value. The workflow also sets
`estimation.gamma.fixed_se` to the standard error of the fit on means, and
then the 19 quantiles are those of the same dataset fitted on means.
Everything else in the config is the same as for the dataset on means.
Agriculture valued keeps SSP2 and SSP3, as its dataset on means does.

Tables with every draw are large, so they are not kept. Configs name them
`inputs/<sector>/<layer>/country_draws/<name>_country_draws.parquet`, where
the name is the sector, or the crop for agriculture. The release workflow
builds each one from the projection store with
`flexdamage-build --target country-draws`. `MANIFEST.json` records what it
was built from.

## Impact region datasets on every draw

A dataset named `<name>_draws` is fitted by impact region on every draw. With
24,378 regions, 90 years and several thousand draws, it has 8 to 16 billion
rows. Energy has half a billion, because it has no batches. That is too many
rows to keep as a table. The input is a draws folder instead. It lists which
projection leaves to read and holds everything else a row needs. The fit
reads the outcome from the leaves themselves and never stores the rows.
[Pipeline](pipeline.md#fits-on-every-draw) explains how.

A leaf is one projection draw. It belongs to one Monte Carlo batch, one RCP,
one climate model, one growth model and one SSP.

| Sector | Layer | A leaf | Outcome |
|--------|-------|--------|---------|
| labor | physical, valued | A folder of the projection tree. It holds the projection file and the historical climate file. | Projection minus historical climate, for all workers and for each risk group. The valued layer is a regional total, divided by population. |
| mortality | physical | A folder of the projection tree. It holds the projection, the historical climate file and adaptation costs. | Deaths per person with full adaptation plus the upper bound of its costs, minus historical climate. |
| mortality | valued | A member of a batch store, for one RCP, climate model, SSP and growth model. | Monetized deaths minus those of historical climate, plus monetized costs, divided by population. |
| agriculture | physical | A folder of a crop tree, with two files named after the crop. | Log change in yield, minus historical climate. |
| agriculture_value | valued | A folder of the valuation tree, with one file. | Change in regional welfare, divided by population. Each region's trading group is kept, because the fit clusters by it. |
| energy | physical, valued | A member of the median runs, in each fuel tree. Energy has no batches. | Each fuel minus its historical climate, and the sum of fuels, in GJ per person. The valued layer converts each fuel to kWh (277.78 kWh per GJ) and multiplies it by its price per kWh, by country and year. |

`flexdamage-build` writes the folder. It reads the sector's projection store,
the temperature file, the income store and the folder of climate model
weight tables:

```bash
flexdamage-build labor --layer physical --target ir-draws \
    --store /path/to/projection/store \
    --climate /path/to/temperature.csv \
    --econ /path/to/income.zarr \
    --weights /path/to/weights/tables \
    --out labor/physical/ir_draws/labor_ir_draws --workers 32
```

`--years FIRST LAST` sets other years than the sector's. `--prices FILE` gives
prices for a layer valued at prices. No file name in the folder holds a date,
so the same inputs always give the same names. The folder holds these files:

| File | Contents |
|------|---------------|
| `leaves.parquet` | One row per leaf: its batch, RCP, climate model, growth model and SSP, where it is, whether it is used (and if not, why), and its weight. |
| `temperature.parquet` | Temperature anomaly of each climate model and year, both as the temperature file has it and relative to 2001 to 2010. |
| `economics.parquet` | GDP per capita and population by SSP, growth model, year and region. |
| `regions.parquet` | Regions, in the order of a leaf's arrays, with their country. |
| `prices.parquet` | Price of each fuel by country and year. Only energy valued has it. |
| `draws.json` | Sector, layer, outcomes, units and years. It also counts leaves used and left out, by reason, and lists sources with their sha256. |

A leaf is used when three things hold. It has its sector's files, its
scenario is one the sector fits, and its climate model has a temperature
series. Each sector's module, under `src/flexdamage/build/sectors/`, says
what its leaves must hold. Unused leaves stay in `leaves.parquet` with the
reason, and `draws.json` counts them by reason.

A row's weight is its region's population times its leaf's weight. A leaf's
weight is its climate model's weight in its RCP's weight table, divided by
the number of leaves of that model used in its scenario. Here a scenario is
one RCP, SSP and growth model. This way a climate model keeps the same total
weight however many batches it has. When a climate model with a weight has no
leaf to use in a scenario, the build stops and names the scenarios and
models. Such a model's weight is not shared among the others.
`--absent-as-zero` gives weight 0 to a climate model the weight tables do not
list.

A config reads the folder with `data.format: draws`. Then `data.source` is the
folder and `columns.y` is one of the outcomes listed in `draws.json`.
`columns.temperature` is a column of `temperature.parquet`. `columns.cluster`,
when set, is a column of `regions.parquet` or of the leaves. The fit uses the
sums backend. As for country datasets on every draw, gamma is fixed at the
value fitted on means, and the gamma the draws give by themselves is saved as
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
| energy | physical | GJ per person per year | Total, electricity and other fuels. The projection files label it `kWh/pc`, but the values are GJ. |
| energy | valued | 2005 USD per person per year | Valued at prices per kWh that grow 1.4 percent a year, after converting GJ to kWh. |
| agriculture | physical | log change in yield | Eight crops. |
| agriculture_value | valued | 2005 USD per person per year | Fitted on SSP2 and SSP3. SSP4 is left out because its valuation in the source data is not usable. |

Every release config fits gamma on the log of the absolute outcome
(`estimation.gamma.dependent: log_abs`). Each config also names its outcome's
unit class: `physical` for physical outcomes, `open` for physical energy and
`monetary` for valued layers.

## Results

Configs fit regions without constraints. They write every dataset's result
files to one flat folder,
`/project/cil/gcp/flex_damage_funcs/v2.0.0/parameters/unconstrained/`. This
is the release's main set of results.

A second set, in `v2.0.0/parameters/constrained/`, comes from the same
configs with `estimation.constraints.preset` changed from `none` to
`bounds`. This applies the bound on beta that each config lists, which is
the bound release 1.3.1 used. Beta is at least 0 for mortality and energy,
and at most 0 for labor, agriculture and agriculture valued. A dataset's
metadata names its preset and constraints. A dataset's gamma is the same in
both sets, because constraints act only on the regional fit.

Folder `parameters/`, one level above `v2.0.0/`, holds the output of the run
behind release 1.3.1. It is left unchanged.
