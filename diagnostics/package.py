"""Pack the two archives of the docs from the output of extract.py and render.py.

  flexdamage-docs-figures-v<version>.zip   what the docs build unzips into docs/: the figures of the diagnostics
                                           pages and of the methodology page, and the values that fill the pages
  flexdamage-docs-data-v<version>.zip      the extract tables of both runs with their manifests, and the interactive
                                           figures, the resources of every fit from Slurm and the gamma fitted
                                           on each source of the deviation, under flexdamage-docs-data-v<version>/

Run:  python package.py --out OUT --extract EXTRACT --dest DEST
Writes both zips and SHA256SUMS to DEST, with the files in a fixed order and a fixed date, so the same files give
the same archives.
"""
import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

import pages
import paths

DATE = (2026, 1, 1, 0, 0, 0)
README = """Data behind the diagnostics pages of flexdamage release {v}

extract/<run>/<dataset>__context_2050_ssp2.parquet   population and GDP per person by region, 2050, SSP2
extract/<run>/<dataset>__fit_2080_2099.parquet       emulator and projection by region and scenario, 2080 to 2099
extract/<run>/<dataset>__global_means.parquet        population-weighted means by year and scenario
extract/<run>/<dataset>__residual_bins.parquet       projection minus emulator by bin of 0.25 C of warming
extract/<run>/<dataset>__rows_selected.parquet       the rows of the best and worst fitting regions
extract/<run>/extract_manifest.json                  inputs read, rows, checksums
resources.tsv                                        launch, time, core hours and peak memory of each Slurm job
fits.csv                                             launch, Slurm job, time, core hours and peak memory of each fit
storage.tsv                                          files and size on disk of each product of the run
gamma_parts.tsv, gamma_shares.tsv                    gamma of seven datasets fitted on every draw and on each
                                                     source of the deviation, and how often each source is larger
interactive/*.html                                   the interactive versions of the figures marked so on the pages

The interactive figures read their maps from the GeoJSON files beside them, which a browser allows only from a
web server: in this folder run  python -m http.server  and open http://localhost:8000/interactive/ .
The parameters themselves are in the parameter archives of the release on Zenodo, not here: https://doi.org/{doi}
is the record of every version, where the version of this release is listed.
"""


def add_tree(z, root, prefix, keep=lambda p: True):
    n = 0
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.name.startswith("._") and keep(p):
            info = zipfile.ZipInfo(f"{prefix}{p.relative_to(root).as_posix()}", DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, p.read_bytes())
            n += 1
    return n


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="the output folder of render.py")
    ap.add_argument("--extract", required=True, help="the output folder of extract.py")
    ap.add_argument("--dest", required=True)
    a = ap.parse_args(argv)
    out, ext, dest = Path(a.out), Path(a.extract), Path(a.dest)
    dest.mkdir(parents=True, exist_ok=True)
    v = paths.VERSION
    fig = dest / f"flexdamage-docs-figures-v{v}.zip"
    with zipfile.ZipFile(fig, "w") as z:   # the pages are written again by the docs build from the values
        n = add_tree(z, out / "site", "", keep=lambda p: p.suffix != ".md")
    print(f"{fig.name}: {n} files, {fig.stat().st_size / 1e6:.1f} MB")
    data = dest / f"flexdamage-docs-data-v{v}.zip"
    top = f"flexdamage-docs-data-v{v}/"
    with zipfile.ZipFile(data, "w") as z:
        info = zipfile.ZipInfo(top + "README.txt", DATE)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, README.format(v=v, doi=pages.DOIS.get(v, pages.CONCEPT_DOI)))
        n = add_tree(z, ext, top + "extract/", keep=lambda p: p.suffix in (".parquet", ".json"))
        tables = [paths.DATA / "record" / "resources.tsv", out / "data" / "fits.csv",
                  paths.DATA / "record" / "storage.tsv", paths.HERE / "gamma_parts.tsv",
                  paths.HERE / "gamma_shares.tsv"]
        for p in tables:
            if p.exists():
                info = zipfile.ZipInfo(top + p.name, DATE)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                z.writestr(info, p.read_bytes())
                n += 1
        n += add_tree(z, out / "data" / "interactive", top + "interactive/")
    print(f"{data.name}: {n + 1} files, {data.stat().st_size / 1e6:.1f} MB")
    (dest / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in (fig, data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
