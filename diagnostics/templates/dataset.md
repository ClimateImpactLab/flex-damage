# @@TITLE@@

Release @@VERSION@@ ([doi:@@DOI@@](https://doi.org/@@DOI@@)), @@LAYER@@ layer. This page shows three fits of the
same outcome: by impact region, by country on the means over the Monte Carlo draws (`_country_means`), and by
country on every draw (`_country_draws`, with gamma fixed at the value of the fit on means). Each fit comes in two
runs, unconstrained and constrained.

```{python}
#| label: setup
#| include: false
import numpy as np
import pandas as pd

import figstyle as fs
import figures_dataset as FD
import interactive as IV
import pagecontext as pc
import sitedata as sd
import tables as TB

fs.use()
SLUG = "@@SLUG@@"
B = pc.bundles(SLUG)
d = B["d"]
```

@@DESCRIPTION@@ Unit class `@@CLASS@@`. The constrained run puts @@BOUND@@. @@SCALE_NOTE@@

**Summary.** @@F_summary@@

## Damage at +2 C

=== "Unconstrained"

    ```{python}
    #| label: fig-lead
    #| classes: fig-col2
    #| fig-cap: "@@F_D0@@ Change of the outcome at a warming of 2 C above 2001 to 2010, by impact region, at each region's own income of 2050 under SSP2 (the mean of the two income models), median gamma quantile, unconstrained run: (alpha 2 + beta 4) times income to the power gamma. Shown in @@DISPLAY@@. Red is the damaging direction of the sector. Equal Earth projection."
    A = B["A_ir"]
    LB = FD.lead_breaks(d, B["K_ir"])
    IV.choropleth(A, FD.damage_values(d, A, "unconstrained"), LB, fs.damage_cmap(d.spec.sector, LB)[0],
                  FD.damage_label(d.spec).replace(fs.DEG_C, "&deg;C"), f"{SLUG}__lead_unconstrained.html",
                  extra={"income 2050 (USD)": A.context.set_index("region").gdppc}, unit=d.spec.display_unit)
    FD.lead_map(d, A, "unconstrained", "own", LB);
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__lead_unconstrained.html`.

=== "Constrained"

    ```{python}
    #| label: fig-lead-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D0c@@ As the unconstrained tab, for the constrained run (@@BOUND@@), same classes."
    C = B["C_ir"]
    LBc = LB if C.real == A.real else FD.lead_breaks(d, C)
    IV.choropleth(C, FD.damage_values(d, C, "constrained"), LBc, fs.damage_cmap(d.spec.sector, LBc)[0],
                  FD.damage_label(d.spec).replace(fs.DEG_C, "&deg;C"), f"{SLUG}__lead_constrained.html",
                  extra={"income 2050 (USD)": C.context.set_index("region").gdppc}, unit=d.spec.display_unit)
    FD.lead_map(d, C, "constrained", "own", LBc);
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__lead_constrained.html`.

??? note "Map at an income of 10,000 USD per person"

    ```{python}
    #| label: fig-lead-ref
    #| classes: fig-col2
    #| fig-cap: "**At one income for all regions, the map shows the climate response alone.** As the lead map, unconstrained run, with every region at 10,000 USD per person instead of its own 2050 income. Same classes as the lead map."
    IV.choropleth(A, FD.damage_values(d, A, "unconstrained", income="ref"), LB, fs.damage_cmap(d.spec.sector, LB)[0],
                  FD.damage_label(d.spec).replace(fs.DEG_C, "&deg;C"), f"{SLUG}__lead_reference.html", unit=d.spec.display_unit)
    FD.lead_map(d, A, "unconstrained", "ref", LB);
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__lead_reference.html`.

## Income elasticity

```{python}
#| label: fig-gamma
#| classes: fig-col1
#| fig-cap: "@@F_D1@@ The normal of gamma and its clustered standard error, by impact region (solid) and by country (dashed), with the 19 quantiles the rows of the files use (ticks), the gamma fitted with the 1986 to 2005 temperature (cross) and, for a fixed gamma, the fitted value beside it (diamond). Grey, the band of the unit class. A flag is written beside the ticks when gamma is more than 3 standard errors outside the band."
FD.gamma_panel(d, {"ir": B["A_ir"], "country": B["A_country"]});
```

```{python}
#| label: tbl-gamma
#| tbl-cap: "Keys of global_results.json, by fit."
#| output: asis
print(TB.t2_gamma({"ir": B["A_ir"], "country": B["A_country"]}, d.spec.fixed is not None))
```

## Alpha and beta

The maps show alpha and beta as the files hold them, at the median gamma quantile, with no income factor. Their
unit is the unit of the outcome per C (per C squared) per (USD per person) to the power gamma. @@SCALE_NOTE@@

### Impact regions

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-ir
    #| classes: fig-col2
    #| fig-cap: "@@F_D2@@ Linear (a) and quadratic (b) coefficient by impact region, median gamma quantile, unconstrained run. Red is the damaging direction of the sector. The classes are shared with the constrained tab."
    for col in ("alpha", "beta"):
        K = B["K_ir"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_ir"], FD.disp(d.spec, B["A_ir"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0], col,
                      f"{SLUG}__{col}_ir_unconstrained.html")
    FD.alpha_beta(d, B["K_ir"], "unconstrained");
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_ir_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_ir_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-ir-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D2c@@ As the unconstrained tab, constrained run (@@BOUND@@). Hatched, regions whose beta sits on the bound, where alpha is refitted without the squared term."
    for col in ("alpha", "beta"):
        C = B["C_ir"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_ir"], FD.disp(d.spec, B["C_ir"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0], col,
                      f"{SLUG}__{col}_ir_constrained.html")
    FD.alpha_beta(d, B["C_ir"], "constrained");
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_ir_constrained.html` (alpha), `interactive/@@SLUG@@__beta_ir_constrained.html` (beta).

### Countries

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-co
    #| classes: fig-col2
    #| fig-cap: "@@F_D3@@ Linear (a) and quadratic (b) coefficient of the country fits, median gamma quantile, unconstrained run. The country fits are datasets of their own, not averages of the regions."
    for col in ("alpha", "beta"):
        K = B["K_country"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_country"], FD.disp(d.spec, B["A_country"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_country_unconstrained.html")
    FD.alpha_beta(d, B["K_country"], "unconstrained");
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_country_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_country_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-co-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D3c@@ As the unconstrained tab, constrained run (@@BOUND@@). Hatched, countries whose beta sits on the bound."
    for col in ("alpha", "beta"):
        C = B["C_country"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_country"], FD.disp(d.spec, B["C_country"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_country_constrained.html")
    FD.alpha_beta(d, B["C_country"], "constrained");
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_country_constrained.html` (alpha), `interactive/@@SLUG@@__beta_country_constrained.html` (beta).

### Countries, every draw

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-dr
    #| classes: fig-col2
    #| fig-cap: "@@F_D3d@@ Linear (a) and quadratic (b) coefficient of the country fits on every draw, median gamma quantile, unconstrained run. The country fits are datasets of their own, not averages of the regions."
    for col in ("alpha", "beta"):
        K = B["K_draws"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_draws"], FD.disp(d.spec, B["A_draws"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_draws_unconstrained.html")
    FD.alpha_beta(d, B["K_draws"], "unconstrained");
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_draws_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_draws_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-dr-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D3dc@@ As the unconstrained tab, constrained run (@@BOUND@@). Hatched, countries whose beta sits on the bound."
    for col in ("alpha", "beta"):
        C = B["C_draws"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_draws"], FD.disp(d.spec, B["C_draws"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_draws_constrained.html")
    FD.alpha_beta(d, B["C_draws"], "constrained");
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_draws_constrained.html` (alpha), `interactive/@@SLUG@@__beta_draws_constrained.html` (beta).

### Distributions

```{python}
#| label: fig-dist
#| classes: fig-col2
#| fig-cap: "@@F_D10@@ Share of units by value of each regional parameter at the median gamma quantile, unconstrained run: impact regions (grey) and countries (blue outline), with their medians. alpha, beta, zeta and eta in @@DISPLAY@@ per their units in the files; values beyond the 1st and 99th percentiles are gathered at the ends."
FD.distributions(d, {"ir": B["A_ir"], "country": B["A_country"]});
```

```{python}
#| label: tbl-summary
#| tbl-cap: "Summary of the regional parameters at the median gamma quantile, unconstrained run, with the modelled variance at +3 C, one minus the sum of eta squared over the sum of the damage squared, both at each unit's 2050 income."
#| output: asis
print(TB.t3(d, pc.avail(B, "A")))
```

## Response to warming

```{python}
#| label: fig-curves
#| classes: fig-col2
#| fig-cap: "@@F_D4@@ Change of the outcome against warming, 0 to 6 C above 2001 to 2010, in six sample impact regions (a to f) and their countries (g to l), each at its own income of 2050 under SSP2, written under its name with its code. Line, the median gamma quantile; band, the 5th to the 95th of the 19 quantiles, each with its own alpha and beta, unconstrained run; dashed, the constrained run. Shown in @@DISPLAY@@. Each panel has its own vertical scale. The regions are found by the coordinates of their city."
IV.curves(d, {"ir": B["K_ir"], "country": B["K_country"]}, f"{SLUG}__curves.html")
FD.curves(d, {"ir": B["K_ir"], "country": B["K_country"]});
```

Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__curves.html`.

??? note "Curves at an income of 10,000 USD per person"

    ```{python}
    #| label: fig-curves-ref
    #| classes: fig-col2
    #| fig-cap: "**At one income, the curves compare the climate response of the regions alone.** As above, with every region and country at 10,000 USD per person. The band widens the further 10,000 USD is from the income the unit was fitted on."
    IV.curves(d, {"ir": B["K_ir"], "country": B["K_country"]}, f"{SLUG}__curves_reference.html", income_mode="ref")
    FD.curves(d, {"ir": B["K_ir"], "country": B["K_country"]}, income_mode="ref");
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__curves_reference.html`.

```{python}
#| label: fig-curve-dist
#| classes: fig-col1
#| fig-cap: "@@F_D4b@@ Distribution of the regional curves across impact regions, weighted by 2050 population, each at its own 2050 SSP2 income, median gamma quantile: median and 50 and 90 percent ranges, unconstrained run; dashed, the median of the constrained run. Shown in @@DISPLAY@@."
FD.curve_distribution(d, B["K_ir"]);
```

```{python}
#| label: fig-shape
#| classes: fig-col2
#| fig-cap: "@@F_D11@@ (a) The turning point of each curve, minus alpha over twice beta, where it falls between 0 and 6 C, as a share of all units: impact regions (grey) and countries (blue outline). (b) The slope of the curve at +2 and +4 C at each region's 2050 income, impact regions, values beyond the 1st and 99th percentiles gathered at the ends. Unconstrained run, median gamma quantile."
FD.shape_fig(d, {"ir": B["A_ir"], "country": B["A_country"]});
```

### Damage at +1, +2 and +3 C

```{python}
#| label: fig-damage
#| classes: fig-col2
#| fig-cap: "@@F_D12@@ Change of the outcome at 1, 2 and 3 C above 2001 to 2010, by impact region, at each region's own 2050 SSP2 income, median gamma quantile, unconstrained run. One set of classes for the three maps. Shown in @@DISPLAY@@."
FD.damage_maps(d, B["A_ir"]);
```

## Error terms

```{python}
#| label: fig-errors
#| classes: fig-col2
#| fig-cap: "@@F_D5@@ (a) zeta, the slope of the size of the residual on temperature, and (b) eta, the spread around it, both as the files hold them (per (USD per person) to the power gamma); (c) rho, the correlation of the region's residual with the global residual, purple and orange so it is not read as a damage; (d) rsqr1, the R2 of the regional fit. Median gamma quantile, unconstrained run."
FD.error_maps(d, B["A_ir"]);
```

```{python}
#| label: fig-global-res
#| classes: fig-col1
#| fig-cap: "@@F_D5g@@ Residual of the quadratic fit of the global population-weighted outcome (divided by mean income to the power gamma) on temperature, by year, one line per scenario (blue, RCP 4.5; vermillion, RCP 8.5), with the mean over scenarios smoothed over 9 years. This is the fit behind rho. Shown in @@DISPLAY@@."
FD.global_residuals(d, B["G_ir"]);
```

## Fit against the projections

The emulator is (alpha T + beta T^2) Y^gamma at the median quantile. It is evaluated on every row of the input and
compared with the projection, the outcome in the input. The headline scenario is RCP 8.5, SSP3, the mean of 2080
to 2099 and of the two income models.@@F_SCNnote@@

```{python}
#| label: fig-fit-stats
#| classes: fig-col2
#| fig-cap: "@@F_D8a@@ (a) Correlation, (b) root mean square error in @@DISPLAY@@ and (c) sign agreement between emulator and projection over regions, means of 2080 to 2099, for every scenario the input holds, impact regions (filled) and countries (open). Grey, the headline scenario."
FD.fit_dots(d, {"ir": B["F_ir"], "country": B["F_country"]});
```

=== "Impact regions"

    ```{python}
    #| label: fig-fit-maps
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_ir@@ (a) Emulator, (b) projection and (c) their difference, by impact region, @@F_SCN_ir@@, mean of 2080 to 2099 and of the two income models. Hatched in (c), regions where the two disagree in sign. Shown in @@DISPLAY@@."
    F_ = B["F_ir"]
    h = FD.headline(F_.fit)
    diff = FD.disp(d.spec, h.emulator - h.projection)
    brd = fs.symmetric_breaks(diff.to_numpy())
    IV.choropleth(F_, diff, brd, fs.classified(brd, fs.PUOR10)[0], "Emulator minus projection",
                  f"{SLUG}__fit_difference.html", extra={"emulator": FD.disp(d.spec, h.emulator),
                                                        "projection": FD.disp(d.spec, h.projection)}, unit=d.spec.display_unit)
    bre = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, h.emulator), FD.disp(d.spec, h.projection)]))
    for name, col in (("emulator", h.emulator), ("projection", h.projection)):
        IV.choropleth(F_, FD.disp(d.spec, col), bre, fs.damage_cmap(d.spec.sector, bre)[0], name.capitalize(),
                      f"{SLUG}__fit_{name}.html", unit=d.spec.display_unit)
    FD.fit_maps(d, F_);
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator.html` (emulator), `interactive/@@SLUG@@__fit_projection.html` (projection), `interactive/@@SLUG@@__fit_difference.html` (difference).

    ```{python}
    #| label: fig-fit-scatter
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_ir@@ (c) Emulator against projection for every region and scenario, by impact region, means of 2080 to 2099, counts on a log scale, with the line of equality. (d) Projection minus emulator over every row of the input, by bin of 0.25 C of warming: median and 50 and 90 percent ranges. Shown in @@DISPLAY@@."
    IV.scatter(d, B["F_ir"], f"{SLUG}__fit_scatter.html")
    FD.fit_scatter_bins(d, B["B_ir"]);
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter.html` ((c), headline scenario, a sample of regions).

    ```{python}
    #| label: tbl-fit-worst
    #| tbl-cap: "Five best and five worst predicted regions, headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_ir"], B["F_ir"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_ir@@ Emulator minus projection by impact region, mean of 2080 to 2099, for each scenario other than the headline one, by RCP, SSP and income model. One set of classes for all maps. Shown in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_ir"]);
        ```

=== "Countries"

    ```{python}
    #| label: fig-fit-maps-country
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_country@@ (a) Emulator, (b) projection and (c) their difference, by country, @@F_SCN_country@@, mean of 2080 to 2099 and of the two income models. Hatched in (c), countries where the two disagree in sign. Shown in @@DISPLAY@@."
    F_ = B["F_country"]
    h = FD.headline(F_.fit)
    diff = FD.disp(d.spec, h.emulator - h.projection)
    brd = fs.symmetric_breaks(diff.to_numpy())
    IV.choropleth(F_, diff, brd, fs.classified(brd, fs.PUOR10)[0], "Emulator minus projection",
                  f"{SLUG}__fit_difference_country.html", extra={"emulator": FD.disp(d.spec, h.emulator),
                                                        "projection": FD.disp(d.spec, h.projection)}, unit=d.spec.display_unit)
    bre = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, h.emulator), FD.disp(d.spec, h.projection)]))
    for name, col in (("emulator", h.emulator), ("projection", h.projection)):
        IV.choropleth(F_, FD.disp(d.spec, col), bre, fs.damage_cmap(d.spec.sector, bre)[0], name.capitalize(),
                      f"{SLUG}__fit_{name}_country.html", unit=d.spec.display_unit)
    FD.fit_maps(d, F_);
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator_country.html` (emulator), `interactive/@@SLUG@@__fit_projection_country.html` (projection), `interactive/@@SLUG@@__fit_difference_country.html` (difference).

    ```{python}
    #| label: fig-fit-scatter-country
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_country@@ (c) Emulator against projection for every country and scenario, by country, means of 2080 to 2099, counts on a log scale, with the line of equality. (d) Projection minus emulator over every row of the input, by bin of 0.25 C of warming: median and 50 and 90 percent ranges. Shown in @@DISPLAY@@."
    IV.scatter(d, B["F_country"], f"{SLUG}__fit_scatter_country.html")
    FD.fit_scatter_bins(d, B["B_country"]);
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter_country.html` ((c), headline scenario).

    ```{python}
    #| label: tbl-fit-worst-country
    #| tbl-cap: "Five best and five worst predicted countries, headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_country"], B["F_country"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small-country
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_country@@ Emulator minus projection by country, mean of 2080 to 2099, for each scenario other than the headline one, by RCP, SSP and income model. One set of classes for all maps. Shown in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_country"]);
        ```

=== "Countries, every draw"

    The release does not keep the input tables of every draw. This tab checks the fits on every draw against the
    projection averaged over the draws, which is the input of the fit by country on means.

    ```{python}
    #| label: fig-fit-maps-draws
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_draws@@ (a) Emulator, (b) projection and (c) their difference, by country, fitted on every draw, @@F_SCN_draws@@, mean of 2080 to 2099 and of the two income models. Hatched in (c), countries where the two disagree in sign. Shown in @@DISPLAY@@."
    F_ = B["F_draws"]
    h = FD.headline(F_.fit)
    diff = FD.disp(d.spec, h.emulator - h.projection)
    brd = fs.symmetric_breaks(diff.to_numpy())
    IV.choropleth(F_, diff, brd, fs.classified(brd, fs.PUOR10)[0], "Emulator minus projection",
                  f"{SLUG}__fit_difference_draws.html", extra={"emulator": FD.disp(d.spec, h.emulator),
                                                        "projection": FD.disp(d.spec, h.projection)}, unit=d.spec.display_unit)
    bre = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, h.emulator), FD.disp(d.spec, h.projection)]))
    for name, col in (("emulator", h.emulator), ("projection", h.projection)):
        IV.choropleth(F_, FD.disp(d.spec, col), bre, fs.damage_cmap(d.spec.sector, bre)[0], name.capitalize(),
                      f"{SLUG}__fit_{name}_draws.html", unit=d.spec.display_unit)
    FD.fit_maps(d, F_);
    ```

    Interactive versions in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator_draws.html` (emulator), `interactive/@@SLUG@@__fit_projection_draws.html` (projection), `interactive/@@SLUG@@__fit_difference_draws.html` (difference).

    ```{python}
    #| label: fig-fit-scatter-draws
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_draws@@ (c) Emulator against projection for every country and scenario, by country, fitted on every draw, means of 2080 to 2099, counts on a log scale, with the line of equality. (d) Projection minus emulator over every row of the input, by bin of 0.25 C of warming: median and 50 and 90 percent ranges. Shown in @@DISPLAY@@."
    IV.scatter(d, B["F_draws"], f"{SLUG}__fit_scatter_draws.html")
    FD.fit_scatter_bins(d, B["B_draws"]);
    ```

    Interactive version in the [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter_draws.html` ((c), headline scenario).

    ```{python}
    #| label: tbl-fit-worst-draws
    #| tbl-cap: "Five best and five worst predicted countries, headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_draws"], B["F_draws"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small-draws
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_draws@@ Emulator minus projection by country, fitted on every draw, mean of 2080 to 2099, for each scenario other than the headline one, by RCP, SSP and income model. One set of classes for all maps. Shown in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_draws"]);
        ```

??? note "Fit statistics by scenario"

    ```{python}
    #| label: tbl-fit-stats
    #| tbl-cap: "Correlation, RMSE and sign agreement of every scenario, the three fits, the numbers behind the dot plot."
    #| output: asis
    print(TB.t6(d, pc.avail(B, "F")))
    ```

## Best and worst fits

=== "Impact regions"

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_ir@@ The three best (a to c) and three worst (d to f) impact regions by rsqr1: every row of the input against warming (blue, RCP 4.5; vermillion, RCP 8.5), the emulator at the mean income of the rows (line), and below each, the residual. Shown in @@DISPLAY@@."
        FD.worst_fig(d, B["R_ir"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta
        #| classes: fig-col2
        #| fig-cap: "**Three impact regions with the largest eta at their 2050 income.** As the first tab."
        FD.worst_fig(d, B["R_ir"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err
        #| classes: fig-col2
        #| fig-cap: "**Three impact regions with the largest error in the headline scenario.** As the first tab."
        FD.worst_fig(d, B["R_ir"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst
    #| tbl-cap: "Best and worst impact regions by rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_ir"], B["F_ir"])[0])
    ```

=== "Countries"

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2-country
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_country@@ The three best (a to c) and three worst (d to f) countries by rsqr1: every row of the input against warming (blue, RCP 4.5; vermillion, RCP 8.5), the emulator at the mean income of the rows (line), and below each, the residual. Shown in @@DISPLAY@@."
        FD.worst_fig(d, B["R_country"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta-country
        #| classes: fig-col2
        #| fig-cap: "**Three countries with the largest eta at their 2050 income.** As the first tab."
        FD.worst_fig(d, B["R_country"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err-country
        #| classes: fig-col2
        #| fig-cap: "**Three countries with the largest error in the headline scenario.** As the first tab."
        FD.worst_fig(d, B["R_country"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst-country
    #| tbl-cap: "Best and worst countries by rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_country"], B["F_country"])[0])
    ```

=== "Countries, every draw"

    As in the fit check, the points are the projection averaged over the draws.

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2-draws
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_draws@@ The three best (a to c) and three worst (d to f) countries by rsqr1: every row of the input on means against warming (blue, RCP 4.5; vermillion, RCP 8.5), the emulator at the mean income of the rows (line), and below each, the residual. Shown in @@DISPLAY@@."
        FD.worst_fig(d, B["R_draws"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta-draws
        #| classes: fig-col2
        #| fig-cap: "**Three countries with the largest eta at their 2050 income.** As the first tab."
        FD.worst_fig(d, B["R_draws"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err-draws
        #| classes: fig-col2
        #| fig-cap: "**Three countries with the largest error in the headline scenario.** As the first tab."
        FD.worst_fig(d, B["R_draws"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst-draws
    #| tbl-cap: "Best and worst countries by rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_draws"], B["F_draws"])[0])
    ```

## Effect of the constraint

```{python}
#| label: fig-constraint
#| classes: fig-col2
#| fig-cap: "@@F_D6@@ (a) Impact regions whose beta sits on the bound in the constrained run (@@BOUND@@). (b) Change of the outcome at +2 C at the 2050 income, constrained minus unconstrained, in @@DISPLAY@@. (c) alpha of the two runs, counts on a log scale. (d) Share of regions by sign of beta in the unconstrained run; orange, the sign the constraint removes."
FD.constraint_fig(d, B["C_ir"]);
```

```{python}
#| label: tbl-bound
#| tbl-cap: "Countries with the largest share of their impact regions on the bound, constrained run, countries with at least 5 regions."
#| output: asis
print(TB.t4(B["C_ir"]))
```

## Files and conventions

```{python}
#| label: tbl-files
#| tbl-cap: "Conventions recorded in metadata.json and the files of the dataset, with their size and checksum. The names are those of the release archive."
#| output: asis
print(TB.t2_files(d, pc.avail(B, "A")))
```

```{python}
#| label: txt-footer
#| output: asis
m = B["A_ir"].metadata
print(f"\n*Release @@VERSION@@ diagnostics, flexdamage {m.get('flexdamage_version')}, run "
      f"`{m.get('run', {}).get('name')}`, generated {m.get('generated_at', '')[:10]}.*")
```
