"""
Data standardization: Any source to fixed 11-column parquet.

After standardize(), all downstream estimation code sees the same
columns regardless of input format or schema.

Standard columns (always present):
    region     : VARCHAR   region identifier
    year       : INTEGER   year
    y          : DOUBLE    outcome variable
    T          : DOUBLE    temperature anomaly (C)
    log_income : DOUBLE    ln(GDP per capita)
    w          : DOUBLE    population weight
    sdev       : DOUBLE    MC std dev (may be NULL)
    scenario   : VARCHAR   scenario identifier (may be NULL)
    y_sign     : INTEGER   sign of raw y (+1 or -1) for FE groups
    cluster    : VARCHAR   cluster of the gamma standard error (may be NULL)
    T_comparison : DOUBLE  temperature anomaly on another reference period (may be NULL)

No estimation code needs to check for conditional columns.
"""

import logging
import os
import tempfile
from pathlib import Path
from typing import Optional, Union

import duckdb

from ..config import RunConfig
from ..utils import available_cpus, limit_duckdb_memory
from .readers import detect_format, source_to_temp_parquet

logger = logging.getLogger(__name__)


def standardize(
    config: RunConfig,
    output_path: Optional[Union[str, Path]] = None,
) -> str:
    """
    Transform source data into standardized parquet format.

    Reads input data from any supported format and produces a standardized
    parquet file with fixed column names for downstream estimation.

    Parameters
    ----------
    config : RunConfig
        Pipeline configuration with column mappings and data source path.
    output_path : str or Path, optional
        Output path for standardized parquet. If None, creates a temp file.

    Returns
    -------
    str
        Path to the standardized parquet file.

    Notes
    -----
    The output parquet always has these columns:

    - region : str - Region identifier
    - year : int - Year
    - y : float - Outcome variable
    - T : float - Temperature anomaly (°C)
    - log_income : float - Natural log of GDP per capita
    - w : float - Population weight
    - sdev : float or None - MC standard deviation
    - scenario : str or None - Scenario identifier
    - y_sign : int - Sign of y (+1 or -1)
    """
    source_path = Path(config.data.source)
    cols = config.data.columns
    format_hint = config.data.format

    # Detect format if not specified
    if format_hint is None:
        format_hint = detect_format(source_path)

    logger.info(f"Standardizing source: {source_path} (format={format_hint})")

    # Determine output path
    if output_path is None:
        fd, output_path = tempfile.mkstemp(
            suffix=".parquet", prefix=f"flexdamage_std_{config.run.name}_"
        )
        os.close(fd)
    output_path = str(output_path)

    # Create DuckDB connection
    con = duckdb.connect()

    # Use all available threads
    n_threads = available_cpus()
    con.execute(f"SET threads = {n_threads}")
    limit_duckdb_memory(con, config.execution.memory_limit_gb)

    temp_parquet = None  # Track temp file for cleanup

    try:
        # Step 1: Create source view in DuckDB
        if format_hint == "parquet":
            # Direct parquet read (optimal)
            con.execute(
                f"CREATE VIEW source AS SELECT * FROM read_parquet('{source_path}')"
            )
        elif format_hint == "csv":
            # DuckDB's CSV reader
            con.execute(
                f"CREATE VIEW source AS SELECT * FROM read_csv_auto('{source_path}')"
            )
        elif format_hint == "parquet_dir":
            # Directory of parquets
            con.execute(
                f"CREATE VIEW source AS SELECT * FROM read_parquet('{source_path}/*.parquet')"
            )
        else:
            # zarr, nc4: convert to temp parquet then load into DuckDB
            temp_parquet = source_to_temp_parquet(source_path, format_hint)
            con.execute(
                f"CREATE VIEW source AS SELECT * FROM read_parquet('{temp_parquet}')"
            )

        # Verify source loaded
        n_source = con.execute("SELECT COUNT(*) FROM source").fetchone()[0]
        logger.info(f"  Source rows: {n_source:,}")

        # Step 2: Build SQL expressions for standardization

        # Income expression: LN (natural log) if not already logged
        # IMPORTANT: DuckDB's LOG() is base 10, LN() is natural log
        # The R reference and methodology use natural log throughout
        if config.data.income_is_log:
            income_expr = f'CAST("{cols.income}" AS DOUBLE)'
        else:
            income_expr = f'LN(CAST("{cols.income}" AS DOUBLE))'

        # Scenario expression: concatenate scenario columns or NULL
        if cols.scenario_columns:
            parts = " || '_' || ".join(
                f'CAST("{col}" AS VARCHAR)' for col in cols.scenario_columns
            )
            scenario_expr = parts
        else:
            scenario_expr = "NULL"

        # Sdev expression: source column or NULL
        if cols.sdev:
            sdev_expr = f'CAST("{cols.sdev}" AS DOUBLE)'
        else:
            sdev_expr = "CAST(NULL AS DOUBLE)"

        # Cluster expression: source column or NULL
        if cols.cluster:
            cluster_expr = f'CAST("{cols.cluster}" AS VARCHAR)'
        else:
            cluster_expr = "CAST(NULL AS VARCHAR)"

        # Comparison temperature expression: source column or NULL
        if cols.comparison_temperature:
            comparison_expr = f'CAST("{cols.comparison_temperature}" AS DOUBLE)'
        else:
            comparison_expr = "CAST(NULL AS DOUBLE)"

        # Step 3: Build validation WHERE clause
        # Filter out NULL and invalid values
        where_conditions = [
            f'"{cols.y}" IS NOT NULL',
            f'"{cols.temperature}" IS NOT NULL',
            f'"{cols.income}" IS NOT NULL',
            f'"{cols.income}" > 0',
            f'"{cols.weight}" IS NOT NULL',
            f'"{cols.weight}" > 0',
            f'"{cols.region}" IS NOT NULL',
            f'"{cols.year}" IS NOT NULL',
        ]
        where_clause = " AND ".join(where_conditions)

        # Step 4: Execute standardization query
        sql = f"""
            COPY (
                SELECT
                    CAST("{cols.region}" AS VARCHAR) AS region,
                    CAST("{cols.year}" AS INTEGER) AS year,
                    CAST("{cols.y}" AS DOUBLE) AS y,
                    CAST("{cols.temperature}" AS DOUBLE) AS T,
                    {income_expr} AS log_income,
                    CAST("{cols.weight}" AS DOUBLE) AS w,
                    {sdev_expr} AS sdev,
                    CAST({scenario_expr} AS VARCHAR) AS scenario,
                    CASE
                        WHEN "{cols.y}" >= 0 THEN 1
                        ELSE -1
                    END AS y_sign,
                    {cluster_expr} AS cluster,
                    {comparison_expr} AS T_comparison
                FROM source
                WHERE {where_clause}
                  AND ISFINITE(CAST("{cols.y}" AS DOUBLE))
                  AND ISFINITE(CAST("{cols.temperature}" AS DOUBLE))
                  AND ISFINITE({income_expr})
            ) TO '{output_path}' (FORMAT PARQUET, COMPRESSION ZSTD)
        """

        logger.debug(f"Standardization SQL:\n{sql[:500]}...")
        con.execute(sql)

        # Verify output
        n_out = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{output_path}')"
        ).fetchone()[0]

        n_dropped = n_source - n_out
        logger.info(
            f"  Standardized: {n_out:,} rows "
            f"(dropped {n_dropped:,} invalid rows, {100*n_dropped/max(n_source,1):.1f}%)"
        )

        # Log column stats
        stats = con.execute(f"""
            SELECT
                COUNT(DISTINCT region) AS n_regions,
                MIN(year) AS min_year,
                MAX(year) AS max_year,
                COUNT(DISTINCT scenario) AS n_scenarios,
                SUM(CASE WHEN sdev IS NOT NULL THEN 1 ELSE 0 END) AS n_with_sdev
            FROM read_parquet('{output_path}')
        """).fetchone()

        logger.info(
            f"  Regions: {stats[0]:,}, Years: {stats[1]}-{stats[2]}, "
            f"Scenarios: {stats[3]}, Rows with sdev: {stats[4]:,}"
        )

    finally:
        con.close()
        # Clean up temp parquet if created
        if temp_parquet and Path(temp_parquet).exists():
            Path(temp_parquet).unlink()
            logger.debug(f"Cleaned up temp parquet: {temp_parquet}")

    return output_path


def load_standardized(con: duckdb.DuckDBPyConnection, parquet_path: str) -> None:
    """
    Load standardized parquet into DuckDB as 'standardized' view.

    This view has EXACTLY these columns:
    region, year, y, T, log_income, w, sdev, scenario, y_sign, cluster, T_comparison

    Args:
        con: DuckDB connection
        parquet_path: Path to standardized parquet file
    """
    con.execute(f"""
        CREATE OR REPLACE VIEW standardized AS
        SELECT * FROM read_parquet('{parquet_path}')
    """)

    n = con.execute("SELECT COUNT(*) FROM standardized").fetchone()[0]
    logger.info(f"Loaded standardized data: {n:,} rows")
