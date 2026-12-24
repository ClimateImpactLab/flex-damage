# Parameters

## File structure

Each estimation writes three files.

**regional_parameters.csv** has 13 columns and 19 rows for each region.

`region` is the region code. Each region has one row for each of the 19 gamma quantiles. `gamma` is the income elasticity at the row's quantile, and `quantile` is that quantile's probability, from 0.05 to 0.95. `alpha` and `beta` are the linear and quadratic temperature coefficients of the polynomial $D(T) = \alpha T + \beta T^2$. Their variance-covariance matrix is in `sigma11` (variance of alpha), `sigma12` (covariance) and `sigma22` (variance of beta). With it, alpha and beta can be drawn together. `rho` is the correlation between regional and global residuals of the polynomial. It keeps spatial correlation when Monte Carlo draws are made. `zeta` is the error scale that grows with temperature, and `eta` is the standard deviation of the remaining noise. Together they describe how prediction uncertainty grows with warming. `rsqr1` measures how well the polynomial fits, and `rsqr2` how well the error model fits.

**global_results.json** holds the gamma estimate, its standard error, R-squared and quantiles.

**metadata.json** holds the run configuration and summary statistics.

## Using parameters

Each row of `regional_parameters.csv` is one region at one of the 19 gamma
quantiles. For a central estimate, take the row with `quantile` 0.5. To carry
gamma uncertainty into a projection, draw one of the 19 rows, each with equal
weight.

A region's damage at warming $T$ and income $Y$ is
$(\alpha T + \beta T^2) Y^{\gamma}$, in its sector's units
([Units & sources](units.md)). Since release 2.0.0, $T$ is warming in degrees
C relative to 2001 to 2010. $Y$ is GDP per person in 2019 USD PPP.

For the expected outcome, use the dataset fitted on means (`ir` or
`country_means`). A dataset fitted on every draw (`ir_draws` or
`country_draws`) has the same gamma and 19 quantiles. It differs in its
`zeta` and `eta`, which also hold how far single draws spread around the
curve.

```python
import pandas as pd

p = pd.read_csv("flexdamage-parameters-v2.1.0/mortality/physical/ir/allcause/regional_parameters.csv")
row = p[(p.region == "USA.14.608") & (p["quantile"].round(2) == 0.5)].iloc[0]
T, Y = 2.0, 60000.0    # warming above 2001 to 2010 (degrees C), GDP per person (2019 USD PPP)
damage = (row.alpha * T + row.beta * T**2) * Y ** row.gamma
```

Error terms `rho`, `zeta` and `eta` add the spread around this curve.
[Methodology](methodology.md) shows how they enter a projection.

## Zenodo

Zenodo is a research data repository. It gives each dataset a DOI, so data
stay available and can be cited.

### DOI structure

Each Zenodo upload has two DOIs:

- **Version DOI**: points to one version, such as `10.5281/zenodo.19199919`.
  It always returns the same data.
- **Concept DOI**: points to the latest version. When parameters are
  estimated again, the new version goes under the same concept DOI.

To make work reproducible, cite the version DOI. To always get the latest
data, use the concept DOI.

### Current release

