"""
Agriculture: the outcome of a leaf of the projection of one crop.

Each crop has its own projection tree. A leaf holds the projection with
climate change and the one with the historical climate, in files that carry
the crop and the number of its run in their names:

    <crop>-<number>.nc4  and  <crop>-<number>-histclim.nc4

The outcome is the first less the second of `rebased`, the log change in
yield per impact region and year, in float32. The files end in 2098. A leaf is
used when its two files are there and hold every year asked for.

The crop trees have no ACCESS1-0 under rcp85. The weights are those of the
extraction of the sector, which gave the weight of that climate model to the
five others that had the same weight (MODEL_WEIGHTS), as the inputs of the fits
on means have them.
"""

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple, Union

import numpy as np

from ..leaves import leaf_years, read_leaf

NAME = "agriculture"

# First and last year of the outcomes
YEARS = (2010, 2098)

LAYERS = ("physical",)

CROPS = (
    "corn", "rice", "soy", "sorghum", "cassava", "wheat_combined", "wheat_spring", "wheat_winter",
)

# The scenarios of the fits: leaves of other scenarios are not used
SCENARIOS = {
    "rcp": ("rcp45", "rcp85"),
    "ssp": ("SSP2", "SSP3", "SSP4"),
    "iam": ("high", "low"),
}

# The names of the files depend on the store: store_files gives them
FILES = {"physical": ()}

# The outcome and the variable of the files it is read from
VARIABLES = {"log_yield_impact": "rebased"}

# The column of the outcome in the inputs, as a config names it in columns.y
COLUMNS = {"physical": {"log_yield_impact": "log_yield_impact"}}

UNITS = {"physical": "log change in yield"}

PER_PERSON = {"physical": False}

# The weights the extraction of the sector laid over those of the tables, by
# scenario and by the name of the climate model in lower case
MODEL_WEIGHTS = {
    "rcp85": {
        "access1-0": 0.0,
        "bnu-esm": 0.036,
        "canesm2": 0.036,
        "csiro-mk3-6-0": 0.036,
        "ipsl-cm5a-lr": 0.036,
        "ipsl-cm5a-mr": 0.036,
    },
}

PLAIN_FILE = re.compile(rf"^({'|'.join(CROPS)})-(\d+)\.nc4$")


def _folders(path: Path) -> list:
    """Return the folders of a folder, sorted, hidden ones left out."""
    try:
        return sorted(
            Path(entry.path) for entry in os.scandir(path)
            if entry.is_dir() and not entry.name.startswith(".")
        )
    except OSError:
        return []


@lru_cache(maxsize=None)
def _files_of_store(store: str) -> Tuple[str, str]:
    """Return the two files of the leaves of a tree, from the first leaf that has one."""
    level = [path for path in _folders(Path(store)) if path.name.startswith("batch")]
    for batch in level:
        for rcp in _folders(batch):
            for gcm in _folders(rcp):
                for iam in _folders(gcm):
                    for leaf in _folders(iam):
                        for name in sorted(os.listdir(leaf)):
                            found = PLAIN_FILE.match(name)
                            if found:
                                crop, number = found.groups()
                                return name, f"{crop}-{number}-histclim.nc4"
    raise ValueError(f"No leaf under {store} has a file <crop>-<number>.nc4 of {CROPS}")


def store_files(store: Union[str, Path], layer: str) -> Tuple[str, str]:
    """
    Return the files of a leaf of a crop tree: with climate change, and with the historical climate.

    Parameters
    ----------
    store : str or Path
        Root of the tree of one crop, which holds the batch folders.
    layer : str
        physical.

    Returns
    -------
    tuple of str
        The names of the two files, with the crop and the number of its run.
    """
    if layer not in LAYERS:
        raise ValueError(f"The sector {NAME} has the layers {LAYERS}, not {layer}")
    return _files_of_store(str(store))


def _files_of_leaf(leaf: Union[str, Path], layer: str) -> Tuple[str, str]:
    """Return the two files of a leaf: those of its tree, five folders above it."""
    return store_files(Path(leaf).parents[4], layer)


def check_leaf(leaf: Union[str, Path], layer: str, years: Sequence[int]) -> Optional[str]:
    """
    Return why a leaf cannot be used, or None when it can.

    A leaf is used when its two files are there and hold every year asked for.
    """
    for name in _files_of_leaf(leaf, layer):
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
    Return the outcome of one leaf: with climate change less with the historical climate.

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
        Read the region labels of the two files and check that they are the
        same. Without them the two files must hold as many regions.

    Returns
    -------
    tuple
        The region labels (empty when not read), and the outcome as a float32
        array (year, region).
    """
    outcomes = list(outcomes) if outcomes is not None else list(VARIABLES)
    unknown = [outcome for outcome in outcomes if outcome not in VARIABLES]
    if unknown:
        raise ValueError(f"The agriculture leaves have no outcome {unknown}")
    names = [VARIABLES[outcome] for outcome in outcomes]
    plain_file, hist_file = _files_of_leaf(leaf, layer)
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
