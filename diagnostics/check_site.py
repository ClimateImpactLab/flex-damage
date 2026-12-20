"""Stop the docs build if the built site shows a local path or a "Not available" box.

Run after mkdocs build:  python diagnostics/check_site.py site
Reads every text file of the site (HTML, JSON, JavaScript, CSS, SVG, XML) and fails, listing the files, if one
holds one of PATHS (as written) or WORDS (in any case), outside the images and the icon stylesheet embedded in it,
or the box of a figure made without its files.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PATHS = ["/private/", "/tmp/", "/Users/"]          # matched as written
WORDS = ["scratchpad", "claude"]                   # matched in any case
DATA = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=]+")   # images inside SVG and HTML are not text
ICONS = re.compile(r"\.bi-[\w-]+::before\s*\{[^}]*\}")      # the icon names of Bootstrap Icons, embedded by Quarto
BOX = "Not available"
TEXT = {".html", ".json", ".js", ".css", ".svg", ".xml", ".txt", ".md", ".qmd"}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    site = Path(argv[0] if argv else "site")
    if not site.is_dir():
        print(f"no site at {site}", file=sys.stderr)
        return 2
    hits = []
    for p in sorted(site.rglob("*")):
        if not p.is_file() or p.suffix not in TEXT or p.name.startswith("._"):
            continue
        text = ICONS.sub("", DATA.sub("", p.read_text(encoding="utf-8", errors="replace")))
        low = text.lower()
        hits += [f"{p.relative_to(site)}: {s}" for s in PATHS if s in text]
        hits += [f"{p.relative_to(site)}: {s}" for s in WORDS if s in low]
        if p.suffix == ".html" and BOX in text:
            hits.append(f"{p.relative_to(site)}: a {BOX} box")
    for h in hits:
        print("STOP", h, file=sys.stderr)
    if hits:
        return 1
    print(f"{site}: no local path, no {BOX} box")
    return 0


if __name__ == "__main__":
    sys.exit(main())
