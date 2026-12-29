"""Manual CLI to verify ScreenCapturer, AudioCapturer, and OmniRoute JSON output."""

from __future__ import annotations

import asyncio

from ai.client import OmniRouteClient
from ai.prompts import build_system_prompt, build_user_context
from capture.screen import ScreenCapturer
from config import load_config
from core.cast import CastManager
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.state import StreamState


async def main() -> None:
    cfg = load_config()
    cap = ScreenCapturer(diff_threshold=cfg.frame_diff_threshold)
    jpeg, skipped = cap.capture_if_changed(cfg.monitor_index, force=True)
    print(f"Captured JPEG: {len(jpeg or b'')} bytes (skipped={skipped})")
    cap.close()

    reg = FeatureRegistry()
    sys_prompt = build_system_prompt(reg)
    ctx = build_user_context(StreamState(), CastManager(), StreamMemory(), reg)
    if not cfg.api_key:
        print("No API key configured; skipping live OmniRoute call.")
        return

    client = OmniRouteClient(cfg.omniroute_base_url, cfg.api_key, cfg.model)
    resp = await client.analyze(sys_prompt, ctx, jpeg_bytes=jpeg)
    print("Scene:", resp.scene_summary)
    print("Messages:", len(resp.messages))


if __name__ == "__main__":
    asyncio.run(main())
