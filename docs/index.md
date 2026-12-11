# snb-client

A typed Python wrapper around the Swiss National Bank (SNB)
[data portal](https://data.snb.ch/en) API.

It fetches a cube's data, its dimensions and its publication stamp, and
returns tidy [pandas](https://pandas.pydata.org/) DataFrames (`date`,
`cube_id`, `series_key`, `description`, `value`, `unit`), with server-side
period and item filters, a wide pivot, CSV/Excel/Parquet export, incremental
updates that skip unchanged cubes, an opt-in on-disk cache and a
[python-fire](https://github.com/google/python-fire) command line. Labels come
in English, German or French. No API key is required.

```python
from snb import SNBClient

with SNBClient(lang="en") as client:
    client.dimensions_frame("devkum")  # the exchange-rate cube's items
    client.get_data("devkum", start="2024", dim_sel={"D0": "M0", "D1": "EUR1"})
```

The import name is `snb`; the distribution is `snb-client`.

```{toctree}
:maxdepth: 2
:caption: Guide

installation
usage
```

```{toctree}
:maxdepth: 2
:caption: Reference

api
glossary
changelog
```
