from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

from openai import AsyncOpenAI

from ai.schemas import LLMResponse

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_THINK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_JSON_ESCAPE_RE = re.compile(r'\\(\\|["/nrt]|u[0-9a-fA-F]{4})|\\')
_THINKING_MODEL_MARKERS = ("qwen3", "deepseek-r1", "qwq", "thinking", "think")


def _repair_invalid_json_escapes(text: str) -> str:
    """Escape stray backslashes (e.g. Windows paths) while keeping valid JSON escapes intact."""
    return _JSON_ESCAPE_RE.sub(lambda m: m.group(0) if m.group(1) else "\\\\", text)


def _loads_json_resilient(candidate: str) -> Any:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        repaired = _repair_invalid_json_escapes(candidate)
        return json.loads(repaired, strict=False)


def should_append_no_think(base_url: str, model: str) -> bool:
    """Append /no_think for local OpenAI-compatible reasoning models to suppress long CoT."""
    if not is_local_api_url(base_url):
        return False
    m = (model or "").strip().lower()
    return any(tok in m for tok in _THINKING_MODEL_MARKERS)


def is_local_api_url(url: str) -> bool:
    """Return True when url points to localhost / loopback / local bind address."""
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        host = (parsed.hostname or "").strip().lower()
    except Exception:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host == "0.0.0.0":
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def parse_llm_response(raw_text: str) -> LLMResponse:
    """Defensively strip markdown fences, extract outermost JSON object, and validate."""
    if not raw_text or not raw_text.strip():
        return LLMResponse()
    no_think = _THINK_RE.sub("", raw_text).strip()
    cleaned = _FENCE_RE.sub("", no_think).strip()
    if cleaned.upper() == "SKIP":
        return LLMResponse(skip=True)
    try:
        data = _loads_json_resilient(cleaned)
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            logger.warning("Defensive JSON parse fallback triggered (no JSON object found).")
            return LLMResponse()
        try:
            data = _loads_json_resilient(cleaned[start : end + 1])
        except Exception as exc:
            logger.warning("Defensive JSON parse fallback triggered: %s", exc)
            return LLMResponse()

    if not isinstance(data, dict):
        return LLMResponse()
    try:
        return LLMResponse.model_validate(data)
    except Exception as exc:
        logger.warning("Defensive LLMResponse validation fallback triggered: %s", exc)
        return LLMResponse()


