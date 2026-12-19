# Inputs

The configs of the release, those under `configs/` that set `sector.layer`, read
their input tables from one folder on the Research Computing Center of the
University of Chicago:

```
/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/<sector>/<layer>/<resolution>/
```

The layer is `physical` or `valued` and the resolution is `ir` (impact regions)
or `country`. `MANIFEST.json` at the top of the folder lists every file with
what built it, its rows, columns, units and sha256, and where it was copied
from. The tables are built from the projection outputs outside this repository
and are not distributed with the package, so running these configs needs
access to that folder.

## What a table holds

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
| `gdppc` | GDP per capita. |
| `pop` | Population, the weight of the fit. |

Mortality by country names its outcome and temperature with the suffix
`_model_weighted`. Agriculture valued also has `trading_group`, the column
its standard error is clustered by.

## Outcomes by sector and layer

| Sector | Layer | Units | Notes |
|--------|-------|-------|-------|
| mortality | physical | deaths per person per year | Full adaptation, with the upper bound of the adaptation costs. |
| mortality | valued | 2019 USD per person per year | |
| labor | physical | minutes per worker per day | All workers, high-risk workers and low-risk workers. Gamma is fixed at 0 for the two risk groups. |
| labor | valued | 2005 PPP USD per person per year | Gamma is fixed at 1 for the two risk groups. |
| energy | physical | kWh per person per year | Total, electricity and other fuels. |
| energy | valued | dollars per person per year | Prices that grow 1.4 percent a year. The currency year of the prices is not established. |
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
