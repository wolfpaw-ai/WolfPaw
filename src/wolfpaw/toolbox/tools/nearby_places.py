"""`nearby_places` — what is around, or in front of, the user.

Answers questions that looking can't: what a building is used for, who is in
it, what a lake is called, who runs a forest. Candidates come from the places
provider; when the device sent a heading they are filtered to what is ahead.
"""

from __future__ import annotations

import math
import re
from typing import Any

from wolfpaw.location import DeviceLocation
from wolfpaw.places import Feature, PlacesError, PlacesProvider, geo
from wolfpaw.toolbox.registry import Tool, ToolContext, ToolError, register_tool
from wolfpaw.toolbox.tools.reverse_geocode import require_location

DEFAULT_RADIUS_M = 150
MAX_RADIUS_M = 5000
# From this radius, only landmarks and large features are fetched.
WIDE_RADIUS_M = 500
DEFAULT_LIMIT = 5
MAX_LIMIT = 10
MAX_TENANTS = 15
CONE_HALF_ANGLES = (35, 60)
# How far ahead to check which forests, parks and water the user is looking at.
AREA_SAMPLES_M = (0, 250, 1000, 3000)
# Below this speed a direction of travel says little about where they face.
MIN_COURSE_SPEED_MPS = 0.5

_KIND_KEYS = (
    "tourism", "historic", "amenity", "shop", "office", "craft", "leisure",
    "natural", "water", "waterway", "man_made", "landuse", "boundary", "building",
)
_BUSINESS_KEYS = ("shop", "office", "amenity", "craft")
# Mapped as amenities, but nobody would call them a building's tenants.
_NOT_BUSINESSES = frozenset({
    "atm", "bench", "bicycle_parking", "charging_station", "drinking_water",
    "motorcycle_parking", "parking", "parking_entrance", "parking_space",
    "post_box", "vending_machine", "waste_basket",
})
_FACT_KEYS = (
    "building", "building:use", "building:levels", "height", "start_date",
    "operator", "ownership", "access", "protect_class", "protection_title",
    "landuse", "natural", "water", "waterway", "leisure", "boundary",
    "wikipedia", "wikidata", "website", "opening_hours",
)
_BUILDING_WORDS = ("building", "tower", "skyscraper", "highrise", "high-rise")
_LARGE_WORDS = ("big", "tall", "large", "huge", "biggest", "tallest", "largest")


def _kind(tags: dict[str, str]) -> str:
    for key in _KIND_KEYS:
        value = tags.get(key)
        if value:
            if value == "yes":
                return key.replace("_", " ")
            label = value.replace("_", " ")
            return f"{label} {key}" if key in ("building", "shop", "office") else label
    return "place"


def _address(tags: dict[str, str]) -> str | None:
    street = " ".join(
        v for v in (tags.get("addr:housenumber"), tags.get("addr:street")) if v
    )
    return ", ".join(v for v in (street, tags.get("addr:city")) if v) or None


