"""Where the diagnostics read and write. Set by render.py from its arguments, or by the environment.

FD_DOCS_DATA, the data folder, laid out as
    parameters/<run>/<base>__{regional_parameters.csv,global_results.json,metadata.json}   (the release)
    extract/<run>/<base>__<table>.parquet                                                  (written by extract.py)
    geometry/ir/new_shapefile.shp, geometry/country/country_shapefile.shp
    record/resources.tsv                                                                   (written by resources.py)
FD_DOCS_OUT, the output folder: site/ (what the docs build unzips into docs/) and data/ (the second archive).
"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("FD_DOCS_DATA", "data"))
OUT = Path(os.environ.get("FD_DOCS_OUT", "out"))
VERSION = os.environ.get("FD_DOCS_VERSION", "2.1.0")
SITE = OUT / "site"                                    # unzipped into docs/ by the docs build
PAGES = SITE / "diagnostics" / f"v{VERSION}"           # values and figures of the diagnostics pages
DATA_OUT = OUT / "data"                                # the data archive: extract tables, interactive figures
