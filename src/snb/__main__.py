"""
This module is the entry point that makes ``python -m snb`` work.

Delegates to :func:`snb.cli.cli`, the Fire command line, as the ``snb``
command installed by the package does.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from snb.cli import cli  # For the console script run by ``python -m``

if __name__ == "__main__":
    cli()
