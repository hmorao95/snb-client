# snb-client
*This project is independent and not affiliated with or endorsed by the Swiss National Bank (SNB).*
*It was built to make research data extraction from the Swiss National Bank (SNB) less burdensome and more reproducible: every request is rate-limited, logged and recorded with its provenance.*

[![Tests](https://github.com/hmorao95/snb-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/snb-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/snb-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/snb-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/snb-client.svg)](https://pypi.org/project/snb-client/)
[![Downloads](https://static.pepy.tech/badge/snb-client/month)](https://pepy.tech/projects/snb-client)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/snb-client)](https://github.com/hmorao95/snb-client/releases)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

A typed Python wrapper around the Swiss National Bank (SNB)
[data portal](https://data.snb.ch/en) API.

The SNB publishes its statistics (interest rates, exchange rates, monetary
aggregates, banking statistics, balance of payments and many more) as
**cubes**: tables with one or more dimensions, such as "monthly average or end
of month" times "currency". The portal serves each cube's data, its dimensions
and its publication date through a small keyless API. This wrapper:

- Fetches a cube's data (`get_data`) as the tidy long shape shared with the
  author's other API wrappers (`date`, `cube_id`, `series_key`,
  `description`, `value`, `unit`) or as a wide pivot, labelled with the
  dimension items' names.
- Filters on the server: periods (`start`, `end`) and dimension items
  (`dim_sel`, as a dict or the portal's `D0(M0),D1(EUR1,USD1)` text).
- Lists a cube's dimensions and items (`dimensions`, `dimensions_frame`) and
  its publication stamp (`last_update`), so you can skip a download when
  nothing was republished.
- Reads both kinds of cube: the portal's tables (`rendoblim`, `devkum`) and its
  data warehouse cubes (`BSTA@SNB.JAHR_U.BIL.AKT.TOT`).
- Helps you find cubes (`topics`, `cube_info`).
- Exports to CSV, Excel or Parquet, and updates a CSV incrementally, skipping
  cubes the SNB has not republished and picking up revisions.
- Retries transient failures, keeps to a polite request rate and can cache
  answers on disk (off by default).
- English, German or French labels (`lang="en"`, `"de"` or `"fr"`).
- Is fully typed (strict `mypy` and `ty`, PEP 561 `py.typed`).

No API key required.

## Installation

Python 3.12 or newer is required.

```bash
uv add snb-client
# or
pip install snb-client
```

Try it: the items of the monthly exchange-rate cube, then two of its series.

```bash
snb dimensions devkum
snb data devkum --dim-sel "D0(M0),D1(EUR1,USD1)" --start 2024
```

## Usage

```python
from snb import SNBClient

# Use as a context manager so the HTTP session is closed for you.
with SNBClient(lang="en") as client:
    # A cube's dimensions and their items (ids, names, group labels).
    client.dimensions_frame("devkum")

    # Monthly average CHF rates of the euro and the dollar since 2024.
    client.get_data(
        "devkum",
        start="2024",
        dim_sel={"D0": "M0", "D1": ["EUR1", "USD1"]},
    )

    # Swiss Confederation bond yields, one column per maturity.
    client.get_data("rendoblim", start="2020", wide=True)
    client.get_data("rendoblim", wide=True, labels=True)  # columns named by label

    # A data warehouse cube: balance sheet totals of banks in Switzerland.
    client.get_data("BSTA@SNB.JAHR_U.BIL.AKT.TOT", start="2020")

    # When was the cube last published?
    client.last_update("devkum").public_since

    # One-liners to files.
    client.to_csv("fx.csv", "devkum", dim_sel="D0(M0),D1(EUR1)")
    client.to_excel("yields.xlsx", "rendoblim", wide=True)
    client.to_parquet("yields.parquet", "rendoblim")
```

What the options mean:

- `cube` is a table cube id (`"rendoblim"`, `"devkum"`), as in the portal's
  URLs (`https://data.snb.ch/en/topics/ziredev/cube/devkum`), or a warehouse
  cube id (`"BSTA@SNB.JAHR_U.BIL.AKT.TOT"`; the dotted spelling of the
  portal's URLs, `"BSTA.SNB.JAHR_U.BIL.AKT.TOT"`, works too). An id with `@`
  or `.` is a warehouse cube.
- `start` and `end` go to the portal as `fromDate` and `toDate`. Any precision
  works: `"2020"`, `"2020-Q2"`, `"2020-06"`, `"2020-06-15"`. The portal keeps
  every period that the bounds touch (`start="2026-09-15"` keeps September
  2026 of a monthly cube), and an `end` period covers all of it. With `end`
  and no `start` the history begins with the first period.
- `dim_sel` keeps only some items: per dimension id, one item id or a list.
  Dimensions you leave out keep all their items. The ids come from
  `dimensions()`. An unknown item gives an empty result (the portal does not
  report an error), and the client logs a warning; an unknown dimension raises
  a `ValueError`.
- A request with any of `start`, `end` and `dim_sel` always carries a first
  period and the items of every dimension. Left to itself, the portal answers
  a filtered request with only its default items for each dimension that the
  request does not name (for `devkum` the monthly averages, not the
  end-of-month rates), and without `fromDate` with only its last 13 periods.
  So the client first asks for the cube's dimensions (one more small request),
  and without `start` it asks from the year 1000, which returns the whole
  history. The portal's firewall refuses very long addresses (one of 4,200
  characters was refused, one of 324 was not; the limit is not published). If a
  cube with many items raises `snb.SNBBlockedError` for that reason, name fewer
  items in `dim_sel`, or fetch the whole cube without any of the three and
  filter the frame.
- `lang` selects the language of labels and metadata: `"en"` (default),
  `"de"` or `"fr"`. The portal answers any other language code in German, so
  the client refuses it.

## Tidy output

`get_data()` returns one row per series and period:

| Column | Content |
|---|---|
| `date` | `datetime64[ns]`: the first day of the period (`2024-Q3` becomes 2024-07-01, `2024` becomes 2024-01-01); the day for daily cubes |
| `cube_id` | The cube id (string; warehouse ids with `@`) |
| `series_key` | One item id per dimension, joined by `.` (`"M0.EUR1"`) |
| `description` | The item labels, joined by ` \| ` (`"Monthly average \| Europe - EUR 1"`), in the client's language |
| `value` | `float64`, in the unit of the `unit` column; `NaN` where the portal has no value |
| `unit` | The series' unit (`"In percent"`, `"Rates at 11 am. in CHF"`), `<NA>` when the portal gives none |

Rows are sorted by `cube_id`, `series_key`, `description`, then `date`.
`wide=True` gives `date` plus one column per series key (or per description
with `labels=True`). `as_polars=True` returns a `polars.DataFrame` (install the
`polars` extra: `pip install "snb-client[polars]"`).

The data warehouse cubes send their values as thousands or millions of the
unit they name, with a `scale` (`"3"` or `"6"`) that says so. `get_data()`
applies it: values are multiplied by ten to the power of the scale, so the
unit `CHF` means francs. The table cubes send no scale and name the magnitude
in the unit or the label (`"In CHF millions"`); their values are as the portal
sends them. `get_data_raw()` returns the numbers and the `scale` unaltered.

## Finding cubes

The API has **no cube catalogue**. Three ways in:

- Browse <https://data.snb.ch/en>: each table's URL ends in its cube id
  (`.../cube/rendoblim`), and warehouse pages show their `BSTA@SNB...` ids.
- `client.topics()` lists the portal's topics and their first-level entries,
  about twenty of which are cube ids (others are charts or notes).
- `client.cube_info("rendoblim")` gives a table cube's title, publication,
  unit, frequency, source and notes (methodology changes, breaks). Warehouse
  cubes are refused: the portal's firewall blocked that request.

`topics()` and `cube_info()` call endpoints of the portal's own web page, not
the documented API (`/json/topic/...`, `/json/table/getCubeInfo`); they need a
session stamp from the page first, so each costs one extra request the first
time, and they may change without notice.

## Incremental updates

`update_csv()` keeps a tidy CSV current. It first asks each cube's publication
stamp (`last_update`, one small request) and skips the cubes whose stamp has
not changed since the last run; the stamps and the language are kept in a
small JSON file next to the CSV (`<name>.csv.snb.json`). For a republished
cube it fetches the series the file holds from `lookback_days` (730, two
years, by default) before their last stored date, appends new periods and
overwrites values the SNB has revised. Older history is kept as stored; cubes
not yet in the file are added in full; if nothing changed, the CSV is not
touched. The update is wrapkit's `update_frame`, so the same data gives the
same bytes on every run. A stored file with other columns than the tidy shape
raises `wrapkit.incremental.SchemaChangeError` instead of losing them.

An update adds periods, not series: a stored cube keeps the series it holds.
When a cube is downloaded and your `dim_sel` asks for items the file lacks, the
client logs a warning that names them. To add them, delete the file and create
it again.

A cube's rows stay in the language they were first fetched in. If you update
the file with another `lang`, `update_csv()` raises a `ValueError` that names
both languages, since labels and units would otherwise change within a series.

Version 0.3.0 and earlier did not apply the scale of the warehouse cubes, so
their files hold values 1,000 or 1,000,000 times too small. `update_csv()`
refuses to continue such a file with a `ValueError`: delete it and fetch it
again. To tell, and to learn the file's language, it downloads each cube of an
older file once, even if the SNB has not republished it. An older file whose
labels are not the portal's current ones is refused too: it was made in another
language, or the SNB has renamed a label since; the numbers are then right, but
only a new file has one label per series. That first update also names the
items of the cube that the file lacks, because these versions lost some when
`dim_sel` left out a dimension.

```python
client = SNBClient()
client.update_csv("fx.csv", "devkum", dim_sel="D0(M0),D1(EUR1,USD1)")  # first run
changed = client.update_csv("fx.csv")  # later: the rows added or revised
client.update_csv("fx.csv", force=True)  # download even if not republished
```

## Cache

There is no cache by default: every call asks the portal, so you always get
the SNB's current data. To keep answers on disk for six hours
(`cache_ttl=6 * 3600`), pass a folder with `cache_dir="..."` (CLI
`--cache-dir`), or `cache_dir=wrapkit.cache.DEFAULT_CACHE_DIR` for
`~/.cache/snb`. Only successful answers are stored, unaltered. Publication
stamps are never cached, and `update_csv` never reads its data from the cache:
an answer cached before a publication would otherwise be stored as the new one.

## Request limits

The SNB publishes no request limit for the data portal (none is stated on the
portal or in its terms, read 11 December 2026). This client therefore sends at
most **one request per second** (`snb.client.RATE_LIMIT`). Every request
waits its turn, retries included; cache hits do not. All clients in one Python
process share the budget; separate processes are not coordinated.

The portal sits behind a web application firewall. A request it refuses gets
an HTML "Technical Error" page; the client raises `snb.SNBBlockedError` and
does not retry or try to get past it.

Failed requests (HTTP 429 and 5xx, dropped connections) are retried up to four
times with a growing pause; a numeric `Retry-After` is waited out in full, up
to two minutes.

To go slower, pass a lower rate; asking for more than one per second raises
`wrapkit.http.RateLimitError` (a `ValueError`), and `None` or `0` means the
default:

```python
SNBClient(requests_per_second=0.5)  # one request every 2 s
```

## Command line

The CLI is generated from the library with
[python-fire](https://github.com/google/python-fire). Run `snb --help` to see
every subcommand (`python -m snb` works too; inside a uv project, prefix with
`uv run`).

```bash
# A cube's dimensions and items, its publication stamp, title and notes
snb dimensions devkum
snb last-update devkum
snb info rendoblim

# The portal's topics and their entry points
snb topics

# Data to stdout as CSV, filtered, or wide
snb data devkum --dim-sel "D0(M0),D1(EUR1,USD1)" --start 2024
snb data rendoblim --start 2020 --wide --labels

# Files (path first, then the cube)
snb to-csv fx.csv devkum --dim-sel "D0(M0),D1(EUR1)"
snb to-excel yields.xlsx rendoblim --wide
snb to-parquet banks.parquet BSTA@SNB.JAHR_U.BIL.AKT.TOT

# Incremental updates
snb update-csv fx.csv devkum --dim-sel "D0(M0),D1(EUR1,USD1)"
snb update-csv fx.csv

# German labels, progress on stderr and a full debug log
snb --lang de dimensions devkum --log-level info --log-file snb.log
```

Quote `--dim-sel` values: the parentheses mean something to the shell. An
unknown cube, a portal error or an invalid argument prints a one-line
`Error: ...` message and exits with status 1; the traceback goes to the log.

## Logging

The library logs to the `snb` logger and stays silent until you attach a
handler: each request (its path, query, HTTP status and time), cache hits and
each series parsed at `DEBUG`, one summary per fetch, export or update at
`INFO`, and a warning when a selection returns nothing or a stored file lacks
items that were asked for.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("snb").setLevel(logging.INFO)
```

## Errors

Every package error derives from `snb.SNBError`. An unknown cube raises
`snb.CubeNotFoundError` (with `.cube_id`); a request the portal's firewall
refuses raises `snb.SNBBlockedError`; any other refused request raises
`snb.SNBHTTPError` (with `status_code`, `url` and the portal's message in
`detail`). `CubeNotFoundError` is an `SNBHTTPError`.

## Documentation

A Sphinx site (installation, usage guide, API reference, glossary and
changelog) lives in `docs/`. Build it with
`uv run --group docs sphinx-build docs docs/_build/html`, then open
`docs/_build/html/index.html`. CI builds it on every push and pull request,
with warnings as errors and publishes it to
<https://hmorao95.github.io/snb-client/> from `main`.

## Development

See AGENTS.md for the conventions and the full quality gate, which CI runs on
every push and pull request:

```bash
uv sync                                                 # .venv with the dev + typing groups
uv run ruff check .                                     # lint
uv run ruff format --check .                            # formatting
uv run codespell src tests docs README.md CHANGELOG.md  # spelling
uv run deptry src                                       # dependency hygiene
uv run interrogate -c pyproject.toml src tests          # docstring coverage >= 95%
uv run mypy                                             # strict type checking
uv run ty check                                         # second type checker
uv run pytest                                           # tests + coverage >= 95%
uv run --group docs sphinx-build -W -b html docs docs/_build/html  # docs site
```

The tests never touch the network: they stub HTTP with
[`responses`](https://github.com/getsentry/responses) and serve small answers
shaped like the portal's (`tests/fixtures`, with synthetic numbers; see its
`NOTICE.md`). One optional smoke test calls the real portal; it is deselected
by default and runs with `uv run pytest -m live --no-cov`.

In a clone, `uv sync` uses Python 3.12, set in `.python-version`.

## Citation

If you use this package, please cite it (see CITATION.cff):

> Morão, H. (2026). *snb-client* (version 0.4.0). https://github.com/hmorao95/snb-client

Please also credit the underlying data source, the Swiss National Bank.

## Data and terms

The MIT License covers this code only, not the data. The data come from the
Swiss National Bank's data portal. The SNB's copyright notice
(<https://www.snb.ch/en/srv/disclaimer_copyright>, read 11 December 2026)
allows its information and data to be saved, translated (with reference to
the source), transmitted or otherwise used **for non-commercial purposes**
compatible with their purpose. It grants no commercial licence; ask the SNB
before commercial use. Where data clearly derive from outside sources (the
portal names some, such as the Federal Statistical Office), you must respect
their copyright and obtain the right of use from that source yourself. The
SNB's liability notice (<https://www.snb.ch/en/srv/disclaimer_liability>)
also applies.

Credit the source, for example: "Source: Swiss National Bank (SNB),
data.snb.ch". The package ships no data; the test fixtures copy the shape of a
few answers with synthetic numbers and are left out of the published package.
Not affiliated with or endorsed by the Swiss National Bank.
