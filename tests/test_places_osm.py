"""OSM provider: queries, parsing, caching and errors, with no network."""

from __future__ import annotations

import httpx
import pytest

from wolfpaw.places import PlacesError, geo
from wolfpaw.places.osm import OSMProvider, areas_query, nearby_query, parse_areas, parse_features

SQUARE = [{"lat": 30.001, "lon": -97.001}, {"lat": 30.001, "lon": -96.999},
          {"lat": 29.999, "lon": -96.999}, {"lat": 29.999, "lon": -97.001},
          {"lat": 30.001, "lon": -97.001}]


def _provider(handler):
    return OSMProvider(
        overpass_url="https://overpass.test/api", nominatim_url="https://nominatim.test/",
        user_agent="test-agent", timeout_seconds=5, transport=httpx.MockTransport(handler),
    )


def test_queries():
    near = nearby_query(30.123456, -97.0, 150, wide=False)
    assert "around:150,30.1235,-97.0000" in near and 'way(around' in near
    assert "forest|reservoir" in nearby_query(30, -97, 3000, wide=True)
    areas = areas_query([(30, -97), (30.1, -97)])
    assert areas.count("is_in(") == 2 and 'make marker idx="1"' in areas


def test_parse_features():
    features = parse_features({"elements": [
        {"type": "node", "id": 1, "lat": 30, "lon": -97, "tags": {"name": "A"}},
        {"type": "way", "id": 2, "geometry": SQUARE, "tags": {"building": "yes"}},
        # A lake whose outline arrives as two fragments.
        {"type": "relation", "id": 3, "tags": {"type": "multipolygon", "natural": "water"},
         "members": [{"type": "way", "geometry": SQUARE[:3]},
                     {"type": "way", "geometry": SQUARE[2:]}]},
        {"type": "way", "id": 4, "tags": {}},
    ]})
    assert [f.id for f in features] == ["node/1", "way/2", "relation/3"]
    assert [f.is_area for f in features] == [False, True, True]
    assert geo.contains(features[2], (30.0, -97.0))
    assert not geo.contains(features[2], (30.01, -97.0))


def test_parse_areas():
    data = {"elements": [
        {"type": "marker", "id": 1, "tags": {"idx": "0"}},
        {"type": "marker", "id": 2, "tags": {"idx": "1"}},
        {"type": "area", "id": 9, "tags": {"name": "Woods"}},
    ]}
    assert parse_areas(data, 2) == [[], [{"name": "Woods"}]]


async def test_sends_user_agent_and_caches():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"elements": []})

    provider = _provider(handler)
    await provider.features_near(30, -97, 150, wide=False)
    await provider.features_near(30.00001, -97, 150, wide=False)
    assert len(seen) == 1 and seen[0].headers["user-agent"] == "test-agent"


async def test_reverse():
    def handler(request):
        assert request.url.path == "/reverse" and request.url.params["lat"] == "30.00000"
        return httpx.Response(200, json={"display_name": "Here"})

    assert (await _provider(handler).reverse(30, -97))["display_name"] == "Here"


@pytest.mark.parametrize("response", [
    httpx.Response(429), httpx.Response(200, text="<html>"),
    httpx.Response(200, json={"elements": [], "remark": "runtime error: timed out"}),
])
async def test_failures_raise_without_coordinates(response):
    with pytest.raises(PlacesError) as error:
        await _provider(lambda request: response).features_near(30, -97, 150, wide=False)
    assert "30.0" not in str(error.value)


def test_search_query_and_route_parsing():
    from wolfpaw.places.osm import parse_route, search_query

    query = search_query(30.0, -97.0, 300, ["bike|bicycle"])
    assert '["name"~"bike|bicycle",i]' in query and '["shop"~"bike|bicycle",i]' in query
    assert query.endswith("out tags geom 80;")
    route = parse_route({"code": "Ok", "routes": [{"distance": 812.4, "duration": 590, "legs": [{"steps": [
        {"name": "Ohlen Rd", "distance": 300, "maneuver": {"type": "depart", "bearing_after": 90}},
        {"name": "", "distance": 0, "maneuver": {"type": "arrive"}},
    ]}]}]})
    assert route["distance_m"] == 812 and route["duration_s"] == 590
    assert route["steps"][0] == {
        "type": "depart", "modifier": None, "name": "Ohlen Rd", "distance_m": 300, "bearing_after": 90,
    }
    with pytest.raises(PlacesError):
        parse_route({"code": "NoRoute", "routes": []})
