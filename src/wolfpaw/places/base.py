"""What a places provider offers to the location tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

Point = tuple[float, float]  # (lat, lon)


class PlacesError(Exception):
    """A provider lookup failed."""


@dataclass(frozen=True)
class Feature:
    """Something on the map. `lines` holds its geometry as polylines: one
    single-point line for a point, the outline(s) for an area. An area's
    outline may arrive as several fragments."""

    id: str
    tags: dict[str, str]
    lines: tuple[tuple[Point, ...], ...] = field(default_factory=tuple)
    is_area: bool = False


class PlacesProvider(Protocol):
    async def features_near(
        self, lat: float, lon: float, radius_m: int, *, wide: bool,
    ) -> list[Feature]:
        """Features within `radius_m`. `wide` asks for landmarks and large
        natural features only, so big radii stay manageable."""

    async def businesses_within(self, features: list[Feature]) -> list[Feature]:
        """Named businesses and amenities in the bounding boxes of these areas.
        The caller checks which are really inside."""

    async def areas_at(self, points: list[Point]) -> list[list[dict[str, str]]]:
        """For each point, the tags of the forests, parks, protected areas and
        water that contain it."""

    async def reverse(self, lat: float, lon: float) -> dict[str, Any]:
        """The address at a point."""

    async def search_near(
        self, lat: float, lon: float, radius_m: int, terms: list[str],
    ) -> list[Feature]:
        """Named features within `radius_m` whose name, amenity, shop, cuisine,
        tourism or leisure tag matches any of `terms` (regex-safe words)."""

    async def search(self, query: str, near: Point, limit: int = 3) -> list[dict[str, Any]]:
        """Places and addresses matching free text, preferring ones near
        `near`. Each has `lat`, `lon`, `name`, `display_name`, `address`."""

    async def route(self, origin: Point, destination: Point, mode: str) -> dict[str, Any]:
        """A route for `mode` ("walk", "bike" or "drive"): `distance_m`,
        `duration_s` and `steps` of `{type, modifier, name, distance_m,
        bearing_after}`."""
