"""
This module provides the HTTP client for the Swiss National Bank (SNB) data portal API.

The public entry point is :class:`SNBClient`. It wraps the portal's cube API
under ``https://data.snb.ch/api``: a cube's data (``/data/json``), its
dimensions (``/dimensions``) and its publication stamp (``/lastUpdate``), for
the portal's tables (``/api/cube/{id}``) and for its data warehouse cubes
(``/api/warehouse/cube/{id}``). Two endpoints of the portal's own web page
add discovery: the topic list and a cube's descriptive metadata. Results come
back as typed models or tidy :class:`pandas.DataFrame` objects.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For reading and writing the state file
import math  # For comparing stored values with rescaled ones
import re  # For parsing periods, series keys and dimSel
from decimal import Decimal  # For applying a scale without rounding noise
from pathlib import Path  # For the output and state file paths
from statistics import median  # For judging the stored values as a whole
from typing import TYPE_CHECKING, Any, Literal, overload, override  # For type hints
from urllib.parse import (
    urlencode,  # For the request log line
    urlsplit,  # For the throttle key's host
)

import pandas as pd  # For the DataFrames the client returns
import requests  # For the session, its responses and status codes
from wrapkit.client import BaseClient  # For the shared client base
from wrapkit.frames import as_polars as _to_polars  # For the polars conversion
from wrapkit.frames import (
    empty_tidy,  # For the empty tidy frame
    period_start,  # For the period start dates
    tidy_frame,  # For the shared tidy shape
)
from wrapkit.http import RateLimit, RetryPolicy  # For the request limit and retries
from wrapkit.incremental import (
    read_existing,  # For reading the stored CSV
    update_frame,  # For updating the CSV
)
from wrapkit.io import write_frame  # For the CSV/Excel/Parquet writers
from wrapkit.log import package_logger  # For the package logger

from snb.exceptions import (
    CubeNotFoundError,  # For an unknown cube
    SNBBlockedError,  # For the firewall's block page
    SNBError,  # For the package's base error
    SNBHTTPError,  # For other HTTP errors
)
from snb.models import (
    CubeInfo,  # For the cube metadata
    Dimension,  # For the dimension tree
    LastUpdate,  # For the last-update stamps
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping  # For argument types

    import polars as pl  # For the polars return type
    from wrapkit.cache import CacheDir  # For the cache directory type

DEFAULT_BASE_URL = "https://data.snb.ch"
DEFAULT_TIMEOUT = 60.0
# Cached answers stay fresh for six hours: most cubes change at most once a
# day, and the publication stamp is never cached.
DEFAULT_CACHE_TTL = 6 * 3600.0
# update_csv re-checks this many days before each series' last stored date for
# revisions: two years, enough for revised monthly and quarterly releases.
DEFAULT_LOOKBACK_DAYS = 730

#: The languages the portal answers in. It answers any other code (``it``)
#: in German without an error, so the client checks the code itself.
LANGUAGES = ("en", "de", "fr")

# The SNB publishes no request limit for the data portal or its API (none is
# stated on the portal or in the SNB's terms, read 2026-12-11), so the client
# keeps to one request per second. Every client of the same host shares this
# budget in the process.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    source=(
        "no published limit; client default (none is stated at "
        "https://data.snb.ch/en or https://www.snb.ch/en/srv/disclaimer_copyright, "
        "read 2026-12-11)"
    ),
)

# Retries for transient failures (429, 5xx, dropped connections). A numeric
# Retry-After is honoured in full up to two minutes; every attempt waits on
# the throttle. The firewall's 400 page is not retried.
RETRY_POLICY = RetryPolicy()

#: The dimension columns of the tidy shape, between ``date`` and ``value``.
TIDY_DIMS = ("cube_id", "series_key", "description")

#: The ``fromDate`` sent when ``dim_sel`` or ``end`` is given without ``start``:
#: without one, the portal answers a filtered request with only its last 13
#: periods.
FULL_HISTORY_FROM = "1000"

#: Suffix of the file :meth:`SNBClient.update_csv` keeps next to a CSV, holding
#: each cube's publication stamp so unchanged cubes are not downloaded again.
#: An entry is ``{"published": stamp, "lang": language}``; up to version 0.3.0
#: it was the bare stamp, which marks rows whose scale was not applied and
#: whose language is not known.
STATE_SUFFIX = ".snb.json"

# The package logger. As a library it only emits records; its NullHandler keeps
# them silent until an application (or the CLI, see ``snb.cli``) attaches
# a handler, e.g. ``logging.getLogger("snb").setLevel("DEBUG")``. The portal is
# public and keyless, so there is nothing to redact.
_log = package_logger("snb")

# The firewall's error page: HTML with a "Technical Error" heading, served from
# /error_path/.
_FIREWALL_MARKERS = ("/error_path/", "Technical Error", "Technischer Fehler")

# A half-year period label (the portal's spelling is not documented; both
# common spellings are read): 2024-H1, 2024-S2.
_HALF = re.compile(r"^(\d{4})-?[HS]([12])$", re.IGNORECASE)

# The series codes inside a data key: EPB@SNB.devkum{M0,EUR1}.
_KEY_CODES = re.compile(r"\{([^}]*)\}\s*$")

# A dimension selection the portal accepts: D0(M0),D1(EUR1,USD1).
_DIM_SEL = re.compile(r"^\s*[^(),\s]+\([^()]+\)(\s*,\s*[^(),\s]+\([^()]+\))*\s*$")

# One dimension of such a selection: its id and its items.
_DIM_PART = re.compile(r"([^(),]+)\(([^()]+)\)")

# Separator of the codes in ``series_key`` (one code per dimension).
_KEY_SEP = "."


class SNBClient(BaseClient):
    """
    This class is a thin, typed wrapper over the SNB data portal API.

    The session, User-Agent, timeout, retries, the throttle and the opt-in
    cache come from :class:`wrapkit.client.BaseClient`.

    Example:
        >>> client = SNBClient()
        >>> df = client.get_data("devkum", dim_sel={"D0": "M0", "D1": "EUR1"})
        >>> df.columns.tolist()
        ['date', 'cube_id', 'series_key', 'description', 'value', 'unit']

    The client can be used as a context manager to ensure the underlying HTTP
    session is closed::

        with SNBClient(lang="de") as client:
            dims = client.dimensions("rendoblim")
    """

    distribution = "snb-client"
    project_url = "https://github.com/hmorao95/snb-client"
    default_base_url = DEFAULT_BASE_URL
    default_timeout = DEFAULT_TIMEOUT
    rate_limit = RATE_LIMIT
    retry_policy = RETRY_POLICY
    logger = _log
    error_class = SNBError
    default_cache_ttl = DEFAULT_CACHE_TTL
    # The client's User-Agent is sent even through a caller's session.
    force_user_agent = True

    def __init__(  # ruff: ignore[too-many-parameters] - keyword-only configuration
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        lang: str = "en",
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        requests_per_second: float | None = None,
        cache_dir: CacheDir = None,
        cache_ttl: float = DEFAULT_CACHE_TTL,
    ) -> None:
        """
        This method configures the client.

        Args:
            base_url: Root URL of the data portal.
            lang: Language of labels and metadata: ``"en"`` (default),
                ``"de"`` or ``"fr"`` (case-insensitive).
            timeout: Per-request timeout in seconds.
            session: An existing :class:`requests.Session` to reuse. When
                omitted, the client creates and owns one.
            requests_per_second: Request rate. ``None`` (default) or ``0``
                means :data:`RATE_LIMIT`, one request per second; a slower rate
                is allowed. Every client of the same host shares one budget.
            cache_dir: Directory of an on-disk answer cache. Off by default
                (``None``): every call asks the portal. Pass a folder, or
                :data:`wrapkit.cache.DEFAULT_CACHE_DIR` for ``~/.cache/snb``.
            cache_ttl: Seconds a cached answer stays fresh (six hours by
                default); ``0`` always asks the portal again.

        Raises:
            ValueError: If ``lang`` is not one of :data:`LANGUAGES`.
            RateLimitError: If ``requests_per_second`` is faster than
                :data:`RATE_LIMIT` (``wrapkit.http.RateLimitError``).
        """  # ruff: ignore[extraneous-docstring-exception] - RateLimitError propagates from wrapkit Throttle
        language = str(lang).strip().lower()
        if language not in LANGUAGES:
            msg = f"lang must be one of {', '.join(LANGUAGES)}, got {lang!r}."
            raise ValueError(msg)
        self.lang = language
        # BaseClient builds the session (closed by ``close`` only when it made
        # it), the cache and the throttle: one per host (see _throttle_key),
        # shared by every client in the process, which gates every network
        # request (retries included, cache hits excluded).
        super().__init__(
            # Strip a trailing slash so path joins never produce a double slash.
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            session=session,
            requests_per_second=requests_per_second,
            cache_dir=cache_dir,
            cache_ttl=cache_ttl,
        )
        # The portal page's session stamp, needed by its own endpoints.
        self._page_view_time: str | None = None

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method shows the language next to the timeout in ``repr``.

        Returns:
            The fields, such as ``{"timeout": 60.0, "lang": "en"}``.
        """
        return {**super()._repr_fields(), "lang": self.lang}

    # -- low-level ---------------------------------------------------------

    @override
    def _throttle_key(self) -> str:
        """
        This method returns the key the throttle shares its history under.

        Returns:
            The base URL's host and port (``data.snb.ch``).
        """
        return urlsplit(self.base_url).netloc or self.base_url

    @override
    def _announce(
        self,
        method: str,
        label: str,
        pairs: list[tuple[str, Any]],
        body: object = None,
    ) -> None:
        """
        This method logs a request at DEBUG: method, path and the URL-encoded query.

        Args:
            method: The HTTP method.
            label: The path below the base URL.
            pairs: Its query parameters.
            body: The request body (none: every request is a GET).
        """
        del body
        self.logger.debug("%s %s %s", method, label, urlencode(pairs))

    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method refuses an error answer with the package's errors (firewall page first).

        A 404 passes: :meth:`_get` maps it, naming the cube the request was
        about. This runs on every answer from the network, before the opt-in
        cache stores it.

        Args:
            resp: The answer.
            label: The request's path (unused: the messages quote the URL).
        """
        del label
        if not resp.ok and resp.status_code != requests.codes.not_found:
            _raise_for_error(resp, None)

    @override
    def _cacheable(self, resp: requests.Response) -> bool:
        """
        This method caches only successful JSON answers.

        Args:
            resp: An answer that passed :meth:`_check`.

        Returns:
            Whether the answer is a success with a JSON body.
        """
        if not resp.ok:
            return False
        try:
            resp.json()
        except ValueError:
            return False
        return True

    def _get(
        self,
        path: str,
        params: list[tuple[str, str]] | None = None,
        *,
        cache: bool = True,
        cube_id: str | None = None,
    ) -> Any:
        """
        This method performs a GET request (or reads the cache) and returns the JSON body.

        Args:
            path: The path below the base URL, without a leading slash.
            params: The query parameters, in order.
            cache: Whether the answer may come from, and go to, the disk
                cache (publication stamps, session stamps and what
                :meth:`update_csv` downloads never do).
            cube_id: The cube the request is about, named in a not-found
                error.

        Returns:
            The decoded JSON payload.

        Raises:
            CubeNotFoundError: If the portal does not know the cube.
            SNBBlockedError: If the portal's firewall refuses the request.
            SNBHTTPError: If the response status is not a success code.
            ValueError: If a success response is not JSON.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _raise_for_error
        # BaseClient sends it (cache lookup, throttle, retries, User-Agent) and
        # reads it as UTF-8 (``response_encoding``): the portal sends UTF-8 (the
        # CSV with a BOM), and accents must never depend on guessing. _check
        # maps errors but a 404, and only successful JSON answers are cached.
        response = self._send(
            "GET",
            path,
            params=list(params or []),
            headers={"Accept": "application/json"},
            cache=cache,
        )
        if not response.ok:
            _raise_for_error(response, cube_id)
        try:
            payload = response.json()
        except ValueError as exc:
            if _is_firewall_page(response):
                raise SNBBlockedError(response.url, response.status_code) from exc
            msg = f"SNB answered {response.url} with a body that is not JSON."
            raise ValueError(msg) from exc
        return payload

    def _page_stamp(self) -> str:
        """
        This method returns the portal page's ``pageViewTime``, fetching it once.

        The portal's own endpoints (topics, cube info) answer with the
        firewall page unless this stamp is sent.

        Returns:
            The stamp, such as ``"20261211_170257"``.

        Raises:
            ValueError: If the answer carries no stamp.
        """
        if self._page_view_time is None:
            props = _as_dict(self._get("json/application/properties", cache=False))
            stamp = props.get("pageViewTime")
            if not stamp:
                msg = "The SNB application properties carry no pageViewTime."
                raise ValueError(msg)
            self._page_view_time = str(stamp)
        return self._page_view_time

    # -- metadata ----------------------------------------------------------

    def last_update(self, cube: str) -> LastUpdate:
        """
        This method fetches when a cube was last edited and published.

        One small request, never cached: use it to skip a download when the
        stamp has not changed since the last one.

        Args:
            cube: A table cube id (``"rendoblim"``) or a warehouse cube id
                (``"BSTA@SNB.JAHR_U.BIL.AKT.TOT"``).

        Returns:
            The cube's edition and publication stamps.
        """
        cube_id, root = _cube_root(cube)
        data = _as_dict(self._get(f"{root}/lastUpdate", cache=False, cube_id=cube_id))
        return LastUpdate.from_dict(cube_id, data)

    def dimensions(self, cube: str) -> list[Dimension]:
        """
        This method fetches a cube's dimensions and their selectable items.

        Args:
            cube: A table or warehouse cube id (see :meth:`last_update`).

        Returns:
            One :class:`Dimension` per dimension, in the order the data keys
            use; each lists its leaf items with their group path.
        """
        return self._dimensions(cube, cache=True)

    def _dimensions(self, cube: str, *, cache: bool) -> list[Dimension]:
        """
        This method does the work of :meth:`dimensions`, with or without the cache.

        Args:
            cube: A table or warehouse cube id.
            cache: Whether the answer may come from, and go to, the disk cache.

        Returns:
            The cube's dimensions.
        """
        cube_id, root = _cube_root(cube)
        data = _as_dict(
            self._get(f"{root}/dimensions/{self.lang}", cache=cache, cube_id=cube_id)
        )
        dims = [
            Dimension.from_dict(d)
            for d in data.get("dimensions") or []
            if isinstance(d, dict)
        ]
        _log.info("Cube %s has %d dimension(s)", cube_id, len(dims))
        return dims

    def dimensions_frame(self, cube: str) -> pd.DataFrame:
        """
        This method fetches a cube's dimensions as a DataFrame, one row per item.

        Args:
            cube: A table or warehouse cube id (see :meth:`last_update`).

        Returns:
            Columns ``dimension_id``, ``dimension``, ``item_id``, ``item``
            (the item's own name) and ``label`` (groups and name, as the data
            spell it).
        """
        rows = [
            {
                "dimension_id": dim.id,
                "dimension": dim.name,
                "item_id": item.id,
                "item": item.name,
                "label": item.label,
            }
            for dim in self.dimensions(cube)
            for item in dim.items
        ]
        columns = ["dimension_id", "dimension", "item_id", "item", "label"]
        return pd.DataFrame(rows, columns=columns).astype("string")

    def cube_info(self, cube: str) -> CubeInfo:
        """
        This method fetches a cube's descriptive metadata (title, source, notes).

        This uses ``/json/table/getCubeInfo``, an endpoint of the portal's own
        web page rather than of the documented API, so it may change without
        notice. It costs two requests the first time (the page's session
        stamp, then the info).

        Only table cubes are supported: for a warehouse cube id the portal's
        firewall refused the request (2026-12-11), so the client does not
        send it.

        Args:
            cube: A table cube id (``"rendoblim"``).

        Returns:
            The cube's title, publication, unit, frequency, source and notes.

        Raises:
            ValueError: If ``cube`` is a warehouse cube id.
        """
        cube_id, root = _cube_root(cube)
        if root.startswith("api/warehouse"):
            msg = (
                f"cube_info supports table cubes only, not the warehouse cube "
                f"{cube_id}; use dimensions() and last_update() for it."
            )
            raise ValueError(msg)
        params = [
            ("cubeId", cube_id),
            ("lang", self.lang),
            ("isWarehouse", "false"),
            ("pageViewTime", self._page_stamp()),
        ]
        data = _as_dict(self._get("json/table/getCubeInfo", params, cube_id=cube_id))
        return CubeInfo.from_dict(cube_id, data)

    def topics(self) -> pd.DataFrame:
        """
        This method lists the portal's topics and the cubes on their first level.

        This uses ``/json/topic/getTopicsWithRootSubTopics``, an endpoint of
        the portal's own web page (its table of contents), so it may change
        without notice. It costs two requests the first time. The API has no
        full cube catalogue: this lists each topic's entry points, among them
        about twenty cube ids; the other tables are reached from the topic
        pages on https://data.snb.ch.

        Returns:
            Columns ``topic_id``, ``topic``, ``title``, ``kind`` (``DATA``,
            ``NOTES`` or ``TEXTS``), ``cube_id``, ``chart_id`` and ``doc_id``,
            one row per entry, in the portal's order.
        """
        params = [
            ("lang", self.lang),
            ("pageViewTime", self._page_stamp()),
            ("cache", "true"),
        ]
        data = _as_dict(self._get("json/topic/getTopicsWithRootSubTopics", params))
        rows: list[dict[str, Any]] = []
        for topic in data.get("publicationTopics") or []:
            if not isinstance(topic, dict):
                continue
            for sub in topic.get("subTopics") or []:
                if not isinstance(sub, dict):
                    continue
                rows.append(
                    {
                        "topic_id": topic.get("topicId"),
                        "topic": topic.get("title"),
                        "title": sub.get("title"),
                        "kind": sub.get("rootSubTopicType"),
                        "cube_id": sub.get("cubeId"),
                        "chart_id": sub.get("chartId"),
                        "doc_id": sub.get("docId"),
                    }
                )
        columns = [
            "topic_id",
            "topic",
            "title",
            "kind",
            "cube_id",
            "chart_id",
            "doc_id",
        ]
        _log.info("Listed %d topic entries", len(rows))
        return pd.DataFrame(rows, columns=columns).astype("string")

    # -- data --------------------------------------------------------------

    def get_data_raw(
        self,
        cube: str,
        *,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
    ) -> dict[str, Any]:
        """
        This method fetches the decoded JSON data answer of a cube.

        Args:
            cube: A table or warehouse cube id (see :meth:`last_update`).
            start: ``fromDate``: the first period (see :meth:`get_data`).
            end: ``toDate``: the last period (see :meth:`get_data`).
            dim_sel: ``dimSel``: the items to keep (see :meth:`get_data`).

        Returns:
            ``{"timeseries": [...]}`` as the portal sends it: a series'
            ``metadata.scale`` is not applied to its values here.

        Raises:
            ValueError: If the answer has no ``timeseries`` list, or
                ``dim_sel`` names a dimension the cube does not have.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _data_raw
        return self._data_raw(cube, start=start, end=end, dim_sel=dim_sel, cache=True)

    def _data_raw(
        self,
        cube: str,
        *,
        start: str | None,
        end: str | None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None,
        cache: bool,
        dims: list[Dimension] | None = None,
    ) -> dict[str, Any]:
        """
        This method does the work of :meth:`get_data_raw`, with or without the cache.

        Without a query the portal returns every series and the whole history.
        As soon as one query parameter is sent, it gives each dimension that
        ``dimSel`` does not name only its default items, and without
        ``fromDate`` only its last periods. So a request with any filter
        carries a ``fromDate`` and names every dimension.

        Args:
            cube: A table or warehouse cube id.
            start: The first period.
            end: The last period.
            dim_sel: The items to keep.
            cache: Whether the answer may come from, and go to, the disk cache.
            dims: The cube's dimensions, when the caller has them; otherwise
                a request with a filter fetches them first.

        Returns:
            ``{"timeseries": [...]}`` as the portal sends it.

        Raises:
            ValueError: If the answer has no ``timeseries`` list.
        """
        cube_id, root = _cube_root(cube)
        params: list[tuple[str, str]] = []
        if start is not None or end is not None or dim_sel is not None:
            # The arguments are checked before the dimensions are asked for.
            since = FULL_HISTORY_FROM if start is None else _date_param(start, "start")
            params.append(("fromDate", since))
            if end is not None:
                params.append(("toDate", _date_param(end, "end")))
            given = None if dim_sel is None else dim_sel_text(dim_sel)
            if dims is None:
                dims = self._dimensions(cube, cache=cache)
            selection = _whole_selection(cube_id, given, dims)
            if selection is not None:
                params.append(("dimSel", selection))
        data = _as_dict(
            self._get(
                f"{root}/data/json/{self.lang}", params, cache=cache, cube_id=cube_id
            )
        )
        if not isinstance(data.get("timeseries"), list):
            msg = f"Unexpected SNB answer for cube {cube_id}: no 'timeseries' list."
            raise ValueError(msg)  # ruff: ignore[type-check-without-type-error] - a malformed answer is a ValueError, as everywhere else
        return data

    @overload
    def get_data(
        self,
        cube: str,
        *,
        start: str | None = ...,
        end: str | None = ...,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = ...,
        wide: bool = ...,
        labels: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def get_data(
        self,
        cube: str,
        *,
        start: str | None = ...,
        end: str | None = ...,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = ...,
        wide: bool = ...,
        labels: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def get_data(  # ruff: ignore[too-many-parameters] - keyword-only options
        self,
        cube: str,
        *,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
        wide: bool = False,
        labels: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches a cube's data as a tidy (or wide) DataFrame.

        The portal filters periods and items itself. A call with ``start``,
        ``end`` or ``dim_sel`` costs two requests (the cube's dimensions, then
        the data), any other call one.

        Args:
            cube: A table cube id (``"devkum"``) or a warehouse cube id
                (``"BSTA@SNB.JAHR_U.BIL.AKT.TOT"``; the dotted spelling of the
                portal's URLs, ``"BSTA.SNB.JAHR_U.BIL.AKT.TOT"``, works too).
            start: First period, in any precision: ``"2020"``, ``"2020-Q2"``,
                ``"2020-06"`` or ``"2020-06-15"``. The portal keeps the period
                that contains it (``"2026-09-15"`` keeps September 2026 of a
                monthly cube).
            end: Last period, likewise; a period covers all of it. Without
                ``start``, the history begins with the first period.
            dim_sel: The items to keep, per dimension: a mapping
                (``{"D0": "M0", "D1": ["EUR1", "USD1"]}``) or the portal's own
                text (``"D0(M0),D1(EUR1,USD1)"``). Dimensions left out keep all
                their items: the client names each one, since the portal would
                otherwise return only its default items. Ids come from
                :meth:`dimensions`. An unknown item gives an empty result, an
                unknown dimension an error. Without ``start``, the client
                sends ``fromDate=1000``, since the portal would otherwise
                return only its last 13 periods.
            wide: When ``True``, pivot to ``date`` plus one column per series.
            labels: With ``wide=True``, name the columns by the series'
                descriptions instead of their keys.
            as_polars: When ``True``, return a :class:`polars.DataFrame`
                (requires the ``polars`` extra).

        Returns:
            The tidy long shape: ``date`` (``datetime64[ns]``, the first day of
            the period), ``cube_id``, ``series_key`` (one item code per
            dimension, joined by ``"."``: ``"M0.EUR1"``), ``description`` (the
            item labels, joined by ``" | "``), ``value`` (``float64``, NaN
            where the portal has none, multiplied by ten to the power of the
            series' ``scale``, so that it is in full units) and ``unit`` (the
            series' unit, ``<NA>`` when the portal gives none), sorted by
            series then date. With ``wide=True``, one column per series.

        Raises:
            ValueError: If ``dim_sel`` is malformed or names a dimension the
                cube does not have, or a date is not a period.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by the helpers
        frame = self._tidy_data(cube, start=start, end=end, dim_sel=dim_sel, cache=True)
        if wide:
            frame = _to_wide(frame, labels=labels)
        return _to_polars(frame, "snb-client") if as_polars else frame

    def _tidy_data(
        self,
        cube: str,
        *,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
        cache: bool,
    ) -> pd.DataFrame:
        """
        This method fetches a cube's data in the tidy shape, with or without the cache.

        Args:
            cube: A table or warehouse cube id (see :meth:`get_data`).
            start: First period (see :meth:`get_data`).
            end: Last period (see :meth:`get_data`).
            dim_sel: Items to keep (see :meth:`get_data`).
            cache: Whether the answer may come from, and go to, the disk cache.

        Returns:
            The tidy long shape (see :meth:`get_data`).
        """
        cube_id, _ = _cube_root(cube)
        payload = self._data_raw(
            cube, start=start, end=end, dim_sel=dim_sel, cache=cache
        )
        return _to_tidy(cube_id, payload)

    def to_csv(
        self,
        path: str | Path,
        cube: str,
        *,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
        wide: bool = False,
    ) -> int:
        """
        This method fetches a cube's data and writes it to a CSV file.

        Args:
            path: Destination CSV path.
            cube: The cube id (see :meth:`get_data`).
            start: First period (see :meth:`get_data`).
            end: Last period (see :meth:`get_data`).
            dim_sel: Items to keep (see :meth:`get_data`).
            wide: Write one column per series.

        Returns:
            The number of rows written.
        """
        frame = self.get_data(cube, start=start, end=end, dim_sel=dim_sel, wide=wide)
        write_frame(frame, path, "csv")
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_excel(
        self,
        path: str | Path,
        cube: str,
        *,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
        wide: bool = False,
    ) -> int:
        """
        This method fetches a cube's data and writes it to an Excel workbook (sheet ``data``).

        Args:
            path: Destination ``.xlsx`` path.
            cube: The cube id (see :meth:`get_data`).
            start: First period (see :meth:`get_data`).
            end: Last period (see :meth:`get_data`).
            dim_sel: Items to keep (see :meth:`get_data`).
            wide: Write one column per series.

        Returns:
            The number of rows written.
        """
        frame = self.get_data(cube, start=start, end=end, dim_sel=dim_sel, wide=wide)
        write_frame(frame, path, "excel")
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_parquet(
        self,
        path: str | Path,
        cube: str,
        *,
        start: str | None = None,
        end: str | None = None,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
        wide: bool = False,
    ) -> Path:
        """
        This method fetches a cube's data and writes it to a Parquet file.

        Args:
            path: Destination ``.parquet`` path.
            cube: The cube id (see :meth:`get_data`).
            start: First period (see :meth:`get_data`).
            end: Last period (see :meth:`get_data`).
            dim_sel: Items to keep (see :meth:`get_data`).
            wide: Write one column per series.

        Returns:
            The path that was written.
        """
        frame = self.get_data(cube, start=start, end=end, dim_sel=dim_sel, wide=wide)
        written = write_frame(frame, path, "parquet")
        _log.info("Wrote %d rows to %s", len(frame), written)
        return written

    # -- incremental -------------------------------------------------------

    def update_csv(
        self,
        path: str | Path,
        cubes: str | Iterable[str] | None = None,
        *,
        dim_sel: str | Mapping[str, str | Iterable[str]] | None = None,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        force: bool = False,
    ) -> pd.DataFrame:
        """
        This method incrementally updates a tidy CSV file in place.

        Each cube's publication stamp (:meth:`last_update`, one small request)
        is kept in a ``<path>.snb.json`` file next to the CSV; a cube whose
        stamp has not changed since the last run is not downloaded again. A
        download never uses the cache (``cache_dir``), whose answers may be
        older than the stamp.

        On the first run (file missing) the cubes' data are written in full
        (``dim_sel`` limits the items). Later runs fetch, for each changed
        cube already in the file, the series it holds from ``lookback_days``
        before their earliest last stored date onwards, since the SNB revises
        recent figures. Rows are upserted on cube, series and date: new dates
        are appended, revised values overwrite stored ones, older history is
        kept as stored. Cubes not yet in the file are added in full. The CSV is
        left untouched when nothing is new or revised. The update is wrapkit's
        ``update_frame``: the CSV has the same bytes on every run, and a
        stored file with other columns than the tidy shape raises
        ``wrapkit.incremental.SchemaChangeError``.

        Version 0.3.0 and earlier did not apply the scale of warehouse cubes.
        A stored cube without an entry of a later version in the ``.snb.json``
        file is therefore downloaded and compared once, even when its stamp
        has not changed, and its file is refused when its values lack the
        scale.

        A cube's rows keep the language they were first fetched in: the file
        is refused when the client's ``lang`` is another one, since labels and
        units would then change within a series.

        An update adds periods, not series. Items of the cube that the file
        holds no series for are named in a warning when that check of an older
        file runs (a ``dim_sel`` that left out a dimension used to lose some),
        and when a cube is downloaded and ``dim_sel`` asks for them.

        Args:
            path: The CSV file to create or update.
            cubes: Cube ids to refresh; required on the first run, otherwise
                inferred from the file.
            dim_sel: Items to keep for cubes not yet in the file (see
                :meth:`get_data`); stored cubes keep the series they hold.
            lookback_days: Days before the last stored date that are re-checked
                for revisions (two years by default; ``0`` re-checks only the
                last stored period).
            force: Download even when a cube's publication stamp is unchanged.

        Returns:
            The rows newly added or revised (empty when the file was current).

        Raises:
            ValueError: If ``lookback_days`` is negative, no cube is given and
                the file holds none, the stored values of a cube lack its scale
                (delete the file and fetch it again), or its stored labels are
                in another language than the client's.
        """
        if lookback_days < 0:
            msg = f"lookback_days must be zero or more, got {lookback_days!r}"
            raise ValueError(msg)
        # Rendered once: several cubes may need it, and items may be a generator.
        selection = None if dim_sel is None else dim_sel_text(dim_sel)
        csv_path = Path(path)
        existed = csv_path.exists()
        existing_df = _load_existing(csv_path if existed else None)
        stored_cubes = (
            [str(c) for c in existing_df["cube_id"].unique()]
            if not existing_df.empty
            else []
        )
        if cubes is not None:
            wanted = [_cube_root(c)[0] for c in _normalise_cubes(cubes)]
        elif stored_cubes:
            wanted = stored_cubes
        else:
            msg = "Provide cube ids when there is no existing data to update."
            raise ValueError(msg)

        state_path = csv_path.with_name(csv_path.name + STATE_SUFFIX)
        state = _read_state(state_path)
        fresh_parts: list[pd.DataFrame] = []
        for cube_id in wanted:
            part, state[cube_id] = self._fetch_if_published(
                cube_id,
                existing_df[existing_df["cube_id"] == cube_id],
                state.get(cube_id),
                selection,
                lookback_days,
                force=force,
            )
            if part is not None:
                fresh_parts.append(part)

        fresh = (
            pd.concat(fresh_parts, ignore_index=True)
            if fresh_parts
            else empty_tidy(TIDY_DIMS)
        )
        if fresh.empty and existed:
            # Nothing fetched (every cube unchanged): the CSV is left as it is.
            _write_state(state_path, state)
            _log.info("%s is already up to date", csv_path)
            return fresh
        result = update_frame(
            csv_path,
            fresh,
            # The description is left out of the order: a label the SNB
            # renames must not part a series' recent rows from the older ones.
            ["cube_id", "series_key", "date"],
            value_cols=["value", "unit", "description"],
            number_cols=["value"],
        )
        _write_state(state_path, state)
        if result.created:
            _log.info("Created %s with %d rows", csv_path, result.rows)
        elif not result.written:
            _log.info("%s is already up to date", csv_path)
        else:
            _log.info(
                "Added or revised %d observations in %s (%d rows total)",
                len(result.changes),
                csv_path,
                result.rows,
            )
        return result.changes

    def _fetch_if_published(
        self,
        cube_id: str,
        stored: pd.DataFrame,
        entry: Any,
        dim_sel: str | None,
        lookback_days: int,
        *,
        force: bool,
    ) -> tuple[pd.DataFrame | None, Any]:
        """
        This method fetches one cube for :meth:`update_csv`, unless it is unchanged.

        Args:
            cube_id: The canonical cube id.
            stored: The rows the CSV holds for this cube.
            entry: The cube's entry in the state file, or ``None``.
            dim_sel: The selection for a cube not yet stored, as text.
            lookback_days: Days re-checked before the last stored date.
            force: Download even when the publication stamp is unchanged.

        Returns:
            The fetched rows (``None`` when the cube is skipped) and the
            cube's new entry.

        Raises:
            ValueError: If the cube was stored in another language.
        """
        # Rows without an entry of this format (a bare stamp, or a file made by
        # to_csv) may lack the scale or be in another language: they are
        # compared before they are merged.
        checked = isinstance(entry, dict)
        if checked and not stored.empty and entry.get("lang") != self.lang:
            msg = (
                f"The file holds cube {cube_id} with labels in "
                f"{entry.get('lang')!r}, but this client asks in {self.lang!r}. "
                f"Use lang={entry.get('lang')!r} (--lang on the command line), or "
                "delete the file and fetch it again."
            )
            raise ValueError(msg)
        published = self.last_update(cube_id).raw.get("publicSinceDate")
        current = {"published": published, "lang": self.lang}
        if not force and not stored.empty and entry == current:
            _log.info("Cube %s unchanged since %s; skipped", cube_id, published)
            return None, entry
        fresh = self._fetch_for_update(
            cube_id, stored, dim_sel, lookback_days, checked=checked
        )
        # A stored series the portal did not send has not been compared, so the
        # cube keeps the bare stamp and is compared again on the next run.
        unseen = set(stored["series_key"]) - set(fresh["series_key"])
        return fresh, published if unseen and not checked else current

    def _fetch_for_update(
        self,
        cube_id: str,
        stored: pd.DataFrame,
        dim_sel: str | None,
        lookback_days: int,
        *,
        checked: bool,
    ) -> pd.DataFrame:
        """
        This method fetches what :meth:`update_csv` compares for one cube.

        A cube not yet stored is fetched in full with ``dim_sel``. A stored
        cube is fetched from the look-back date on, for the items its stored
        series use (rebuilt into a ``dimSel`` from the cube's dimensions), and
        only its stored series are kept. No answer comes from the cache: the
        caller records the publication stamp it has just read, and an answer
        cached before that publication would be recorded as current.

        Args:
            cube_id: The canonical cube id.
            stored: The rows the CSV holds for this cube.
            dim_sel: The selection for a cube not yet stored, as text.
            lookback_days: Days re-checked before the last stored date.
            checked: Whether the stored rows are known to have their scale
                applied and to be in the client's language; if not, they are
                compared with the fetched ones.

        Returns:
            The fetched rows in the tidy shape.
        """
        if stored.empty:
            return self._tidy_data(cube_id, dim_sel=dim_sel, cache=False)
        last = stored.dropna(subset=["date"]).groupby("series_key")["date"].max()
        since = (pd.Timestamp(last.min()) - pd.Timedelta(days=lookback_days)).date()
        keys = sorted({str(k) for k in stored["series_key"].unique()})
        dims = self._dimensions(cube_id, cache=False)
        selection = _selection_for(keys, [d.id for d in dims])
        payload = self._data_raw(
            cube_id,
            start=since.isoformat(),
            end=None,
            dim_sel=selection,
            cache=False,
            dims=dims,
        )
        fresh = _to_tidy(cube_id, payload)
        kept = fresh[fresh["series_key"].isin(keys)].reset_index(drop=True)
        if not checked:
            _refuse_unscaled(cube_id, stored, kept, payload)
            _refuse_other_labels(cube_id, self.lang, stored, kept)
        if not checked or dim_sel is not None:
            _warn_missing_items(cube_id, keys, dim_sel, dims)
        _log.debug(
            "Cube %s: %d rows since %s for %d stored series",
            cube_id,
            len(kept),
            since,
            len(keys),
        )
        return kept


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def dim_sel_text(dim_sel: str | Mapping[str, str | Iterable[str]]) -> str:
    """
    This function renders a dimension selection as the portal's ``dimSel`` text.

    Args:
        dim_sel: ``{"D0": "M0", "D1": ["EUR1", "USD1"]}`` or the text itself
            (``"D0(M0),D1(EUR1,USD1)"``).

    Returns:
        The ``dimSel`` text.

    Raises:
        ValueError: If the selection is empty or malformed.
    """
    if isinstance(dim_sel, str):
        text = dim_sel.strip()
        if not _DIM_SEL.match(text):
            msg = (
                "dim_sel must look like 'D0(M0),D1(EUR1,USD1)' or be a mapping "
                f"of dimension id to item ids, got {dim_sel!r}."
            )
            raise ValueError(msg)
        return "".join(text.split())
    parts: list[str] = []
    for dim, items in dim_sel.items():
        codes = [items] if isinstance(items, str) else [str(i) for i in items]
        codes = [c.strip() for c in codes if c.strip()]
        if not str(dim).strip() or not codes:
            msg = f"dim_sel names no item for dimension {dim!r}."
            raise ValueError(msg)
        parts.append(f"{str(dim).strip()}({','.join(codes)})")
    if not parts:
        msg = "dim_sel is empty; pass None to keep every item."
        raise ValueError(msg)
    return ",".join(parts)


def _chosen_items(given: str | None) -> dict[str, list[str]]:
    """
    This function reads the items per dimension out of a ``dimSel`` text.

    Args:
        given: A selection as :func:`dim_sel_text` renders it, or ``None``.

    Returns:
        Dimension id to its items; empty for ``None``.
    """
    chosen: dict[str, list[str]] = {}
    for dim, items in _DIM_PART.findall(given or ""):
        chosen.setdefault(dim, []).extend(items.split(","))
    return chosen


def _whole_selection(
    cube_id: str, given: str | None, dims: list[Dimension]
) -> str | None:
    """
    This function names every dimension of a cube in one ``dimSel``.

    Args:
        cube_id: The cube id, for the error.
        given: The caller's selection as :func:`dim_sel_text` renders it, or
            ``None``.
        dims: The cube's dimensions.

    Returns:
        The caller's items for the dimensions it names and every item for the
        others; ``given`` itself when the portal lists no dimensions.

    Raises:
        ValueError: If ``given`` names a dimension the cube does not have.
    """
    if not dims:
        return given
    chosen = _chosen_items(given)
    ids = [d.id for d in dims]
    unknown = [dim for dim in chosen if dim not in ids]
    if unknown:
        msg = (
            f"Cube {cube_id} has no dimension {', '.join(map(repr, unknown))}; "
            f"its dimensions are {', '.join(ids)}."
        )
        raise ValueError(msg)
    codes = {d.id: chosen.get(d.id) or [i.id for i in d.items] for d in dims}
    parts = [f"{dim}({','.join(items)})" for dim, items in codes.items() if items]
    return ",".join(parts) or None


def _warn_missing_items(
    cube_id: str, keys: list[str], given: str | None, dims: list[Dimension]
) -> None:
    """
    This function warns when a stored cube lacks items that its file should hold.

    The file cannot tell whether an item was left out on purpose, so the
    warning says what is missing and leaves the choice to the user.

    Args:
        cube_id: The cube id, for the warning.
        keys: The stored ``series_key`` values.
        given: The caller's selection as :func:`dim_sel_text` renders it, or
            ``None``; a dimension it does not name means all of its items.
        dims: The cube's dimensions, in key order.
    """
    split = [k.split(_KEY_SEP) for k in keys]
    if any(len(codes) != len(dims) for codes in split):
        return
    chosen = _chosen_items(given)
    missing: list[str] = []
    for i, dim in enumerate(dims):
        asked = chosen.get(dim.id) or [item.id for item in dim.items]
        held = {codes[i] for codes in split}
        absent = [code for code in asked if code not in held]
        if absent:
            names = ", ".join(absent[:5]) + (", ..." if absent[5:] else "")
            missing.append(f"{len(absent)} of {len(asked)} items of {dim.id} ({names})")
    if missing:
        _log.warning(
            "The file holds no series of cube %s for %s. An update adds periods, "
            "not series: if these were not left out on purpose, delete the file "
            "and create it again",
            cube_id,
            " and ".join(missing),
        )


def _selection_for(keys: list[str], dim_ids: list[str]) -> str | None:
    """
    This function rebuilds a ``dimSel`` that covers the given series keys.

    Args:
        keys: Stored ``series_key`` values (codes joined by ``"."``).
        dim_ids: The cube's dimension ids, in key order.

    Returns:
        The selection (per dimension, every code the keys use there), or
        ``None`` when a key does not split into one code per dimension (every
        item of the cube is then fetched and the answer filtered).
    """
    split = [k.split(_KEY_SEP) for k in keys]
    if not dim_ids or any(len(codes) != len(dim_ids) for codes in split):
        return None
    selection = {
        dim: list(dict.fromkeys(codes[i] for codes in split))
        for i, dim in enumerate(dim_ids)
    }
    return dim_sel_text(selection)


def _cube_root(cube: str) -> tuple[str, str]:
    """
    This function returns a cube's canonical id and its API path.

    Warehouse cube ids contain ``@`` (``BSTA@SNB.JAHR_U.BIL.AKT.TOT``); their
    URLs spell the ``@`` as ``.``, and that spelling is accepted too. Table
    cube ids (``rendoblim``) have neither.

    Args:
        cube: The cube id.

    Returns:
        ``(canonical id, path)``, the path below the base URL.

    Raises:
        ValueError: If ``cube`` is empty or contains characters that do not
            belong in an id.
    """
    text = str(cube).strip()
    if not text or not re.fullmatch(r"[A-Za-z0-9_@.\-]+", text):
        msg = f"Not an SNB cube id: {cube!r}."
        raise ValueError(msg)
    if "@" not in text and "." not in text:
        return text, f"api/cube/{text}"
    canonical = text if "@" in text else text.replace(".", "@", 1)
    return canonical, f"api/warehouse/cube/{_url_id(canonical)}"


def _url_id(cube_id: str) -> str:
    """
    This function spells a warehouse cube id as the portal's URLs do (``@`` as ``.``).

    Args:
        cube_id: The canonical id.

    Returns:
        The id for a URL path.
    """
    return cube_id.replace("@", ".")


def _normalise_cubes(cubes: str | Iterable[str]) -> list[str]:
    """
    This function turns the ``cubes`` argument into a list of distinct ids.

    Args:
        cubes: One id, a comma-separated string, or an iterable of ids.

    Returns:
        The ids, stripped, without duplicates, in their first order.

    Raises:
        ValueError: If no id is given.
    """
    raw = cubes.split(",") if isinstance(cubes, str) else [str(c) for c in cubes]
    wanted = list(dict.fromkeys(c.strip() for c in raw if c.strip()))
    if not wanted:
        msg = "Give at least one SNB cube id."
        raise ValueError(msg)
    return wanted


def _date_param(value: str, name: str) -> str:
    """
    This function checks a ``start``/``end`` value before it goes out as a parameter.

    Args:
        value: The period text.
        name: The argument's name, for the error.

    Returns:
        The stripped text.

    Raises:
        ValueError: If it is not a period label.
    """
    text = str(value).strip()
    try:
        _period_date(text)
    except ValueError as exc:
        msg = f"{name} must be a period such as 2020, 2020-Q2, 2020-06 or 2020-06-15, got {value!r}."
        raise ValueError(msg) from exc
    return text


def _period_date(label: str) -> pd.Timestamp:
    """
    This function returns the first day of one of the portal's period labels.

    Args:
        label: ``2024``, ``2024-Q3``, ``2024-H1``, ``2024-01`` or
            ``2024-01-15``.

    Returns:
        The first day of the period.

    Raises:
        ValueError: If the label is not a period.
    """  # ruff: ignore[extraneous-docstring-exception] - raised by wrapkit's period_start
    if match := _HALF.match(label.strip()):
        return pd.Timestamp(year=int(match[1]), month=6 * int(match[2]) - 5, day=1)
    return period_start(label)


def _series_key(key: str) -> str:
    """
    This function turns a data key into the tidy ``series_key``.

    Args:
        key: ``EPB@SNB.devkum{M0,EUR1}``.

    Returns:
        ``"M0.EUR1"``; the whole key when it has no braces.
    """
    match = _KEY_CODES.search(key)
    if match is None:
        return key
    return _KEY_SEP.join(c.strip() for c in match.group(1).split(","))


def _scale(meta: dict[str, Any]) -> int:
    """
    This function reads a series' ``scale``: the power of ten its values are given in.

    Warehouse cubes send ``"3"`` (thousands) or ``"6"`` (millions) next to a
    unit such as ``"CHF"``. Table cubes send an empty text and name the
    magnitude in the unit or the label (``"In CHF millions"``).

    Args:
        meta: The series' ``metadata``.

    Returns:
        The exponent; ``0`` when there is none.

    Raises:
        ValueError: If the scale is not a whole number.
    """
    text = str(meta.get("scale") or "0").strip()
    try:
        return int(text or "0")
    except ValueError as exc:
        msg = f"Unexpected SNB answer: series {meta.get('key')} has scale {text!r}."
        raise ValueError(msg) from exc


def _scaled(value: Any, scale: int) -> Any:
    """
    This function returns a value of the portal in full units.

    Args:
        value: The number as sent, or ``None``.
        scale: The power of ten it is given in.

    Returns:
        The number times ten to the power of ``scale``, moved by its decimal
        point so that no rounding noise appears; ``None`` stays ``None``.
    """
    if value is None or not scale:
        return value
    return float(Decimal(str(value)).scaleb(scale))


def _refuse_unscaled(
    cube_id: str, stored: pd.DataFrame, fresh: pd.DataFrame, payload: dict[str, Any]
) -> None:
    """
    This function refuses to merge scaled values into rows stored without their scale.

    The stored and fetched values of the same series and date are compared:
    without the scale they differ by about ten to the power of it. The median
    decides, so that a few large revisions do not matter.

    Args:
        cube_id: The cube id, for the error.
        stored: The rows the CSV holds for this cube.
        fresh: The fetched rows of the stored series, scaled.
        payload: The answer they come from.

    Raises:
        ValueError: If the stored values lack the scale, or nothing shows that
            they have it.
    """
    scales = {
        _series_key(str(meta.get("key", ""))): _scale(meta)
        for meta in (s.get("metadata") or {} for s in payload["timeseries"])
    }
    scales = {key: scale for key, scale in scales.items() if scale}
    stored = stored[stored["series_key"].isin(scales)]
    if stored.empty:
        return
    both = stored.merge(fresh, on=["series_key", "date"], suffixes=("_old", "_new"))
    ratios = (both["value_new"] / both["value_old"]).abs()
    # 0 for a value stored with its scale, 1 for one stored without it.
    lacking = [
        math.log10(ratio) / scales[key]
        for key, ratio in zip(both["series_key"], ratios, strict=True)
        if 0 < ratio < math.inf
    ]
    if lacking and round(median(lacking)) < 1:
        return
    msg = (
        f"The stored values of cube {cube_id} do not match the portal's scale, "
        "which snb-client 0.3.0 and earlier did not apply: such values are too "
        "small for the unit shown (by 1,000 where the portal counts in "
        "thousands). Updating the file would mix both magnitudes. Delete the "
        "file and fetch it again."
    )
    raise ValueError(msg)


def _refuse_other_labels(
    cube_id: str, lang: str, stored: pd.DataFrame, fresh: pd.DataFrame
) -> None:
    """
    This function refuses to merge rows into a file whose labels are in another language.

    Used for rows whose language was not recorded. A label the SNB has renamed
    since looks the same, so the error names both reasons.

    Args:
        cube_id: The cube id, for the error.
        lang: The client's language, for the error.
        stored: The rows the CSV holds for this cube.
        fresh: The fetched rows of the stored series.

    Raises:
        ValueError: If a stored series has another description or unit.
    """
    columns = ["series_key", "description", "unit"]
    old, new = (
        {
            (str(key), f"{description} ({unit})")
            for key, description, unit in frame[columns]
            .fillna("")
            .drop_duplicates()
            .itertuples(index=False)
        }
        for frame in (stored, fresh)
    )
    now = dict(new)
    differing = sorted((key, text) for key, text in old - new if key in now)
    if not differing:
        return
    key, text = differing[0]
    msg = (
        f"The stored labels of cube {cube_id} differ from those the portal sends "
        f"in {lang!r}: series {key} is stored as {text!r} and now is {now[key]!r}. "
        "The file was made in another language, or the SNB renamed the label. Use "
        "the language of the file (lang, or --lang on the command line), or "
        "delete the file and fetch it again."
    )
    raise ValueError(msg)


def _to_tidy(cube_id: str, payload: dict[str, Any]) -> pd.DataFrame:
    """
    This function builds the tidy frame from a data answer, values in full units.

    Args:
        cube_id: The canonical cube id.
        payload: ``{"timeseries": [...]}``.

    Returns:
        The tidy frame (see :meth:`SNBClient.get_data`).
    """
    frames: list[pd.DataFrame] = []
    dates: dict[str, pd.Timestamp] = {}
    for series in payload.get("timeseries") or []:
        meta = series.get("metadata") or {}
        key = _series_key(str(meta.get("key", "")))
        values = [v for v in series.get("values") or [] if isinstance(v, dict)]
        _log.debug("Series %s: %d observations", key, len(values))
        if not values:
            continue
        description = " | ".join(
            str(h.get("dimItem", "")) for h in series.get("header") or []
        )
        labels = [str(v.get("date", "")) for v in values]
        scale = _scale(meta)
        for label in labels:
            if label not in dates:
                dates[label] = _period_date(label)
        frames.append(
            pd.DataFrame(
                {
                    "date": [dates[label] for label in labels],
                    "cube_id": cube_id,
                    "series_key": key,
                    "description": description,
                    "value": pd.Series(
                        [_scaled(v.get("value"), scale) for v in values],
                        dtype="object",
                    ),
                    "unit": meta.get("unit"),
                }
            )
        )
    if not frames:
        _log.warning("Cube %s returned no observations for this selection", cube_id)
        return empty_tidy(TIDY_DIMS)
    # wrapkit applies the shared column order, dtypes (a missing or blank unit
    # is <NA>, a null value NaN) and the sort by the dimensions, then date.
    frame = tidy_frame(pd.concat(frames, ignore_index=True), TIDY_DIMS)
    _log.info(
        "Fetched %d observations of %d series from cube %s",
        len(frame),
        frame["series_key"].nunique(),
        cube_id,
    )
    return frame


def _to_wide(frame: pd.DataFrame, *, labels: bool) -> pd.DataFrame:
    """
    This function pivots a tidy frame to ``date`` plus one column per series.

    Args:
        frame: A tidy frame of one cube.
        labels: Name the columns by description instead of series key.

    Returns:
        The wide frame, sorted by date.
    """
    if frame.empty:
        return pd.DataFrame({"date": pd.Series(dtype="datetime64[ns]")})
    column = "description" if labels else "series_key"
    wide = frame.pivot_table(
        index="date", columns=column, values="value", aggfunc="first", dropna=False
    )
    wide.columns = [str(c) for c in wide.columns]
    return wide.reset_index()


def _load_existing(existing: str | Path | None) -> pd.DataFrame:
    """
    This function reads a stored CSV into a tidy frame.

    Args:
        existing: A CSV path, or ``None``.

    Returns:
        The stored rows in the tidy shape; an empty tidy frame for ``None``
        and for a missing or empty (zero-byte) file.

    Raises:
        ValueError: If a non-empty file lacks a tidy column.
    """
    like = empty_tidy(TIDY_DIMS)
    if existing is None:
        return like
    frame = read_existing(existing, like, value_cols=["value"])
    if frame.empty:
        return like
    missing = {"date", *TIDY_DIMS, "value"} - set(frame.columns)
    if missing:
        msg = f"existing data is missing required column(s): {sorted(missing)}"
        raise ValueError(msg)
    return tidy_frame(frame, TIDY_DIMS)


def _read_state(path: Path) -> dict[str, Any]:
    """
    This function reads the publication stamps kept next to a CSV.

    Args:
        path: The state file.

    Returns:
        Cube id to its entry (see :data:`STATE_SUFFIX`); empty when the file
        is missing or unreadable (every cube is then downloaded).
    """
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(path: Path, state: dict[str, Any]) -> None:
    """
    This function stores the publication stamps next to a CSV.

    Args:
        path: The state file.
        state: Cube id to its entry (see :data:`STATE_SUFFIX`).
    """
    path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", "utf-8")


def _as_dict(payload: Any) -> dict[str, Any]:
    """
    This function checks that a success payload is a JSON object.

    Args:
        payload: The decoded JSON.

    Returns:
        The payload, typed as a dict.

    Raises:
        ValueError: If it is not an object.
    """
    if isinstance(payload, dict):
        return payload
    msg = f"Unexpected SNB response: expected a JSON object, got {type(payload).__name__}."
    raise ValueError(msg)


def _is_firewall_page(response: requests.Response) -> bool:
    """
    This function tells whether an answer is the portal firewall's HTML error page.

    Args:
        response: The answer.

    Returns:
        ``True`` for the "Technical Error" page.
    """
    kind = response.headers.get("Content-Type", "")
    text = response.text[:4000]
    return "html" in kind.lower() and any(m in text for m in _FIREWALL_MARKERS)


def _raise_for_error(response: requests.Response, cube_id: str | None) -> None:
    """
    This function turns a non-success answer into the package's exception.

    An unknown cube gets HTTP 404 with a JSON body served as text
    (``{"code": "404", "message": "Table x not found"}``); a request the
    firewall refuses gets its HTML "Technical Error" page.

    Args:
        response: The failed response.
        cube_id: The cube the request was about, if any.

    Raises:
        SNBBlockedError: For the firewall's page.
        CubeNotFoundError: For an unknown cube.
        SNBHTTPError: Otherwise.
    """
    if _is_firewall_page(response):
        raise SNBBlockedError(response.url, response.status_code)
    detail = ""
    try:
        body = response.json()
    except ValueError:
        body = None
        detail = " ".join(response.text.split())[:200]
    if isinstance(body, dict):
        detail = str(body.get("message") or "")
    if response.status_code == 404 and cube_id is not None:  # ruff: ignore[magic-value-comparison] - HTTP Not Found
        raise CubeNotFoundError(cube_id, response.url, detail)
    raise SNBHTTPError(response.status_code, response.url, detail)
