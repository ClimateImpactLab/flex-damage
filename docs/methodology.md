# Methodology

## The damage function

The damage function relates sector-specific impacts to temperature
and income:

$$D_{it} = (\alpha_i T_t + \beta_i T_t^2) \cdot Y_{it}^{\gamma}$$

Each region has its own polynomial ($\alpha_i$, $\beta_i$) capturing
how sensitive it is to temperature. The global parameter $\gamma$
captures how income moderates impacts: if $\gamma < 0$, richer
regions experience less damage.

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/shape_gamma.svg){ loading=lazy }
<figcaption><strong>The quadratic in temperature sets the shape of a region's curve, and gamma scales it with income.</strong> (a) The response &alpha;T + &beta;T<sup>2</sup> of made-up regions, with the turning point -&alpha;/(2&beta;) as a dot. (b) The factor Y<sup>&gamma;</sup> relative to an income of 10,000 USD, for several values of gamma, on log axes, where its slope is gamma. Illustrative numbers.</figcaption>
</figure>

This differs from approaches like Carleton et al. (2022), which use
time-varying global coefficients. Here, spatial heterogeneity is
explicit through region-specific coefficients, and income effects
are captured by a single elasticity rather than explicit adaptation
pathways.

## Projection equation

The full projection equation with uncertainty, used for Monte Carlo
sampling, is:

$$D_{it}^k = (\hat{\alpha}_{ik} T_t + \hat{\beta}_{ik} T_t^2) Y_{it}^{\hat{\gamma}_k} + \hat{\theta}_{ik} T_t Y_{it}^{\hat{\gamma}_k} + \hat{\phi}_{it}^k$$

where $k$ indexes the Monte Carlo draw, $\hat{\gamma}_k$ is one of
19 quantile values, $\hat{\alpha}_{ik}$ and $\hat{\beta}_{ik}$ are
drawn from the joint normal with the provided VCV (sigma11, sigma12,
sigma22), $\hat{\theta}_{ik}$ is drawn from $N(0, \zeta_{ik})$ (the
run-specific temperature-dependent error), and $\hat{\phi}_{it}^k$ is
drawn from $N(0, \eta_{ik})$ (the annual noise). $\rho_i$ controls
the correlation between regional and global $\theta$ draws.

## Estimation steps

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/pipeline.svg){ loading=lazy }
<figcaption><strong>The estimation steps of one run.</strong> One input table and one config give the three result files of a dataset; the numbers are those of the steps below. Each sector, subsector, layer and resolution is a run of its own.</figcaption>
</figure>

### 1. Data standardization

Raw simulation data (from Monte Carlo runs across GCMs, RCPs, and
SSPs) is standardized into a fixed 11-column parquet: region, year,
y, T, log_income, w, sdev, scenario, y_sign, cluster, T_comparison.

**Code**: [`standardize()`](https://climateimpactlab.github.io/flex-damage/api/#standardize)

### 2. Income elasticity (gamma)

Taking logs of the damage function isolates $\gamma$:

$$\log N_{it} = \sum_k \theta_{i,k}(T_t) + \gamma \log Y_{it} + \delta_t$$

The non-parametric temperature terms are absorbed by fixed effects
(sign $\times$ region $\times$ temperature bin), and year fixed
effects control for time trends.

Standard errors are clustered two-way by entity group and year.
We extract 19 quantiles (5% through 95%) from
$N(\hat{\gamma}, SE(\hat{\gamma}))$.

Observations where the outcome is negative are assigned to separate
fixed-effect groups. Values below the 5th percentile of $|N|$ are
dropped.

By default the regression is run with the outcome in levels. With
`estimation.gamma.dependent: log_abs` the dependent variable is the log
of the absolute outcome, as in the equation above, so that $\gamma$ is
an elasticity, and the rows with a zero outcome that the trim leaves are
dropped.
`estimation.gamma.fixed` sets the $\gamma$ of the regional step and
reports the fitted value beside it. With a `cluster` column in the input
the standard error is clustered by that column. With a
`comparison_temperature` column the regression is run a second time with
the bins of that column, and its $\gamma$ is reported beside the main one.

`estimation.gamma.bounds.class` says whether the outcome is physical,
monetary or open. A physical outcome is expected to have $\gamma$ below 0
and a monetary one between 0 and 1. An open one has no expected range and
is never flagged. With a class set, the results give the distance of the
reported $\gamma$ outside that range in standard errors, and flag it when
it is more than 3. For a fixed $\gamma$ the value checked is the fixed
one. Nothing is truncated: $\gamma$ and its quantiles are not changed.
The class needs `dependent: log_abs`.

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/quantiles_band.svg){ loading=lazy }
<figcaption><strong>The 19 quantiles of gamma and the band of the unit class.</strong> The normal with the fitted gamma and its standard error, its 19 quantiles from probability 0.05 to 0.95, and the band a physical outcome is expected in, below 0: a gamma inside the band is not flagged, one more than 3 standard errors outside it is. Illustrative numbers.</figcaption>
</figure>

