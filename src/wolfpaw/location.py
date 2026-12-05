"""Where the user is, as shared by a device with one turn.

Location is context for the current turn only: it is handed to tools through
`ToolContext.location` and is not written into the message or the thread.
Anything the agent chooses to save (a note, a place in its reply) persists.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

HEADING_SOURCES = ("course", "compass")


@dataclass(frozen=True)
class DeviceLocation:
    lat: float
    lon: float
    at: datetime
    accuracy_m: float | None = None
    # Degrees clockwise from north. `course` is the direction of travel,
    # `compass` is where the device points.
    heading_deg: float | None = None
    heading_source: str | None = None
    speed_mps: float | None = None
    # Where this is in words ("near 600 Congress Ave, Downtown, Austin"),
    # looked up by the server during triage; never sent by a device.
    place: str | None = None

    def __repr__(self) -> str:
        # Coarse (about 100 m), so a logged context doesn't record where
        # exactly the user was.
        return f"DeviceLocation(~{self.lat:.3f}, ~{self.lon:.3f})"


def _number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        return None
    return number


def parse_location(
    raw: Any, *, max_age_seconds: float, now: datetime | None = None,
) -> DeviceLocation | None:
    """A device's `location` object, or None if it is malformed or too old.
    `lat`, `lon` and `at` are required; other bad fields are just dropped."""
    if not isinstance(raw, dict):
        return None
    lat = _number(raw.get("lat"), -90, 90)
    lon = _number(raw.get("lon"), -180, 180)
    stamp = raw.get("at")
    if lat is None or lon is None or not isinstance(stamp, str):
        return None
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    now = now or datetime.now(timezone.utc)
    # Checked both ways: a fix far in the future means a wrong device clock.
    if abs((now - at).total_seconds()) > max_age_seconds:
        return None

    heading = _number(raw.get("heading_deg"), 0, 360)
    source = raw.get("heading_source")
    return DeviceLocation(
        lat=lat,
        lon=lon,
        at=at,
        accuracy_m=_number(raw.get("accuracy_m"), 0, 100_000),
        heading_deg=heading,
        heading_source=source if heading is not None and source in HEADING_SOURCES else None,
        speed_mps=_number(raw.get("speed_mps"), 0, 1_000),
    )
