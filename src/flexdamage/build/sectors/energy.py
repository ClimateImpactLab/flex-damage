"""
Energy: the outcome of a member of the energy projections.

The store is the folder of the median runs. It holds one tree per fuel,
electricity-global and other_energy-global, each with one run, median, where
the other sectors have their batches, and under it a folder per scenario,
climate model, growth model and socioeconomic scenario. A climate model has
one member. A leaf is a member of the store: its folder in each of the two
trees. Each folder holds the projection with climate change and the one with
the historical climate. The variable rebased is in GJ per person: the files
label it kWh/pc, and its values are the GJ per person of the energy paper
(Rode et al., 2021).

physical. The outcome of a fuel is the first file less the second, per impact
region and year, in GJ per person, in float32, and the total is the sum of the
two fuels.

valued. The prices are per kWh, so the outcome of a fuel is the physical one
in kWh (GJ_TO_KWH) times the price of the fuel in the country of the region
and the year, in 2005 USD per person, in float64, and the total is the sum of
the two fuels, each at its own price. The prices are a source of the build,
which keeps them in the draws folder. A region whose country has no price has
no value.

A member is used when its four files are there and hold every year asked for.
"""

from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import pandas as pd

from ..covariates import country_of
from ..leaves import leaf_years, read_leaf

NAME = "energy"

# First and last year of the outcomes
YEARS = (2010, 2099)

LAYERS = ("physical", "valued")

# The scenarios of the fits: leaves of other scenarios are not used
SCENARIOS = {
    "rcp": ("rcp45", "rcp85"),
    "ssp": ("SSP2", "SSP3"),
    "iam": ("high", "low"),
}

# The fuels, by their name in the outcomes and in the trees
FUELS = {"electricity": "electricity", "non_electricity": "other_energy"}

# The tree of a fuel, its one run, and its two files: with climate change, and with the
# historical climate
TREE = "{fuel}-global"
RUN = "median"
FUEL_FILES = (
    "FD_FGLS_inter_OTHERIND_{fuel}_TINV_clim.nc4",
    "FD_FGLS_inter_OTHERIND_{fuel}_TINV_clim-histclim.nc4",
)

# The files of a member, from the store
FILES = {
    layer: tuple(
        f"{TREE.format(fuel=fuel)}/{name.format(fuel=fuel)}"
        for fuel in FUELS.values() for name in FUEL_FILES
    )
    for layer in LAYERS
}

# The outcomes and what each is made of in the files
VARIABLES = {
    "energy_electricity": "rebased of electricity less the historical climate",
    "energy_non_electricity": "rebased of other energy less the historical climate",
    "energy_total": "energy_electricity + energy_non_electricity",
    "valued_electricity": "energy_electricity in kWh times the price of electricity",
    "valued_non_electricity": "energy_non_electricity in kWh times the price of other energy",
    "valued_total": "valued_electricity + valued_non_electricity",
}

# The column of each outcome in the inputs of a layer, as a config names it in columns.y
COLUMNS = {
    "physical": {name: name for name in VARIABLES if name.startswith("energy_")},
    "valued": {name: name for name in VARIABLES if name.startswith("valued_")},
}

UNITS = {
    "physical": "GJ per person per year",
    "valued": "2005 USD per person per year",
}

# The kWh of a GJ: the physical outcome is in GJ and the prices are per kWh
GJ_TO_KWH = 1000.0 / 3.6

# The outcomes of the files are per person already
PER_PERSON = {"physical": False, "valued": False}

# The layers whose outcome is held in 64 bits: a value in 32 bits times a price in 64
FLOAT64 = ("valued",)

# The columns of the prices file, and the price of each fuel in it
PRICE_KEYS = ("country", "year")
PRICE_COLUMNS = {
    "electricity": "electricitycompile_price",
    "non_electricity": "other_energycompile_price",
}


def member_address(store: Union[str, Path], rcp: str, gcm: str, iam: str, ssp: str) -> str:
    """Return the address of one member of the store: the leaf of the sector."""
    return f"{store}#{rcp}/{gcm}/{iam}/{ssp}"


def _folders_of(leaf: Union[str, Path]) -> Dict[str, Path]:
    """Return the folder of a member in the tree of each fuel."""
    store, _, member = str(leaf).rpartition("#")
    return {
        fuel: Path(store) / TREE.format(fuel=tree) / RUN / member
        for fuel, tree in FUELS.items()
    }


