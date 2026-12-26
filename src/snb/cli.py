"""
This module provides the command-line interface for the :mod:`snb` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`SNBCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. ``--lang``, ``--log-level``, ``--log-file``,
``--requests-per-second``, ``--cache-dir`` and ``--no-cache`` are constructor
flags shared by every subcommand.

Examples:
    A cube's dimensions and items, and its publication stamp::

        snb dimensions devkum
        snb last-update devkum

    Data to stdout, or to a CSV / Excel / Parquet file::

        snb data devkum --dim-sel "D0(M0),D1(EUR1,USD1)" --start 2024
        snb data rendoblim --start 2020 --wide
        snb to-csv fx.csv devkum --dim-sel "D0(M0),D1(EUR1)"
        snb to-excel yields.xlsx rendoblim
        snb to-parquet banks.parquet BSTA@SNB.JAHR_U.BIL.AKT.TOT

    Keep a CSV up to date incrementally (skips cubes not republished)::

        snb update-csv fx.csv devkum --dim-sel "D0(M0),D1(EUR1)"
        snb update-csv fx.csv

    Discovery: the portal's topics, and a cube's title and notes::

        snb topics
        snb info rendoblim

    German labels, progress on stderr and a full debug log::

        snb --lang de dimensions devkum --log-level info --log-file snb.log
"""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For rewrapping redirected output as UTF-8
import sys  # For the standard streams
from typing import TYPE_CHECKING, Any  # For type hints

import requests  # For catching request errors to report them cleanly
from wrapkit.cli import as_text, run  # For text arguments and running Fire
from wrapkit.log import configure_logging, package_logger  # For handlers and logger

from snb.client import DEFAULT_LOOKBACK_DAYS, SNBClient  # For the look-back and client
from snb.exceptions import SNBError  # For catching the package's errors

if TYPE_CHECKING:
    import pandas as pd  # For the frame type
    from wrapkit.cache import CacheDir  # For the cache directory type

# The package logger (the client logs to it); the CLI attaches its handlers here.
_log = package_logger("snb")

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_snb_cli_handler"

# Boolean flags, pinned to ``True`` so a bare flag works in any position
# (``snb data --wide devkum``, ``snb --no-cache data ...``).
_BOOL_FLAGS = ("wide", "labels", "force", "no_cache")


def _names(values: tuple[Any, ...]) -> list[str]:
    """
    This function flattens the positional cube ids Fire hands over into a list of text.

    Fire reads ``snb update-csv f.csv a,b`` as one tuple argument rather than
    two ids, so nested tuples and lists are unpacked.

    Args:
        values: The positional ids, each an id or a tuple/list of ids.

    Returns:
        The ids, in order, as text.
    """
    flat: list[str] = []
    for value in values:
        if isinstance(value, (tuple, list)):
            flat.extend(str(v) for v in value)
        else:
            flat.append(str(value))
    return flat


def _dim_sel(value: Any) -> str | dict[str, Any] | None:
    """
    This function reads the ``--dim-sel`` flag.

    Fire passes ``"D0(M0),D1(EUR1)"`` through as text, but reads
    ``{D0: M0}`` as a dict, so both are accepted.

    Args:
        value: What Fire parsed.

    Returns:
        The selection, or ``None`` when the flag is absent.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return ",".join(str(v) for v in value)
    return str(value)


def _lookback_days(value: Any) -> int:
    """
    This function validates the ``--lookback-days`` flag as a whole number of days.

    Args:
        value: What Fire parsed (an int, or text it could not read as one).

    Returns:
        The number of days.

    Raises:
        ValueError: If ``value`` is not a whole number.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    msg = f"--lookback-days must be a whole number of days, got {value!r}."
    raise ValueError(msg)


def _csv_text(frame: pd.DataFrame) -> str:
    """
    This function renders a frame as the CSV text a command prints.

    The lines end in a plain newline: the output stream turns it into the
    system's line end, and the Windows line ends pandas writes would become
    a blank line after every row. Fire adds the last newline.

    Args:
        frame: The rows to print.

    Returns:
        The CSV text, without a final newline.
    """
    text = frame.to_csv(index=False, date_format="%Y-%m-%d", lineterminator="\n")
    return text.removesuffix("\n")


