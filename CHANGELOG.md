# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-12-26

### Fixed

- `get_data`, `get_data_raw`, `to_csv`, `to_excel`, `to_parquet` and the
  matching commands lost whole series when `start` or `end` was given without
  `dim_sel`, or when `dim_sel` left a dimension out, although the
  documentation promised all of its items. Once a request carries any filter,
  the portal returns only its default items for each dimension the request does
  not name. With a start date the exchange-rate cube `devkum` came back with 28
  of its 54 series (no end-of-month rates), and the banks' balance sheet
  `BSTA@SNB.JAHR_U.BIL.AKT.TOT` with 48 of 54 (no US dollar, no other
  currencies). No warning was logged. The first run of `update_csv` with such a
  `dim_sel` was affected too. The client now names every item of the dimensions
  you leave out. Cubes whose default is every item (`rendoblim`) were complete.
  Wrong since 0.1.0.
- `end` without `start` returned nothing, or only the most recent periods,
  instead of the history up to that date. Wrong since 0.1.0.
- Values of data warehouse cubes were too small for the unit they were
  labelled with: by a factor of 1,000 for the banking statistics (thousands of
  francs labelled `CHF`), and by 1,000,000 for the foreign exchange turnover
  cube `BIZ@SNB.DDUM.FXD.FET.SPT` (millions of dollars labelled `USD`). The
  portal sends the magnitude in a separate field, `scale`, which the client
  ignored and the documentation wrongly called a display hint. Values are now
  multiplied by ten to the power of the scale and agree with the `unit`
  column. Table cubes (`devkum`, `rendoblim`) name the magnitude in the unit
  and do not change; neither does `get_data_raw`. Wrong since 0.1.0.
- `update_csv` mixed two languages in one series when a file was updated with
  another `lang` than it was made with (for example without `--lang de` on the
  second run): the rows of the last two years got the new labels and units,
  were reported as revised although no number had changed, and could end up
  before the older rows. The language is now kept in the `.snb.json` file, and
  another one raises a `ValueError` that names both. The rows of a CSV are
  ordered by cube, series and date, so a label the SNB renames no longer puts
  recent rows before older ones. Wrong since 0.1.0.
- On Windows, `snb data`, `snb dimensions` and `snb topics` wrote a blank line
  after every row when their output was redirected to a file. The numbers were
  right.

### Changed

- **The numbers of warehouse cubes change** (see above). `update_csv` refuses,
  with a `ValueError`, to update a CSV whose stored values lack the scale, so
  a file never mixes both magnitudes.
- After the upgrade, the first `update_csv` of an existing file downloads each
  cube once even if the SNB has not republished it, to check the stored
  values and labels. A file whose labels or units differ from the portal's
  current ones (another language, or a label renamed by the SNB) is then
  refused. Entries in the `.snb.json` file are now objects
  (`{"published": ..., "lang": ...}`); files of earlier versions are read as
  before.
- That first `update_csv` also logs a warning that names the items of the cube
  the file holds no series for, since a `dim_sel` that left out a dimension lost
  some (see above). An update that downloads a cube logs the same warning when
  `dim_sel` asks for items the file lacks; they used to be ignored silently.
- A call with `start`, `end` or `dim_sel` costs one more small request, for the
  cube's dimensions (cached like any other answer when you use a cache).
- Such a call now names every item, so its address is long for a cube with many
  items, and the portal's firewall refuses very long addresses (one of 4,200
  characters was refused, one of 324 was not). The call then raises
  `SNBBlockedError`, whose message says what to do: name fewer items, or fetch
  the whole cube without a filter.
- A `dim_sel` that names a dimension the cube does not have raises a
  `ValueError` that lists the cube's dimensions.
- A `scale` that is not a whole number raises a `ValueError` rather than
  giving a wrong value.

### Files to fetch again

- Files written by `to_csv`, `to_excel` or `to_parquet` (or their commands)
  with `start` or `end` and without a `dim_sel` that names every dimension:
  export them again.
- Files written with a `dim_sel` that leaves out a dimension, CSV files of
  `update_csv` included: `update_csv` refreshes only the series a file already
  holds, so delete the file and create it again. A CSV that `update_csv`
  created without `dim_sel` holds every series.
- Every stored file with values of a warehouse cube (an id with `@`), however
  it was made: delete it and fetch it again. Multiplying the `value` column by
  1,000 (or by 1,000,000 for the turnover cube) gives the same numbers.
  `update_csv` alone cannot repair a file, since it rewrites only the last two
  years.
- CSV files updated with another language than the one they were made with
  (look for two descriptions of one `series_key`): delete the file and fetch
  it again. Their numbers are right.

## [0.3.0] - 2026-12-24

### Fixed

- With a cache (`cache_dir`, off by default), `update_csv` could store old
  data as the new publication: when the same data request had been cached
  before the SNB published, it took the cached answer but recorded the new
  publication stamp, so later runs skipped the cube as unchanged and the new
  figures stayed missing until the next publication. `force=True` read the
  cache too. `update_csv` now always downloads from the portal. A CSV updated
  with a cache may lack figures: run `update_csv(path, force=True)` once.

### Changed

