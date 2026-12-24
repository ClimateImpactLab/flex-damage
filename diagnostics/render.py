"""Make the figures of the docs: the diagnostics pages of a release and the figures of the methodology page.

Run where the data are (the release, the extract tables, the geometry), after extract.py:

    python render.py --data DATA --out OUT [--jobs N] [page ...]

DATA is laid out as paths.py says. For each page it runs the code cells of its template (templates/*.md), saves
each figure as SVG and the result of every cell in a values file, then writes the page with pages.py so it can be
read at once. OUT/site is what the docs build unzips into docs/; OUT/data/interactive holds the interactive
figures, which go in the data archive. With page names, only those pages. Exit 1 if a cell failed or a part was
missing, after every page is written; the docs build then refuses those pages (pages.py), so a release is made
only from a run with no problem.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _setup(data, out):
    os.environ["FD_DOCS_DATA"] = str(Path(data).resolve())
    os.environ["FD_DOCS_OUT"] = str(Path(out).resolve())
    os.environ.setdefault("MPLBACKEND", "Agg")
    sys.path.insert(0, str(HERE))


def save_svg(fig, path):
    """SVG with no date or tool in it, ASCII only, one font, markers at an axis limit whole. The maps are rasters
    inside it, at 150 dpi."""
    import figstyle as fs

    fs.whole_markers(fig)
    fig.savefig(path, format="svg", dpi=150, bbox_inches="tight", pad_inches=0.03,
                metadata={"Creator": None, "Date": None, "Format": None, "Type": None})

    text = fs.one_font(path.read_text(encoding="utf-8"))
    path.write_bytes(text.encode("ascii", "xmlcharrefreplace"))


def run_page(name, template_name, fills, figdir, rel):
    """Run the cells of one page. Returns (values, problems)."""
    import matplotlib.pyplot as plt

    import pages
    import sitedata as sd

    template = pages.select_fits((HERE / "templates" / template_name).read_text(), fills["fill"].get("FITS"))
    marks = {**fills["fill"], **pages.build_values()}
    figdir.mkdir(parents=True, exist_ok=True)
    ns, cells, problems = {"__name__": f"page_{name}"}, {}, []
    for part in pages.split(template):
        if part[0] != "cell":
            continue
        _, _, opts, code = part
        label = opts["label"]
        plt.close("all")
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                exec(compile(pages.fill(code, marks, f"{name}:{label}"), f"<{name}:{label}>", "exec"), ns)
        except sd.Missing as e:
            cells[label] = {"kind": "missing", "reason": e.what}   # words only: a page never shows a path
            problems.append(f"{name}:{label}: missing {e}")
            continue
        except Exception as e:
            if opts.get("include") == "false":   # the setup of the page: nothing else can run
                raise
            cells[label] = {"kind": "missing", "reason": f"the figure failed ({type(e).__name__})"}
            problems.append(f"{name}:{label}: {type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}")
            continue
        if opts.get("include") == "false":
            continue
        if label.startswith("fig-"):
            if not plt.get_fignums():
                cells[label] = {"kind": "missing", "reason": "the cell drew no figure"}
                problems.append(f"{name}:{label}: no figure")
                continue
            path = figdir / f"{label}.svg"
            save_svg(plt.gcf(), path)
            cells[label] = {"kind": "figure", "file": f"{rel}/{label}.svg"}
        else:
            cells[label] = {"kind": "text", "text": buf.getvalue()}
    plt.close("all")
    # a figure the page no longer makes is not left behind for the archive
    made = {Path(c["file"]).name for c in cells.values() if c.get("kind") == "figure"}
    for old in figdir.glob("*.svg"):
        if old.name not in made:
            old.unlink()
    return {"template": template_name, **fills, "cells": cells}, problems


def fits_of(slug):
    """The fits of a dataset page that the release has, in the order of the page."""
    import sitedata as sd

    d = sd.Dataset(slug)
    return [r for r in sd.RESOLUTIONS if d.present(r)]


def dataset_fills(slug):
    import pagecontext as pc
    from datasets import BY_SLUG

    spec = BY_SLUG[slug]
    fits = fits_of(slug)
    fill = {"SLUG": slug, "TITLE": spec.title, "DESCRIPTION": spec.description, "UNIT": spec.unit,
            "DISPLAY": spec.display_unit, "CLASS": spec.unit_class, "BOUND": spec.bound_text, "LAYER": spec.layer,
            "SCALE_NOTE": (f"The files hold {spec.unit}; figures show {spec.display_unit}." if spec.scale != 1
                           else f"Figures show {spec.display_unit}."),
            "FITS": ",".join(fits)}
    for k, v in pc.findings(slug).items():
        fill["F_" + k] = v
    return {"fill": fill}


def one(task):
    kind, name = task
    import paths

    t0 = time.time()
    try:
        if kind == "dataset":
            fills = dataset_fills(name)
            template = "dataset.md"
        else:
            fills = {"fill": {}}
            template = "resources.md" if name == "resources" else "overview.md"
        values, problems = run_page(name, template, fills, paths.PAGES / "figures" / name, f"figures/{name}")
    except Exception as e:
        return name, [f"{name}: the page failed: {type(e).__name__}: {e}\n{traceback.format_exc(limit=6)}"], 0.0
    vdir = paths.PAGES / "values"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / f"{name}.json").write_text(json.dumps(values, indent=1, ensure_ascii=True))
    import pages

    (paths.PAGES / f"{name}.md").write_text(pages.build_page((HERE / "templates" / template).read_text(), values, name,
                                                             allow_missing=True))
    return name, problems, time.time() - t0


def guide():
    import paths
    import figures_guide

    figures_guide.OUT = paths.SITE / "figures" / "methodology"
    figures_guide.main()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=int(os.environ.get("SLURM_CPUS_PER_TASK", "1")))
    ap.add_argument("pages", nargs="*", help="dataset slugs, index for the overview, resources for the resources of "
                                             "the run, guide for the methodology")
    ap.add_argument("--skip", nargs="*", default=[], help="pages to leave out of a run of all pages")
    a = ap.parse_args(argv)
    _setup(a.data, a.out)
    from datasets import SPECS

    names = [n for n in (a.pages or ["guide", "index", "resources"] + [s.slug for s in SPECS]) if n not in a.skip]
    if "guide" in names:
        guide()
        print("figures of the methodology page", flush=True)
    tasks = [("overview" if n in ("index", "resources") else "dataset", n) for n in names if n != "guide"]
    problems = []
    # A fit is in the release when a dataset page has it; a page without it is a problem, not a smaller page
    fits = {s.slug: set(fits_of(s.slug)) for s in SPECS}
    release_fits = set().union(*fits.values())
    print("fits of the release: " + ", ".join(r for r in ("ir", "ir_draws", "country", "draws") if r in release_fits),
          flush=True)
    for slug, have in fits.items():
        for r in sorted(release_fits - have):
            problems.append(f"{slug}: the release has fits {r} for other pages, not for this one")
    if a.jobs > 1 and len(tasks) > 1:
        import multiprocessing as mp

        # one page per process: the data a page reads are cached, and the cache must not grow from page to page
        with mp.get_context("spawn").Pool(a.jobs, initializer=_setup, initargs=(a.data, a.out),
                                          maxtasksperchild=1) as pool:
            results = pool.imap_unordered(one, tasks)
            for name, probs, secs in results:
                print(f"page {name}: {secs:.0f} s, {len(probs)} problems", flush=True)
                problems += probs
    else:
        for t in tasks:
            name, probs, secs = one(t)
            print(f"page {name}: {secs:.0f} s, {len(probs)} problems", flush=True)
            problems += probs
    for p in problems:
        print("PROBLEM", p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
