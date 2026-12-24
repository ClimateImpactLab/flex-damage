# Units & Methodology

This page gives the unit of every variable in the parameter files, and
where each one comes from.

## Damage function

Damage function:

$$D(T, Y) = (\alpha\,T + \beta\,T^2) \cdot Y^{\gamma}$$

Symbols and their units:

| Symbol | Meaning | Units |
|--------|---------|-------|
| $D$ | Outcome (damage). Sector-specific (see below) | sector-specific |
| $T$ | Global mean temperature anomaly (identical across regions) | degrees Celsius above reference-period climatology, 2001 to 2010 since release 2.0.0 |
| $Y$ | GDP per capita | 2019 USD PPP per person (`gdppc` of the CIL store `integration-econ-bc39.zarr`) |
| $\alpha$, $\beta$ | Region-specific linear and quadratic coefficients | $D$-units / °C and $D$-units / °C² |
| $\gamma$ | Globally-fitted income elasticity | dimensionless |

## Outcome units per sector

| Sector | Subsector | Outcome units | Description |
|--------|-----------|---------------|-------------|
| mortality | allcause | deaths per person per year | Excess all-cause all-age deaths per person per year attributable to climate change, with full adaptation and the upper bound of the adaptation costs. |
| labor | combined | `mins/worker/day` | Change in productive minutes per worker per day for all workers. Negative values indicate productivity loss; positive values indicate gain. |
| labor | high_risk | `mins/worker/day` | Same as combined, for the high-heat-exposure worker subpopulation. |
| labor | low_risk | `mins/worker/day` | Same as combined, for the low-heat-exposure worker subpopulation. |
| energy | total | GJ per person per year | Climate-attributable change in total electricity + non-electricity energy consumption per capita, rebased to 2005 baseline. |
| energy | electricity | GJ per person per year | As above, electricity only. |
| energy | non_electricity | GJ per person per year | As above, non-electricity (e.g., natural gas, oil) only. |
| agriculture | corn / rice / soy / sorghum / cassava / wheat_combined / wheat_spring / wheat_winter | `log_yield_change` | Log change in crop yield (kg/Ha, log scale): $\log(\text{yield}_{\text{climate}}) - \log(\text{yield}_{\text{histclim}})$. |

This table covers the physical layer. Each sector's valued layer is in
dollars per person; [Inputs](inputs.md) describes it with the release
inputs.

Energy is in GJ per person per year, the unit of the energy paper (Rode et al.,
2021). The energy projection files label their variable `kWh/pc`, but its
values are GJ per person. Fuel prices are per kWh, so the valued layer converts
the outcome to kWh, 1000/3.6 = 277.78 kWh per GJ, before pricing it.

Sign of $D$ means different things in each sector:

- Mortality: positive $D$ means excess deaths.
- Labor: negative $D$ means a loss of productivity, the usual sign under warming in hot countries. Positive $D$ means a small gain, which happens at times in temperate countries.
- Energy (total / electricity): positive $D$ means more energy consumed.
- Energy (non-electricity): typically negative under warming.
- Agriculture: negative $D$ means yield decline.

## Temperature units

- Variable: global mean surface temperature (GMST) anomaly. For
  each CMIP5 climate model, including the SMME surrogate patterns, the annual
  global mean of tas is taken as an anomaly from that model's own
  climatology. These anomalies are then averaged over the climate models for
  each RCP and year. Source: CIL product `GMST_damage-function` (GMTanom).
- Units: °C.
- Baseline: climatology of the input's reference period, 2001 to 2010
  since release 2.0.0. The package does not rebase temperature.
  `data.temperature_reference_period` in the config records the period in
  output files, and it must match the input. Its default, 1986
  to 2005, is the period of release 1.3.1. Over the baseline period, the
  anomaly averaged over models is zero by construction.
- Scope: global, not regional. Every impact region has the same $T$ in a
  given RCP and year. Damages differ between regions only through their own
  coefficients $\alpha_i$ and $\beta_i$ and their income $Y_{it}$.

## Income units

- Variable: GDP per capita, variable `gdppc` of the CIL socioeconomic
  store `integration-econ-bc39.zarr`. It is given for each impact region,
  year, SSP and economic model, and is used as it is. A country takes the
  mean over its impact regions, weighted by population.
- Units: 2019 USD PPP per person.
- Source: SSP projections of the IIASA GDP and OECD Env-Growth models,
  as that store holds them.
- Use: apply the parameters with income in this same unit. The regional fit
  is on $N / Y^{\gamma}$, so an income in another unit, $c$ times this one,
  multiplies every damage by $c^{\gamma}$. For example, income in 2005 USD
  PPP is about 1/1.29 of this one.

## Resolution

Parameters are estimated at two resolutions:

- Impact Region (IR): about 24,000 regions within countries, defined by
  the CIL region hierarchy. This is the main resolution for research.
- Country: 245 to 253 country codes, like ISO3 codes. Each country is the
  population-weighted aggregate of its impact regions.

Each dataset is fitted on means over the Monte Carlo draws. It is also
fitted on every draw: by country since release 2.0.0 (`<sub>_country_draws`),
and by impact region since release 2.1.0 (`<sub>_draws`). A dataset on every
draw has the gamma and 19 quantiles of the same dataset fitted on means.

## Files in each parameter bundle

Each fit writes four files, one set for each sector, subsector and resolution:

| File | Contents |
|------|----------|
| `<sector>__<sub>__regional_parameters.csv` | Per-region parameters (one row per region × gamma quantile) |
| `<sector>__<sub>__global_results.json` | Globally-fitted gamma + 19 quantile values + R² |
| `<sector>__<sub>__metadata.json` | Full run config + summary statistics |
| `<sector>__<sub>__README.md` | Unit summary and provenance of the dataset |

When a dataset has a layer, it comes after the subsector in these names
(`<sector>__<sub>__<layer>__...`). The Zenodo archive keeps the first
three files in folder `<sector>/<layer>/<resolution>/<sub>/`, without the
prefix (`regional_parameters.csv`, `global_results.json`,
`metadata.json`). In place of the fourth it has one README per sector.

## Reproducing

Code: <https://github.com/ClimateImpactLab/flex-damage>.

Climate Impact Lab develops the estimation pipeline, which runs at the
Research Computing Center (RCC) of the University of Chicago. Reproducing
the whole chain, from Monte Carlo output of the projections to parameters
and reports, needs access to the RCC and to Climate Impact Lab shared data
folders on Midway. Without that access, anyone
can still read the code and download the parameters from Zenodo.
