# The datasets of the release, its places, and the request of every job.

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

REPOSITORY = Path(workflow.basedir).parent
SCRIPTS = REPOSITORY / "workflow" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import release
import yaml


def in_repository(path):
    """Return a path of the config, taken from the repository when it is relative."""
    path = Path(path)
    return path if path.is_absolute() else REPOSITORY / path


# The two places. Both are made absolute here, before the work folder becomes the working directory
PLACE = Path(config["place"]).absolute()
WORK = Path(config["work"]).absolute()
VERSION = str(config["version"])
RUNS = dict(config["runs"])
MAIN_RUN = list(RUNS)[0]
CONFIGS = in_repository(config["configs"])
RESOURCES = yaml.safe_load(in_repository(config["resources"]).read_text())

INPUTS = PLACE / "inputs"
LOGS = PLACE / "logs"
BENCHMARKS = PLACE / "benchmarks"
RECORD = PLACE / "record"

ALL_DATASETS = release.read_datasets(CONFIGS)
release.check_twins(ALL_DATASETS)
SELECTION = {
    key: release.as_list(config.get(key))
    for key in ("sectors", "subsectors", "samples", "resolutions", "formats")
}
DATASETS = release.select(ALL_DATASETS, **SELECTION)
if not DATASETS:
    raise ValueError("no dataset of the configs is in the selection asked")
# every dataset, since a fit on draws asks for its fit on means even when the selection leaves it out
BY_KEY = {d["key"]: d for d in ALL_DATASETS}
NAMES = [d["name"] for d in DATASETS]

KEY = release.KEY
FIT = f"{WORK}/fits/{{run}}/{KEY}/fit.json"
VARIANT = f"{WORK}/variants/{{run}}/{KEY}.yaml"


wildcard_constraints:
    run="|".join(RUNS),
    sector="[a-z_]+",
    layer="physical|valued",
    resolution="ir|country",
    sample="means|draws",
    subsector="[a-z0-9_]+",


def dataset_of(wildcards):
    """Return the dataset of the wildcards of a job, or None for a job of the whole release."""
    if not hasattr(wildcards, "subsector"):
        return None
    return BY_KEY[KEY.format(**dict(wildcards))]


def fit_of(dataset, run):
    """Return the record of the fit of a dataset in a run."""
    return FIT.format(run=run, **dataset)


def ask(rule, field):
    """Return the function that gives one field of the request of a job, attempt by attempt."""

    def value(wildcards, attempt=1):
        return release.request(RESOURCES, rule, dataset_of(wildcards), attempt)[field]

    return value


def cpus(rule):
    """Return the function that gives the CPUs of a job."""
    return lambda wildcards: release.request(RESOURCES, rule, dataset_of(wildcards))["cpus"]


# The Python that runs the commands: the one of the config, or the one that runs Snakemake
PYTHON = str(config.get("python") or sys.executable)
def step(workers=False):
    """Return the start of the command of a rule: the job wrapper, told the workers of the rule if it has them."""
    return (
        f"{shlex.quote(PYTHON)} {shlex.quote(str(SCRIPTS / 'step.py'))} "
        "--log {log:q} --attempt {resources.tries} --cpus {threads} "
        + ("--workers {params.workers} " if workers else "")
        + "-- "
    )


STEP = step()


def script(name, workers=False):
    """Return the start of the command of a script of the workflow, run as one step."""
    return step(workers) + f"{shlex.quote(PYTHON)} {shlex.quote(str(SCRIPTS / name))} "


def commit():
    """
    Return the commit of the library: the one the config gives, for a copy
    without git, else the one of the checkout, with a mark when it has changes.
    """
    if config.get("commit"):
        return str(config["commit"])
    try:
        run = lambda *args: subprocess.run(
            ["git", "-C", str(REPOSITORY), *args], capture_output=True, text=True, check=True
        ).stdout.strip()
        if Path(run("rev-parse", "--show-toplevel")).resolve() != REPOSITORY.resolve():
            return ""
        return run("rev-parse", "HEAD") + ("+changes" if run("status", "--porcelain") else "")
    except (OSError, subprocess.CalledProcessError):
        return ""


def tools():
    """Return the versions of what runs the workflow, which may not be the Python of the fits."""
    from importlib import metadata

    found = {"python": sys.version.split()[0]}
    for name in ("snakemake", "snakemake-executor-plugin-slurm"):
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = None
    return found


COMMIT = commit()
TOOLS = tools()
RUN_PRESETS = " ".join(shlex.quote(f"{run}={preset}") for run, preset in RUNS.items())
