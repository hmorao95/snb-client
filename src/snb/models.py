"""
This module defines typed records for the SNB data portal's metadata answers.

Every model is a frozen dataclass built by a ``from_dict``/``from_payload``
class method from the decoded JSON, and keeps that JSON in ``raw`` so nothing
the portal sends is lost.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import html  # For unescaping HTML entities
import re  # For stripping tags and parsing stamps
from dataclasses import dataclass, field  # For the immutable records and their defaults
from datetime import date, datetime  # For the publication dates and stamps
from typing import Any  # For the raw JSON payloads

# The portal's compact timestamps: ``20250804_1430`` (lastUpdate) and
# ``20261211_170257`` (the application's pageViewTime), Swiss local time.
_STAMP = re.compile(r"^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})?$")

# Markup in the cube notes (``<span class="paragraph">``, links).
_TAG = re.compile(r"<[^>]+>")


def portal_stamp(text: str) -> datetime:
    """
    This function parses one of the portal's compact timestamps.

    Args:
        text: ``YYYYMMDD_HHMM`` or ``YYYYMMDD_HHMMSS``.

    Returns:
        The naive datetime (the portal gives Swiss local time, without a zone).

    Raises:
        ValueError: If ``text`` is not in that form.
    """
    match = _STAMP.match(str(text).strip())
    if match is None:
        msg = f"Unexpected SNB timestamp {text!r}; expected YYYYMMDD_HHMM."
        raise ValueError(msg)
    year, month, day, hour, minute, second = match.groups()
    return datetime(  # ruff: ignore[call-datetime-without-tzinfo] - the portal's times carry no zone
        int(year), int(month), int(day), int(hour), int(minute), int(second or 0)
    )


def plain_text(markup: str) -> str:
    """
    This function turns a note's HTML into one line of plain text.

    Args:
        markup: The note as the portal sends it.

    Returns:
        The text without tags, entities decoded, whitespace collapsed.
    """
    return " ".join(html.unescape(_TAG.sub(" ", markup)).split())


@dataclass(frozen=True, slots=True)
class LastUpdate:
    """
    This class records when a cube was last edited and published (``/lastUpdate``).

    Attributes:
        cube_id: The cube id asked for.
        edition: When the data were last edited.
        public_since: When the current data were published. A change of this
            stamp means there is something new to download.
        raw: The decoded JSON.
    """

    cube_id: str
    edition: datetime
    public_since: datetime
    raw: dict[str, Any] = field(repr=False, compare=False)

    @classmethod
    def from_dict(cls, cube_id: str, data: dict[str, Any]) -> LastUpdate:
        """
        This method builds the record from the ``/lastUpdate`` answer.

        Args:
            cube_id: The cube id asked for.
            data: ``{"editionDate": ..., "publicSinceDate": ...}``.

        Returns:
            The parsed record.
        """
        return cls(
            cube_id=cube_id,
            edition=portal_stamp(str(data.get("editionDate", ""))),
            public_since=portal_stamp(str(data.get("publicSinceDate", ""))),
            raw=data,
        )


@dataclass(frozen=True, slots=True)
class DimensionItem:
    """
    This class is one selectable item (a leaf) of a cube dimension.

    Attributes:
        id: The item code used in the data and in ``dim_sel`` (``"EUR1"``).
        name: Its own name (``"EUR 1"``).
        path: The names of the groups above it (``("Europe",)``).
    """

    id: str
    name: str
    path: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        """
        This method returns the full label, groups first, as the data answers spell it.

        Returns:
            ``"Europe - EUR 1"``; just the name when there is no group.
        """
        return " - ".join((*self.path, self.name))


@dataclass(frozen=True, slots=True)
class Dimension:
    """
    This class is a dimension of a cube (``/dimensions``).

    Attributes:
        id: The dimension id (``"D0"``; warehouse cubes use names such as
            ``"WAEHRUNG"``).
        name: Its name (``"Currency"``).
        items: Its selectable items, in the portal's order.
    """

    id: str
    name: str
    items: tuple[DimensionItem, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Dimension:
        """
        This method builds a dimension, flattening its group tree to the leaves.

        Args:
            data: One entry of the answer's ``dimensions``.

        Returns:
            The dimension with its leaf items.
        """
        items: list[DimensionItem] = []

        def walk(nodes: list[dict[str, Any]], path: tuple[str, ...]) -> None:
            for node in nodes:
                children = node.get("dimensionItems") or []
                if children:
                    walk(children, (*path, str(node.get("name", ""))))
                else:
                    items.append(
                        DimensionItem(
                            id=str(node.get("id", "")),
                            name=str(node.get("name", "")),
                            path=path,
                        )
                    )

        walk(list(data.get("dimensionItems") or []), ())
        return cls(
            id=str(data.get("id", "")),
            name=str(data.get("name", "")),
            items=tuple(items),
        )


@dataclass(frozen=True, slots=True)
class CubeInfo:
    """
    This class holds a cube's descriptive metadata (the portal's ``getCubeInfo``).

    Attributes:
        cube_id: The cube id asked for.
        title: The cube's title (``"Yields on bond issues - Month"``).
        publishing_title: The publication it belongs to.
        public_since: The date the current data were published, if given.
        unit: The cube's unit, if it has one.
        frequency: The frequency specification (``"End of month"``).
        source: The data source (``"Swiss National Bank (SNB)"``).
        notes: The cube's notes as plain text (methodology, breaks).
        raw: The decoded JSON.
    """

    cube_id: str
    title: str
    publishing_title: str | None
    public_since: date | None
    unit: str | None
    frequency: str | None
    source: str | None
    notes: tuple[str, ...]
    raw: dict[str, Any] = field(repr=False, compare=False)

    @classmethod
    def from_dict(cls, cube_id: str, data: dict[str, Any]) -> CubeInfo:
        """
        This method builds the record from the ``getCubeInfo`` answer.

        Args:
            cube_id: The cube id asked for.
            data: The decoded JSON.

        Returns:
            The parsed record.
        """
        since = data.get("publicSinceDate")
        notes = tuple(
            plain_text(str(note.get("text", "")))
            for note in data.get("labelAmendments") or []
            if isinstance(note, dict) and note.get("text")
        )
        return cls(
            cube_id=cube_id,
            title=str(data.get("title") or ""),
            publishing_title=_text_or_none(data.get("publishingTitle")),
            public_since=date.fromisoformat(str(since)) if since else None,
            unit=_text_or_none(data.get("unit")),
            frequency=_text_or_none(data.get("frequencySpecification")),
            source=_text_or_none(data.get("source")),
            notes=notes,
            raw=data,
        )


def _text_or_none(value: Any) -> str | None:
    """
    This function returns ``value`` as text, or ``None`` when it is missing or blank.

    Args:
        value: A JSON value.

    Returns:
        The text, or ``None``.
    """
    if value is None:
        return None
    text = str(value).strip()
    return text or None
