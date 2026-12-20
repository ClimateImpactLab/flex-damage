#!/usr/bin/env python
"""
Write MANIFEST.json of the inputs of a release from the entries of its tables.

Usage: manifest.py --place DIR --version VERSION --out FILE ENTRY [ENTRY ...]
"""

import argparse
import json
import sys
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Write the manifest of the inputs of a release")
    parser.add_argument("--place", required=True, help="Place of the release")
    parser.add_argument("--version", required=True, help="Version of the release")
    parser.add_argument("--out", required=True, help="Manifest to write")
    parser.add_argument("entries", nargs="+", help="Entries of the input tables")
    args = parser.parse_args()

    files = sorted(
        (json.loads(Path(entry).read_text()) for entry in args.entries), key=lambda e: e["file"]
    )
    manifest = {
        "place": args.place,
        "version": args.version,
        "written": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "files": files,
    }
    Path(args.out).write_text(json.dumps(manifest, indent=1) + "\n")
    kept = sum(1 for entry in files if entry["kept"])
    print(f"{args.out}: {len(files)} tables, {kept} kept, {len(files) - kept} removed after the fits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
