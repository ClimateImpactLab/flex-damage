"""
Reader of the leaves of a projection.

A leaf is one folder of a projection tree: one batch, scenario, climate model,
growth model and socioeconomic scenario. Its files are netCDF4, and a variable
of them is a float32 array by year and region, stored one year per chunk.

The files are read with h5py, which is what a netCDF4 file is underneath, and
only the years asked for are read. The values are those xarray gives with
decode_times=False: a value equal to the _FillValue or missing_value attribute
of its variable is missing, and nothing else is changed.
"""

from pathlib import Path
from typing import Dict, Sequence, Tuple, Union

import numpy as np


def read_leaf(
    path: Union[str, Path],
    names: Sequence[str],
    years: Sequence[int],
    labels: bool = True,
) -> Tuple[np.ndarray, Dict[str, np.ndarray], str]:
    """
    Read variables of one file of a leaf on the years asked for.

    Parameters
    ----------
    path : str or Path
        File of the leaf.
    names : sequence of str
        Variables to read, each by year and region.
    years : sequence of int
        Years of the arrays. A year the file does not have is missing.
    labels : bool
        Read the region labels. They are stored one by one, so reading them
        takes many more reads of the file than a variable does: a caller that
        reads many files of one projection reads them once.

    Returns
    -------
    tuple
        The region labels of the file (empty when it has none or when they are
        not read), the variables as float32 arrays (year, region), and the
        version attribute of the file.
    """
    import h5py

    with h5py.File(path, "r") as f:
        file_years = np.asarray(f["year"][:]).astype(int)
        position = {int(year): k for k, year in enumerate(file_years)}
        found = [(i, position[int(year)]) for i, year in enumerate(years) if int(year) in position]
        if labels and "regions" in f:
            regions = np.array([_text(label) for label in f["regions"][:]], dtype=str)
        else:
            regions = np.array([], dtype=str)

        values = {}
        for name in names:
            variable = f[name]
            if variable.ndim != 2 or variable.shape[0] != len(file_years):
                raise ValueError(
                    f"{name} of {path} has the shape {variable.shape}, not (year, region)"
                )
            if "scale_factor" in variable.attrs or "add_offset" in variable.attrs:
                raise ValueError(f"{name} of {path} is packed with a scale or an offset")
            array = np.full((len(years), variable.shape[1]), np.nan, dtype="float32")
            if found:
                # The years asked for lie together in the file: one read of their rows
                first = min(k for _, k in found)
                last = max(k for _, k in found)
                block = np.asarray(variable[first:last + 1, :], dtype="float32")
                for marker in ("_FillValue", "missing_value"):
                    if marker in variable.attrs:
                        block[block == np.float32(np.ravel(variable.attrs[marker])[0])] = np.nan
                rows = np.array([i for i, _ in found])
                array[rows] = block[np.array([k for _, k in found]) - first]
            values[name] = array
        version = _text(f.attrs.get("version", ""))
    return regions, values, version


def leaf_years(path: Union[str, Path]) -> np.ndarray:
    """Return the years of one file of a leaf."""
    import h5py

    with h5py.File(path, "r") as f:
        return np.asarray(f["year"][:]).astype(int)


def _text(value) -> str:
    """Return an attribute or a label of a file as text."""
    if isinstance(value, np.ndarray):
        value = value.ravel()[0] if value.size else ""
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)
