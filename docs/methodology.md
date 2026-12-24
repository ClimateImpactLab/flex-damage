# Methodology

## Damage function

Damage function ties the impact in a sector to temperature and income:

$$D_{it} = (\alpha_i T_t + \beta_i T_t^2) \cdot Y_{it}^{\gamma}$$

Each region has its own quadratic in temperature, set by $\alpha_i$ and
$\beta_i$. It says how sensitive that region is to warming. A single
parameter, $\gamma$, is shared by all regions and says how income changes
impact. When $\gamma < 0$, richer regions suffer less damage.

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/shape_gamma.svg){ loading=lazy }
<figcaption><strong>Quadratic in temperature sets the shape of a region's curve, and gamma scales it with income.</strong> (a) Response &alpha;T + &beta;T<sup>2</sup> of a few made-up regions. The dot on each curve is its turning point, -&alpha;/(2&beta;). (b) Factor Y<sup>&gamma;</sup> relative to an income of 10,000 USD, for several values of gamma. Both axes are on a log scale, so each line's slope is its gamma. Numbers are only for illustration.</figcaption>
</figure>

Other approaches, such as Carleton et al. (2022), use global coefficients
that change over time. Here the differences between places are explicit,
because each region has its own coefficients. Income enters through a
single elasticity instead of explicit paths of adaptation.

## Projection equation

To project damages with their uncertainty, each Monte Carlo draw uses
this equation:

$$D_{it}^k = (\hat{\alpha}_{ik} T_t + \hat{\beta}_{ik} T_t^2 + \hat{\theta}_{ik} T_t + \hat{\phi}_{it}^k) \, Y_{it}^{\hat{\gamma}_k}$$

Here $k$ is the draw and $\hat{\gamma}_k$ is one of the 19 quantile
values of gamma. The coefficients $\hat{\alpha}_{ik}$ and
$\hat{\beta}_{ik}$ are drawn together from a normal distribution with
variances and covariance given in the files (sigma11, sigma12, sigma22).
The term $\hat{\theta}_{ik}$ is the error that grows with temperature. It
is drawn from a normal with mean 0 and standard deviation $\zeta_{ik}$.
The term $\hat{\phi}_{it}^k$ is the noise, drawn from a normal with mean 0
and standard deviation $\eta_{ik}$. Both error terms are in outcome
units per $Y^{\gamma}$, like $\alpha$ and $\beta$, so they are
multiplied by $Y^{\gamma}$ as well. $\rho_i$ sets how closely regional
$\theta$ draws follow the global one. Section 5 explains how
$\zeta$ and $\eta$ are estimated and sampled.

## Estimation steps

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/pipeline.svg){ loading=lazy }
<figcaption><strong>Estimation steps of one run.</strong> One input table and one config give a dataset's three result files. Numbers match the steps below. Each combination of sector, subsector, layer and resolution is a run of its own.</figcaption>
</figure>

### 1. Data standardization

Projections come from Monte Carlo runs over climate models,
emission scenarios (RCPs) and socioeconomic scenarios (SSPs). They are
first put into one fixed parquet layout with 11 columns: region, year,
y, T, log_income, w, sdev, scenario, y_sign, cluster, T_comparison.
Every later step can then read any sector in the same way.

**Code**: [`standardize()`](https://climateimpactlab.github.io/flex-damage/api/#standardize)

### 2. Income elasticity (gamma)

Taking logs of the damage function separates $\gamma$ from the rest:

$$\log N_{it} = \sum_k \theta_{i,k}(T_t) + \gamma \log Y_{it} + \delta_t$$

Temperature terms need no functional form here. Fixed effects for
each sign, region and temperature bin absorb them. Year fixed effects
take out common trends over time.

Standard errors are clustered two ways, by entity group and by year.
From the normal $N(\hat{\gamma}, SE(\hat{\gamma}))$ we take 19
quantiles, from 5% to 95%.

Rows with a negative outcome get fixed-effect groups of their own.
Rows whose $|N|$ is below its 5th percentile are dropped, because the
log of a value near zero is very unstable.

Since release 2.0.0 the regression runs on the log of the absolute
outcome (`estimation.gamma.dependent: log_abs`), as in the equation
above. This makes $\gamma$ an elasticity. Rows with a zero outcome left
after the trim are dropped. By default the code uses `levels` instead,
which runs the regression on the outcome in levels.

`estimation.gamma.fixed` sets $\gamma$ for the regional step, and the
fitted value is still reported beside it. Its 19 quantiles all equal the
fixed value, unless `estimation.gamma.fixed_se` gives a standard error.
In that case the quantiles come from $N(\gamma, SE)$ with the two values
given, and the regional step runs at each of them, as it does for a
fitted $\gamma$. When the input has a `cluster` column, standard errors
are clustered by that column. When it has a `comparison_temperature`
column, the regression runs a second time with that column's bins, and
that $\gamma$ is reported beside the main one.

`estimation.gamma.bounds.class` says whether the outcome is physical,
monetary or open. A physical outcome should have $\gamma$ below 0, and a
monetary one between 0 and 1. An open outcome has no expected range and
is never flagged. When a class is set, results give how far reported
$\gamma$ lies outside that range, in standard errors. It is flagged when
that distance is more than 3. For a fixed $\gamma$, the fixed value is
checked. Nothing is truncated: $\gamma$ and its quantiles stay as they
are. A class needs `dependent: log_abs`.

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/quantiles_band.svg){ loading=lazy }
<figcaption><strong>19 quantiles of gamma and the band of the unit class.</strong> The curve is the normal with fitted gamma and its standard error. Marks are its 19 quantiles, from probability 0.05 to 0.95. The grey band is where a physical outcome is expected, below 0. A gamma inside the band is not flagged; a gamma more than 3 standard errors outside it is. Numbers are only for illustration.</figcaption>
</figure>

