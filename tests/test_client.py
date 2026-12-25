"""This module tests :class:`snb.SNBClient`: requests, parsing, errors and exports."""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For copying a series of an answer
import math  # For checking NaN values
from datetime import date, datetime  # For the expected dates and stamps

import pandas as pd  # For timestamps and frame comparisons
import polars as pl  # For the polars frame type
import pytest  # For parametrising and raises
import requests  # For a caller's session
import responses  # For mocking the portal
from wrapkit.cache import DEFAULT_CACHE_DIR  # For the default cache directory
from wrapkit.http import RateLimitError  # For the error a too-fast rate raises

import snb.client as snb_client  # For the client's private helpers
from snb import (
    CubeNotFoundError,  # For an unknown cube
    SNBBlockedError,  # For the firewall's block page
    SNBClient,  # For the client
    SNBHTTPError,  # For other HTTP errors
    dim_sel_text,  # For the dimSel text builder
)
from tests.conftest import (
    FX,  # For the FX cube id
    GDP,  # For the GDP cube id
    WAREHOUSE,  # For the warehouse cube id
    WAREHOUSE_URL,  # For the warehouse cube's URL form
    add_route,  # For the mocked routes
    firewall_page,  # For the firewall's block page
    load,  # For loading the fixtures
)

FX_DATA = f"api/cube/{FX}/data/json/en"
FX_DIMS = f"api/cube/{FX}/dimensions/en"
# Every item of the FX fixture's dimensions.
FX_ALL = "D0(M0,M1),D1(EUR1,GBP1,USD1)"


# -- construction ------------------------------------------------------------


def test_rejects_unknown_language():
    """This function checks that only en, de and fr are accepted (the portal falls back to German)."""
    with pytest.raises(ValueError, match="lang must be one of"):
        SNBClient(lang="it")


def test_language_is_normalised():
    """This function checks that the language is case-insensitive."""
    with SNBClient(lang=" FR ") as client:
        assert client.lang == "fr"


def test_rate_limit_is_a_ceiling():
    """This function checks that asking for more than one request per second is refused."""
    with pytest.raises(RateLimitError):
        SNBClient(requests_per_second=5)


def test_close_leaves_a_callers_session_open():
    """This function checks that a session the caller passed is not closed by the client."""
    session = requests.Session()
    with SNBClient(session=session) as client:
        assert client._session is session
    assert session.adapters  # still usable


# -- data --------------------------------------------------------------------


@responses.activate
def test_get_data_tidy(client):
    """This function checks that the JSON answer becomes the tidy frame, sorted by series then date."""
    add_route(FX_DATA, "data_devkum", params={})
    frame = client.get_data(FX)

    assert frame.columns.tolist() == [
        "date",
        "cube_id",
        "series_key",
        "description",
        "value",
        "unit",
    ]
    assert frame["series_key"].unique().tolist() == ["M0.EUR1", "M0.USD1"]
    assert frame["date"].iloc[0] == pd.Timestamp("2026-08-01")
    assert frame["description"].iloc[0] == "Monthly average | Europe - EUR 1"
    assert frame["unit"].iloc[0] == "Rates at 11 am. in CHF"
    assert frame["cube_id"].unique().tolist() == [FX]
    # A null value is NaN.
    assert math.isnan(frame["value"].iloc[2])
    assert str(frame["value"].dtype) == "float64"


@responses.activate
def test_get_data_sends_filters(client):
    """This function checks that start, end and dim_sel go out as fromDate, toDate and dimSel."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(
        FX_DATA,
        "data_devkum",
        params={
            "fromDate": "2026-08",
            "toDate": "2026-11",
            "dimSel": "D0(M0),D1(EUR1,USD1)",
        },
    )
    frame = client.get_data(
        FX,
        start="2026-08",
        end="2026-11",
        dim_sel={"D0": "M0", "D1": ["EUR1", "USD1"]},
    )
    assert len(frame) == 8
    sent = responses.calls[-1].request
    assert sent.headers["User-Agent"].startswith("Mozilla/5.0 (compatible; snb-client/")


@pytest.mark.parametrize(
    ("asked", "sent"),
    [
        # The portal gives a dimension that the request does not name only its
        # default items, and a request without fromDate only its last periods.
        ({"start": "2026-08"}, {"fromDate": "2026-08", "dimSel": FX_ALL}),
        (
            {"end": "2020"},
            {"fromDate": "1000", "toDate": "2020", "dimSel": FX_ALL},
        ),
        (
            {"dim_sel": {"D1": ["EUR1", "USD1"]}},
            {"fromDate": "1000", "dimSel": "D0(M0,M1),D1(EUR1,USD1)"},
        ),
        (
            {"dim_sel": "D1(EUR1),D1(USD1),D0(M0)"},
            {"fromDate": "1000", "dimSel": "D0(M0),D1(EUR1,USD1)"},
        ),
    ],
)
@responses.activate
def test_filtered_request_names_every_dimension(client, asked, sent):
    """This function checks that a request with any filter names all the items of the dimensions left out."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum", params=sent)
    assert len(client.get_data(FX, **asked)) == 8


