"""This module tests :meth:`snb.SNBClient.update_csv`, the incremental CSV update."""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For reading the state file
from typing import Any  # For the decoded answers

import pandas as pd  # For reading back the CSV
import pytest  # For approximate comparisons and raises
import responses  # For mocking the portal
from wrapkit.incremental import SchemaChangeError  # For the refused column change

from snb import SNBClient  # For a client with a cache
from snb.client import STATE_SUFFIX  # For the state file suffix
from tests.conftest import (
    FX,  # For the FX cube id
    GDP,  # For the GDP cube id
    add_route,  # For the mocked routes
    load,  # For loading the fixtures
)

FX_DATA = f"api/cube/{FX}/data/json/en"
FX_LAST = f"api/cube/{FX}/lastUpdate"
FX_DIMS = f"api/cube/{FX}/dimensions/en"


def _stamp(value: str) -> dict[str, str]:
    """This function returns a lastUpdate answer with both stamps set to ``value``."""
    return {"editionDate": value, "publicSinceDate": value}


def _first_run(client, path):
    """This function creates the CSV with the two EUR/USD series."""
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(
        FX_DATA,
        "data_devkum",
        params={"fromDate": "1000", "dimSel": "D0(M0),D1(EUR1,USD1)"},
    )
    return client.update_csv(path, FX, dim_sel="D0(M0),D1(EUR1,USD1)")


@responses.activate
def test_first_run_writes_file_and_state(client, tmp_path):
    """This function checks that the first run writes the full data and the publication stamp."""
    path = tmp_path / "fx.csv"
    changed = _first_run(client, path)
    assert len(changed) == 8
    stored = pd.read_csv(path)
    assert stored.columns.tolist()[:3] == ["date", "cube_id", "series_key"]
    assert len(stored) == 8
    state = json.loads((tmp_path / f"fx.csv{STATE_SUFFIX}").read_text("utf-8"))
    assert state == {FX: "20261201_1430"}


@responses.activate
def test_first_run_names_every_dimension(client, tmp_path):
    """This function checks that a dim_sel that leaves a dimension out stores all of that dimension's items."""
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(
        FX_DATA,
        "data_devkum",
        params={"fromDate": "1000", "dimSel": "D0(M0,M1),D1(USD1)"},
    )
    assert len(client.update_csv(tmp_path / "x.csv", FX, dim_sel={"D1": "USD1"})) == 8


@responses.activate
def test_unchanged_cube_is_skipped(client, tmp_path):
    """This function checks that the same publication stamp means one request, no download and an untouched file."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    before = path.read_bytes()
    responses.reset()
    add_route(FX_LAST, "lastupdate_devkum")
    changed = client.update_csv(path)
    assert changed.empty
    assert len(responses.calls) == 1
    assert path.read_bytes() == before


@responses.activate
def test_republished_cube_adds_and_revises(client, tmp_path):
    """This function checks that a new stamp fetches the stored series from the look-back date."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    responses.reset()
    add_route(FX_LAST, _stamp("20261211_1430"))
    add_route(FX_DIMS, "dims_devkum")
    fresh = load("data_devkum")
    eur = fresh["timeseries"][0]["values"]
    eur[0]["value"] = 9.0  # a revision
    eur.append({"date": "2026-12", "value": 1.8})  # a new month
    # A series the file does not hold is dropped.
    extra = json.loads(json.dumps(fresh["timeseries"][1]))
    extra["metadata"]["key"] = "EPB@SNB.devkum{M1,EUR1}"
    fresh["timeseries"].append(extra)
    add_route(
        FX_DATA,
        fresh,
        params={"fromDate": "2026-11-01", "dimSel": "D0(M0),D1(EUR1,USD1)"},
    )
    changed = client.update_csv(path, lookback_days=0)
    # The new December row and the revised August value.
    assert len(changed) == 2
    stored = pd.read_csv(path)
    assert "M1.EUR1" not in set(stored["series_key"])
    assert (stored["date"] == "2026-12-01").sum() == 1
    # Every row the portal sends back is compared, so the revision is applied.
    eur_aug = stored[
        (stored["series_key"] == "M0.EUR1") & (stored["date"] == "2026-08-01")
    ]
    assert eur_aug["value"].iloc[0] == pytest.approx(9.0)
    state = json.loads((tmp_path / f"fx.csv{STATE_SUFFIX}").read_text("utf-8"))
    assert state[FX] == "20261211_1430"


