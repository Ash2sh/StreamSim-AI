from __future__ import annotations

from typing import Iterable, Optional

DEFAULT_PRIVACY_DENYLIST: tuple[str, ...] = (
    # Password managers
    "1password",
    "keepass",
    "bitwarden",
    "lastpass",
    "dashlane",
    "enpass",
    "proton pass",
    # Private / Incognito browser modes
    "incognito",
    "inprivate",
    "private browsing",
    "инкогнито",
    "приватный просмотр",
    # Banking & finance
    "online banking",
    "сбербанк",
    "тинькофф",
    "tinkoff",
    "альфа-банк",
    "втб онлайн",
    "chase",
    "bank of america",
    "paypal",
    "binance",
    # DRM / protected content apps
    "netflix",
    "disney+",
    "amazon prime video",
    "kinopoisk",
)


def is_window_blocked(
    window: Optional[dict[str, str]],
    enabled: bool = True,
    denylist: Optional[Iterable[str]] = None,
) -> tuple[bool, str]:
    """Return (blocked, matched_term) if active foreground window matches the privacy denylist."""
    if not enabled or not window:
        return False, ""
    patterns = denylist if denylist is not None else DEFAULT_PRIVACY_DENYLIST
    haystack = " ".join(
        part
        for part in (
            str(window.get("process", "") or ""),
            str(window.get("raw_title", "") or ""),
            str(window.get("title", "") or ""),
        )
        if part
    ).casefold()
    if not haystack:
        return False, ""
    for raw_term in patterns:
        term = str(raw_term or "").strip().casefold()
        if term and term in haystack:
            return True, term
    return False, ""
