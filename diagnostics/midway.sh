#!/bin/bash
# The figures and the two archives of the docs for one release, on Midway, in one command.
#
#   bash diagnostics/midway.sh WORK
#
# Run on a login node from a checkout of the repository (in tmux or screen: it waits for its Slurm job, about an
# hour). WORK is a folder of your own under /project (not scratch); it gets the environment (venv/, made once with
# uv), the extract tables (extract/), a folder of links to what is read (data/), the figures (out/) and, at the end,
# the two zips and their checksums (release/). Nothing else is written. It reads the result files, the inputs and the
# record of the release, and the geometry of the impact regions and countries, at the places below (each can be set).
# Before the job, on the login node, it asks sacct for every Slurm job of the run (resources.py, from the logs, the
# table of the jobs and the benchmark record of the workflow); in the job it measures the folders of the run
# (storage.py) for the resources page, made last.
#
# Then, once the GitHub release of the version is published, attach the two zips and run the docs workflow:
#   gh release upload v2.1.0 WORK/release/flexdamage-docs-*-v2.1.0.zip --clobber
#   gh workflow run pages.yml -f tag=v2.1.0
set -euo pipefail

WORK="${1:?usage: bash diagnostics/midway.sh WORK}"
HERE="$(cd "$(dirname "$0")" && pwd)"
VERSION="${FD_DOCS_VERSION:-2.1.0}"
RELEASE="${FD2_RELEASE:-/project/cil/gcp/flex_damage_funcs/v$VERSION}"
GEO_IR="${FD2_GEO_IR:-/project/cil/sacagawea_shares/gcp/climate/_spatial_data/world-combo-new-nytimes}"
GEO_COUNTRY="${FD2_GEO_COUNTRY:-/project/cil/sacagawea_shares/gcp/climate/_spatial_data/country}"
ACCOUNT="${FD_DOCS_ACCOUNT:-cil}"
PARTITION="${FD_DOCS_PARTITION:-cil}"
QOS="${FD_DOCS_QOS:-$PARTITION}"     # the QOS must match the partition
CPUS="${FD_DOCS_CPUS:-8}"
MEM="${FD_DOCS_MEM:-100G}"
TIME="${FD_DOCS_TIME:-04:00:00}"

case "$(realpath -m "$WORK")" in
    "$(realpath -m "$RELEASE")"*) echo "STOP: WORK is inside the release"; exit 2 ;;
    /scratch/*) echo "STOP: WORK is on scratch; put it under /project"; exit 2 ;;
esac

# What is read must be there before a job is asked for
for d in "$RELEASE/parameters/unconstrained" "$RELEASE/parameters/constrained" "$RELEASE/inputs" \
         "$RELEASE/logs"; do
    [ -d "$d" ] || { echo "STOP: $d is not there"; exit 2; }
done
[ -f "$GEO_IR/new_shapefile.shp" ] || { echo "STOP: no $GEO_IR/new_shapefile.shp"; exit 2; }
[ -f "$GEO_COUNTRY/country_shapefile.shp" ] || { echo "STOP: no $GEO_COUNTRY/country_shapefile.shp"; exit 2; }
for run in unconstrained constrained; do
    echo "$run: $(ls "$RELEASE/parameters/$run" | grep -c '__metadata.json$') datasets"
done

# The environment, once (the login node has the network, the compute nodes may not)
PY="$WORK/venv/bin/python"
if [ ! -x "$PY" ]; then
    command -v uv >/dev/null || { echo "STOP: uv is needed once to make $WORK/venv"; exit 2; }
    export UV_CACHE_DIR="${UV_CACHE_DIR:-$WORK/uv-cache}"
    uv venv --python 3.12 "$WORK/venv"
    uv pip install --python "$PY" -r "$HERE/requirements.txt"
fi
"$PY" -c "import duckdb, geopandas, cartopy, plotly, matplotlib" || { echo "STOP: $WORK/venv lacks a package"; exit 2; }

# The data folder: links to what is read, in the layout of paths.py
mkdir -p "$WORK/data/geometry" "$WORK/data/record" "$WORK/extract" "$WORK/out" "$WORK/release" "$WORK/logs"
ln -sfn "$RELEASE/parameters" "$WORK/data/parameters"
ln -sfn "$WORK/extract" "$WORK/data/extract"
ln -sfn "$GEO_IR" "$WORK/data/geometry/ir"
ln -sfn "$GEO_COUNTRY" "$WORK/data/geometry/country"

echo "code $HERE ($(git -C "$HERE" rev-parse --short HEAD 2>/dev/null || echo 'not a git checkout'))"

# The resources of every Slurm job of the run, from sacct, which answers on the login node. The table of an earlier
# run of this script keeps the peak memory of the jobs whose benchmark rows a later launch replaced
EARLIER="$WORK/data/record/resources-earlier.tsv"
[ -f "$EARLIER" ] || [ ! -f "$WORK/data/record/resources.tsv" ] || cp -p "$WORK/data/record/resources.tsv" "$EARLIER"
EARLIER_ARG=()
[ -f "$EARLIER" ] && EARLIER_ARG=(--earlier "$EARLIER")
"$PY" -B "$HERE/resources.py" --logs "$RELEASE/logs" --jobs "$RELEASE/jobs.tsv" \
    --benchmarks "$RELEASE/record/benchmarks.tsv" --slurm-logs "$RELEASE/.snakemake/slurm_logs" \
    ${EARLIER_ARG[@]+"${EARLIER_ARG[@]}"} --out "$WORK/data/record/resources.tsv" \
    || { echo "STOP: resources.py could not match every job of the run with sacct"; exit 2; }
# The folder the workflow keeps what it does not publish, as its config says
# (the release folder itself when the run was launched with work set to it)
if [ -z "${FD_DOCS_RUN_WORK:-}" ] && [ -d "$RELEASE/fits" ]; then FD_DOCS_RUN_WORK="$RELEASE"; fi
RUN_WORK="${FD_DOCS_RUN_WORK:-$(sed -n 's/^work: *//p' "$HERE/../workflow/config/release.yaml" 2>/dev/null | head -1)}"
echo "work folder of the run: ${RUN_WORK:-none}"
set +e
echo "submitting: $CPUS CPUs, $MEM, $TIME, partition and QOS $PARTITION $QOS; the log is $WORK/logs/"
sbatch --wait --job-name=fd_docs -A "$ACCOUNT" --partition="$PARTITION" --qos="$QOS" --cpus-per-task="$CPUS" \
    --mem="$MEM" --time="$TIME" --output="$WORK/logs/docs_%j.log" \
    --export=ALL,PY="$PY",HERE="$HERE",WORK="$WORK",RELEASE="$RELEASE",RUN_WORK="$RUN_WORK",FD_DOCS_VERSION="$VERSION" <<'JOB'