class LLMClient:
    """AsyncOpenAI wrapper for any OpenAI-compatible Vision + Chat + Audio + Embeddings API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        embedding_model: str = "",
        cooldown_sec: float = 4.5,
        timeout_sec: float = 25.0,
        temperature: float = 0.85,
        max_tokens: int = 900,
        vision_detail: str = "high",
        max_429_retries: int = 2,
        retry_429_base_delay: float = 1.0,
        sdk_client: Optional[Any] = None,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key or "local-api"
        self.model = model
        self.embedding_model = embedding_model.strip()
        self.cooldown_sec = max(4.0, float(cooldown_sec))
        self.timeout_sec = max(0.05, float(timeout_sec))
        self.temperature = temperature
        self.max_tokens = max_tokens
        vd = (vision_detail or "high").strip().lower()
        self.vision_detail: str = vd if vd in ("low", "auto", "high") else "high"
        self.max_429_retries = max(0, int(max_429_retries))
        self.retry_429_base_delay = max(0.001, float(retry_429_base_delay))
        self._owns_client = sdk_client is None
        self._client = sdk_client or AsyncOpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout_sec,
        )
        self._last_call_at: float = 0.0
        self._rate_limit_until: float = 0.0
        self.last_raw_json: str = ""
        self.latencies_ms: list[float] = []
        self.last_error: str = ""
        self.last_timed_out: bool = False
        self.last_latency_ms: float = 0.0

    def get_debug_status(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "base_url": self.base_url,
            "timeout_sec": self.timeout_sec,
            "cooldown_sec": self.cooldown_sec,
            "vision_detail": self.vision_detail,
            "last_latency_ms": round(self.last_latency_ms, 1),
            "last_timed_out": self.last_timed_out,
            "last_error": self.last_error,
        }

    def is_rate_limited(self) -> bool:
        return time.monotonic() < self._rate_limit_until

    def can_call(self) -> bool:
        now = time.monotonic()
        return now >= self._rate_limit_until and (now - self._last_call_at) >= self.cooldown_sec

    async def analyze(
        self,
        system_prompt: str,
        user_context: dict[str, Any],
        jpeg_bytes: Optional[bytes] = None,
        wav_bytes: Optional[bytes] = None,
        temperature: Optional[float] = None,
    ) -> LLMResponse:
        content_parts: list[dict[str, Any]] = []
        if jpeg_bytes:
            b64 = base64.b64encode(jpeg_bytes).decode("ascii")
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": self.vision_detail},
                }
            )
        user_text = json.dumps(user_context, ensure_ascii=False, separators=(",", ":"))
        if should_append_no_think(self.base_url, self.model):
            user_text += "\n/no_think"
        content_parts.append({"type": "text", "text": user_text})
        if wav_bytes:
            b64_wav = base64.b64encode(wav_bytes).decode("ascii")
            content_parts.append(
                {
                    "type": "input_audio",
                    "input_audio": {"data": b64_wav, "format": "wav"},
                }
            )

        t0 = time.perf_counter()
        try:
            resp = None
            for attempt in range(self.max_429_retries + 1):
                try:
                    resp = await asyncio.wait_for(
                        self._client.chat.completions.create(
                            model=self.model,
                            messages=[
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": content_parts},
                            ],
                            temperature=self.temperature if temperature is None else float(temperature),
                            max_tokens=self.max_tokens,
                        ),
                        timeout=self.timeout_sec,
                    )
                    break
                except asyncio.TimeoutError:
                    raise
                except Exception as exc:
                    status = getattr(exc, "status_code", None)
                    is_429 = status == 429 or "429" in str(exc) or "rate limit" in str(exc).lower()
                    if is_429 and attempt < self.max_429_retries:
                        delay = self.retry_429_base_delay * (2 ** attempt)
                        self._rate_limit_until = max(self._rate_limit_until, time.monotonic() + delay)
                        logger.warning("LLM 429 rate limit; retrying in %.2fs (attempt %d/%d).", delay, attempt + 1, self.max_429_retries)
                        await asyncio.sleep(delay)
                        continue
                    if is_429:
                        self._rate_limit_until = max(self._rate_limit_until, time.monotonic() + self.retry_429_base_delay * 2.0)
                    raise
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.last_latency_ms = elapsed_ms
            self.latencies_ms = (self.latencies_ms + [elapsed_ms])[-20:]
            self.last_error = ""
            self.last_timed_out = False
            raw = resp.choices[0].message.content or ""
            self.last_raw_json = raw
            return parse_llm_response(raw)
        except asyncio.TimeoutError:
            self.last_latency_ms = (time.perf_counter() - t0) * 1000.0
            self.last_timed_out = True
            self.last_error = f"timeout after {self.timeout_sec:.1f}s"
            logger.warning("LLM analyze timed out after %.1fs; returning empty response.", self.timeout_sec)
            return LLMResponse()
        except Exception as exc:
            self.last_latency_ms = (time.perf_counter() - t0) * 1000.0
            self.last_timed_out = False
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.warning("LLM analyze failed (%s); returning empty response.", exc)
            return LLMResponse()
        finally:
            self._last_call_at = time.monotonic()

    async def test_connection(self) -> tuple[bool, str]:
        try:
            t0 = time.perf_counter()
            resp = await asyncio.wait_for(
                self._client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": "Reply with OK"}],
                    max_tokens=10,
                    temperature=0.0,
                ),
                timeout=self.timeout_sec,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            reply = (resp.choices[0].message.content or "").strip()
            return True, f"Connected ({ms}ms): {reply[:40]}"
        except Exception as exc:
            return False, str(exc)

    async def aclose(self) -> None:
        if self._owns_client and hasattr(self._client, "close"):
            try:
                await self._client.close()
            except Exception:
                pass

    async def embed(self, text: str) -> Optional[list[float]]:
        if not self.embedding_model or not text.strip():
            return None
        try:
            resp = await asyncio.wait_for(
                self._client.embeddings.create(model=self.embedding_model, input=text),
                timeout=5.0,
            )
            return list(resp.data[0].embedding)
        except Exception as exc:
            logger.debug("Optional embedding failed (%s); falling back to BM25.", exc)
            return None
