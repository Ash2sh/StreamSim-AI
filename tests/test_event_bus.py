from __future__ import annotations

import asyncio

from core.event_bus import EventBus


async def test_event_bus_pub_sub_async_and_sync() -> None:
    bus = EventBus()
    received: list[tuple[str, dict]] = []

    async def async_handler(payload: dict) -> None:
        received.append(("async", payload))

    def sync_handler(payload: dict) -> None:
        received.append(("sync", payload))

    bus.subscribe("chat.queued", async_handler)
    bus.subscribe("chat.queued", sync_handler)

    await bus.publish("chat.queued", {"count": 3})
    assert ("async", {"count": 3}) in received
    assert ("sync", {"count": 3}) in received


async def test_event_bus_isolates_handler_exceptions() -> None:
    bus = EventBus()
    ok_calls: list[dict] = []

    async def broken_handler(payload: dict) -> None:
        raise RuntimeError("boom")

    async def healthy_handler(payload: dict) -> None:
        ok_calls.append(payload)

    bus.subscribe("donation.accepted", broken_handler)
    bus.subscribe("donation.accepted", healthy_handler)

    await bus.publish("donation.accepted", {"amount": 10.0})
    assert ok_calls == [{"amount": 10.0}]


async def test_event_bus_unsubscribe() -> None:
    bus = EventBus()
    calls = 0

    def handler(_payload: dict) -> None:
        nonlocal calls
        calls += 1

    bus.subscribe("ping", handler)
    await bus.publish("ping", {})
    bus.unsubscribe("ping", handler)
    await bus.publish("ping", {})
    assert calls == 1