@responses.activate
def test_exports_name_every_dimension(client, tmp_path):
    """This function checks that the file writers with a start send the whole selection too."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum", params={"fromDate": "2026", "dimSel": FX_ALL})
    assert client.to_csv(tmp_path / "a.csv", FX, start="2026") == 8
    assert client.to_excel(tmp_path / "a.xlsx", FX, start="2026") == 8
    assert client.to_parquet(tmp_path / "a.parquet", FX, start="2026").exists()


@pytest.mark.parametrize("dims", [[], [{"id": "D0", "name": "x"}]])
@responses.activate
def test_cube_without_listed_items(client, dims):
    """This function checks that a cube whose dimensions list no items is asked with the filters given."""
    add_route(f"api/cube/{GDP}/dimensions/en", {"cubeId": GDP, "dimensions": dims})
    add_route(f"api/cube/{GDP}/data/json/en", "data_gdpap", params={"fromDate": "2025"})
    assert len(client.get_data(GDP, start="2025")) == 3


@responses.activate
def test_unknown_dimension_is_refused(client):
    """This function checks that a dimension the cube does not have is an error that names its own."""
    add_route(FX_DIMS, "dims_devkum")
    with pytest.raises(ValueError, match=r"'d1'.*D0, D1"):
        client.get_data(FX, dim_sel={"d1": "EUR1"})
    assert len(responses.calls) == 1  # no data request


@responses.activate
def test_get_data_quarterly_without_unit(client):
    """This function checks that quarter labels are period starts; a missing unit is <NA>."""
    add_route(f"api/cube/{GDP}/data/json/en", "data_gdpap")
    frame = client.get_data(GDP)
    assert frame["date"].tolist() == [
        pd.Timestamp("2025-07-01"),
        pd.Timestamp("2025-10-01"),
        pd.Timestamp("2026-01-01"),
    ]
    assert frame["unit"].isna().all()
    assert frame["series_key"].iloc[0] == "WMF.S"


@pytest.mark.parametrize("cube", [WAREHOUSE, WAREHOUSE_URL])
@responses.activate
def test_warehouse_cube(client, cube):
    """This function checks that warehouse cubes use their own path; both spellings of the id work."""
    add_route(f"api/warehouse/cube/{WAREHOUSE_URL}/data/json/en", "data_warehouse")
    frame = client.get_data(cube)
    assert frame["cube_id"].unique().tolist() == [WAREHOUSE]
    assert frame["date"].dt.year.tolist() == [2024, 2025]
    # The fixture's scale is 3 and its unit CHF: 3.0e9 thousand francs.
    assert frame["value"].tolist() == [3.0e12, 3.5e12]
    assert frame["unit"].unique().tolist() == ["CHF"]


@pytest.mark.parametrize(
    ("scale", "expected"),
    [
        ("6", 1_234_560_000.0),
        ("3", 1_234_560.0),
        ("0", 1234.56),
        ("", 1234.56),
        (None, 1234.56),
    ],
)
@responses.activate
def test_scale_is_applied(client, scale, expected):
    """This function checks that a value is multiplied by ten to the power of its series' scale."""
    payload = load("data_warehouse")
    series = payload["timeseries"][0]
    series["metadata"]["scale"] = scale
    series["values"] = [
        {"date": "2024", "value": 1234.56},
        {"date": "2025", "value": None},
    ]
    # A second series of the same answer without a scale stays as it is.
    plain = json.loads(json.dumps(series))
    plain["metadata"].update(key="X{T,A30}", scale="", unit="In percent")
    payload["timeseries"].append(plain)
    add_route(f"api/warehouse/cube/{WAREHOUSE_URL}/data/json/en", payload)
    frame = client.get_data(WAREHOUSE)
    values = frame.groupby("series_key")["value"].apply(list)
    assert values["U.A30"][0] == expected
    assert math.isnan(values["U.A30"][1])
    assert values["T.A30"][:1] == [1234.56]


