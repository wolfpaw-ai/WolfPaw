"""`nearby_places`, `locate` and `route` against a fake provider."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from wolfpaw.location import DeviceLocation
from wolfpaw.places import Feature, PlacesError, geo, set_provider
from wolfpaw.toolbox.registry import ToolContext, ToolError, get_registry

ME = (30.0, -97.0)


def _at(bearing, distance):
    return geo.offset(ME, bearing, distance)


def _box(ident, bearing, distance, tags, half=10.0):
    centre = _at(bearing, distance)
    corners = [geo.offset(geo.offset(centre, 0, n), 90, e)
               for n, e in ((half, -half), (half, half), (-half, half), (-half, -half))]
    return Feature(ident, tags, (tuple(corners + corners[:1]),), is_area=True)


def _node(ident, bearing, distance, tags):
    return Feature(ident, tags, ((_at(bearing, distance),),))


class FakeProvider:
    def __init__(self, features=(), extra=(), areas=None):
        self.features, self.extra, self.areas = list(features), list(extra), areas
        self.calls = []
        self.fail: set[str] = set()
        self.found: list = []
        self.routed: dict = {}

    def _check(self, name):
        if name in self.fail:
            raise PlacesError("map server timed out")

    async def features_near(self, lat, lon, radius_m, *, wide):
        self.calls.append(("features", radius_m, wide))
        self._check("features")
        return self.features

    async def businesses_within(self, features):
        self._check("businesses")
        return self.extra

    async def areas_at(self, points):
        self.calls.append(("areas", len(points)))
        self._check("areas")
        return self.areas or [[] for _ in points]

    async def reverse(self, lat, lon):
        self._check("reverse")
        return {"display_name": "1 Main St", "address": {"road": "Main St"}}

    async def search_near(self, lat, lon, radius_m, terms):
        self.calls.append(("search", radius_m, tuple(terms)))
        self._check("search")
        # Like a map server, only what is within the circle.
        return [f for f in self.features
                if geo.distance_m((lat, lon), geo.centre(f)) <= radius_m]

    async def search(self, query, near, limit=3):
        self.calls.append(("find", query))
        self._check("find")
        return self.found

    async def route(self, origin, destination, mode):
        self.calls.append(("route", mode, destination))
        self._check("route")
        return self.routed


@pytest.fixture
def provider():
    fake = FakeProvider()
    set_provider(fake)
    yield fake
    set_provider(None)


def _ctx(heading=0.0, source="compass", speed=None, location=True):
    loc = DeviceLocation(
        lat=ME[0], lon=ME[1], at=datetime.now(timezone.utc),
        heading_deg=heading, heading_source=source if heading is not None else None,
        speed_mps=speed,
    )
    return ToolContext(user_id=uuid4(), location=loc if location else None)


async def _run(ctx=None, **inputs):
    return await get_registry().get("nearby_places").run(ctx or _ctx(), **inputs)


def _names(result):
    return [p["name"] for p in result["places"]]


async def test_keeps_only_what_is_ahead(provider):
    provider.features = [
        _box("way/1", 0, 80, {"building": "office", "name": "North Tower"}),
        _box("way/2", 180, 40, {"building": "yes", "name": "South Hall"}),
    ]
    result = await _run()
    assert _names(result) == ["North Tower"]
    assert result["places"][0]["direction"] == "ahead"
    assert result["places"][0]["kind"] == "office building"
    assert result["places"][0]["distance_m"] == pytest.approx(70, abs=2)


async def test_widens_the_view_then_falls_back_to_any_direction(provider):
    provider.features = [_node("node/1", 50, 60, {"name": "Side Cafe", "amenity": "cafe"})]
    assert _names(await _run()) == ["Side Cafe"]
    provider.features = [_node("node/2", 180, 60, {"name": "Behind", "amenity": "cafe"})]
    result = await _run()
    assert _names(result) == ["Behind"]
    assert result["places"][0]["direction"] == "behind"
    assert any("any direction" in n for n in result["notes"])


async def test_wide_building_ahead_counts_when_its_corners_are_out_of_view(provider):
    provider.features = [_box("way/1", 0, 120, {"building": "yes", "name": "Wide"}, half=100)]
    result = await _run()
    assert _names(result) == ["Wide"] and "notes" not in result


async def test_big_building_outranks_a_nearer_small_one(provider):
    provider.features = [
        _box("way/1", 0, 40, {"building": "yes", "name": "Kiosk"}, half=3),
        _box("way/2", 0, 130, {"building": "yes", "name": "Tower", "building:levels": "40"}, half=25),
    ]
    assert _names(await _run(query="that big building"))[0] == "Tower"


async def test_lists_businesses_inside_and_not_twice(provider):
    provider.features = [
        _box("way/1", 0, 60, {"building": "commercial", "name": "Block"}, half=20),
        _node("node/1", 0, 55, {"name": "Cafe", "amenity": "cafe"}),
    ]
    provider.extra = [_node("node/2", 0, 70, {"name": "Acme Law", "office": "lawyer"}),
                      _node("node/3", 90, 90, {"name": "Elsewhere", "shop": "books"})]
    result = await _run()
    assert _names(result) == ["Block"]
    assert result["places"][0]["businesses_inside"] == ["Acme Law (lawyer office)", "Cafe (cafe)"]


async def test_query_filters_and_says_when_nothing_matches(provider):
    provider.features = [
        _node("node/1", 0, 50, {"name": "Beans", "amenity": "cafe"}),
        _node("node/2", 0, 20, {"name": "Bank", "amenity": "bank"}),
    ]
    assert _names(await _run(query="cafe")) == ["Beans"]
    result = await _run(query="volcano")
    assert result["places"] == [] and "Nothing matching 'volcano'" in result["notes"][0]


async def test_query_matches_whole_words(provider):
    provider.features = [
        _node("node/1", 0, 20, {"name": "Garage", "amenity": "parking"}),
        _node("node/2", 0, 90, {"name": "Green", "leisure": "park"}),
    ]
    assert _names(await _run(query="parks")) == ["Green"]


async def test_street_furniture_is_not_a_tenant(provider):
    provider.features = [_box("way/1", 0, 60, {"building": "yes", "name": "Block"}, half=20)]
    provider.extra = [_node("node/1", 0, 60, {"name": "EV 1", "amenity": "charging_station"})]
    assert "businesses_inside" not in (await _run())["places"][0]


async def test_large_radius_checks_areas_ahead(provider):
    forest = {"name": "Big Woods", "boundary": "protected_area", "operator": "Forest Service"}
    provider.areas = [[], [], [forest], [forest]]
    result = await _run(query="forest", radius_m=3000)
    assert ("features", 3000, True) in provider.calls
    assert result["areas"] == [{
        "name": "Big Woods", "kind": "protected area", "found": "about 1000 m ahead",
        "facts": {"operator": "Forest Service", "boundary": "protected_area"},
    }]


async def test_unknown_facing_looks_every_way_and_gives_compass_not_left_right(provider):
    provider.features = [_node("node/1", 90, 50, {"name": "East", "amenity": "cafe"})]
    for ctx in (_ctx(heading=None), _ctx(source="course", speed=0.1)):
        result = await _run(ctx)
        assert "notes" not in result  # nothing to nag about unless asked what's ahead
        assert result["places"][0]["compass"] == "east"
        assert "direction" not in result["places"][0]
        asked = await _run(ctx, direction="ahead")
        assert "isn't known" in asked["notes"][0]


async def test_every_place_has_a_compass_direction_and_coordinates(provider):
    provider.features = [_node("node/1", 0, 80, {"name": "North Cafe", "amenity": "cafe"})]
    place = (await _run())["places"][0]
    assert place["compass"] == "north" and place["direction"] == "ahead"
    assert (place["lat"], place["lon"]) == pytest.approx(_at(0, 80), abs=1e-5)


async def test_nearest_search_widens_until_it_finds_one(provider):
    provider.features = [
        _node("node/1", 270, 700, {"name": "Slice House", "amenity": "restaurant", "cuisine": "pizza"}),
        _node("node/2", 90, 2000, {"name": "Far Pizza", "cuisine": "pizza"}),
        _node("node/3", 0, 100, {"name": "Beans", "amenity": "cafe"}),
    ]
    result = await _run(query="nearest pizza place", direction="any")
    assert _names(result) == ["Slice House"]  # Far Pizza is beyond the circle that found one
    assert result["places"][0]["compass"] == "west"
    assert [c[1] for c in provider.calls if c[0] == "search"] == [300, 1000]


async def test_nearest_search_uses_the_maps_word_for_it(provider):
    provider.features = [_node("node/1", 0, 90, {"name": "Spokes", "shop": "bicycle"})]
    result = await _run(query="bike store", direction="any")
    assert _names(result) == ["Spokes"]
    assert ("search", 300, ("bike|bicycle|cycle",)) in provider.calls


async def test_nearest_search_says_when_nothing_is_within_three_km(provider):
    result = await _run(query="pharmacy", direction="any")
    assert result["places"] == [] and "within 3000 m" in result["notes"][0]


async def test_locate_a_named_place_from_here(provider):
    provider.found = [{
        "lat": _at(90, 1000)[0], "lon": _at(90, 1000)[1], "name": "Zilker Park",
        "display_name": "Zilker Park, Austin", "address": {"city": "Austin"},
    }]
    result = await get_registry().get("locate").run(_ctx(), place="Zilker Park")
    place = result["places"][0]
    assert place["compass"] == "east" and place["distance_m"] == pytest.approx(1000, abs=5)
    provider.found = []
    with pytest.raises(ToolError, match="Couldn't find"):
        await get_registry().get("locate").run(_ctx(), place="Atlantis")


async def test_route_gives_compass_first_step_and_left_right_only_when_facing_is_known(provider):
    provider.routed = {
        "distance_m": 800, "duration_s": 600,
        "steps": [
            {"type": "depart", "modifier": None, "name": "Ohlen Rd", "distance_m": 300, "bearing_after": 90},
            {"type": "turn", "modifier": "left", "name": "Burnet Rd", "distance_m": 500, "bearing_after": 0},
            {"type": "arrive", "modifier": "right", "name": "", "distance_m": 0, "bearing_after": None},
        ],
    }
    provider.found = [{"lat": _at(90, 500)[0], "lon": _at(90, 500)[1], "name": "Spokes",
                       "display_name": "Spokes", "address": {}}]
    tool = get_registry().get("route")
    facing_north = await tool.run(_ctx(heading=0.0), to="Spokes")
    assert [s["instruction"] for s in facing_north["steps"]] == [
        "head east on Ohlen Rd", "turn left onto Burnet Rd", "arrive (right side)",
    ]
    assert facing_north["duration_min"] == 10 and facing_north["compass_to_destination"] == "east"
    assert facing_north["first_step_relative_to_user"] == "to the right"
    unsure = await tool.run(_ctx(source="course", speed=0.0), to="Spokes")
    assert "first_step_relative_to_user" not in unsure
    by_bike = await tool.run(_ctx(), to_lat=30.001, to_lon=-97.0, mode="bike")
    assert ("route", "bike", (30.001, -97.0)) in provider.calls and by_bike["to"] is None


async def test_route_errors(provider):
    tool = get_registry().get("route")
    with pytest.raises(ToolError, match="Give `to`"):
        await tool.run(_ctx())
    with pytest.raises(ToolError, match="mode"):
        await tool.run(_ctx(), to="x", mode="teleport")
    provider.found = []
    with pytest.raises(ToolError, match="Couldn't find"):
        await tool.run(_ctx(), to="Atlantis")


async def test_partial_failures_become_notes(provider):
    provider.features = [_box("way/1", 0, 600, {"building": "yes", "name": "Hall"})]
    provider.fail = {"businesses", "areas"}
    result = await _run(radius_m=1000)
    assert _names(result) == ["Hall"] and len(result["notes"]) == 2


async def test_errors(provider):
    with pytest.raises(ToolError, match="No location"):
        await _run(_ctx(location=False))
    with pytest.raises(ToolError, match="radius_m"):
        await _run(radius_m=100_000)
    provider.fail = {"features"}
    with pytest.raises(ToolError, match="timed out"):
        await _run()


async def test_locate_the_user(provider):
    tool = get_registry().get("locate")
    result = await tool.run(_ctx())
    assert result["display_name"] == "1 Main St" and result["lat"] == 30.0
    provider.fail = {"reverse"}
    with pytest.raises(ToolError):
        await tool.run(_ctx())
    with pytest.raises(ToolError, match="No location"):
        await tool.run(_ctx(location=False))


async def test_turned_off(monkeypatch):
    from wolfpaw.toolbox.tools import locate

    monkeypatch.setattr(locate, "get_provider", lambda: None)
    with pytest.raises(ToolError, match="turned off"):
        await _run()
