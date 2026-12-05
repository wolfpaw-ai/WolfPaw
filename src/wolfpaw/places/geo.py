"""Small-scale geometry on a flat local projection. Accurate enough over the
few kilometres the location tools cover."""

from __future__ import annotations

import math

from wolfpaw.places.base import Feature, Point

_EARTH_RADIUS_M = 6_371_000.0

XY = tuple[float, float]  # metres (east, north) from the origin


def to_xy(origin: Point, point: Point) -> XY:
    lat0, lon0 = origin
    lat, lon = point
    x = math.radians(lon - lon0) * math.cos(math.radians(lat0)) * _EARTH_RADIUS_M
    y = math.radians(lat - lat0) * _EARTH_RADIUS_M
    return x, y


def offset(origin: Point, bearing_deg: float, distance_m: float) -> Point:
    """The point `distance_m` from `origin` along a compass bearing."""
    lat, lon = origin
    north = distance_m * math.cos(math.radians(bearing_deg))
    east = distance_m * math.sin(math.radians(bearing_deg))
    return (
        lat + math.degrees(north / _EARTH_RADIUS_M),
        lon + math.degrees(east / (_EARTH_RADIUS_M * math.cos(math.radians(lat)))),
    )


def bearing_of(xy: XY) -> float:
    return math.degrees(math.atan2(xy[0], xy[1])) % 360


_COMPASS = (
    "north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west",
)


def compass(bearing: float) -> str:
    """The nearest of eight compass points: 80 -> 'east'."""
    return _COMPASS[round((bearing % 360) / 45) % 8]


def distance_m(a: Point, b: Point) -> float:
    x, y = to_xy(a, b)
    return math.hypot(x, y)


def bearing_to(a: Point, b: Point) -> float:
    """Compass bearing from `a` to `b`."""
    return bearing_of(to_xy(a, b))


def centre(feature: Feature) -> Point:
    """A representative point: the feature's own for a point, else the middle
    of its outline."""
    points = [p for line in feature.lines for p in line]
    return (
        sum(p[0] for p in points) / len(points),
        sum(p[1] for p in points) / len(points),
    )


def angle_between(a: float, b: float) -> float:
    """Smallest angle between two bearings, 0 to 180."""
    return abs((a - b + 180) % 360 - 180)


def relative_direction(bearing: float, heading: float) -> str:
    turn = (bearing - heading + 180) % 360 - 180
    side = "right" if turn > 0 else "left"
    size = abs(turn)
    if size <= 20:
        return "ahead"
    if size <= 65:
        return f"ahead to the {side}"
    if size <= 115:
        return f"to the {side}"
    if size <= 160:
        return f"behind to the {side}"
    return "behind"


def _segments(origin: Point, feature: Feature) -> list[tuple[XY, XY]]:
    segments = []
    for line in feature.lines:
        pts = [to_xy(origin, p) for p in line]
        if len(pts) == 1:
            segments.append((pts[0], pts[0]))
        segments.extend(zip(pts, pts[1:]))
    return segments


def contains(feature: Feature, point: Point) -> bool:
    """Even-odd test over every outline segment, so outlines split into
    fragments and areas with holes both work."""
    if not feature.is_area:
        return False
    inside = False
    for (x1, y1), (x2, y2) in _segments(point, feature):
        if (y1 > 0) != (y2 > 0) and x1 + (0 - y1) * (x2 - x1) / (y2 - y1) > 0:
            inside = not inside
    return inside


def _closest_on_segment(a: XY, b: XY) -> XY:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return a
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / length_sq))
    return ax + t * dx, ay + t * dy


def _ray_hit(a: XY, b: XY, bearing: float) -> float | None:
    """Distance along a ray from the origin to segment a–b, if it hits."""
    rx, ry = math.sin(math.radians(bearing)), math.cos(math.radians(bearing))
    dx, dy = b[0] - a[0], b[1] - a[1]
    denom = rx * dy - ry * dx
    if abs(denom) < 1e-9:
        return None
    distance = (a[0] * dy - a[1] * dx) / denom
    along = (a[0] * ry - a[1] * rx) / denom
    if distance < 0 or not 0 <= along <= 1:
        return None
    return distance


def nearest(origin: Point, feature: Feature) -> tuple[float, float] | None:
    """(distance, bearing) to the closest part of a feature."""
    best: tuple[float, float] | None = None
    for a, b in _segments(origin, feature):
        xy = _closest_on_segment(a, b)
        distance = math.hypot(*xy)
        if best is None or distance < best[0]:
            best = (distance, bearing_of(xy))
    return best


def nearest_in_cone(
    origin: Point, feature: Feature, heading: float, half_angle: float,
) -> tuple[float, float] | None:
    """(distance, bearing) to the closest part of a feature seen within
    `half_angle` of `heading`, or None. Checks vertices, closest points, and
    rays, so a wide building whose corners are out of view still counts."""
    found: list[tuple[float, float]] = []
    segments = _segments(origin, feature)
    for a, b in segments:
        for xy in (a, b, _closest_on_segment(a, b)):
            bearing = bearing_of(xy)
            if angle_between(bearing, heading) <= half_angle:
                found.append((math.hypot(*xy), bearing))
        for ray in (heading, heading - half_angle / 2, heading + half_angle / 2):
            hit = _ray_hit(a, b, ray)
            if hit is not None:
                found.append((hit, ray % 360))
    return min(found, default=None)


def footprint_m2(feature: Feature) -> float:
    """Rough size: the area of the bounding box of the outline."""
    points = [p for line in feature.lines for p in line]
    if not feature.is_area or not points:
        return 0.0
    xys = [to_xy(points[0], p) for p in points]
    xs, ys = [x for x, _ in xys], [y for _, y in xys]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))