@responses.activate
def test_unknown_scale_is_refused(client):
    """This function checks that a scale that is not a whole number is an error, not a wrong value."""
    payload = load("data_warehouse")
    payload["timeseries"][0]["metadata"]["scale"] = "thousands"
    add_route(f"api/warehouse/cube/{WAREHOUSE_URL}/data/json/en", payload)
    with pytest.raises(ValueError, match="scale 'thousands'"):
        client.get_data(WAREHOUSE)


@responses.activate
def test_raw_answer_keeps_scale_and_value(client):
    """This function checks that get_data_raw returns the portal's number and scale, unmultiplied."""
    add_route(f"api/warehouse/cube/{WAREHOUSE_URL}/data/json/en", "data_warehouse")
    series = client.get_data_raw(WAREHOUSE)["timeseries"][0]
    assert series["metadata"]["scale"] == "3"
    assert series["values"][0] == {"date": "2024", "value": 3.0e9}


@responses.activate
def test_empty_selection_gives_empty_frame(client, caplog):
    """This function checks that an unknown item gives an empty answer, and a warning, not an error."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, {"timeseries": []})
    with caplog.at_level("WARNING", logger="snb"):
        frame = client.get_data(FX, dim_sel="D0(XX)")
    assert frame.empty
    assert frame.columns.tolist()[0] == "date"
    assert "no observations" in caplog.text


@responses.activate
def test_series_without_values_is_skipped(client):
    """This function checks that a series with no values in the window adds no rows."""
    payload = load("data_devkum")
    payload["timeseries"][1]["values"] = []
    add_route(FX_DATA, payload)
    frame = client.get_data(FX)
    assert frame["series_key"].unique().tolist() == ["M0.EUR1"]


@responses.activate
def test_get_data_wide(client):
    """This function checks that wide=True pivots to one column per series key, or per label."""
    add_route(FX_DATA, "data_devkum")
    add_route(FX_DATA, "data_devkum")
    wide = client.get_data(FX, wide=True)
    assert wide.columns.tolist() == ["date", "M0.EUR1", "M0.USD1"]
    assert len(wide) == 4
    labelled = client.get_data(FX, wide=True, labels=True)
    assert "Monthly average | Europe - EUR 1" in labelled.columns


@responses.activate
def test_get_data_wide_empty(client):
    """This function checks that an empty wide result keeps its date column."""
    add_route(FX_DATA, {"timeseries": []})
    assert client.get_data(FX, wide=True).columns.tolist() == ["date"]


@responses.activate
def test_get_data_polars(client):
    """This function checks that as_polars=True returns a polars frame."""
    add_route(FX_DATA, "data_devkum")
    frame = client.get_data(FX, as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.height == 8


@responses.activate
def test_raw_answer_needs_timeseries(client):
    """This function checks that a success answer without a timeseries list is a ValueError."""
    add_route(FX_DATA, {"something": 1})
    with pytest.raises(ValueError, match="no 'timeseries'"):
        client.get_data_raw(FX)


@responses.activate
def test_non_object_answer(client):
    """This function checks that a JSON answer that is not an object is a ValueError."""
    add_route(FX_DATA, [1, 2])
    with pytest.raises(ValueError, match="expected a JSON object"):
        client.get_data(FX)


@responses.activate
def test_non_json_answer(client):
    """This function checks that a success answer that is not JSON (nor the firewall) is a ValueError."""
    add_route(FX_DATA, b"hello", content_type="text/plain")
    with pytest.raises(ValueError, match="not JSON"):
        client.get_data(FX)


@pytest.mark.parametrize("bad", ["", "a b", "x/y"])
def test_bad_cube_id(client, bad):
    """This function checks that an id with characters that do not belong in one is refused."""
    with pytest.raises(ValueError, match="Not an SNB cube id"):
        client.get_data(bad)


@pytest.mark.parametrize("bad", ["soon", "2024-13x", "2024-W12"])
@responses.activate
def test_bad_dates(client, bad):
    """This function checks that a start or end that is not a period is refused before any request."""
    for bound in ("start", "end"):
        with pytest.raises(ValueError, match="must be a period"):
            client.get_data(FX, **{bound: bad})
    assert len(responses.calls) == 0


@responses.activate
def test_malformed_selection_is_refused_before_any_request(client):
    """This function checks that a malformed dim_sel costs no request."""
    with pytest.raises(ValueError, match="dim_sel"):
        client.get_data(FX, dim_sel="D0")
    assert len(responses.calls) == 0


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("2024", "2024-01-01"),
        ("2024-Q3", "2024-07-01"),
        ("2024-H2", "2024-07-01"),
        ("2024-S1", "2024-01-01"),
        ("2024-06", "2024-06-01"),
        ("2024-06-15", "2024-06-15"),
    ],
)
def test_period_dates(label, expected):
    """This function checks that each period spelling maps to its first day."""
    assert snb_client._period_date(label) == pd.Timestamp(expected)


def test_series_key_without_braces():
    """This function checks that a key without item codes is kept whole."""
    assert snb_client._series_key("EPB@SNB.x") == "EPB@SNB.x"


# -- dim_sel -----------------------------------------------------------------


def test_dim_sel_text_forms():
    """This function checks that mappings and text render to the portal's syntax."""
    assert dim_sel_text({"D0": "M0", "D1": ("EUR1", "USD1")}) == "D0(M0),D1(EUR1,USD1)"
    assert dim_sel_text(" D0(M0), D1(EUR1, USD1) ") == "D0(M0),D1(EUR1,USD1)"


