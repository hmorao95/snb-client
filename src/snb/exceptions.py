"""This module defines the exception types raised by the :mod:`snb` package."""

from __future__ import annotations  # For postponed evaluation of annotations


class SNBError(Exception):
    """This class is the base class for all errors raised by this package."""


class SNBHTTPError(SNBError):
    """This class is raised when the SNB data portal answers with a non-success status code."""

    def __init__(self, status_code: int, url: str, message: str = "") -> None:
        """
        This method stores request context alongside the human-readable message.

        Args:
            status_code: HTTP status code returned by the portal.
            url: URL that produced the error.
            message: Optional detail extracted from the response body (the
                portal's ``message`` when it sends one).
        """
        # Kept as attributes so callers can branch on them programmatically
        # instead of parsing the formatted message.
        self.status_code = status_code
        self.url = url
        self.detail = message
        # Only append the body detail when there is one, to avoid a dangling ": ".
        detail = f": {message}" if message else ""
        super().__init__(f"SNB request to {url} failed [{status_code}]{detail}")


class CubeNotFoundError(SNBHTTPError):
    """This class is raised when the portal does not know the requested cube id."""

    def __init__(self, cube_id: str, url: str, message: str = "") -> None:
        """
        This method records the unknown cube id.

        Args:
            cube_id: The cube id the portal reported as unknown.
            url: URL that produced the error.
            message: The portal's message (``"Table x not found"``).
        """
        # Retained so callers catching the error know which cube was missing.
        self.cube_id = cube_id
        super().__init__(404, url, message or f"Unknown SNB cube {cube_id!r}")


class SNBBlockedError(SNBError):
    """
    This class is raised when the portal's web application firewall refuses a request.

    The firewall answers with an HTML "Technical Error" page instead of data.
    It is not retried or worked around: slow down, check the request, and try
    again later.
    """

    def __init__(self, url: str, status_code: int) -> None:
        """
        This method records the refused request.

        Args:
            url: URL that was refused.
            status_code: HTTP status of the firewall page.
        """
        self.url = url
        self.status_code = status_code
        super().__init__(
            f"The SNB data portal's firewall refused {url} [{status_code}] with "
            "its 'Technical Error' page. The client does not try to get past "
            "it: check the request, slow down and try again later. It also "
            "refuses very long addresses: name fewer items in dim_sel, or ask "
            "for the whole cube without any filter."
        )
