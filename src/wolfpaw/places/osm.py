"""OpenStreetMap provider: Overpass for features, Nominatim for addresses.
Neither needs a key. Both public servers have fair-use rules, so results are
cached briefly and Nominatim calls are spaced at least a second apart."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx

from wolfpaw.places.base import Feature, PlacesError, Point

_CACHE_TTL_SECONDS = 300.0
_CACHE_MAX_ENTRIES = 256
_NOMINATIM_MIN_INTERVAL = 1.0
# Coordinates are rounded in queries (about 10 m) so nearby repeats hit the cache.
_DIGITS = 4

_BUSINESS_KEYS = "^(shop|office|amenity|craft)$"
_AREA_FILTERS = (
    '["landuse"~"^(forest|reservoir)$"]',
    '["leisure"~"^(park|nature_reserve)$"]',
    '["boundary"~"^(protected_area|national_park)$"]',
    '["natural"~"^(wood|water)$"]',
)


def _header(timeout: int) -> str:
    return f"[out:json][timeout:{timeout}][maxsize:33554432];"


def nearby_query(lat: float, lon: float, radius_m: int, *, wide: bool, timeout: int = 10) -> str:
    around = f"(around:{int(radius_m)},{lat:.{_DIGITS}f},{lon:.{_DIGITS}f})"
    if wide:
        clauses = [
            f'nwr{around}["name"][~"^(natural|water|waterway|tourism|historic|man_made)$"~"."];',
            f'nwr{around}["name"]["leisure"~"^(park|nature_reserve|stadium|golf_course|marina)$"];',
            f'nwr{around}["name"]["landuse"~"^(forest|reservoir)$"];',
            f'way{around}["name"]["building"];',
        ]
    else:
        clauses = [
            f'way{around}["building"];',
            f'relation{around}["building"];',
            f'nwr{around}["name"][~"^(amenity|shop|office|craft|tourism|historic|leisure'
            f'|natural|water|waterway|landuse|man_made)$"~"."];',
        ]
    return f"{_header(timeout)}({''.join(clauses)});out tags geom;"


def businesses_query(boxes: list[tuple[float, float, float, float]], *, timeout: int = 10) -> str:
    clauses = "".join(
        f'node["name"][~"{_BUSINESS_KEYS}"~"."]({s:.5f},{w:.5f},{n:.5f},{e:.5f});'
        for s, w, n, e in boxes
    )
    return f"{_header(timeout)}({clauses});out tags geom;"


_SEARCH_KEYS = ("name", "amenity", "shop", "cuisine", "tourism", "leisure")


def search_query(
    lat: float, lon: float, radius_m: int, terms: list[str], *, timeout: int = 10,
) -> str:
    """Named things whose name or kind matches any of `terms`, which must
    already be regex-safe (letters, digits and `|`)."""
    around = f"(around:{int(radius_m)},{lat:.{_DIGITS}f},{lon:.{_DIGITS}f})"
    pattern = "|".join(terms)
    clauses = "".join(f'nwr{around}["{k}"~"{pattern}",i];' for k in _SEARCH_KEYS)
    return f"{_header(timeout)}({clauses});out tags geom 80;"


_PROFILES = {"walk": "routed-foot", "bike": "routed-bike", "drive": "routed-car"}


def parse_route(data: dict[str, Any]) -> dict[str, Any]:
    routes = data.get("routes") or []
    if data.get("code") != "Ok" or not routes:
        raise PlacesError("no route found between those places")
    route = routes[0]
    steps = []
    for leg in route.get("legs", []):
        for step in leg.get("steps", []):
            maneuver = step.get("maneuver") or {}
            steps.append({
                "type": maneuver.get("type"),
                "modifier": maneuver.get("modifier"),
                "name": step.get("name") or "",
                "distance_m": round(step.get("distance", 0)),
                "bearing_after": maneuver.get("bearing_after"),
            })
    return {
        "distance_m": round(route.get("distance", 0)),
        "duration_s": round(route.get("duration", 0)),
        "steps": steps,
    }


def areas_query(points: list[Point], *, timeout: int = 10) -> str:
    parts = [_header(timeout)]
    for i, (lat, lon) in enumerate(points):
        union = "".join(f"area.p{i}{f};" for f in _AREA_FILTERS)
        # The marker separates one point's results from the next.
        parts.append(
            f'make marker idx="{i}";out;'
            f"is_in({lat:.{_DIGITS}f},{lon:.{_DIGITS}f})->.p{i};({union});out tags;"
        )
    return "".join(parts)


def _line(geometry: Any) -> tuple[Point, ...]:
    return tuple(
        (float(p["lat"]), float(p["lon"])) for p in geometry or [] if p
    )


def parse_features(data: dict[str, Any]) -> list[Feature]:
    features = []
    for element in data.get("elements", []):
        kind, tags = element.get("type"), element.get("tags") or {}
        is_area = False
        if kind == "node" and "lat" in element:
            lines = (((float(element["lat"]), float(element["lon"])),),)
        elif kind == "way":
            line = _line(element.get("geometry"))
            lines = (line,) if line else ()
            is_area = len(line) > 3 and line[0] == line[-1] and "highway" not in tags
        elif kind == "relation":
            lines = tuple(
                line for member in element.get("members", [])
                if member.get("type") == "way" and (line := _line(member.get("geometry")))
            )
            is_area = tags.get("type") in ("multipolygon", "boundary")
        else:
            continue
        if lines:
            features.append(Feature(
                id=f"{kind}/{element.get('id')}", tags=tags, lines=lines, is_area=is_area,
            ))
    return features


def parse_areas(data: dict[str, Any], count: int) -> list[list[dict[str, str]]]:
    results: list[list[dict[str, str]]] = [[] for _ in range(count)]
    index = None
    for element in data.get("elements", []):
        tags = element.get("tags") or {}
        if element.get("type") == "marker":
            index = int(tags.get("idx", -1))
        elif index is not None and 0 <= index < count and tags:
            results[index].append(tags)
    return results


class OSMProvider:
    def __init__(
        self, *, overpass_url: str, nominatim_url: str, user_agent: str,
        timeout_seconds: float, routing_url: str = "https://routing.openstreetmap.de",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._overpass_url = overpass_url
        self._nominatim_url = nominatim_url.rstrip("/")
        self._routing_url = routing_url.rstrip("/")
        self._headers = {"User-Agent": user_agent}
        self._timeout = timeout_seconds
        self._query_timeout = max(1, int(timeout_seconds) - 2)
        self._transport = transport
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._nominatim_lock = asyncio.Lock()
        self._nominatim_last = 0.0

    async def _request(self, method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, headers=self._headers, transport=self._transport,
            ) as client:
                response = await client.request(method, url, **kwargs)
                response.raise_for_status()
                return response.json()
        except httpx.HTTPStatusError as e:
            # Not str(e): it includes the URL, which can hold coordinates.
            raise PlacesError(f"map server returned {e.response.status_code}") from e
        except httpx.TimeoutException as e:
            raise PlacesError("map server timed out") from e
        except (httpx.HTTPError, json.JSONDecodeError) as e:
            raise PlacesError(f"map lookup failed ({type(e).__name__})") from e

    def _cached(self, key: str) -> dict[str, Any] | None:
        hit = self._cache.get(key)
        if hit is None or hit[0] < time.monotonic():
            return None
        return hit[1]

    def _store(self, key: str, value: dict[str, Any]) -> None:
        if len(self._cache) >= _CACHE_MAX_ENTRIES:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (time.monotonic() + _CACHE_TTL_SECONDS, value)

    async def _overpass(self, query: str) -> dict[str, Any]:
        cached = self._cached(query)
        if cached is not None:
            return cached
        data = await self._request("POST", self._overpass_url, data={"data": query})
        # Overpass reports a query that ran out of time or memory with a 200
        # and a remark, alongside partial or empty results.
        if "runtime error" in str(data.get("remark", "")):
            raise PlacesError("map query was too big or took too long; try a smaller radius")
        self._store(query, data)
        return data

    async def features_near(
        self, lat: float, lon: float, radius_m: int, *, wide: bool,
    ) -> list[Feature]:
        query = nearby_query(lat, lon, radius_m, wide=wide, timeout=self._query_timeout)
        return parse_features(await self._overpass(query))

    async def businesses_within(self, features: list[Feature]) -> list[Feature]:
        boxes = []
        for feature in features:
            points = [p for line in feature.lines for p in line]
            lats, lons = [p[0] for p in points], [p[1] for p in points]
            boxes.append((min(lats), min(lons), max(lats), max(lons)))
        if not boxes:
            return []
        query = businesses_query(boxes, timeout=self._query_timeout)
        return parse_features(await self._overpass(query))

    async def areas_at(self, points: list[Point]) -> list[list[dict[str, str]]]:
        query = areas_query(points, timeout=self._query_timeout)
        return parse_areas(await self._overpass(query), len(points))

    async def _nominatim(self, path: str, params: dict[str, Any], key: str) -> Any:
        cached = self._cached(key)
        if cached is not None:
            return cached
        async with self._nominatim_lock:
            wait = self._nominatim_last + _NOMINATIM_MIN_INTERVAL - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                data = await self._request("GET", f"{self._nominatim_url}/{path}", params=params)
            finally:
                self._nominatim_last = time.monotonic()
        if isinstance(data, dict) and "error" in data:
            raise PlacesError("no address found here")
        self._store(key, data)
        return data

    async def reverse(self, lat: float, lon: float) -> dict[str, Any]:
        return await self._nominatim(
            "reverse",
            {"format": "jsonv2", "lat": f"{lat:.5f}", "lon": f"{lon:.5f}",
             "zoom": 18, "addressdetails": 1},
            f"reverse:{lat:.{_DIGITS}f},{lon:.{_DIGITS}f}",
        )

    async def search_near(
        self, lat: float, lon: float, radius_m: int, terms: list[str],
    ) -> list[Feature]:
        query = search_query(lat, lon, radius_m, terms, timeout=self._query_timeout)
        return parse_features(await self._overpass(query))

    async def search(self, query: str, near: Point, limit: int = 3) -> list[dict[str, Any]]:
        lat, lon = near
        span = 0.3  # degrees: a preference for this area, not a limit
        data = await self._nominatim(
            "search",
            {"format": "jsonv2", "q": query, "limit": limit, "addressdetails": 1,
             "viewbox": f"{lon - span:.4f},{lat + span:.4f},{lon + span:.4f},{lat - span:.4f}"},
            f"search:{query.lower()}:{lat:.2f},{lon:.2f}",
        )
        return [
            {
                "lat": float(item["lat"]), "lon": float(item["lon"]),
                "name": item.get("name") or None,
                "display_name": item.get("display_name"),
                "address": item.get("address") or {},
            }
            for item in data if "lat" in item and "lon" in item
        ]

    async def route(self, origin: Point, destination: Point, mode: str) -> dict[str, Any]:
        profile = _PROFILES.get(mode)
        if profile is None:
            raise PlacesError("mode must be walk, bike or drive")
        coords = f"{origin[1]:.5f},{origin[0]:.5f};{destination[1]:.5f},{destination[0]:.5f}"
        data = await self._request(
            "GET", f"{self._routing_url}/{profile}/route/v1/driving/{coords}",
            params={"overview": "false", "steps": "true"},
        )
        return parse_route(data)
