"""
Tests for the reader of the leaves of a projection.
"""

import numpy as np
import pytest

from flexdamage.build.leaves import read_leaf

netCDF4 = pytest.importorskip("netCDF4")
pytest.importorskip("h5py")

FILE_YEARS = list(range(1998, 2013))
REGIONS = ["CAN.1.2.28", "USA.14.608", "ZWE.2", "ATA"]


@pytest.fixture
def leaf_file(temp_dir):
    """A file laid out like one of a leaf: a variable by year and region, one year per chunk."""
    rng = np.random.default_rng(2)
    path = temp_dir / "leaf.nc4"
    with netCDF4.Dataset(path, "w") as ds:
        ds.version = "made_up.2026-12-19"
        ds.createDimension("year", len(FILE_YEARS))
        ds.createDimension("region", len(REGIONS))
        ds.createVariable("year", "i4", ("year",))[:] = FILE_YEARS
        labels = ds.createVariable("regions", str, ("region",))
        for k, region in enumerate(REGIONS):
            labels[k] = region
        shape, chunks = (len(FILE_YEARS), len(REGIONS)), (1, len(REGIONS))
        plain = ds.createVariable("rebased", "f4", ("year", "region"), chunksizes=chunks)
        plain[:] = rng.normal(0, 1, shape).astype("float32")
        marked = ds.createVariable(
            "costs_ub", "f4", ("year", "region"), chunksizes=chunks, fill_value=-9999.0
        )
        costs = rng.normal(0, 1, shape).astype("float32")
        costs[3, 1] = -9999.0
        marked.set_auto_mask(False)
        marked[:] = costs
        # A year that was never written holds the default fill of the format
        unwritten = ds.createVariable("clip", "f4", ("year", "region"), chunksizes=chunks)
        unwritten[:5] = 1.0
        ds.createDimension("age", 2)
        ds.createVariable("by_age", "f4", ("year", "region", "age"))
    return path


def with_xarray(path, names, years):
    """Read the variables as the builders of 2.0.0 did, with xarray, on the years asked for."""
    xr = pytest.importorskip("xarray")
    with xr.open_dataset(path, decode_times=False) as ds:
        file_years = np.asarray(ds["year"].values).astype(int)
        out = {}
        for name in names:
            stored = np.asarray(ds[name].values, dtype="float32")
            array = np.full((len(years), stored.shape[1]), np.nan, dtype="float32")
            for i, year in enumerate(years):
                if year in file_years:
                    array[i] = stored[list(file_years).index(year)]
            out[name] = array
        return np.asarray(ds["regions"].values).astype(str), out, str(ds.attrs.get("version", ""))


class TestReadLeaf:
    """Tests for the read of one file of a leaf."""

    @pytest.mark.parametrize("years", [list(range(2000, 2010)), [2011, 2012, 2013, 2014], [1990]])
    def test_same_values_as_xarray(self, leaf_file, years):
        """Test that the arrays are those xarray gives, a year the file lacks missing."""
        names = ["rebased", "costs_ub", "clip"]

        regions, values, version = read_leaf(leaf_file, names, years)
        expected = with_xarray(leaf_file, names, years)

        assert regions.tolist() == expected[0].tolist() == REGIONS
        assert version == expected[2] == "made_up.2026-12-19"
        for name in names:
            assert values[name].dtype == np.float32 and values[name].shape == (len(years), 4)
            assert np.array_equal(values[name], expected[1][name], equal_nan=True), name

    def test_missing_values(self, leaf_file):
        """Test that a marked value is missing and an unwritten one stays as the file has it."""
        _, values, _ = read_leaf(leaf_file, ["costs_ub", "clip"], [2001, 2002, 2003, 2013])

        assert np.isnan(values["costs_ub"]).tolist()[0] == [False, True, False, False]
        assert np.isnan(values["costs_ub"][3]).all() and not np.isnan(values["costs_ub"][1:3]).any()
        assert (values["clip"][0] == 1.0).all() and (values["clip"][2] > 1e36).all()

    def test_without_the_labels(self, leaf_file):
        """Test that the values are the same when the region labels are not read."""
        _, with_labels, _ = read_leaf(leaf_file, ["rebased"], [2001, 2002])

        regions, values, version = read_leaf(leaf_file, ["rebased"], [2001, 2002], labels=False)

        assert regions.tolist() == [] and version == "made_up.2026-12-19"
        assert np.array_equal(values["rebased"], with_labels["rebased"])

    def test_variable_must_be_by_year_and_region(self, leaf_file):
        """Test that a variable with another shape is refused."""
        with pytest.raises(ValueError, match="by_age.*not \\(year, region\\)"):
            read_leaf(leaf_file, ["by_age"], [2001])

    def test_file_without_region_labels(self, temp_dir):
        """Test that a file with no region labels gives none, and its values in the file's order."""
        path = temp_dir / "costs.nc4"
        with netCDF4.Dataset(path, "w") as ds:
            ds.createDimension("year", 3)
            ds.createDimension("region", 2)
            ds.createVariable("year", "i4", ("year",))[:] = [2001, 2002, 2003]
            ds.createVariable("costs_ub", "f4", ("year", "region"))[:] = np.arange(6).reshape(3, 2)

        regions, values, version = read_leaf(path, ["costs_ub"], [2002, 2003])

        assert regions.tolist() == [] and version == ""
        assert values["costs_ub"].tolist() == [[2.0, 3.0], [4.0, 5.0]]