@pytest.mark.parametrize("bad", ["D0", "D0()", "(M0)", "D0(M0", {}, {"D0": []}])
def test_dim_sel_text_rejects(bad):
    """This function checks that malformed selections are refused."""
    with pytest.raises(ValueError, match="dim_sel"):
        dim_sel_text(bad)


def test_selection_for():
    """This function checks that stored series keys rebuild a covering selection."""
    keys = ["M0.EUR1", "M0.USD1", "M1.EUR1"]
    assert snb_client._selection_for(keys, ["D0", "D1"]) == "D0(M0,M1),D1(EUR1,USD1)"
    assert snb_client._selection_for(["A"], ["D0", "D1"]) is None
    assert snb_client._selection_for(["A"], []) is None


# -- metadata ----------------------------------------------------------------


@responses.activate
def test_dimensions(client):
    """This function checks that groups are flattened into the item's path and label."""
    add_route(f"api/cube/{FX}/dimensions/en", "dims_devkum")
    dims = client.dimensions(FX)
    assert [d.id for d in dims] == ["D0", "D1"]
    eur = dims[1].items[0]
    assert (eur.id, eur.name, eur.path) == ("EUR1", "EUR 1", ("Europe",))
    assert eur.label == "Europe - EUR 1"
    assert dims[0].items[0].label == "Monthly average"


@responses.activate
def test_dimensions_frame(client):
    """This function checks that the frame lists one row per item."""
    add_route(f"api/warehouse/cube/{WAREHOUSE_URL}/dimensions/de", "dims_warehouse")
    with SNBClient(lang="de") as german:
        frame = german.dimensions_frame(WAREHOUSE)
    assert frame.columns.tolist() == [
        "dimension_id",
        "dimension",
        "item_id",
        "item",
        "label",
    ]
    assert frame["item_id"].tolist() == ["U", "A30", "G10"]


@responses.activate
def test_last_update(client):
    """This function checks that the stamps are parsed; the answer is never cached."""
    add_route(f"api/cube/{FX}/lastUpdate", "lastupdate_devkum")
    stamp = client.last_update(FX)
    assert stamp.cube_id == FX
    assert stamp.public_since == datetime(2026, 12, 1, 14, 30)  # ruff: ignore[call-datetime-without-tzinfo]
    assert stamp.raw["publicSinceDate"] == "20261201_1430"


@responses.activate
def test_cube_info(client):
    """This function checks that the page stamp is fetched once, then the info."""
    add_route("json/application/properties", "properties")
    add_route(
        "json/table/getCubeInfo",
        "cubeinfo_rendoblim",
        params={
            "cubeId": "rendoblim",
            "lang": "en",
            "isWarehouse": "false",
            "pageViewTime": "20261211_170257",
        },
    )
    info = client.cube_info("rendoblim")
    assert info.title.startswith("Yields on bond issues")
    assert info.public_since == date(2025, 9, 1)
    assert info.unit == "In percent"
    assert info.notes == ("A synthetic note with a link & an entity.",)
    # A second call reuses the page stamp.
    add_route("json/table/getCubeInfo", "cubeinfo_rendoblim")
    client.cube_info("rendoblim")
    paths = [c.request.path_url.split("?")[0] for c in responses.calls]
    assert paths.count("/json/application/properties") == 1


