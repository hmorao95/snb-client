"""
This module holds one optional smoke test against the real SNB data portal.

Deselected by default (``-m 'not live'`` in the pytest options); run it with
``uv run pytest -m live --no-cov``. It sends three small requests.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For the live marker
import responses  # For letting requests reach the network

from snb import SNBClient  # For the live client


@pytest.mark.live
def test_live_smoke():
    """This function fetches a dimension list, a publication stamp and a small data selection."""
    # Let this test reach the network even if another test left a mock active.
    with responses.RequestsMock(passthru_prefixes=("https://",)), SNBClient() as client:
        dims = client.dimensions("devkum")
        assert [d.id for d in dims] == ["D0", "D1"]
        assert client.last_update("devkum").public_since.year >= 2026
        frame = client.get_data(
            "devkum", start="2026-01", end="2026-03", dim_sel={"D0": "M0", "D1": "EUR1"}
        )
        assert frame["series_key"].unique().tolist() == ["M0.EUR1"]
        assert len(frame) == 3
