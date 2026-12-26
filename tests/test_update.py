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
    WAREHOUSE,  # For the warehouse cube id
    WAREHOUSE_URL,  # For the warehouse cube's URL form
    add_route,  # For the mocked routes
    load,  # For loading the fixtures
)

FX_DATA = f"api/cube/{FX}/data/json/en"
FX_LAST = f"api/cube/{FX}/lastUpdate"
FX_DIMS = f"api/cube/{FX}/dimensions/en"
BANKS = f"api/warehouse/cube/{WAREHOUSE_URL}"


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
    assert state == {FX: {"lang": "en", "published": "20261201_1430"}}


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
    assert state[FX]["published"] == "20261211_1430"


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
    assert state[FX]["published"] == "20261211_1430"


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


def _serve_banks(stamp, answer="data_warehouse"):
    """This function serves the warehouse cube, whose values have scale 3, under a publication stamp."""
    responses.reset()
    add_route(f"{BANKS}/lastUpdate", _stamp(stamp))
    add_route(f"{BANKS}/dimensions/en", "dims_warehouse")
    add_route(f"{BANKS}/data/json/en", answer)


def _as_stored_before(path, factor=1.0):
    """This function turns a CSV and its state file into what version 0.3.0 wrote: bare stamps."""
    stored = pd.read_csv(path)
    stored["value"] *= factor
    stored.to_csv(path, index=False, lineterminator="\n")
    state_path = path.with_name(path.name + STATE_SUFFIX)
    state = json.loads(state_path.read_text("utf-8"))
    bare = {k: v["published"] if isinstance(v, dict) else v for k, v in state.items()}
    state_path.write_text(json.dumps(bare), "utf-8")
    return state_path


@pytest.mark.parametrize("stamp", ["20261201_1430", "20270601_0900"])
@responses.activate
def test_old_file_without_the_scale_is_refused(client, tmp_path, stamp):
    """This function checks that a file of unscaled values is not mixed with scaled ones, republished or not."""
    path = tmp_path / "banks.csv"
    _serve_banks("20261201_1430")
    client.update_csv(path, WAREHOUSE)
    state_path = _as_stored_before(path, 0.001)
    before = (path.read_bytes(), state_path.read_bytes())
    _serve_banks(stamp)
    with pytest.raises(ValueError, match=r"scale.*[Dd]elete the file"):
        client.update_csv(path)
    assert (path.read_bytes(), state_path.read_bytes()) == before
    # Deleting the CSV, as the message says, is enough.
    path.unlink()
    client.update_csv(path, WAREHOUSE)
    assert pd.read_csv(path)["value"].tolist() == [3.0e12, 3.5e12]


@responses.activate
def test_old_file_that_cannot_be_judged_is_refused(client, tmp_path):
    """This function checks that stored zeros, which fit any scale, do not let an old file through."""
    path = tmp_path / "banks.csv"
    _serve_banks("20261201_1430")
    client.update_csv(path, WAREHOUSE)
    _as_stored_before(path, 0.0)
    _serve_banks("20270601_0900")
    with pytest.raises(ValueError, match="scale"):
        client.update_csv(path)


@responses.activate
def test_scaled_file_is_updated(client, tmp_path):
    """This function checks that a file of scaled values grows in the same units, revisions included."""
    path = tmp_path / "banks.csv"
    _serve_banks("20261201_1430")
    client.update_csv(path, WAREHOUSE)
    fresh = load("data_warehouse")
    values = fresh["timeseries"][0]["values"]
    values[1]["value"] = 3.0e6  # even a revision by a factor of about 1,000
    values.append({"date": "2026", "value": 4.0e9})
    _serve_banks("20270601_0900", fresh)
    assert len(client.update_csv(path)) == 2
    assert pd.read_csv(path)["value"].tolist() == [3.0e12, 3.0e9, 4.0e12]


@responses.activate
def test_exported_file_is_continued(client, tmp_path):
    """This function checks that a file of scaled values without a state file (from to_csv) is updated."""
    path = tmp_path / "banks.csv"
    _serve_banks("20261201_1430")
    client.to_csv(path, WAREHOUSE)
    assert client.update_csv(path).empty
    assert pd.read_csv(path)["value"].tolist() == [3.0e12, 3.5e12]


