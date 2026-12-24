# Units & Methodology

This page documents the units of every variable in the FlexDamage parameter
bundles and the upstream sources they come from.

## Damage function

The flexible damage function is

$$D(T, Y) = (\alpha\,T + \beta\,T^2) \cdot Y^{\gamma}$$

where:

| Symbol | Meaning | Units |
|--------|---------|-------|
| $D$ | Outcome (damage). Sector-specific (see below) | sector-specific |
| $T$ | Global mean temperature anomaly (identical across regions) | degrees Celsius above the climatology of the reference period, 2001 to 2010 in release 2.0.0 |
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

The table gives the physical layer. The valued layer of each sector, in dollars per
person, is described with the inputs of the release in [Inputs](inputs.md).

Energy is in GJ per person per year, the unit of the energy paper (Rode et al.,
2021). The files of the energy projection label their variable `kWh/pc`; its
values are GJ per person. The fuel prices are per kWh, so the valued layer
puts the outcome in kWh, 1000/3.6 = 277.78 kWh a GJ, before it is priced.

Sign conventions:

- Mortality: positive $D$ means excess deaths.
- Labor: negative $D$ means productivity loss (typical sign under warming for hot countries); positive $D$ means small gain (occasional in temperate countries).
- Energy (total / electricity): positive $D$ means more energy consumed.
- Energy (non-electricity): typically negative under warming.
- Agriculture: negative $D$ means yield decline.

## Temperature units

- Variable: global mean surface temperature (GMST) anomaly. Each CMIP5 GCM's
  annual global-mean tas (including SMME surrogate patterns) is expressed as
  an anomaly against that GCM's own climatology, then averaged across GCMs
  within each (rcp, year). Source: the CIL `GMST_damage-function` (GMTanom)
  product.
- Units: °C.
- Baseline: the climatology of the reference period of the input, 2001 to
  2010 in release 2.0.0. The package does not rebase the temperature.
  `data.temperature_reference_period` in the config records the period for the
  output files and must match the input; its default, 1986 to 2005, is the
  period of release 1.3.1.
  The ensemble-mean anomaly is zero over the baseline period by construction.
- Scope: global, not regional. Every impact region shares the same $T$ within
  a given (rcp, year); regional variation in damages enters only through the
  region-specific coefficients $\alpha_i$, $\beta_i$ and income $Y_{it}$.

## Income units

- Variable: GDP per capita, the variable `gdppc` of the CIL socioeconomic
  store `integration-econ-bc39.zarr`, by impact region, year, SSP and model,
  used as it is. For a country, the population-weighted mean over its impact
  regions.
- Units: 2019 USD PPP per person.
- Source: the SSP projections of the IIASA GDP and OECD Env-Growth models, as
  held in that store.
- Use: apply the parameters with income in this same unit. The regional fit is
  on $N / Y^{\gamma}$, so an income in another unit, $c$ times this one,
  multiplies every damage by $c^{\gamma}$. Income in 2005 USD PPP, for example,
  is about 1/1.29 of this one.

## Resolution

Parameters are estimated and published at two resolutions:

- Impact Region (IR): ~24,000 sub-national regions defined by the CIL
  region hierarchy. The default scientific resolution.
- Country: 245 to 253 country codes (ISO3-equivalent), obtained by
  population-weighted aggregation from the underlying impact-region data.

## Files in each parameter bundle

For every `(sector, subsector, resolution)` combination on Zenodo:

| File | Contents |
|------|----------|
| `<sector>__<sub>__regional_parameters.csv` | Per-region parameters (one row per region × gamma quantile) |
| `<sector>__<sub>__global_results.json` | Globally-fitted gamma + 19 quantile values + R² |
| `<sector>__<sub>__metadata.json` | Full run config + summary statistics |
| `<sector>__<sub>__README.md` | Per-sector unit summary and provenance |

A dataset with a layer has it after the subsector in these names
(`<sector>__<sub>__<layer>__...`), and its folder in the archive is
`<sector>/<layer>/<resolution>/<sub>/`.

## Reproducing

Code: <https://github.com/ClimateImpactLab/flex-damage>.

The estimation and report pipeline is developed at the Climate Impact Lab
and runs on the University of Chicago Research Computing Center (RCC).
End-to-end reproduction (from raw projection-system Monte Carlo outputs
through to parameters and reports) requires access to the RCC and to the
shared Climate Impact Lab data directories on Midway. Without that
access, the codebase can still be inspected, and the published parameters
can be downloaded directly from Zenodo.
