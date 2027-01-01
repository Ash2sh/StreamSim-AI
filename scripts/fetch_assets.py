"""Download and validate real open streamer assets (7TV emotes, GIFs, SFX, SVG badges)."""

from __future__ import annotations

import json
import logging
import math
import struct
import sys
import wave
from pathlib import Path
from typing import Optional

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.emotes import CURATED_7TV_PACK, CURATED_ZERO_WIDTH_PACK, ZERO_WIDTH_EMOTES

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("fetch_assets")

ASSETS_DIR = ROOT / "overlay" / "web" / "assets"
EMOTES_DIR = ASSETS_DIR / "emotes"
GIFS_DIR = ASSETS_DIR / "gifs"
SFX_DIR = ASSETS_DIR / "sfx"
BADGES_DIR = ASSETS_DIR / "badges"

# Curated 7TV emote IDs shared from core.emotes
CURATED_7TV_EMOTES: dict[str, str] = {name: eid for name, (eid, _cat) in CURATED_7TV_PACK.items()}

TARGET_EMOTE_NAMES = list(CURATED_7TV_EMOTES.keys()) + list(CURATED_ZERO_WIDTH_PACK.keys())

_ZERO_WIDTH_SVG_FALLBACKS: dict[str, str] = {
    "cvHazmat": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="17" r="11" fill="none" stroke="#f5c542" stroke-width="2.5"/><path d="M9 12h14l-2-5H11z" fill="#f5c542" opacity="0.85"/></svg>',
    "SoSnowy": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><g fill="#e6f7ff"><circle cx="6" cy="6" r="2"/><circle cx="16" cy="4" r="1.8"/><circle cx="26" cy="8" r="2"/><circle cx="10" cy="16" r="1.5"/><circle cx="24" cy="20" r="1.8"/></g></svg>',
    "IceCold": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><polygon points="4,30 8,20 12,30 16,22 20,30 24,19 28,30" fill="#7ce8ff" opacity="0.85"/></svg>',
    "SantaHat": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path d="M6 14 L16 3 L26 14 Z" fill="#e02424"/><rect x="5" y="13" width="22" height="4" rx="2" fill="#fff"/><circle cx="26" cy="10" r="2.5" fill="#fff"/></svg>',
    "RainTime": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><g stroke="#6ec6ff" stroke-width="2" stroke-linecap="round"><line x1="7" y1="4" x2="5" y2="12"/><line x1="16" y1="6" x2="14" y2="14"/><line x1="25" y1="3" x2="23" y2="11"/><line x1="11" y1="18" x2="9" y2="26"/><line x1="22" y1="17" x2="20" y2="25"/></g></svg>',
    "CandyCane": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><path d="M22 28 V11 A6 6 0 0 0 10 11" fill="none" stroke="#ff3b3b" stroke-width="4" stroke-linecap="round"/><path d="M22 28 V11 A6 6 0 0 0 10 11" fill="none" stroke="#ffffff" stroke-width="4" stroke-dasharray="4 4" stroke-linecap="round"/></svg>',
    "Mask": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect x="6" y="16" width="20" height="11" rx="4" fill="#d9f2ff" stroke="#5bb5e0" stroke-width="1.5"/></svg>',
}

# Open CC0 SFX URLs (Mixkit/Wikimedia/freesound mirrors) with local multi-harmonic WAV fallback
SFX_SPECS: list[tuple[str, list[str], float, list[float]]] = [
    (
        "coin_ding.wav",
        ["https://actions.google.com/sounds/v1/cartoon/pop.ogg"],
        0.35,
        [880.0, 1318.5],
    ),
    (
        "hype_horn.wav",
        ["https://actions.google.com/sounds/v1/alarms/bugle_tune.ogg"],
        0.65,
        [523.25, 659.25, 783.99],
    ),
    (
        "mega_whale.wav",
        ["https://actions.google.com/sounds/v1/cartoon/clang_and_wobble.ogg"],
        0.9,
        [392.0, 523.25, 659.25, 1046.5],
    ),
    (
        "challenge_win.wav",
        ["https://actions.google.com/sounds/v1/cartoon/magic_chime.ogg"],
        0.6,
        [587.33, 783.99, 1174.66],
    ),
    (
        "challenge_fail.wav",
        ["https://actions.google.com/sounds/v1/cartoon/cartoon_boing.ogg"],
        0.55,
        [311.13, 233.08],
    ),
]

