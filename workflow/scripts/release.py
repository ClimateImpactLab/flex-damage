"""
What a release is: its datasets, read from the configs, and the request of
every job.

The rules of the workflow and its scripts both use this module. Nothing in
it needs Snakemake.
"""

import math
from pathlib import Path

import yaml

# The four files of a fitted dataset
KINDS = ("regional_parameters.csv", "global_results.json", "metadata.json", "README.md")

# The ending of sector.subsector, with the resolution and the sample it names.
# A subsector without ending is fitted by impact region on means.
ENDINGS = (
    ("_country_means", "country", "means"),
    ("_country_draws", "country", "draws"),
    ("_draws", "ir", "draws"),
)

KEY = "{sector}/{layer}/{resolution}_{sample}/{subsector}"

# The files of a draws folder, the input of a config with data.format draws, as
# the builder of the library names them (flexdamage.build.draws.DRAWS_FILES)
DRAWS_FILES = (
    "leaves.parquet",
    "temperature.parquet",
    "economics.parquet",
    "regions.parquet",
    "draws.json",
)
# The table of prices of a draws folder whose layer is valued at prices
PRICES_FILE = "prices.parquet"
# What the builder of a draws folder reads, in the config of a release: the
# four paths every folder needs, and what only some sectors or layers take
BUILD_PATHS = ("store", "climate", "econ", "weights")
BUILD_OPTIONS = ("prices", "years", "absent_as_zero")
LAYERS = ("physical", "valued")
# The ending of the name of a draws folder: the rest is {name} in a store
FOLDER_ENDING = "_ir_draws"
# The ending of the name of a table by country on every draw, likewise
TABLE_ENDING = "_country_draws.parquet"
# The ending of the name of a table on means the workflow builds, by resolution,
# likewise. A table on means with another name is linked from an earlier release
MEANS_ENDINGS = {"ir": "_ir_means.parquet", "country": "_country_means.parquet"}


def split_subsector(subsector, resolution=None):
    """Return the subsector without its ending, the resolution and the sample."""
    found = (subsector, "ir", "means")
    for ending, ending_resolution, sample in ENDINGS:
        if subsector.endswith(ending):
            found = (subsector[: -len(ending)], ending_resolution, sample)
            break
    if resolution and resolution != found[1]:
        raise ValueError(
            f"subsector {subsector} is by {found[1]} and sector.resolution says {resolution}"
        )
    return found


def as_list(value):
    """Return a config value as a list: a list, a text with commas, or nothing."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return list(value)


def as_flag(value):
    """Return a config value as true or false: a boolean, or its text from the command line."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1")
    return bool(value)


def read_datasets(configs_dir):
    """
    Return the datasets of the configs under a folder, sorted by key.

    A dataset is a config that sets sector.layer. Each is a dict with its
    published name, its six wildcards less the run, the path of its config,
    its input, as the config names it under the inputs folder, and whether
    that input is a draws folder and not a table.
    """
    configs_dir = Path(configs_dir)
    datasets, seen = [], {}
    for path in sorted(configs_dir.rglob("*.yaml")):
        if any(part.startswith(".") for part in path.relative_to(configs_dir).parts):
            continue
        config = yaml.safe_load(path.read_text()) or {}
        sector = config.get("sector") or {}
        if not sector.get("layer"):
            continue
        subsector, resolution, sample = split_subsector(
            sector["subsector"], sector.get("resolution")
        )
        name = "__".join([sector["name"], sector["subsector"], sector["layer"]])
        if name in seen:
            raise ValueError(f"{path} and {seen[name]} write the same files ({name})")
        seen[name] = path
        source = str(config["data"]["source"])
        if Path(source).is_absolute():
            raise ValueError(f"{path} names a fixed path as its input: {source}")
        dataset = {
            "name": name,
            "sector": sector["name"],
            "subsector": subsector,
            "layer": sector["layer"],
            "resolution": resolution,
            "sample": sample,
            "config": str(path),
            "source": source,
            "folder": config["data"].get("format") == "draws",
        }
        dataset["format"] = "folder" if dataset["folder"] else "table"
        dataset["key"] = KEY.format(**dataset)
        datasets.append(dataset)
    return sorted(datasets, key=lambda d: d["key"])


def select(datasets, sectors=None, subsectors=None, samples=None, resolutions=None, formats=None):
    """Return the datasets with the values asked of each field, every value when none is asked."""
    asked = {
        "sector": as_list(sectors),
        "subsector": as_list(subsectors),
        "sample": as_list(samples),
        "resolution": as_list(resolutions),
        "format": as_list(formats),
    }
    return [
        d for d in datasets
        if all(not values or d[field] in values for field, values in asked.items())
    ]


