# @@TITLE@@

Release @@VERSION@@ ([doi:@@DOI@@](https://doi.org/@@DOI@@)), @@LAYER@@ layer. @@FITS_TEXT@@ Each fit was run
twice, once unconstrained and once constrained.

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

@@DESCRIPTION@@ Its unit class is `@@CLASS@@`. Constrained run puts @@BOUND@@. @@SCALE_NOTE@@

**Summary.** @@F_summary@@

## Damage at +2 C

=== "Unconstrained"

    ```{python}
    #| label: fig-lead
    #| classes: fig-col2
    #| fig-cap: "@@F_D0@@ Map shows change of outcome in each impact region at 2 C of warming above 2001 to 2010. Each region is at its own 2050 income under SSP2, the mean of both income models. Change is (alpha 2 + beta 4) times income to the power gamma, at median gamma quantile, in unconstrained run. Values are in @@DISPLAY@@, and red is the direction that is a damage for the sector. Equal Earth projection."
    A = B["A_ir"]
    LB = FD.lead_breaks(d, B["K_ir"])
    IV.choropleth(A, FD.damage_values(d, A, "unconstrained"), LB, fs.damage_cmap(d.spec.sector, LB)[0],
                  FD.damage_label(d.spec).replace(fs.DEG_C, "&deg;C"), f"{SLUG}__lead_unconstrained.html",
                  extra={"income 2050 (USD)": A.context.set_index("region").gdppc}, unit=d.spec.display_unit)
    FD.lead_map(d, A, "unconstrained", "own", LB);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__lead_unconstrained.html`.

=== "Constrained"

    ```{python}
    #| label: fig-lead-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D0c@@ Same map for constrained run (@@BOUND@@), with same classes as unconstrained tab."
    C = B["C_ir"]
    LBc = LB if C.real == A.real else FD.lead_breaks(d, C)
    IV.choropleth(C, FD.damage_values(d, C, "constrained"), LBc, fs.damage_cmap(d.spec.sector, LBc)[0],
                  FD.damage_label(d.spec).replace(fs.DEG_C, "&deg;C"), f"{SLUG}__lead_constrained.html",
                  extra={"income 2050 (USD)": C.context.set_index("region").gdppc}, unit=d.spec.display_unit)
    FD.lead_map(d, C, "constrained", "own", LBc);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__lead_constrained.html`.

??? note "Map at an income of 10,000 USD per person"

    ```{python}
    #| label: fig-lead-ref
    #| classes: fig-col2
    #| fig-cap: "**With one income for all regions, the map shows the climate response alone.** This is the lead map of unconstrained run, but every region is at 10,000 USD per person instead of its own 2050 income. Classes are those of the lead map."
    IV.choropleth(A, FD.damage_values(d, A, "unconstrained", income="ref"), LB, fs.damage_cmap(d.spec.sector, LB)[0],
                  FD.damage_label(d.spec).replace(fs.DEG_C, "&deg;C"), f"{SLUG}__lead_reference.html", unit=d.spec.display_unit)
    FD.lead_map(d, A, "unconstrained", "ref", LB);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__lead_reference.html`.

## Income elasticity

```{python}
#| label: fig-gamma
#| classes: fig-col1
#| fig-cap: "@@F_D1@@ Each curve is the normal distribution given by gamma and its clustered standard error: solid for fit by impact region, dashed for fit by country. Ticks mark the 19 quantiles used by the rows of the files. Where the config fixes gamma, a diamond marks the value the fit estimated beside it. Grey band is the range expected for the unit class. A flag is written beside the ticks when gamma is more than 3 standard errors outside its band."
FD.gamma_panel(d, {"ir": B["A_ir"], "country": B["A_country"]});
```

```{python}
#| label: tbl-gamma
#| tbl-cap: "Values saved in global_results.json, for each fit."
#| output: asis
print(TB.t2_gamma(pc.avail(B, "A"), d.spec.fixed is not None))
```

## Alpha and beta

Maps show alpha and beta as release files hold them, at median gamma quantile and without income factor.
Alpha is in the unit of the outcome per C, and beta per C squared, both per (USD per person) to the power gamma.
@@SCALE_NOTE@@

### Impact regions

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-ir
    #| classes: fig-col2
    #| fig-cap: "@@F_D2@@ Linear coefficient alpha (a) and quadratic coefficient beta (b) of each impact region, at median gamma quantile, in unconstrained run. Red is the direction that is a damage for the sector. Constrained tab uses the same classes, so both can be compared."
    for col in ("alpha", "beta"):
        K = B["K_ir"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_ir"], FD.disp(d.spec, B["A_ir"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0], col,
                      f"{SLUG}__{col}_ir_unconstrained.html")
    FD.alpha_beta(d, B["K_ir"], "unconstrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_ir_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_ir_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-ir-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D2c@@ Same maps for constrained run (@@BOUND@@). Hatched regions have beta on its bound. In those regions alpha is fitted again without the squared term."
    for col in ("alpha", "beta"):
        C = B["C_ir"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_ir"], FD.disp(d.spec, B["C_ir"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0], col,
                      f"{SLUG}__{col}_ir_constrained.html")
    FD.alpha_beta(d, B["C_ir"], "constrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_ir_constrained.html` (alpha), `interactive/@@SLUG@@__beta_ir_constrained.html` (beta).

<!-- fit ir_draws -->
### Impact regions, every draw

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-ird
    #| classes: fig-col2
    #| fig-cap: "@@F_D3i@@ Linear coefficient alpha (a) and quadratic coefficient beta (b) of each impact region fitted on every draw, at median gamma quantile, in unconstrained run. Red is the direction that is a damage for the sector. Constrained tab uses the same classes, so both can be compared."
    for col in ("alpha", "beta"):
        K = B["K_ir_draws"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_ir_draws"], FD.disp(d.spec, B["A_ir_draws"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0], col,
                      f"{SLUG}__{col}_ird_unconstrained.html")
    FD.alpha_beta(d, B["K_ir_draws"], "unconstrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_ird_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_ird_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-ird-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D3ic@@ Same maps for constrained run (@@BOUND@@). Hatched regions have beta on its bound. In those regions alpha is fitted again without the squared term."
    for col in ("alpha", "beta"):
        C = B["C_ir_draws"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_ir_draws"], FD.disp(d.spec, B["C_ir_draws"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0], col,
                      f"{SLUG}__{col}_ird_constrained.html")
    FD.alpha_beta(d, B["C_ir_draws"], "constrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_ird_constrained.html` (alpha), `interactive/@@SLUG@@__beta_ird_constrained.html` (beta).

<!-- end ir_draws -->

### Countries

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-co
    #| classes: fig-col2
    #| fig-cap: "@@F_D3@@ Linear coefficient alpha (a) and quadratic coefficient beta (b) of each country, at median gamma quantile, in unconstrained run. Country fits are datasets of their own, so their values are not averages of regions."
    for col in ("alpha", "beta"):
        K = B["K_country"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_country"], FD.disp(d.spec, B["A_country"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_country_unconstrained.html")
    FD.alpha_beta(d, B["K_country"], "unconstrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_country_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_country_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-co-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D3c@@ Same maps for constrained run (@@BOUND@@). Hatched countries have beta on its bound."
    for col in ("alpha", "beta"):
        C = B["C_country"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_country"], FD.disp(d.spec, B["C_country"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_country_constrained.html")
    FD.alpha_beta(d, B["C_country"], "constrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_country_constrained.html` (alpha), `interactive/@@SLUG@@__beta_country_constrained.html` (beta).

<!-- fit draws -->
### Countries, every draw

=== "Unconstrained"

    ```{python}
    #| label: fig-ab-dr
    #| classes: fig-col2
    #| fig-cap: "@@F_D3d@@ Linear coefficient alpha (a) and quadratic coefficient beta (b) of each country fitted on every draw, at median gamma quantile, in unconstrained run. Country fits are datasets of their own, so their values are not averages of regions."
    for col in ("alpha", "beta"):
        K = B["K_draws"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, m[col]).to_numpy()
                                                 for m in [K.med] + ([K.med_c] if hasattr(K, "med_c") else [])]))
        IV.choropleth(B["A_draws"], FD.disp(d.spec, B["A_draws"].med[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_draws_unconstrained.html")
    FD.alpha_beta(d, B["K_draws"], "unconstrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_draws_unconstrained.html` (alpha), `interactive/@@SLUG@@__beta_draws_unconstrained.html` (beta).

=== "Constrained"

    ```{python}
    #| label: fig-ab-dr-c
    #| classes: fig-col2
    #| fig-cap: "@@F_D3dc@@ Same maps for constrained run (@@BOUND@@). Hatched countries have beta on its bound."
    for col in ("alpha", "beta"):
        C = B["C_draws"]
        br = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, C.med[col]).to_numpy(), FD.disp(d.spec, C.med_c[col]).to_numpy()]))
        IV.choropleth(B["C_draws"], FD.disp(d.spec, B["C_draws"].med_c[col]), br, fs.damage_cmap(d.spec.sector, br)[0],
                      col, f"{SLUG}__{col}_draws_constrained.html")
    FD.alpha_beta(d, B["C_draws"], "constrained");
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__alpha_draws_constrained.html` (alpha), `interactive/@@SLUG@@__beta_draws_constrained.html` (beta).

<!-- end draws -->

### Distributions

```{python}
#| label: fig-dist
#| classes: fig-col2
#| fig-cap: "@@F_D10@@ Spread of each regional parameter across units, at median gamma quantile, in unconstrained run. Grey bars are impact regions and blue outlines are countries, each with its median. alpha, beta, zeta and eta are in @@DISPLAY@@ per their units in release files. Values beyond the 1st and 99th percentiles are gathered at the ends."
FD.distributions(d, {"ir": B["A_ir"], "country": B["A_country"]});
```

```{python}
#| label: tbl-summary
#| tbl-cap: "Summary of regional parameters at median gamma quantile, in unconstrained run. It also gives modelled variance at +3 C, which is one minus the sum of eta squared over the sum of damage squared, both at each unit's 2050 income."
#| output: asis
print(TB.t3(d, pc.avail(B, "A")))
```

## Response to warming

```{python}
#| label: fig-curves
#| classes: fig-col2
#| fig-cap: "@@F_D4@@ Change of outcome as warming goes from 0 to 6 C above 2001 to 2010, in six sample impact regions (a to f) and their countries (g to l). Each unit is at its own 2050 income under SSP2, written under its name and code. Solid line is the median gamma quantile in unconstrained run. Band spans the 5th to the 95th of the 19 quantiles, each with its own alpha and beta. Dashed line is constrained run. Values are in @@DISPLAY@@, and each panel has its own vertical scale. Each sample region is the one that holds a chosen city."
IV.curves(d, {"ir": B["K_ir"], "country": B["K_country"]}, f"{SLUG}__curves.html")
FD.curves(d, {"ir": B["K_ir"], "country": B["K_country"]});
```

An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__curves.html`.

??? note "Curves at an income of 10,000 USD per person"

    ```{python}
    #| label: fig-curves-ref
    #| classes: fig-col2
    #| fig-cap: "**With one income for all, curves compare the climate response of regions alone.** These are the curves above, with every region and country at 10,000 USD per person. Band is wider the further 10,000 USD is from the income the unit was fitted on."
    IV.curves(d, {"ir": B["K_ir"], "country": B["K_country"]}, f"{SLUG}__curves_reference.html", income_mode="ref")
    FD.curves(d, {"ir": B["K_ir"], "country": B["K_country"]}, income_mode="ref");
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__curves_reference.html`.

```{python}
#| label: fig-curve-dist
#| classes: fig-col1
#| fig-cap: "@@F_D4b@@ Spread of regional curves across impact regions, weighted by 2050 population. Each region is at its own 2050 SSP2 income and at median gamma quantile. Solid line is the median and bands are the 50 and 90 percent ranges of unconstrained run. Dashed line is the median of constrained run. Values are in @@DISPLAY@@."
FD.curve_distribution(d, B["K_ir"]);
```

```{python}
#| label: fig-shape
#| classes: fig-col2
#| fig-cap: "@@F_D11@@ (a) Turning point of each curve, which is minus alpha over twice beta, for units where it falls between 0 and 6 C. Bars are shares of all units: grey for impact regions, blue outline for countries. (b) Slope of the curve of each impact region at +2 and +4 C, at its 2050 income. Values beyond the 1st and 99th percentiles are gathered at the ends. Both panels use unconstrained run and median gamma quantile."
FD.shape_fig(d, {"ir": B["A_ir"], "country": B["A_country"]});
```

### Damage at +1, +2 and +3 C

```{python}
#| label: fig-damage
#| classes: fig-col2
#| fig-cap: "@@F_D12@@ Change of outcome in each impact region at 1, 2 and 3 C above 2001 to 2010. Each region is at its own 2050 SSP2 income, at median gamma quantile, in unconstrained run. All three maps share one set of classes, so they can be compared. Values are in @@DISPLAY@@."
FD.damage_maps(d, B["A_ir"]);
```

## Error terms

```{python}
#| label: fig-errors
#| classes: fig-col2
#| fig-cap: "@@F_D5@@ (a) zeta, slope of residual size on temperature. (b) eta, spread around that slope. Both are as release files hold them, per (USD per person) to the power gamma. (c) rho, correlation of the regional residual with the global residual. It is drawn in purple and orange so it is not read as a damage. (d) rsqr1, R2 of the regional fit. All four use median gamma quantile and unconstrained run."
FD.error_maps(d, B["A_ir"]);
```

```{python}
#| label: fig-global-res
#| classes: fig-col1
#| fig-cap: "@@F_D5g@@ Global outcome, weighted by population and divided by mean income to the power gamma, is fitted with a quadratic in temperature. Figure shows the residual of that fit by year, with one line per scenario: blue for RCP 4.5 and vermillion for RCP 8.5. Another line shows the mean over scenarios, smoothed over 9 years. This global fit is the one behind rho. Values are in @@DISPLAY@@."
FD.global_residuals(d, B["G_ir"]);
```

<!-- fit ir_draws -->
```{python}
#| label: fig-errors-draws
#| classes: fig-col2
#| fig-cap: "@@F_D5d@@ zeta (a) and eta (b) of each impact region fitted on every draw, against the same term fitted on means. Both use median gamma quantile and unconstrained run, on log axes. Grey shade counts regions in each cell, and dashed line marks equal values. Both fits share gamma, so both terms are in the same unit. Regions where either value is 0 are left out."
FD.errors_draws(d, sd.error_pairs(SLUG));
```

<!-- end ir_draws -->
## Fit against projections

Emulator is (alpha T + beta T^2) Y^gamma at median quantile. It is evaluated on every input row and compared
with the projection, which is the outcome in the input. Headline scenario is RCP 8.5 with SSP3, averaged over 2080
to 2099 and over both income models.@@F_SCNnote@@

```{python}
#| label: fig-fit-stats
#| classes: fig-col2
#| fig-cap: "@@F_D8a@@ Agreement of emulator and projection across regions, for every scenario in the input, using means of 2080 to 2099. Panel (a) gives the correlation, (b) the root mean square error in @@DISPLAY@@ and (c) the share of regions where both agree in sign. Filled markers are impact regions and open markers are countries. Headline scenario is in grey."
FD.fit_dots(d, {"ir": B["F_ir"], "country": B["F_country"]});
```

=== "Impact regions"

    ```{python}
    #| label: fig-fit-maps
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_ir@@ (a) Emulator, (b) projection and (c) their difference, by impact region, in @@F_SCN_ir@@. Each is the mean of 2080 to 2099 and of both income models. In (c), hatched regions are where both disagree in sign. Values are in @@DISPLAY@@."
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

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator.html` (emulator), `interactive/@@SLUG@@__fit_projection.html` (projection), `interactive/@@SLUG@@__fit_difference.html` (difference).

    ```{python}
    #| label: fig-fit-scatter
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_ir@@ (c) Emulator against projection for every region and scenario, by impact region, using means of 2080 to 2099. Counts are on a log scale, and the line marks equal values. (d) Projection minus emulator over every input row, in bins of 0.25 C of warming, with median and 50 and 90 percent ranges. Values are in @@DISPLAY@@."
    IV.scatter(d, B["F_ir"], f"{SLUG}__fit_scatter.html")
    FD.fit_scatter_bins(d, B["B_ir"]);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter.html` (panel c, headline scenario, a sample of regions).

    ```{python}
    #| label: tbl-fit-worst
    #| tbl-cap: "Five regions the emulator predicts best and five it predicts worst, in headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_ir"], B["F_ir"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_ir@@ Emulator minus projection by impact region, as the mean of 2080 to 2099. There is one map for each scenario other than the headline one, that is, for each other combination of RCP, SSP and income model. All maps share one set of classes. Values are in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_ir"]);
        ```

<!-- fit ir_draws -->
=== "Impact regions, every draw"

    Release does not keep the rows of every draw. So this tab compares the fit on every draw with the projection
    averaged over draws, which is the input of the fit by impact region on means.

    ```{python}
    #| label: fig-fit-maps-ird
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_ir_draws@@ (a) Emulator, (b) projection and (c) their difference, by impact region, fitted on every draw, in @@F_SCN_ir_draws@@. Each is the mean of 2080 to 2099 and of both income models. In (c), hatched regions are where both disagree in sign. Values are in @@DISPLAY@@."
    F_ = B["F_ir_draws"]
    h = FD.headline(F_.fit)
    diff = FD.disp(d.spec, h.emulator - h.projection)
    brd = fs.symmetric_breaks(diff.to_numpy())
    IV.choropleth(F_, diff, brd, fs.classified(brd, fs.PUOR10)[0], "Emulator minus projection",
                  f"{SLUG}__fit_difference_ird.html", extra={"emulator": FD.disp(d.spec, h.emulator),
                                                        "projection": FD.disp(d.spec, h.projection)}, unit=d.spec.display_unit)
    bre = fs.symmetric_breaks(np.concatenate([FD.disp(d.spec, h.emulator), FD.disp(d.spec, h.projection)]))
    for name, col in (("emulator", h.emulator), ("projection", h.projection)):
        IV.choropleth(F_, FD.disp(d.spec, col), bre, fs.damage_cmap(d.spec.sector, bre)[0], name.capitalize(),
                      f"{SLUG}__fit_{name}_ird.html", unit=d.spec.display_unit)
    FD.fit_maps(d, F_);
    ```

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator_ird.html` (emulator), `interactive/@@SLUG@@__fit_projection_ird.html` (projection), `interactive/@@SLUG@@__fit_difference_ird.html` (difference).

    ```{python}
    #| label: fig-fit-scatter-ird
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_ir_draws@@ (c) Emulator against projection for every region and scenario, by impact region, fitted on every draw, using means of 2080 to 2099. Counts are on a log scale, and the line marks equal values. (d) Projection minus emulator over every input row, in bins of 0.25 C of warming, with median and 50 and 90 percent ranges. Values are in @@DISPLAY@@."
    IV.scatter(d, B["F_ir_draws"], f"{SLUG}__fit_scatter_ird.html")
    FD.fit_scatter_bins(d, B["B_ir_draws"]);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter_ird.html` (panel c, headline scenario, a sample of regions).

    ```{python}
    #| label: tbl-fit-worst-ird
    #| tbl-cap: "Five regions the emulator predicts best and five it predicts worst, in headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_ir_draws"], B["F_ir_draws"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small-ird
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_ir_draws@@ Emulator minus projection by impact region, fitted on every draw, as the mean of 2080 to 2099. There is one map for each scenario other than the headline one, that is, for each other combination of RCP, SSP and income model. All maps share one set of classes. Values are in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_ir_draws"]);
        ```

<!-- end ir_draws -->

=== "Countries"

    ```{python}
    #| label: fig-fit-maps-country
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_country@@ (a) Emulator, (b) projection and (c) their difference, by country, in @@F_SCN_country@@. Each is the mean of 2080 to 2099 and of both income models. In (c), hatched countries are where both disagree in sign. Values are in @@DISPLAY@@."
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

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator_country.html` (emulator), `interactive/@@SLUG@@__fit_projection_country.html` (projection), `interactive/@@SLUG@@__fit_difference_country.html` (difference).

    ```{python}
    #| label: fig-fit-scatter-country
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_country@@ (c) Emulator against projection for every country and scenario, by country, using means of 2080 to 2099. Counts are on a log scale, and the line marks equal values. (d) Projection minus emulator over every input row, in bins of 0.25 C of warming, with median and 50 and 90 percent ranges. Values are in @@DISPLAY@@."
    IV.scatter(d, B["F_country"], f"{SLUG}__fit_scatter_country.html")
    FD.fit_scatter_bins(d, B["B_country"]);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter_country.html` (panel c, headline scenario).

    ```{python}
    #| label: tbl-fit-worst-country
    #| tbl-cap: "Five countries the emulator predicts best and five it predicts worst, in headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_country"], B["F_country"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small-country
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_country@@ Emulator minus projection by country, as the mean of 2080 to 2099. There is one map for each scenario other than the headline one, that is, for each other combination of RCP, SSP and income model. All maps share one set of classes. Values are in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_country"]);
        ```

<!-- fit draws -->
=== "Countries, every draw"

    Release does not keep the input tables of every draw. So this tab compares the fit on every draw with the
    projection averaged over draws, which is the input of the fit by country on means.

    ```{python}
    #| label: fig-fit-maps-draws
    #| classes: fig-col2
    #| fig-cap: "@@F_D8b_draws@@ (a) Emulator, (b) projection and (c) their difference, by country, fitted on every draw, in @@F_SCN_draws@@. Each is the mean of 2080 to 2099 and of both income models. In (c), hatched countries are where both disagree in sign. Values are in @@DISPLAY@@."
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

    Interactive versions are in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_emulator_draws.html` (emulator), `interactive/@@SLUG@@__fit_projection_draws.html` (projection), `interactive/@@SLUG@@__fit_difference_draws.html` (difference).

    ```{python}
    #| label: fig-fit-scatter-draws
    #| classes: fig-col2
    #| fig-cap: "@@F_D8cd_draws@@ (c) Emulator against projection for every country and scenario, by country, fitted on every draw, using means of 2080 to 2099. Counts are on a log scale, and the line marks equal values. (d) Projection minus emulator over every input row, in bins of 0.25 C of warming, with median and 50 and 90 percent ranges. Values are in @@DISPLAY@@."
    IV.scatter(d, B["F_draws"], f"{SLUG}__fit_scatter_draws.html")
    FD.fit_scatter_bins(d, B["B_draws"]);
    ```

    An interactive version is in [data archive](@@DATA_ZIP@@): `interactive/@@SLUG@@__fit_scatter_draws.html` (panel c, headline scenario).

    ```{python}
    #| label: tbl-fit-worst-draws
    #| tbl-cap: "Five countries the emulator predicts best and five it predicts worst, in headline scenario."
    #| output: asis
    print(TB.t5(d, B["R_draws"], B["F_draws"])[1])
    ```

    ??? note "Other scenarios"

        ```{python}
        #| label: fig-fit-small-draws
        #| classes: fig-col2
        #| fig-cap: "@@F_D8e_draws@@ Emulator minus projection by country, fitted on every draw, as the mean of 2080 to 2099. There is one map for each scenario other than the headline one, that is, for each other combination of RCP, SSP and income model. All maps share one set of classes. Values are in @@DISPLAY@@."
        FD.fit_small_maps(d, B["F_draws"]);
        ```

<!-- end draws -->

??? note "Fit statistics by scenario"

    ```{python}
    #| label: tbl-fit-stats
    #| tbl-cap: "Correlation, RMSE and sign agreement for every scenario and every fit: numbers behind the dot plot."
    #| output: asis
    print(TB.t6(d, pc.avail(B, "F")))
    ```

## Best and worst fits

=== "Impact regions"

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_ir@@ Three impact regions with best rsqr1 (a to c) and three with worst (d to f). Points are every input row against warming, blue for RCP 4.5 and vermillion for RCP 8.5. Line is the emulator at mean income of the rows, and the residual is shown below each panel. Values are in @@DISPLAY@@."
        FD.worst_fig(d, B["R_ir"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta
        #| classes: fig-col2
        #| fig-cap: "**Three impact regions with largest eta at their 2050 income.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_ir"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err
        #| classes: fig-col2
        #| fig-cap: "**Three impact regions with largest error in headline scenario.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_ir"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst
    #| tbl-cap: "Impact regions with best and worst rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_ir"], B["F_ir"])[0])
    ```

<!-- fit ir_draws -->
=== "Impact regions, every draw"

    As in the fit check above, points are the projection averaged over draws, because the release does not keep
    the rows of every draw.

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2-ird
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_ir_draws@@ Three impact regions with best rsqr1 (a to c) and three with worst (d to f). Points are every input row on means against warming, blue for RCP 4.5 and vermillion for RCP 8.5. Line is the emulator at mean income of the rows, and the residual is shown below each panel. Values are in @@DISPLAY@@."
        FD.worst_fig(d, B["R_ir_draws"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta-ird
        #| classes: fig-col2
        #| fig-cap: "**Three impact regions with largest eta at their 2050 income.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_ir_draws"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err-ird
        #| classes: fig-col2
        #| fig-cap: "**Three impact regions with largest error in headline scenario.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_ir_draws"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst-ird
    #| tbl-cap: "Impact regions with best and worst rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_ir_draws"], B["F_ir_draws"])[0])
    ```

<!-- end ir_draws -->

=== "Countries"

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2-country
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_country@@ Three countries with best rsqr1 (a to c) and three with worst (d to f). Points are every input row against warming, blue for RCP 4.5 and vermillion for RCP 8.5. Line is the emulator at mean income of the rows, and the residual is shown below each panel. Values are in @@DISPLAY@@."
        FD.worst_fig(d, B["R_country"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta-country
        #| classes: fig-col2
        #| fig-cap: "**Three countries with largest eta at their 2050 income.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_country"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err-country
        #| classes: fig-col2
        #| fig-cap: "**Three countries with largest error in headline scenario.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_country"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst-country
    #| tbl-cap: "Countries with best and worst rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_country"], B["F_country"])[0])
    ```

<!-- fit draws -->
=== "Countries, every draw"

    As in the fit check above, points are the projection averaged over draws, because the release does not keep
    the rows of every draw.

    === "rsqr1"

        ```{python}
        #| label: fig-worst-r2-draws
        #| classes: fig-col2
        #| fig-cap: "@@F_D9_draws@@ Three countries with best rsqr1 (a to c) and three with worst (d to f). Points are every input row on means against warming, blue for RCP 4.5 and vermillion for RCP 8.5. Line is the emulator at mean income of the rows, and the residual is shown below each panel. Values are in @@DISPLAY@@."
        FD.worst_fig(d, B["R_draws"], "rsqr1");
        ```

    === "eta"

        ```{python}
        #| label: fig-worst-eta-draws
        #| classes: fig-col2
        #| fig-cap: "**Three countries with largest eta at their 2050 income.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_draws"], "eta");
        ```

    === "Error"

        ```{python}
        #| label: fig-worst-err-draws
        #| classes: fig-col2
        #| fig-cap: "**Three countries with largest error in headline scenario.** Drawn as in the first tab."
        FD.worst_fig(d, B["R_draws"], "error");
        ```

    ```{python}
    #| label: tbl-best-worst-draws
    #| tbl-cap: "Countries with best and worst rsqr1."
    #| output: asis
    print(TB.t5(d, B["R_draws"], B["F_draws"])[0])
    ```

<!-- end draws -->

## Effect of constraint

```{python}
#| label: fig-constraint
#| classes: fig-col2
#| fig-cap: "@@F_D6@@ (a) Impact regions whose beta sits on its bound in constrained run (@@BOUND@@). (b) Change of outcome at +2 C at 2050 income, constrained run minus unconstrained run, in @@DISPLAY@@. (c) alpha in both runs, with counts on a log scale. (d) Share of regions by sign of beta in unconstrained run. Orange marks the sign that the constraint removes."
FD.constraint_fig(d, B["C_ir"]);
```

```{python}
#| label: tbl-bound
#| tbl-cap: "Countries with the largest share of their impact regions on the bound in constrained run. Only countries with at least 5 regions are listed."
#| output: asis
print(TB.t4(B["C_ir"]))
```

## Files and conventions

```{python}
#| label: tbl-files
#| tbl-cap: "Conventions recorded in metadata.json, and dataset files with their size and checksum. File names are those in the release archive."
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
