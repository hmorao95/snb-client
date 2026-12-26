"""This module tests the ``snb`` command line (python-fire), driven through ``main``."""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For in-memory text and byte streams
import logging  # For log levels and the package logger
import sys  # For the standard streams

import pandas as pd  # For reading the printed CSV
import pytest  # For parametrising and raises
import responses  # For mocking the portal

import snb.cli as snb_cli  # For the CLI facade and UTF-8 pipes
from snb.cli import (
    _dim_sel,  # For the dimSel flag parser
    _lookback_days,  # For the look-back parser
    _names,  # For the cube names parser
    cli,  # For the console script
    main,  # For the CLI entry point
)
from tests.conftest import FX, add_route  # For the FX cube id and mocked routes

FX_DATA = f"api/cube/{FX}/data/json/en"
FX_DIMS = f"api/cube/{FX}/dimensions/en"


def test_names_are_flattened():
    """This function checks that Fire's tuples and lists of ids are unpacked."""
    assert _names(("a", ("b", "c"), ["d"])) == ["a", "b", "c", "d"]


def test_dim_sel_flag_forms():
    """This function checks that text, dicts and tuples are all read."""
    assert _dim_sel(None) is None
    assert _dim_sel("D0(M0)") == "D0(M0)"
    assert _dim_sel({"D0": "M0"}) == {"D0": "M0"}
    assert _dim_sel(("D0(M0)", "D1(EUR1)")) == "D0(M0),D1(EUR1)"


@pytest.mark.parametrize("bad", ["7", 7.5, True])
def test_lookback_days_must_be_whole(bad):
    """This function checks that only a whole number of days is accepted."""
    with pytest.raises(ValueError, match="lookback-days"):
        _lookback_days(bad)


@responses.activate
def test_data(capsys):
    """This function checks that ``snb data`` prints CSV and returns it, with filters passed on."""
    add_route(FX_DIMS, "dims_devkum")
    add_route(
        FX_DATA,
        "data_devkum",
        params={"fromDate": "2026-08", "dimSel": "D0(M0),D1(EUR1,USD1)"},
    )
    out = main(
        [
            "--no-cache",
            "data",
            FX,
            "--start",
            "2026-08",
            "--dim-sel",
            "D0(M0),D1(EUR1,USD1)",
        ]
    )
    frame = pd.read_csv(io.StringIO(out))
    assert len(frame) == 8
    assert frame["date"].iloc[0] == "2026-08-01"
    assert "M0.EUR1" in capsys.readouterr().out