def _files_of(leaf: Union[str, Path]) -> Dict[str, Tuple[Path, Path]]:
    """Return the two files of a member for each fuel."""
    return {
        fuel: tuple(folder / name.format(fuel=FUELS[fuel]) for name in FUEL_FILES)
        for fuel, folder in _folders_of(leaf).items()
    }


def _folders(path: Path) -> List[str]:
    """Return the names of the folders of a folder, sorted, hidden ones left out."""
    try:
        return sorted(
            entry.name for entry in path.iterdir()
            if entry.is_dir() and not entry.name.startswith(".")
        )
    except OSError:
        return []


def list_leaves(store: Union[str, Path], layer: str) -> pd.DataFrame:
    """
    List the members of the store, one row per member of either tree.

    Parameters
    ----------
    store : str or Path
        Folder of the median runs, which holds the tree of each fuel.
    layer : str
        physical or valued.

    Returns
    -------
    pandas.DataFrame
        One row per member: batch (the run, median), rcp, gcm, iam, ssp, leaf
        (its address) and complete (whether it has its four files).
    """
    members = set()
    for tree in FUELS.values():
        root = Path(store) / TREE.format(fuel=tree) / RUN
        for rcp in _folders(root):
            for gcm in _folders(root / rcp):
                for iam in _folders(root / rcp / gcm):
                    for ssp in _folders(root / rcp / gcm / iam):
                        members.add((rcp, gcm, iam, ssp))
    rows = []
    for rcp, gcm, iam, ssp in sorted(members):
        leaf = member_address(store, rcp, gcm, iam, ssp)
        complete = all(path.exists() for pair in _files_of(leaf).values() for path in pair)
        rows.append([RUN, rcp, gcm, iam, ssp, leaf, complete])
    return pd.DataFrame(rows, columns=["batch", "rcp", "gcm", "iam", "ssp", "leaf", "complete"])


def leaf_files(leaf: Union[str, Path], layer: str) -> List[Path]:
    """Return the four files of a member: those that say whether it has changed."""
    return [path for pair in _files_of(leaf).values() for path in pair]


def leaf_regions(leaf: Union[str, Path], layer: str) -> np.ndarray:
    """Return the region labels of a member, in the order of its arrays."""
    return read_leaf(leaf_files(leaf, layer)[0], [], [YEARS[0]])[0]


# The region labels of the members of a store, and the prices of a draws folder on them:
# both are read once in a process
_REGIONS: Dict[str, np.ndarray] = {}
_PRICES: Dict[Tuple, Dict[str, np.ndarray]] = {}


def _regions_of_store(leaf: Union[str, Path]) -> np.ndarray:
    """Return the region labels of the members of a store, read from the first one asked."""
    store = str(leaf).rpartition("#")[0]
    if store not in _REGIONS:
        _REGIONS[store] = leaf_regions(leaf, LAYERS[0])
    return _REGIONS[store]


def price_table(
    layer: str, prices: Optional[Union[str, Path]], years: Sequence[int]
) -> Optional[pd.DataFrame]:
    """
    Return the prices of the valued layer as the draws folder keeps them, or None.

    Parameters
    ----------
    layer : str
        physical or valued.
    prices : str or Path, optional
        Prices file, a Stata or a CSV file with one row per country and year
        and the price of each fuel (PRICE_COLUMNS).
    years : sequence of int
        Years of the outcomes: every country of the file must have them all.

    Returns
    -------
    pandas.DataFrame or None
        country, year, and the price of each fuel under its name in the
        outcomes. None for the physical layer, which takes no prices.
    """
    if layer != "valued":
        if prices is not None:
            raise ValueError(f"The {layer} layer of {NAME} takes no prices")
        return None
    if prices is None:
        raise ValueError(f"The valued layer of {NAME} needs the prices file")
    path = Path(prices)
    table = pd.read_stata(path) if path.suffix == ".dta" else pd.read_csv(path)
    lack = [name for name in list(PRICE_KEYS) + list(PRICE_COLUMNS.values()) if name not in table]
    if lack:
        raise ValueError(f"{path} has no column {lack}")
    table = table[list(PRICE_KEYS) + list(PRICE_COLUMNS.values())].rename(
        columns={column: fuel for fuel, column in PRICE_COLUMNS.items()}
    )
    table["country"] = table["country"].astype(str)
    table["year"] = table["year"].astype("int32")
    table = table[table["year"].isin([int(year) for year in years])]
    if table.duplicated(list(PRICE_KEYS)).any():
        raise ValueError(f"{path} has more than one row for a country and year")
    short = table.groupby("country")["year"].nunique()
    short = sorted(short[short < len(set(years))].index)
    if table.empty or short:
        raise ValueError(
            f"{path} lacks years between {min(years)} and {max(years)} for {len(short)} countries, "
            f"the first: {short[:5]}"
        )
    for fuel in PRICE_COLUMNS:
        table[fuel] = table[fuel].astype("float64")
    return table.sort_values(list(PRICE_KEYS), ignore_index=True)


