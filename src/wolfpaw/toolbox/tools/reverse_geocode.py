"""`reverse_geocode` — the address where the user is."""

from __future__ import annotations

from typing import Any

from wolfpaw.location import DeviceLocation
from wolfpaw.places import PlacesError, PlacesProvider, get_provider
from wolfpaw.toolbox.registry import Tool, ToolContext, ToolError, register_tool


def require_location(ctx: ToolContext) -> tuple[DeviceLocation, PlacesProvider]:
    if ctx.location is None:
        raise ToolError("No location from the user's device; ask the user where they are.")
    provider = get_provider()
    if provider is None:
        raise ToolError("Places lookups are turned off on this server.")
    return ctx.location, provider


@register_tool
class ReverseGeocodeTool(Tool):
    name = "reverse_geocode"
    description = (
        "The street address, neighbourhood and town where the user is right now,"
        " from the location their device sent. Use it for 'where am I?' and to"
        " record a spot ('remember I parked here'). Takes no inputs. Only works"
        " when the device shared a location."
    )
    input_schema = {"type": "object", "properties": {}}

    async def run(self, ctx: ToolContext, **inputs: Any) -> dict[str, Any]:
        location, provider = require_location(ctx)
        try:
            data = await provider.reverse(location.lat, location.lon)
        except PlacesError as e:
            raise ToolError(str(e)) from e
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
