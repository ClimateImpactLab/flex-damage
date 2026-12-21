#!/usr/bin/env python
"""
Build one draws folder of a release: the input of the datasets fitted by
impact region on every draw.

It calls the builder of the library of this checkout for a sector and a
layer, which lists the leaves of the projection store and writes the folder:
the leaves, their temperature, income and population, the regions and the
entry draws.json, and the prices when the layer is valued at prices. The rows
of the leaves are not copied: a fit reads them from the store. Then it checks
that the folder holds the files the workflow names as the outputs of the job.

With --climate-sha256 the temperature file must have that sha256: the folder
is not built from another file.

Usage: build_draws.py --sector SECTOR --layer LAYER --store DIR --climate FILE
                      --econ PATH --weights DIR --out DIR [--cpus N]
                      [--years FIRST LAST] [--absent-as-zero] [--prices FILE]
                      [--climate-sha256 SHA256]
Exit: 0 written, 1 the temperature file is another, the builder failed or a
      file is missing.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
# The library of the checkout this script belongs to
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import release  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Build one draws folder of a release")
    parser.add_argument("--sector", required=True, help="Sector of the folder")
    parser.add_argument("--layer", required=True, help="Layer of the folder")
    parser.add_argument("--store", required=True, help="Projection store of the sector")
    parser.add_argument("--climate", required=True, help="Temperature file")
    parser.add_argument("--econ", required=True, help="Income store")
    parser.add_argument("--weights", required=True, help="Folder of the weights of the climate models")
    parser.add_argument("--out", required=True, help="Folder to write")
    parser.add_argument("--cpus", type=int, default=1, help="CPUs of the job")
    parser.add_argument("--years", type=int, nargs=2, help="First and last year, those of the builder when not given")
    parser.add_argument("--absent-as-zero", action="store_true", help="Passed to the builder")
    parser.add_argument("--prices", help="Prices file, for a layer valued at prices")
    parser.add_argument("--climate-sha256", help="The sha256 the temperature file must have")
    args = parser.parse_args()

    import flexdamage
    from flexdamage.build import draws

    written = (tuple(draws.DRAWS_FILES), draws.PRICES_FILE)
    named = (release.DRAWS_FILES, release.PRICES_FILE)
    if written != named:
        print(f"FAILED: the builder writes {written} and the workflow names {named}", file=sys.stderr)
        return 1
    if args.climate_sha256:
        if not Path(args.climate).is_file():
            print(f"FAILED: the temperature file {args.climate} is not a file", file=sys.stderr)
            return 1
        found = draws.sha256_of(args.climate)
        if found != args.climate_sha256:
            print(
                f"FAILED: the temperature file {args.climate} has sha256 {found}, "
                f"not the {args.climate_sha256} of the release",
                file=sys.stderr,
            )
            return 1
    command = [
        args.sector, "--layer", args.layer, "--target", "ir-draws", "--store", args.store,
        "--climate", args.climate, "--econ", args.econ, "--weights", args.weights,
        "--out", args.out, "--workers", str(args.cpus),
    ]
    if args.years:
        command += ["--years", str(args.years[0]), str(args.years[1])]
    if args.absent_as_zero:
        command.append("--absent-as-zero")
    if args.prices:
        command += ["--prices", args.prices]
    print(f"library: {Path(flexdamage.__file__).parent}, version {flexdamage.__version__}")
    print("flexdamage-build " + " ".join(command))
    sys.stdout.flush()
    code = draws.main(command)
    if code:
        return 1

    out = Path(args.out)
    expected = release.DRAWS_FILES + ((release.PRICES_FILE,) if args.prices else ())
    missing = [name for name in expected if not (out / name).is_file()]
    if missing:
        print(f"FAILED: not written in {out}: {', '.join(missing)}", file=sys.stderr)
        return 1
    entry = json.loads((out / "draws.json").read_text())
    print(
        f"DONE {out}: {entry['leaves_used']:,} of {entry['leaves']:,} leaves in "
        f"{entry['groups']:,} groups, {entry['regions']:,} regions"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        import traceback

        traceback.print_exc()
        sys.exit(1)
