# Parameters

## File structure

Each estimation produces three files:

**regional_parameters.csv**: 13 columns, 19 rows per region.

Each row contains 13 fields. `region` identifies the location. `gamma` is the income elasticity quantile value for this row (there are 19 rows per region, one per quantile), and `quantile` is the probability of that quantile, from 0.05 to 0.95. `alpha` and `beta` are the linear and quadratic temperature coefficients in the polynomial $D(T) = \alpha T + \beta T^2$. The variance-covariance matrix of $(\alpha, \beta)$ is given by `sigma11` (variance of alpha), `sigma12` (covariance), and `sigma22` (variance of beta), enabling joint uncertainty sampling. `rho` is the correlation between regional and global polynomial residuals, used to maintain spatial covariance in Monte Carlo draws. `zeta` is the temperature-dependent error scale and `eta` is the residual noise standard deviation; together they describe the prediction uncertainty that grows with temperature. `rsqr1` measures the polynomial fit quality and `rsqr2` measures the error model fit.

**global_results.json**: Gamma estimate, SE, R-squared, quantiles.

**metadata.json**: Run configuration and summary statistics.

## Using the parameters

Each row of `regional_parameters.csv` is one region at one of the 19 quantiles
of gamma. For a central estimate, take the row with `quantile` 0.5. To carry
the uncertainty of gamma, draw one of the 19 rows with equal weight.

The damage of a region at a warming $T$ and an income $Y$ is
$(\alpha T + \beta T^2) Y^{\gamma}$, in the units of its sector
([Units & sources](units.md)). In release 2.0.0, $T$ is the warming in degrees C
relative to 2001 to 2010, and $Y$ is GDP per person in 2019 USD PPP.

```python
import pandas as pd

p = pd.read_csv("flexdamage-parameters-v2.0.0/mortality/physical/ir/allcause/regional_parameters.csv")
row = p[(p.region == "USA.14.608") & (p["quantile"].round(2) == 0.5)].iloc[0]
T, Y = 2.0, 60000.0    # warming above 2001 to 2010 (degrees C), GDP per person (2019 USD PPP)
damage = (row.alpha * T + row.beta * T**2) * Y ** row.gamma
```

The error terms (`rho`, `zeta`, `eta`) add the spread around this curve; the
[Methodology](methodology.md) page shows how they enter a projection.

## Zenodo

Zenodo is a research data repository that assigns DOIs to datasets,
ensuring long-term availability and citability.

### DOI structure

Each Zenodo upload has two DOIs:

- **Version DOI**: Points to a specific version (e.g., `10.5281/zenodo.19199919`).
  Always returns the same data.
- **Concept DOI**: Points to the latest version. When parameters are
  re-estimated, a new version is uploaded under the same concept DOI.

For reproducibility, cite the version DOI. For always-current data,
use the concept DOI.

### Current release

| Version | Date | DOI | Main changes |
|---------|------|-----|---------|
| 2.0.0 | 2026-12-20 | [10.5281/zenodo.25438335](https://zenodo.org/records/25438335) | Gamma is an income elasticity with a unit class per dataset; physical and valued layers; a `quantile` column; by country, fits on the means over the Monte Carlo draws (`_country_means`) and on every draw (`_country_draws`); temperature relative to 2001 to 2010; a constrained set beside the main one. |
| 1.3.1 | 2026-09-30 | [10.5281/zenodo.23048639](https://zenodo.org/records/23048639) | Documentation only: corrected the T variable description in all 49 parameter READMEs (now "global mean temperature anomaly relative to the 1986 to 2005 climatology") and switched damage-function notation from M to D. No parameter values changed. |
| 1.3.0 | 2026-04-30 | [10.5281/zenodo.19916065](https://zenodo.org/records/19916065) | Country-level parameters added for every sector, alongside the impact-region variants. Energy also ships an unconstrained country diagnostic. |
| 1.1.0 | 2026-04-23 | [10.5281/zenodo.19712742](https://zenodo.org/records/19712742) | All sectors at impact-region resolution: agriculture (8 crops), mortality (all-cause all-age), labor (3 subgroups), energy (3 subsectors). |
| 1.0.0-alpha | 2026-03-22 | [10.5281/zenodo.19199919](https://zenodo.org/records/19199919) | First release: agriculture (8 crops) at impact-region resolution. |

### Download

#### Latest version (auto-resolves via concept DOI)

The concept DOI always redirects to the most recent published version.
This is the recommended way for users who want the latest parameters.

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

`23048638` is the concept DOI of the parameters, 10.5281/zenodo.23048638, the
one every Zenodo record page shows under "Cite all versions".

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

When publishing results, cite the version DOI so others can retrieve the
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
concept record, 19199918, whose latest version is 1.3.0.

### ZIP contents

Release 2.0.0 has two archives with the same layout:
`flexdamage-parameters-v2.0.0.zip`, the main set, and
`flexdamage-parameters-v2.0.0-constrained.zip`, the constrained set.

```
flexdamage-parameters-v2.0.0/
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

Each dataset sits in `<sector>/<layer>/<resolution>/<subsector>/`. The layer is
`physical` or `valued`. The resolution is `ir` (impact regions), `country_means`
(countries, fitted on the means over the Monte Carlo draws) or `country_draws`
(countries, fitted on every draw). The CSV is the file for downstream use; the
JSON files hold the gamma estimate and the record of the run.

### Versioning

When parameters are re-estimated (e.g., with updated input data or
methodology changes), a new version is uploaded under the same concept
DOI. Users who pin a specific version DOI will always get the same
data. The concept DOI automatically resolves to the latest version.

### Citation

Rising, J. and Cadavid Sanchez, S. (2026). Flexible Damage Function Parameters for Climate Impact Assessment (Version 2.0.0) [Data set]. Zenodo. https://doi.org/10.5281/zenodo.25438335