| Version | Date | DOI | Main changes |
|---------|------|-----|---------|
| 2.1.0 | 2026-12-24 | [10.5281/zenodo.25590450](https://doi.org/10.5281/zenodo.25590450) | Every dataset by impact region is now also fitted on every draw (`_draws`, folder `ir_draws`). These fits read projection files directly, in rounds. They keep the gamma and 19 quantiles of the same dataset fitted on means, and save the gamma they estimate by themselves as `gamma_fitted`. Datasets by country on every draw now also take the 19 quantiles of the same dataset fitted on means, and their tables are built from projection files. Datasets of 2.0.0 were fitted again with 2.1.0 code and compared with their 2.0.0 files. Energy physical values are in GJ per person per year, not kWh as 2.0.0 said, and valued energy is now priced after converting GJ to kWh, so it is about 278 times larger than in 2.0.0. |
| 2.0.0 | 2026-12-20 | [10.5281/zenodo.25438335](https://zenodo.org/records/25438335) | Gamma became an income elasticity, and each dataset has a unit class. Datasets come in a physical and a valued layer, and files gained a `quantile` column. By country, each dataset is fitted on means over the Monte Carlo draws (`_country_means`) and on every draw (`_country_draws`). Temperature is relative to 2001 to 2010. A constrained set sits beside the main one. |
| 1.3.1 | 2026-09-30 | [10.5281/zenodo.23048639](https://zenodo.org/records/23048639) | Documentation only: corrected the T variable description in all 49 parameter READMEs (now "global mean temperature anomaly relative to the 1986 to 2005 climatology") and switched damage-function notation from M to D. No parameter values changed. |
| 1.3.0 | 2026-04-30 | [10.5281/zenodo.19916065](https://zenodo.org/records/19916065) | Country-level parameters added for every sector, alongside the impact-region variants. Energy also ships an unconstrained country diagnostic. |
| 1.1.0 | 2026-04-23 | [10.5281/zenodo.19712742](https://zenodo.org/records/19712742) | All sectors at impact-region resolution: agriculture (8 crops), mortality (all-cause all-age), labor (3 subgroups), energy (3 subsectors). |
| 1.0.0-alpha | 2026-03-22 | [10.5281/zenodo.19199919](https://zenodo.org/records/19199919) | First release: agriculture (8 crops) at impact-region resolution. |

### Download

#### Latest version (auto-resolves via concept DOI)

The concept DOI always leads to the most recent version. Use it for the
latest parameters.

**Shell (curl with follow-redirects):**
```bash
# Resolve the concept DOI to the latest record, then list files
curl -sL "https://zenodo.org/api/records/23048638/versions/latest" \
    | python -c "import json,sys; r=json.load(sys.stdin); print(r['id']); \
                 print('\n'.join(f['links']['self'] for f in r['files']))"

# Or just grab the zip directly from the DOI-resolved URL
curl -sLO "$(curl -sL https://zenodo.org/api/records/23048638/versions/latest \
    | python -c "import json,sys; r=json.load(sys.stdin); \
                 print(next(f['links']['self'] for f in r['files'] if f['key'].endswith('.zip')))")"
unzip flexdamage-parameters-v*.zip
```

`23048638` is the number of the parameters' concept DOI,
10.5281/zenodo.23048638. Every Zenodo record page shows it under "Cite all
versions".

**Python (requests):**
```python
import requests

CONCEPT_ID = 23048638  # concept DOI numeric part

# Resolve to latest version
r = requests.get(f"https://zenodo.org/api/records/{CONCEPT_ID}/versions/latest")
record = r.json()

print(f"Latest version: {record['metadata']['version']}")
print(f"Record ID: {record['id']}")

# Download the zip
for f in record["files"]:
    if f["key"].endswith(".zip"):
        url = f["links"]["self"]
        zip_bytes = requests.get(url).content
        with open(f["key"], "wb") as out:
            out.write(zip_bytes)
        print(f"Downloaded {f['key']} ({f['size'] / 1e6:.1f} MB)")
        break
```

#### Specific version (pin for reproducibility)

When you report results, cite the version DOI. Others can then retrieve the
exact parameters you used.

**Shell:**
```bash
# Replace with your desired version record ID and its zip file name
VERSION_ID=25438335
FILENAME=flexdamage-parameters-v2.0.0.zip
curl -sL -O "https://zenodo.org/api/records/${VERSION_ID}/files/${FILENAME}/content"
```

**Python:**
```python
import requests

VERSION_ID = 25438335  # specific version DOI
FILENAME = "flexdamage-parameters-v2.0.0.zip"

r = requests.get(f"https://zenodo.org/api/records/{VERSION_ID}/files/{FILENAME}/content")
with open(FILENAME, "wb") as f:
    f.write(r.content)
```

#### Browse all versions

```python
import requests

CONCEPT_ID = 23048638
r = requests.get(f"https://zenodo.org/api/records/{CONCEPT_ID}/versions")
for hit in r.json()["hits"]["hits"]:
    v = hit["metadata"]["version"]
    rid = hit["id"]
    date = hit["metadata"]["publication_date"]
    print(f"  v{v:<12} id={rid:<10} published={date}")
```

This lists 1.3.1 and later. Versions 1.0.0-alpha to 1.3.0 sit under an earlier
concept record, 19199918, and its latest version is 1.3.0.

### ZIP contents

Release 2.1.0 has two archives with the same layout. The main set is in
`flexdamage-parameters-v2.1.0.zip`, and the constrained set in
`flexdamage-parameters-v2.1.0-constrained.zip`.

```
flexdamage-parameters-v2.1.0/
|-- README.md
|-- manifest.json
|-- shapefiles/
|   |-- impact_regions.shp, .shx, .dbf, .prj
|-- agriculture/
|   |-- README.md
|   |-- physical/
|       |-- ir/
|       |   |-- corn/
|       |   |   |-- regional_parameters.csv
|       |   |   |-- global_results.json
|       |   |   |-- metadata.json
|       |   |-- ...
|       |-- ir_draws/
|       |   |-- corn/
|       |   |-- ...
|       |-- country_means/
|       |   |-- corn/
|       |   |-- ...
|       |-- country_draws/
|           |-- corn/
|           |-- ...
|-- agriculture_value/
|   |-- valued/...
|-- energy/
|   |-- physical/...
|   |-- valued/...
|-- labor/...
|-- mortality/...
```

Each dataset sits in `<sector>/<layer>/<resolution>/<subsector>/`. Layer is
`physical` or `valued`. Resolution is one of four:

- `ir`: impact regions, fitted on means over the Monte Carlo draws.
- `ir_draws`: impact regions, fitted on every draw. This exists since release 2.1.0.
- `country_means`: countries, fitted on means.
- `country_draws`: countries, fitted on every draw.

A folder holds only datasets the release has. In a folder on every draw, the
subsector has no suffix. For example, `ir_draws/corn/` holds dataset
`agriculture__corn_draws__physical`. The CSV is the file to use downstream.
JSON files hold the gamma estimate and run record.

### Versioning

When parameters are estimated again, for example with new input data or a
change of method, the new version goes under the same concept DOI. Pinning a
version DOI always gives the same data. The concept DOI always resolves to
the latest version.

### Citation

Rising, J. and Cadavid Sanchez, S. (2026). Flexible Damage Function Parameters for Climate Impact Assessment (Version 2.0.0) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.25438335
