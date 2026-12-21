"""
Mortality: the outcome of a leaf of the mortality projection.

physical. A leaf is a folder of the projection tree. It holds the projection
with climate change, the one with the historical climate, and the costs of
adaptation in deaths per 100,000. The outcome is the deaths per person per
year with full adaptation and the upper bound of its costs, per impact region
and year:

    rebased + costs_ub / 100000 - rebased of the historical climate

computed in float32 in this order. A leaf is used when it has its three files.
A year one of them lacks is missing in the outcome, and the leaf keeps its
other years. The costs file may list its regions without labels: they are
then taken in the order of the other two files.

A leaf also holds the projection's own aggregation of the three files, named
with -aggregated before the extension. The tables by country take the outcome
of a country from those, with the same arithmetic: a country is a row whose
code has no dot and is not a FUND group. There a year the costs file lacks
adds no cost, and a leaf whose projection or historical file lacks a year
asked for is left out, as is one without the three files.

valued. The store is a folder of zarr stores, mortality_damages_batch<N>.zarr,
one per batch, each on the dimensions gcm, batch, ssp, rcp, model, year,
region, scaling and valuation, in 2019 USD of the region. A leaf is one member
of a store: a scenario, a climate model, a socioeconomic scenario and a growth
model. The outcome is

    monetized_deaths - monetized_histclim_deaths + monetized_costs

in float64, with the valuation vly and the scaling epa_scaled. The input of a
fit is this over the population of the region. The climate models of a store
are those of both scenarios, so a member may hold no value: it is not used.
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

from ..covariates import IAM_NAMES, is_country
from ..leaves import _text, leaf_years, read_leaf

NAME = "mortality"

# First and last year of the outcomes
YEARS = (2010, 2099)

LAYERS = ("physical", "valued")

# The scenarios of the fits: leaves of other scenarios are not used. The valued stores hold
# SSP2 to SSP4 alone
SCENARIOS = (
    {"rcp": ("rcp45",), "ssp": ("SSP1", "SSP2", "SSP3", "SSP4"), "iam": ("high", "low")},
    {"rcp": ("rcp85",), "ssp": ("SSP2", "SSP3", "SSP4", "SSP5"), "iam": ("high", "low")},
)

# The files of a leaf: with climate change, with the historical climate, and the costs. A
# member of a valued store has the variables of its store, not files of its own
FILES = {
    "physical": (
        "Agespec_interaction_response-combined.nc4",
        "Agespec_interaction_response-combined-histclim.nc4",
        "Agespec_interaction_response-combined-costs.nc4",
    ),
    "valued": (),
}

# The layers whose leaves hold the countries, and the files that hold them, in the order
# of FILES
COUNTRY_LAYERS = ("physical",)
COUNTRY_FILES = {
    "physical": tuple(name.replace(".nc4", "-aggregated.nc4") for name in FILES["physical"]),
}

# The valued stores: their names, their dimensions in order, their variables, and the
# valuation and the scaling taken
STORE_NAME = re.compile(r"^mortality_damages_batch(\d+)\.zarr$")
STORE_DIMS = ("gcm", "batch", "ssp", "rcp", "model", "year", "region", "scaling", "valuation")
STORE_VARIABLES = ("monetized_deaths", "monetized_histclim_deaths", "monetized_costs")
VALUATION = "vly"
SCALING = "epa_scaled"

# The outcomes and what each is made of in the files
VARIABLES = {
    "adjusted_mortality_ub": "rebased + costs_ub / 100000 - rebased of the historical climate",
    "monetized_damages": (
        f"monetized_deaths - monetized_histclim_deaths + monetized_costs, {VALUATION}, {SCALING}"
    ),
}

# The column of the outcome in the inputs of a layer, as a config names it in columns.y
COLUMNS = {
    "physical": {"adjusted_mortality_ub": "adjusted_mortality_ub"},
    "valued": {"damages_per_person": "monetized_damages"},
}

UNITS = {
    "physical": "deaths per person per year",
    "valued": "2019 USD per person per year",
}

# Whether the outcome of the files is a total of the region, to be put per person
PER_PERSON = {"physical": False, "valued": True}

# The layers whose outcome is held in 64 bits, as their store holds it
FLOAT64 = ("valued",)

# Deaths per 100,000 of the costs file, in deaths per person
PER_100000 = np.float32(100000.0)

# What a label of a region reads as when the file has none
BLANK = ("", "nan", "NaN")


def member_address(store: Union[str, Path], rcp: str, gcm: str, ssp: str, iam: str) -> str:
    """Return the address of one member of a valued store: the leaf of the valued layer."""
    return f"{store}#{rcp}/{gcm}/{ssp}/{iam}"


def _member_of(address: str) -> Tuple[str, Dict[str, str]]:
    """Return the store of an address and the labels of its member."""
    store, _, member = str(address).rpartition("#")
    rcp, gcm, ssp, iam = member.split("/")
    return store, {"rcp": rcp, "gcm": gcm, "ssp": ssp, "model": iam,
                   "scaling": SCALING, "valuation": VALUATION}


@lru_cache(maxsize=32)
def _open_store(store: str):
    """Open a valued store for reading: its variables, and its labels but those of the regions."""
    import zarr

    group = zarr.open_group(store, mode="r")
    arrays = {}
    for name in STORE_VARIABLES:
        array = group[name]
        dims = array.attrs.get("_ARRAY_DIMENSIONS")
        dims = dims or getattr(array.metadata, "dimension_names", None)
        if tuple(dims or ()) != STORE_DIMS:
            raise ValueError(f"{name} of {store} is on {dims}, not on {STORE_DIMS}")
        arrays[name] = array
    labels = {}
    for name in STORE_DIMS:
        if name == "year":
            labels[name] = np.asarray(group[name][:]).astype(int)
        elif name != "region":
            labels[name] = np.array([_text(value) for value in np.asarray(group[name][:]).ravel()])
    labels["model"] = np.array([IAM_NAMES.get(model, model) for model in labels["model"]])
    if len(labels["batch"]) != 1:
        raise ValueError(f"{store} holds {len(labels['batch'])} batches, not one")
    return group, arrays, labels


@lru_cache(maxsize=32)
def _store_regions(store: str) -> np.ndarray:
    """Return the region labels of a valued store."""
    group = _open_store(store)[0]
    return np.array([_text(value) for value in np.asarray(group["region"][:]).ravel()], dtype=str)


def _member_index(address: str) -> Tuple[str, Dict[str, int]]:
    """Return the store of an address and the position of its member on each dimension."""
    store, member = _member_of(address)
    labels = _open_store(store)[2]
    at = {}
    for name, value in member.items():
        found = np.where(labels[name] == value)[0]
        if not found.size:
            raise KeyError(f"{store} has no {name} {value}")
        at[name] = int(found[0])
    return store, at


def _read_member(address: str, name: str, years, regions=slice(None)) -> np.ndarray:
    """Read one variable of a member as float64 (year, region), a year the store lacks missing."""
    store, at = _member_index(address)
    _, arrays, labels = _open_store(store)
    position = {int(year): k for k, year in enumerate(labels["year"])}
    found = [(i, position[int(year)]) for i, year in enumerate(years) if int(year) in position]
    width = arrays[name].shape[STORE_DIMS.index("region")]
    width = len(range(*regions.indices(width)))
    values = np.full((len(years), width), np.nan, dtype="float64")
    if found:
        # The years asked for lie together in the store: one read of their rows
        first = min(k for _, k in found)
        last = max(k for _, k in found)
        block = np.asarray(
            arrays[name][at["gcm"], 0, at["ssp"], at["rcp"], at["model"], first:last + 1, regions,
                         at["scaling"], at["valuation"]],
            dtype="float64",
        )
        values[np.array([i for i, _ in found])] = block[np.array([k for _, k in found]) - first]
    return values


def list_leaves(store: Union[str, Path], layer: str) -> Optional[pd.DataFrame]:
    """
    List the members of the valued stores under a folder, one row per member.

    Returns None for the physical layer, whose leaves are the folders of a tree.
    """
    if layer != "valued":
        return None
    found = {}
    for path in Path(store).iterdir():
        match = STORE_NAME.match(path.name)
        if match:
            found[int(match.group(1))] = path
    rows = []
    for number in sorted(found):
        labels = _open_store(str(found[number]))[2]
        for rcp in labels["rcp"]:
            for gcm in labels["gcm"]:
                for iam in labels["model"]:
                    for ssp in labels["ssp"]:
                        address = member_address(found[number], rcp, gcm, ssp, iam)
                        rows.append([f"batch{number}", rcp, gcm, iam, ssp, address, True])
    return pd.DataFrame(rows, columns=["batch", "rcp", "gcm", "iam", "ssp", "leaf", "complete"])


def leaf_files(leaf: Union[str, Path], layer: str) -> Optional[List[Path]]:
    """
    Return the files that say whether a member of a valued store has changed.

    They are the metadata of the three variables of its store.

    Returns None for the physical layer, whose leaves have the files of FILES.
    """
    if layer != "valued":
        return None
    store = Path(_member_of(str(leaf))[0])
    files = [store / name / ".zarray" for name in STORE_VARIABLES]
    files += [store / name / "zarr.json" for name in STORE_VARIABLES]
    return [path for path in files if path.exists()]


def leaf_regions(leaf: Union[str, Path], layer: str) -> np.ndarray:
    """Return the region labels of a leaf, in the order of its arrays."""
    if layer == "valued":
        return _store_regions(_member_of(str(leaf))[0])
    return read_leaf(Path(leaf) / FILES[layer][0], [], [YEARS[0]])[0]


def check_leaf(leaf: Union[str, Path], layer: str, years: Sequence[int]) -> Optional[str]:
    """
    Return why a leaf cannot be used, or None when it can.

    A leaf of the physical layer is used when its three files are there and
    each holds at least one of the years asked for. A member of a valued
    store is used when the store has its labels, one of the years, and a
    value for it: the look is at the first regions of its last year.
    """
    asked = set(int(year) for year in years)
    if layer == "valued":
        try:
            store, _ = _member_index(str(leaf))
        except KeyError as error:
            return str(error.args[0])
        store_years = _open_store(store)[2]["year"]
        if not asked & set(store_years.tolist()):
            return "the store has none of the years"
        look = _read_member(str(leaf), STORE_VARIABLES[0], [int(store_years[-1])], slice(0, 512))
        return None if np.isfinite(look).any() else "no value in the store"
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
        Folder of the leaf, or address of the member of a valued store.
    layer : str
        physical or valued.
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
        The region labels (empty when not read), and the outcome as an array
        (year, region): float32 for the physical layer, float64 for the valued.
    """
    known = list(COLUMNS[layer].values())
    outcomes = list(outcomes) if outcomes is not None else known
    unknown = sorted(set(outcomes) - set(known))
    if unknown:
        raise ValueError(f"The mortality leaves have no outcome {unknown} in the {layer} layer")
    if layer == "valued":
        deaths, hist, costs = (_read_member(str(leaf), name, years) for name in STORE_VARIABLES)
        regions = leaf_regions(leaf, layer) if labels else np.array([], dtype=str)
        value = (deaths - hist) + costs
        return regions, {outcome: value for outcome in outcomes}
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


