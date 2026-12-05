"""Map lookups for the location tools. `get_provider()` returns the one chosen
by `places_provider`, or None when places are turned off."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

from wolfpaw.config import get_settings
from wolfpaw.location import DeviceLocation
from wolfpaw.places.base import Feature, PlacesError, PlacesProvider, Point
from wolfpaw.places.osm import OSMProvider

__all__ = [
    "Feature", "PlacesError", "PlacesProvider", "Point", "describe_location",
    "get_provider", "heading_trusted", "movement", "set_provider",
]

_MIN_COURSE_SPEED_MPS = 0.5

_provider: PlacesProvider | None = None


def get_provider() -> PlacesProvider | None:
    global _provider
    if _provider is None:
        settings = get_settings()
        if settings.places_provider == "osm":
            _provider = OSMProvider(
                overpass_url=settings.overpass_url,
                nominatim_url=settings.nominatim_url,
                user_agent=settings.places_user_agent,
                timeout_seconds=settings.places_timeout_seconds,
                routing_url=settings.routing_url,
            )
    return _provider


def set_provider(provider: PlacesProvider | None) -> None:
    """Test hook (and for callers that build their own provider)."""
    global _provider
    _provider = provider


def heading_trusted(location: DeviceLocation) -> bool:
    """Whether the heading says which way the user faces: the phone is
    pointed, or they are walking (direction of travel)."""
    if location.heading_deg is None:
        return False
    if location.heading_source == "compass":
        return True
    return (location.speed_mps or 0) >= _MIN_COURSE_SPEED_MPS


def movement(location: DeviceLocation) -> str:
    """What is known about which way the user faces, in words."""
    from wolfpaw.places import geo

    heading = location.heading_deg
    if heading is None or not heading_trusted(location):
        return "direction unknown"
    if location.heading_source == "compass":
        return f"phone pointing {geo.compass(heading)}"
    return f"moving {geo.compass(heading)}"


def place_line(data: dict[str, Any]) -> str | None:
    """"near 600 Congress Ave, Downtown, Austin" from a reverse geocode."""
    address = data.get("address") or {}
    road = address.get("road") or address.get("pedestrian") or address.get("footway")
    if road and address.get("house_number"):
        road = f"{address['house_number']} {road}"
    area = (
        address.get("neighbourhood") or address.get("suburb")
        or address.get("quarter") or address.get("city_district")
    )
    city = (
        address.get("city") or address.get("town") or address.get("village")
        or address.get("hamlet") or address.get("municipality")
    )
    parts = [p for p in (road or data.get("name"), area, city) if p]
    return "near " + ", ".join(parts) if parts else None


async def describe_location(location: DeviceLocation, *, timeout: float = 3.0) -> DeviceLocation:
    """The location with `place` filled in. Best effort: on any failure or
    timeout the location comes back as it was. Cached by the provider, so a
    user standing still pays for it once."""
    provider = get_provider()
    if provider is None:
        return location
    try:
        data = await asyncio.wait_for(provider.reverse(location.lat, location.lon), timeout)
    except Exception:  # noqa: BLE001 — a missing place must not fail a turn
        return location
    line = place_line(data)
    return dataclasses.replace(location, place=line) if line else location
