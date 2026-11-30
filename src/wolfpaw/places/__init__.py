"""Map lookups for the location tools. `get_provider()` returns the one chosen
by `places_provider`, or None when places are turned off."""

from __future__ import annotations

from wolfpaw.config import get_settings
from wolfpaw.places.base import Feature, PlacesError, PlacesProvider, Point
from wolfpaw.places.osm import OSMProvider

__all__ = ["Feature", "PlacesError", "PlacesProvider", "Point", "get_provider", "set_provider"]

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
            )
    return _provider


def set_provider(provider: PlacesProvider | None) -> None:
    """Test hook (and for callers that build their own provider)."""
    global _provider
    _provider = provider
