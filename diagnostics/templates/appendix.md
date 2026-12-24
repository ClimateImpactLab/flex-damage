# Run times {.appendix .unnumbered}

```{python}
#| label: tbl-res-spec
```

: Slurm jobs of release @@VERSION@@ by specification, both runs and all launches together, from Slurm accounting
and workflow benchmarks. Core hours are CPUs times elapsed time. {#tbl-run-times}

The first launch took 20 h 26 min, set by the fits on every draw, which ran two at a time on cil. A third launch
fitted energy again after the correction of its units and took 3 h 38 min.
[Computing resources](diagnostics/v@@VERSION@@/resources/) lists the job of each fit.
