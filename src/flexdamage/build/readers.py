"""
Multi-format data readers.

Supports: CSV, Parquet, Zarr, NetCDF4, directory of parquets.
All readers return pandas DataFrames or write directly to parquet.

IMPORTANT: We prefer DuckDB's native readers (read_csv_auto, read_parquet)
when possible, but for zarr/nc4 we must go through pandas first.
"""

import logging
import os
import tempfile
from pathlib import Path
from typing import Optional, Union

import pandas as pd

logger = logging.getLogger(__name__)


def detect_format(path: Union[str, Path]) -> str:
    """
    Detect data format from file extension or directory structure.

    Args:
        path: Path to data file or directory

    Returns:
        Format string: "csv", "parquet", "zarr", "nc4", "parquet_dir"
    """
    path = Path(path)

    if path.is_dir():
        # Check for zarr markers
        if (path / ".zarray").exists() or (path / ".zgroup").exists():
            return "zarr"
        if (path / "zarr.json").exists():  # Zarr v3
            return "zarr"
        # Directory of parquets
        if any(p.suffix == ".parquet" for p in path.iterdir()):
            return "parquet_dir"
        # Default to zarr for unknown directories
        return "zarr"

    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".parquet":
        return "parquet"
    if suffix == ".zarr":
        return "zarr"
    if suffix in (".nc", ".nc4", ".netcdf"):
        return "nc4"

    raise ValueError(f"Cannot detect format for: {path}")


def read_zarr(path: Union[str, Path]) -> pd.DataFrame:
    """
    Read zarr store into pandas DataFrame.

    Tries xarray first (handles most climate data), falls back to
    zarr library directly for simpler array structures.

    Args:
        path: Path to zarr store

    Returns:
        Flattened DataFrame with all array data
    """
    path = str(path)
    logger.info(f"Reading zarr: {path}")

    # Try xarray first (handles multi-dimensional climate data well)
    try:
        import xarray as xr

        ds = xr.open_zarr(path)
        logger.debug(f"  xarray Dataset: {ds}")
        logger.debug(f"  xarray data_vars: {list(ds.data_vars)}")
        logger.debug(f"  xarray coords: {list(ds.coords)}")

        # Check if dataset has any data variables
        if len(ds.data_vars) == 0:
            raise ValueError(f"xarray Dataset has no data variables")

        # Convert to DataFrame
        # Note: to_dataframe() should handle dask arrays automatically
        df = ds.to_dataframe().reset_index()

        # Convert object columns to string for parquet compatibility (matches v2)
        for col in df.select_dtypes(include=["object"]).columns:
            df[col] = df[col].astype("string")

        logger.info(f"  Loaded via xarray: {len(df):,} rows, {len(df.columns)} columns")
        logger.debug(f"  Columns: {list(df.columns)}")
        logger.debug(f"  Dtypes:\n{df.dtypes}")

        if df.empty:
            raise ValueError(f"Empty DataFrame from xarray - zarr may have no data or wrong structure")

        if len(df.columns) == 0:
            raise ValueError(f"DataFrame has no columns from xarray")

        return df
    except ImportError:
        logger.warning("xarray not installed, trying zarr directly")
    except Exception as e:
        logger.warning(f"xarray failed: {e}, trying zarr directly")

    # Fallback to zarr library
    try:
        import zarr

        store = zarr.open(path, mode="r")
        logger.debug(f"  zarr store type: {type(store)}")

        # Handle different zarr structures
        if hasattr(store, "arrays"):
            # Group with arrays
            data = {}
            for name, arr in store.arrays():
                logger.debug(f"    Array '{name}': shape={arr.shape}, dtype={arr.dtype}")
                data[name] = arr[:]
            df = pd.DataFrame(data)
        else:
            # Single array - convert to DataFrame
            logger.debug(f"  Single array: shape={store.shape}")
            df = pd.DataFrame(store[:])

        logger.info(f"  Loaded via zarr: {len(df):,} rows, columns: {list(df.columns)}")

        if df.empty:
            raise ValueError(f"Empty DataFrame from zarr library")

        return df
    except Exception as e:
        raise RuntimeError(f"Cannot read zarr store {path}: {e}")