def build_values(build, sector, layer):
    """
    Return what the config of a release gives to build a draws folder of a
    sector and a layer.

    A value is read from build.<sector>.<layer>, then from build.<sector>,
    then from build itself, where the values shared by the sectors are.
    Raise ValueError for a key that is neither a value nor a layer.
    """
    build = build or {}
    known = BUILD_PATHS + BUILD_OPTIONS
    of_sector = build.get(sector) or {}
    of_layer = of_sector.get(layer) or {}
    for where, given, more in (
        (f"build.{sector}", of_sector, LAYERS),
        (f"build.{sector}.{layer}", of_layer, ()),
    ):
        unknown = sorted(set(given) - set(known) - set(more))
        if unknown:
            raise ValueError(f"{where} has {', '.join(unknown)}: not among {', '.join(known)}")
    found = {}
    for given in (build, of_sector, of_layer):
        found.update({key: given[key] for key in known if given.get(key) not in (None, "")})
    return found


def draws_folders(datasets, build, climate=None):
    """
    Return the draws folders the datasets read, each with what its builder is
    given: the sector, the layer, and the paths and options the config of the
    release holds for them (build_values).

    climate is the temperature file the user gives, shared by the sectors
    unless build holds another. {name} in a store is the name of the folder
    without its ending, so the sector with one store a crop gives one path.

    Raise ValueError when the datasets of a folder are of two sectors or
    layers, or when the config lacks a path for the folder.
    """
    sources = sorted({d["source"] for d in datasets if d.get("folder")})
    return _to_build(datasets, sources, build, climate, FOLDER_ENDING)


def draws_tables(datasets, build, climate=None):
    """
    Return the tables by country on every draw the datasets read, each with
    what its builder is given, as draws_folders does for the draws folders:
    a table is built from the same store, with the same paths and options.

    Raise ValueError when a table is not named <name>_country_draws.parquet,
    since its name gives {name} in a store, and as draws_folders does.
    """
    sources = sorted({d["source"] for d in datasets if d.get("sample") == "draws" and not d.get("folder")})
    unnamed = [source for source in sources if not source.endswith(TABLE_ENDING)]
    if unnamed:
        raise ValueError(f"{unnamed[0]} is not named <name>{TABLE_ENDING}, so its store cannot be told")
    return _to_build(datasets, sources, build, climate, TABLE_ENDING)


def means_sources(datasets):
    """Return the tables on means the datasets read that the workflow builds, by their name."""
    endings = tuple(MEANS_ENDINGS.values())
    return sorted({
        d["source"] for d in datasets if d.get("sample") == "means" and d["source"].endswith(endings)
    })


def means_tables(datasets, build, climate=None):
    """
    Return the tables on means the workflow builds, each with what its builder
    is given, as draws_tables does, and its resolution: the one by impact
    region is named <name>_ir_means.parquet and the one by country
    <name>_country_means.parquet. A table on means with another name is not
    built: it is linked from the earlier release.

    Raise ValueError when the datasets of a table are not of the resolution
    its name says, and as draws_folders does.
    """
    found = {}
    for resolution, ending in MEANS_ENDINGS.items():
        sources = [source for source in means_sources(datasets) if source.endswith(ending)]
        for source in sources:
            if any(d["resolution"] != resolution for d in datasets if d["source"] == source):
                raise ValueError(
                    f"{source} is named <name>{ending} and a dataset that reads it is not by {resolution}"
                )
        for source, given in _to_build(datasets, sources, build, climate, ending).items():
            found[source] = {**given, "resolution": resolution}
    return found


def _to_build(datasets, sources, build, climate, ending):
    """Return what the builder of each of these inputs is given, by input."""
    build = dict(build or {})
    if climate and not build.get("climate"):
        build["climate"] = climate
    folders = {}
    for source in sources:
        readers = [d for d in datasets if d["source"] == source]
        kinds = sorted({(d["sector"], d["layer"]) for d in readers})
        if len(kinds) != 1:
            raise ValueError(f"the datasets that read {source} are of more than one sector or layer")
        sector, layer = kinds[0]
        given = build_values(build, sector, layer)
        missing = [key for key in BUILD_PATHS if not given.get(key)]
        if missing:
            how = ". The temperature file is given with climate=FILE" if "climate" in missing else ""
            raise ValueError(
                f"the config gives no {', '.join(missing)} to build {source}: build.{sector}{how}"
            )
        name = Path(source).name
        name = name[: -len(ending)] if name.endswith(ending) else name
        given["store"] = str(given["store"]).replace("{name}", name)
        folders[source] = {"sector": sector, "layer": layer, **given}
    return folders


