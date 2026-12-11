"""A typed Python wrapper for the Swiss National Bank (SNB) data portal API."""

from __future__ import annotations

# Re-export the public surface so callers can do `from snb import SNBClient`
# without reaching into the private submodules.
from snb.client import SNBClient, dim_sel_text
from snb.exceptions import CubeNotFoundError, SNBBlockedError, SNBError, SNBHTTPError
from snb.models import CubeInfo, Dimension, DimensionItem, LastUpdate

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.1.0"

# __all__ defines the supported API and what `from snb import *` exposes.
__all__ = [
    "CubeInfo",
    "CubeNotFoundError",
    "Dimension",
    "DimensionItem",
    "LastUpdate",
    "SNBBlockedError",
    "SNBClient",
    "SNBError",
    "SNBHTTPError",
    "__version__",
    "dim_sel_text",
]
