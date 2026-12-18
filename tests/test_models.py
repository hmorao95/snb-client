"""This module tests the typed records in :mod:`snb.models`."""

from __future__ import annotations  # For postponed evaluation of annotations

from datetime import datetime  # For the expected stamps

import pytest  # For parametrising and raises

from snb import Dimension, LastUpdate  # For the dimension and last-update records
from snb.models import (
    plain_text,  # For the HTML-to-text helper
    portal_stamp,  # For the stamp parser
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("20250804_1430", datetime(2025, 8, 4, 14, 30)),  # ruff: ignore[call-datetime-without-tzinfo]
        ("20261211_170257", datetime(2026, 12, 11, 17, 2, 57)),  # ruff: ignore[call-datetime-without-tzinfo]
    ],
)
def test_portal_stamp(text, expected):
    """This function checks that both stamp spellings parse."""
    assert portal_stamp(text) == expected


@pytest.mark.parametrize("bad", ["", "2025-08-04", "20250804"])
def test_portal_stamp_rejects(bad):
    """This function checks that other spellings are a ValueError."""
    with pytest.raises(ValueError, match="Unexpected SNB timestamp"):
        portal_stamp(bad)


def test_last_update_requires_stamps():
    """This function checks that a lastUpdate answer without stamps is refused."""
    with pytest.raises(ValueError, match="Unexpected SNB timestamp"):
        LastUpdate.from_dict("x", {})


def test_plain_text():
    """This function checks that tags go, entities are decoded, whitespace collapses."""
    assert plain_text("<span>\n a &amp; <b>b</b>\n</span>") == "a & b"


def test_dimension_tree_depth():
    """This function checks that nested groups all end up in the path."""
    dim = Dimension.from_dict(
        {
            "id": "D0",
            "name": "Overview",
            "dimensionItems": [
                {
                    "id": "G",
                    "name": "Group",
                    "dimensionItems": [
                        {
                            "id": "S",
                            "name": "Sub",
                            "dimensionItems": [{"id": "X", "name": "Leaf"}],
                        }
                    ],
                }
            ],
        }
    )
    assert dim.items[0].path == ("Group", "Sub")
    assert dim.items[0].label == "Group - Sub - Leaf"


def test_dimension_without_items():
    """This function checks that a dimension with no items has an empty tuple."""
    assert Dimension.from_dict({"id": "D0", "name": "x"}).items == ()
