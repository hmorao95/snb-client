"""This module is a typed Python wrapper for the Swiss National Bank (SNB) data portal API."""

from __future__ import annotations  # For postponed evaluation of annotations

# Re-export the public surface so callers can do `from snb import SNBClient`
# without reaching into the private submodules.
from snb.client import SNBClient, dim_sel_text  # For re-exporting the client and dimSel
from snb.exceptions import (
    CubeNotFoundError,  # For re-exporting the cube error
    SNBBlockedError,  # For re-exporting the firewall error
    SNBError,  # For re-exporting the base error
    SNBHTTPError,  # For re-exporting the HTTP error
)
from snb.models import (
    CubeInfo,  # For re-exporting the cube metadata
    Dimension,  # For re-exporting the dimension record
    DimensionItem,  # For re-exporting the item record
    LastUpdate,  # For re-exporting the stamps record
)

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.3.0"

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
