"""Assemble the full system prompt for an agent call.

Composition order (top-down — the model reads top first):

    # Wolfpaw — Soul File
    <soul.md content>
    ---
    # The user you're working with
    <user_profile.persona_md>
    Timezone: <tz>
    Structured preferences:
      - <k>: <v>
      ...
    ---
    # Your role
    <agent_role>          ← the per-agent prompt (Triage / Quick / etc.)

The Soul + user-profile sections degrade gracefully when missing
(file not found, DB unavailable, etc.) — the agent still gets its role
prompt. Tests can `set_soul_for_test(...)` to control prompt content
without filesystem I/O.

`build_for_agent(...)` is the convenience wrapper agents use: pass a
user_id + role string, it loads Soul + profile + assembles.

Caching: `build_for_agent` reads the profile from Postgres on every
call, and a single user can drive a single Router turn through many
agent calls (Triage → Planner → many Executor steps → Post-Eval). We
cache the loaded `UserProfile` per-user with a short TTL to keep the
DAO calls down to one per request burst. `invalidate_profile(user_id)`
must be called whenever the row is mutated (the PATCH endpoint does
this); for multi-process safety the TTL ensures stale entries clear on
their own within `_PROFILE_TTL_SECONDS`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from wolfpaw.location import DeviceLocation
from wolfpaw.memory.db import acquire
from wolfpaw.persona import user_profile as up
from wolfpaw.persona.soul import Soul, get_soul
from wolfpaw.persona.user_profile import DEFAULT_PROFILE, UserProfile
from wolfpaw.tracing import get_logger

log = get_logger()


# Short — long enough to coalesce one user's request burst, short enough
# that cross-process staleness from a PATCH on another worker self-heals
# within seconds. PATCH on this process is invalidated synchronously.
_PROFILE_TTL_SECONDS = 30.0


# Standing guidance included in every agent's system prompt. Teaches the
# model what the thread history is FOR (referential/conversational context)
# and — critically — that it is NOT a how-to corpus and its own past turns
# aren't authoritative. This severs "a past turn says I did X / can't do X"
# from "so I'll repeat that," the root cause of thread-contamination bugs
# (the model few-shotting off its own earlier mistakes). "How to execute"
# lives in tools + procedural memory (scored plans/skills), not raw turns.
_CHAT_HISTORY_GUIDANCE = """# Conversation history — what it's for

The recent messages and thread summaries are **conversational context**: use them to resolve references ("it", "that one", "do it again"), maintain continuity, and understand what the user is talking about. They are **not** a guide for *how* to perform a task. Do not treat a past turn as a template or instruction for execution, and do not repeat a past action just because it appears earlier in the thread. Your own previous messages are not authoritative — they may contain mistakes; never assume you did something because an earlier turn says you did. Decide how to act from the user's current request and your available tools (and any retrieved skills/plans), not by imitating prior turns."""


# Extra guidance keyed on the channel the current turn arrived on. Voice replies
# are read aloud by a device, so they must sound right when spoken.
_CHANNEL_HINTS: dict[str, str] = {
    "voice": (
        "# This conversation is spoken aloud\n\n"
        "The user is talking to you by voice and your reply will be read out by"
        " a speaker or headset. Answer in one to three short, plain spoken"
        " sentences. No markdown, bullet points, tables, code, emoji or URLs."
        " Say numbers, times and dates the way a person would say them. If the"
        " answer is long or visual (a list, a table, a document), say the key"
        " point and offer to send the detail to Telegram or the web app"
        " instead."
    ),
}


def _location_hint(location: DeviceLocation) -> str:
    from wolfpaw.places import movement

    where = f": {location.place}" if location.place else ""
    where += f" ({movement(location)})"
    return (
        "# Where the user is\n\n"
        f"Their device shared its location{where}. It is more"
        " reliable than the home address in their profile. The location tools"
        " read the exact coordinates themselves, so you don't need them; never"
        " read coordinates aloud. For anything that depends on where they are"
        " but isn't about what's nearby (weather, local news, opening hours),"
        " use the town above in `web_search`; if no town is given, call"
        " `locate` with no input first.\n\n"
        "- `nearby_places`: what is around them, what something ahead of them"
        " is, or the nearest X (give `query`, and `direction: any` unless they"
        " say it is in front of them).\n"
        "- `locate`: their address, or where a named place is from here"
        " (distance and compass direction).\n"
        "- `route`: how to walk, bike or drive to a place. Pass a name, or the"
        " lat/lon from an earlier tool result.\n\n"
        "These are quick questions: use the tools and answer, don't ask where"
        " they are. Give directions the way a person would, with compass"
        " directions and street names. Say left, right or ahead only when you"
        " know which way they face (they are moving, or have pointed the"
        " phone). Don't mention that you can't tell which way they face unless"
        " the question depends on it, such as \"what's that in front of me?\"."
        " Give the first step and the next, not a long list. Take scale from their words: something"
        " that stretches for miles needs a large `radius_m`. For what the map"
        " doesn't hold, such as whether a building is condos or offices, search"
        " the web with its address and say where the answer came from. Don't"
        " claim to see anything."
    )


