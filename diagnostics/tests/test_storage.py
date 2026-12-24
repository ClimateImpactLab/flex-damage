"""Test of storage.py on a made-up release folder: files by product, links followed for the input tables."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import storage  # noqa: E402


def test_products(tmp_path):
    place, docs, other = tmp_path / "place", tmp_path / "docs", tmp_path / "v2.0.0"
    (place / "inputs" / "labor" / "physical" / "ir_draws" / "labor_ir_draws").mkdir(parents=True)
    (place / "inputs" / "labor" / "physical" / "ir_draws" / "labor_ir_draws" / "leaves.parquet").write_bytes(b"x" * 5000)
    (other / "ir").mkdir(parents=True)
    (other / "ir" / "t.parquet").write_bytes(b"y" * 9000)
    (place / "inputs" / "labor" / "physical" / "ir").mkdir(parents=True)
    (place / "inputs" / "labor" / "physical" / "ir" / "t.parquet").symlink_to(other / "ir" / "t.parquet")
    (place / "parameters" / "unconstrained").mkdir(parents=True)
    (place / "parameters" / "unconstrained" / "a.csv").write_bytes(b"z" * 100)
    docs.mkdir()
    (docs / "flexdamage-docs-figures-v2.1.0.zip").write_bytes(b"w" * 10)
    rows = {r["product"]: r for r in storage.products(place, docs, None)}
    assert set(rows) == {"Draws folders", "Input tables", "Parameter files", "Diagnostics archives"}
    assert rows["Input tables"]["files"] == 1 and rows["Input tables"]["bytes"] >= 9000
    assert rows["Draws folders"]["files"] == 1 and rows["Draws folders"]["bytes"] >= 5000
