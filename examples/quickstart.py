"""
This module is a runnable tour of snb-client (calls the live SNB data portal).

Run with ``uv run python examples/quickstart.py``.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from snb import SNBClient  # For the client the tour uses

with SNBClient(lang="en") as client:
    # What the exchange-rate cube holds: its dimensions and items.
    print(client.dimensions_frame("devkum").head(10))

    # When it was last published.
    print(client.last_update("devkum").public_since)

    # Monthly averages of EUR and USD in CHF since 2025, tidy and wide.
    selection = {"D0": "M0", "D1": ["EUR1", "USD1"]}
    print(client.get_data("devkum", start="2025", dim_sel=selection).tail())
    print(client.get_data("devkum", start="2025", dim_sel=selection, wide=True))
