"""
Utility functions for FlexDamage.
"""

import logging
import os
import sys
from pathlib import Path
from typing import Optional

# Share of the memory limit that DuckDB gets, the rest is for Python
DUCKDB_SHARE = 0.75


def available_cpus() -> int:
    """
    Return the CPUs given to the process: the fewest of those of the machine, those the
    process may run on, and those of its Slurm task. Inside a job that is the request of
    the job, not the CPUs of the node.
    """
    counts = [os.cpu_count() or 1]
    if hasattr(os, "sched_getaffinity"):
        counts.append(len(os.sched_getaffinity(0)))
    per_task = os.environ.get("SLURM_CPUS_PER_TASK", "")
    if per_task.isdigit() and int(per_task) > 0:
        counts.append(int(per_task))
    return max(1, min(counts))


def job_memory_gb() -> Optional[float]:
    """Return the memory of the Slurm job in GB, or None outside a job."""
    per_node = os.environ.get("SLURM_MEM_PER_NODE")
    per_cpu = os.environ.get("SLURM_MEM_PER_CPU")
    cpus = os.environ.get("SLURM_CPUS_ON_NODE")
    try:
        if per_node:
            return float(per_node) / 1024
        if per_cpu and cpus:
            return float(per_cpu) * float(cpus) / 1024
    except ValueError:
        return None
    return None


def memory_limit_gb(configured: float) -> float:
    """Return the configured memory limit in GB, capped at the memory of the Slurm job."""
    job = job_memory_gb()
    return min(configured, job) if job else configured


def limit_duckdb_memory(con, configured: float) -> float:
    """
    Give a DuckDB connection its share of the memory limit, so that it spills
    to disk before the process goes past the limit. Returns the GB it set.
    """
    share = DUCKDB_SHARE * memory_limit_gb(configured)
    con.execute(f"SET memory_limit = '{share:.1f}GB'")
    return share


def setup_logging(
    level: int = logging.INFO,
    log_file: Optional[Path] = None,
    format_string: Optional[str] = None,
) -> None:
    """
    Configure logging for FlexDamage.

    Args:
        level: Logging level (default: INFO)
        log_file: Optional file to write logs to
        format_string: Custom format string
    """
    if format_string is None:
        format_string = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"

    handlers = [logging.StreamHandler(sys.stdout)]

    if log_file:
        handlers.append(logging.FileHandler(log_file))

    logging.basicConfig(
        level=level,
        format=format_string,
        handlers=handlers,
    )

    # Reduce noise from other libraries
    logging.getLogger("duckdb").setLevel(logging.WARNING)
    logging.getLogger("pyarrow").setLevel(logging.WARNING)


def format_bytes(n: int) -> str:
    """Format bytes as human-readable string."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def format_seconds(seconds: float) -> str:
    """Format seconds as human-readable string."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    elif seconds < 3600:
        minutes = seconds / 60
        return f"{minutes:.1f}m"
    else:
        hours = seconds / 3600
        return f"{hours:.1f}h"
