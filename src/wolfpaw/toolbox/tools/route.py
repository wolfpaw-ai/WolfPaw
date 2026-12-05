"""`route` — how to get from where the user is to somewhere else."""

from __future__ import annotations

from typing import Any

from wolfpaw.places import PlacesError, geo
from wolfpaw.places import heading_trusted
from wolfpaw.toolbox.registry import Tool, ToolContext, ToolError, register_tool
from wolfpaw.toolbox.tools.locate import require_location

MODES = ("walk", "bike", "drive")
MAX_STEPS = 6


def _on(name: str) -> str:
    return f" on {name}" if name else ""


def instruction(step: dict[str, Any]) -> str:
    """One step in words. Turns are left or right of the way the traveller
    is already going, so they hold without knowing where the phone points."""
    kind, modifier, name = step.get("type"), step.get("modifier"), step.get("name") or ""
    if kind == "depart":
        bearing = step.get("bearing_after")
        heading = f"head {geo.compass(bearing)}" if bearing is not None else "set off"
        return heading + _on(name)
    if kind == "arrive":
        side = f" ({modifier} side)" if modifier in ("left", "right") else ""
        return f"arrive{side}"
    if kind in ("roundabout", "rotary"):
        return "take the roundabout" + (f" and leave onto {name}" if name else "")
    if kind == "fork":
        return f"keep {modifier}" if modifier else "keep going at the fork"
    if kind in ("continue", "new name") and modifier in (None, "straight"):
        return "continue" + _on(name)
    if kind == "end of road":
        return f"at the end of the road turn {modifier or 'ahead'}" + (f" onto {name}" if name else "")
    turn = modifier or "ahead"
    return f"turn {turn}" + (f" onto {name}" if name else "")


@register_tool
class RouteTool(Tool):
    name = "route"
    description = (
        "How to get from where the user is to a place, on foot, by bike or by"
        " car: distance, time, which way to head first and the next few turns"
        " with street names. Give `to` as a name or address, or `to_lat` and"
        " `to_lon` from an earlier tool result (for example a place found with"
        " `nearby_places`). Call it again from the new position when they ask"
        " 'what next?'. Only works when the device shared a location."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "A named place or address."},
            "to_lat": {"type": "number"},
            "to_lon": {"type": "number"},
            "mode": {"type": "string", "enum": list(MODES), "default": "walk"},
        },
    }

    async def run(self, ctx: ToolContext, **inputs: Any) -> dict[str, Any]:
        mode = inputs.get("mode") or "walk"
        if mode not in MODES:
            raise ToolError(f"`mode` must be one of {', '.join(MODES)}")
        location, provider = require_location(ctx)
        origin = (location.lat, location.lon)

        label = str(inputs.get("to") or "").strip()
        lat, lon = inputs.get("to_lat"), inputs.get("to_lon")
        try:
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) \
                    and -90 <= lat <= 90 and -180 <= lon <= 180:
                destination = (float(lat), float(lon))
            elif label:
                found = await provider.search(label, origin, 1)
                if not found:
                    raise ToolError(
                        f"Couldn't find '{label}'. Try a fuller name or an address,"
                        " or find it with `nearby_places` and pass its lat and lon."
                    )
                destination = (found[0]["lat"], found[0]["lon"])
                label = found[0]["name"] or found[0]["display_name"] or label
            else:
                raise ToolError("Give `to` (a name or address) or `to_lat` and `to_lon`.")
            data = await provider.route(origin, destination, mode)
        except PlacesError as e:
            raise ToolError(str(e)) from e

        steps = data["steps"]
        result: dict[str, Any] = {
            "mode": mode,
            "to": label or None,
            "distance_m": data["distance_m"],
            "duration_min": max(1, round(data["duration_s"] / 60)),
            "compass_to_destination": geo.compass(geo.bearing_to(origin, destination)),
            "steps": [
                {"instruction": instruction(s), "distance_m": s["distance_m"]}
                for s in steps[:MAX_STEPS]
            ],
        }
        if len(steps) > MAX_STEPS:
            result["more_steps"] = len(steps) - MAX_STEPS
        first = steps[0] if steps else None
        if first and first.get("bearing_after") is not None and heading_trusted(location):
            result["first_step_relative_to_user"] = geo.relative_direction(
                float(first["bearing_after"]), location.heading_deg,
            )
        return result