def test_cube_info_refuses_warehouse(client):
    """This function checks that warehouse cubes are refused before any request (the firewall blocks them)."""
    with pytest.raises(ValueError, match="table cubes only"):
        client.cube_info(WAREHOUSE)


@responses.activate
def test_cube_info_sparse(client):
    """This function checks that missing fields are None."""
    add_route("json/application/properties", "properties")
    add_route("json/table/getCubeInfo", {"title": "T"})
    info = client.cube_info("x")
    assert info.title == "T"
    assert info.public_since is None
    assert info.unit is None


@responses.activate
def test_selection_without_start_asks_full_history(client):
    """This function checks that a dim_sel without start sends fromDate=1000 (else 13 periods come back)."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(
        FX_DATA,
        "data_devkum",
        params={"fromDate": "1000", "dimSel": "D0(M0),D1(EUR1)"},
    )
    assert len(client.get_data(FX, dim_sel="D0(M0),D1(EUR1)")) == 8


@responses.activate
def test_page_stamp_missing(client):
    """This function checks that properties without a pageViewTime are a ValueError."""
    add_route("json/application/properties", {"applicationId": "x"})
    with pytest.raises(ValueError, match="pageViewTime"):
        client.topics()


@responses.activate
def test_topics(client):
    """This function checks that the topic tree becomes one row per entry."""
    add_route("json/application/properties", "properties")
    payload = load("topics")
    payload["publicationTopics"].append("junk")
    payload["publicationTopics"][0]["subTopics"].append("junk")
    add_route(
        "json/topic/getTopicsWithRootSubTopics",
        payload,
        params={"lang": "en", "pageViewTime": "20261211_170257", "cache": "true"},
    )
    frame = client.topics()
    assert len(frame) == 4
    assert frame["cube_id"].dropna().tolist() == ["snbbipo", "devkum"]
    assert frame["kind"].tolist() == ["NOTES", "DATA", "DATA", "DATA"]
    assert frame["chart_id"].dropna().tolist() == ["snbmobalech"]


# -- errors ------------------------------------------------------------------


@responses.activate
def test_unknown_cube(client):
    """This function checks that the portal's 404 (JSON served as text) is CubeNotFoundError."""
    add_route(
        "api/cube/nosuchcube/data/json/en",
        {"code": "404", "message": "Table nosuchcube not found"},
        status=404,
        content_type="text/plain;charset=UTF-8",
    )
    with pytest.raises(CubeNotFoundError, match="Table nosuchcube not found") as info:
        client.get_data("nosuchcube")
    assert info.value.cube_id == "nosuchcube"
    assert info.value.status_code == 404


@responses.activate
def test_firewall_page(client):
    """This function checks that the firewall's HTML page is SNBBlockedError, not retried."""
    add_route(
        "json/application/properties",
        firewall_page(),
        status=400,
        content_type="text/html;charset=UTF-8",
    )
    with pytest.raises(SNBBlockedError, match="firewall"):
        client.topics()
    assert len(responses.calls) == 1


@responses.activate
def test_firewall_page_with_success_status(client):
    """This function checks that the firewall page is recognised even with HTTP 200."""
    add_route(FX_DATA, firewall_page(), content_type="text/html")
    with pytest.raises(SNBBlockedError):
        client.get_data(FX)


@responses.activate
def test_other_http_error(client):
    """This function checks that other failures are SNBHTTPError with the body's detail."""
    add_route(FX_DATA, b"<p>Bad things</p>", status=400, content_type="text/html")
    with pytest.raises(SNBHTTPError, match="Bad things") as info:
        client.get_data(FX)
    assert info.value.status_code == 400


@responses.activate
def test_server_error_is_retried(client, sleeps):
    """This function checks that a 503 is retried before succeeding."""
    add_route(FX_DATA, {"message": "busy"}, status=503)
    add_route(FX_DATA, "data_devkum")
    assert len(client.get_data(FX)) == 8
    assert len(responses.calls) == 2
    assert sleeps


@responses.activate
def test_not_found_without_cube_is_http_error(client):
    """This function checks that a 404 on a non-cube endpoint is a plain SNBHTTPError."""
    add_route("json/application/properties", {"message": "gone"}, status=404)
    with pytest.raises(SNBHTTPError, match="gone") as info:
        client.topics()
    assert not isinstance(info.value, CubeNotFoundError)


# -- cache and throttle ------------------------------------------------------