**Code**: [`estimate_gamma()`](https://climateimpactlab.github.io/flex-damage/api/#estimate_gamma)

### 3. Global polynomial

Population-weighted global averages by year and scenario are fit
with a quadratic:

$$\bar{N}_t / \bar{Y}_t^{\gamma} = \bar{\delta} + \bar{\alpha} T_t + \bar{\beta} T_t^2 + \bar{\epsilon}_t$$

The residuals $\bar{\epsilon}_t$ are saved for computing the spatial
correlation parameter $\rho$.

### 4. Regional polynomials

For each gamma quantile, the outcome is normalized by the income
effect and fit per region:

$$N_{it} / Y_{it}^{\gamma} = \delta_i + \alpha_i T_t + \beta_i T_t^2 + \epsilon_{it}$$

Sufficient statistics are computed via a single SQL GROUP BY query,
then solved as a batch of 3x3 linear systems in numpy. Constraints
are config-driven: $\beta \leq 0$ for agriculture (concavity),
$\beta \geq 0$ for mortality (convexity).

The intercept $\delta_i$ is dropped from the output: at the
climatology of the reference period ($T = 0$), damage is zero.
The reference period is 1986 to 2005 by default and is set in the config
to match the input (`data.temperature_reference_period`).

**Code**: [`fit_regional_polynomials()`](https://climateimpactlab.github.io/flex-damage/api/#fit_regional_polynomials)

### 5. Error terms

Three additional uncertainty components:

**$\rho_i$**: Pearson correlation between regional and global polynomial
residuals. Maintains spatial covariance in Monte Carlo draws.

**$\zeta_{ik}$**: Temperature-dependent error scale, fit without
intercept: $E_{it} = \zeta_{ik} T_t + \phi_{it}$. Zero at the
baseline of the reference period by construction. $E_{it}$ is the absolute
residual of the regional fit. Where the input has a member spread column
(`data.columns.sdev`, the standard deviation of the outcome across the
members behind a row), the spread divided by $Y^{\gamma}$ is added in
quadrature: $E_{it} = \sqrt{r_{it}^2 + (s_{it} / Y_{it}^{\gamma})^2}$. A row
without a spread counts with a spread of zero.

**$\eta_{ik}$**: Standard deviation of $\phi_{it}$.

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/region_fit.svg){ loading=lazy }
<figcaption><strong>The error terms of one region.</strong> (a) The outcome divided by Y<sup>&gamma;</sup> against temperature, with the regional quadratic. (b) The size of the residual against temperature, the line &zeta;T through the origin and the spread &plusmn;&eta; around it. (c) The residual of the region against the global residual of the same year and scenario, whose correlation is &rho;. Illustrative numbers.</figcaption>
</figure>

A run stops when these terms cannot be computed for a region, for example
when a gamma quantile is so far out that the normalized outcome overflows.

**Code**: [`compute_all_error_terms()`](https://climateimpactlab.github.io/flex-damage/api/#compute_all_error_terms)

### 6. Output

Each row contains 12 fields. `region` identifies the location. `gamma` is the income elasticity quantile value for this row (there are 19 rows per region, one per quantile). `alpha` and `beta` are the linear and quadratic temperature coefficients in the polynomial $D(T) = \alpha T + \beta T^2$. The variance-covariance matrix of $(\alpha, \beta)$ is given by `sigma11` (variance of alpha), `sigma12` (covariance), and `sigma22` (variance of beta), enabling joint uncertainty sampling. `rho` is the correlation between regional and global polynomial residuals, used to maintain spatial covariance in Monte Carlo draws. `zeta` is the temperature-dependent error scale and `eta` is the residual noise standard deviation; together they describe the prediction uncertainty that grows with temperature. `rsqr1` measures the polynomial fit quality and `rsqr2` measures the error model fit.

## Comparison methodology (flex vs raw)

For validation, the fitted damage function is compared to the raw
simulation data under specific scenarios (RCP $\times$ SSP $\times$
period). For a given scenario:

$$\hat{D}_i = (\alpha_i \bar{T} + \beta_i \bar{T}^2) \cdot \bar{Y}_i^{\gamma}$$

where $\bar{T}$ and $\bar{Y}_i$ are scenario-specific averages. This
is compared to the raw simulation mean per region. The comparison
reports correlation, RMSE, sign agreement, and identifies regions
where the polynomial fit diverges most from the simulation data.

## References

- Carleton, T. et al. (2022). Valuing the Global Mortality Consequences
  of Climate Change. *Quarterly Journal of Economics*.
- Hsiang, S. et al. (2017). Estimating economic damage from climate
  change in the United States. *Science*.
