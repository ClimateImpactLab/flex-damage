# Diagnostics of release @@VERSION@@

**New in 2.1.0.**

- Release 2.1.0 keeps every dataset of 2.0.0 and adds 23 fits by impact region on every Monte Carlo draw in each
  run. These fits take gamma and its uncertainty from the same dataset fitted on means, so only the regional curves
  and the error terms change.
- Fits by country on every draw now carry that uncertainty too: in 2.0.0 their 19 gamma quantiles were all equal,
  except for the labor risk groups, whose gamma is fixed.
- Fits on means match 2.0.0, except valued energy.
- Energy physical values are in GJ per person per year, not kWh as 2.0.0 said, and valued energy is now priced
  after converting GJ to kWh, so it is about 278 times larger than in 2.0.0.

```{python}
#| label: setup
#| include: false
import numpy as np
import pandas as pd

import figstyle as fs
import figures_overview as FO
import sitedata as sd
import tables as TB
from datasets import SPECS

fs.use()
GAM = sd.all_gammas()
DRAWS = sd.draws_gammas()
```

```{python}
#| label: txt-intro
#| output: asis
fits = {r: sum(sd.Dataset(s.slug).present(r) for s in SPECS) for r in sd.RESOLUTIONS}
kinds = [(fits["ir"], "fitted by impact region on means over Monte Carlo draws"),
         (fits["ir_draws"], "by impact region on every draw"),
         (fits["country"], "by country on means"), (fits["draws"], "by country on every draw")]
said = [f"{n} {what}" for n, what in kinds if n]
print(f"Release @@VERSION@@ has {sum(fits.values())} datasets in each of its two runs, one unconstrained and one "
      f"constrained: {', '.join(said[:-1])} and {said[-1]}. They cover {len(SPECS)} outcomes, each a sector or "
      "subsector in one layer. Each outcome has its own page, with its fits side by side: maps, response curves and "
      "how closely each fit follows the projections.")
```