@responses.activate
def test_old_file_without_scaled_series_is_updated(client, tmp_path):
    """This function checks that an old file of a cube without a scale is checked once, then skipped as before."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    before = path.read_bytes()
    _as_stored_before(path)
    responses.reset()
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    assert client.update_csv(path).empty
    assert len(responses.calls) == 3  # downloaded although the stamp is unchanged
    assert path.read_bytes() == before
    responses.reset()
    add_route(FX_LAST, "lastupdate_devkum")
    assert client.update_csv(path).empty
    assert len(responses.calls) == 1


@responses.activate
def test_items_the_file_lacks_are_named(client, tmp_path, caplog):
    """This function checks that an update says which items of the cube, or of dim_sel, a stored file lacks."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)  # holds M0.EUR1 and M0.USD1
    _as_stored_before(path)
    responses.reset()
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")

    def warnings(**options):
        caplog.clear()
        assert client.update_csv(path, FX, **options).empty
        return [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]

    # A file of an earlier version, whose dim_sel may have lost items.
    (message,) = warnings()
    assert "1 of 2 items of D0 (M1) and 1 of 3 items of D1 (GBP1)" in message
    assert "delete the file" in message
    # Checked once: no warning about items left out on purpose on every run.
    assert warnings(force=True) == []
    assert warnings(force=True, dim_sel="D0(M0),D1(EUR1,USD1)") == []
    # An item that is asked for but not in the file is never left silent.
    (message,) = warnings(force=True, dim_sel={"D0": "M0", "D1": iter(["GBP1"])})
    assert "for 1 of 1 items of D1 (GBP1)." in message


@responses.activate
def test_old_file_stays_unchecked_while_a_series_is_missing(client, tmp_path):
    """This function checks that a cube counts as checked only once the portal sent all its stored series."""
    path = tmp_path / "banks.csv"
    _serve_banks("20261201_1430")
    client.update_csv(path, WAREHOUSE)
    state_path = _as_stored_before(path, 0.001)
    _serve_banks("20270601_0900", {"timeseries": []})
    assert client.update_csv(path).empty
    assert json.loads(state_path.read_text("utf-8")) == {WAREHOUSE: "20270601_0900"}
    _serve_banks("20270601_0900")
    with pytest.raises(ValueError, match="scale"):
        client.update_csv(path)


def _relabelled(name="Monatsmittel", unit="Kurse in CHF"):
    """This function returns the FX answer with other labels and unit texts, as another language has."""
    answer = load("data_devkum")
    for series in answer["timeseries"]:
        series["header"][0]["dimItem"] = name
        series["metadata"]["unit"] = unit
    return answer


def _serve_german(stamp):
    """This function serves the FX cube to a client with lang="de"."""
    responses.reset()
    add_route(FX_LAST, _stamp(stamp))
    add_route(f"api/cube/{FX}/dimensions/de", "dims_devkum")
    add_route(f"api/cube/{FX}/data/json/de", _relabelled())


@pytest.mark.parametrize("stamp", ["20261201_1430", "20261211_1430"])
@responses.activate
def test_other_language_is_refused(client, tmp_path, stamp):
    """This function checks that a file keeps one language: another one is refused by name, before any request."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    before = path.read_bytes()
    _serve_german(stamp)
    with (
        SNBClient(lang="de") as german,
        pytest.raises(ValueError, match=r"'en'.*'de'.*[Dd]elete the file"),
    ):
        german.update_csv(path)
    assert path.read_bytes() == before
    assert len(responses.calls) == 0


@responses.activate
def test_other_language_in_an_old_file_is_refused(client, tmp_path):
    """This function checks that a file whose language was not recorded is judged by its labels."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    state_path = _as_stored_before(path)
    before = (path.read_bytes(), state_path.read_bytes())
    _serve_german("20261211_1430")
    with (
        SNBClient(lang="de") as german,
        pytest.raises(ValueError, match=r"M0\.EUR1.*Monthly average.*Monatsmittel"),
    ):
        german.update_csv(path)
    assert (path.read_bytes(), state_path.read_bytes()) == before


@responses.activate
def test_language_is_recorded(client, tmp_path):
    """This function checks that the state file names the language, also for an old file once it is checked."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    entry = {FX: {"lang": "en", "published": "20261201_1430"}}
    state_path = path.with_name(path.name + STATE_SUFFIX)
    assert json.loads(state_path.read_text("utf-8")) == entry
    _as_stored_before(path)
    responses.reset()
    add_route(FX_LAST, "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    client.update_csv(path)
    assert json.loads(state_path.read_text("utf-8")) == entry


@responses.activate
def test_renamed_label_keeps_dates_in_order(client, tmp_path):
    """This function checks that a label the SNB renames does not put the recent rows before the older ones."""
    path = tmp_path / "fx.csv"
    _first_run(client, path)
    responses.reset()
    add_route(FX_LAST, _stamp("20261211_1430"))
    add_route(FX_DIMS, "dims_devkum")
    answer = _relabelled("Average", "Rates at 11 am. in CHF")
    for series in answer["timeseries"]:
        del series["values"][0]
    add_route(FX_DATA, answer)
    client.update_csv(path, lookback_days=30)
    stored = pd.read_csv(path)
    for _, rows in stored.groupby("series_key"):
        assert rows["date"].is_monotonic_increasing
        assert rows["description"].nunique() == 2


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
