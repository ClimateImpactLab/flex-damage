#!/usr/bin/env python
"""The data a release wrote and kept, by product: files and size on disk, as du counts them.

    python storage.py --place PLACE --docs DOCS_RELEASE [--work WORK] --out DATA/record/storage.tsv

PLACE is the folder of the release, DOCS_RELEASE the folder of the two archives of the docs (midway.sh writes them
to WORK/release) and WORK the folder the workflow keeps what it does not publish. One row per product: its name,
the files, the bytes on disk (the blocks of each file once, as du counts them, following the links of the input
tables to the files they point to), whether it is kept and where, in words. A product whose folder is not there is
left out.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

COLUMNS = ["product", "files", "bytes", "kept", "where"]


def measure(paths, follow=False):
    """(files, bytes on disk) of the files under the paths, each inode once."""
    seen, files, size = set(), 0, 0
    for root in paths:
        root = Path(root)
        if not root.exists():
            continue
        walk = [root] if root.is_file() else (p for p in root.rglob("*"))
        for p in walk:
            try:
                st = p.stat() if follow else p.lstat()
            except OSError:
                continue
            if not os.path.isfile(p) or (not follow and p.is_symlink()):
                continue
            if (st.st_dev, st.st_ino) in seen:
                continue
            seen.add((st.st_dev, st.st_ino))
            files += 1
            size += st.st_blocks * 512
    return files, size


def products(place, docs, work):
    place = Path(place)
    inputs = place / "inputs"
    draws = sorted(inputs.glob("*/*/ir_draws"))
    tables = [p for p in inputs.rglob("*.parquet") if "ir_draws" not in p.parts]
    out = [
        ("Draws folders", draws, False, "yes", "`inputs/<sector>/<layer>/ir_draws/` in release folder"),
        ("Input tables", tables, True, "yes", "`inputs/`, linked from release 2.0.0 or built by the run"),
        ("Parameter files", [place / "parameters"], False, "yes", "`parameters/<run>/` in release folder"),
        ("Archives", [place / "release"], False, "yes", "`release/` in release folder, and Zenodo"),
        ("Records and logs", [place / "record", place / "logs", place / "benchmarks", place / "jobs.tsv"], False,
         "yes", "`record/`, `logs/`, `benchmarks/` and `jobs.tsv` in release folder"),
        ("Diagnostics archives", sorted(Path(docs).glob("flexdamage-docs-*.zip")), False, "yes",
         "GitHub release assets"),
    ]
    if work:
        w = Path(work)
        where = ("`variants/` and `fits/` in release folder" if w.resolve() == place.resolve()
                 else "work folder of the run")
        out.append(("Fit configs and records", [w / "variants", w / "fits"], False, "yes, on Midway only", where))
    rows = []
    for name, paths, follow, kept, where in out:
        paths = [p for p in paths if Path(p).exists()]
        if not paths:
            continue
        files, size = measure(paths, follow)
        rows.append(dict(product=name, files=files, bytes=size, kept=kept, where=where))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--place", required=True)
    ap.add_argument("--docs", required=True)
    ap.add_argument("--work")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    rows = products(a.place, a.docs, a.work)
    if not rows:
        print(f"nothing measured under {a.place}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(f"{r['product']}: {r['files']} files, {r['bytes'] / 1e9:.2f} GB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
