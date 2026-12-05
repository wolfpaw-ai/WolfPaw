"""`locate` — where the user is, or where a named place is from here."""

from __future__ import annotations

from typing import Any

from wolfpaw.location import DeviceLocation
from wolfpaw.places import PlacesError, PlacesProvider, geo, get_provider
from wolfpaw.toolbox.registry import Tool, ToolContext, ToolError, register_tool

MAX_RESULTS = 3


def require_location(ctx: ToolContext) -> tuple[DeviceLocation, PlacesProvider]:
    if ctx.location is None:
        raise ToolError("No location from the user's device; ask the user where they are.")
    provider = get_provider()
    if provider is None:
        raise ToolError("Places lookups are turned off on this server.")
    return ctx.location, provider


def describe_from(origin: tuple[float, float], lat: float, lon: float) -> dict[str, Any]:
    """Distance, compass direction and coordinates of a point seen from `origin`."""
    point = (lat, lon)
    return {
        "distance_m": round(geo.distance_m(origin, point)),
        "compass": geo.compass(geo.bearing_to(origin, point)),
        # About a metre: enough to hand to `route`.
        "lat": round(lat, 5),
        "lon": round(lon, 5),
    }


@register_tool
class LocateTool(Tool):
    name = "locate"
    description = (
        "Where things are, from the location the user's device sent. With no"
        " input: the street address, neighbourhood and town where the user is"
        " now ('where am I?', 'remember I parked here'). With `place` (a name,"
        " address or landmark: 'the airport', 'Zilker Park', '600 Congress"
        " Ave'): where it is from here, with its address, distance and compass"
        " direction, however far away. To find the nearest of a kind of place"
        " (pizza, a pharmacy), use `nearby_places` instead. Only works when the"
        " device shared a location."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "place": {
                "type": "string",
                "description": "A named place or address to find. Leave out for the user's own position.",
            },
        },
    }

    async def run(self, ctx: ToolContext, **inputs: Any) -> dict[str, Any]:
        location, provider = require_location(ctx)
        place = str(inputs.get("place") or "").strip()
        origin = (location.lat, location.lon)
        try:
            if place:
                found = await provider.search(place, origin, MAX_RESULTS)
            else:
                data = await provider.reverse(location.lat, location.lon)
        except PlacesError as e:
            raise ToolError(str(e)) from e

        if place:
            if not found:
                raise ToolError(
                    f"Couldn't find '{place}'. Try a fuller name or an address,"
                    " or `nearby_places` if it's close by."
                )
            return {"places": [
                {
                    "name": item["name"],
                    "display_name": item["display_name"],
                    "address": item["address"],
                    **describe_from(origin, item["lat"], item["lon"]),
                }
                for item in found
            ]}

        result: dict[str, Any] = {
            "name": data.get("name") or None,
            "display_name": data.get("display_name"),
            "address": data.get("address") or {},
            # About 10 m: enough to find a parked car again.
            "lat": round(location.lat, 4),
            "lon": round(location.lon, 4),
        }
        if location.accuracy_m is not None:
            result["accuracy_m"] = round(location.accuracy_m)
        return result
