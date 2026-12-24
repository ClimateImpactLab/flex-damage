"""Test of the blocks of one fit in a template (pages.select_fits) and of a page built without a fit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pages  # noqa: E402

TEMPLATE = """# Page

<!-- fit ir_draws -->
## On every draw

    <!-- fit draws -->
    countries
    <!-- end draws -->
<!-- end ir_draws -->
=== "Impact regions"

    text

<!-- fit draws -->
=== "Countries, every draw"

    ```{python}
    #| label: fig-x
    print(1)
    ```

<!-- end draws -->
end
"""


def test_select():
    kept = pages.select_fits(TEMPLATE, "ir,ir_draws")
    assert "## On every draw" in kept and "Countries, every draw" not in kept and "fig-x" not in kept
    assert "<!-- fit" not in kept.replace("    <!-- fit draws -->", "")
    none = pages.select_fits(TEMPLATE, "ir")
    assert "every draw" not in none and none.startswith("# Page") and none.rstrip().endswith("end")
    assert pages.select_fits(TEMPLATE, None).count("fig-x") == 1


def test_build_page_without_a_fit():
    values = {"fill": {"FITS": "ir"}, "cells": {}}
    md = pages.build_page(TEMPLATE, values, "test")
    assert "fig-x" not in md and "Not available" not in md