@responses.activate
def test_printed_csv_has_no_blank_lines(capsys):
    """This function checks that printed CSV uses plain line ends, which the console turns into the system's."""
    add_route(FX_DATA, "data_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route("json/application/properties", "properties")
    add_route("json/topic/getTopicsWithRootSubTopics", "topics")
    for command, rows in ((["data", FX], 8), (["dimensions", FX], 5), (["topics"], 4)):
        main(command)
        printed = capsys.readouterr().out
        assert "\r" not in printed
        assert printed.endswith("\n")
        assert len(printed.removesuffix("\n").split("\n")) == rows + 1


@responses.activate
def test_data_wide_labels():
    """This function checks that ``--wide --labels`` names the columns by description."""
    add_route(FX_DATA, "data_devkum")
    out = main(["data", FX, "--wide", "--labels"])
    assert "Monthly average | Europe - EUR 1" in out.splitlines()[0]


@responses.activate
def test_dimensions_and_last_update():
    """This function checks that metadata subcommands render text and dicts."""
    add_route(f"api/cube/{FX}/dimensions/en", "dims_devkum")
    add_route(f"api/cube/{FX}/lastUpdate", "lastupdate_devkum")
    out = main(["dimensions", FX])
    assert "Europe - EUR 1" in out
    stamp = main(["last-update", FX])
    assert stamp == {
        "cube_id": FX,
        "edition": "2026-12-01 14:30:00",
        "public_since": "2026-12-01 14:30:00",
    }


@responses.activate
def test_info_and_topics():
    """This function checks that ``info`` lists the notes; ``topics`` prints CSV."""
    add_route("json/application/properties", "properties")
    add_route("json/table/getCubeInfo", "cubeinfo_rendoblim")
    add_route("json/topic/getTopicsWithRootSubTopics", "topics")
    info = main(["info", "rendoblim"])
    assert info["unit"] == "In percent"
    assert info["note_1"].startswith("A synthetic note")
    topics = main(["topics"])
    assert "devkum" in topics


@responses.activate
def test_info_without_optional_fields():
    """This function checks that missing fields render as empty text."""
    add_route("json/application/properties", "properties")
    add_route("json/table/getCubeInfo", {"title": "T"})
    info = main(["info", "x"])
    assert not info["public_since"]
    assert not info["source"]


@responses.activate
def test_file_commands(tmp_path):
    """This function checks that to-csv, to-excel and to-parquet report what they wrote."""
    for _ in range(3):
        add_route(FX_DATA, "data_devkum")
    out = tmp_path / "fx.csv"
    assert main(["to-csv", str(out), FX]) == f"Wrote 8 rows to {out}"
    xlsx = tmp_path / "fx.xlsx"
    assert main(["to-excel", str(xlsx), FX, "--wide"]) == f"Wrote 4 rows to {xlsx}"
    parquet = tmp_path / "fx.parquet"
    assert main(["to-parquet", str(parquet), FX]) == f"Wrote {parquet}"


@responses.activate
def test_update_csv(tmp_path):
    """This function checks that ``update-csv`` creates the file, then skips an unchanged cube."""
    add_route(f"api/cube/{FX}/lastUpdate", "lastupdate_devkum")
    add_route(FX_DIMS, "dims_devkum")
    add_route(FX_DATA, "data_devkum")
    path = tmp_path / "fx.csv"
    first = main(["update-csv", str(path), FX, "--dim-sel", "D0(M0),D1(EUR1,USD1)"])
    assert first == f"Added or revised 8 observations in {path}"
    again = main(["update-csv", str(path), "--lookback-days", "30"])
    assert again == f"Added or revised 0 observations in {path}"


def test_cache_dir_flag(tmp_path):
    """This function checks that ``--cache-dir`` turns the cache on; ``--no-cache`` wins over it."""
    cached = snb_cli.SNBCLI(cache_dir=str(tmp_path / "c"))._client()
    assert cached._cache is not None
    plain = snb_cli.SNBCLI(cache_dir=str(tmp_path / "c"), no_cache=True)._client()
    assert plain._cache is None


@responses.activate
def test_expected_error_exits_1(capsys):
    """This function checks that an unknown cube prints a one-line error and exits 1."""
    add_route(
        "api/cube/nope/data/json/en",
        {"code": "404", "message": "Table nope not found"},
        status=404,
        content_type="text/plain",
    )
    with pytest.raises(SystemExit) as info:
        main(["data", "nope"])
    assert info.value.code == 1
    assert "Table nope not found" in capsys.readouterr().err


def test_log_level_and_file(tmp_path):
    """This function checks that the logging flags attach handlers to the package logger."""
    log_file = tmp_path / "snb.log"
    snb_cli.SNBCLI(log_level="info", log_file=str(log_file))
    handlers = [
        h
        for h in logging.getLogger("snb").handlers
        if getattr(h, snb_cli._CLI_HANDLER_FLAG, False)
    ]
    assert len(handlers) == 2  # the console and the file
    # The file gets the full DEBUG log, so the logger lets DEBUG through.
    assert logging.getLogger("snb").level == logging.DEBUG


def test_cli_returns_none(monkeypatch):
    """This function checks that the console-script entry point drops the command's value."""
    monkeypatch.setattr(snb_cli, "main", lambda: "output")
    monkeypatch.setattr(snb_cli, "_utf8_pipes", lambda: None)
    assert cli() is None


def test_utf8_pipes(monkeypatch):
    """This function checks that redirected streams are switched to UTF-8; consoles are left alone."""
    piped = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "__stdout__", piped)
    monkeypatch.setattr(sys, "__stderr__", None)
    snb_cli._utf8_pipes()
    assert piped.encoding == "utf-8"
