"""Test of resources.py: the attempts in the logs of the workflow, the sacct lines of their jobs and the rows."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import resources  # noqa: E402

LINES = [
    "65631479|COMPLETED|1150|64|73600|09:41:20.500|",
    "65631479.batch|COMPLETED|1150|64|73600|09:40:00|135000.50M",
    "65631479.extern|COMPLETED|1150|64|73600|00:00:00.001|0.10M",
    "65631478|OUT_OF_MEMORY|300|64|19200|02:00:00|",
    "65631478.batch|OUT_OF_MEMORY|300|64|19200|02:00:00|240G",
    "65631480|CANCELLED by 123|20|8|160|1-02:03:04|",
    "65631480.batch|CANCELLED|20|8|160|00:00:05|2G",
]
HEAD = "== attempt {a}, 2026-12-22T01:00:00, node midway3-0430, job {j}, partition cil, 64 CPUs, memory {m} MB\n"


def test_parse():
    jobs = resources.parse(LINES)
    a, b = jobs["65631479"], jobs["65631480"]
    assert a["state"] == "COMPLETED" and a["elapsed_s"] == 1150 and a["cpus"] == 64
    assert abs(a["core_hours"] - 73600 / 3600) < 1e-9
    assert abs(a["cpu_hours_used"] - (9 * 3600 + 41 * 60 + 20.5) / 3600) < 1e-9
    assert abs(a["peak_mb"] - 135000.5) < 1e-9
    assert b["state"] == "CANCELLED" and abs(b["peak_mb"] - 2048) < 1e-9
    assert abs(b["cpu_hours_used"] - (86400 + 2 * 3600 + 3 * 60 + 4) / 3600) < 1e-9


def test_logs(tmp_path):
    fit = tmp_path / "fit" / "unconstrained" / "labor" / "physical" / "ir_draws" / "combined.log"
    fit.parent.mkdir(parents=True)
    fit.write_text(HEAD.format(a=1, j="65631478", m="163840") + "== killed with signal 9\n"
                   + HEAD.format(a=2, j="65631479", m="245760") + "done\n")
    build = tmp_path / "build_draws" / "labor" / "physical" / "ir_draws" / "labor_ir_draws.log"
    build.parent.mkdir(parents=True)
    build.write_text(HEAD.format(a=1, j="65631480", m="16000"))
    local = tmp_path / "manifest.log"
    local.write_text(HEAD.format(a=1, j="none", m="not"))
    found = resources.attempts(tmp_path)
    assert len(found) == 3   # the attempt outside Slurm is left out
    rows, unknown = resources.rows(found, resources.parse(LINES))
    assert not unknown
    fits = [r for r in rows if r["rule"] == "fit"]
    assert [r["attempt"] for r in fits] == [1, 2] and {r["spec"] for r in fits} == {"ir_draws"}
    assert fits[0]["name"] == "labor__combined_draws__physical" and fits[0]["slug"] == "labor-combined-physical"
    assert fits[0]["state"] == "OUT_OF_MEMORY" and fits[0]["peak_rss_gb"] == 240.0 and fits[1]["mem_gb"] == 240.0
    b = next(r for r in rows if r["rule"] == "build_draws")
    assert b["spec"] == "build" and b["sector"] == "labor" and b["name"] == "labor/physical/ir_draws/labor_ir_draws"
    rows, unknown = resources.rows(found + [{**found[0], "job_id": "1"}], resources.parse(LINES))
    assert len(unknown) == 1 and "job 1" in unknown[0]


def test_describe():
    d = resources.describe(Path("fit/constrained/mortality/valued/country_means/allcause.log"))
    assert d == ("fit", "country_means", "constrained", "mortality__allcause_country_means__valued",
                 "mortality-allcause-valued", "mortality")
    assert resources.describe(Path("check.log"))[:2] == ("check", "check")


def test_launches():
    log = {"rule": "check", "spec": "check", "run": "", "name": "", "slug": "", "sector": "", "attempt": 1,
           "time": "2026-12-22T20:10:00", "job_id": "65761300", "partition": "caslake", "cpus": 2, "mem_gb": 7.8}
    launch = resources.parse_launch([
        "65751721|run-a|rule_check_wildcards_|caslake|2|8000M",
        "65751923|run-a|rule_check_wildcards_|caslake|2|12000M",
        "65761300|run-b|rule_check_wildcards_|caslake|2|8000M",
        "65761301|run-b|rule_archive_wildcards_|caslake|4|16000Mn",
    ])
    assert launch["65751923"]["mem_gb"] == 11.7 and launch["65761300"]["launch"] == "run-b"
    assert launch["65761301"]["mem_gb"] == 15.6
    every, orphans = resources.complete([log], launch)
    assert [r["attempt"] for r in every] == [1, 2, 3] and every[1]["job_id"] == "65751923"
    assert [r["launch"] for r in every] == ["run-a", "run-a", "run-b"]
    assert orphans == ["65761301 rule_archive_wildcards_"]
    more = resources.planned([{"rule": "archive", "dataset": "", "run": "", "cpus": "4", "partition": "caslake"},
                              {"rule": "fit", "dataset": "x", "run": "unconstrained"}])
    both, orphans = resources.complete([log], launch, more)
    assert not orphans and both[-1]["rule"] == "archive" and both[-1]["launch"] == "run-b"
    assert both[-1]["job_id"] == "65761301" and both[-1]["attempt"] == 1 and both[-1]["name"] == ""
    hours = {("check", "", ""): "1"}
    table, unknown = resources.rows(every, {}, hours)
    assert len(unknown) == 3 and not table
    assert resources.describe(Path("build_country_draws/energy/physical/country_draws/x.parquet.log"))[:2] == \
        ("build_country_draws", "build_country")


def test_benchmarks(tmp_path):
    b = tmp_path / "benchmarks.tsv"
    b.write_text("rule\tmax_rss\tmax_pss\tresources\n"
                 "fit\t1512000\t143000.5\t{'tmpdir': '/scratch/local/jobs/65631479', 'mem_mb': 240000}\n"
                 "check\t300\tNA\t{'tmpdir': '/scratch/local/jobs/65631480'}\n")
    pss = resources.read_benchmarks(b)
    assert pss == {"65631479": 143000.5}
    found = [{"rule": "fit", "spec": "ir_draws", "run": "unconstrained", "name": "x", "slug": "x", "sector": "x",
              "attempt": 1, "job_id": "65631479", "partition": "cil", "cpus": 64, "mem_gb": 234.4}]
    table, _ = resources.rows(found, resources.parse(LINES), {}, pss)
    assert table[0]["peak_gb"] == round(143000.5 / 1024, 2) and table[0]["peak_from"] == "pss"
    assert table[0]["peak_rss_gb"] == round(135000.5 / 1024, 2)
