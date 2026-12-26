# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`snb-client` (import name `snb`, command `snb`) is a small, typed Python
wrapper around the Swiss National Bank (SNB) data portal API
(`https://data.snb.ch/api`; the portal is <https://data.snb.ch/en>). The SNB
publishes its statistics as cubes; the API serves a cube's data, dimensions
and publication stamp. The client returns typed models and the tidy long
DataFrame shared with the author's other wrappers, with server-side period and
item filters, a wide pivot, CSV/Excel/Parquet export, incremental updates that
skip unchanged cubes, an opt-in on-disk cache and a python-fire CLI.

Layout:

- `src/snb/`: the package.
  - `client.py`: `SNBClient`, a subclass of wrapkit's `BaseClient` (which
    brings the session, `close` and `with`, the User-Agent, timeout,
    retries, the throttle and the opt-in cache), with the portal's own parts
    declared as settings and hooks (`_throttle_key`, `_repr_fields`,
    `_announce`, `_check`, `_cacheable`), the `_get` choke point, plus the
    tidy, selection and incremental helpers and `dim_sel_text`.
  - `models.py`: frozen dataclasses `LastUpdate`, `Dimension`,
    `DimensionItem`, `CubeInfo`, and the timestamp parser `portal_stamp`.
  - `exceptions.py`: `SNBError` and its subclasses.
  - `cli.py`: the Fire CLI (`SNBCLI`; `main`, which returns the command's
    value for callers and tests; `cli`, the console-script entry point, which
    returns `None` so a successful command exits 0 and switches redirected
    stdout/stderr to UTF-8).
  - `__main__.py`: only calls `snb.cli.cli`, so `python -m snb` works.
  - `__init__.py`: re-exports the public API and defines `__version__`;
    `py.typed` marks the package typed.
- `tests/`: network-mocked pytest suite; `tests/fixtures/` holds answers
  shaped like the portal's (structure recorded 2026-12-11, synthetic numbers;
  see its `NOTICE.md`). `tests/test_live.py` is the one live smoke test,
  deselected by default.
- `docs/`: the Sphinx site (built in CI, published to GitHub Pages).
- `examples/`: runnable examples (they call the live portal).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
from PyPI (`wrapkit>=0.11,<0.12` in `pyproject.toml`): the client base class
(`wrapkit.client.BaseClient`), the package logger and CLI logging, the CLI runner (`wrapkit.cli.run`) and `as_text`, the disk cache,
retries, the throttle and the User-Agent, the tidy shape's column
order/dtypes/sort, period starts (`period_start`), polars conversion, the
incremental helpers (`read_existing`, `select_new`, `upsert`) and every file
write (`wrapkit.io.write_frame`; write files only through it). The source is
not SDMX, so `wrapkit.sdmx` is not used. Fix shared bugs in wrapkit, release
it to PyPI, then raise the bound here. These stay here: request building, the
cube-id routing (table or warehouse), response parsing, the period-label rule
(including half-years), the `dimSel` syntax and the publication-stamp state
file.

## Setup