BADGE_SVGS: dict[str, str] = {
    "mod.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18">'
        '<rect width="18" height="18" rx="3" fill="#00AD03"/>'
        '<path d="M13.5 3.5L14.5 4.5L7.5 11.5L9 13L7.8 14.2L6.3 12.7L4.5 14.5L3.5 13.5L5.3 11.7L3.8 10.2L5 9L6.5 10.5Z" fill="#fff"/>'
        "</svg>"
    ),
    "vip.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18">'
        '<rect width="18" height="18" rx="3" fill="#E005B9"/>'
        '<path d="M9 3.5L14.5 8.5L9 14.5L3.5 8.5Z" fill="#fff"/>'
        "</svg>"
    ),
    "sub.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18">'
        '<rect width="18" height="18" rx="3" fill="#9147FF"/>'
        '<path d="M9 3.2L10.8 6.8L14.8 7.4L11.9 10.2L12.6 14.2L9 12.3L5.4 14.2L6.1 10.2L3.2 7.4L7.2 6.8Z" fill="#fff"/>'
        "</svg>"
    ),
    "prime.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18">'
        '<rect width="18" height="18" rx="3" fill="#0096D6"/>'
        '<path d="M4 12L5.5 6L9 9L12.5 6L14 12Z" fill="#fff"/>'
        "</svg>"
    ),
    "founder.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 18">'
        '<rect width="18" height="18" rx="3" fill="#FF7B00"/>'
        '<text x="9" y="13" text-anchor="middle" font-family="Arial,sans-serif" font-weight="bold" font-size="11" fill="#fff">F</text>'
        "</svg>"
    ),
}


def _is_valid_webp(data: bytes) -> bool:
    return len(data) > 16 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def _is_valid_gif(data: bytes) -> bool:
    return len(data) > 16 and (data[:6] in (b"GIF87a", b"GIF89a"))


def _is_valid_audio(data: bytes) -> bool:
    if len(data) < 32:
        return False
    return (
        (data[:4] == b"RIFF" and data[8:12] == b"WAVE")
        or data[:4] == b"OggS"
        or data[:3] == b"ID3"
        or data[:2] in (b"\xff\xfb", b"\xff\xf3")
    )


def _synthesize_wav(path: Path, duration_s: float, freqs: list[float]) -> None:
    sample_rate = 22050
    n_samples = int(sample_rate * duration_s)
    step = duration_s / max(1, len(freqs))
    frames = bytearray()
    for i in range(n_samples):
        t = i / sample_rate
        idx = min(len(freqs) - 1, int(t / step))
        freq = freqs[idx]
        local_t = t - (idx * step)
        env = math.exp(-local_t * 6.0) * min(1.0, local_t * 80.0)
        val = (
            0.65 * math.sin(2.0 * math.pi * freq * t)
            + 0.25 * math.sin(2.0 * math.pi * (freq * 2.0) * t)
        ) * env
        pcm = max(-32767, min(32767, int(val * 18000)))
        frames.extend(struct.pack("<h", pcm))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


def _query_7tv_emote_id(client: httpx.Client, name: str) -> Optional[str]:
    gql = """
    query SearchEmotes($query: String!) {
      emotes(query: $query, limit: 5, page: 1) {
        items { id name animated }
      }
    }
    """
    try:
        resp = client.post(
            "https://7tv.io/v3/gql",
            json={"query": gql, "variables": {"query": name}},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return None
        items = resp.json().get("data", {}).get("emotes", {}).get("items", [])
        exact = [it for it in items if it.get("name", "").lower() == name.lower()]
        pool = exact or items
        if pool:
            # Prefer animated if available
            pool.sort(key=lambda it: bool(it.get("animated")), reverse=True)
            return pool[0]["id"]
    except Exception:
        return None
    return None


def fetch_emotes(client: httpx.Client) -> dict[str, str]:
    EMOTES_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, str] = {}
    for name in TARGET_EMOTE_NAMES:
        out_path = EMOTES_DIR / f"{name}.webp"
        if out_path.exists() and _is_valid_webp(out_path.read_bytes()):
            manifest[name] = f"/assets/emotes/{name}.webp"
            continue

        candidates = []
        gql_id = _query_7tv_emote_id(client, name)
        if gql_id:
            candidates.append(gql_id)
        fallback_id = CURATED_7TV_EMOTES.get(name) or CURATED_ZERO_WIDTH_PACK.get(name)
        if fallback_id and fallback_id not in candidates:
            candidates.append(fallback_id)

        downloaded = False
        for eid in candidates:
            url = f"https://cdn.7tv.app/emote/{eid}/2x.webp"
            try:
                r = client.get(url, timeout=10.0)
                if r.status_code == 200 and _is_valid_webp(r.content):
                    out_path.write_bytes(r.content)
                    manifest[name] = f"/assets/emotes/{name}.webp"
                    downloaded = True
                    logger.info("Downloaded 7TV emote %s (%d bytes)", name, len(r.content))
                    break
            except Exception as exc:
                logger.debug("Emote %s (%s) failed: %s", name, eid, exc)

        if not downloaded:
            if name in ZERO_WIDTH_EMOTES and name in _ZERO_WIDTH_SVG_FALLBACKS:
                svg_path = EMOTES_DIR / f"{name}.svg"
                svg_path.write_text(_ZERO_WIDTH_SVG_FALLBACKS[name], encoding="utf-8")
                manifest[name] = f"/assets/emotes/{name}.svg"
                logger.info("Wrote SVG fallback for zero-width emote %s", name)
            else:
                logger.warning("Could not download 7TV emote %s", name)

    manifest_path = EMOTES_DIR / "emotes_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def fetch_donation_gifs() -> dict[str, list[str]]:
    GIFS_DIR.mkdir(parents=True, exist_ok=True)
    # Reference bundled animated 7TV WebPs directly in emotes/ (no duplicate copies)
    tier_sources = {
        "tier1": ["Clap", "catJAM"],
        "tier2": ["POGGERS", "GIGACHAD"],
        "tier3": ["pepeJAM", "OMEGALUL"],
    }
    gifs_manifest: dict[str, list[str]] = {"tier1": [], "tier2": [], "tier3": []}
    available_emotes = [p for p in EMOTES_DIR.glob("*.webp") if _is_valid_webp(p.read_bytes())]

    for tier, names in tier_sources.items():
        for preferred_emote in names:
            src = EMOTES_DIR / f"{preferred_emote}.webp"
            if not src.exists() and available_emotes:
                src = available_emotes[0]
            if src.exists():
                gifs_manifest[tier].append(f"/assets/emotes/{src.name}")

    (GIFS_DIR / "gifs_manifest.json").write_text(json.dumps(gifs_manifest, indent=2), encoding="utf-8")
    return gifs_manifest


