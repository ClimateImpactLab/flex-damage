"""
Sectors of the projection outputs.

A sector module says how its projection store is laid out and what the outcome
of one leaf is: NAME, YEARS, LAYERS, SCENARIOS, FILES, VARIABLES, UNITS,
PER_PERSON, and the functions check_leaf and leaf_values.
"""

from . import labor

SECTORS = {labor.NAME: labor}

__all__ = ["SECTORS"]
