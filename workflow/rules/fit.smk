# The fits: one variant of each config per run, then the fit.
#
# A dataset fitted on every draw takes its gamma from the same dataset fitted on means in the same
# run, so its variant waits for that fit. Two fits of one gamma can differ in their last digits, and
# a parameters folder must hold one gamma for a dataset on means and on draws.


def variant_inputs(wildcards):
    dataset = dataset_of(wildcards)
    inputs = {
        "config": dataset["config"],
        "entry": ENTRY.format(path=dataset["source"]),
    }
    if dataset["sample"] == "draws":
        inputs["means"] = fit_of(release.twin(dataset, ALL_DATASETS), wildcards.run)
    return inputs


rule variant:
    input:
        unpack(variant_inputs),
    output:
        VARIANT,
    log:
        f"{LOGS}/variant/{{run}}/{KEY}.log",
    benchmark:
        f"{BENCHMARKS}/variant/{{run}}/{KEY}.tsv"
    threads: 1
    resources:
        tries=lambda wildcards, attempt: attempt,
    params:
        preset=lambda wildcards: RUNS[wildcards.run],
        version=VERSION,
        inputs=INPUTS,
        folder=lambda wildcards, output: str(Path(FIT.format(**dict(wildcards))).parent),
        gamma=lambda wildcards, input: f"--gamma-from {shlex.quote(input.means)}" if "means" in input.keys() else "",
    shell:
        script("variant.py")
        + "--config {input.config:q} --run {wildcards.run} --preset {params.preset} --version {params.version:q} "
        "--inputs {params.inputs:q} --folder {params.folder:q} --out {output:q} {params.gamma}"


localrules:
    variant,


rule fit:
    input:
        variant=VARIANT,
        table=lambda wildcards: TABLE.format(path=dataset_of(wildcards)["source"]),
        entry=lambda wildcards: ENTRY.format(path=dataset_of(wildcards)["source"]),
    output:
        FIT,
    log:
        f"{LOGS}/fit/{{run}}/{KEY}.log",
    benchmark:
        f"{BENCHMARKS}/fit/{{run}}/{KEY}.tsv"
    threads: cpus("fit")
    resources:
        mem_mb=ask("fit", "mem_mb"),
        runtime=ask("fit", "runtime"),
        slurm_partition=ask("fit", "partition"),
        qos=ask("fit", "partition"),
        tries=lambda wildcards, attempt: attempt,
    params:
        inputs=INPUTS,
        commit=COMMIT,
    shell:
        script("fit.py")
        + "--variant {input.variant:q} --run {wildcards.run} --inputs {params.inputs:q} --entry {input.entry:q} "
        "--record {output:q} --cpus {threads} --memory-mb {resources.mem_mb} --attempt {resources.tries} "
        "--commit={params.commit}"
