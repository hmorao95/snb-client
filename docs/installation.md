# Installation

Requires Python 3.12 or newer.

```bash
uv add snb-client
# or
pip install snb-client
```

To work on the package itself, clone it and let uv create the environment:

```bash
git clone https://github.com/hmorao95/snb-client.git
cd snb-client
uv sync
uv run snb dimensions devkum
```

## Optional extras

`as_polars=True` needs [polars](https://pola.rs/), an optional extra:

```bash
uv add "snb-client[polars]"
# or
pip install "snb-client[polars]"
```

`pyarrow` (Parquet export) is a regular dependency; Excel export uses
`openpyxl`, which comes with `wrapkit`.

## No API key

The SNB data portal is public: no key or other secret is needed, for live use
or for the test suite.

## Building these docs

```bash
uv run --group docs sphinx-build docs docs/_build/html
```

Then open `docs/_build/html/index.html`.
