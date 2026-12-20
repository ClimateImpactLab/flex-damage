# The inputs of the release: each table linked to the folder it does not change from, or made up
# for the tests, then its manifest entry, then the manifest.
#
# A table fitted on every draw is not kept: it is temp(), so it stays until the fits that read it
# and its entry are done, and after a failure.

SOURCES_KEPT = sorted({d["source"] for d in DATASETS if d["sample"] == "means"})
SOURCES_DRAWS = sorted({d["source"] for d in DATASETS if d["sample"] == "draws"})
SOURCES = SOURCES_KEPT + SOURCES_DRAWS
REFERENCE = config.get("inputs", {}).get("reference")
MADE_UP = release.as_flag(config.get("inputs", {}).get("made_up"))
if not MADE_UP and not REFERENCE:
    raise ValueError("the config gives no inputs: inputs.reference, or inputs.made_up for the tests")

MANIFEST = f"{INPUTS}/MANIFEST.json"
TABLE = f"{INPUTS}/{{path}}"
ENTRY = f"{INPUTS}/.entries/{{path}}.json"


def among(paths):
    """Return the pattern of a wildcard that takes these paths and no other."""
    return "|".join(re.escape(path) for path in paths) or "nothing^"


def means_of(wildcards):
    """Return the tables on means that a table on draws is checked against."""
    twins = {
        release.twin(d, ALL_DATASETS)["source"]
        for d in DATASETS
        if d["source"] == wildcards.path and d["sample"] == "draws"
    }
    return [f"{INPUTS}/{source}" for source in sorted(twins)]


if MADE_UP:

    rule made_up_input:
        output:
            TABLE,
        wildcard_constraints:
            path=among(SOURCES_KEPT),
        log:
            f"{LOGS}/made_up_input/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/made_up_input/{{path}}.tsv"
        threads: cpus("link_input")
        resources:
            mem_mb=ask("link_input", "mem_mb"),
            runtime=ask("link_input", "runtime"),
            slurm_partition=ask("link_input", "partition"),
            qos=ask("link_input", "partition"),
            tries=lambda wildcards, attempt: attempt,
        params:
            configs=CONFIGS,
        shell:
            script("test_inputs.py") + "--configs {params.configs:q} --path {wildcards.path:q} --out {output:q}"

    rule made_up_draws:
        output:
            temp(TABLE),
        wildcard_constraints:
            path=among(SOURCES_DRAWS),
        log:
            f"{LOGS}/made_up_input/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/made_up_input/{{path}}.tsv"
        threads: cpus("link_input")
        resources:
            mem_mb=ask("link_input", "mem_mb"),
            runtime=ask("link_input", "runtime"),
            slurm_partition=ask("link_input", "partition"),
            qos=ask("link_input", "partition"),
            tries=lambda wildcards, attempt: attempt,
        params:
            configs=CONFIGS,
        shell:
            script("test_inputs.py") + "--configs {params.configs:q} --path {wildcards.path:q} --out {output:q}"

else:

    rule link_input:
        input:
            lambda wildcards: f"{Path(REFERENCE).absolute()}/{wildcards.path}",
        output:
            TABLE,
        wildcard_constraints:
            path=among(SOURCES_KEPT),
        log:
            f"{LOGS}/link_input/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/link_input/{{path}}.tsv"
        threads: 1
        resources:
            tries=lambda wildcards, attempt: attempt,
        shell:
            STEP + "ln -sfn {input:q} {output:q}"

    rule link_draws:
        input:
            lambda wildcards: f"{Path(REFERENCE).absolute()}/{wildcards.path}",
        output:
            temp(TABLE),
        wildcard_constraints:
            path=among(SOURCES_DRAWS),
        log:
            f"{LOGS}/link_input/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/link_input/{{path}}.tsv"
        threads: 1
        resources:
            tries=lambda wildcards, attempt: attempt,
        shell:
            STEP + "ln -sfn {input:q} {output:q}"

    localrules:
        link_input,
        link_draws,


rule hash_input:
    input:
        table=TABLE,
        means=means_of,
    output:
        ENTRY,
    wildcard_constraints:
        path=among(SOURCES),
    log:
        f"{LOGS}/hash_input/{{path}}.log",
    benchmark:
        f"{BENCHMARKS}/hash_input/{{path}}.tsv"
    threads: cpus("hash_input")
    resources:
        mem_mb=ask("hash_input", "mem_mb"),
        runtime=ask("hash_input", "runtime"),
        slurm_partition=ask("hash_input", "partition"),
        qos=ask("hash_input", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        configs=CONFIGS,
        means=lambda wildcards, input: ("--means " + " ".join(shlex.quote(m) for m in input.means)) if input.means else "",
        reference=f"--reference {shlex.quote(str(Path(REFERENCE).absolute()))}" if REFERENCE and not MADE_UP else "",
        kept=lambda wildcards: "" if wildcards.path in SOURCES_KEPT else "--not-kept",
    shell:
        script("hash_input.py")
        + "--table {input.table:q} --path {wildcards.path:q} --configs {params.configs:q} --out {output:q} "
        "{params.means} {params.reference} {params.kept}"


rule manifest:
    input:
        expand(ENTRY, path=SOURCES),
    output:
        MANIFEST,
    log:
        f"{LOGS}/manifest.log",
    benchmark:
        f"{BENCHMARKS}/manifest.tsv"
    threads: cpus("manifest")
    resources:
        mem_mb=ask("manifest", "mem_mb"),
        runtime=ask("manifest", "runtime"),
        slurm_partition=ask("manifest", "partition"),
        qos=ask("manifest", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        place=PLACE,
        version=VERSION,
    shell:
        script("manifest.py") + "--place {params.place:q} --version {params.version:q} --out {output:q} {input:q}"
