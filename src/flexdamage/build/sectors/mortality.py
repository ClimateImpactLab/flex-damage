"""
Mortality: the outcome of a leaf of the mortality projection.

A leaf holds the projection with climate change, the one with the historical
climate, and the costs of adaptation in deaths per 100,000. The outcome is the
deaths per person per year with full adaptation and the upper bound of its
costs, per impact region and year:

    rebased + costs_ub / 100000 - rebased of the historical climate

computed in float32 in this order.

A leaf is used when it has its three files. A year one of them lacks is
missing in the outcome, and the leaf keeps its other years. The costs file may
list its regions without labels: they are then taken in the order of the
other two files.
"""

from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple, Union

import numpy as np

from ..leaves import leaf_years, read_leaf

NAME = "mortality"

# First and last year of the outcomes
YEARS = (2010, 2099)

LAYERS = ("physical",)

# The scenarios of the fits: leaves of other scenarios are not used
SCENARIOS = (
    {"rcp": ("rcp45",), "ssp": ("SSP1", "SSP2", "SSP3", "SSP4"), "iam": ("high", "low")},
    {"rcp": ("rcp85",), "ssp": ("SSP2", "SSP3", "SSP4", "SSP5"), "iam": ("high", "low")},
)

# The files of a leaf: with climate change, with the historical climate, and the costs
FILES = {
    "physical": (
        "Agespec_interaction_response-combined.nc4",
        "Agespec_interaction_response-combined-histclim.nc4",
        "Agespec_interaction_response-combined-costs.nc4",
    ),
}

# The outcome and what it is made of in the files
VARIABLES = {
    "adjusted_mortality_ub": "rebased + costs_ub / 100000 - rebased of the historical climate",
}

# The column of the outcome in the inputs of a layer, as a config names it in columns.y
COLUMNS = {"physical": {"adjusted_mortality_ub": "adjusted_mortality_ub"}}

UNITS = {"physical": "deaths per person per year"}

# Whether the outcome of the files is a total of the region, to be put per person
PER_PERSON = {"physical": False}

# Deaths per 100,000 of the costs file, in deaths per person
PER_100000 = np.float32(100000.0)

# What a label of a region reads as when the file has none
BLANK = ("", "nan", "NaN")


def check_leaf(leaf: Union[str, Path], layer: str, years: Sequence[int]) -> Optional[str]:
    """
    Return why a leaf cannot be used, or None when it can.

    A leaf is used when its three files are there and each holds at least one
    of the years asked for.
    """
    asked = set(int(year) for year in years)
    for name in FILES[layer]:
        path = Path(leaf) / name
        if not path.exists():
            return f"no {name}"
        if not asked & set(leaf_years(path).tolist()):
            return f"{name} has none of the years"
    return None


def leaf_values(
    leaf: Union[str, Path],
    layer: str,
    years: Sequence[int],
    outcomes: Optional[Sequence[str]] = None,
    labels: bool = True,
) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """
    Return the outcome of one leaf: deaths with the upper costs, less the historical deaths.

    Parameters
    ----------
    leaf : str or Path
        Folder of the leaf.
    layer : str
        physical.
    years : sequence of int
        Years of the arrays.
    outcomes : sequence of str, optional
        Outcomes to return, all of VARIABLES if not given.
    labels : bool
        Read the region labels of the three files and check them. Without
        them the three files must hold as many regions.

    Returns
    -------
    tuple
        The region labels (empty when not read), and the outcome as a float32
        array (year, region).
    """
    outcomes = list(outcomes) if outcomes is not None else list(VARIABLES)
    unknown = sorted(set(outcomes) - set(VARIABLES))
    if unknown:
        raise ValueError(f"The mortality leaves have no outcome {unknown}")
    plain_file, hist_file, costs_file = FILES[layer]
    regions, plain, _ = read_leaf(Path(leaf) / plain_file, ["rebased"], years, labels)
    hist_regions, hist, _ = read_leaf(Path(leaf) / hist_file, ["rebased"], years, labels)
    costs_regions, costs, _ = read_leaf(Path(leaf) / costs_file, ["costs_ub"], years, labels)
    plain, hist, costs = plain["rebased"], hist["rebased"], costs["costs_ub"]
    if plain.shape != hist.shape or not np.array_equal(regions, hist_regions):
        raise ValueError(
            f"{plain_file} and {hist_file} of {leaf} do not list the same regions in the same order"
        )
    unlabelled = len(costs_regions) == 0 or all(label in BLANK for label in costs_regions)
    if costs.shape != plain.shape or not (unlabelled or np.array_equal(costs_regions, regions)):
        raise ValueError(f"{costs_file} of {leaf} lists other regions than {plain_file}")
    value = (plain + costs / PER_100000) - hist
    return regions, {outcome: value for outcome in outcomes}
