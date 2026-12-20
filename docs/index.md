# FlexDamage

Flexible Damage Functions are statistical emulators of the
high-resolution CIL projections, which can be incorporated into
other models to project climate impacts and damages. These damage
functions map global or national temperature and national income
levels to impact levels. This is useful to estimate impacts along
new socioeconomic and climate scenarios and for models for which
income and/or temperature are endogenous.

The estimated damage function is:

$$D_{it} = (\alpha_i T_t + \beta_i T_t^2) \cdot Y_{it}^{\gamma}$$

where $D_{it}$ is the impact for region $i$ at time $t$, $T_t$ is
the global mean temperature anomaly relative to the climatology of the
reference period, $Y_{it}$ is GDP per capita, and $\gamma$ is the income
elasticity. In release 2.0.0, $T$ is relative to 2001 to 2010. The reference
period is set in the config to match the input
(`data.temperature_reference_period`); its default, 1986 to 2005, is the period
of release 1.3.1.

The full projection equation with uncertainty is:

$$D_{it}^k = (\hat{\alpha}_{ik} T_t + \hat{\beta}_{ik} T_t^2 + \hat{\theta}_{ik} T_t + \hat{\phi}_{it}^k) \, Y_{it}^{\hat{\gamma}_k}$$

where $k$ indexes the Monte Carlo draw, $\hat{\gamma}_k$ is one of
19 quantile values, $\hat{\alpha}_{ik}$ and $\hat{\beta}_{ik}$ are
drawn from the joint normal with the provided VCV (sigma11, sigma12,
sigma22), $\hat{\theta}_{ik}$ is drawn from a normal with mean 0 and
standard deviation $\zeta_{ik}$ (the temperature-dependent error of the
draw), and $\hat{\phi}_{it}^k$ from a normal with mean 0 and standard
deviation $\eta_{ik}$ (the noise). Like $\alpha$ and $\beta$, both error
terms are in units of the outcome per $Y^{\gamma}$, so they are multiplied
by $Y^{\gamma}$ too. $\rho_i$ controls the correlation between regional
and global $\theta$ draws. [Methodology](methodology.md#5-error-terms)
gives how $\zeta$ and $\eta$ are estimated and sampled.

## For users

The links below describe how to use and interpret the Flexible
Damage Function parameter files.

- [Parameters](parameters.md) -- format, download, and usage
- [Methodology](methodology.md) -- how the parameters were estimated
- [Diagnostics](diagnostics/v2.0.0/index.md) -- maps, curves and the fit of every dataset of release 2.0.0

## For developers

The links below describe FlexDamage, CIL's tool for creating
Flexible Damage Functions.

- [Pipeline](pipeline.md) -- running the estimation pipeline
- [API Reference](api.md) -- code documentation
