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
        channel="voice", location_shared=shared,
    )
    assert ("nearby_places" in prompt) is shared
