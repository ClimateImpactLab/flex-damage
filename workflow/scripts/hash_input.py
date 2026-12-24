#!/usr/bin/env python
"""
Make the manifest entry of one input table of a release.

The entry holds the path of the table under the place, its size, its sha256,
its rows and columns, the datasets that read it and whether it is kept. A
table that is a link says where it points, and when the folder it is linked
from has a MANIFEST.json the sha256 must be the one written there.

For a table fitted on every draw the entry also checks each dataset that
reads it against the same dataset on means: the columns the config reads
are there, and the scenarios with a value are those of the table on means.
A table the workflow built, on every draw or on means, has the record of its
builder (--built): the entry takes from it what the table was built from, and
the sector, the layer and the temperature file must be those of the release.
A table on every draw is not kept, so its entry is what is left of it.

A draws folder has one entry for its files: the sha256 of each, one sha256
of the folder made of them, and what its draws.json says of the leaves, the
regions and the sources. The leaves themselves are not read. Each dataset
that reads the folder is checked against it: its sector, its layer, and the
outcome, the temperature and the cluster its config names.

Usage: hash_input.py --table FILE --path PATH --configs DIR --out FILE
                     [--means FILE ...] [--reference DIR] [--not-kept]
                     [--built FILE] [--climate-sha256 SHA256]
       hash_input.py --folder DIR --path PATH --configs DIR --out FILE
Exit: 0 written, 1 the sha256 differs or a check failed.
"""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release  # noqa: E402


