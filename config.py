from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from capture.privacy_guard import DEFAULT_PRIVACY_DENYLIST

logger = logging.getLogger(__name__)

APP_VERSION = "1.3.0"
DEFAULT_API_BASE_URL = "https://api.openai.com/v1"
DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 8765
DEFAULT_CAPTURE_RESOLUTION = "1280x720"
DEFAULT_CAPTURE_JPEG_QUALITY = 72
DEFAULT_FRAME_DIFF_THRESHOLD = 0.018
DEFAULT_VAD_THRESHOLD = 0.005
DEFAULT_VAD_SILENCE_SEC = 0.8
DEFAULT_LLM_TIMEOUT_SEC = 25.0
DEFAULT_API_COOLDOWN_SEC = 4.5


def atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically to path using a temporary file and os.replace()."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def resource_path(rel_path: str) -> Path:
    """Resolve bundled read-only resource paths (PyInstaller _MEIPASS or repo root)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel_path


def user_data_path(filename: str = "") -> Path:
    """Resolve writable user data directory.

    Priority:
    1. STREAMSIM_DATA_DIR env override (tests / custom installs).
    2. Frozen Windows executable: %APPDATA%\\StreamSim-AI (fallback: ~/AppData/Roaming/StreamSim-AI).
    3. Frozen non-Windows executable: ~/.streamsim-ai.
    4. Dev / source run: repository root directory.
    """
    override = os.environ.get("STREAMSIM_DATA_DIR")
    if override:
        base = Path(override)
    elif getattr(sys, "frozen", False):
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            base = (Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")) / "StreamSim-AI"
        else:
            base = Path.home() / ".streamsim-ai"
    else:
        base = Path(__file__).resolve().parent
    base.mkdir(parents=True, exist_ok=True)
    return base / filename if filename else base


class OverlayGeometry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    x: int = 40
    y: int = 80
    width: int = 440
    height: int = 680
    scale: float = Field(default=1.0, ge=0.5, le=2.0)
    opacity: float = Field(default=0.95, ge=0.2, le=1.0)


class WidgetRect(BaseModel):
    model_config = ConfigDict(extra="ignore")

    left_pct: float = 0.0
    top_pct: float = 0.0
    width: int = 400
    height: int = 300


class WidgetLayout(BaseModel):
    model_config = ConfigDict(extra="ignore")

    chat: WidgetRect = Field(
        default_factory=lambda: WidgetRect(left_pct=77.0, top_pct=34.0, width=400, height=540)
    )
    donation: WidgetRect = Field(
        default_factory=lambda: WidgetRect(left_pct=34.0, top_pct=56.0, width=520, height=260)
    )
    challenge: WidgetRect = Field(
        default_factory=lambda: WidgetRect(left_pct=35.0, top_pct=3.0, width=480, height=78)
    )
    stats: WidgetRect = Field(
        default_factory=lambda: WidgetRect(left_pct=77.0, top_pct=29.0, width=400, height=34)
    )
    poll: WidgetRect = Field(
        default_factory=lambda: WidgetRect(left_pct=77.0, top_pct=14.0, width=400, height=140)
    )


class HotkeyConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mic_mute: str = "ctrl+alt+m"
    edit_mode: str = "ctrl+alt+e"
    challenge_win: str = "ctrl+alt+9"
    challenge_fail: str = "ctrl+alt+0"
    panic_hide: str = "ctrl+alt+h"


class PromptOverrides(BaseModel):
    model_config = ConfigDict(extra="ignore")

    core_realism: str = ""
    username_rules: str = ""
    conversation_rules: str = ""
    memory_rules: str = ""
    feature_rules: str = ""


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = 1
    debug_mode: bool = False
    demo_mode: bool = False

    # OpenAI-compatible AI Provider settings
    api_base_url: str = DEFAULT_API_BASE_URL
    api_key: str = ""
    model: str = DEFAULT_LLM_MODEL
    embedding_model: str = ""
    api_cooldown_sec: float = Field(default=DEFAULT_API_COOLDOWN_SEC, ge=4.0, le=30.0)
    heartbeat_interval_sec: float = Field(default=28.0, ge=10.0, le=120.0)
    llm_timeout_sec: float = Field(default=DEFAULT_LLM_TIMEOUT_SEC, ge=5.0, le=120.0)
    llm_temperature: float = Field(default=0.85, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(default=900, ge=200, le=4096)
    custom_instructions: str = ""
    streamer_name: str = ""
    streamer_bio: str = ""
    prompt_overrides: PromptOverrides = Field(default_factory=PromptOverrides)

    # Voice & Speech-to-Text (STT)
    stt_mode: Literal["auto", "local", "direct_llm", "api", "disabled"] = "auto"
    stt_base_url: str = ""
    stt_api_key: str = ""
    stt_model: str = "whisper-1"
    stt_language: str = "en"
    local_whisper_model: str = "tiny.en"

    # Capture & VAD
    monitor_index: int = 1
    exclude_overlay_from_capture: bool = True
    system_audio_enabled: bool = False
    capture_resolution: Literal["960x540", "1024x576", "1280x720", "1600x900"] = DEFAULT_CAPTURE_RESOLUTION
    capture_jpeg_quality: int = Field(default=DEFAULT_CAPTURE_JPEG_QUALITY, ge=40, le=95)
    vision_detail: Literal["low", "auto", "high"] = "high"
    mic_device: Optional[int] = None
    vad_threshold: float = Field(default=DEFAULT_VAD_THRESHOLD, ge=0.0005, le=0.5)
    vad_adaptive: bool = True
    vad_silence_sec: float = Field(default=DEFAULT_VAD_SILENCE_SEC, ge=0.2, le=3.0)
    smart_turn_enabled: bool = True
    smart_turn_threshold: float = Field(default=0.5, ge=0.1, le=0.95)
    frame_diff_threshold: float = Field(default=DEFAULT_FRAME_DIFF_THRESHOLD, ge=0.001, le=0.5)

    # Audio, TTS & Stream Realism
    tts_enabled: bool = True
    sfx_enabled: bool = True
    tts_voice: str = "auto"
    tts_rate: str = "+0%"
    tts_pitch: str = "+0Hz"
    sfx_volume: float = Field(default=0.75, ge=0.0, le=1.0)
    tts_volume: float = Field(default=0.85, ge=0.0, le=1.0)
    donation_cooldown_sec: float = Field(default=20.0, ge=0.0, le=300.0)
    chat_chaos: float = Field(default=0.6, ge=0.1, le=1.0)
    hype_sensitivity: float = Field(default=1.0, ge=0.2, le=2.5)
    include_streamers: bool = True
    chat_language: str = "en"
    family_friendly: bool = False
    has_camera: bool = False
    headphones_tip_dismissed: bool = False
    privacy_guard_enabled: bool = True
    privacy_denylist: list[str] = Field(default_factory=lambda: list(DEFAULT_PRIVACY_DENYLIST))

    # Server & Hotkeys
    server_host: str = DEFAULT_SERVER_HOST
    server_port: int = Field(default=DEFAULT_SERVER_PORT, ge=1024, le=65535)
    hotkeys: HotkeyConfig = Field(default_factory=HotkeyConfig)

    # Overlay Window & Widget Layout
    overlay_geometry: OverlayGeometry = Field(default_factory=OverlayGeometry)
    widget_layout: WidgetLayout = Field(default_factory=WidgetLayout)


def load_config(path: Optional[Path] = None) -> AppConfig:
    cfg_path = path or user_data_path("config.json")
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        return AppConfig.model_validate(raw)
    except Exception as exc:
        logger.warning("Failed to load config from %s (%s); using defaults.", cfg_path, exc)
        return AppConfig()


def save_config(cfg: AppConfig, path: Optional[Path] = None) -> Path:
    cfg_path = path or user_data_path("config.json")
    atomic_write_text(cfg_path, cfg.model_dump_json(indent=2))
    return cfg_path