Managed with [uv](https://docs.astral.sh/uv/). One command:

```bash
uv sync
```

`.python-version` pins the local environment to Python 3.12, the minimum
supported version. CI sets `UV_PYTHON` for each job (3.12 for the checks,
3.12 and 3.13 for the tests). Keep that variable.

On Windows, deep checkout paths break mypy and deptry ("filename too long"):
run `git config core.longpaths true`, and if needed point uv at a short
environment path with `UV_PROJECT_ENVIRONMENT`.

Run anything through `uv run`:

```bash
uv run snb dimensions devkum
uv run python -m snb --help
```

The portal is public: no API key or other secret is needed, for live use or
for the tests.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION == README
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html   # docs build, warnings are errors
uv lock --check
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`) and deselects the `live` test; run that one with
`uv run pytest -m live --no-cov` (four small requests). The docs build runs
in its own workflow (`.github/workflows/docs.yml`). `docs/usage.md` mirrors
the README from "Usage" to "Errors": keep them in step when a feature changes.

`uvx pre-commit run --all-files` runs the same tools as hooks (install them
once with `uvx pre-commit install`), plus checks of `pyproject.toml`
(`validate-pyproject`), of `uv.lock` (`uv-lock`) and of the workflows
(`zizmor`, `actionlint`, `check-github-workflows`). Every hook is pinned to a
commit SHA; keep the ruff and codespell hooks at the versions in `uv.lock`.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.
German words from the API that codespell mistakes for typos go in
`[tool.codespell] ignore-words-list`.

## Conventions

- **Docstrings**: Google style: a summary line, an explanatory paragraph where
  useful, then `Args:` / `Returns:` / `Raises:`. `interrogate` and the ruff
  `D`/`DOC` rules enforce this. Comment non-obvious lines.
- **Typing**: `mypy --strict` and `ty check` must pass; annotate everything.
  `from __future__ import annotations` is on.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff
  `EM`). Package errors derive from `SNBError`; an unknown cube is
  `CubeNotFoundError` (an `SNBHTTPError`), the firewall page
  `SNBBlockedError`, any other refused request `SNBHTTPError`; a malformed
  success answer or a bad argument is a `ValueError`.
- **HTTP**: every request goes through the single `SNBClient._get` choke point,
  which adds `Accept` and calls `BaseClient._send`: cache lookup, retries with
  the shared `Throttle` (`RATE_LIMIT`, one request per second, no published
  limit; `_throttle_key` shares it per host) and the wrapkit User-Agent
  (`force_user_agent`: even through a caller's session), UTF-8, then
  `SNBClient._check` (error mapping, firewall page first; a 404 passes so
  `_get` can name the cube), then the cache store, which `_cacheable` limits
  to successful JSON answers. `_announce` logs the URL-encoded query.
  `lastUpdate` and the application properties are never cached, nor is
  anything `update_csv` downloads (it records the stamp with the data).
- **Cache**: off by default (`cache_dir=None`, the owner's choice). A caller
  opts in with a folder or wrapkit's `DEFAULT_CACHE_DIR` (`~/.cache/snb`);
  six-hour TTL, whole answers stored in wrapkit's format. Keep the default
  off.
- **Bot protection**: never retry, spoof or otherwise try to get past the
  portal's firewall. Detect its page and raise `SNBBlockedError`.
- **Secrets**: none are needed today. If credentials are ever required, read
  them from environment variables; never commit, log or cache them.
- **Line length**: formatter targets 88; `E501` allows up to 150.
- **Imports**: fire is imported lazily (inside wrapkit's `run`) on purpose.

## Writing for human readers

- Comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are read later by people who were not in the session that
  wrote them. Write for them.
- Base public text on the final code and on facts you checked. Start with the
  behaviour a user sees or the problem being fixed, then the implementation,
  and use the real names of functions, files and parameters.
- Leave out rejected approaches, intermediate edits, tool use, commands run
  locally, branch or draft status and session history, unless the reader
  needs them to understand the change.
- In a PR description, say what changed and why, plus what a reviewer must
  know that CI cannot show (a live API run, a decision about the data terms).
  Do not list the checks CI already runs.
- Keep existing comments that are still useful; change them only when the
  code change makes them wrong.
- Before finishing, reread every text you changed as a reader without the
  session's context would.

## Code review

- Be thorough: report bugs, regressions, weak or missing tests, unclear code,
  needless complexity and departures from this guide.
- Number the findings, order them by severity, cite the file and line, and
  mark each one blocking or non-blocking.
- Review the change, not the repository: do not report unrelated issues that
  were already there. Rules meant for agents' workflow do not apply to human
  authors.

## API, as found (verified 2026-12-11)

About 35 small live requests, spaced at least two seconds apart, were made
on 2026-12-11 to establish this; the portal has no public API reference page that a non-browser client can read
(`https://data.snb.ch/en/help_api` is a JavaScript app). Endpoint shapes were
cross-checked with the CRAN packages `SNBdata` and `bbk`.

**Documented API** (base `https://data.snb.ch`):

| Path | Answer |
|---|---|
| `api/cube/{cube}/data/json/{lang}` | `{"timeseries": [{"header": [{"dim", "dimItem"}...], "metadata": {"key", "frequency", "scale", "unit"?}, "values": [{"date", "value"}...]}]}` |
| `api/cube/{cube}/data/csv/{lang}` | `;`-separated, quoted, UTF-8 with BOM: `"CubeId";"x"`, `"PublishingDate";"2026-12-01 14:30"`, a blank line, then `"Date";"D0";"D1";"Value"` with item codes. Not used by the client (the JSON carries labels and units). |
| `api/cube/{cube}/dimensions/{lang}` | `{"cubeId", "dimensions": [{"id", "name", "dimensionItems": [...]}]}`; items nest in groups (`{"id": "D1_0", "name": "Europe", "dimensionItems": [...]}`); only leaves are data items |
| `api/cube/{cube}/lastUpdate` | `{"editionDate": "20261201_1430", "publicSinceDate": "20261201_1430"}` (Swiss local time, no zone) |
| `api/warehouse/cube/{id}/...` | the same four for warehouse cubes; the id's `@` is written `.` in the path (`BSTA.SNB.JAHR_U.BIL.AKT.TOT`), while data keys keep `@` |

- Query parameters on `data`: `fromDate`, `toDate`, `dimSel`. Dates in any
  precision are accepted and matched to the containing period
  (`fromDate=2026-09-15` keeps `2026-09` of a monthly cube;
  `fromDate=2026&toDate=2026-02` works). `dimSel=D0(M0),D1(EUR1,USD1)`.
- With no query parameter at all, every series and the full history come back.
  **With any query parameter, a dimension that `dimSel` does not name keeps
  only the portal's default items** (checked 2026-12-25): with `fromDate`
  alone, `devkum` returned 28 of its 54 series (no end-of-month rates) and
  `BSTA@SNB.JAHR_U.BIL.AKT.TOT` 48 of 54 (no US dollar, no other currencies);
  `dimSel=D1(EUR1,USD1)` on `devkum` returned the monthly averages only. For
  some cubes the default is every item (`rendoblim`), so do not check the rule
  on those. Naming every item of every dimension returns all the series, which
  `_whole_selection` does from the cube's `dimensions` (checked on both cubes:
  54 series, with the values of the unfiltered answer).