def twin(dataset, datasets):
    """Return the same dataset on means: the one a fit on draws takes its gamma from."""
    for other in datasets:
        if other["sample"] == "means" and all(
            other[k] == dataset[k] for k in ("sector", "subsector", "layer", "resolution")
        ):
            return other
    raise ValueError(f"{dataset['name']} has no dataset on means")


def check_twins(datasets):
    """Raise ValueError unless every dataset on draws has its dataset on means."""
    for dataset in datasets:
        if dataset["sample"] == "draws":
            twin(dataset, datasets)


# -----------------------------------------------------------------------------
# The request of a job
# -----------------------------------------------------------------------------


def _matches(dataset, where):
    """True when a dataset has the values an entry asks, each one value or a list."""
    if not where:
        return True
    if dataset is None:
        return False
    return all(dataset.get(key) in as_list(value) for key, value in where.items())


def base_request(resources, rule, dataset=None):
    """
    Return the CPUs, the memory in GB and the hours a rule asks for a dataset.

    The entries of a rule are read in order and a later entry that matches
    replaces the fields it sets, so the general request comes first.
    """
    entries = resources["rules"][rule]
    if isinstance(entries, dict):
        entries = [entries]
    found = {}
    for entry in entries:
        if _matches(dataset, entry.get("where")):
            found.update({key: value for key, value in entry.items() if key != "where"})
    missing = [key for key in ("cpus", "mem_gb", "hours") if key not in found]
    if missing:
        raise ValueError(f"the request of {rule} lacks {', '.join(missing)}")
    return found


def largest_memory(resources):
    """Return the memory in GB of the largest node a job can ask."""
    return max(partition["mem_gb"] for partition in resources["partitions"].values())


def partition_of(resources, cpus, mem_gb):
    """Return the first partition, in the order of the file, that holds the CPUs and the memory."""
    for name, limits in resources["partitions"].items():
        if cpus <= limits["cpus"] and mem_gb <= limits["mem_gb"]:
            return name
    raise ValueError(f"no partition holds a job of {cpus} CPUs and {mem_gb:g} GB")


def request(resources, rule, dataset=None, attempt=1):
    """
    Return what a job asks on a given attempt: cpus, mem_gb, mem_mb, runtime
    in minutes, partition, whether its memory is at the largest node, and the
    workers it runs, one unless its entry says more.

    The memory grows by the retry factor with each attempt, up to the largest
    node, and the partition is the one of that memory.
    """
    base = base_request(resources, rule, dataset)
    factor = resources.get("retry", {}).get("memory_factor", 1.0)
    limit = largest_memory(resources)
    mem_gb = min(base["mem_gb"] * factor ** (attempt - 1), limit)
    try:
        partition = partition_of(resources, base["cpus"], mem_gb)
    except ValueError as error:
        what = rule if dataset is None else f"{rule} of {dataset['name']}"
        raise ValueError(f"{what}: {error}") from None
    return {
        "cpus": int(base["cpus"]),
        "mem_gb": mem_gb,
        "mem_mb": int(round(mem_gb * 1000)),
        "runtime": int(math.ceil(base["hours"] * 60)),
        "partition": partition,
        "at_limit": mem_gb >= limit,
        "workers": int(base.get("workers", 1)),
    }


def attempts(resources):
    """Return how many times a job is tried."""
    return int(resources.get("retry", {}).get("attempts", 1))


def job_row(resources, rule, dataset=None, run=None):
    """Return the line of the table of the jobs for one job: its request and that of each retry."""
    tries = [request(resources, rule, dataset, n) for n in range(1, attempts(resources) + 1)]
    first = tries[0]
    retries = ", ".join(f"{t['mem_gb']:g} GB on {t['partition']}" for t in tries[1:])
    if first["at_limit"]:
        retries = "no room to grow"
    return {
        "rule": rule,
        "dataset": dataset["name"] if dataset else "",
        "run": run or "",
        "cpus": first["cpus"],
        "workers": first["workers"] if first["workers"] > 1 else "",
        "mem_gb": f"{first['mem_gb']:g}",
        "hours": f"{first['runtime'] / 60:g}",
        "partition": first["partition"],
        "retries": retries,
    }