@responses.activate
def test_cache_opt_in(tmp_path):
    """This function checks that with a cache folder, a repeated call is served from disk."""
    add_route(FX_DATA, "data_devkum")
    with SNBClient(cache_dir=tmp_path / "cache") as cached:
        first = cached.get_data(FX)
        second = cached.get_data(FX)
    pd.testing.assert_frame_equal(first, second)
    assert len(responses.calls) == 1


@responses.activate
def test_default_cache_dir_and_last_update_not_cached():
    """This function checks that DEFAULT_CACHE_DIR works; publication stamps always go to the portal."""
    add_route(f"api/cube/{FX}/lastUpdate", "lastupdate_devkum")
    with SNBClient(cache_dir=DEFAULT_CACHE_DIR) as cached:
        cached.last_update(FX)
        cached.last_update(FX)
    assert len(responses.calls) == 2


@responses.activate
def test_failed_answers_are_not_cached(tmp_path):
    """This function checks that an unknown cube, a firewall page and a body that is not JSON are asked again."""
    add_route(
        "api/cube/nosuchcube/data/json/en",
        {"code": "404", "message": "Table nosuchcube not found"},
        status=404,
    )
    add_route(FX_DATA, firewall_page(), content_type="text/html")
    add_route(f"api/cube/{GDP}/data/json/en", b"nope", content_type="text/plain")
    with SNBClient(cache_dir=tmp_path / "cache") as cached:
        for _ in range(2):
            with pytest.raises(CubeNotFoundError):
                cached.get_data("nosuchcube")
            with pytest.raises(SNBBlockedError):
                cached.get_data(FX)
            with pytest.raises(ValueError, match="not JSON"):
                cached.get_data(GDP)
    assert len(responses.calls) == 6
    assert not list((tmp_path / "cache").glob("*.json"))


@responses.activate
def test_own_user_agent_through_a_callers_session():
    """This function checks that the client's User-Agent is sent even when the caller's session has one."""
    add_route(f"api/cube/{FX}/lastUpdate", "lastupdate_devkum")
    session = requests.Session()
    session.headers["User-Agent"] = "my-app/1.0"
    SNBClient(session=session).last_update(FX)
    sent = responses.calls[0].request.headers
    assert sent["User-Agent"].startswith("Mozilla/5.0 (compatible; snb-client/")
    assert sent["Accept"] == "application/json"


@responses.activate
def test_request_line_has_the_encoded_query(client, caplog):
    """This function checks that each request is logged at DEBUG with its path and URL-encoded query."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    with caplog.at_level("DEBUG", logger="snb"):
        client.get_data(FX, dim_sel={"D0": "M0", "D1": ["EUR1", "USD1"]})
    assert (
        f"GET {FX_DATA} fromDate=1000&dimSel=D0%28M0%29%2CD1%28EUR1%2CUSD1%29"
        in caplog.text
    )


def test_repr_shows_the_timeout_and_language():
    """This function checks that the client describes itself by its class, timeout and language."""
    assert repr(SNBClient(timeout=30, lang="de")) == "SNBClient(timeout=30, lang='de')"


def test_throttle_is_shared_per_host():
    """This function checks that clients of one host share a throttle history; the port tells hosts apart."""
    one, two = SNBClient(), SNBClient(base_url="https://data.snb.ch/")
    assert one._throttle_key() == "data.snb.ch"
    assert one._throttle._state is two._throttle._state
    assert (
        SNBClient(base_url="http://localhost:8080")._throttle_key() == "localhost:8080"
    )


@responses.activate
def test_requests_are_spaced(client, sleeps):
    """This function checks that consecutive requests wait for the one-per-second budget."""
    add_route(f"api/cube/{FX}/lastUpdate", "lastupdate_devkum")
    client.last_update(FX)
    client.last_update(FX)
    assert any(s > 0.5 for s in sleeps)


# -- exports -----------------------------------------------------------------


@responses.activate
def test_exports(client, tmp_path):
    """This function checks that CSV, Excel and Parquet go through wrapkit's writer."""
    for _ in range(3):
        add_route(FX_DATA, "data_devkum")
    assert client.to_csv(tmp_path / "a.csv", FX) == 8
    assert client.to_excel(tmp_path / "a.xlsx", FX, wide=True) == 4
    path = client.to_parquet(tmp_path / "a.parquet", FX)
    assert path.exists()
    assert pd.read_csv(tmp_path / "a.csv")["series_key"].nunique() == 2
    assert len(pd.read_parquet(path)) == 8
