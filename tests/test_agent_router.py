"""Router tests — dispatch based on TriageVerdict + emit `triage` event.

Triage and Quick are both faked so we test the routing logic in
isolation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable
from uuid import uuid4

import pytest

from wolfpaw.agents.router import Router
from wolfpaw.agents.triage import TriageVerdict
from wolfpaw.toolbox.registry import ToolContext


@dataclass
class FakeTriage:
    verdict: TriageVerdict

    async def classify(self, *, ctx, thread_id, content):
        return self.verdict


class FakeQuick:
    def __init__(self, reply: str = "quick-reply"):
        self.reply = reply
        self.calls: list[dict] = []

    async def handle(self, *, ctx, thread_id, content, emit=None):
        self.calls.append({"content": content, "thread_id": thread_id})
        return self.reply


def _ctx():
    return ToolContext(user_id=uuid4())


async def test_quick_verdict_dispatches_to_quick_unchanged():
    router = Router(
        triage=FakeTriage(
            TriageVerdict(route="quick", complexity="simple", reasoning="r"),
        ),
        quick=FakeQuick(reply="2+2 is 4"),
    )
    text = await router.handle(ctx=_ctx(), thread_id=uuid4(), content="hi")
    assert text == "2+2 is 4"


# Note: the "plan" verdict now invokes the Planner and renders a plan
# preview (rather than falling back to Quick). That path is covered by
# test_agent_router_plan.py — see the FakePlanner there.


# Note: the "task" verdict is gone. Triage now emits only quick or
# plan; the Planner decides whether plans wrap in a Task lifecycle
# via `plan.is_task`. The plan-driven task path is covered in
# test_agent_router_task.py.


async def test_emits_triage_event_before_dispatch():
    emitted: list[tuple[str, str]] = []

    async def emit(event, data):
        emitted.append((event, data))

    quick = FakeQuick()
    router = Router(
        triage=FakeTriage(
            TriageVerdict(
                route="quick", complexity="simple",
                reasoning="just a lookup",
            ),
        ),
        quick=quick,
    )
    await router.handle(
        ctx=_ctx(), thread_id=uuid4(), content="hello", emit=emit,
    )
    triage_events = [e for e in emitted if e[0] == "triage"]
    assert len(triage_events) == 1
    assert "quick" in triage_events[0][1]
    assert "just a lookup" in triage_events[0][1]


async def test_quick_receives_emit_callback():
    """The emit callback should pass through to the downstream Quick agent."""
    received_emit: list[Callable | None] = []

    class CapturingQuick:
        async def handle(self, *, ctx, thread_id, content, emit=None):
            received_emit.append(emit)
            return "ok"

    router = Router(
        triage=FakeTriage(
            TriageVerdict(route="quick", complexity="simple", reasoning="r"),
        ),
        quick=CapturingQuick(),
    )

    async def emit(event, data):
        pass

    await router.handle(
        ctx=_ctx(), thread_id=uuid4(), content="x", emit=emit,
    )
    assert received_emit == [emit]


async def test_place_is_looked_up_during_triage_and_reaches_the_agent():
    import asyncio
    from datetime import datetime, timezone

    from wolfpaw.location import DeviceLocation
    from wolfpaw.places import set_provider

    order: list[str] = []

    class SlowTriage:
        async def classify(self, *, ctx, thread_id, content):
            order.append("triage start")
            await asyncio.sleep(0.05)
            order.append("triage end")
            return TriageVerdict(route="quick", complexity="simple", reasoning="r")

    class Places:
        async def reverse(self, lat, lon):
            order.append("lookup")
            return {"address": {"road": "Main St", "city": "Austin"}}

    class SeeingQuick(FakeQuick):
        async def handle(self, *, ctx, thread_id, content, emit=None):
            self.place = ctx.location.place
            return "ok"

    quick = SeeingQuick()
    here = DeviceLocation(lat=30.0, lon=-97.0, at=datetime.now(timezone.utc))
    set_provider(Places())
    try:
        router = Router(triage=SlowTriage(), quick=quick)
        await router.handle(
            ctx=ToolContext(user_id=uuid4(), location=here), thread_id=uuid4(), content="weather?",
        )
    finally:
        set_provider(None)
    assert quick.place == "near Main St, Austin"
    assert order.index("lookup") < order.index("triage end")  # ran alongside triage