def fetch_sfx(client: httpx.Client) -> list[str]:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for filename, urls, dur, freqs in SFX_SPECS:
        dest = SFX_DIR / filename
        if dest.exists() and _is_valid_audio(dest.read_bytes()):
            saved.append(filename)
            continue

        downloaded = False
        for url in urls:
            try:
                r = client.get(url, timeout=8.0)
                if r.status_code == 200 and _is_valid_audio(r.content):
                    # Save with matching extension or wav fallback; pygame.mixer handles ogg/wav
                    dest.write_bytes(r.content)
                    downloaded = True
                    logger.info("Downloaded CC0 SFX %s (%d bytes)", filename, len(r.content))
                    break
            except Exception as exc:
                logger.debug("SFX %s failed from %s: %s", filename, url, exc)

        if not downloaded:
            logger.warning("Remote SFX unavailable for %s; synthesizing crisp WAV fallback.", filename)
            _synthesize_wav(dest, dur, freqs)

        saved.append(filename)
    return saved


def write_badges() -> list[str]:
    BADGES_DIR.mkdir(parents=True, exist_ok=True)
    for name, svg in BADGE_SVGS.items():
        (BADGES_DIR / name).write_text(svg, encoding="utf-8")
    return list(BADGE_SVGS.keys())


def validate_all_assets() -> bool:
    ok = True
    emotes_manifest = EMOTES_DIR / "emotes_manifest.json"
    if not emotes_manifest.exists() or len(json.loads(emotes_manifest.read_text(encoding="utf-8"))) < 10:
        logger.error("Expected at least 10 valid 7TV emotes in emotes_manifest.json")
        ok = False

    for p in EMOTES_DIR.glob("*.webp"):
        if not _is_valid_webp(p.read_bytes()):
            logger.error("Invalid WebP emote: %s", p)
            ok = False

    gifs_manifest_path = GIFS_DIR / "gifs_manifest.json"
    if not gifs_manifest_path.exists():
        logger.error("Missing gifs_manifest.json")
        ok = False
    else:
        gifs_data = json.loads(gifs_manifest_path.read_text(encoding="utf-8"))
        for tier, urls in gifs_data.items():
            for url in urls:
                rel = str(url).lstrip("/")
                target = ROOT / "overlay" / "web" / rel
                if not target.exists() or not _is_valid_webp(target.read_bytes()):
                    logger.error("Invalid donation clip for %s: %s", tier, target)
                    ok = False

    for p in SFX_DIR.glob("*.wav"):
        if not _is_valid_audio(p.read_bytes()):
            logger.error("Invalid SFX file: %s", p)
            ok = False

    for name in BADGE_SVGS:
        p = BADGES_DIR / name
        if not p.exists() or "<svg" not in p.read_text(encoding="utf-8"):
            logger.error("Invalid SVG badge: %s", p)
            ok = False

    return ok


def main() -> int:
    with httpx.Client(follow_redirects=True, headers={"User-Agent": "StreamSim-AI/1.0"}) as client:
        emotes = fetch_emotes(client)
        gifs = fetch_donation_gifs()
        sfx = fetch_sfx(client)
        badges = write_badges()

    logger.info(
        "Assets ready: %d emotes, %d gif tiers, %d sfx, %d badges",
        len(emotes),
        sum(len(v) for v in gifs.values()),
        len(sfx),
        len(badges),
    )
    if not validate_all_assets():
        return 1
    logger.info("All assets validated successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