- `update_csv` runs on wrapkit's shared update, `wrapkit.incremental.update_frame`,
  instead of chaining `select_new`, `upsert` and `write_frame` itself. What
  it adds, keeps and returns is unchanged (the publication stamps, the
  look-back, the key, `value`, `unit` and `description` compared for
  revisions, the row order and the file's bytes), but a stored file with
  other columns than the tidy shape (an extra column added by hand) now raises
  `wrapkit.incremental.SchemaChangeError`; the extra column used to be dropped
  silently when the file was rewritten.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Nothing changes for users of this package: 0.11 adds a shared update engine (`wrapkit.incremental.update_frame`) that a later release may use.
- Require wrapkit 0.10 (`wrapkit>=0.10,<0.11`). Every answer the client receives is now recorded with its time and hashes, the client can record and replay snapshots, and files written through `wrapkit.io.write_frame` are now the same bytes on every run and OS (CSV with `\n` line endings).

## [0.2.0] - 2026-12-18

### Changed

- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `SNBClient` is built on wrapkit's `BaseClient`, which now provides the
  session handling (`close`, `with`), the User-Agent, the timeout, the
  retries, the throttle and the opt-in cache. The constructor, methods,
  return values, exceptions and their messages, the limit, the request log
  line and the CLI are unchanged. Small differences:
  - `repr(client)` shows the timeout and language
    (`SNBClient(timeout=60.0, lang='en')`), and the client gains a `session`
    property and `user_agent` and `retries` attributes;
  - the User-Agent carries the installed distribution's version;
  - a transport error (`requests.ConnectionError`, ...) is re-raised as a
    copy of the same type, without the original chained to it;
  - cache files hold the whole answer in wrapkit's format under a key that
    includes the base URL, so answers cached by an earlier version are
    fetched once more; a cache hit is logged with its request line at
    DEBUG, as a request is, and the cache-hit line names the full URL
    instead of the path;
  - `base_url=""` falls back to the default URL.
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- The documentation is published to GitHub Pages, at
  <https://hmorao95.github.io/snb-client/>: the Docs workflow deploys the site
  on pushes to `main` instead of keeping it as a run artifact.
- Code moved to the standard wrapper layout (`cli.py`, `client.py`,
  `exceptions.py`, `models.py`): the Fire CLI (`SNBCLI`, `main`, `cli`) moved
  from `snb/__main__.py` to `snb/cli.py`, and `__version__` from the removed
  `snb/_version.py` to `snb/__init__.py`; `python -m snb` still works. The
  console script now targets `snb.cli:cli`. Public imports from `snb` are
  unchanged.
- Repository practices for contributors: pre-commit hooks are pinned to
  commit SHAs and now also check `pyproject.toml` (validate-pyproject),
  `uv.lock` (uv-lock) and the workflows (zizmor, actionlint,
  check-github-workflows); `.gitattributes` stores text with LF endings;
  `.editorconfig` and a pull request template were added; `CLAUDE.md` now
  only points to `AGENTS.md`, which gains "Writing for human readers" and
  "Code review" sections.

### Security

- The workflows' `actions/checkout` steps set `persist-credentials: false`,
  so the job token is not left in the checkout, and Dependabot waits until a
  release is 7 days old before proposing it (`cooldown`).

## [0.1.0] - 2026-12-11

### Added

- `SNBClient`, a typed wrapper over the Swiss National Bank data portal API
  (`https://data.snb.ch/api`), in English, German or French (`lang="en"`,
  `"de"` or `"fr"`), usable as a context manager. Table cubes
  (`/api/cube/{id}`) and data warehouse cubes (`/api/warehouse/cube/{id}`,
  ids with `@`) are both read.
- `get_data()`: a cube's data (`/data/json`) in the tidy shape shared with the
  author's other wrappers (`date`, `cube_id`, `series_key`, `description`,
  `value`, `unit`), with server-side `start` / `end` (`fromDate` / `toDate`)
  and `dim_sel` (`dimSel`, as a dict or the portal's text), `wide=True`
  (optionally `labels=True`) and `as_polars=True`. `get_data_raw()` returns
  the decoded answer; `dim_sel_text()` renders a selection.
- `dimensions()` and `dimensions_frame()`: a cube's dimensions and items, with
  their group labels (`/dimensions`).
- `last_update()`: a cube's edition and publication stamps (`/lastUpdate`),
  never cached.
- `topics()` and `cube_info()`: the portal's topic list and a cube's title,
  source and notes (table cubes only), from endpoints of the portal's own
  web page.
- `to_csv()`, `to_excel()` and `to_parquet()`, written through
  `wrapkit.io.write_frame`.
- `update_csv()`: incremental updates that skip cubes whose publication stamp
  is unchanged (kept in `<name>.csv.snb.json`) and re-check a two-year
  look-back for revisions.
- Optional on-disk cache (off by default; six hours), retries with backoff, a
  one-request-per-second throttle (`RATE_LIMIT`; no published limit), and
  `SNBBlockedError` for the portal firewall's error page.
- `SNBError`, `SNBHTTPError`, `CubeNotFoundError` and `SNBBlockedError`.
- The `snb` command line (python-fire): `data`, `dimensions`, `last-update`,
  `info`, `topics`, `to-csv`, `to-excel`, `to-parquet`, `update-csv`, with
  `--lang`, `--log-level`, `--log-file`, `--requests-per-second`,
  `--cache-dir` and `--no-cache`.
- Network-free test suite on fixtures shaped like the portal's answers (with
  synthetic numbers), one optional live smoke test, Sphinx docs, CI, docs and
  release-triggered publish workflows.

[Unreleased]: https://github.com/hmorao95/snb-client/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/hmorao95/snb-client/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hmorao95/snb-client/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/snb-client/compare/a8c4cfe4dbb2...v0.2.0
[0.1.0]: https://github.com/hmorao95/snb-client/tree/a8c4cfe4dbb2
