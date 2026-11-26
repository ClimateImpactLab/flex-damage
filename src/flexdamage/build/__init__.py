"""
Build module: Source data to standardized parquet.

This module handles all format-specific logic. After standardize(),
the output parquet has exactly 9 fixed columns that all downstream
estimation code can rely on.
"""

from .readers import read_source
from .standardize import standardize

__all__ = ["read_source", "standardize"]
