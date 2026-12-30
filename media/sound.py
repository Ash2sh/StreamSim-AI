from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

import pygame

from config import resource_path
from core.event_bus import EventBus
from media.tts import TTSGenerator, sanitize_tts_text

logger = logging.getLogger(__name__)


_MIXER_LOCK = threading.Lock()


def _default_mixer_init() -> None:
    with _MIXER_LOCK:
        if not pygame.mixer.get_init():
            pygame.mixer.init()


def _play_audio_blocking(path: Path, volume: float) -> None:
    if not path.exists():
        return
    _default_mixer_init()
    snd = pygame.mixer.Sound(str(path))
    snd.set_volume(max(0.0, min(1.0, volume)))
    channel = snd.play()
    if channel is None:
        return
    while channel.get_busy():
        pygame.time.wait(30)


def _play_music_blocking(path: Path, volume: float) -> None:
    if not path.exists():
        return
    _default_mixer_init()
    pygame.mixer.music.load(str(path))
    pygame.mixer.music.set_volume(max(0.0, min(1.0, volume)))
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        pygame.time.wait(30)
    pygame.mixer.music.unload()


class MediaQueue:
    """Sequential donation SFX + TTS queue using pygame.mixer.init() only."""

    def __init__(
        self,
        bus: EventBus,
        sfx_volume: float = 0.75,
        tts_volume: float = 0.85,
        sfx_enabled: bool = True,
        tts_enabled: bool = True,
        tts_voice: str = "auto",
        tts_rate: str = "+0%",
        tts_pitch: str = "+0Hz",
        mixer_init: Optional[Callable[[], Any]] = None,
        sfx_player: Optional[Callable[[Path, float], Awaitable[None]]] = None,
        tts_synth: Optional[Callable[..., Awaitable[Optional[Path]]]] = None,
        tts_player: Optional[Callable[[Path, float], Awaitable[None]]] = None,
        post_sfx_pause: float = 0.5,
        post_tts_hold: float = 1.5,
    ) -> None:
        self.bus = bus
        self.sfx_volume = sfx_volume
        self.tts_volume = tts_volume
        self.sfx_enabled = sfx_enabled
        self.tts_enabled = tts_enabled
        self.tts_voice = tts_voice
        self.tts_rate = tts_rate
        self.tts_pitch = tts_pitch
        self._post_sfx_pause = post_sfx_pause
        self._post_tts_hold = post_tts_hold

        init_fn = mixer_init or _default_mixer_init
        try:
            init_fn()
        except Exception as exc:
            logger.warning("pygame.mixer.init failed (%s); audio disabled.", exc)

        self._tts = TTSGenerator()
        self._sfx_player = sfx_player or (lambda p, v: asyncio.to_thread(_play_audio_blocking, p, v))
        self._tts_synth = tts_synth
        self._tts_player = tts_player or (lambda p, v: asyncio.to_thread(_play_music_blocking, p, v))

        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._worker_task: Optional[asyncio.Task[None]] = None

        self.bus.subscribe("donation.accepted", self.enqueue)
        self.bus.subscribe("sfx.play", self._on_sfx_play)

    async def start(self) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._worker_task is not None:
            self._worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker_task
            self._worker_task = None

    async def join(self) -> None:
        await self._queue.join()

    async def enqueue(self, payload: dict[str, Any]) -> None:
        item = dict(payload)
        item.setdefault("id", uuid.uuid4().hex[:10])
        await self._queue.put(item)

    async def _on_sfx_play(self, payload: dict[str, Any]) -> None:
        if not self.sfx_enabled:
            return
        name = str(payload.get("file", "")).strip()
        if not name:
            return
        sfx_path = resource_path(f"overlay/web/assets/sfx/{name}")
        try:
            await self._sfx_player(sfx_path, self.sfx_volume)
        except Exception as exc:
            logger.debug("SFX playback failed for %s: %s", name, exc)

    async def test_tts(self, text: str = "Testing StreamSim text to speech audio.") -> bool:
        tts_path: Optional[Path] = None
        try:
            tts_path = await self._tts.synthesize(
                text,
                voice_style="male_energetic",
                rate=self.tts_rate,
                pitch=self.tts_pitch,
                voice_override=self.tts_voice,
            )
            if tts_path is None:
                return False
            await self._tts_player(tts_path, self.tts_volume)
            return True
        except Exception as exc:
            logger.debug("Test TTS failed: %s", exc)
            return False
        finally:
            if tts_path is not None and tts_path.exists():
                try:
                    tts_path.unlink()
                except OSError:
                    pass

    @staticmethod
    def _sfx_for_tier(tier: str) -> Path:
        mapping = {
            "tier1": "coin_ding.wav",
            "tier2": "hype_horn.wav",
            "tier3": "mega_whale.wav",
        }
        filename = mapping.get(tier, "coin_ding.wav")
        return resource_path(f"overlay/web/assets/sfx/{filename}")

    async def _worker(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                await self._process_item(item)
            except Exception:
                logger.exception("MediaQueue failed processing donation %r", item.get("id"))
            finally:
                self._queue.task_done()

    async def _process_item(self, item: dict[str, Any]) -> None:
        dono_id = item["id"]
        tier = str(item.get("tier", "tier1"))
        show_payload = {
            "id": dono_id,
            "user": item.get("user", "Anonymous"),
            "amount": float(item.get("amount", 5.0)),
            "tier": tier,
            "text": item.get("text", ""),
            "gif_url": item.get("gif_url", "/assets/gifs/tier1_clap.webp"),
        }
        await self.bus.publish("ws.broadcast", {"type": "donation_show", "payload": show_payload})

        # 1. Play tier alert SFX
        if self.sfx_enabled:
            try:
                await self._sfx_player(self._sfx_for_tier(tier), self.sfx_volume)
            except Exception as exc:
                logger.debug("Donation SFX error: %s", exc)

        await asyncio.sleep(self._post_sfx_pause)

        # 2. Synthesize & play edge-tts (with 6s timeout + immediate temp cleanup)
        if self.tts_enabled:
            tts_path: Optional[Path] = None
            raw_text = str(item.get("text", ""))
            spoken_clean = sanitize_tts_text(raw_text)
            try:
                if self._tts_synth is None:
                    tts_path = await self._tts.synthesize(
                        raw_text,
                        str(item.get("voice_style", "male_energetic")),
                        rate=self.tts_rate,
                        pitch=self.tts_pitch,
                        voice_override=self.tts_voice,
                    )
                else:
                    tts_path = await self._tts_synth(
                        spoken_clean,
                        str(item.get("voice_style", "male_energetic")),
                    )
                if tts_path is not None:
                    if spoken_clean:
                        await self.bus.publish("tts.spoken", {"text": spoken_clean, "ts": time.monotonic()})
                    await self._tts_player(tts_path, self.tts_volume)
            except Exception as exc:
                logger.debug("Donation TTS playback error: %s", exc)
            finally:
                if tts_path is not None and tts_path.exists():
                    try:
                        tts_path.unlink()
                    except OSError:
                        pass

        await asyncio.sleep(self._post_tts_hold)
        await self.bus.publish("ws.broadcast", {"type": "donation_hide", "payload": {"id": dono_id}})
