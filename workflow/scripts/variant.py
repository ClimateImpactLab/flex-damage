#!/usr/bin/env python
"""
Write the config that one fit of a release runs: a config of the repository
for one run.

A config of the repository names its input under the inputs folder and holds
no folder of its own. The variant is that config with:

  - data.source under the inputs folder of the release;
  - output.parameters_dir and output.results_dir in the folder of the fit;
  - the name and the description of the run;
  - the constraint preset of the run (none or bounds);
  - for a dataset fitted on every draw, estimation.gamma.fixed and fixed_se
    at the gamma and its standard error of the same dataset fitted on means,
    read from the record of that fit. Its 19 quantiles of gamma are then
    those of the dataset on means.

Usage: variant.py --config CONFIG --run RUN --preset PRESET --version VERSION
                  --inputs DIR --folder DIR --out FILE [--gamma-from FIT_JSON]
Exit: 0 written, 2 a config that cannot be a variant.
"""

import argparse
import json
import sys
from pathlib import Path

import yaml

WHAT = {
    "none": "regional fit without constraints",
    "bounds": "regional fit with the bounds listed in the config",
    "rules": "regional fit with the rules listed in the config",
}


def variant_of(config, run, preset, inputs, folder, gamma=None, gamma_se=None):
    """
    Return the config of one run. gamma and gamma_se, given together, are
    fixed in it. Raise ValueError if the config cannot be one.
    """
    source = str(config["data"]["source"])
    if Path(source).is_absolute():
        raise ValueError(f"data.source is a fixed path: {source}")
    config["data"]["source"] = str(Path(inputs) / source)
    config["output"]["parameters_dir"] = str(folder)
    config["output"]["results_dir"] = str(Path(folder) / "results")

    label = run if preset == "none" else preset
    config["run"]["name"] = f"{config['run']['name']}_{label}"
    described = config["run"].get("description", "")
    config["run"]["description"] = f"{described}, {WHAT.get(preset, preset)}".lstrip(", ")

    constraints = config["estimation"].get("constraints")
    if isinstance(constraints, dict):
        constraints["preset"] = preset
    elif preset == "none":
        config["estimation"]["constraints"] = []
    elif preset != "bounds":
        raise ValueError(f"estimation.constraints is a list, which has no preset {preset}")

    if (gamma is None) != (gamma_se is None):
        raise ValueError("a gamma is fixed with its standard error: one of the two is not given")
    if gamma is not None:
        config["estimation"]["gamma"]["fixed"] = gamma
        config["estimation"]["gamma"]["fixed_se"] = gamma_se
    return config


def main():
    parser = argparse.ArgumentParser(description="Write the config of one fit of a release")
    parser.add_argument("--config", required=True, help="Config of the repository")
    parser.add_argument("--run", required=True, help="Run: unconstrained or constrained")
    parser.add_argument("--preset", required=True, help="Constraint preset of the run")
    parser.add_argument("--version", required=True, help="Version of the release")
    parser.add_argument("--inputs", required=True, help="Inputs folder of the release")
    parser.add_argument("--folder", required=True, help="Folder of the fit")
    parser.add_argument("--out", required=True, help="Variant to write")
    parser.add_argument(
        "--gamma-from", help="Record of the fit on means whose gamma and standard error are fixed"
    )
    args = parser.parse_args()

    config = yaml.safe_load(Path(args.config).read_text())
    gamma, gamma_se, said = None, None, ""
    if args.gamma_from:
        record = json.loads(Path(args.gamma_from).read_text())
        gamma, gamma_se = record["gamma"], record["gamma_se"]
        said = (
            f"# Gamma and its standard error are fixed at those of {record['name']}, "
            f"{record['run']} run\n"
        )
    try:
        variant = variant_of(config, args.run, args.preset, args.inputs, args.folder, gamma, gamma_se)
    except (KeyError, ValueError) as error:
        print(f"REFUSED: {args.config}: {error}", file=sys.stderr)
        return 2
    text = (
        f"# The {args.run} run of release {args.version}, written by the workflow\n"
        f"# from {args.config}\n" + said + yaml.safe_dump(variant, sort_keys=False)
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    fixed = f", gamma fixed at {gamma!r}, its standard error at {gamma_se!r}" if gamma is not None else ""
    print(f"{out}: preset {args.preset}" + fixed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
