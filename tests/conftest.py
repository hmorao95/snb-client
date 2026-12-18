"""
This module provides shared pytest fixtures for the snb test-suite.

The files in ``tests/fixtures`` copy the structure of real answers of the SNB
data portal, recorded on 2026-12-11, with synthetic numbers (see
``tests/fixtures/NOTICE.md``). Unregistered URLs fail the test, so no test
touches the network.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import copy  # For fresh copies of the fixtures
import json  # For reading and serving the fixtures
from pathlib import Path  # For the fixture directory
from typing import TYPE_CHECKING, Any  # For type hints

import pytest  # For fixtures
import responses  # For registering the mocked routes
from responses import matchers  # For matching query parameters
from wrapkit.testing import cli_logger_fixture  # For the CLI logger cleanup fixture

from snb import SNBClient  # For the client the fixtures build
from snb.cli import _CLI_HANDLER_FLAG  # For the CLI's handler flag

if TYPE_CHECKING:
    from collections.abc import Iterator  # For the fixture's return type

# wrapkit's fixtures: recorded sleeps, fresh throttles, an isolated home.
pytest_plugins = ["wrapkit.testing"]

# Root URL every mocked ``responses`` route is registered against.
BASE = "https://data.snb.ch"

# Where the fixtures live.
FIXTURES = Path(__file__).parent / "fixtures"

# Cube ids used across the tests.
FX = "devkum"
GDP = "gdpap"
WAREHOUSE = "BSTA@SNB.JAHR_U.BIL.AKT.TOT"
WAREHOUSE_URL = "BSTA.SNB.JAHR_U.BIL.AKT.TOT"

_CACHE: dict[str, Any] = {}


def load(name: str) -> Any:
    """
    This function returns a fresh copy of a JSON fixture.

    Args:
        name: The fixture's file name without ``.json``.

    Returns:
        The decoded JSON.
    """
    if name not in _CACHE:
        _CACHE[name] = json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))
    return copy.deepcopy(_CACHE[name])


def add_route(
    path: str,
    payload: Any,
    *,
    params: dict[str, str] | None = None,
    status: int = 200,
    content_type: str = "application/json",
) -> None:
    """
    This function registers a JSON answer of the portal.

    Args:
        path: The path below the base URL (``api/cube/devkum/dimensions/en``).
        payload: The JSON to serve, a fixture name as ``str``, or raw text as
            ``bytes``.
        params: When given, the route only matches exactly this query.
        status: The HTTP status.
        content_type: The answer's content type.
    """
    if isinstance(payload, bytes):
        body = payload
    else:
        data = load(payload) if isinstance(payload, str) else payload
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    match = [matchers.query_param_matcher(params)] if params is not None else []
    responses.add(
        responses.GET,
        f"{BASE}/{path}",
        body=body,
        status=status,
        content_type=content_type,
        match=match,
    )


def firewall_page() -> bytes:
    """
    This function returns the firewall's error page.

    Returns:
        The HTML bytes.
    """
    return (FIXTURES / "firewall.html").read_bytes()


@pytest.fixture
def client() -> Iterator[SNBClient]:
    """This function returns a client without an on-disk cache."""
    with SNBClient(cache_dir=None) as instance:
        yield instance


@pytest.fixture(autouse=True)
def _home(isolated_home: Path) -> None:
    """
    This function points the home directory at a temporary folder.

    ``DEFAULT_CACHE_DIR`` means ``~/.cache/snb``; a test that opts in to it
    must not touch the real home directory.
    """


# Undo any CLI logging setup a test made, so tests stay independent.
_reset_package_logger = cli_logger_fixture("snb", _CLI_HANDLER_FLAG)


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """
    This function records wrapkit's throttle and retries sleeps instead of sleeping.

    The throttle's request history is shared per host across clients, so it
    is also cleared, letting each test start with a fresh budget.

    Returns:
        The seconds each sleep asked for, in order.
    """
    return wrapkit_sleeps
