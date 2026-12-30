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
from ai.turn_detector import TurnDetector
from ai.turn_models import TurnModelManager, find_cached_smart_turn_model
from capture.audio import AudioCapturer
from capture.privacy_guard import is_window_blocked
from capture.screen import ScreenCapturer, resolve_capture_size
from capture.system_audio import SystemAudioMonitor
from capture.window_info import get_active_window_info
from config import AppConfig
from core.cast import CHAT_PALETTE_COLORS, CastManager, sanitize_username
from core.chat_effects import ChatpopGate, build_greeting_wave
from core.content_filter import contains_unsafe_content
from core.echo_guard import TTSEchoGuard
from core.demo_mode import DemoSimulator
from core.voice_triggers import match_voice_trigger
from core.event_bus import EventBus
from core.features.registry import FeatureRegistry
from core.memory import StreamMemory
from core.progression import DEFAULT_VIEWER_CEILING, ProgressionManager
from core.sincerity import detect_sincerity_mode
from core.state import BASELINE_HYPE, DEFAULT_STARTING_VIEWERS, MAX_CONSECUTIVE_SKIPS, StreamState
from core.usernames import get_username_pool

logger = logging.getLogger(__name__)

_AMBIENT_EMOTES = ("catJAM", "pepeJAM", "Clap", "modCheck", "monkaS", "KEKW")
_AMBIENT_COLORS = CHAT_PALETTE_COLORS
_BROWSER_PROCESSES = frozenset(
    {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "browser.exe"}
)


def _format_window_label(win: Optional[dict[str, str]]) -> str:
    if not win:
        return "none"
    proc = str(win.get("process", "")).strip()
    title = str(win.get("title", "")).strip()
    if proc and title:
        return f"{proc} ({title[:40]})"
    return proc or title or "none"