- **The firewall refuses very long addresses**: `devkum` with every item named
  (324 characters) was answered, the same request with the items repeated up to
  4,200 characters got the firewall page with HTTP 400 (checked 2026-12-26). The
  limit in between is not known, and the client has no fallback.
- **With a query parameter but no `fromDate`, only the last 13 periods come
  back** (seen with `dimSel`: rendoblim 2024-07 to 2025-07 instead of 1988
  onwards; `devkum` with `toDate=2020` alone returned series without values);
  `fromDate=1000` (and `1900`) return the full history, so the client sends
  `fromDate=1000` with `dim_sel` or `end` when `start` is not given.
- `lang`: `en`, `de`, `fr` verified. `it` (and presumably any other code) is
  answered in German with HTTP 200.
- Period labels in `values[].date`: `2024` (annual, `P1Y`), `2025-Q3`
  (quarterly, `P3M`), `2024-01` (monthly, `P1M`). Daily cubes were not
  probed; `YYYY-MM-DD` is assumed. Half-years were not seen; `YYYY-H1` and
  `YYYY-S1` are read in case.
- `metadata.key` is `EPB@SNB.{cube}{codes}` for tables and
  `BSTA@SNB....{codes}` for warehouse cubes; the codes in braces are in
  dimension order. `unit` may be missing (`gdpap`). `scale` is `""` (table
  cubes, whose unit or label names the magnitude) or a digit string: the power
  of ten the values are given in. Warehouse banking cubes send `"3"` with unit
  `CHF`, `BIZ@SNB.DDUM.FXD.FET.SPT` `"6"` with unit `USD`. Checked 2026-12-25:
  the total of all banks in `BSTA@SNB.JAHR_U.BIL.AKT.TOT` has the digits of
  the published CHF 3,191.3 billion for 2025, divided by 1,000. `_to_tidy`
  applies it per series; `get_data_raw` does not.
- Header labels join groups and item with `" - "`
  (`"Europe - EUR 1"`); the item name itself may contain an en dash
  (`"United States – USD 1"`).
- `value` may be `null`.

**Errors and quirks**:

- Unknown cube: HTTP 404, body `{"code":"404","message":"Table nosuchcube not
  found"}` served as `text/plain;charset=UTF-8`.