def channel_hint(channel: str | None) -> str:
    """Guidance for the channel a turn arrived on, or '' if it has none."""
    return _CHANNEL_HINTS.get(channel or "", "")


@dataclass(frozen=True)
class _CachedProfile:
    profile: UserProfile
    expires_at: float


_profile_cache: dict[UUID, _CachedProfile] = {}


def invalidate_profile(user_id: UUID) -> None:
    """Drop the cached profile for this user. Called after PATCH so the
    next agent call sees the updated row immediately on this process."""
    _profile_cache.pop(user_id, None)


def clear_profile_cache() -> None:
    """Test hook — wipe the whole cache between cases."""
    _profile_cache.clear()


async def _load_profile_cached(user_id: UUID) -> UserProfile:
    now = time.monotonic()
    cached = _profile_cache.get(user_id)
    if cached is not None and cached.expires_at > now:
        return cached.profile
    async with acquire() as conn:
        loaded = await up.get(conn, user_id=user_id)
    profile = loaded if loaded is not None else DEFAULT_PROFILE
    _profile_cache[user_id] = _CachedProfile(
        profile=profile, expires_at=now + _PROFILE_TTL_SECONDS,
    )
    return profile


def _format_preferences(preferences: dict[str, Any]) -> str:
    if not preferences:
        return ""
    lines = ["Structured preferences:"]
    for k, v in sorted(preferences.items()):
        lines.append(f"- {k}: {v}")
    return "\n".join(lines)


def _format_now(profile: UserProfile, now: datetime) -> str:
    """Render the current instant in the user's timezone (plus UTC) so the
    agent can reason about clock times like "8pm" and compute relative
    offsets. The user's tz lets "tonight"/"tomorrow" resolve correctly."""
    tz_name = profile.timezone or "UTC"
    try:
        zone = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001 — bad tz falls back to UTC
        zone, tz_name = timezone.utc, "UTC"
    local = now.astimezone(zone)
    utc = now.astimezone(timezone.utc)
    return (
        f"Current time: {local:%Y-%m-%d %H:%M} ({tz_name}); "
        f"{utc:%Y-%m-%dT%H:%M:%SZ} UTC."
    )


def _format_user_block(profile: UserProfile, now: datetime | None = None) -> str:
    lines = ["# The user you're working with"]
    persona = (profile.persona_md or "").strip()
    if persona:
        lines.append(persona)
    else:
        lines.append("(this user hasn't filled in their User File yet)")
    extras: list[str] = []
    if now is not None:
        extras.append(_format_now(profile, now))
    if profile.timezone and profile.timezone != "UTC":
        extras.append(f"Timezone: {profile.timezone}")
    prefs_block = _format_preferences(profile.preferences)
    if prefs_block:
        extras.append(prefs_block)
    if extras:
        lines.append("")
        lines.append("\n\n".join(extras))
    return "\n".join(lines)


def _format_soul_block(soul: Soul | None) -> str:
    if soul is None or not soul.content.strip():
        return ""
    return f"# Wolfpaw — Soul File\n\n{soul.content.strip()}"


def build_system_prompt(
    *,
    soul: Soul | None,
    user_profile: UserProfile,
    agent_role: str,
    now: datetime | None = None,
    channel: str | None = None,
    location: DeviceLocation | None = None,
) -> str:
    """Pure assembly — no I/O. Useful for tests + for the runtime helper.

    ``now`` (a timezone-aware datetime) is rendered into the user block so
    the agent knows the current time; omit it for deterministic prompt
    assertions."""
    parts: list[str] = []
    soul_block = _format_soul_block(soul)
    if soul_block:
        parts.append(soul_block)
    parts.append(_format_user_block(user_profile, now))
    parts.append(_CHAT_HISTORY_GUIDANCE)
    hint = channel_hint(channel)
    if hint:
        parts.append(hint)
    if location is not None:
        parts.append(_location_hint(location))
    parts.append(f"# Your role\n\n{agent_role.strip()}")
    return "\n\n---\n\n".join(parts)


async def build_for_agent(
    *, user_id: UUID, agent_role: str, channel: str | None = None,
    location: DeviceLocation | None = None,
) -> str:
    """Runtime helper used by every agent's call path. Falls back to a
    bare agent_role on Soul / DB load failures so the call still goes
    through in a degraded state."""
    try:
        soul: Soul | None = get_soul()
    except Exception:  # noqa: BLE001 — degraded mode is fine
        log.warning("persona.soul.load_failed", exc_info=True)
        soul = None
    try:
        profile = await _load_profile_cached(user_id)
    except Exception:  # noqa: BLE001
        log.warning("persona.profile.load_failed", exc_info=True)
        profile = DEFAULT_PROFILE
    return build_system_prompt(
        soul=soul, user_profile=profile, agent_role=agent_role,
        now=datetime.now(timezone.utc), channel=channel,
        location=location,
    )
