#!/usr/bin/env python
"""
Run the command of one job of the workflow, with its log.

Every rule calls its command through this script. It adds to the log of the
rule a header for each attempt (the node, the Slurm job, the partition, the
CPUs and the memory), sends the temporary files of the command to a folder
under TMPDIR that it removes at the end, sets the thread counts from the CPUs
of the job, and closes the log with the exit code, the seconds and the peak
memory of the largest single process. A command that runs several workers
gets the CPUs of the job over its workers as its thread counts, so that the
workers together ask for the CPUs of the job and not that many each.

The command does not get the variables of the shell that launched the
workflow which change the libraries a program loads (NOT_INHERITED): a job
takes the whole environment of that shell, with the paths of the modules
loaded there. The log names the ones left out.

A job is tried again with more memory when it fails. That is meant for a job
killed for its memory, so this script tells the failures apart:

  - the command ends by itself with an error that is not about memory, or a
    signal ends it (the time limit, a cancel): the reason is written to
    <log>.stop, and a later attempt prints it and exits without running;
  - the command is killed with signal 9, which is how a job that goes past
    its memory ends, or its output has a memory error: nothing is written,
    and the next attempt runs.

The first attempt removes <log>.stop, so a job asked again by hand runs.

Usage: step.py --log LOG [--attempt N] [--cpus N] [--workers N] -- COMMAND [ARG ...]
Exit: the exit code of the command, 128 plus the signal that ended it, or 1
when an earlier attempt said not to run again.
"""

import argparse
import os
import resource
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MEMORY_ERRORS = (
    "MemoryError",
    "Out of Memory Error",
    "OutOfMemoryException",
    "std::bad_alloc",
    "Cannot allocate memory",
)
# How much of the end of the output of the command is searched for them
TAIL_BYTES = 200_000
# Variables that change the libraries a program loads, not passed on to the command
NOT_INHERITED = ("LD_LIBRARY_PATH", "LD_PRELOAD", "PYTHONPATH", "PYTHONHOME")


def peak_mb():
    """Return the peak memory in MB of the largest process this one waited for."""
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return peak / 1e6 if sys.platform == "darwin" else peak / 1e3


def left_out(environ=None):
    """Return the names of the variables that are set and are not passed on to the command."""
    environ = os.environ if environ is None else environ
    return [name for name in NOT_INHERITED if environ.get(name)]


def job_environment(cpus, tmp, workers=1):
    """
    Return the environment of the command: the one of this process without the
    variables of NOT_INHERITED, with its temporary folder and its thread counts,
    the CPUs of the job over the workers of the command.
    """
    env = {name: value for name, value in os.environ.items() if name not in NOT_INHERITED}
    threads = max(1, cpus // max(1, workers))
    env.update(
        TMPDIR=str(tmp),
        OMP_NUM_THREADS=str(threads),
        NUMBA_NUM_THREADS=str(threads),
        NUMBA_CACHE_DIR=str(Path(tmp) / "numba"),
        MPLCONFIGDIR=str(Path(tmp) / "matplotlib"),
        HDF5_USE_FILE_LOCKING="FALSE",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return env


def run(log, attempt, cpus, command, workers=1):
    """Run the command once and return the exit code of this script."""
    log = Path(log)
    mark = Path(str(log) + ".stop")
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as out:

        def say(text):
            out.write((text + "\n").encode())
            out.flush()

        say(
            f"== attempt {attempt}, {time.strftime('%Y-%m-%dT%H:%M:%S')}, node {socket.gethostname()}, "
            f"job {os.environ.get('SLURM_JOB_ID', 'none')}, "
            f"partition {os.environ.get('SLURM_JOB_PARTITION', 'none')}, {cpus} CPUs, "
            f"memory {os.environ.get('SLURM_MEM_PER_NODE', 'not given')} MB"
            + (f", {workers} workers" if workers > 1 else "")
        )
        if attempt > 1 and mark.exists():
            say(f"== not run again: {mark.read_text().strip()}")
            return 1
        mark.unlink(missing_ok=True)

        tmp = tempfile.mkdtemp(prefix="flexdamage.", dir=os.environ.get("TMPDIR") or None)
        say("== command: " + " ".join(command))
        if left_out():
            say("== not passed on to the command: " + ", ".join(left_out()))
        start, started = out.tell(), time.time()
        child = subprocess.Popen(
            command, stdout=out, stderr=subprocess.STDOUT, env=job_environment(cpus, tmp, workers)
        )
        ended_by = []

        def stop(signum, frame):
            ended_by.append(signum)
            child.send_signal(signal.SIGTERM)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        code = child.wait()
        shutil.rmtree(tmp, ignore_errors=True)
        out.flush()

        tail = ""
        if code > 0:
            with open(log, "rb") as written:
                size = written.seek(0, os.SEEK_END)
                written.seek(max(start, size - TAIL_BYTES))
                tail = written.read().decode(errors="replace")

        if code == 0:
            exit_code, reason = 0, None
        elif ended_by or code == -signal.SIGTERM:
            number = ended_by[0] if ended_by else signal.SIGTERM
            exit_code = 128 + number
            reason = f"signal {number} ended attempt {attempt} (the time limit or a cancel)"
        elif code == -signal.SIGKILL:
            exit_code, reason = 128 + signal.SIGKILL, None
            say("== killed with signal 9: taken as out of memory, the next attempt runs")
        elif code < 0:
            exit_code = 128 - code
            reason = f"signal {-code} ended the command on attempt {attempt}"
        elif any(text in tail for text in MEMORY_ERRORS):
            exit_code, reason = code, None
            say("== a memory error in the output: the next attempt runs")
        else:
            exit_code = code
            reason = f"exit code {code} on attempt {attempt}, not a memory failure"
        if reason:
            mark.write_text(reason + "\n")
            say(f"== {reason}: written to {mark.name}, a later attempt does not run")
        say(
            f"== ended: exit {exit_code}, {time.time() - started:.0f} s, "
            f"largest process {peak_mb():.0f} MB"
        )
        return exit_code


def main():
    parser = argparse.ArgumentParser(description="Run the command of one job, with its log")
    parser.add_argument("--log", required=True, help="Log of the rule, added to")
    parser.add_argument("--attempt", type=int, default=1, help="Attempt of the job, from 1")
    parser.add_argument("--cpus", type=int, default=1, help="CPUs of the job")
    parser.add_argument("--workers", type=int, default=1, help="Workers the command runs")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- and the command")
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command after --")
    return run(args.log, args.attempt, args.cpus, command, args.workers)


if __name__ == "__main__":
    sys.exit(main())
