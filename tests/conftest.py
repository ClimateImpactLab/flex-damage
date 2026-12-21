"""
Test fixtures for FlexDamage v3.

Creates synthetic data with KNOWN true parameters for validation.
Tests should verify recovered parameters are within 2 SE of truth.
"""

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

# True parameters for synthetic data
TRUE_GAMMA = 0.3
TRUE_PARAMS = {
    "REG_A": {"intercept": 0.010, "alpha": -0.050, "beta": 0.005},
    "REG_B": {"intercept": -0.005, "alpha": 0.100, "beta": -0.010},
    "REG_C": {"intercept": 0.0, "alpha": 0.0, "beta": 0.0},
}


@pytest.fixture
def synthetic_data() -> pd.DataFrame:
    """
    Create synthetic dataset with known parameters.

    Model: y = (intercept + alpha*T + beta*T²) * exp(gamma * log_income) + noise

    Includes:
    - Both positive and negative y values
    - scenario column (rcp + ssp)
    - sdev column (some NULL)
    """
    np.random.seed(42)

    rows = []

    for region, params in TRUE_PARAMS.items():
        intercept = params["intercept"]
        alpha = params["alpha"]
        beta = params["beta"]

        for year in range(2020, 2060):
            for rcp in ["rcp45", "rcp85"]:
                for ssp in ["SSP2", "SSP3"]:
                    # Generate covariates
                    T = np.random.uniform(-2, 6)
                    log_income = np.random.uniform(8, 12)
                    population = np.random.uniform(1e5, 1e7)

                    # Generate outcome
                    y_norm = intercept + alpha * T + beta * T**2
                    y = y_norm * np.exp(TRUE_GAMMA * log_income)
                    y += np.random.normal(0, 0.05)

                    rows.append({
                        "region": region,
                        "year": year,
                        "log_yield_impact": y,
                        "temperature_anomaly": T,
                        "gdppc": np.exp(log_income),
                        "pop": population,
                        "rcp": rcp,
                        "ssp": ssp,
                        "sdev": (
                            np.random.uniform(0.0001, 0.001)
                            if np.random.random() < 0.5
                            else None
                        ),
                    })

    return pd.DataFrame(rows)


