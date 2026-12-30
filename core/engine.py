from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from typing import Any, Optional

from ai.client import LLMClient, is_local_api_url
from ai.prompts import build_system_prompt, build_user_context
from ai.schemas import LLMResponse
from ai.stt import SpeechToText, build_stt_initial_prompt
from capture.audio import AudioCapturer
from capture.screen import ScreenCapturer, resolve_capture_size
from config import AppConfig
from core.cast import CHAT_PALETTE_COLORS, CastManager
from core.demo_mode import DemoSimulator
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.progression import DEFAULT_VIEWER_CEILING, ProgressionManager
from core.state import BASELINE_HYPE, StreamState
from core.usernames import get_username_pool

logger = logging.getLogger(__name__)

_AMBIENT_EMOTES = ("catJAM", "pepeJAM", "Clap", "modCheck", "monkaS", "KEKW")
_AMBIENT_COLORS = CHAT_PALETTE_COLORS


class StreamEngine:
    """Thin orchestrator connecting capture, memory, LLM API, features, and pacing."""

    def __init__(
        self,
        config: AppConfig,
        state: StreamState,
        cast: CastManager,
        memory: StreamMemory,
        registry: FeatureRegistry,
        bus: EventBus,
        client: Optional[LLMClient] = None,
        stt: Optional[SpeechToText] = None,
        screen: Optional[ScreenCapturer] = None,
        audio: Optional[AudioCapturer] = None,
        progression: Optional[ProgressionManager] = None,
    ) -> None:
        self.config = config
        self.state = state
        self.cast = cast
        self.memory = memory
        self.registry = registry
        self.bus = bus
        self.client = client or LLMClient(
            base_url=config.api_base_url,
            api_key=config.api_key,
            model=config.model,
            embedding_model=config.embedding_model,
            cooldown_sec=config.api_cooldown_sec,
            timeout_sec=config.llm_timeout_sec,
            temperature=config.llm_temperature,
            max_tokens=config.llm_max_tokens,
            vision_detail=config.vision_detail,
        )
        self.stt = stt or SpeechToText(
            base_url=config.api_base_url,
            api_key=config.api_key,
            stt_model=config.stt_model,
            stt_mode=config.stt_mode,
            stt_base_url=config.stt_base_url,
            stt_api_key=config.stt_api_key,
            stt_language=config.stt_language,
            local_whisper_model=config.local_whisper_model,
        )
        self.screen = screen
        self.audio = audio
        self.progression = progression
        self.system_prompt = build_system_prompt(
            self.registry,
            custom_instructions=config.custom_instructions,
            chat_language=config.chat_language,
            streamer_name=config.streamer_name,
            streamer_bio=config.streamer_bio,
            prompt_overrides=config.prompt_overrides,
        )
        self.demo = DemoSimulator(self)

        self._loop_task: Optional[asyncio.Task[None]] = None
        self._tick_task: Optional[asyncio.Task[None]] = None
        self._speech_queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=4)
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None
        self._tick_counter: int = 0
        self._last_activity_at: float = time.monotonic()
        self.quiet_ambient_sec: float = 18.0

    def apply_config(self, cfg: AppConfig) -> None:
        """Hot-reload AI provider, STT, feature, and capture settings when config changes."""
        self.config = cfg
        self.state.demo_mode = cfg.demo_mode
        if self.screen is not None:
            self.screen.diff_threshold = cfg.frame_diff_threshold
            self.screen.target_size = resolve_capture_size(cfg.capture_resolution)
            self.screen.jpeg_quality = cfg.capture_jpeg_quality
            self.screen.reset_diff_cache()
        if self.audio is not None:
            self.audio.vad_threshold = cfg.vad_threshold
            self.audio.adaptive_vad = cfg.vad_adaptive
            self.audio.silence_sec = cfg.vad_silence_sec
            self.audio.restart_if_needed(cfg.mic_device)
        dono_feat = self.registry.get("donation")
        if dono_feat is not None and hasattr(dono_feat, "cooldown_sec"):
            dono_feat.cooldown_sec = cfg.donation_cooldown_sec
        self.system_prompt = build_system_prompt(
            self.registry,
            custom_instructions=cfg.custom_instructions,
            chat_language=cfg.chat_language,
            streamer_name=cfg.streamer_name,
            streamer_bio=cfg.streamer_bio,
            prompt_overrides=cfg.prompt_overrides,
        )
        self.client = LLMClient(
            base_url=cfg.api_base_url,
            api_key=cfg.api_key,
            model=cfg.model,
            embedding_model=cfg.embedding_model,
            cooldown_sec=cfg.api_cooldown_sec,
            timeout_sec=cfg.llm_timeout_sec,
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
            vision_detail=cfg.vision_detail,
        )
        prev_local_model = self.stt._local_model if getattr(self.stt, "local_whisper_model", "") == cfg.local_whisper_model else None
        prev_log = list(getattr(self.stt, "activity_log", []))
        self.stt = SpeechToText(
            base_url=cfg.api_base_url,
            api_key=cfg.api_key,
            stt_model=cfg.stt_model,
            stt_mode=cfg.stt_mode,
            stt_base_url=cfg.stt_base_url,
            stt_api_key=cfg.stt_api_key,
            stt_language=cfg.stt_language,
            local_whisper_model=cfg.local_whisper_model,
            local_model=prev_local_model,
        )
        if hasattr(self.stt, "activity_log"):
            self.stt.activity_log.extend(prev_log)

    async def start(self) -> None:
        if self.state.is_live:
            return
        self._event_loop = asyncio.get_running_loop()
        self.state.is_live = True
        self.state.demo_mode = self.config.demo_mode
        self.state.session_started_at = time.time()
        self.state.peak_viewers = self.state.viewers
        self.state.focus_refresh_pending = False
        self.state.focus_refresh_used_in_static_streak = False
        if self.progression is not None:
            self.progression.on_stream_start(starting_viewers=self.state.viewers)
            await self.bus.publish("ws.broadcast", {"type": "progression_update", "payload": self.progression.to_payload()})

        if not self.config.demo_mode and self.audio is not None:
            self.audio.on_utterance = self._on_audio_utterance_threadsafe
            self.audio.muted = self.state.mic_muted
            try:
                self.audio.start()
            except Exception as exc:
                logger.warning("Audio capture start failed: %s", exc)

        self._loop_task = asyncio.create_task(self._main_loop())
        self._tick_task = asyncio.create_task(self._feature_tick_loop())
        await self.bus.publish("ws.broadcast", {"type": "state_update", "payload": self.state.to_ws_payload()})

    async def stop(self) -> Optional[dict[str, Any]]:
        self.state.is_live = False
        self.state.session_started_at = None
        self.state.focus_refresh_pending = False
        self.state.focus_refresh_used_in_static_streak = False
        for task in (self._loop_task, self._tick_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._loop_task = None
        self._tick_task = None
        if self.audio is not None:
            self.audio.stop()
        while not self._speech_queue.empty():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._speech_queue.get_nowait()
        self.cast.save()
        self.memory.save()
        recap = None
        if self.progression is not None:
            recap = self.progression.on_stream_stop()
            await self.bus.publish("ws.broadcast", {"type": "progression_update", "payload": self.progression.to_payload()})
        await self.bus.publish("ws.broadcast", {"type": "state_update", "payload": self.state.to_ws_payload()})
        return recap

    def _on_audio_utterance_threadsafe(self, audio_arr: Any) -> None:
        if self._event_loop is None or self._event_loop.is_closed():
            return
        with contextlib.suppress(asyncio.QueueFull):
            self._event_loop.call_soon_threadsafe(self._speech_queue.put_nowait, audio_arr)

    async def _feature_tick_loop(self) -> None:
        while self.state.is_live:
            await asyncio.sleep(1.0)
            self._tick_counter += 1
            await self.registry.tick_all(self.state, self.bus)
            # Gentle natural hype decay toward baseline every 6 seconds
            if self._tick_counter % 6 == 0 and self.state.hype != BASELINE_HYPE:
                step = -1 if self.state.hype > BASELINE_HYPE else 1
                self.state.adjust_hype(step)
                await self.bus.publish(
                    "ws.broadcast",
                    {"type": "state_update", "payload": self.state.to_ws_payload()},
                )
            if self.progression is not None and self._tick_counter % 60 == 0:
                self.progression.record_live_minute()
                await self.bus.publish("ws.broadcast", {"type": "progression_update", "payload": self.progression.to_payload()})

    async def _run_live_tick(self) -> float:
        """Execute one live capture/speech/LLM tick; returns seconds to sleep before next check."""
        if not self.client.can_call():
            return 0.5

        # Dequeue and transcribe pending speech only after API cooldown has elapsed
        speech_text = ""
        wav_bytes: Optional[bytes] = None
        stt_prompt = build_stt_initial_prompt(
            category=self.state.stream_context.category,
            topic=self.state.stream_context.topic,
            streamer_name=self.config.streamer_name,
        )
        while not self._speech_queue.empty() and not (speech_text or wav_bytes):
            audio_arr = self._speech_queue.get_nowait()
            speech_text, wav_bytes = await self.stt.transcribe_or_wav(audio_arr, initial_prompt=stt_prompt)
            if speech_text:
                self.state.add_speech(speech_text)
            elif wav_bytes is not None:
                self.state.add_speech("[voice clip attached]")

        has_voice = bool(speech_text or wav_bytes)
        force_focus_refresh = bool(
            self.state.focus_refresh_pending and not self.state.focus_refresh_used_in_static_streak
        )
        self.state.focus_refresh_pending = False

        jpeg_bytes = None
        skipped = False
        if self.screen is not None:
            jpeg_bytes, skipped = await asyncio.to_thread(
                self.screen.capture_if_changed,
                self.config.monitor_index,
                force_focus_refresh,
            )
            if force_focus_refresh:
                self.state.focus_refresh_pending = False
                self.state.focus_refresh_used_in_static_streak = True
            elif not skipped:
                self.state.focus_refresh_used_in_static_streak = False
                self.state.focus_refresh_pending = False

        if skipped and not has_voice:
            await self.maybe_emit_quiet_ambient()
            return 1.0

        query_emb = None
        if self.config.embedding_model:
            q_text = speech_text or f"{self.state.stream_context.category} {self.state.stream_context.topic}"
            query_emb = await self.client.embed(q_text)

        user_ctx = build_user_context(
            state=self.state,
            cast=self.cast,
            memory=self.memory,
            registry=self.registry,
            query=speech_text,
            query_embedding=query_emb,
            include_streamers=self.config.include_streamers,
            screen_unchanged=skipped,
            fresh_speech=speech_text,
            has_fresh_voice=has_voice,
        )
        await self.bus.publish("llm.inflight", {"active": True})
        try:
            resp = await self.client.analyze(
                self.system_prompt,
                user_ctx,
                jpeg_bytes=jpeg_bytes,
                wav_bytes=wav_bytes,
            )
        finally:
            await self.bus.publish("llm.inflight", {"active": False})
        await self.apply_llm_response(
            resp,
            retrieved_memories=user_ctx.get("long_term_memories", []),
            frame_diff_skipped=skipped,
        )
        return 0.0

    def _should_run_demo(self) -> bool:
        if self.config.demo_mode:
            return True
        if self.config.api_key.strip():
            return False
        return not is_local_api_url(self.config.api_base_url)

    async def _main_loop(self) -> None:
        while self.state.is_live:
            try:
                if self._should_run_demo():
                    await self.demo.run_one_tick()
                    await asyncio.sleep(4.5)
                    continue

                sleep_sec = await self._run_live_tick()
                if sleep_sec > 0:
                    await asyncio.sleep(sleep_sec)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("StreamEngine loop error")
                await asyncio.sleep(2.0)

    async def maybe_emit_quiet_ambient(self, force: bool = False) -> bool:
        """Keep chat softly alive during extended quiet periods without making LLM API calls."""
        now = time.monotonic()
        if not force and (now - self._last_activity_at) < self.quiet_ambient_sec:
            return False
        self._last_activity_at = now
        user = get_username_pool().sample_one(include_streamers=self.config.include_streamers)
        msg = {
            "user": user,
            "tier": "newcomer",
            "badges": [],
            "color": random.choice(_AMBIENT_COLORS),
            "text": random.choice(_AMBIENT_EMOTES),
            "is_echo": True,
        }
        await self.bus.publish("chat.queued", {"messages": [msg], "hype": self.state.hype})
        return True

    async def apply_llm_response(
        self,
        resp: LLMResponse,
        retrieved_memories: list[dict[str, Any]],
        frame_diff_skipped: bool = False,
    ) -> None:
        self._last_activity_at = time.monotonic()
        if resp.scene_summary:
            self.state.add_scene(resp.scene_summary)

        if resp.hype_delta:
            self.state.adjust_hype(resp.hype_delta, sensitivity=self.config.hype_sensitivity)

        prev_category = self.state.stream_context.category.strip().casefold()
        category_changed = False
        if resp.stream_context_update.should_update:
            upd = resp.stream_context_update
            if upd.category:
                new_category = upd.category.strip().casefold()
                if new_category and new_category != prev_category:
                    category_changed = True
                self.state.stream_context.category = upd.category
            if upd.topic:
                self.state.stream_context.topic = upd.topic
            self.state.stream_context.vibe = upd.vibe

        prev_focus = self.state.visual_focus.strip()
        next_focus = (resp.next_focus or "").strip()
        if category_changed:
            self.state.focus_refresh_used_in_static_streak = False
            self.state.focus_refresh_pending = False
            self.state.visual_focus = ""
        if next_focus:
            self.state.visual_focus = next_focus
            if next_focus != prev_focus and not self.state.focus_refresh_used_in_static_streak:
                self.state.focus_refresh_pending = True

        # Process streamer reply -> viewer personal_notes + promotions
        for iu in resp.interaction_updates:
            if not iu.user.strip():
                continue
            self.cast.record_interaction(
                iu.user,
                viewer_note=iu.viewer_note,
                loyalty_boost=iu.loyalty_boost,
            )
            self.state.resolve_thread(iu.user)
            if iu.also_save_global_memory and iu.global_summary.strip():
                emb = await self.client.embed(iu.global_summary) if self.config.embedding_model else None
                self.memory.add_memory(
                    summary=iu.global_summary,
                    tags=iu.global_tags,
                    importance=iu.importance,
                    embedding=emb,
                )

        if resp.memorable_moment.should_save and resp.memorable_moment.summary.strip():
            mm = resp.memorable_moment
            emb = await self.client.embed(mm.summary) if self.config.embedding_model else None
            self.memory.add_memory(summary=mm.summary, tags=mm.tags, importance=mm.importance, embedding=emb)

        queued_msgs: list[dict[str, Any]] = []
        for m in resp.messages:
            if not m.user.strip() or self.state.is_duplicate_message(m.user, m.text):
                continue
            profile = self.cast.upsert_from_message(
                m.user,
                archetype=m.archetype,
                color=m.color,
                badges=m.badges,
            )
            if m.opens_thread:
                self.state.add_pending_thread(m.user, m.text)
            msg_dict = {
                "user": profile.username,
                "tier": profile.tier.value,
                "badges": profile.badges,
                "color": profile.color,
                "text": m.text,
                "is_echo": False,
            }
            self.state.add_message(msg_dict)
            queued_msgs.append(msg_dict)

        # Flush promotions from both interaction_updates and messages before rank/drift
        self._flush_cast_promotions()

        # Organic viewer count drift scaled by hype & channel rank perks
        ceiling = DEFAULT_VIEWER_CEILING
        growth_bonus = 0
        if self.progression is not None:
            rank = self.progression.channel_rank()
            ceiling = int(rank.get("viewer_ceiling", DEFAULT_VIEWER_CEILING))
            growth_bonus = int(rank.get("growth_bonus", 0))
            self.progression.record_hype(self.state.hype)

        top_drift = (4 if self.state.hype > 60 else 2) + growth_bonus
        self.state.viewers = max(25, min(ceiling, self.state.viewers + random.randint(-2, top_drift)))
        if self.state.viewers > self.state.peak_viewers:
            self.state.peak_viewers = self.state.viewers
        if self.progression is not None:
            self.progression.update_peak_viewers(self.state.viewers)

        if queued_msgs:
            await self.bus.publish("chat.queued", {"messages": queued_msgs, "hype": self.state.hype})

        dispatched = await self.registry.dispatch(resp.events, self.state, self.bus)
        # Flush any promotions triggered during feature dispatch (e.g. donations)
        self._flush_cast_promotions()
        await asyncio.to_thread(self.cast.save)
        if resp.memorable_moment.should_save or any(u.also_save_global_memory for u in resp.interaction_updates):
            await asyncio.to_thread(self.memory.save)
        await self.bus.publish("ws.broadcast", {"type": "state_update", "payload": self.state.to_ws_payload()})
        if self.progression is not None:
            await self.bus.publish("ws.broadcast", {"type": "progression_update", "payload": self.progression.to_payload()})

        if self.config.debug_mode:
            await self.bus.publish(
                "ws.broadcast",
                {
                    "type": "debug_event",
                    "payload": {
                        "scene_summary": resp.scene_summary,
                        "visual_focus": self.state.visual_focus,
                        "dispatched_events": dispatched,
                        "retrieved_memories": retrieved_memories,
                        "promoted_viewers": list(self.cast.promoted_recent[-5:]),
                        "raw_json": self.client.last_raw_json,
                        "frame_diff_skipped": frame_diff_skipped,
                        "llm_error": getattr(self.client, "last_error", ""),
                        "llm_timed_out": bool(getattr(self.client, "last_timed_out", False)),
                    },
                },
            )

    def _flush_cast_promotions(self) -> None:
        promotions = self.cast.drain_promotions()
        if self.progression is None:
            return
        for uname, _old_tier, new_tier in promotions:
            self.progression.record_promotion(new_tier, username=uname)