@lru_cache(maxsize=8)
def _countries_of_tree(tree: str, leaf: str, layer: str) -> Tuple[np.ndarray, np.ndarray]:
    """
    Return which rows of the aggregated files of a tree are countries, and their codes.

    The labels are read from one leaf: the files of a tree list the same rows.
    """
    labels = read_leaf(Path(leaf) / COUNTRY_FILES[layer][0], [], [YEARS[0]])[0]
    mask = np.array([is_country(label) for label in labels], dtype=bool)
    if not mask.any():
        raise ValueError(f"No country among the rows of {COUNTRY_FILES[layer][0]} of {leaf}")
    return mask, labels[mask]


def country_values(
    leaf: Union[str, Path],
    layer: str,
    years: Sequence[int],
    outcomes: Optional[Sequence[str]] = None,
    labels: bool = True,
) -> Optional[Tuple[np.ndarray, Dict[str, np.ndarray]]]:
    """
    Return the outcome of one leaf of the physical layer by country, from its aggregated files.

    Parameters
    ----------
    leaf : str or Path
        Folder of the leaf.
    layer : str
        physical.
    years : sequence of int
        Years of the arrays.
    outcomes : sequence of str, optional
        Outcomes to return, all of the layer if not given.
    labels : bool
        Return the codes of the countries.

    Returns
    -------
    tuple, or None
        The codes of the countries in the order of the files (empty when not
        asked for), and the outcome as a float32 array (year, country). None
        when the leaf lacks one of the aggregated files, or when the one of
        the projection or of the historical climate lacks a year asked for.
    """
    if layer not in COUNTRY_LAYERS:
        raise ValueError(f"The leaves of the {layer} layer of mortality hold no countries")
    known = list(COLUMNS[layer].values())
    outcomes = list(outcomes) if outcomes is not None else known
    unknown = sorted(set(outcomes) - set(known))
    if unknown:
        raise ValueError(f"The mortality leaves have no outcome {unknown} in the {layer} layer")
    plain_file, hist_file, costs_file = (Path(leaf) / name for name in COUNTRY_FILES[layer])
    if not all(path.exists() for path in (plain_file, hist_file, costs_file)):
        return None
    asked = [int(year) for year in years]
    if any(set(asked) - set(leaf_years(path).tolist()) for path in (plain_file, hist_file)):
        return None
    # The tree of a leaf is five folders above it
    mask, countries = _countries_of_tree(str(Path(leaf).parents[4]), str(leaf), layer)
    plain = read_leaf(plain_file, ["rebased"], years, labels=False)[1]["rebased"]
    hist = read_leaf(hist_file, ["rebased"], years, labels=False)[1]["rebased"]
    costs = read_leaf(costs_file, ["costs_ub"], years, labels=False)[1]["costs_ub"]
    if not plain.shape[1] == hist.shape[1] == costs.shape[1] == len(mask):
        raise ValueError(f"The aggregated files of {leaf} do not list the rows of its tree")
    # A year the costs file lacks adds no cost
    absent = ~np.isin(asked, leaf_years(costs_file))
    costs = np.where(absent[:, None], np.float32(0), costs[:, mask])
    value = (plain[:, mask] + costs / PER_100000) - hist[:, mask]
    return (countries if labels else np.array([], dtype=str)), {name: value for name in outcomes}