@responses.activate
def test_republished_without_changes(client, tmp_path):
    """This function checks that a new stamp with identical data leaves the CSV and records the stamp."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    before = path.read_bytes()
    responses.reset()
    add_route(FX_LAST, _stamp("20261211_1430"))
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    changed = client.update_csv(path)
    assert changed.empty
    assert path.read_bytes() == before
    state = json.loads((tmp_path / f"fx.csv{STATE_SUFFIX}").read_text("utf-8"))
    assert state[FX] == "20261211_1430"


def _with_december() -> dict[str, Any]:
    """This function returns the FX answer with December 2026 added to EUR."""
    fresh: dict[str, Any] = load("data_devkum")
    fresh["timeseries"][0]["values"].append({"date": "2026-12", "value": 1.8})
    return fresh


@responses.activate
def test_first_run_ignores_older_cached_data(tmp_path):
    """This function checks that data cached before a publication are not stored under its stamp."""
    path = tmp_path / "fx.csv"
    with SNBClient(cache_dir=tmp_path / "cache") as client:
        add_route(FX_DATA, "data_devkum")
        assert len(client.get_data(FX)) == 8
        responses.reset()
        # The SNB publishes December; the cached answer is still fresh.
        add_route(FX_LAST, _stamp("20270104_1430"))
        add_route(FX_DATA, _with_december())
        assert len(client.get_data(FX)) == 8  # from the cache
        assert len(client.update_csv(path, FX)) == 9
    assert (pd.read_csv(path)["date"] == "2026-12-01").sum() == 1


@responses.activate
def test_later_run_ignores_cached_answers(tmp_path):
    """This function checks that an update of a stored cube, forced or not, asks the portal every time."""
    path = tmp_path / "fx.csv"
    with SNBClient(cache_dir=tmp_path / "cache") as client:
        _first_run(client, path)
        for stamp, answer, added in (
            ("20261211_1430", "data_devkum", 0),
            ("20270104_1430", _with_december(), 1),
        ):
            responses.reset()
            add_route(FX_LAST, _stamp(stamp))
            add_route(FX_DIMS, "dims_devkum")
            add_route(FX_DATA, answer)
            assert len(client.update_csv(path)) == added
            assert len(responses.calls) == 3  # stamp, dimensions and data
        assert client.update_csv(path, force=True).empty
        assert len(responses.calls) == 6


@responses.activate
def test_other_columns_are_refused(client, tmp_path):
    """This function checks that a stored CSV with other columns raises SchemaChangeError and is left alone."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    stored = pd.read_csv(path)
    stored["source"] = "manual"
    stored.to_csv(path, index=False)
    before = path.read_bytes()
    responses.reset()
    add_route(FX_LAST, _stamp("20261211_1430"))
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    with pytest.raises(SchemaChangeError, match="source"):
        client.update_csv(path)
    assert path.read_bytes() == before


@responses.activate
def test_force_and_new_cube(client, tmp_path):
    """This function checks that force re-downloads; a cube not in the file is added in full."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    responses.reset()
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    add_route(f"api/cube/{GDP}/lastUpdate", _stamp("20261130_0900"))
    add_route(f"api/cube/{GDP}/data/json/en", "data_gdpap", params={})
    changed = client.update_csv(path, [FX, GDP], force=True)
    assert set(changed["cube_id"]) == {GDP}
    stored = pd.read_csv(path)
    assert set(stored["cube_id"]) == {FX, GDP}


@responses.activate
def test_unsplittable_keys_fetch_whole_cube(client, tmp_path):
    """This function checks that keys that do not match the dimensions fetch every item of the cube."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    responses.reset()
    add_route(FX_LAST, _stamp("20261211_1430"))
    items = [{"id": "M0", "name": "a"}, {"id": "M1", "name": "b"}]
    dims = [{"id": "D0", "name": "x", "dimensionItems": items}]
    add_route(FX_DIMS, {"cubeId": FX, "dimensions": dims})
    add_route(
        FX_DATA,
        "data_devkum",
        params={"fromDate": "2024-11-01", "dimSel": "D0(M0,M1)"},
    )
    assert client.update_csv(path).empty


def test_state_file_unreadable_means_download(tmp_path):
    """This function checks that a broken state file is ignored."""
    from snb.client import _read_state  # For the state file reader

    bad = tmp_path / "x.json"
    bad.write_text("not json", "utf-8")
    assert _read_state(bad) == {}
    bad.write_text("[1]", "utf-8")
    assert _read_state(bad) == {}


def test_update_needs_cubes(client, tmp_path):
    """This function checks that without a file, cube ids are required."""
    with pytest.raises(ValueError, match="Provide cube ids"):
        client.update_csv(tmp_path / "none.csv")


def test_update_rejects_negative_lookback(client, tmp_path):
    """This function checks that a negative lookback_days is refused."""
    with pytest.raises(ValueError, match="lookback_days"):
        client.update_csv(tmp_path / "x.csv", FX, lookback_days=-1)


def test_update_rejects_empty_cube_list(client, tmp_path):
    """This function checks that an empty cube list is refused."""
    with pytest.raises(ValueError, match="at least one"):
        client.update_csv(tmp_path / "x.csv", " , ")


def test_update_rejects_foreign_csv(client, tmp_path):
    """This function checks that a CSV without the tidy columns is refused."""
    path = tmp_path / "other.csv"
    path.write_text("a,b\n1,2\n", "utf-8")
    with pytest.raises(ValueError, match="missing required column"):
        client.update_csv(path, FX)


@responses.activate
def test_empty_file_counts_as_first_run(client, tmp_path):
    """This function checks that a zero-byte file is treated as no stored data."""
    path = tmp_path / "fx.csv"
    path.write_text("", "utf-8")
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DATA, "data_devkum")
    assert len(client.update_csv(path, FX)) == 8