**Code**: [`estimate_gamma()`](https://climateimpactlab.github.io/flex-damage/api/#estimate_gamma)

### 3. Global polynomial

Outcome is averaged over the world for each year and scenario, weighted
by population, and a quadratic is fitted to these averages:

$$\bar{N}_t / \bar{Y}_t^{\gamma} = \bar{\delta} + \bar{\alpha} T_t + \bar{\beta} T_t^2 + \bar{\epsilon}_t$$

Residuals $\bar{\epsilon}_t$ are kept. They are needed later to compute
$\rho$, the correlation of each region with the world.

### 4. Regional polynomials

For each gamma quantile, outcome is divided by the income factor, and a
quadratic is fitted for each region:

$$N_{it} / Y_{it}^{\gamma} = \delta_i + \alpha_i T_t + \beta_i T_t^2 + \epsilon_{it}$$

Sums each fit needs come from a single SQL GROUP BY query. Each
region then has a small 3x3 linear system, and numpy solves them all at
once. Constraints are set in the config. Agriculture takes
$\beta \leq 0$, so its curve bends down, and mortality takes
$\beta \geq 0$, so its curve bends up.

Intercept $\delta_i$ is left out of the output. At reference-period
climatology ($T = 0$), damage is zero by definition. Since release 2.0.0
the reference period is 2001 to 2010. The config
sets it to match the input (`data.temperature_reference_period`). Its
default, 1986 to 2005, is the period of release 1.3.1.

**Code**: [`fit_regional_polynomials()`](https://climateimpactlab.github.io/flex-damage/api/#fit_regional_polynomials)

### 5. Error terms

Three more terms describe the uncertainty around each regional curve.

**$\rho_i$**: Pearson correlation between regional and global fit
residuals. It keeps regions moving together in Monte Carlo draws, as they
do in the projections.

**$\zeta_{ik}$**: how fast residual size grows with temperature. It is the slope of a least-squares line through the origin,
$E_{it} = \zeta_{ik} T_t + \phi_{it}$, so
$\zeta_{ik} = \sum_t T_t E_{it} / \sum_t T_t^2$ over the region's rows.
$E_{it}$ is the absolute value of the regional fit residual $r_{it}$, on
the scale of $N / Y^{\gamma}$. The input can also carry the spread of
the members behind each row (`data.columns.sdev`, their standard
deviation). When it does, that spread divided by $Y^{\gamma}$
is added in quadrature:
$E_{it} = \sqrt{r_{it}^2 + (s_{it} / Y_{it}^{\gamma})^2}$. A row without
a spread counts as a spread of zero. No input of releases 2.0.0 and 2.1.0
has one, so in both $E_{it} = |r_{it}|$. By construction, the line is
zero at the reference-period baseline.

**$\eta_{ik}$**: how widely $E_{it}$ scatters around that line,
$\eta_{ik} = \sqrt{\sum_t (E_{it} - \zeta_{ik} T_t)^2 / (n_i - 1)}$,
where $n_i$ is the region's number of rows.

Both terms are in outcome units per $Y^{\gamma}$, like $\alpha$ and
$\beta$.

**Sampling.** The method's R reference (`alphafit-diagnostics.R`)
draws $\theta$ from a normal with mean 0 and standard deviation $\zeta$.
It draws $\phi$ from a normal with mean 0 and standard deviation $\eta$.
Each draw and gamma quantile gets one value of each, used for every year
of that draw. So $\zeta$ serves as a standard deviation, even though it
is fitted on residual size, which is a mean absolute value.
For a normal error with standard deviation $s$, that size is about
$0.8 s$. The library keeps this convention and does not rescale $\zeta$.
The reference adds $\phi$ without the factor $Y^{\gamma}$. Its income is
relative to the 1980 to 1999 mean, so the factor is close to 1 there.
The library uses absolute income, so it multiplies $\phi$ by
$Y^{\gamma}$, as in the projection equation.

<figure class="fd-figure fd-col2" markdown="span">
![](figures/methodology/region_fit.svg){ loading=lazy }
<figcaption><strong>Error terms of one region.</strong> (a) Outcome divided by Y<sup>&gamma;</sup> against temperature, with the regional quadratic. (b) Residual size against temperature. The line &zeta;T goes through the origin, and a band of &plusmn;&eta; shows the scatter around it. (c) Regional residual against the global residual of the same year and scenario. Their correlation is &rho;. Numbers are only for illustration.</figcaption>
</figure>

A run stops when these terms cannot be computed for a region. This can
happen, for example, when a gamma quantile is so far out that the
normalized outcome overflows.

**Code**: [`compute_all_error_terms()`](https://climateimpactlab.github.io/flex-damage/api/#compute_all_error_terms)

### 6. Output

Each output row has 13 fields. `region` names the place. There are
19 rows per region, one per gamma quantile: `gamma` is the value of the
income elasticity on that row, and `quantile` is its probability, from
0.05 to 0.95. `alpha` and `beta` are the linear and quadratic temperature
coefficients of $D(T) = \alpha T + \beta T^2$. Their variances and
covariance are `sigma11` (alpha), `sigma22` (beta) and `sigma12`, so the
two can be drawn together. `rho` is the correlation between the regional
and global residuals, which keeps the regions moving together in the
Monte Carlo draws. `zeta` and `eta` are the slope and the scatter of the
residual size against temperature (section 5). Together they
describe an uncertainty that grows with warming. `rsqr1` measures how
well the quadratic fits, and `rsqr2` how well the error model fits.

## Fits on every draw

Each dataset is fitted on means over the Monte Carlo draws. That
input has one row for each scenario, year and region. Each dataset is
also fitted on every draw, without averaging the draws first. That input
keeps every batch of the Monte Carlo and every climate model, and each
row uses its own climate model's temperature. By country this is
dataset `<sub>_country_draws`, since release 2.0.0. By impact region it
is dataset `<sub>_draws`, since release 2.1.0. It has up to 16 billion
rows, which are read from projection files in rounds
([Pipeline](pipeline.md#fits-on-every-draw)).

A dataset on every draw does not fit its own $\gamma$. It takes the gamma
and its standard error from the same dataset fitted on means in the same
run, so its 19 quantiles are the same too. Both fits then scale damages
with income in the same way. The regional step and the error terms run
on every draw at each of these quantiles. The gamma that the fit on every
draw estimates by itself is still saved, with its standard errors, as
`gamma_fitted` in `global_results.json`.

The two gammas answer different questions. The regression is on the log
of outcome size. On every draw, each draw is its scenario mean
plus a deviation from it. Where the deviation is larger than the mean,
log size is mostly the log of the deviation. Gamma fitted on every draw
then says how the spread of draws changes with income, not how the
expected outcome does. The damage function describes expected outcome,
so it takes gamma fitted on means. The spread of draws goes instead to
$\zeta$ and $\eta$, which are fitted on residuals of every draw. A gap between the two gammas is not an error in
either one. It shows how large the spread is next to the mean, and how
differently it changes with income.

For the expected outcome at a given warming and income, use the dataset
on means. For the spread of single draws around the curve, use the
dataset on every draw: its $\zeta$ and $\eta$ hold that spread.

## Comparison methodology (flex vs raw)

To check the fit, the damage function is compared with projections in
specific scenarios, each a combination of RCP, SSP and period. For
one scenario the fitted damage is:

$$\hat{D}_i = (\alpha_i \bar{T} + \beta_i \bar{T}^2) \cdot \bar{Y}_i^{\gamma}$$

Here $\bar{T}$ and $\bar{Y}_i$ are the averages over that scenario. This
value is compared with the projection mean in each region. The
comparison reports correlation, RMSE and how often signs agree. It also
points out regions where the fit is furthest from the projections.

## References

- Carleton, T. et al. (2022). Valuing the Global Mortality Consequences
  of Climate Change. *Quarterly Journal of Economics*.
- Hsiang, S. et al. (2017). Estimating economic damage from climate
  change in the United States. *Science*.