def _number(value: str | None) -> float:
    try:
        number = float(str(value).split()[0])
    except (ValueError, IndexError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _is_building(feature: Feature) -> bool:
    return feature.tags.get("building", "no") != "no"


def _matches(feature: Feature, query: str) -> bool:
    words = query.lower().replace("?", " ").split()
    if any(w in _BUILDING_WORDS for w in words):
        return _is_building(feature)
    terms = [w for w in words if len(w) > 2 and w not in _LARGE_WORDS and w != "the"]
    text = " ".join(f"{k} {v}" for k, v in feature.tags.items()).lower().replace("_", " ")
    # Whole words, so "park" doesn't match every parking garage.
    return any(
        re.search(rf"\b{re.escape(t.rstrip('s'))}s?\b", text) for t in terms
    )


def _score(
    feature: Feature, distance: float, angle_off: float, *, prefer_large: bool,
) -> float:
    """Lower is better: near and central, with a lift for notable things."""
    tags = feature.tags
    score = distance + 1.5 * angle_off
    if tags.get("name"):
        score -= 30
    if tags.get("tourism") or tags.get("historic") or tags.get("wikidata"):
        score -= 20
    if tags.get("amenity"):
        score -= 5
    if _is_building(feature):
        height = max(_number(tags.get("height")), 3.5 * _number(tags.get("building:levels")))
        size = min(height, 200) + min(math.sqrt(geo.footprint_m2(feature)), 150)
        score -= size * (1.0 if prefer_large else 0.2)
    return score


def _select(
    features: list[Feature], location: DeviceLocation, heading: float | None,
    radius_m: int, *, prefer_large: bool,
) -> tuple[list[tuple[float, float, float, bool, Feature]], str | None]:
    """Rank as (score, distance, bearing, user_is_inside, feature). With a
    heading, keep what is ahead, widening the view if nothing is."""
    origin = (location.lat, location.lon)
    angles: tuple[int | None, ...] = (*CONE_HALF_ANGLES, None) if heading is not None else (None,)
    for half_angle in angles:
        ranked = []
        for feature in features:
            inside = geo.contains(feature, origin)
            if inside:
                closest = (0.0, heading or 0.0)
                # It is all around them, so rank it below what is in view.
                angle_off = 30.0
            else:
                if half_angle is None:
                    closest = geo.nearest(origin, feature)
                else:
                    closest = geo.nearest_in_cone(origin, feature, heading, half_angle)
                if closest is None or closest[0] > radius_m * 1.2:
                    continue
                angle_off = (
                    geo.angle_between(closest[1], heading) if half_angle is not None else 0.0
                )
            score = _score(feature, closest[0], angle_off, prefer_large=prefer_large)
            ranked.append((score, closest[0], closest[1], inside, feature))
        # Being inside something doesn't mean there is anything ahead.
        if half_angle is None or any(not r[3] for r in ranked):
            note = None
            if heading is not None and half_angle is None:
                note = "Nothing found ahead; these are in any direction."
            return sorted(ranked, key=lambda r: r[0]), note
    return [], None


def _describe_area(tags: dict[str, str], ahead_m: int) -> dict[str, Any]:
    return {
        "name": tags.get("name"),
        "kind": _kind(tags),
        "found": "where the user is" if ahead_m == 0 else f"about {ahead_m} m ahead",
        "facts": {k: tags[k] for k in _FACT_KEYS if k in tags},
    }


async def _areas(
    provider: PlacesProvider, location: DeviceLocation, heading: float | None,
) -> list[dict[str, Any]]:
    origin = (location.lat, location.lon)
    samples = AREA_SAMPLES_M if heading is not None else (0,)
    points = [geo.offset(origin, heading or 0.0, d) if d else origin for d in samples]
    seen: set[tuple[str | None, str]] = set()
    areas = []
    for ahead_m, found in zip(samples, await provider.areas_at(points)):
        for tags in found:
            key = (tags.get("name"), _kind(tags))
            if key not in seen:
                seen.add(key)
                areas.append(_describe_area(tags, ahead_m))
    return areas


@register_tool
class NearbyPlacesTool(Tool):
    name = "nearby_places"
    description = (
        "What is around or in front of the user, from the location their device"
        " sent: buildings (use, floors, businesses inside), landmarks, water,"
        " parks and forests, with distance, direction, address and any facts on"
        " the map (operator, ownership, access, wikipedia). Set `radius_m` from"
        " how the user describes it: the default for a building they are near;"
        " 1000 to 5000 for something large or far off, such as a forest, lake or"
        " distant landmark. Only works when the device shared a location."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What they're asking about, e.g. 'big building', 'coffee', 'forest'.",
            },
            "radius_m": {
                "type": "integer", "minimum": 20, "maximum": MAX_RADIUS_M,
                "default": DEFAULT_RADIUS_M,
            },
            "direction": {
                "type": "string", "enum": ["ahead", "any"],
                "description": "'ahead' (default when the direction is known) or 'any'.",
            },
            "limit": {
                "type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": DEFAULT_LIMIT,
            },
        },
    }

    async def run(self, ctx: ToolContext, **inputs: Any) -> dict[str, Any]:
        query = str(inputs.get("query") or "").strip()
        radius = inputs.get("radius_m", DEFAULT_RADIUS_M)
        limit = inputs.get("limit", DEFAULT_LIMIT)
        direction = inputs.get("direction") or "ahead"
        if not isinstance(radius, int) or not 20 <= radius <= MAX_RADIUS_M:
            raise ToolError(f"`radius_m` must be an integer between 20 and {MAX_RADIUS_M}")
        if not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise ToolError(f"`limit` must be an integer between 1 and {MAX_LIMIT}")
        if direction not in ("ahead", "any"):
            raise ToolError("`direction` must be 'ahead' or 'any'")
        location, provider = require_location(ctx)

        notes: list[str] = []
        heading = location.heading_deg if direction == "ahead" else None
        if direction == "ahead":
            if heading is None:
                notes.append(
                    "The device sent no direction, so these are in any direction."
                    " If it matters, ask which side it is on."
                )
            elif (
                location.heading_source == "course"
                and (location.speed_mps or 0) < MIN_COURSE_SPEED_MPS
            ):
                notes.append(
                    "The user is barely moving, so which way they face is uncertain."
                    " Say so, or ask them to point their phone at it."
                )

        wide = radius >= WIDE_RADIUS_M
        try:
            features = await provider.features_near(
                location.lat, location.lon, radius, wide=wide,
            )
        except PlacesError as e:
            raise ToolError(
                f"{e}. You could use reverse_geocode and web_search instead."
            ) from e
        features = [f for f in features if f.tags.get("name") or _is_building(f)]

        candidates = features
        if query:
            matching = [f for f in features if _matches(f, query)]
            if matching:
                candidates = matching
            else:
                notes.append("Nothing matched the query exactly; showing what is there.")
        words = query.lower().split()
        ranked, note = _select(
            candidates, location, heading, radius,
            prefer_large=any(w.strip("?.,") in _LARGE_WORDS for w in words),
        )
        if note:
            notes.append(note)
        top = ranked[:limit]

        tenants, tenant_ids = await self._tenants(
            provider, [r[4] for r in top if _is_building(r[4])], features, notes,
        )
        # A business listed inside one of these buildings needn't appear twice.
        if not query:
            top = [r for r in ranked if r[4].id not in tenant_ids][:limit]

        places = []
        for _score_, distance, bearing, inside, feature in top:
            entry: dict[str, Any] = {
                "name": feature.tags.get("name"),
                "kind": _kind(feature.tags),
                "distance_m": round(distance),
                "address": _address(feature.tags),
                "facts": {k: feature.tags[k] for k in _FACT_KEYS if k in feature.tags},
            }
            if inside:
                entry["direction"] = "the user is at or inside it"
            elif location.heading_deg is not None:
                entry["direction"] = geo.relative_direction(bearing, location.heading_deg)
            if feature.id in tenants:
                entry["businesses_inside"] = tenants[feature.id]
            places.append(entry)

        result: dict[str, Any] = {"places": places}
        if wide:
            try:
                result["areas"] = await _areas(provider, location, heading)
            except PlacesError as e:
                notes.append(f"Couldn't check forests, parks and water areas ({e}).")
        if notes:
            result["notes"] = notes
        return result

    async def _tenants(
        self, provider: PlacesProvider, buildings: list[Feature],
        nearby: list[Feature], notes: list[str],
    ) -> tuple[dict[str, list[str]], set[str]]:
        buildings = [b for b in buildings if b.is_area]
        if not buildings:
            return {}, set()
        try:
            extra = await provider.businesses_within(buildings)
        except PlacesError:
            extra = []
            notes.append("The list of businesses inside may be incomplete.")
        candidates = {
            f.id: f for f in (*nearby, *extra)
            if not f.is_area and f.tags.get("name")
            and any(f.tags.get(k) for k in _BUSINESS_KEYS)
            and f.tags.get("amenity") not in _NOT_BUSINESSES
        }
        tenants: dict[str, list[str]] = {}
        claimed: set[str] = set()
        for building in buildings:
            inside = [
                f for f in candidates.values() if geo.contains(building, f.lines[0][0])
            ]
            if inside:
                claimed.update(f.id for f in inside)
                names = sorted(f"{f.tags['name']} ({_kind(f.tags)})" for f in inside)
                tenants[building.id] = names[:MAX_TENANTS]
        return tenants, claimed
