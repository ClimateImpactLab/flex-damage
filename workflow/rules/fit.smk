# The fits: one variant of each config per run, then the fit.
#
# A fit that reads a draws folder maps its tasks with the workers of its request, in a run folder
# of its own beside its record, so that a job submitted again goes on from its last round.
#
# A dataset fitted on every draw takes its gamma and its standard error from the same dataset
# fitted on means in the same run, so its variant waits for that fit. Two fits of one gamma can
# differ in their last digits, and a parameters folder must hold one gamma, with one set of
# quantiles, for a dataset on means and on draws.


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
        table=lambda wildcards: input_of(dataset_of(wildcards)),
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
        # not more than the CPUs the job got, which are fewer than its request on a laptop
        workers=lambda wildcards, threads: min(
            release.request(RESOURCES, "fit", dataset_of(wildcards))["workers"], threads
        ),
        rounds=lambda wildcards, output: (
            "--run-dir " + shlex.quote(str(Path(output[0]).parent / "rounds"))
            if dataset_of(wildcards)["folder"]
            else ""
        ),
        keep="--keep-rounds" if release.as_flag(config.get("keep_rounds")) else "",
    shell:
        script("fit.py", workers=True)
        + "--variant {input.variant:q} --run {wildcards.run} --inputs {params.inputs:q} --entry {input.entry:q} "
        "--record {output:q} --cpus {threads} --memory-mb {resources.mem_mb} --attempt {resources.tries} "
        "--workers {params.workers} {params.rounds} {params.keep} --commit={params.commit}"
