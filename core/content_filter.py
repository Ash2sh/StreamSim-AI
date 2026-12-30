from __future__ import annotations

import re

# Built-in RU/EN profanity, slur, and explicit NSFW word/root patterns.
# Carefully bounded to avoid false positives on clean words (e.g. classic, pass, тебя, ребёнок, хлеб).
_EN_UNSAFE_RE = re.compile(
    r"(?<![a-z0-9])("
    r"f[\W_*]*[u*@]+[\W_*]*c[\W_*]*k\w*|"
    r"s[\W_*]*h[\W_*]*[i1!]+[\W_*]*t\w*|"
    r"b[\W_*]*[i1!]+[\W_*]*t[\W_*]*c[\W_*]*h\w*|"
    r"c[\W_*]*u[\W_*]*n[\W_*]*t\w*|"
    r"a[\W_*]*s[\W_*]*s[\W_*]*h[\W_*]*o[\W_*]*l[\W_*]*e\w*|"
    r"m[\W_*]*o[\W_*]*t[\W_*]*h[\W_*]*e[\W_*]*r[\W_*]*f\w*|"
    r"n[\W_*]*[i1!]+[\W_*]*g[\W_*]*g[\W_*]*(?:a|er)\w*|"
    r"f[\W_*]*a[\W_*]*g+(?:ot|s)?|"
    r"r[\W_*]*e[\W_*]*t[\W_*]*a[\W_*]*r[\W_*]*d\w*|"
    r"w[\W_*]*h[\W_*]*o[\W_*]*r[\W_*]*e\w*|"
    r"s[\W_*]*l[\W_*]*u[\W_*]*t\w*|"
    r"d[\W_*]*[i1!]+[\W_*]*c[\W_*]*k(?:head|s)?|"
    r"p[\W_*]*u[\W_*]*s[\W_*]*s[\W_*]*y|"
    r"c[\W_*]*o[\W_*]*c[\W_*]*k(?:sucker|s)?|"
    r"p[\W_*]*o[\W_*]*r[\W_*]*n\w*|"
    r"n[\W_*]*s[\W_*]*f[\W_*]*w|"
    r"h[\W_*]*e[\W_*]*n[\W_*]*t[\W_*]*a[\W_*]*i|"
    r"onlyfans|blowjob|handjob"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)

# Russian mat & explicit NSFW/slur roots with false-positive exclusions baked into prefix/word structure.
_RU_UNSAFE_RE = re.compile(
    r"(?<![а-яёa-z0-9])("
    r"(?:на|по|за|от|до|с|у|в|о|не|пере|под|вы|раз|рас|про)?ху[йяеюиё]\w*|"
    r"(?:[а-яё]*?)?пизд\w*|"
    r"(?:на|за|по|про|вы|от|раз|пере|под|до|с|у|въ|вь)?еб(?:а|и|у|ё|л|н|о)\w*|"
    r"ёб\w*|"
    r"бля(?:т|д|ть|ха|ць|)\w*|"
    r"сук[аиуео]\w*|сучк\w*|"
    r"муд(?:ак|ил|о|ень)\w*|"
    r"пид(?:о|а|е)р\w*|"
    r"гандон\w*|шлюх\w*|проститут\w*|дроч\w*|порно\w*|минет\w*|трах(?:а|н)\w*|залуп\w*"
    r")(?![а-яёa-z0-9])",
    re.IGNORECASE,
)

# Also catch explicit standalone "бля" without suffix
_RU_STANDALONE_BLYA_RE = re.compile(r"(?<![а-яёa-z0-9])бля(?![а-яёa-z0-9])", re.IGNORECASE)


def contains_unsafe_content(text: str) -> bool:
    """Return True if text contains EN/RU profanity, slurs, or explicit NSFW terms."""
    clean = (text or "").strip()
    if not clean:
        return False
    return bool(
        _EN_UNSAFE_RE.search(clean)
        or _RU_UNSAFE_RE.search(clean)
        or _RU_STANDALONE_BLYA_RE.search(clean)
    )


def sanitize_text(text: str) -> str:
    """Return empty string if unsafe under Family-Friendly Mode, else original stripped text."""
    clean = (text or "").strip()
    if not clean or contains_unsafe_content(clean):
        return ""
    return clean