Parameters are on Zenodo, [doi:@@DOI@@](https://doi.org/@@DOI@@). Figures are drawn from result files and fit
inputs. The [data archive](@@DATA_ZIP@@) holds the tables behind every figure, so each number can be checked, and
the interactive maps.

## Gamma by dataset

```{python}
#| label: fig-gamma-all
#| classes: fig-col2
#| fig-cap: "**Gamma of every dataset, with its unit-class band.** Income elasticity of the 46 datasets fitted on means, for the physical layer (a) and the valued layer (b). Filled circles are fits by impact region, open circles fits by country. Each line spans the 5th to 95th of 19 gamma quantiles. The grey band is the range the unit class allows: below 0 for a physical outcome, 0 to 1 for a monetary one, and no band for physical energy. A diamond is a gamma fixed by the config. A vermillion point with an asterisk lies more than 3 standard errors outside its band. Gamma does not depend on constraints, so one value serves both runs. Fits on every draw keep the gamma and 19 quantiles of the same dataset fitted on means, so they are not drawn again; the gamma they estimate themselves is under Fits on every draw."
FO.gamma_forest(GAM);
```

## Global damage against warming

```{python}
#| label: fig-global
#| classes: fig-col2
#| fig-cap: "**Global damage by sector against warming, physical layer.** Each line is the damage of each impact region at its own 2050 SSP2 income and median gamma quantile, averaged over regions with population weights, one line per subsector. Solid lines are the unconstrained run, dashed lines the constrained run. The band spans the 5th to 95th of 19 gamma quantiles for the first subsector of each panel. Each panel is in its sector's unit: deaths per 100,000 people for mortality, and 100 times the log change in yield for agriculture. Agriculture is weighted by population too, because result files hold no production weights."
FO.global_curves();
```

```{python}
#| label: fig-valued
#| classes: fig-col1
#| fig-cap: "**Valued damages as a share of GDP.** Valued damage over GDP, both weighted by population, in percent, at 2050 SSP2 income, median gamma quantile and unconstrained run. It shows mortality, labor (all workers), energy (total), crops and their sum. A positive value is a loss. GDP per person is in 2019 USD PPP, and mortality in 2019 USD. Labor is in 2005 PPP USD, energy and crops in 2005 USD; all three are converted to 2019 USD with the factor 1.273526, the one DSCIM uses for labor, energy and agriculture."
FO.valued_share();
```

## Constraints

```{python}
#| label: fig-bound-shares
#| classes: fig-col1
#| fig-cap: "Share of units whose beta sits on its bound in the constrained run, by dataset. Filled markers are impact regions, open markers countries, both fitted on means."
FO.bound_shares();
```

## Datasets

```{python}
#| label: tbl-datasets
#| tbl-cap: "Every dataset fitted on means, by impact region or by country: gamma, unit-class band and flag, units, share of units on the bound in the constrained run, and R2 of the gamma regression. Each name links to its page."
#| output: asis
shares = []
for s in SPECS:
    dd = sd.Dataset(s.slug)
    for res in ("ir", "country"):
        try:
            ns, _ = dd.get(res, ["constrained"])
        except sd.Missing:
            continue
        mc = ns.med_c
        shares.append((s.slug, res, float(((mc.beta.abs() < 1e-15) & (mc.sigma22 == 0)).mean())))
sh = pd.DataFrame(shares, columns=["slug", "resolution", "share_on_bound"])
print(TB.t1(GAM.merge(sh, on=["slug", "resolution"], how="left")))
```

## Fits on every draw

Fits on every draw use each Monte Carlo draw of the projections, for every climate model and scenario, instead of
averaging draws first. They keep gamma and its 19 quantiles from the same dataset fitted on means, so both fits
scale damages with income in the same way. What changes are the error terms: zeta and eta now also carry how much
draws spread around their mean. The gamma a fit on every draw estimates by itself is still saved, as
`gamma_fitted` in `global_results.json`.

```{python}
#| label: fig-gamma-draws
#| classes: fig-col2
#| fig-cap: "**Gamma fitted on means against gamma fitted on every draw.** (a) One point per dataset. Filled points are fits by impact region, open points fits by country. Circles are the physical layer, squares the valued layer. Lines span 1.96 standard errors each way: horizontally the clustered standard error of gamma fitted on means, vertically that of gamma fitted on every draw. The dashed line marks equal values. (b) Gamma fitted on every draw minus gamma fitted on means, by dataset, with 1.96 standard errors of the difference, treating the two estimates as independent. The config fixes the gamma of the labor risk groups, so for them both values are the fitted ones saved beside it."
FO.gamma_draws(DRAWS);
```

```{python}
#| label: tbl-gamma-draws
#| tbl-cap: "Gamma fitted on means and on every draw, by dataset: the numbers behind the figure. The last columns check that files of each fit on every draw hold gamma and the 19 quantiles of the same dataset fitted on means."
#| output: asis
print(TB.t_draws(FO._ordered(DRAWS)))
```

### Sources of deviation

Each draw is its scenario mean plus a deviation. The deviation has two sources: climate models, how far each
climate model mean is from the scenario mean, and Monte Carlo, how far each draw is from its climate model mean.
Where the deviation is larger than the mean, it sets the log of the draw's size, so gamma fitted on every draw moves
toward the gamma of the deviations. For seven datasets, gamma was fitted on each of these alone, with the same trim,
fixed effects, weights and clusters as the fit on every draw. Fits on scenario means and on every draw are those of
the release. The others were run only for this figure and are in `gamma_parts.tsv` in the data archive.

```{python}
#| label: fig-gamma-sources
#| classes: fig-col2
#| fig-cap: "**Gamma fitted on each source of deviation.** (a) Gamma of seven datasets by impact region, with 1.96 clustered standard errors. Each dataset is fitted on scenario means, climate model means, every draw and deviation from the scenario mean, and on each source of deviation alone. Climate models is the climate model mean minus the scenario mean; Monte Carlo is the draw minus its climate model mean. Energy has no Monte Carlo: each of its draws is a climate model mean, so its deviation comes from climate models alone. (b) Share of rows where each source is larger than the mean it is measured from; the darker shade marks rows where it is more than 3 times larger. Gamma fitted on every draw lies between gamma fitted on scenario means and gamma of the deviation, nearer the deviation the more often the deviation is larger."
FO.gamma_sources(sd.gamma_parts(), sd.gamma_shares());
```

```{python}
#| label: tbl-gamma-sources
#| tbl-cap: "Gamma fitted on each source of deviation, with its clustered standard error in parentheses."
#| output: asis
print(TB.t_sources(sd.gamma_parts()))
```

### Error terms on every draw

```{python}
#| label: fig-errors-draws-all
#| classes: fig-col2
#| fig-cap: "**Error terms fitted on every draw against those fitted on means.** For each impact region, zeta (a) and eta (b) fitted on every draw are divided by the same term fitted on means, at the median gamma quantile, unconstrained run. The circle is the median ratio over regions; the thick line spans 25 to 75 percent of regions and the thin line 10 to 90 percent, on a log scale. Regions where either value is 0 are left out. Both fits share gamma, so both terms are in the same unit, per (USD per person) to the power gamma."
ERR = FO.error_ratios()
FO.errors_draws_all(ERR);
```

```{python}
#| label: tbl-errors-draws
#| tbl-cap: "Zeta and eta fitted on every draw over those fitted on means: median ratio over impact regions, unconstrained run."
#| output: asis
print(TB.t_errors(FO._ordered(ERR)))
```
