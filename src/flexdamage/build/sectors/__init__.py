"""
Sectors of the projection outputs.

A sector module says how its projection store is laid out and what the outcome
of one leaf is: NAME, YEARS, LAYERS, SCENARIOS, FILES, VARIABLES, COLUMNS,
UNITS, PER_PERSON, and the functions check_leaf and leaf_values.

SCENARIOS gives the values of rcp, ssp and iam of the leaves the fits use, or
several such sets when the scenarios are not every combination of them.
"""

from . import labor, mortality

SECTORS = {labor.NAME: labor, mortality.NAME: mortality}

__all__ = ["SECTORS"]
