"""
Sectors of the projection outputs.

A sector module says how its projection store is laid out and what the outcome
of one leaf is: NAME, YEARS, LAYERS, SCENARIOS, FILES, VARIABLES, COLUMNS,
UNITS, PER_PERSON, and the functions check_leaf and leaf_values.

SCENARIOS gives the values of rcp, ssp and iam of the leaves the fits use, or
several such sets when the scenarios are not every combination of them.

A sector whose store is not a tree of leaf folders also defines list_leaves,
leaf_regions and leaf_files, and FLOAT64 names the layers held in 64 bits.
A sector whose files are named after the store defines store_files, and
MODEL_WEIGHTS gives the weights of climate models it lays over the tables.
A sector whose leaves say more of a region than its label, as its trading
group, defines region_columns: a fit can cluster by such a column.
A sector with a layer valued at prices defines price_table, and its
leaf_values takes the prices of the draws folder.
A sector whose leaves hold the countries themselves names those layers in
COUNTRY_LAYERS and defines country_values: the tables by country read them
instead of making a country of its regions.
"""

from . import agriculture, agriculture_value, energy, labor, mortality

SECTORS = {
    agriculture.NAME: agriculture,
    agriculture_value.NAME: agriculture_value,
    energy.NAME: energy,
    labor.NAME: labor,
    mortality.NAME: mortality,
}

__all__ = ["SECTORS"]
