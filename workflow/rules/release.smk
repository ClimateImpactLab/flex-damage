# From the fits to the archive: the parameters folders, the check, the comparison with an earlier
# release, the archive and the record of the run.

PUBLISHED = [
    f"{PLACE}/parameters/{run}/{name}__{kind}" for run in RUNS for name in NAMES for kind in release.KINDS
]
PROVENANCE = [f"{RECORD}/provenance/{run}/{name}.json" for run in RUNS for name in NAMES]
FINALIZE = f"{RECORD}/finalize.json"
CHECK = f"{RECORD}/check.txt"
EARLIER = config.get("compare", {}).get("reference")
COMPARE = [f"{RECORD}/compare.tsv", f"{RECORD}/compare_largest.tsv"] if EARLIER else []
ARCHIVE = [
    f"{PLACE}/release/flexdamage-parameters-v{VERSION}.zip",
    f"{PLACE}/release/flexdamage-parameters-v{VERSION}-constrained.zip",
    f"{PLACE}/release/README.md",
    f"{PLACE}/release/manifest.json",
]
RECORDS = [f"{RECORD}/benchmarks.tsv", f"{RECORD}/versions.json", f"{RECORD}/datasets.tsv"]
if list(RUNS.items()) != [("unconstrained", "none"), ("constrained", "bounds")]:
    raise ValueError("the archive is built from the runs unconstrained (none) and constrained (bounds)")


rule finalize:
    input:
        fits=[fit_of(dataset, run) for run in RUNS for dataset in DATASETS],
    output:
        files=PUBLISHED,
        provenance=PROVENANCE,
        record=FINALIZE,
    log:
        f"{LOGS}/finalize.log",
    benchmark:
        f"{BENCHMARKS}/finalize.tsv"
    threads: cpus("finalize")
    resources:
        mem_mb=ask("finalize", "mem_mb"),
        runtime=ask("finalize", "runtime"),
        slurm_partition=ask("finalize", "partition"),
        qos=ask("finalize", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        place=PLACE,
        provenance=f"{RECORD}/provenance",
    shell:
        script("finalize.py")
        + "--place {params.place:q} --runs "
        + RUN_PRESETS
        + " --provenance {params.provenance:q} --out {output.record:q} {input.fits:q}"


rule check:
    input:
        FINALIZE,
        manifest=MANIFEST,
    output:
        report(CHECK, category="Checks"),
    log:
        f"{LOGS}/check.log",
    benchmark:
        f"{BENCHMARKS}/check.tsv"
    threads: cpus("check")
    resources:
        mem_mb=ask("check", "mem_mb"),
        runtime=ask("check", "runtime"),
        slurm_partition=ask("check", "partition"),
        qos=ask("check", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        place=PLACE,
        version=VERSION,
        names=" ".join(NAMES),
    shell:
        script("check.py")
        + "--place {params.place:q} --version {params.version:q} --runs "
        + RUN_PRESETS
        + " --manifest {input.manifest:q} --out {output:q} {params.names}"


if EARLIER:

    rule compare:
        input:
            FINALIZE,
        output:
            by_dataset=report(COMPARE[0], category="Checks"),
            largest=report(COMPARE[1], category="Checks"),
        log:
            f"{LOGS}/compare.log",
        benchmark:
            f"{BENCHMARKS}/compare.tsv"
        threads: cpus("check")
        resources:
            mem_mb=ask("check", "mem_mb"),
            runtime=ask("check", "runtime"),
            slurm_partition=ask("check", "partition"),
            qos=ask("check", "partition"),
            tries=lambda wildcards, attempt: attempt,
        params:
            place=PLACE,
            earlier=str(Path(EARLIER).absolute()),
            runs=" ".join(RUNS),
            names=" ".join(NAMES),
            tolerances=" ".join(
                f"--{key.replace('_', '-')} {config['compare'][key]}"
                for key in ("gamma", "gamma_se", "parameters")
                if key in config["compare"]
            ),
            strict="--strict" if release.as_flag(config["compare"].get("strict")) else "",
        shell:
            script("compare.py")
            + "--place {params.place:q} --reference {params.earlier:q} --runs {params.runs} "
            "{params.tolerances} {params.strict} --out {output.by_dataset:q} --largest {output.largest:q} "
            "{params.names}"


rule archive:
    input:
        CHECK,
        PUBLISHED,
    output:
        ARCHIVE,
    log:
        f"{LOGS}/archive.log",
    benchmark:
        f"{BENCHMARKS}/archive.tsv"
    threads: cpus("archive")
    resources:
        mem_mb=ask("archive", "mem_mb"),
        runtime=ask("archive", "runtime"),
        slurm_partition=ask("archive", "partition"),
        qos=ask("archive", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        build=REPOSITORY / "scripts" / "zenodo_upload.py",
        place=PLACE,
        version=VERSION,
    shell:
        STEP
        + shlex.quote(PYTHON)
        + " {params.build:q} --build --version {params.version:q} "
        "--input-dir {params.place:q}/parameters/unconstrained "
        "--constrained-dir {params.place:q}/parameters/constrained "
        "--output-dir {params.place:q}/release -v"


rule record:
    input:
        ARCHIVE,
        COMPARE,
        MANIFEST,
    output:
        benchmarks=report(RECORDS[0], category="Record"),
        versions=RECORDS[1],
        datasets=report(RECORDS[2], category="Record"),
    log:
        f"{LOGS}/record.log",
    benchmark:
        f"{BENCHMARKS}/record.tsv"
    threads: cpus("record")
    resources:
        mem_mb=ask("record", "mem_mb"),
        runtime=ask("record", "runtime"),
        slurm_partition=ask("record", "partition"),
        qos=ask("record", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        place=PLACE,
        repository=REPOSITORY,
        configs=CONFIGS,
        # through a function: a text is searched for wildcards, and a store of the config holds {name}
        config=lambda wildcards: json.dumps(config, default=str),
        tools=json.dumps(TOOLS),
    shell:
        script("record.py")
        + "--place {params.place:q} --repository {params.repository:q} --configs {params.configs:q} "
        "--config-json {params.config:q} --tools-json {params.tools:q} --benchmarks {output.benchmarks:q} --versions {output.versions:q} "
        "--datasets {output.datasets:q}"


rule jobs:
    params:
        configs=CONFIGS,
        resources=in_repository(config["resources"]),
        work=WORK,
        runs=" ".join(RUNS),
        selection=" ".join(f"--{key} {' '.join(values)}" for key, values in SELECTION.items() if values),
        compare="--compare" if EARLIER else "",
        made_up="--made-up" if MADE_UP else "",
        out=f"{WORK}/jobs.tsv",
    shell:
        f"{shlex.quote(PYTHON)} {shlex.quote(str(SCRIPTS / 'jobs.py'))} "
        "--configs {params.configs:q} --resources {params.resources:q} --work {params.work:q} "
        "--runs {params.runs} {params.selection} {params.compare} {params.made_up} --out {params.out:q}"


localrules:
    all,
    jobs,