def sha256(path):
    """Return the sha256 of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 23), b""):
            digest.update(block)
    return digest.hexdigest()


def reference_sha256(reference, path):
    """Return the sha256 the manifest of the reference folder gives for a table, or None."""
    manifest = Path(reference) / "MANIFEST.json"
    if not manifest.exists():
        return None
    for entry in json.loads(manifest.read_text()).get("files", []):
        if entry.get("file") == f"inputs/{path}":
            return entry.get("sha256")
    return None


def scenarios(con, table, columns, y):
    """Return the scenarios of a table that have a value of y."""
    names = ", ".join(f'"{c}"' for c in columns)
    rows = con.execute(
        f"SELECT DISTINCT {names} FROM read_parquet(?) WHERE \"{y}\" IS NOT NULL", [str(table)]
    ).fetchall()
    return sorted("_".join(str(value) for value in row) for row in rows)


def check_draws(table, columns, datasets, all_datasets, inputs):
    """Return the problems of a table on draws against the tables on means of its datasets."""
    import duckdb
    import pyarrow.parquet as pq

    con = duckdb.connect()
    problems = []
    for dataset in datasets:
        config = yaml.safe_load(Path(dataset["config"]).read_text())
        mapping = config["data"]["columns"]
        read = [mapping[key] for key in ("y", "temperature", "income", "weight", "region", "year")]
        read += [mapping[key] for key in ("sdev", "cluster") if mapping.get(key)]
        read += mapping.get("scenario_columns") or []
        missing = sorted(set(read) - set(columns))
        if missing:
            problems.append(f"{dataset['name']}: the table lacks {', '.join(missing)}")
            continue
        means = release.twin(dataset, all_datasets)
        means_table = Path(inputs) / means["source"]
        means_config = yaml.safe_load(Path(means["config"]).read_text())
        means_columns = pq.ParquetFile(means_table).schema_arrow.names
        by = list(mapping.get("scenario_columns") or [])
        if "model" in columns and "model" in means_columns and "model" not in by:
            by.append("model")
        if not by:
            continue
        here = scenarios(con, table, by, mapping["y"])
        there = scenarios(con, means_table, by, means_config["data"]["columns"]["y"])
        if here != there:
            apart = sorted(set(here) ^ set(there))
            problems.append(
                f"{dataset['name']}: {len(apart)} scenarios are in one of the table and "
                f"{means['source']} alone, the first {apart[0]}"
            )
    return problems


# What the entry of a draws folder takes from its draws.json
FROM_DRAWS = (
    "outcomes", "units", "years", "store", "leaves", "leaves_used", "leaves_not_used",
    "groups", "regions", "sources", "builder",
)
# What the entry of a table the workflow built takes from the record of its builder
FROM_BUILDER = (
    "target", "outcomes", "units", "years", "store", "leaves", "leaves_used", "leaves_not_used",
    "leaves_without_countries", "scenarios", "regions", "sources", "builder",
)
# What a leaf says of itself: a fit can cluster by one of these, or by what
# the folder says of a region (flexdamage.build.draws.LEAF_KEYS)
LEAF_KEYS = ("batch", "rcp", "gcm", "iam", "ssp")


def folder_entry(folder, path, datasets, climate_sha256=None):
    """
    Return the entry of a draws folder and its problems: those of the datasets
    that read it, and a temperature file it was built from that has not the
    sha256 given.
    """
    import pyarrow.parquet as pq

    folder = Path(folder)
    missing = [name for name in release.DRAWS_FILES if not (folder / name).is_file()]
    if missing:
        return None, [f"{folder} lacks {', '.join(missing)}"]
    draws = json.loads((folder / "draws.json").read_text())
    # A layer valued at prices has its prices in the folder
    names = release.DRAWS_FILES
    if "prices" in (draws.get("sources") or {}):
        if not (folder / release.PRICES_FILE).is_file():
            return None, [f"{folder} lacks {release.PRICES_FILE}"]
        names += (release.PRICES_FILE,)
    files = {
        name: {"bytes": (folder / name).stat().st_size, "sha256": sha256(folder / name)}
        for name in names
    }
    listing = "".join(f"{name} {files[name]['sha256']}\n" for name in names)
    temperatures = pq.read_schema(folder / "temperature.parquet").names
    of_region = [
        name for name in pq.read_schema(folder / "regions.parquet").names
        if name not in ("position", "region")
    ]
    stat = (folder / "draws.json").stat()
    entry = {
        "file": f"inputs/{path}",
        "sector": sorted({d["sector"] for d in datasets}),
        "layer": sorted({d["layer"] for d in datasets}),
        "resolution": sorted({d["resolution"] for d in datasets}),
        "sample": sorted({d["sample"] for d in datasets}),
        "datasets": [d["name"] for d in datasets],
        "kept": True,
        "draws_folder": True,
        "files": files,
        "bytes": sum(file["bytes"] for file in files.values()),
        "modified": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
        "sha256": hashlib.sha256(listing.encode()).hexdigest(),
        "sha256_of": "the names of its files with the sha256 of each, one per line",
        **{key: draws.get(key) for key in FROM_DRAWS},
        "region_columns": of_region,
    }
    problems = []
    built_from = ((draws.get("sources") or {}).get("climate") or {}).get("sha256")
    if climate_sha256 and built_from != climate_sha256:
        problems.append(
            f"the folder was built from a temperature file with sha256 {built_from}, "
            f"not the {climate_sha256} of the release"
        )
    for dataset in datasets:
        if (dataset["sector"], dataset["layer"]) != (draws.get("sector"), draws.get("layer")):
            problems.append(
                f"{dataset['name']}: the folder is of {draws.get('sector')}, {draws.get('layer')}"
            )
            continue
        config = yaml.safe_load(Path(dataset["config"]).read_text())
        mapping = config["data"]["columns"]
        if mapping["y"] not in (draws.get("outcomes") or {}):
            problems.append(f"{dataset['name']}: the folder has no outcome {mapping['y']}")
        temperature = mapping.get("temperature")
        if temperature and temperature not in temperatures:
            problems.append(f"{dataset['name']}: the folder has no temperature {temperature}")
        cluster = mapping.get("cluster")
        if cluster and cluster not in tuple(of_region) + LEAF_KEYS:
            problems.append(f"{dataset['name']}: the folder has no {cluster} to cluster by")
    return entry, problems


def main():
    parser = argparse.ArgumentParser(description="Make the manifest entry of one input table")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--table", help="The table, under the inputs folder")
    source.add_argument("--folder", help="The draws folder, under the inputs folder")
    parser.add_argument("--path", required=True, help="Its path under the inputs folder")
    parser.add_argument("--configs", required=True, help="Folder of the configs")
    parser.add_argument("--out", required=True, help="Entry to write")
    parser.add_argument("--means", nargs="*", default=[], help="Tables on means it is checked against")
    parser.add_argument("--reference", help="Folder the table is linked from")
    parser.add_argument("--not-kept", action="store_true", help="The table is removed after the fits")
    parser.add_argument(
        "--climate-sha256", help="The sha256 of the temperature file a draws folder or a table is built from"
    )
    parser.add_argument("--built", help="Record of the builder, for a table the workflow built")
    args = parser.parse_args()

    if args.folder:
        datasets = [d for d in release.read_datasets(args.configs) if d["source"] == args.path]
        started = time.time()
        entry, problems = folder_entry(args.folder, args.path, datasets, args.climate_sha256)
        if problems:
            print("FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 1
        entry["seconds"] = round(time.time() - started, 1)
        print(
            f"{entry['file']}: {entry['leaves_used']:,} of {entry['leaves']:,} leaves, "
            f"{entry['bytes']:,} bytes, sha256 {entry['sha256']}"
        )
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(entry, indent=1) + "\n")
        return 0

    import pyarrow.parquet as pq

    table = Path(args.table)
    if not table.is_file():
        print(f"FAILED: {table} is not a file", file=sys.stderr)
        return 1
    inputs = str(table)[: -len(args.path)]
    all_datasets = release.read_datasets(args.configs)
    datasets = [d for d in all_datasets if d["source"] == args.path]
    started = time.time()
    parquet = pq.ParquetFile(table)
    stat = table.stat()
    entry = {
        "file": f"inputs/{args.path}",
        "sector": sorted({d["sector"] for d in datasets}),
        "layer": sorted({d["layer"] for d in datasets}),
        "resolution": sorted({d["resolution"] for d in datasets}),
        "sample": sorted({d["sample"] for d in datasets}),
        "datasets": [d["name"] for d in datasets],
        "kept": not args.not_kept,
        "rows": parquet.metadata.num_rows,
        "columns": parquet.schema_arrow.names,
        "bytes": stat.st_size,
        "modified": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
        "sha256": sha256(table),
        "sha256_of": "the bytes of the file",
    }
    problems = []
    if table.is_symlink():
        entry["linked_to"] = os.path.realpath(table)
    if args.reference:
        expected = reference_sha256(args.reference, args.path)
        entry["reference_sha256"] = expected
        if expected is None:
            entry["reference_check"] = "no sha256 in the manifest of the folder it is linked from"
            if not args.not_kept:
                problems.append(f"no sha256 for inputs/{args.path} in {args.reference}/MANIFEST.json")
        elif expected != entry["sha256"]:
            problems.append(f"sha256 {entry['sha256']} is not the {expected} of the reference")
        else:
            entry["reference_check"] = "the sha256 is the one of the folder it is linked from"
    if args.built:
        record = json.loads(Path(args.built).read_text())
        entry["built"] = {key: record.get(key) for key in FROM_BUILDER}
        of_datasets = sorted({(d["sector"], d["layer"]) for d in datasets})
        if of_datasets != [(record.get("sector"), record.get("layer"))]:
            problems.append(f"the table is of {record.get('sector')}, {record.get('layer')}")
        built_from = ((record.get("sources") or {}).get("climate") or {}).get("sha256")
        if args.climate_sha256 and built_from != args.climate_sha256:
            problems.append(
                f"the table was built from a temperature file with sha256 {built_from}, "
                f"not the {args.climate_sha256} of the release"
            )
    if args.means:
        on_draws = [d for d in datasets if d["sample"] == "draws"]
        problems += check_draws(table, entry["columns"], on_draws, all_datasets, inputs)
        entry["checked_against"] = sorted(
            {release.twin(d, all_datasets)["source"] for d in on_draws}
        )
    entry["seconds"] = round(time.time() - started, 1)
    print(f"{entry['file']}: {entry['rows']:,} rows, {entry['bytes']:,} bytes, sha256 {entry['sha256']}")
    if problems:
        print("FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(entry, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
