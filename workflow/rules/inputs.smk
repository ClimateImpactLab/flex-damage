# The inputs of the release: each table linked to the folder it does not change from, or made up
# for the tests, then its manifest entry, then the manifest.
#
# A table fitted on every draw is not kept: it is temp(), so it stays until the fits that read it
# and its entry are done, and after a failure. It is by country, and built from the projection store
# of its sector, as the draws folders are: the earlier release did not keep its own. The record of
# its builder is kept beside its entry, and the entry says from it what the table was built from.
#
# A table on means named <name>_ir_means.parquet or <name>_country_means.parquet is not linked:
# it is built from the projection store of its sector as well, and kept, with the record of its
# builder beside its entry.
#
# A draws folder, the input of the fits by impact region on every draw, is built from the
# projection store of its sector. It is kept: it lists the leaves and does not hold their rows.
# A layer valued at prices also writes its prices there, which the entry of the folder lists.

SOURCES_KEPT = sorted({d["source"] for d in DATASETS if d["sample"] == "means"})
SOURCES_DRAWS = sorted({d["source"] for d in DATASETS if d["sample"] == "draws" and not d["folder"]})
SOURCES = SOURCES_KEPT + SOURCES_DRAWS
FOLDERS = release.draws_folders(DATASETS, config.get("build"), config.get("climate"))
# The sha256 the temperature file of a draws folder must have, when the config gives one
CLIMATE_SHA256 = (
    "--climate-sha256 " + shlex.quote(str(config["climate_sha256"])) if config.get("climate_sha256") else ""
)
REFERENCE = config.get("inputs", {}).get("reference")
MADE_UP = release.as_flag(config.get("inputs", {}).get("made_up"))
if not MADE_UP and not REFERENCE:
    raise ValueError("the config gives no inputs: inputs.reference, or inputs.made_up for the tests")
TABLES = {} if MADE_UP else release.draws_tables(DATASETS, config.get("build"), config.get("climate"))
# The tables on means that are built and not linked, and every table the workflow builds
MEANS = {} if MADE_UP else release.means_tables(DATASETS, config.get("build"), config.get("climate"))
SOURCES_LINKED = [source for source in SOURCES_KEPT if source not in MEANS]
BUILT_TABLES = {**TABLES, **MEANS}

MANIFEST = f"{INPUTS}/MANIFEST.json"
TABLE = f"{INPUTS}/{{path}}"
FOLDER = [f"{INPUTS}/{{path}}/{name}" for name in release.DRAWS_FILES]
ENTRY = f"{INPUTS}/.entries/{{path}}.json"
BUILT = f"{INPUTS}/.entries/{{path}}.built.json"


def input_of(dataset):
    """Return the files a fit of a dataset reads: its table, or the files of its draws folder."""
    if dataset["folder"]:
        return [name.format(path=dataset["source"]) for name in FOLDER]
    return [TABLE.format(path=dataset["source"])]


def among(paths):
    """Return the pattern of a wildcard that takes these paths and no other."""
    return "|".join(re.escape(path) for path in paths) or "nothing^"


def build_options(found):
    """Return the options of the builder that the config gives an input, as the command takes them."""
    options = []
    if found.get("years"):
        options.append("--years {} {}".format(*release.as_list(found["years"])))
    if release.as_flag(found.get("absent_as_zero")):
        options.append("--absent-as-zero")
    if found.get("prices"):
        options.append("--prices " + shlex.quote(str(found["prices"])))
    return " ".join(options)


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
            path=among(SOURCES_LINKED),
        log:
            f"{LOGS}/link_input/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/link_input/{{path}}.tsv"
        threads: 1
        resources:
            tries=lambda wildcards, attempt: attempt,
        shell:
            STEP + "ln -sfn {input:q} {output:q}"

    rule build_country_draws:
        output:
            table=temp(TABLE),
            record=BUILT,
        wildcard_constraints:
            path=among(SOURCES_DRAWS),
        log:
            f"{LOGS}/build_country_draws/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/build_country_draws/{{path}}.tsv"
        threads: cpus("build_country_draws")
        resources:
            mem_mb=ask("build_country_draws", "mem_mb"),
            runtime=ask("build_country_draws", "runtime"),
            slurm_partition=ask("build_country_draws", "partition"),
            qos=ask("build_country_draws", "partition"),
            tries=lambda wildcards, attempt: attempt,
        params:
            sector=lambda wildcards: TABLES[wildcards.path]["sector"],
            layer=lambda wildcards: TABLES[wildcards.path]["layer"],
            store=lambda wildcards: TABLES[wildcards.path]["store"],
            climate=lambda wildcards: TABLES[wildcards.path]["climate"],
            econ=lambda wildcards: TABLES[wildcards.path]["econ"],
            weights=lambda wildcards: TABLES[wildcards.path]["weights"],
            options=lambda wildcards: build_options(TABLES[wildcards.path]),
            sha256=CLIMATE_SHA256,
        shell:
            script("build_draws.py")
            + "--target country-draws --sector {params.sector} --layer {params.layer} --store {params.store:q} "
            "--climate {params.climate:q} --econ {params.econ:q} --weights {params.weights:q} "
            "--out {output.table:q} --record {output.record:q} --cpus {threads} {params.options} {params.sha256}"

    rule build_means:
        output:
            table=TABLE,
            record=BUILT,
        wildcard_constraints:
            path=among(MEANS),
        log:
            f"{LOGS}/build_means/{{path}}.log",
        benchmark:
            f"{BENCHMARKS}/build_means/{{path}}.tsv"
        threads: cpus("build_means")
        resources:
            mem_mb=ask("build_means", "mem_mb"),
            runtime=ask("build_means", "runtime"),
            slurm_partition=ask("build_means", "partition"),
            qos=ask("build_means", "partition"),
            tries=lambda wildcards, attempt: attempt,
        params:
            sector=lambda wildcards: MEANS[wildcards.path]["sector"],
            layer=lambda wildcards: MEANS[wildcards.path]["layer"],
            resolution=lambda wildcards: MEANS[wildcards.path]["resolution"],
            store=lambda wildcards: MEANS[wildcards.path]["store"],
            climate=lambda wildcards: MEANS[wildcards.path]["climate"],
            econ=lambda wildcards: MEANS[wildcards.path]["econ"],
            weights=lambda wildcards: MEANS[wildcards.path]["weights"],
            options=lambda wildcards: build_options(MEANS[wildcards.path]),
            sha256=CLIMATE_SHA256,
        shell:
            script("build_draws.py")
            + "--target means --resolution {params.resolution} --sector {params.sector} --layer {params.layer} "
            "--store {params.store:q} --climate {params.climate:q} --econ {params.econ:q} "
            "--weights {params.weights:q} --out {output.table:q} --record {output.record:q} --cpus {threads} "
            "{params.options} {params.sha256}"

    localrules:
        link_input,


