# FlexDamage

Flexible Damage Functions are statistical emulators of the
high-resolution projections of Climate Impact Lab (CIL). Other
models can use them to project climate impacts and damages without
running the full projections. Each function maps global or national
temperature and national income to an impact. This makes it possible
to estimate impacts under new socioeconomic and climate scenarios. It
also serves models that determine income or temperature themselves.

Estimated damage function:

$$D_{it} = (\alpha_i T_t + \beta_i T_t^2) \cdot Y_{it}^{\gamma}$$

Here $D_{it}$ is the impact in region $i$ at time $t$. $T_t$ is the
global mean temperature anomaly, measured from reference-period
climatology. $Y_{it}$ is GDP per capita, and $\gamma$ is the income
elasticity. Since release 2.0.0, $T$ is measured from 2001 to 2010. The
config sets the reference period to match the input
(`data.temperature_reference_period`). Its default, 1986 to 2005, is the
period of release 1.3.1.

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
$\theta$ draws follow the global one.
[Methodology](methodology.md#5-error-terms) explains how $\zeta$ and
$\eta$ are estimated and sampled.

## For users

These pages explain how to use and read the parameter files.

- [Parameters](parameters.md): file format, where to download the files and how to use them.
- [Methodology](methodology.md): how the parameters were estimated.
- [Diagnostics](diagnostics/v2.1.0/index.md): maps, curves and fit quality for every dataset of release 2.1.0.

## For developers

FlexDamage is the CIL tool that estimates these damage functions.
These pages explain how it works.

- [Pipeline](pipeline.md): how to run the estimation.
- [API Reference](api.md): code documentation.
