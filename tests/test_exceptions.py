"""This module tests the exception types in :mod:`snb.exceptions`."""

from __future__ import annotations  # For postponed evaluation of annotations

from snb.exceptions import (
    CubeNotFoundError,  # For an unknown cube
    SNBBlockedError,  # For the firewall's block page
    SNBError,  # For the base error
    SNBHTTPError,  # For other HTTP errors
)


def test_errors_share_a_base():
    """This function checks that every package error derives from SNBError; an unknown cube is an HTTP error."""
    assert issubclass(SNBHTTPError, SNBError)
    assert issubclass(SNBBlockedError, SNBError)
    assert issubclass(CubeNotFoundError, SNBHTTPError)


def test_http_error_keeps_its_context():
    """This function checks that SNBHTTPError keeps the status, URL and detail as attributes."""
    error = SNBHTTPError(500, "https://example.test/x", "boom")
    assert (error.status_code, error.url, error.detail) == (
        500,
        "https://example.test/x",
        "boom",
    )
    assert str(error) == "SNB request to https://example.test/x failed [500]: boom"


def test_http_error_without_detail():
    """This function checks that without a detail, the message ends at the status."""
    error = SNBHTTPError(502, "https://example.test/x")
    assert str(error) == "SNB request to https://example.test/x failed [502]"


def test_cube_not_found_is_a_404():
    """This function checks that CubeNotFoundError is a 404 naming the cube when the portal says nothing."""
    error = CubeNotFoundError("nosuchcube", "https://example.test/x")
    assert (error.cube_id, error.status_code) == ("nosuchcube", 404)
    assert str(error).endswith(": Unknown SNB cube 'nosuchcube'")


def test_blocked_error_keeps_url_and_status():
    """This function checks that SNBBlockedError records the refused request."""
    error = SNBBlockedError("https://example.test/x", 400)
    assert (error.url, error.status_code) == ("https://example.test/x", 400)
    assert "does not try to get past it" in str(error)
    assert "refuses very long addresses" in str(error)