class SNBCLI:
    """This class queries the Swiss National Bank data portal from the command line."""

    def __init__(
        self,
        lang: str = "en",
        log_level: str = "WARNING",
        log_file: str | None = None,
        requests_per_second: float | None = None,
        cache_dir: str | None = None,
        no_cache: bool = False,
    ) -> None:
        """
        This method captures options shared by every subcommand and sets up logging.

        Args:
            lang: Language of labels and metadata (``en``, ``de`` or ``fr``).
            log_level: Console log threshold: ``DEBUG``, ``INFO``, ``WARNING``
                (default, quiet) or ``ERROR``. Log lines go to stderr, so command
                output on stdout stays clean.
            log_file: Append a full DEBUG log with timestamps to this file.
            requests_per_second: Request rate; default one per second, the
                most allowed. A slower rate is fine; a faster one is an error.
            cache_dir: Cache answers in this directory (off by default).
            no_cache: Do not use a cache, even with ``--cache-dir``.
        """
        configure_logging(
            _log, log_level, str(log_file) if log_file else None, flag=_CLI_HANDLER_FLAG
        )
        # Stored privately so Fire does not expose them as their own subcommands.
        self._lang = str(lang)
        self._requests_per_second = requests_per_second
        self._cache_dir = cache_dir
        self._no_cache = no_cache

    def _client(self) -> SNBClient:
        """
        This method builds a client configured with the shared options.

        Returns:
            A new :class:`SNBClient`.
        """
        cache_dir: CacheDir = None
        if self._cache_dir and not self._no_cache:
            cache_dir = str(self._cache_dir)
        return SNBClient(
            lang=self._lang,
            requests_per_second=self._requests_per_second,
            cache_dir=cache_dir,
        )

    def dimensions(self, cube: str) -> str:
        """
        This method shows a cube's dimensions and items as CSV text.

        Args:
            cube: The cube id.

        Returns:
            One CSV row per item: dimension id and name, item id, name and
            full label.
        """
        with self._client() as client:
            frame = client.dimensions_frame(str(cube))
        return _csv_text(frame)

    def last_update(self, cube: str) -> dict[str, str]:
        """
        This method shows when a cube was last edited and published.

        Args:
            cube: The cube id.

        Returns:
            The cube id and its edition and publication times (Swiss time).
        """
        with self._client() as client:
            stamp = client.last_update(str(cube))
        return {
            "cube_id": stamp.cube_id,
            "edition": stamp.edition.isoformat(sep=" "),
            "public_since": stamp.public_since.isoformat(sep=" "),
        }

    def info(self, cube: str) -> dict[str, str]:
        """
        This method shows a table cube's title, publication, unit, frequency, source and notes.

        Args:
            cube: The cube id.

        Returns:
            The cube's descriptive metadata, one field per line.
        """
        with self._client() as client:
            info = client.cube_info(str(cube))
        fields = {
            "cube_id": info.cube_id,
            "title": info.title,
            "publication": info.publishing_title or "",
            "public_since": info.public_since.isoformat() if info.public_since else "",
            "unit": info.unit or "",
            "frequency": info.frequency or "",
            "source": info.source or "",
        }
        fields.update({f"note_{i}": note for i, note in enumerate(info.notes, 1)})
        return fields

    def topics(self) -> str:
        """
        This method lists the portal's topics and their entry points as CSV text.

        Returns:
            One CSV row per entry: topic id and title, entry title, kind and
            its cube, chart or document id.
        """
        with self._client() as client:
            frame = client.topics()
        return _csv_text(frame)

    def data(
        self,
        cube: str,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | None = None,
        wide: bool = False,
        labels: bool = False,
    ) -> str:
        """
        This method fetches a cube's data and returns it as CSV text (printed to stdout).

        Args:
            cube: The cube id.
            start: First period (``2020``, ``2020-Q2``, ``2020-06``, a date).
            end: Last period; a period covers all of it.
            dim_sel: Items to keep, as ``"D0(M0),D1(EUR1,USD1)"``.
            wide: Pivot to one column per series.
            labels: With ``--wide``, name columns by description.

        Returns:
            The data rendered as CSV text.
        """
        with self._client() as client:
            frame = client.get_data(
                str(cube),
                start=as_text(start),
                end=as_text(end),
                dim_sel=_dim_sel(dim_sel),
                wide=wide,
                labels=labels,
            )
        return _csv_text(frame)

    def to_csv(
        self,
        output: str,
        cube: str,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | None = None,
        wide: bool = False,
    ) -> str:
        """
        This method writes a cube's data to a CSV file (``snb to-csv PATH CUBE``).

        Args:
            output: Destination CSV path.
            cube: The cube id.
            start: First period.
            end: Last period.
            dim_sel: Items to keep (see ``data``).
            wide: Pivot to one column per series.

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_csv(
                output,
                str(cube),
                start=as_text(start),
                end=as_text(end),
                dim_sel=_dim_sel(dim_sel),
                wide=wide,
            )
        return f"Wrote {rows} rows to {output}"

    def to_excel(
        self,
        output: str,
        cube: str,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | None = None,
        wide: bool = False,
    ) -> str:
        """
        This method writes a cube's data to an Excel workbook (``snb to-excel PATH CUBE``).

        Args:
            output: Destination ``.xlsx`` path.
            cube: The cube id.
            start: First period.
            end: Last period.
            dim_sel: Items to keep (see ``data``).
            wide: Pivot to one column per series.

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_excel(
                output,
                str(cube),
                start=as_text(start),
                end=as_text(end),
                dim_sel=_dim_sel(dim_sel),
                wide=wide,
            )
        return f"Wrote {rows} rows to {output}"

    def to_parquet(
        self,
        output: str,
        cube: str,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | None = None,
        wide: bool = False,
    ) -> str:
        """
        This method writes a cube's data to a Parquet file (``snb to-parquet PATH CUBE``).

        Args:
            output: Destination ``.parquet`` path.
            cube: The cube id.
            start: First period.
            end: Last period.
            dim_sel: Items to keep (see ``data``).
            wide: Pivot to one column per series.

        Returns:
            A status line naming the file written.
        """
        with self._client() as client:
            path = client.to_parquet(
                output,
                str(cube),
                start=as_text(start),
                end=as_text(end),
                dim_sel=_dim_sel(dim_sel),
                wide=wide,
            )
        return f"Wrote {path}"

    def update_csv(
        self,
        path: str,
        *cubes: str,
        dim_sel: str | None = None,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        force: bool = False,
    ) -> str:
        """
        This method incrementally updates a tidy CSV in place.

        Args:
            path: The CSV to create or extend.
            *cubes: Cubes to refresh; defaults to those already in the file.
            dim_sel: Items to keep for cubes not yet in the file.
            lookback_days: Days before the last stored date that are
                re-checked for revisions.
            force: Download even when a cube was not republished.

        Returns:
            A status line with the number of observations added or revised.
        """
        wanted = _names(cubes) or None
        days = _lookback_days(lookback_days)
        with self._client() as client:
            changed = client.update_csv(
                path, wanted, dim_sel=_dim_sel(dim_sel), lookback_days=days, force=force
            )
        return f"Added or revised {len(changed)} observations in {path}"