rule build_draws:
    output:
        FOLDER,
    wildcard_constraints:
        path=among(FOLDERS),
    log:
        f"{LOGS}/build_draws/{{path}}.log",
    benchmark:
        f"{BENCHMARKS}/build_draws/{{path}}.tsv"
    threads: cpus("build_draws")
    resources:
        mem_mb=ask("build_draws", "mem_mb"),
        runtime=ask("build_draws", "runtime"),
        slurm_partition=ask("build_draws", "partition"),
        qos=ask("build_draws", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        sector=lambda wildcards: FOLDERS[wildcards.path]["sector"],
        layer=lambda wildcards: FOLDERS[wildcards.path]["layer"],
        store=lambda wildcards: FOLDERS[wildcards.path]["store"],
        climate=lambda wildcards: FOLDERS[wildcards.path]["climate"],
        econ=lambda wildcards: FOLDERS[wildcards.path]["econ"],
        weights=lambda wildcards: FOLDERS[wildcards.path]["weights"],
        out=lambda wildcards: f"{INPUTS}/{wildcards.path}",
        years=lambda wildcards: (
            "--years {} {}".format(*release.as_list(FOLDERS[wildcards.path]["years"]))
            if FOLDERS[wildcards.path].get("years")
            else ""
        ),
        absent=lambda wildcards: (
            "--absent-as-zero" if release.as_flag(FOLDERS[wildcards.path].get("absent_as_zero")) else ""
        ),
        prices=lambda wildcards: (
            "--prices " + shlex.quote(str(FOLDERS[wildcards.path]["prices"]))
            if FOLDERS[wildcards.path].get("prices")
            else ""
        ),
        sha256=CLIMATE_SHA256,
    shell:
        script("build_draws.py")
        + "--sector {params.sector} --layer {params.layer} --store {params.store:q} "
        "--climate {params.climate:q} --econ {params.econ:q} --weights {params.weights:q} "
        "--out {params.out:q} --cpus {threads} {params.years} {params.absent} {params.prices} {params.sha256}"


rule hash_draws:
    input:
        FOLDER,
    output:
        ENTRY,
    wildcard_constraints:
        path=among(FOLDERS),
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
        folder=lambda wildcards: f"{INPUTS}/{wildcards.path}",
        sha256=CLIMATE_SHA256,
    shell:
        script("hash_input.py")
        + "--folder {params.folder:q} --path {wildcards.path:q} --configs {params.configs:q} --out {output:q} "
        "{params.sha256}"


rule hash_input:
    input:
        table=TABLE,
        means=means_of,
        built=lambda wildcards: BUILT.format(path=wildcards.path) if wildcards.path in BUILT_TABLES else [],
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
        reference=lambda wildcards: (
            f"--reference {shlex.quote(str(Path(REFERENCE).absolute()))}"
            if REFERENCE and not MADE_UP and wildcards.path in SOURCES_LINKED
            else ""
        ),
        kept=lambda wildcards: "" if wildcards.path in SOURCES_KEPT else "--not-kept",
        built=lambda wildcards, input: (
            f"--built {shlex.quote(str(input.built))} {CLIMATE_SHA256}" if wildcards.path in BUILT_TABLES else ""
        ),
    shell:
        script("hash_input.py")
        + "--table {input.table:q} --path {wildcards.path:q} --configs {params.configs:q} --out {output:q} "
        "{params.means} {params.reference} {params.kept} {params.built}"


rule manifest:
    input:
        expand(ENTRY, path=SOURCES + list(FOLDERS)),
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
