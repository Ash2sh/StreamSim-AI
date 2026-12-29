"""Manual Windows script to verify real pygame.mixer SFX + edge-tts playback."""

from __future__ import annotations

import asyncio

from core.event_bus import EventBus
from media.sound import MediaQueue


async def main() -> None:
    bus = EventBus()
    bus.subscribe("ws.broadcast", lambda msg: print("WS ->", msg["type"], msg["payload"]))
    mq = MediaQueue(bus=bus)
    await mq.start()
    await bus.publish(
        "donation.accepted",
        {
            "user": "GigaWhale42",
            "amount": 15.0,
            "tier": "tier2",
            "voice_style": "male_energetic",
            "text": "Here is fifteen bucks, please hire a tutorial coach!",
            "gif_url": "/assets/gifs/tier2_hype.webp",
        },
    )
    await mq.join()
    await mq.stop()


if __name__ == "__main__":
    asyncio.run(main())
