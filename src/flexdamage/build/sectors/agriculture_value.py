"""
Agriculture, valued: the outcome of a leaf of the valuation of the six crops.

A leaf is a folder of the valuation tree with one file,
disaggregated_damages.nc4. Its variable wc_no_reallocation is the change in
welfare of a region in a year, in dollars, negative for a loss. It is a total
of the region, in float64, on ten dimensions of which the region and the year
alone are longer than 1. The valuation is already against the historical
climate, so a leaf has no second file. The file starts in 2000 and ends in
2098. The input of a fit is the outcome over the population of the region. A
leaf is used when its file is there, is laid out so, and holds every year
asked for.

The valuation is computed by trading group and shared among the regions of
the group, so a fit clusters by trading group: the file gives the group of
each region, and the draws folder holds it beside the country.

The fits are on SSP2 and SSP3. The valuation under SSP4 is not usable in the
source, so its leaves are not used. The weights of the climate models are
those of agriculture.
"""

from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple, Union

import numpy as np

from ..leaves import _text, leaf_years
from . import agriculture

NAME = "agriculture_value"

# First and last year of the outcomes
YEARS = (2010, 2098)

LAYERS = ("valued",)

# The scenarios of the fits: leaves of other scenarios are not used
SCENARIOS = {
    "rcp": ("rcp45", "rcp85"),
    "ssp": ("SSP2", "SSP3"),
    "iam": ("high", "low"),
}

# The file of a leaf
FILES = {"valued": ("disaggregated_damages.nc4",)}

# The outcome and the variable of the file it is read from
VARIABLES = {"welfare_change": "wc_no_reallocation"}

# The column of the outcome in the inputs, as a config names it in columns.y
COLUMNS = {"valued": {"damages_per_person": "welfare_change"}}

UNITS = {"valued": "2005 USD per person per year"}

# Whether the outcome of the file is a total of the region, to be put per person
PER_PERSON = {"valued": True}

# The layers whose outcome is held in 64 bits, as their file holds it
FLOAT64 = ("valued",)

# The weights the extraction of the sector laid over those of the tables
MODEL_WEIGHTS = agriculture.MODEL_WEIGHTS

# The dimensions of the variable that are longer than 1, and the group of a region
LONG = ("region", "year")
GROUP = "trading_group"


def _layout(variable) -> Tuple[Optional[str], Tuple]:
    """
    Return why a variable is not by region and year alone, and how to read it.

    The second value is the position of the region and of the year among its
    dimensions.
    """
    names = [variable.dims[k][0].name.rsplit("/", 1)[-1] for k in range(variable.ndim)]
    longer = sorted(name for name, size in zip(names, variable.shape) if size != 1)
    if not set(LONG) <= set(names) or not set(longer) <= set(LONG):
        return f"is on {names} and longer than 1 on {longer}, not on {list(LONG)} alone", ()
    return None, (names.index("region"), names.index("year"))


def _read(path: Path, years: Sequence[int], labels: bool) -> Tuple[np.ndarray, np.ndarray]:
    """Read the variable of a file as float64 (year, region), a year the file lacks missing."""
    import h5py

    name = next(iter(VARIABLES.values()))
    with h5py.File(path, "r") as f:
        variable = f[name]
        problem, where = _layout(variable)
        if problem:
            raise ValueError(f"{name} of {path} {problem}")
        if "scale_factor" in variable.attrs or "add_offset" in variable.attrs:
            raise ValueError(f"{name} of {path} is packed with a scale or an offset")
        file_years = np.asarray(f["year"][:]).astype(int)
        position = {int(year): k for k, year in enumerate(file_years)}
        found = [(i, position[int(year)]) for i, year in enumerate(years) if int(year) in position]
        i_region, i_year = where
        values = np.full((len(years), variable.shape[i_region]), np.nan, dtype="float64")
        if found:
            # The years asked for lie together in the file: one read of them
            first = min(k for _, k in found)
            last = max(k for _, k in found)
            index = [0] * variable.ndim
            index[i_region], index[i_year] = slice(None), slice(first, last + 1)
            block = np.asarray(variable[tuple(index)], dtype="float64")
            if i_region < i_year:
                block = block.T
            for marker in ("_FillValue", "missing_value"):
                if marker in variable.attrs:
                    block[block == np.float64(np.ravel(variable.attrs[marker])[0])] = np.nan
            values[np.array([i for i, _ in found])] = block[np.array([k for _, k in found]) - first]
        if labels:
            regions = np.array([_text(label) for label in f["region"][:]], dtype=str)
        else:
            regions = np.array([], dtype=str)
    return regions, values


def leaf_regions(leaf: Union[str, Path], layer: str) -> np.ndarray:
    """Return the region labels of a leaf, in the order of its arrays."""
    import h5py

    with h5py.File(Path(leaf) / FILES[layer][0], "r") as f:
        return np.array([_text(label) for label in f["region"][:]], dtype=str)


def region_columns(leaf: Union[str, Path], layer: str) -> Dict[str, np.ndarray]:
    """
    Return what a leaf says of each region beside its label: its trading group.

    Parameters
    ----------
    leaf : str or Path
        Folder of the leaf.
    layer : str
        valued.

    Returns
    -------
    dict
        The trading group of each region, in the order of the arrays.
    """
    import h5py

    with h5py.File(Path(leaf) / FILES[layer][0], "r") as f:
        groups = np.array([_text(label) for label in f[GROUP][:]], dtype=str)
    return {GROUP: groups}


def check_leaf(leaf: Union[str, Path], layer: str, years: Sequence[int]) -> Optional[str]:
    """
    Return why a leaf cannot be used, or None when it can.

    A leaf is used when its file is there, holds its variable by region and
    year alone, and holds every year asked for.
    """
    import h5py

    if layer not in LAYERS:
        raise ValueError(f"The sector {NAME} has the layers {LAYERS}, not {layer}")
    name = FILES[layer][0]
    path = Path(leaf) / name
    if not path.exists():
        return f"no {name}"
    variable = next(iter(VARIABLES.values()))
    with h5py.File(path, "r") as f:
        if variable not in f:
            return f"{name} has no {variable}"
        problem, _ = _layout(f[variable])
        if problem:
            return f"{variable} of {name} {problem}"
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
    Return the outcome of one leaf: the change in welfare of each region, a total in dollars.

    Parameters
    ----------
    leaf : str or Path
        Folder of the leaf.
    layer : str
        valued.
    years : sequence of int
        Years of the arrays.
    outcomes : sequence of str, optional
        Outcomes to return, all of VARIABLES if not given.
    labels : bool
        Read the region labels of the file.

    Returns
    -------
    tuple
        The region labels (empty when not read), and the outcome as a float64
        array (year, region).
    """
    outcomes = list(outcomes) if outcomes is not None else list(VARIABLES)
    unknown = [outcome for outcome in outcomes if outcome not in VARIABLES]
    if unknown:
        raise ValueError(f"The agriculture valued leaves have no outcome {unknown}")
    regions, values = _read(Path(leaf) / FILES[layer][0], years, labels)
    return regions, {outcome: values for outcome in outcomes}