def read_nc4(path: Union[str, Path]) -> pd.DataFrame:
    """
    Read NetCDF4 file into pandas DataFrame.

    Args:
        path: Path to NetCDF file

    Returns:
        Flattened DataFrame
    """
    import xarray as xr

    path = str(path)
    logger.info(f"Reading NetCDF: {path}")

    ds = xr.open_dataset(path)
    df = ds.to_dataframe().reset_index()

    logger.info(f"  Loaded: {len(df):,} rows, {len(df.columns)} columns")
    return df


def read_csv(path: Union[str, Path]) -> pd.DataFrame:
    """
    Read CSV file into pandas DataFrame.

    Args:
        path: Path to CSV file

    Returns:
        DataFrame
    """
    path = str(path)
    logger.info(f"Reading CSV: {path}")

    df = pd.read_csv(path)

    logger.info(f"  Loaded: {len(df):,} rows, {len(df.columns)} columns")
    return df


def read_parquet(path: Union[str, Path]) -> pd.DataFrame:
    """
    Read parquet file into pandas DataFrame.

    Args:
        path: Path to parquet file

    Returns:
        DataFrame
    """
    path = str(path)
    logger.info(f"Reading parquet: {path}")

    df = pd.read_parquet(path)

    logger.info(f"  Loaded: {len(df):,} rows, {len(df.columns)} columns")
    return df


def read_parquet_dir(path: Union[str, Path]) -> pd.DataFrame:
    """
    Read directory of parquet files into single DataFrame.

    Args:
        path: Path to directory containing parquet files

    Returns:
        Concatenated DataFrame
    """
    path = Path(path)
    logger.info(f"Reading parquet directory: {path}")

    parquet_files = sorted(path.glob("*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(f"No parquet files in {path}")

    dfs = [pd.read_parquet(p) for p in parquet_files]
    df = pd.concat(dfs, ignore_index=True)

    logger.info(f"  Loaded {len(parquet_files)} files: {len(df):,} rows")
    return df


def read_source(
    path: Union[str, Path],
    format: Optional[str] = None,
) -> pd.DataFrame:
    """
    Read source data from any supported format.

    Auto-detects format from file extension if not specified.

    Parameters
    ----------
    path : str or Path
        Path to source data file or directory.
    format : str, optional
        Format override. One of: 'csv', 'parquet', 'zarr', 'nc4', 'parquet_dir'.
        If None, auto-detects from file extension.

    Returns
    -------
    pandas.DataFrame
        Source data with all columns from the input file.

    Raises
    ------
    FileNotFoundError
        If source path does not exist.
    ValueError
        If format cannot be detected or is unsupported.
    """
    path = Path(path)

    if not path.exists():
        raise FileNotFoundError(f"Source not found: {path}")

    if format is None:
        format = detect_format(path)

    logger.info(f"Reading source ({format}): {path}")

    readers = {
        "csv": read_csv,
        "parquet": read_parquet,
        "zarr": read_zarr,
        "nc4": read_nc4,
        "parquet_dir": read_parquet_dir,
    }

    if format not in readers:
        raise ValueError(f"Unsupported format: {format}")

    return readers[format](path)


def source_to_temp_parquet(
    path: Union[str, Path],
    format: Optional[str] = None,
) -> str:
    """
    Read source and write to temporary parquet file.

    This is the safe way to get non-parquet data into DuckDB:
    1. Read via appropriate reader
    2. Write to temp parquet
    3. DuckDB reads parquet (no dtype issues)

    Args:
        path: Path to source data
        format: Optional format override

    Returns:
        Path to temporary parquet file (caller must clean up)
    """
    df = read_source(path, format)

    # Validate DataFrame before writing
    logger.info(f"Source DataFrame: {df.shape[0]:,} rows, {df.shape[1]} columns")
    logger.debug(f"Source columns: {list(df.columns)}")
    logger.debug(f"Source dtypes:\n{df.dtypes}")

    if df.empty:
        raise ValueError(f"Empty DataFrame from source: {path}")

    if len(df.columns) == 0:
        raise ValueError(f"DataFrame has no columns from source: {path}")

    # Create temp file
    fd, temp_path = tempfile.mkstemp(suffix=".parquet", prefix="flexdamage_source_")
    os.close(fd)

    df.to_parquet(temp_path, index=False)
    logger.info(f"Wrote source to temp parquet: {temp_path} ({os.path.getsize(temp_path):,} bytes)")

    return temp_path