def _prices_on_regions(
    prices: Union[str, Path], leaf: Union[str, Path], years: Sequence[int]
) -> Dict[str, np.ndarray]:
    """Return the price of each fuel as float64 (year, region), missing where a country has none."""
    key = (str(prices), str(leaf).rpartition("#")[0], tuple(int(year) for year in years))
    if key not in _PRICES:
        table = pd.read_parquet(prices)
        countries = [country_of(region) for region in _regions_of_store(leaf)]
        _PRICES[key] = {
            fuel: table.pivot(index="year", columns="country", values=fuel)
            .reindex(index=list(key[2]), columns=countries).to_numpy(dtype="float64")
            for fuel in PRICE_COLUMNS
        }
    return _PRICES[key]


def check_leaf(leaf: Union[str, Path], layer: str, years: Sequence[int]) -> Optional[str]:
    """
    Return why a member cannot be used, or None when it can.

    A member is used when its four files are there and hold every year asked for.
    """
    store = Path(str(leaf).rpartition("#")[0])
    for path in leaf_files(leaf, layer):
        name = f"{path.relative_to(store).parts[0]}/{path.name}"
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
    prices: Optional[Union[str, Path]] = None,
) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """
    Return the outcomes of one member: each fuel less its historical climate, and their sum.

    Parameters
    ----------
    leaf : str or Path
        Address of the member.
    layer : str
        physical or valued.
    years : sequence of int
        Years of the arrays.
    outcomes : sequence of str, optional
        Outcomes to return, all of the layer if not given.
    labels : bool
        Read the region labels of the files and check that they are the same.
        Without them the files must hold as many regions.
    prices : str or Path, optional
        Prices of the draws folder, which the valued layer needs.

    Returns
    -------
    tuple
        The region labels (empty when not read), and each outcome as an array
        (year, region): float32 for the physical layer, float64 for the valued.
    """
    known = list(COLUMNS[layer].values())
    outcomes = list(outcomes) if outcomes is not None else known
    unknown = sorted(set(outcomes) - set(known))
    if unknown:
        raise ValueError(f"The energy members have no outcome {unknown} in the {layer} layer")
    if layer == "valued" and prices is None:
        raise ValueError("The valued layer of energy needs the prices of the draws folder")
    parts = {outcome.split("_", 1)[1] for outcome in outcomes}
    fuels = [fuel for fuel in FUELS if fuel in parts or "total" in parts]

    regions, physical = None, {}
    for fuel in fuels:
        plain_file, hist_file = _files_of(leaf)[fuel]
        plain_regions, plain, _ = read_leaf(plain_file, ["rebased"], years, labels)
        hist_regions, hist, _ = read_leaf(hist_file, ["rebased"], years, labels)
        plain, hist = plain["rebased"], hist["rebased"]
        regions = plain_regions if regions is None else regions
        same = plain.shape == hist.shape and np.array_equal(plain_regions, hist_regions)
        if not same or not np.array_equal(plain_regions, regions):
            raise ValueError(f"The files of {leaf} do not list the same regions in the same order")
        physical[fuel] = plain - hist

    if layer == "valued":
        price = _prices_on_regions(prices, leaf, years)
        other = any(price[fuel].shape != physical[fuel].shape for fuel in fuels)
        if other or (labels and not np.array_equal(regions, _regions_of_store(leaf))):
            raise ValueError(f"{leaf} does not list the regions of the other members of its store")
        values = {
            fuel: physical[fuel].astype("float64") * GJ_TO_KWH * price[fuel] for fuel in fuels
        }
    else:
        values = physical
    if "total" in parts:
        values["total"] = values["electricity"] + values["non_electricity"]
    return regions, {outcome: values[outcome.split("_", 1)[1]] for outcome in outcomes}
