"""The 23 dataset pages of a release. Each page has the fits of one sector, subsector and layer: by impact region
on the means over the Monte Carlo draws, by impact region on every draw, by country on means and by country on every
draw (92 datasets per run when a release has all four; a fit the release does not have is left out of the pages).

Units, sign and constraint follow the configs of the release. Where a field is an assumption it says so.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Spec:
    sector: str
    subsector: str            # as in the file names, without _country
    layer: str                # physical or valued
    title: str                # page title
    label: str                # short name in figures
    unit_class: str           # physical, monetary, open
    unit: str                 # unit of the files
    scale: float              # display = file value x scale
    display_unit: str         # unit on axes
    damage_sign: int          # +1: positive outcome is a damage; -1: negative is a damage
    bound: str                # constraint of the constrained run on beta: "min" (beta >= 0) or "max" (beta <= 0)
    fixed: float | None = None    # gamma fixed by the config
    description: str = ""
    to_2019_usd: float | None = None   # valued layer: factor from its dollars to 2019 USD; None for a physical layer

    @property
    def base_ir(self):
        return f"{self.sector}__{self.subsector}__{self.layer}"

    @property
    def base_ir_draws(self):
        return f"{self.sector}__{self.subsector}_draws__{self.layer}"

    @property
    def base_country(self):
        return f"{self.sector}__{self.subsector}_country_means__{self.layer}"

    @property
    def base_draws(self):
        return f"{self.sector}__{self.subsector}_country_draws__{self.layer}"

    @property
    def slug(self):
        return f"{self.sector}-{self.subsector}-{self.layer}".replace("_", "-")

    @property
    def bound_text(self):
        return "beta at least 0" if self.bound == "min" else "beta at most 0"


def _crop(sub, label):
    return Spec("agriculture", sub, "physical", f"Agriculture, {label}, physical", label, "physical",
                "log change in yield", 100.0, "change in yield (100 x log change)", -1, "max",
                description=f"Log change in {label} yield attributable to climate change. Negative is a loss.")


MORT_UNIT = "deaths per person per year"
# 2005 USD to 2019 USD: the factor DSCIM converts the valued projections of labor, energy and agriculture with
USD_2005_TO_2019 = 1.273526
SPECS = [
    Spec("mortality", "allcause", "physical", "Mortality, all causes, physical", "all causes", "physical",
         MORT_UNIT, 1e5, "deaths per 100,000 people a year", +1, "min",
         description="Excess all-cause all-age deaths per person per year attributable to climate change, with "
                     "full adaptation and the upper bound of the adaptation costs."),
    Spec("mortality", "allcause", "valued", "Mortality, all causes, valued", "all causes", "monetary",
         "2019 USD per person per year", 1.0, "2019 USD per person a year", +1, "min",
         description="Value of the excess deaths, 2019 USD per person per year.", to_2019_usd=1.0),
]
for sub, label, fx_p, fx_v in [("combined", "all workers", None, None), ("high_risk", "high risk", 0.0, 1.0),
                               ("low_risk", "low risk", 0.0, 1.0)]:
    SPECS.append(Spec("labor", sub, "physical", f"Labor, {label}, physical", label, "physical",
                      "minutes per worker per day", 1.0, "minutes per worker a day", -1, "max",
                      fixed=fx_p, description="Change in productive minutes per worker per day."))
    SPECS.append(Spec("labor", sub, "valued", f"Labor, {label}, valued", label, "monetary",
                      "2005 PPP USD per person per year", 1.0, "2005 PPP USD per person a year", -1, "max",
                      fixed=fx_v, description="Value of the change in productive time.",
                      to_2019_usd=USD_2005_TO_2019))
for sub, label in [("total", "total"), ("electricity", "electricity"), ("non_electricity", "other fuels")]:
    SPECS.append(Spec("energy", sub, "physical", f"Energy, {label}, physical", label, "open",
                      "GJ per person per year", 1.0, "GJ per person a year", +1, "min",
                      description="Climate-attributable change in energy use per person per year."))
    SPECS.append(Spec("energy", sub, "valued", f"Energy, {label}, valued", label, "monetary",
                      "2005 USD per person per year", 1.0, "2005 USD per person a year", +1, "min",
                      description="Value of the change in energy use, 2005 USD per person per year.",
                      to_2019_usd=USD_2005_TO_2019))
for args in [("cassava", "cassava"), ("corn", "corn"), ("rice", "rice"), ("sorghum", "sorghum"), ("soy", "soy"),
             ("wheat_combined", "wheat, all"), ("wheat_spring", "wheat, spring"), ("wheat_winter", "wheat, winter")]:
    SPECS.append(_crop(*args))
SPECS.append(Spec("agriculture_value", "combined_main_spec", "valued", "Agriculture, crops valued", "crops, valued",
                  "monetary", "2005 USD per person per year", 1.0, "2005 USD per person a year", -1, "max",
                  description="Value of the change in crop output, 2005 USD per person per year, fitted on SSP2 and "
                  "SSP3.", to_2019_usd=USD_2005_TO_2019))

BY_SLUG = {s.slug: s for s in SPECS}
SECTOR_ORDER = ["mortality", "labor", "energy", "agriculture", "agriculture_value"]
SECTOR_TITLE = {"mortality": "Mortality", "labor": "Labor", "energy": "Energy", "agriculture": "Agriculture",
                "agriculture_value": "Agriculture"}
GAMMA_BANDS = {"physical": (None, 0.0), "monetary": (0.0, 1.0), "open": (None, None)}


# The scenario the check of the fit leads with: RCP 8.5 with SSP3, or with the first of the
# other SSPs here that the input holds. Spring and winter wheat by country have no SSP3.
HEADLINE_RCP = "rcp85"
HEADLINE_SSPS = ("SSP3", "SSP2")


def headline_scenario(pairs):
    """Return the (rcp, ssp) the fit check leads with, among the (rcp, ssp) pairs an input holds."""
    ssps = {ssp for rcp, ssp in pairs if rcp == HEADLINE_RCP}
    for ssp in HEADLINE_SSPS:
        if ssp in ssps:
            return HEADLINE_RCP, ssp
    if not ssps:
        raise ValueError("the input holds no scenario under RCP 8.5")
    return HEADLINE_RCP, sorted(ssps)[0]


def headline_text(scenario):
    """Return a headline scenario in words, as RCP 8.5, SSP3."""
    rcp, ssp = scenario
    return f"RCP {rcp[3]}.{rcp[4]}, {ssp}"
