# flex-damage

[![Docs](https://img.shields.io/badge/Docs-MkDocs-526CFE?logo=materialformkdocs&logoColor=white)](https://climateimpactlab.github.io/flex-damage/)
[![Developer docs](https://img.shields.io/badge/Developer%20docs-Pipeline%20and%20API-3776AB?logo=python&logoColor=white)](https://climateimpactlab.github.io/flex-damage/#for-developers)
[![Diagnostics](https://img.shields.io/badge/Diagnostics-2.1.0-526CFE?logo=materialformkdocs&logoColor=white)](https://climateimpactlab.github.io/flex-damage/diagnostics/v2.1.0/)
[![Parameters](https://img.shields.io/badge/Parameters-10.5281%2Fzenodo.23048638-1682D4?logo=doi&logoColor=white)](https://doi.org/10.5281/zenodo.23048638)
[![Tests](https://img.shields.io/github/actions/workflow/status/ClimateImpactLab/flex-damage/tests.yml?branch=main&label=Tests&logo=githubactions&logoColor=white)](https://github.com/ClimateImpactLab/flex-damage/actions/workflows/tests.yml)

> Internal tool for the Climate Impact Lab. Runs on the University of
> Chicago RCC cluster (Midway) with access to CIL project data.
>
> This implementation is based on the original CIL FlexDamage code at
> [ClimateImpactLab/flexdamage](https://github.com/ClimateImpactLab/flexdamage/tree/main/src).

`flex-damage` fits statistical emulators of CIL climate impact projections.
Each region gets its own quadratic in temperature; a globally fitted income
elasticity captures adaptation. The damage function is

$$D_{it} = (\alpha_i T_t + \beta_i T_t^2) \cdot Y_{it}^{\gamma}$$

with $T$ in degrees C relative to 2001 to 2010, $Y$ in 2019 USD PPP per
person (`gdppc` of the CIL store `integration-econ-bc39.zarr`), and outcome units that depend on the sector. See the
[documentation](https://climateimpactlab.github.io/flex-damage/paper.html)
for methodology, per-sector units, and parameter format.

## Sectors

Released at impact-region (~24k regions) and country resolution:

- **Agriculture**: corn, rice, soy, sorghum, cassava, wheat (combined, spring, winter)
- **Mortality**: all-cause all-age
- **Labor**: combined, high-risk, low-risk
- **Energy**: total, electricity, non-electricity
- **Agricultural value**: combined (valued layer)

Results come in a physical layer, in the units of each sector, and a valued
layer, in dollars. Each dataset is fitted on the means over the Monte Carlo
draws. By impact region it is also fitted on every draw, read from the
projection files in rounds (since release 2.1.0), with gamma and its 19
quantiles taken from the fit on means. A constrained set of parameters sits
beside the main one.

## Quick start

```bash
git clone https://github.com/ClimateImpactLab/flex-damage.git
cd flex-damage
pip install -e .

# Fit corn, physical layer, by impact region, and write its parameters.
# The config names its table under the inputs folder, so the run is given
# from a folder that links it
mkdir run && cd run
ln -s /project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/agriculture agriculture
python ../scripts/run.py ../configs/agriculture/corn.yaml
```

The input tables are on Midway, under
`/project/cil/gcp/flex_damage_funcs/v2.0.0/inputs/`. The package builds them,
and the draws folders of the fits on every draw, from the projection files
with `flexdamage-build`. A whole release is run with the workflow of
`workflow/`: see the Inputs and Pipeline pages of the documentation.

The documentation site is built and deployed to GitHub Pages by
`.github/workflows/pages.yml`, on every push to `main` that changes the docs.
The figures of its diagnostics pages are made on Midway with
`bash diagnostics/midway.sh WORK` and attached to the GitHub release.

## License

CC-BY-4.0. Climate Impact Lab.
