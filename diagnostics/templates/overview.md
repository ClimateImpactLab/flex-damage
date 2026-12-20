# Diagnostics of release @@VERSION@@

Release @@VERSION@@ has 46 datasets, from 23 sectors, subsectors and layers. Each is fitted by impact region and
by country on the means over the Monte Carlo draws, in two runs, unconstrained and constrained. Each also has a
fit by country on every draw, shown on its own page. The menu has one page per sector, subsector and layer, with
maps, response curves and the fit against the projections.

The parameters are on Zenodo, [doi:@@DOI@@](https://doi.org/@@DOI@@). The figures come from the result files and
from the input tables of the fits. The [data archive](@@DATA_ZIP@@) holds the tables behind the figures and the
interactive maps.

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
```

## Gamma by dataset

```{python}
#| label: fig-gamma-all
#| classes: fig-col2
#| fig-cap: "**Gamma of every dataset, with the band of its unit class.** Income elasticity of the 46 datasets, the physical layer (a) and the valued layer (b). Filled circles, fits by impact region; open circles, fits by country on means. Lines span the 5th to the 95th of the 19 gamma quantiles. Grey, the band of the unit class: below 0 for a physical outcome, 0 to 1 for a monetary one, none for physical energy. Diamonds, a gamma fixed by the config. Vermillion and asterisk, more than 3 standard errors outside the band. Gamma does not depend on the constraints, so one value serves both runs, and the fits on every draw take the gamma of the fit on means."
FO.gamma_forest(GAM);
```

## Global damage against warming

```{python}
#| label: fig-global
#| classes: fig-col2
#| fig-cap: "**Global damage by sector against warming, physical layer.** Population-weighted mean over impact regions of each region's damage at its own 2050 SSP2 income, median gamma quantile, by subsector; solid, unconstrained; dashed, constrained; band, the 5th to the 95th of the 19 quantiles for the first subsector of each panel. Each panel in the unit of its sector (mortality per 100,000 people, agriculture as 100 x log change in yield, a population-weighted mean since production weights are not in the files)."
FO.global_curves();
```

```{python}
#| label: fig-valued
#| classes: fig-col1
#| fig-cap: "**Valued damages as a share of GDP.** Population-weighted damage of the valued layer over population-weighted GDP, in percent, at 2050 SSP2 income, median gamma quantile, unconstrained run, for mortality, labor (all workers), energy (total) and crops, and their sum. Positive is a loss. The dollars differ by layer (2019 USD for mortality, 2005 PPP USD for labor, not established for energy and crops), so the sum is indicative."
FO.valued_share();
```

## Constraints

```{python}
#| label: fig-bound-shares
#| classes: fig-col1
#| fig-cap: "Share of units whose beta sits on its bound in the constrained run, by dataset, impact regions (filled) and countries on means (open)."
FO.bound_shares();
```

## Datasets

```{python}
#| label: tbl-datasets
#| tbl-cap: "Every dataset of the release fitted by impact region or by country on means, with its gamma, the band and flag of its class, its units, the share of units on the bound in the constrained run and the R2 of the gamma regression. Each name links to its page."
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