@pytest.fixture
def temp_dir():
    """Provide a temporary directory that's cleaned up after tests."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def synthetic_csv(synthetic_data, temp_dir) -> Path:
    """Write synthetic data to CSV and return path."""
    path = temp_dir / "synthetic.csv"
    synthetic_data.to_csv(path, index=False)
    return path


@pytest.fixture
def test_config(synthetic_csv, temp_dir) -> dict:
    """Create test configuration dict."""
    return {
        "run": {
            "name": "test_run",
            "description": "Test with synthetic data",
        },
        "sector": {
            "name": "test",
            "subsector": "synthetic",
            "units": "physical",
            "adaptation": "na",
        },
        "data": {
            "source": str(synthetic_csv),
            "format": "csv",
            "columns": {
                "y": "log_yield_impact",
                "temperature": "temperature_anomaly",
                "income": "gdppc",
                "weight": "pop",
                "region": "region",
                "year": "year",
                "sdev": "sdev",
                "scenario_columns": ["rcp", "ssp"],
            },
            "income_is_log": False,
        },
        "estimation": {
            "formula": "alpha * T + beta * T**2",
            "gamma": {
                "method": "fixed_effects",
                "temperature_bins": 0.5,
                "cluster_se": True,
                "include_sign_in_fe": True,
                "n_quantiles": 5,
                "trim_percentile": 0.0,
            },
            "regional": {
                "min_observations": 10,
                "ridge_lambda": 1e-8,
            },
            "constraints": [],
        },
        "output": {
            "results_dir": str(temp_dir),
            "parameters_dir": str(temp_dir),
        },
        "execution": {
            "workers": 1,
            "memory_limit_gb": 8.0,
        },
    }


@pytest.fixture
def test_config_path(test_config, temp_dir) -> Path:
    """Write test config to YAML and return path."""
    path = temp_dir / "config.yaml"
    with open(path, "w") as f:
        yaml.dump(test_config, f)
    return path


@pytest.fixture
def duckdb_connection():
    """Create a DuckDB connection for testing."""
    import duckdb
    con = duckdb.connect()
    yield con
    con.close()


def draws_data(seed=7, regions=30, years=12, scenarios=3, models=4, batches=4):
    """
    Rows laid out like draws: income by region, year and scenario, temperature by climate
    model and year, an outcome per batch. Both signs, zeros, weights over two orders of
    magnitude, three regions with one row each, and columns to cluster by.
    """
    rng = np.random.default_rng(seed)
    reg, yr, sc, gcm, _ = (a.ravel() for a in np.meshgrid(
        np.arange(regions), np.arange(years), np.arange(scenarios), np.arange(models),
        np.arange(batches), indexing="ij"))
    span = np.arange(years)
    log_income = (9 + rng.normal(0, 0.8, regions)[:, None, None] + 0.02 * span[None, :, None]
                  + 0.05 * np.arange(scenarios)[None, None, :] * span[None, :, None] / years
                  + rng.normal(0, 0.002, (regions, years, scenarios)))
    temperature = (0.2 + 0.08 * span[None, :] * (1 + 0.15 * np.arange(models)[:, None])
                   + rng.normal(0, 0.05, (models, years)))
    pop = np.exp(rng.normal(10, 1, (regions, years, scenarios)))
    x, T = log_income[reg, yr, sc], temperature[gcm, yr]
    outcome = np.exp(-0.6 * x + 0.4 * T + rng.normal(0, 1, len(reg)))
    outcome *= np.where(rng.random(len(reg)) < 0.3, -1, 1)
    outcome[rng.random(len(reg)) < 0.02] = 0.0
    data = pd.DataFrame({
        "region": [f"R{i:02d}" for i in reg],
        "year": 2020 + yr,
        "outcome": outcome,
        "temperature": T,
        "gdppc": np.exp(x),
        "pop": pop[reg, yr, sc],
        "rcp": [f"S{i}" for i in sc],
        "by_region": [f"C{i // 4}" for i in reg],
        "by_year": [f"P{i // 3}" for i in yr],
        "by_cell": [f"M{i % 3}_{j % 2}" for i, j in zip(reg, yr)],
    })
    alone = pd.DataFrame({
        "region": ["R90", "R91", "R92"],
        "year": [2021, 2022, 2023],
        "outcome": [0.3, -0.2, 0.5],
        "temperature": [0.4, 0.6, 0.9],
        "gdppc": np.exp([9.1, 8.7, 9.9]),
        "pop": [1e4, 2e4, 3e4],
        "rcp": ["S0"] * 3,
        "by_region": ["C99"] * 3,
        "by_year": ["P0"] * 3,
        "by_cell": ["M0_0"] * 3,
    })
    return pd.concat([data, alone], ignore_index=True)


@pytest.fixture
def draws_config(test_config, temp_dir) -> dict:
    """Config of the gamma fit on the rows of draws_data, in logs with a trim of 5 percent."""
    path = temp_dir / "draws.csv"
    draws_data().to_csv(path, index=False)
    test_config["data"]["source"] = str(path)
    test_config["data"]["columns"] = {
        "y": "outcome",
        "temperature": "temperature",
        "income": "gdppc",
        "weight": "pop",
        "region": "region",
        "year": "year",
        "scenario_columns": ["rcp"],
    }
    test_config["estimation"]["gamma"].update(dependent="log_abs", trim_percentile=0.05)
    return test_config


STORE_YEARS = (2010, 2021)
STORE_REGIONS = ["AAA.1", "AAA.2", "AAA.3", "BBB.1", "BBB.2.x", "CCC"]
LABOR_FILES = [
    "uninteracted_main_model.nc4",
    "uninteracted_main_model-histclim.nc4",
    "uninteracted_main_model-wage-levels.nc4",
    "uninteracted_main_model-histclim-wage-levels.nc4",
]
LABOR_VARIABLES = ["rebased", "highriskimpacts", "lowriskimpacts"]
MORTALITY_FILES = [
    "Agespec_interaction_response-combined.nc4",
    "Agespec_interaction_response-combined-histclim.nc4",
    "Agespec_interaction_response-combined-costs.nc4",
]
COSTS_END_EARLY = ("batch1", "rcp45", "CCSM4", "high", "SSP2")
COSTS_UNLABELLED = ("batch0", "rcp85", "CCSM4", "low", "SSP3")
# The rows of an aggregated file: the countries among the world, a region and a group
AGGREGATED_ROWS = ["", "AAA", "AAA.1", "BBB", "FUNDX", "CCC"]
MORTALITY_NO_AGGREGATED = ("batch0", "rcp85", "inmcm4", "high", "SSP2")
MORTALITY_AGGREGATED_ENDS_EARLY = ("batch1", "rcp85", "CCSM4", "low", "SSP2")
CROP_FILES = ["corn-160221.nc4", "corn-160221-histclim.nc4"]
CROP_LACKS_FILE = ("batch1", "rcp85", "inmcm4", "low", "SSP3")
CROP_ENDS_EARLY = ("batch1", "rcp45", "CCSM4", "high", "SSP2")
AGVAL_FILE = "disaggregated_damages.nc4"
AGVAL_DIMS = ("gcm", "model", "rcp", "ssp", "batch", "variable", "region", "year",
              "demand_topcode", "Es_Ed")
AGVAL_GROUPS = ["G1", "G1", "G2", "G2", "G2", "G3"]
AGVAL_LACKS_FILE = ("batch1", "rcp85", "inmcm4", "low", "SSP3")
AGVAL_ENDS_EARLY = ("batch1", "rcp45", "CCSM4", "high", "SSP2")
AGVAL_OTHER_LAYOUT = ("batch0", "rcp45", "inmcm4", "low", "SSP2")
ENERGY_TREES = {"electricity": "electricity-global", "non_electricity": "other_energy-global"}
ENERGY_FILES = {
    "electricity": ["FD_FGLS_inter_OTHERIND_electricity_TINV_clim.nc4",
                    "FD_FGLS_inter_OTHERIND_electricity_TINV_clim-histclim.nc4"],
    "non_electricity": ["FD_FGLS_inter_OTHERIND_other_energy_TINV_clim.nc4",
                        "FD_FGLS_inter_OTHERIND_other_energy_TINV_clim-histclim.nc4"],
}
ENERGY_LACKS_FILE = ("rcp45", "MIROC5", "high", "SSP2")
ENERGY_ENDS_EARLY = ("rcp45", "MIROC5", "low", "SSP2")
ENERGY_ONE_TREE = ("rcp45", "MIROC5", "low", "SSP3")
ENERGY_OTHER_SCENARIO = ("rcp45", "CCSM4", "high", "SSP4")
VALUED_DIMS = ("gcm", "batch", "ssp", "rcp", "model", "year", "region", "scaling", "valuation")
VALUED_VARIABLES = ["monetized_deaths", "monetized_histclim_deaths", "monetized_costs"]


def write_leaf_file(path, variables, years, regions, rng, scale=1.0, labels=True):
    """Write a file laid out like one of a leaf: variables by year and region, a year per chunk."""
    import netCDF4

    with netCDF4.Dataset(path, "w") as ds:
        ds.version = "made_up.2026-12-19"
        ds.createDimension("year", len(years))
        ds.createDimension("region", len(regions))
        ds.createVariable("year", "i4", ("year",))[:] = list(years)
        if labels:
            names = ds.createVariable("regions", str, ("region",))
            for k, region in enumerate(regions):
                names[k] = region
        for name in variables:
            variable = ds.createVariable(name, "f4", ("year", "region"), chunksizes=(1, len(regions)))
            variable[:] = (scale * rng.normal(0, 1, (len(years), len(regions)))).astype("float32")


@pytest.fixture
def projection_store(temp_dir) -> dict:
    """
    A labor projection store with its temperature file, income store and weights tables.

    Two batches, two rcps, three climate models of which one is a surrogate, two growth
    models, two ssps: 48 leaves of six regions in three countries, with files from 2008 to
    2021. One more leaf has a climate model with no temperature series, one leaf lacks a
    file, and one has a file that ends in 2019.
    """
    pytest.importorskip("netCDF4")
    xr = pytest.importorskip("xarray")
    pytest.importorskip("zarr")
    rng = np.random.default_rng(12)
    root = temp_dir / "inputs"
    store = root / "store"
    file_years = range(2008, 2022)
    leaves = [
        (batch, rcp, gcm, iam, ssp)
        for batch in ("batch0", "batch1")
        for rcp in ("rcp45", "rcp85")
        for gcm in ("CCSM4", "inmcm4", "surrogate_GFDL-CM3_89")
        for iam in ("high", "low")
        for ssp in ("SSP2", "SSP3")
    ] + [("batch0", "rcp45", "MIROC5", "high", "SSP2")]
    for leaf in leaves:
        folder = store.joinpath(*leaf)
        folder.mkdir(parents=True)
        for name in LABOR_FILES:
            years = file_years
            if leaf == ("batch1", "rcp85", "inmcm4", "low", "SSP3") and name == LABOR_FILES[1]:
                continue
            if leaf == ("batch1", "rcp45", "CCSM4", "high", "SSP2") and name == LABOR_FILES[0]:
                years = range(2008, 2020)
            scale = 1e6 if "wage" in name else 1.0
            write_leaf_file(folder / name, LABOR_VARIABLES, years, STORE_REGIONS, rng, scale)

    rows = []
    for rcp, hot in [("rcp45", "pattern27"), ("rcp85", "pattern28")]:
        for k, gcm in enumerate(["CCSM4", "inmcm4", hot]):
            for year in range(1999, 2022):
                anomaly = 0.3 * (k + 1) + (0.03 if rcp == "rcp45" else 0.05) * (year - 1999)
                rows.append({"year": year, "anomaly": anomaly + 0.01 * rng.normal(),
                             "gcm": gcm, "scenario": rcp})
    climate = root / "climate.csv"
    pd.DataFrame(rows).to_csv(climate, index=False)

    weights = root / "weights"
    weights.mkdir()
    for rcp, hot in [("rcp45", "pattern27_89.000*"), ("rcp85", "pattern28_89.000*")]:
        lines = ["quantile\tmodel\tweight", f"0.1\t{hot}\t0.1", "0.4\tccsm4\t0.5",
                 "0.6\tinmcm4*\t0.3"]
        table = weights / f"{rcp}_2090_SMME_edited_for_April_2016.tsv"
        table.write_bytes(("\r".join(lines) + "\r").encode())

    coords = {
        "ssp": ["SSP2", "SSP3"],
        "region": ["AAA.1", "AAA.2", "AAA.3", "BBB.1", "BBB.2.x", "ZZZ.1"],
        "model": ["IIASA GDP", "OECD Env-Growth"],
        "year": list(range(2010, 2022)),
    }
    dims = ("ssp", "region", "model", "year")
    shape = tuple(len(coords[name]) for name in dims)
    econ = root / "econ.zarr"
    xr.Dataset(
        {"gdppc": (dims, rng.uniform(1e3, 5e4, shape).astype("float32")),
         "pop": (dims, rng.uniform(1e4, 1e7, shape).astype("float32"))},
        coords=coords,
    ).to_zarr(econ)
    return {"store": store, "climate": climate, "econ": econ, "weights": weights,
            "leaves": leaves}


@pytest.fixture
def mortality_store(projection_store) -> dict:
    """
    A mortality projection store beside the temperature file, income store and weights tables.

    The 48 leaves of the labor store with the three files of mortality: one has a costs file
    without region labels, one a costs file that ends in 2020. Two more leaves: one of a
    scenario the fits do not use, and one of a batch without costs files.

    Each leaf also has the three aggregated files, which hold three countries among other
    rows, but one leaf that has none. The aggregated costs of the leaf whose costs end in
    2020 end there too, and one leaf has an aggregated projection that ends in 2020.
    """
    rng = np.random.default_rng(15)
    store = projection_store["store"].parent / "mortality"
    leaves = [leaf for leaf in projection_store["leaves"] if leaf[2] != "MIROC5"] + [
        ("batch0", "rcp45", "CCSM4", "high", "SSP5"),
        ("batch15", "rcp85", "inmcm4", "low", "SSP3"),
    ]
    for leaf in leaves:
        folder = store.joinpath(*leaf)
        folder.mkdir(parents=True)
        for name in MORTALITY_FILES:
            costs = name.endswith("-costs.nc4")
            if costs and leaf[0] == "batch15":
                continue
            years = range(2008, 2021) if costs and leaf == COSTS_END_EARLY else range(2008, 2022)
            write_leaf_file(
                folder / name, ["costs_lb", "costs_ub"] if costs else ["rebased"], years,
                STORE_REGIONS, rng, scale=1.0 if costs else 1e-4,
                labels=not (costs and leaf == COSTS_UNLABELLED),
            )
    for leaf in leaves:
        if leaf == MORTALITY_NO_AGGREGATED or leaf[0] == "batch15":
            continue
        for name in MORTALITY_FILES:
            costs = name.endswith("-costs.nc4")
            ends_early = (costs and leaf == COSTS_END_EARLY) or (
                name == MORTALITY_FILES[0] and leaf == MORTALITY_AGGREGATED_ENDS_EARLY
            )
            write_leaf_file(
                store.joinpath(*leaf) / name.replace(".nc4", "-aggregated.nc4"),
                ["costs_lb", "costs_ub"] if costs else ["rebased"],
                range(2008, 2021) if ends_early else range(2008, 2022),
                AGGREGATED_ROWS, rng, scale=1.0 if costs else 1e-4,
            )
    return {**projection_store, "store": store, "leaves": leaves}


@pytest.fixture
def mortality_valued_store(projection_store) -> dict:
    """
    The valued stores of mortality beside the temperature file, income store and weights tables.

    Two stores of format 2, one per batch, on the nine dimensions of the real ones and in
    several chunks: four climate models, two ssps, two rcps, the growth models under the
    names of the income store, two scalings and two valuations. MIROC5 holds no value
    under rcp45, as a climate model of the other scenario does in the real stores, and has
    no temperature series under rcp85.
    """
    xr = pytest.importorskip("xarray")
    pytest.importorskip("zarr")
    rng = np.random.default_rng(21)
    folder = projection_store["store"].parent / "mortality_valued"
    folder.mkdir()
    coords = {
        "gcm": ["CCSM4", "inmcm4", "surrogate_GFDL-CM3_89", "MIROC5"],
        "batch": [0],
        "ssp": ["SSP2", "SSP3"],
        "rcp": ["rcp45", "rcp85"],
        "model": ["IIASA GDP", "OECD Env-Growth"],
        "year": list(range(2010, 2022)),
        "region": STORE_REGIONS,
        "scaling": ["epa_scaled", "epa_row"],
        "valuation": ["vsl", "vly"],
    }
    shape = tuple(len(coords[name]) for name in VALUED_DIMS)
    chunks = (2, 1, 1, 1, 1, 5, 4, 1, 1)
    for number in (0, 1):
        variables = {}
        for name in VALUED_VARIABLES:
            values = rng.normal(0, 1e8, shape)
            values[3, :, :, 0] = np.nan
            variables[name] = (VALUED_DIMS, values, {"units": "2019 USD"})
        labels = {
            name: np.asarray(values, dtype="int64" if name in ("year", "batch") else object)
            for name, values in {**coords, "batch": [number]}.items()
        }
        xr.Dataset(variables, coords=labels).to_zarr(
            folder / f"mortality_damages_batch{number}.zarr", mode="w", consolidated=True,
            zarr_format=2, encoding={name: {"chunks": chunks} for name in VALUED_VARIABLES},
        )
    return {**projection_store, "store": folder}


@pytest.fixture
def crop_store(projection_store) -> dict:
    """
    The projection tree of a crop beside the temperature file, income store and weights tables.

    48 leaves of two files named after the crop and the number of its run; the first leaf
    has the pair aggregated by the projection beside them. Under rcp85 the tree has CanESM2
    in place of the surrogate and no ACCESS1-0, which the weights table lists with the
    weight of CanESM2 and without the surrogate. One leaf lacks its historical file and one
    has a file that ends in 2019.
    """
    rng = np.random.default_rng(31)
    store = projection_store["store"].parent / "corn-2025_1pct_winsorization" / "montecarlo"
    models = {
        "rcp45": ("CCSM4", "inmcm4", "surrogate_GFDL-CM3_89"),
        "rcp85": ("CCSM4", "inmcm4", "CanESM2"),
    }
    leaves = [
        (batch, rcp, gcm, iam, ssp)
        for batch in ("batch0", "batch1")
        for rcp in ("rcp45", "rcp85")
        for gcm in models[rcp]
        for iam in ("high", "low")
        for ssp in ("SSP2", "SSP3")
    ]
    for leaf in leaves:
        folder = store.joinpath(*leaf)
        folder.mkdir(parents=True)
        names = list(CROP_FILES)
        if leaf == leaves[0]:
            names += ["corn-160221-aggregated.nc4", "corn-160221-histclim-aggregated.nc4"]
        for name in names:
            if leaf == CROP_LACKS_FILE and name == CROP_FILES[1]:
                continue
            ends_early = leaf == CROP_ENDS_EARLY and name == CROP_FILES[0]
            years = range(2008, 2020) if ends_early else range(2008, 2022)
            write_leaf_file(folder / name, ["rebased"], years, STORE_REGIONS, rng, scale=0.1)

    climate_models_of_agriculture(projection_store, rng)
    return {**projection_store, "store": store, "leaves": leaves}


def climate_models_of_agriculture(projection_store, rng):
    """Give CanESM2 a temperature series under rcp85, and list it and ACCESS1-0 in its table."""
    climate = pd.read_csv(projection_store["climate"])
    rows = [
        {"year": year, "anomaly": 0.6 + 0.04 * (year - 1999) + 0.01 * rng.normal(),
         "gcm": "CanESM2", "scenario": "rcp85"}
        for year in range(1999, 2022)
    ]
    pd.concat([climate, pd.DataFrame(rows)], ignore_index=True).to_csv(
        projection_store["climate"], index=False
    )
    table = projection_store["weights"] / "rcp85_2090_SMME_edited_for_April_2016.tsv"
    listed = table.read_bytes().replace(b"0.1\tpattern28_89.000*\t0.1\r", b"")
    table.write_bytes(listed + b"0.2\taccess1-0\t0.03\r0.3\tcanesm2\t0.03\r")


def write_valuation_file(path, years, regions, groups, rng, two=()):
    """
    Write a file laid out like one of the valuation: a total by region and year in 64 bits.

    The dimensions named in two hold two values in place of one.
    """
    import netCDF4

    with netCDF4.Dataset(path, "w") as ds:
        ds.commit = "made_up"
        dims = AGVAL_DIMS
        for name in dims:
            size = {"region": len(regions), "year": len(years)}.get(name, 2 if name in two else 1)
            ds.createDimension(name, size)
            if name == "year":
                ds.createVariable(name, "i8", (name,))[:] = list(years)
            else:
                labels = ds.createVariable(name, str, (name,))
                names = regions if name == "region" else [f"{name}_{k}" for k in range(size)]
                for k, label in enumerate(names):
                    labels[k] = label
        of_region = ds.createVariable("trading_group", str, ("region",))
        for k, group in enumerate(groups):
            of_region[k] = group
        variable = ds.createVariable("wc_no_reallocation", "f8", dims, fill_value=np.nan)
        shape = tuple(len(ds.dimensions[name]) for name in dims)
        values = rng.normal(-1e7, 3e7, shape)
        # The last region has no value, and one cell of the first is missing
        values[tuple(-1 if name == "region" else slice(None) for name in dims)] = np.nan
        values[tuple(1 if name == "year" else 0 for name in dims)] = np.nan
        variable[:] = values


@pytest.fixture
def valuation_store(projection_store) -> dict:
    """
    The valuation tree of agriculture beside the temperature file, income store and weights tables.

    72 leaves of one file: the climate models of the crop tree, and SSP4 beside SSP2 and
    SSP3. One leaf lacks its file, one has a file that ends in 2019, and one holds two
    values on a dimension that is neither the region nor the year.
    """
    rng = np.random.default_rng(41)
    store = projection_store["store"].parent / "agval" / "main_spec" / "montecarlo"
    models = {
        "rcp45": ("CCSM4", "inmcm4", "surrogate_GFDL-CM3_89"),
        "rcp85": ("CCSM4", "inmcm4", "CanESM2"),
    }
    leaves = [
        (batch, rcp, gcm, iam, ssp)
        for batch in ("batch0", "batch1")
        for rcp in ("rcp45", "rcp85")
        for gcm in models[rcp]
        for iam in ("high", "low")
        for ssp in ("SSP2", "SSP3", "SSP4")
    ]
    for leaf in leaves:
        folder = store.joinpath(*leaf)
        folder.mkdir(parents=True)
        if leaf == AGVAL_LACKS_FILE:
            continue
        years = range(2000, 2020) if leaf == AGVAL_ENDS_EARLY else range(2000, 2022)
        two = ("variable",) if leaf == AGVAL_OTHER_LAYOUT else ()
        write_valuation_file(folder / AGVAL_FILE, years, STORE_REGIONS, AGVAL_GROUPS, rng, two)
    climate_models_of_agriculture(projection_store, rng)
    return {**projection_store, "store": store, "leaves": leaves}


@pytest.fixture
def energy_store(projection_store) -> dict:
    """
    The median runs of energy beside the temperature file, income store and weights tables.

    A tree per fuel with one run, median, in place of the batches, and 24 members: one per
    scenario, climate model, growth model and ssp. Four more members are not used: one of
    SSP4, and three of MIROC5, which has no weight: one lacks a file, one has a file that
    ends in 2019, and one is in the tree of other energy alone. A tree of another run lies
    beside the two. The prices file has a price for AAA and ZZZ and none for BBB and CCC.
    """
    rng = np.random.default_rng(51)
    store = projection_store["store"].parent / "energy" / "median"
    members = [
        (rcp, gcm, iam, ssp)
        for rcp in ("rcp45", "rcp85")
        for gcm in ("CCSM4", "inmcm4", "surrogate_GFDL-CM3_89")
        for iam in ("high", "low")
        for ssp in ("SSP2", "SSP3")
    ] + [ENERGY_OTHER_SCENARIO, ENERGY_LACKS_FILE, ENERGY_ENDS_EARLY, ENERGY_ONE_TREE]
    for member in members:
        for fuel, tree in ENERGY_TREES.items():
            if member == ENERGY_ONE_TREE and fuel == "electricity":
                continue
            folder = store.joinpath(tree, "median", *member)
            folder.mkdir(parents=True)
            for k, name in enumerate(ENERGY_FILES[fuel]):
                if member == ENERGY_LACKS_FILE and fuel == "non_electricity" and k == 1:
                    continue
                ends_early = member == ENERGY_ENDS_EARLY and fuel == "electricity" and k == 0
                years = range(2008, 2020) if ends_early else range(2008, 2022)
                write_leaf_file(folder / name, ["rebased"], years, STORE_REGIONS, rng, scale=300.0)
    store.joinpath("glocal-electricity-2026", "median", "rcp45", "CCSM4", "high", "SSP2").mkdir(
        parents=True
    )

    rows = [
        {"country": country, "year": year,
         "other_energycompile_price": 0.03 * (1 + 0.2 * k) * 1.014 ** (year - 2010),
         "electricitycompile_price": 0.06 * (1 + 0.1 * k) * 1.014 ** (year - 2010),
         "electricitycompile_peakprice": 0.3 * 1.014 ** (year - 2010)}
        for k, country in enumerate(["AAA", "ZZZ"])
        for year in range(2010, 2024)
    ]
    prices = store.parent / "prices.dta"
    pd.DataFrame(rows).astype({"year": "int16"}).to_stata(prices, write_index=False)
    return {**projection_store, "store": store, "members": members, "prices": prices}