#!/bin/bash
set -uo pipefail
export TMPDIR="${TMPDIR:-/tmp}/fd_docs_$SLURM_JOB_ID"
mkdir -p "$TMPDIR"
trap 'rm -rf "$TMPDIR"' EXIT
export MPLCONFIGDIR="$TMPDIR/mpl" FD2_INPUTS="$RELEASE/inputs" FD2_PARAMETERS="$RELEASE/parameters"
echo "node $(hostname), $(date -Is)"
status=0
"$PY" -B "$HERE/extract.py" --parameters "$RELEASE/parameters" --out "$WORK/extract" \
    --runs unconstrained constrained || status=$?
echo "extract done, status $status, $(date -Is)"
"$PY" -B "$HERE/render.py" --data "$WORK/data" --out "$WORK/out" --jobs "$SLURM_CPUS_PER_TASK" \
    --skip resources || status=$?
echo "figures done, status $status, $(date -Is)"
FD_DOCS_DATA="$WORK/data" "$PY" -B "$HERE/package.py" --out "$WORK/out" --extract "$WORK/extract" \
    --dest "$WORK/release" || status=$?
# The resources page last, with the sizes of what the run wrote, the archives of the docs included
"$PY" -B "$HERE/storage.py" --place "$RELEASE" --docs "$WORK/release" ${RUN_WORK:+--work "$RUN_WORK"} \
    --out "$WORK/data/record/storage.tsv" || status=$?
"$PY" -B "$HERE/render.py" --data "$WORK/data" --out "$WORK/out" --jobs 1 resources || status=$?
FD_DOCS_DATA="$WORK/data" "$PY" -B "$HERE/package.py" --out "$WORK/out" --extract "$WORK/extract" \
    --dest "$WORK/release" || status=$?
echo "resources page done, status $status, $(date -Is)"
du -sh "$WORK/out/site" "$WORK/out/data"
sacct -j "$SLURM_JOB_ID" --format=JobID,Elapsed,MaxRSS,State --noheader 2>/dev/null || true
exit $status
JOB
status=$?
ls -l "$WORK/release"
cat "$WORK/release/SHA256SUMS"
[ $status -eq 0 ] || echo "The job ended with status $status: read the PROBLEM and FAILED lines of the log."
exit $status
