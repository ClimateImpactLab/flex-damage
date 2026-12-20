"""
Labor: the outcome of a leaf of the labor projection.

A leaf holds the projection with climate change and the one with the
historical climate. The outcome is the first less the second, per impact
region and year, for all workers and for the high risk and low risk groups:

    physical  minutes per worker per day, from the bare files
    valued    2005 PPP USD of the region, from the wage-levels files. The input
              of a fit is this over the population of the region.
"""

from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple, Union

import numpy as np

from ..leaves import leaf_years, read_leaf

NAME = "labor"

# First and last year of the outcomes
YEARS = (2010, 2099)

LAYERS = ("physical", "valued")

# The scenarios of the fits: leaves of other scenarios are not used
SCENARIOS = {
    "rcp": ("rcp45", "rcp85"),
    "ssp": ("SSP2", "SSP3", "SSP4"),
    "iam": ("high", "low"),
}

# The files of a leaf by layer: with climate change, and with the historical climate
FILES = {
    "physical": ("uninteracted_main_model.nc4", "uninteracted_main_model-histclim.nc4"),
    "valued": (
        "uninteracted_main_model-wage-levels.nc4",
        "uninteracted_main_model-histclim-wage-levels.nc4",
    ),
}

# The outcomes and the variable of the files each one is read from
VARIABLES = {
    "labor_combined": "rebased",
    "labor_high_risk": "highriskimpacts",
    "labor_low_risk": "lowriskimpacts",
}

# The column of each outcome in the inputs of a layer, as a config names it in columns.y
COLUMNS = {
    "physical": {name: name for name in VARIABLES},
    "valued": {f"{name}_usd_per_person": name for name in VARIABLES},
}

UNITS = {
    "physical": "minutes per worker per day",
    "valued": "2005 PPP USD per person per year",
}

# Whether the outcome of the files is a total of the region, to be put per person
PER_PERSON = {"physical": False, "valued": True}


def check_leaf(leaf: Union[str, Path], layer: str, years: Sequence[int]) -> Optional[str]:
    """
    Return why a leaf cannot be used, or None when it can.

    A leaf is used when its two files of the layer are there and hold every
    year asked for.
    """
    for name in FILES[layer]:
        path = Path(leaf) / name
        if not path.exists():
            return f"no {name}"
        lack = sorted(set(int(year) for year in years) - set(leaf_years(path).tolist()))
        if lack:
            return f"{name} lacks {len(lack)} of the years, the first {lack[0]}"
    return None


def leaf_values(
    leaf: Union[str, Path],
    layer: str,
    years: Sequence[int],
    outcomes: Optional[Sequence[str]] = None,
    labels: bool = True,
) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """
    Return the outcomes of one leaf: with climate change less with the historical climate.

    Parameters
    ----------
    leaf : str or Path
        Folder of the leaf.
    layer : str
        physical or valued.
    years : sequence of int
        Years of the arrays.
    outcomes : sequence of str, optional
        Outcomes to return, all of VARIABLES if not given.
    labels : bool
        Read the region labels of the two files and check that they are the
        same. Without them the two files must hold as many regions.

    Returns
    -------
    tuple
        The region labels (empty when not read), and each outcome as a float32
        array (year, region).
    """
    outcomes = list(outcomes) if outcomes is not None else list(VARIABLES)
    names = [VARIABLES[outcome] for outcome in outcomes]
    plain_file, hist_file = FILES[layer]
    regions, plain, _ = read_leaf(Path(leaf) / plain_file, names, years, labels)
    hist_regions, hist, _ = read_leaf(Path(leaf) / hist_file, names, years, labels)
    same_shape = all(plain[name].shape == hist[name].shape for name in names)
    if not same_shape or not np.array_equal(regions, hist_regions):
        raise ValueError(
            f"{plain_file} and {hist_file} of {leaf} do not list the same regions in the same order"
        )
    return regions, {
        outcome: plain[name] - hist[name] for outcome, name in zip(outcomes, names)
    }
