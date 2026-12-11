"""Module entry point, so that ``python -m snb`` works.

Delegates to :func:`snb.cli.cli`, the Fire command line, as the ``snb``
command installed by the package does.
"""

from __future__ import annotations

from snb.cli import cli

if __name__ == "__main__":
    cli()