def _clip_log(text: str, max_len: int = 80) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3].rstrip() + "..."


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
        active_window_provider: Optional[Any] = None,
        system_audio: Optional[SystemAudioMonitor] = None,
        turn_model_mgr: Optional[TurnModelManager] = None,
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
        self._active_window_provider = active_window_provider or get_active_window_info
        self.system_audio = system_audio
        self.system_prompt = build_system_prompt(
            self.registry,
            custom_instructions=config.custom_instructions,
            chat_language=config.chat_language,
            streamer_name=config.streamer_name,
            streamer_bio=config.streamer_bio,
            prompt_overrides=config.prompt_overrides,
            family_friendly=config.family_friendly,
            has_camera=config.has_camera,
        )
        self.demo = DemoSimulator(self)

        self._loop_task: Optional[asyncio.Task[None]] = None
        self._tick_task: Optional[asyncio.Task[None]] = None
        self._preload_task: Optional[asyncio.Task[None]] = None
        self._speech_queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=4)
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None
        self._tick_counter: int = 0
        self._llm_tick_counter: int = 0
        self._last_activity_at: float = time.monotonic()
        self._last_llm_at: float = time.monotonic()
        self._last_skip_log_at: float = 0.0
        self.quiet_ambient_sec: float = 18.0
        self._primary_activity_process: str = ""
        self.echo_guard = TTSEchoGuard(bus=bus)
        self.turn_model_mgr = turn_model_mgr
        cached_turn_path = (
            turn_model_mgr.model_path()
            if turn_model_mgr is not None
            else find_cached_smart_turn_model()
        )
        self.turn_detector = TurnDetector(
            onnx_model_path=cached_turn_path,
            threshold=config.smart_turn_threshold,
            enabled=config.smart_turn_enabled,
        )
        self.chatpop_gate = ChatpopGate(cooldown_sec=30.0)
        self.chatpop_delay_sec: float = 0.4
        self._pending_speech_frag: str = ""
        self._pending_speech_at: float = 0.0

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
        if self.system_audio is not None and self.state.is_live:
            if cfg.system_audio_enabled:
                self.system_audio.start()
            else:
                self.system_audio.stop()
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
            family_friendly=cfg.family_friendly,
            has_camera=cfg.has_camera,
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
        self.reload_turn_detector()

    def reload_turn_detector(self, model_path: Optional[Any] = None) -> dict[str, Any]:
        """Reload Smart Turn v3 ONNX session (or heuristic fallback) from config/cache."""
        resolved = model_path
        if resolved is None:
            resolved = (
                self.turn_model_mgr.model_path()
                if self.turn_model_mgr is not None
                else find_cached_smart_turn_model()
            )
        self.turn_detector.reload(
            onnx_model_path=resolved,
            enabled=self.config.smart_turn_enabled,
            threshold=self.config.smart_turn_threshold,
        )
        if self.audio is not None and not self.config.demo_mode:
            self.audio.turn_endpoint_checker = self.turn_detector.is_audio_turn_complete
        return self.turn_detector.status_dict()

    async def start(self) -> None:
        if self.state.is_live:
            return
        self._event_loop = asyncio.get_running_loop()
        self.state.is_live = True
        self.state.demo_mode = self.config.demo_mode
        self.state.session_started_at = time.time()
        if self.state.viewers <= 0:
            self.state.viewers = DEFAULT_STARTING_VIEWERS
        self.state.peak_viewers = self.state.viewers
        self.state.consecutive_skips = 0
        self.state.session_timeline.clear()
        self._pending_speech_frag = ""
        self._pending_speech_at = 0.0
        self._last_llm_at = time.monotonic()
        if self.audio is not None and hasattr(self.audio, "reset_voice_baseline"):
            self.audio.reset_voice_baseline()
        if self.progression is not None:
            self.progression.on_stream_start(starting_viewers=self.state.viewers)
            await self.bus.publish("ws.broadcast", {"type": "progression_update", "payload": self.progression.to_payload()})

        if not self.config.demo_mode and self.audio is not None:
            self.audio.on_utterance = self._on_audio_utterance_threadsafe
            self.audio.on_speech_start = self._on_speech_start_threadsafe
            self.audio.turn_endpoint_checker = self.turn_detector.is_audio_turn_complete
            self.audio.muted = self.state.mic_muted
            try:
                if hasattr(self.audio, "enter_live_mode"):
                    self.audio.enter_live_mode()
                else:
                    self.audio.start()
            except Exception as exc:
                logger.warning("Audio capture start failed: %s", exc)

        if not self.config.demo_mode and self.config.stt_mode in ("auto", "local"):
            self._preload_task = asyncio.create_task(self._preload_stt_model())

        if self.config.system_audio_enabled and self.system_audio is not None:
            self.system_audio.start()

        self._loop_task = asyncio.create_task(self._main_loop())
        self._tick_task = asyncio.create_task(self._feature_tick_loop())
        await self.bus.publish("ws.broadcast", {"type": "state_update", "payload": self.state.to_ws_payload()})
        wave = build_greeting_wave(
            self.cast,
            language=self.config.chat_language,
            include_streamers=self.config.include_streamers,
        )
        if wave:
            await self.bus.publish("chat.queued", {"messages": wave, "hype": self.state.hype})

    async def stop(self) -> Optional[dict[str, Any]]:
        self.state.is_live = False
        self.state.session_started_at = None
        self.state.consecutive_skips = 0
        self.state.session_timeline.clear()
        self._pending_speech_frag = ""
        self._pending_speech_at = 0.0
        self._last_llm_at = time.monotonic()
        if self.audio is not None and hasattr(self.audio, "reset_voice_baseline"):
            self.audio.reset_voice_baseline()
        for task in (self._loop_task, self._tick_task, self._preload_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._loop_task = None
        self._tick_task = None
        self._preload_task = None
        if self.audio is not None:
            self.audio.stop()
        if self.system_audio is not None:
            self.system_audio.stop()
        while not self._speech_queue.empty():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._speech_queue.get_nowait()
        self.cast.save()
        self.memory.save()
        recap = None
        if self.progression is not None:
            recap = self.progression.on_stream_stop()
            await self.bus.publish("ws.broadcast", {"type": "progression_update", "payload": self.progression.to_payload()})
        self.state.viewers = 0
        await self.bus.publish("ws.broadcast", {"type": "state_update", "payload": self.state.to_ws_payload()})
        return recap

    async def _preload_stt_model(self) -> None:
        if not hasattr(self.stt, "preload_local_model"):
            return
        if self.config.stt_mode == "auto" and self.config.stt_base_url.strip():
            return

        async def _emit(st: dict[str, Any]) -> None:
            await self.bus.publish("ws.broadcast", {"type": "stt_status", "payload": st})

        await self.stt.preload_local_model(on_status=_emit)

    def _enqueue_speech_on_loop(self, item: Any) -> None:
        while self._speech_queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self._speech_queue.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            self._speech_queue.put_nowait(item)

    def _on_audio_utterance_threadsafe(self, audio_arr: Any) -> None:
        if self._event_loop is None or self._event_loop.is_closed():
            return
        vol = getattr(self.audio, "last_utterance_volume", "normal") if self.audio is not None else "normal"
        with contextlib.suppress(RuntimeError):
            self._event_loop.call_soon_threadsafe(self._enqueue_speech_on_loop, (audio_arr, vol))

    def _on_speech_start_threadsafe(self) -> None:
        if self._event_loop is None or self._event_loop.is_closed():
            return
        with contextlib.suppress(RuntimeError):
            self._event_loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self.bus.publish("pacer.cancel_pending", {}))
            )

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
        voice_volume = getattr(self.audio, "last_utterance_volume", "normal") if self.audio is not None else "normal"
        while not self._speech_queue.empty() and not (speech_text or wav_bytes):
            queued_item = self._speech_queue.get_nowait()
            if isinstance(queued_item, tuple) and len(queued_item) == 2:
                audio_arr, voice_volume = queued_item
            else:
                audio_arr = queued_item
            speech_text, wav_bytes = await self.stt.transcribe_or_wav(audio_arr, initial_prompt=stt_prompt)
            if speech_text and self.echo_guard.is_self_echo(speech_text):
                logger.debug("Suppressed TTS self-echo transcript: %r", speech_text)
                speech_text = ""
                continue
            if speech_text:
                if self._pending_speech_frag:
                    speech_text = f"{self._pending_speech_frag} {speech_text}".strip()
                    self._pending_speech_frag = ""
                    self._pending_speech_at = 0.0
            elif wav_bytes is not None:
                self.state.add_speech("[voice clip attached]")

        turn_mode = self.turn_detector.status_dict().get("mode", "heuristic")
        if (
            speech_text
            and turn_mode != "onnx"
            and self._speech_queue.empty()
            and not self.turn_detector.is_text_turn_complete(speech_text, silence_sec=self.config.vad_silence_sec)
        ):
            self._pending_speech_frag = speech_text
            self._pending_speech_at = time.monotonic()
            return 0.45

        if not speech_text and self._pending_speech_frag and (time.monotonic() - self._pending_speech_at) >= 1.2:
            speech_text = self._pending_speech_frag
            self._pending_speech_frag = ""
            self._pending_speech_at = 0.0

        if speech_text:
            self.state.add_speech(speech_text)

        has_voice = bool(speech_text or wav_bytes)

        if speech_text:
            trig = match_voice_trigger(
                speech_text,
                cast=self.cast,
                language=self.config.chat_language,
                include_streamers=self.config.include_streamers,
            )
            if trig is not None:
                if trig.pause_chat is not None:
                    self.state.set_chat_paused(trig.pause_chat)
                    await self.bus.publish("ws.broadcast", {"type": "state_update", "payload": self.state.to_ws_payload()})
                if trig.messages:
                    for m in trig.messages:
                        self.state.add_message(m)
                    await self.bus.publish("chat.queued", {"messages": trig.messages, "hype": self.state.hype})
                self._last_activity_at = time.monotonic()
                if trig.skip_llm:
                    return 0.0

        # Check active foreground window BEFORE static-screen skip so Alt-Tab / app switches trigger capture
        prev_window = self.state.active_window
        active_window = None
        if self._active_window_provider is not None:
            active_window = await asyncio.to_thread(self._active_window_provider)
            self.state.active_window = active_window
        window_changed = bool(
            prev_window is not None
            and active_window is not None
            and (
                active_window.get("process") != prev_window.get("process")
                or active_window.get("title") != prev_window.get("title")
            )
        )

        privacy_blocked, privacy_reason = is_window_blocked(
            active_window,
            enabled=self.config.privacy_guard_enabled,
            denylist=self.config.privacy_denylist,
        )

        jpeg_bytes = None
        skipped = False
        if privacy_blocked:
            skipped = True
            active_window = None
        elif self.screen is not None:
            jpeg_bytes, skipped = await asyncio.to_thread(
                self.screen.capture_if_changed,
                self.config.monitor_index,
                window_changed,
            )

        now_mono = time.monotonic()
        heartbeat_due = (
            skipped
            and not privacy_blocked
            and not has_voice
            and not self.state.is_chat_paused()
            and (now_mono - self._last_llm_at) >= self.config.heartbeat_interval_sec
        )

        if skipped and not has_voice and not window_changed and not heartbeat_due:
            if (now_mono - self._last_skip_log_at) >= 15.0:
                self._last_skip_log_at = now_mono
                logger.info(
                    "[TICK] skipped=%s win=%s activity=%s",
                    f"privacy({privacy_reason})" if privacy_blocked else "static",
                    _format_window_label(active_window),
                    "privacy_blocked" if privacy_blocked else (getattr(self.screen, "last_activity", "static") if self.screen else "none"),
                )
            await self.maybe_emit_quiet_ambient()
            return 1.0

        if not has_voice:
            voice_volume = "normal"

        screen_activity = (
            "privacy_blocked"
            if privacy_blocked
            else (getattr(self.screen, "last_activity", "active") if self.screen is not None else "active")
        )
        if window_changed and not privacy_blocked:
            screen_activity = "scene_change"
        can_skip = (not has_voice) and (not heartbeat_due) and (self.state.consecutive_skips < MAX_CONSECUTIVE_SKIPS)

        desktop_audio = "normal"
        if self.config.system_audio_enabled and self.system_audio is not None:
            desktop_audio = self.system_audio.consume_cue()
            if desktop_audio == "spike":
                self.state.adjust_hype(6, sensitivity=self.config.hype_sensitivity)

        query_emb = None
        if self.config.embedding_model and self.memory.entries:
            q_text = speech_text or f"{self.state.stream_context.category} {self.state.stream_context.topic}"
            query_emb = await self.client.embed(q_text)

        sincerity_mode = detect_sincerity_mode(
            speech_text=speech_text,
            recent_speeches=[t for _, t in list(self.state.recent_speeches)[-3:]],
            mood_state=self.state.mood.to_context_dict(),
        )
        self._llm_tick_counter += 1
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
            active_window=active_window,
            voice_volume=voice_volume,
            screen_activity=screen_activity,
            can_skip=can_skip,
            conversational_heartbeat=heartbeat_due,
            desktop_audio=desktop_audio,
            sincerity_mode=sincerity_mode,
            tick_index=self._llm_tick_counter,
            privacy_paused=privacy_blocked,
        )
        dyn_temp = self.state.mood.suggested_temperature(self.config.llm_temperature)
        self.client.temperature = dyn_temp
        trigger_kind = (
            "voice"
            if has_voice
            else ("win_change" if window_changed else ("heartbeat" if heartbeat_due else "screen"))
        )
        logger.info(
            "[TICK] trigger=%s win=%s activity=%s screen_sent=%s speech=%r mood=%s audio=%s",
            trigger_kind,
            _format_window_label(active_window),
            screen_activity,
            bool(jpeg_bytes),
            _clip_log(speech_text, 60) if speech_text else ("<wav>" if wav_bytes else ""),
            self.state.mood.mood_label(),
            desktop_audio,
        )
        self._last_llm_at = time.monotonic()
        await self.bus.publish("llm.inflight", {"active": True})
        chatpop_task: Optional[asyncio.Task[None]] = None
        if (voice_volume in ("loud", "shouting") or desktop_audio == "spike") and self.chatpop_gate.try_acquire():
            async def _emit_chatpop() -> None:
                await asyncio.sleep(max(0.01, float(self.chatpop_delay_sec)))
                msg = self.chatpop_gate.build_message(
                    language=self.config.chat_language,
                    include_streamers=self.config.include_streamers,
                )
                await self.bus.publish("ws.broadcast", {"type": "chat_message", "payload": msg})

            chatpop_task = asyncio.create_task(_emit_chatpop())
        try:
            resp = await self.client.analyze(
                self.system_prompt,
                user_ctx,
                jpeg_bytes=jpeg_bytes,
                wav_bytes=wav_bytes,
            )
        finally:
            if chatpop_task is not None and not chatpop_task.done():
                chatpop_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await chatpop_task
            await self.bus.publish("llm.inflight", {"active": False})
        await self.apply_llm_response(
            resp,
            retrieved_memories=user_ctx.get("long_term_memories", []),
            frame_diff_skipped=skipped,
            voice_volume=voice_volume,
            desktop_audio=desktop_audio,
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
        voice_volume: str = "normal",
        desktop_audio: str = "normal",
    ) -> None:
        if resp.skip:
            self.state.consecutive_skips += 1
            logger.info("[LLM] outcome=skip consecutive=%d", self.state.consecutive_skips)
            await self.maybe_emit_quiet_ambient()
            return

        err_msg = getattr(self.client, "last_error", "") or ""
        lat_ms = float(getattr(self.client, "last_latency_ms", 0.0) or 0.0)
        outcome = "error" if err_msg else ("ok" if resp.messages or resp.scene_summary else "empty")
        logger.info(
            "[LLM] outcome=%s latency=%.0fms scene=%r msgs=%d events=%d hype_delta=%+d%s",
            outcome,
            lat_ms,
            _clip_log(resp.scene_summary, 70),
            len(resp.messages),
            len(resp.events),
            resp.hype_delta,
            f" err={_clip_log(err_msg, 60)}" if err_msg else "",
        )

        self.state.consecutive_skips = 0
        self._last_activity_at = time.monotonic()
        if resp.scene_summary and not frame_diff_skipped:
            self.state.add_scene(resp.scene_summary)

        if resp.hype_delta:
            self.state.adjust_hype(resp.hype_delta, sensitivity=self.config.hype_sensitivity)

        prev_category = self.state.stream_context.category.strip().casefold()
        cur_proc = (
            str((self.state.active_window or {}).get("process", "")).strip().casefold()
        )
        if resp.stream_context_update.should_update:
            upd = resp.stream_context_update
            if upd.category:
                new_category = upd.category.strip().casefold()
                # Sticky primary activity guard: do not downgrade a game/non-browser activity back
                # to "Just Chatting" while the same non-browser process remains focused.
                keep_sticky = (
                    new_category == "just chatting"
                    and prev_category not in ("", "just chatting")
                    and bool(self._primary_activity_process)
                    and self._primary_activity_process not in _BROWSER_PROCESSES
                    and cur_proc == self._primary_activity_process
                )
                if not keep_sticky:
                    self.state.stream_context.category = upd.category
                    if new_category == "just chatting":
                        self._primary_activity_process = ""
                    elif cur_proc:
                        self._primary_activity_process = cur_proc
            if upd.topic:
                self.state.stream_context.topic = upd.topic
            self.state.stream_context.vibe = upd.vibe
            self.state.record_timeline_event(
                self.state.stream_context.category,
                self.state.stream_context.topic,
            )
            logger.info(
                "[CONTEXT] category=%r topic=%r vibe=%r",
                self.state.stream_context.category,
                self.state.stream_context.topic,
                self.state.stream_context.vibe,
            )

        # Process streamer reply -> viewer personal_notes + promotions
        for iu in resp.interaction_updates:
            clean_iu_user = self.cast.resolve_username(iu.user)
            if not clean_iu_user:
                continue
            self.cast.record_interaction(
                clean_iu_user,
                viewer_note=iu.viewer_note,
                loyalty_boost=iu.loyalty_boost,
            )
            self.state.resolve_thread(clean_iu_user)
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
            clean_user = self.cast.resolve_username(m.user)
            if not clean_user or self.state.is_duplicate_message(clean_user, m.text):
                continue
            if self.config.family_friendly and (contains_unsafe_content(m.text) or contains_unsafe_content(clean_user)):
                continue
            profile = self.cast.upsert_from_message(
                clean_user,
                archetype=m.archetype,
                color=m.color,
                badges=m.badges,
                voice_style=None,
            )
            if m.opens_thread:
                self.state.add_pending_thread(clean_user, m.text)
            msg_dict = {
                "user": profile.username,
                "tier": profile.tier.value,
                "badges": profile.badges,
                "color": profile.color,
                "text": m.text,
                "is_echo": False,
            }
            if profile.name_paint:
                msg_dict["name_paint"] = profile.name_paint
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
            self.cast.record_turn_speakers(qm["user"] for qm in queued_msgs)
            for qm in queued_msgs:
                logger.info("[CHAT] [%s] %s: %s", qm["tier"], qm["user"], qm["text"])
            await self.bus.publish("chat.queued", {"messages": queued_msgs, "hype": self.state.hype})

        events_to_dispatch = resp.events
        if self.config.family_friendly and events_to_dispatch:
            events_to_dispatch = self._filter_safe_events(events_to_dispatch)

        has_dono = any(isinstance(ev, dict) and ev.get("type") == "donation" for ev in events_to_dispatch)
        self.state.mood.on_tick(
            hype_delta=resp.hype_delta,
            voice_volume=voice_volume,
            desktop_audio=desktop_audio,
            has_donation=has_dono,
            message_count=len(queued_msgs),
        )

        dispatched = await self.registry.dispatch(events_to_dispatch, self.state, self.bus)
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

    @staticmethod
    def _filter_safe_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        safe: list[dict[str, Any]] = []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            ev_type = str(ev.get("type", "")).strip().lower()
            if ev_type == "donation":
                if contains_unsafe_content(str(ev.get("text", ""))) or contains_unsafe_content(str(ev.get("user", ""))):
                    continue
            elif ev_type == "challenge":
                if contains_unsafe_content(str(ev.get("title", ""))) or contains_unsafe_content(str(ev.get("description", ""))):
                    continue
            elif ev_type == "echo_burst":
                tokens = [str(t) for t in ev.get("tokens", []) if not contains_unsafe_content(str(t))]
                if not tokens:
                    continue
                ev = {**ev, "tokens": tokens}
            safe.append(ev)
        return safe

    def _flush_cast_promotions(self) -> None:
        promotions = self.cast.drain_promotions()
        if self.progression is None:
            return
        for uname, _old_tier, new_tier in promotions:
            self.progression.record_promotion(new_tier, username=uname)
