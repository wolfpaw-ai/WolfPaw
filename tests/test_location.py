"""Parsing a device's location, and the prompt hint that goes with it."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from wolfpaw.location import parse_location
from wolfpaw.persona.builder import build_system_prompt
from wolfpaw.persona.user_profile import DEFAULT_PROFILE

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


def _raw(**over):
    return {"lat": 30.2672, "lon": -97.7431, "at": "2030-01-01T11:59:30Z", **over}


def _parse(raw):
    return parse_location(raw, max_age_seconds=120, now=NOW)


def test_parses_all_fields():
    loc = _parse(_raw(accuracy_m=12, heading_deg=85, heading_source="course", speed_mps=1.3))
    assert (loc.lat, loc.lon, loc.accuracy_m) == (30.2672, -97.7431, 12)
    assert (loc.heading_deg, loc.heading_source, loc.speed_mps) == (85, "course", 1.3)


@pytest.mark.parametrize("raw", [
    None, "here", {}, _raw(lat=91), _raw(lon="west"), _raw(lat=True),
    _raw(lat=float("nan")), _raw(at=None), _raw(at="yesterday"),
    _raw(at="2030-01-01T11:59:30"),  # no timezone
])
def test_rejects_malformed(raw):
    assert _parse(raw) is None


@pytest.mark.parametrize("offset", [-121, 121])
def test_rejects_stale_and_future(offset):
    at = (NOW + timedelta(seconds=offset)).isoformat()
    assert _parse(_raw(at=at)) is None


def test_drops_bad_optional_fields():
    loc = _parse(_raw(heading_deg=-1, heading_source="compass", speed_mps="fast"))
    assert loc.heading_deg is None and loc.heading_source is None and loc.speed_mps is None


def test_repr_is_coarse():
    assert "30.2672" not in repr(_parse(_raw()))


@pytest.mark.parametrize("shared", [True, False])
def test_prompt_hint_only_with_location(shared):
    prompt = build_system_prompt(
        soul=None, user_profile=DEFAULT_PROFILE, agent_role="role",
        channel="voice", location=_parse(_raw()) if shared else None,
    )
    assert ("nearby_places" in prompt) is shared


def test_prompt_says_how_the_user_is_moving_and_never_the_coordinates():
    here = _parse(_raw(heading_deg=90, heading_source="course", speed_mps=1.4))
    prompt = build_system_prompt(
        soul=None, user_profile=DEFAULT_PROFILE, agent_role="role", location=here,
    )
    assert "(moving east)" in prompt and "`locate`" in prompt
    assert "30.2672" not in prompt


def test_movement_in_words():
    from wolfpaw.places import movement

    assert movement(_parse(_raw(heading_deg=90, heading_source="course", speed_mps=1.4))) == "moving east"
    assert movement(_parse(_raw(heading_deg=270, heading_source="compass"))) == "phone pointing west"
    assert movement(_parse(_raw(heading_deg=90, heading_source="course", speed_mps=0))) == "direction unknown"
    assert movement(_parse(_raw())) == "direction unknown"


def test_place_line():
    from wolfpaw.places import place_line

    data = {"address": {"house_number": "600", "road": "Congress Ave",
                        "neighbourhood": "Downtown", "city": "Austin", "state": "Texas"}}
    assert place_line(data) == "near 600 Congress Ave, Downtown, Austin"
    assert place_line({"name": "Zilker Park", "address": {"city": "Austin"}}) == "near Zilker Park, Austin"
    assert place_line({}) is None


def test_prompt_names_the_place_when_known():
    import dataclasses

    here = dataclasses.replace(_parse(_raw()), place="near Main St, Austin")
    prompt = build_system_prompt(
        soul=None, user_profile=DEFAULT_PROFILE, agent_role="role", location=here,
    )
    assert "shared its location: near Main St, Austin (direction unknown)" in prompt


async def test_describe_location_is_best_effort():
    from wolfpaw.places import describe_location, set_provider

    class Bad:
        async def reverse(self, lat, lon):
            raise RuntimeError("down")

    try:
        set_provider(Bad())
        assert (await describe_location(_parse(_raw()))).place is None
    finally:
        set_provider(None)
