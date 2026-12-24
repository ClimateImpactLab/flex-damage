# Computing resources

Release @@VERSION@@ ran on Midway, at the Research Computing Center of the University of Chicago, in three launches
of the workflow. The first made every dataset and took 20 h 26 min. The second ran the check, archives and record
again. The third came after the correction of the energy units: it built the energy inputs again, fitted every energy
dataset again and took 3 h 38 min. Times and CPUs come from Slurm accounting, peak memory from workflow benchmarks.

```{python}
#| label: setup
#| include: false
import paths
import sitedata as sd
import tables as TB

RES = sd.resources()
```

```{python}
#| label: tbl-res-spec
#| tbl-cap: "Table 1. Slurm jobs by specification, both runs and all launches together."
#| output: asis
print(TB.t_res_spec(RES))
```

```{python}
#| label: tbl-res-launches
#| tbl-cap: "Table 2. Launches of the workflow, with the times of their first and last Slurm jobs (Central Time)."
#| output: asis
print(TB.t_res_launches(RES))
```

??? note "Table 3. Slurm job of each fit, also as fits.csv in the data archive"

    ```{python}
    #| label: tbl-res-fits
    #| output: asis
    FITS = TB.fits_table(RES)
    paths.DATA_OUT.mkdir(parents=True, exist_ok=True)
    FITS.to_csv(paths.DATA_OUT / "fits.csv", index=False)
    print(TB.t_res_fits(FITS))
    ```

```{python}
#| label: tbl-res-storage
#| tbl-cap: "Table 4. Data written by the run, by product."
#| output: asis
print(TB.t_res_storage(sd.storage()))
```

**Notes.** Core hours are CPUs times elapsed time. Peak memory is the PSS from workflow benchmarks, because Slurm's
MaxRSS counts shared memory once per process. Energy fits and builds count twice in Table 1, once in the first launch
and once in the third, and Table 3 lists both; the third launch gave the parameters of the release. The check counts
five jobs: three stopped attempts in the first launch and one in each later launch.