def main(argv: list[str] | None = None) -> Any:
    """
    This function is the entry point for the ``snb`` console script.

    Args:
        argv: Optional argument list; defaults to ``sys.argv`` when ``None``.
            Passing a list lets tests drive the CLI without touching argv.

    Returns:
        Whatever the invoked subcommand returns (also printed by Fire).

    Raises:
        SystemExit: With code 1 after printing a concise message for an expected
            error (portal failure, network failure, unknown cube, invalid
            arguments, an output path that cannot be written).
    """  # ruff: ignore[extraneous-docstring-exception] - raised by wrapkit's run
    return run(
        SNBCLI,
        name="snb",
        logger=_log,
        expected=(SNBError, ValueError, requests.RequestException, OSError),
        argv=argv,
        bool_flags=_BOOL_FLAGS,
    )


def _utf8_pipes() -> None:
    """
    This function writes UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so French and German labels piped to another program or
    redirected to a file arrive garbled. An interactive console is left alone:
    Python already writes Unicode to it. The original streams are changed, as
    colorama (imported with colorlog) wraps ``sys.stdout`` on Windows and
    writes through to them.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """
    This function runs the ``snb`` console script (and ``python -m snb``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``, which would print a command's output a second time, to
    stderr, and exit with status 1. Fire has already printed it, so it is
    dropped here and a successful command exits 0. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
