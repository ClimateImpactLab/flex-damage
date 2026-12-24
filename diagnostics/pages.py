"""Write the Markdown of the diagnostics pages from their templates and the values made with the figures.

A template (templates/*.md) is Markdown with code cells, and blocks that belong to one fit of a dataset:

    <!-- fit ir_draws -->
    ... text and cells shown only when the release has the fit by impact region on every draw ...
    <!-- end ir_draws -->

The fits a page has are in its values file (FITS); the blocks of the others are left out, with their cells.

    ```{python}
    #| label: fig-lead
    #| fig-cap: "@@F_D0@@ Change of the outcome ..."
    FD.lead_map(d, A, "unconstrained", "own", LB);
    ```

render.py runs the cells where the data are and saves, for each page, the figures and a values file: the words
that fill the @@KEY@@ marks and the result of each cell (a figure file, a piece of Markdown, or the reason it is
not available). This script needs only the standard library: it replaces each cell by its result, so a change of
text in a template needs no new run of the figures, only a new cell does.

The appendix of the paper is written from templates/appendix.md with the values of the resources page.
An older release keeps the templates its pages were made with, in templates/v<version>/, and its pages are written
from them as they were (FD_DOCS_VERSION=<version>). A correction found after its release goes in
templates/v<version>/correction.md and is shown under the title of the pages CORRECTED names.

Run (the docs build):  python diagnostics/pages.py --site docs
Reads docs/diagnostics/v<version>/values/*.json, writes docs/diagnostics/v<version>/<page>.md and
docs/paper-appendix.md, which the paper includes.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
VERSION = os.environ.get("FD_DOCS_VERSION", "2.1.0")
REPO = os.environ.get("FD_DOCS_REPO", "ClimateImpactLab/flex-damage")
DATA_ZIP = f"flexdamage-docs-data-v{VERSION}.zip"
FIGURES_ZIP = f"flexdamage-docs-figures-v{VERSION}.zip"
DOIS = {"2.0.0": "10.5281/zenodo.25438335",   # the Zenodo record of each release
        "2.1.0": "10.5281/zenodo.25590450"}
CONCEPT_DOI = "10.5281/zenodo.23048638"        # the concept record, which resolves to the latest version; used
                                               # until the record of a version is added to DOIS
CORRECTED = {   # release: the pages that show its correction.md under their title
    "2.0.0": lambda page: page == "index" or page.startswith("energy-"),
}
APPENDIX_PAGE = "resources"                     # the page whose values fill the appendix of the paper
MARK = re.compile(r"@@([A-Za-z0-9_]+)@@")
FIT_BLOCK = re.compile(r"^[ \t]*<!-- fit (\w+) -->[ \t]*\n(.*?)^[ \t]*<!-- end \1 -->[ \t]*\n", re.M | re.S)
OPT = re.compile(r"^#\|\s*([\w-]+):\s*(.*)$")


def build_values():
    """The marks every page can use, known without the data."""
    return {"VERSION": VERSION, "DOI": DOIS.get(VERSION, CONCEPT_DOI),
            "DATA_ZIP": f"https://github.com/{REPO}/releases/download/v{VERSION}/{DATA_ZIP}"}


NUMBER = {1: "one fit", 2: "two fits", 3: "three fits", 4: "four fits"}
FIT_WORDS = {"ir": "by impact region, on means over Monte Carlo draws",
             "ir_draws": "by impact region on every draw (`_draws`)",
             "country": "by country on means (`_country_means`)",
             "draws": "by country on every draw (`_country_draws`)"}


def fits_text(fits):
    """The opening words of a dataset page about its fits, from the list in its values (FITS)."""
    words = [FIT_WORDS[r] for r in fits.split(",") if r in FIT_WORDS]
    if not words:
        return ""
    if len(words) == 1:
        text = f"This page shows one fit of its outcome, {words[0]}."
    else:
        rest = words[1] if len(words) == 2 else ", ".join(words[1:-1]) + " and " + words[-1]
        text = (f"This page shows {NUMBER[len(words)]} of one outcome. The first is {words[0]}. "
                f"The {'second is' if len(words) == 2 else 'others are'} {rest}.")
    if any(r in ("ir_draws", "draws") for r in fits.split(",")):
        text += (" A fit on every draw keeps gamma and its 19 quantiles from the same dataset fitted on means, so both "
                 "scale damages with income in the same way. The gamma it estimates by itself is saved beside them.")
    return text


def select_fits(text, fits):
    """Keep the blocks of the fits in `fits` (a comma-separated string), without their marks, and leave out the
    others. With no fits given, every block is kept."""
    if fits is None:
        return FIT_BLOCK.sub(lambda m: m.group(2), text)
    have = set(fits.split(","))
    return FIT_BLOCK.sub(lambda m: m.group(2) if m.group(1) in have else "", text)


def split(text):
    """Template text to a list of ("text", str) and ("cell", indent, options, code)."""
    out, buf = [], []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)```\{python\}\s*$", lines[i])
        if not m:
            buf.append(lines[i])
            i += 1
            continue
        indent = m.group(1)
        j = i + 1
        while not re.match(r"^\s*```\s*$", lines[j]):
            j += 1
        body = [l[len(indent):] if l.startswith(indent) else l.lstrip() for l in lines[i + 1:j]]
        opts, code = {}, []
        for l in body:
            o = OPT.match(l)
            if o and not code:
                v = o.group(2).strip()
                opts[o.group(1)] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v
            else:
                code.append(l)
        if "label" not in opts:
            raise ValueError(f"a cell without a label, line {i + 1}")
        out.append(("text", "\n".join(buf)))
        out.append(("cell", indent, opts, "\n".join(code)))
        buf = []
        i = j + 1
    out.append(("text", "\n".join(buf)))
    return out


def fill(text, values, where=""):
    def rep(m):
        if m.group(1) not in values:
            raise KeyError(f"{where}: no value for @@{m.group(1)}@@")
        return str(values[m.group(1)])
    return MARK.sub(rep, text)


def _inline(text):
    """The Markdown of a caption to HTML: bold, italics and code are all captions use."""
    t = html.escape(text, quote=False)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    return t


def _indent(text, indent):
    return "\n".join(indent + l if l.strip() else "" for l in text.split("\n"))


class NotMade(Exception):
    """A cell whose files were not there when the figures were made."""


def cell_markdown(opts, result, values, where, allow_missing=False):
    """The Markdown that replaces one cell. A cell made without its files stops the build, unless this is a local
    preview (allow_missing), which shows a box that names the missing parts in words."""
    if opts.get("include") == "false":
        return None
    if result is None:
        raise KeyError(f"{where}: no result for cell {opts['label']}: run render.py again")
    if result["kind"] == "missing":
        if not allow_missing:
            raise NotMade(f"{where}: cell {opts['label']} was made without {result['reason']}")
        what = "figure" if opts["label"].startswith("fig-") else "table"
        reason = re.sub(r"\s*\([^)]*/[^)]*\)", "", result["reason"])   # never a path, even from an older run
        return f'!!! warning "Not available"\n\n    This {what} was made without {reason}.'

    if result["kind"] == "figure":
        cap = fill(opts.get("fig-cap", ""), values, where)
        cls = " ".join(f"fd-{c[4:]}" if c.startswith("fig-") else c for c in opts.get("classes", "").split())
        return (f'<figure class="fd-figure {cls}" id="{opts["label"]}" markdown="span">\n'
                f'![]({result["file"]}){{ loading=lazy }}\n'
                f"<figcaption>{_inline(cap)}</figcaption>\n</figure>")
    text = result["text"].strip("\n")
    if "tbl-cap" in opts:
        cap = fill(opts["tbl-cap"], values, where)
        text = f'<p class="fd-table-caption" id="{opts["label"]}">{_inline(cap)}</p>\n\n' + text
    return text


def templates_of(version):
    """The templates of a release: its own frozen copy if it has one, else the current ones."""
    frozen = TEMPLATES / f"v{version}"
    return (frozen, True) if frozen.is_dir() else (TEMPLATES, False)


def build_page(template, values, where, allow_missing=False, frozen=False):
    vals = {**values["fill"], **build_values()}
    if vals.get("FITS") and not frozen:
        vals["FITS_TEXT"] = fits_text(vals["FITS"])
    out = []
    for part in split(select_fits(template, values["fill"].get("FITS"))):
        if part[0] == "text":
            out.append(fill(part[1], vals, where))
            continue
        _, indent, opts, _ = part
        md = cell_markdown(opts, values["cells"].get(opts["label"]), vals, where, allow_missing)
        if md is not None:
            out.append("\n" + _indent(md, indent) + "\n")
    text = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--site", required=True, help="the docs folder, where the figures archive was unzipped")
    ap.add_argument("--allow-missing", action="store_true",
                    help="local preview only: show a box for a figure made without its files instead of stopping")
    a = ap.parse_args(argv)
    pages = Path(a.site) / "diagnostics" / f"v{VERSION}"
    files = sorted(f for f in (pages / "values").glob("*.json") if not f.name.startswith("._"))
    if not files:
        print(f"no values in {pages / 'values'}: unzip {FIGURES_ZIP} into {a.site} first", file=sys.stderr)
        return 2
    templates, frozen = templates_of(VERSION)
    bad = []
    for f in files:
        values = json.loads(f.read_text())
        template = (templates / values["template"]).read_text()
        try:
            md = build_page(template, values, f.stem, a.allow_missing, frozen)
        except NotMade as e:
            bad.append(str(e))
            continue
        correction = templates / "correction.md"
        if frozen and correction.exists() and CORRECTED.get(VERSION, lambda page: False)(f.stem):
            title, _, rest = md.partition("\n")
            md = f"{title}\n\n{correction.read_text().strip()}\n{rest}"
        (pages / f"{f.stem}.md").write_text(md)
        print("page", f.stem)
    # The appendix of the paper, from the values of the page that holds its cells
    appendix = TEMPLATES / "appendix.md"
    source = pages / "values" / f"{APPENDIX_PAGE}.json"
    if appendix.exists() and source.exists() and not frozen:
        try:
            md = build_page(appendix.read_text(), json.loads(source.read_text()), "appendix", a.allow_missing)
            (Path(a.site) / "paper-appendix.md").write_text(md)
            print("appendix of the paper")
        except NotMade as e:
            bad.append(str(e))
    for b in bad:
        print("STOP", b, file=sys.stderr)
    if bad:
        print(f"{len(bad)} pages have figures made without their files: make the figures again", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