- Unknown `dimSel` item: HTTP 200 with `{"timeseries":[]}`. A period window
  with no data: each series with `"values": []`.
- Firewall: a request it dislikes (seen for the portal's topic endpoint called
  without `pageViewTime`) gets HTTP 400 with a trilingual HTML "Technischer
  Fehler / Erreur Technique / Technical Error" page (`<base
  href="/error_path/">`). Detected by content type plus those markers.
- No CORS-relevant or rate headers; no `Retry-After` was seen. Answers carry
  an `ETag` and a session cookie (`AL_SESS-S`), which the client ignores.

**Portal-internal endpoints** (used by the web page, undocumented, may
change):

- `json/application/properties` gives `pageViewTime` (`"20261211_170257"`).
- `json/topic/getTopicsWithRootSubTopics?lang=en&pageViewTime=...&cache=true`:
  the topic tree with first-level entries (`rootSubTopicType` `DATA`, `NOTES`
  or `TEXTS`; `cubeId`, `chartId` or `docId`). On 2026-12-11 it named 20 cube
  ids and 13 chart ids; there is no endpoint that lists every cube.
- `json/table/getCubeInfo?cubeId=...&lang=...&isWarehouse=false&pageViewTime=...`:
  `title`, `publishingTitle`, `publicSinceDate` (ISO date), `unit`,
  `frequencySpecification`, `source`, `labelAmendments` (HTML notes). The
  warehouse form (`isWarehouse=true` with the dotted id) got the firewall page
  (HTTP 400), so `cube_info` refuses warehouse ids.

**Limits and terms**: no published rate limit (none on the portal or in the
SNB's terms); the client sends one request per second. The SNB's copyright
notice (<https://www.snb.ch/en/srv/disclaimer_copyright>) allows saving,
transmitting and using its data for non-commercial purposes with reference to
the source; third-party data need the third party's permission.

## Tests

- Never hit the network. Register routes with `responses` through
  `tests/conftest.py`'s `add_route` (path below the base URL, an optional
  exact query); unregistered URLs fail the test.
- Fixtures copy the portal's structure with synthetic numbers. Do not commit
  real SNB values: the SNB's terms are non-commercial, this repo is MIT. A
  test that needs another answer edits a `load()`ed fixture in memory.
- CLI tests drive `snb.cli.main([...])` with an argv list.
- `tests/conftest.py` loads `wrapkit.testing` (`pytest_plugins`); its
  autouse fixtures turn on `wrapkit_sleeps` (sleeps recorded, not slept; the
  clock moves only by them; the `sleeps` fixture returns them),
  `wrapkit_fresh_throttles` (fresh throttle history) and `isolated_home` (the
  default cache under a temporary home); `cli_logger_fixture` undoes any CLI
  logging setup after each test.
- Add tests for every new behavior; keep coverage healthy.

## Dependencies

- Add runtime deps with `uv add <pkg>`; dev/typing deps go in the `dev`/`typing`
  groups in `pyproject.toml`.
- A dependency used only at runtime by pandas (e.g. `pyarrow`) must be added to
  `[tool.deptry.per_rule_ignores] DEP002`, since it is not imported directly.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, the SNB's
conditions (non-commercial use, the SNB cited as the source, third-party
rights) are stated, and no data is shipped in the package (the sdist and wheel
leave `tests/` out).

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green. Reference issues with `Closes #N`.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): after merging to `main`,
  1. move the `[Unreleased]` changelog items under a new `## [X.Y.Z] - <date>`
     section and update the compare links at the bottom;
  2. bump the version in **`pyproject.toml`**, **`CITATION.cff`** (`version` and
     `date-released`), **`src/snb/__init__.py`** (`__version__`), the README
     citation line, and **`uv.lock`** (`uv lock`);
  3. commit, push, wait for CI;
  4. `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Releases publish to PyPI as `snb-client`: publishing a GitHub release runs
  `.github/workflows/publish.yml` (there is no manual trigger), which checks
  that the tag, `pyproject`, `CITATION` and `__version__` agree, then runs
  `uv build` and `uv publish` through PyPI Trusted Publishing (needs the
  Trusted Publisher and the `pypi` environment). Actions are pinned to commit
  SHAs; Dependabot keeps them current.
