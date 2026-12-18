"""Query intelligence for the adult Smart Finder.

This module is deliberately local and deterministic: it never calls a search
engine, metadata provider, or LLM.  The finder passes a user query in, gets an
expanded query set plus a parsed intent back, then asks the existing provider
search.  Ranking and duplicate detection stay explainable because every score
component is returned with the item.

The lexicon is curated from ``indo_keyword_engine.DEFAULT_KEYWORDS`` plus a
small synonym/spelling map.  It is not meant to be a general Indonesian NLP
model; it corrects the vocabulary this app actually searches.
"""
from __future__ import annotations

import difflib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

import requests
from requests.exceptions import RequestException

import adult_discovery as discovery
import adult_providers as providers
from genre_labels import normalize_genre_label
from indo_keyword_engine import DEFAULT_KEYWORDS, normalize_text

MAX_QUERY_VARIANTS = 2
YEAR_MIN = 1950
YEAR_MAX = 2039

LINK_PROBE_LIMIT = 3
LINK_TIMEOUT = (2.0, 2.5)
LINK_CACHE_TTL = 6 * 3600
LINK_CACHE_TTL_UNKNOWN = 15 * 60
LINK_CACHE_MAX = 256
_LINK_CACHE: Dict[str, Tuple[float, str]] = {}
_LINK_CACHE_LOCK = threading.Lock()

# The UI already knows these labels; the parser only needs the order.
_QUALITY_PATTERNS: Tuple[Tuple[str, int, re.Pattern], ...] = (
    ("4K", 4, re.compile(r"(?:\b4k\b|\b2160p\b|\buhd\b)", re.IGNORECASE)),
    ("1080p", 3, re.compile(r"(?:\b1080p\b|\bfhd\b|\bfull\s*hd\b)", re.IGNORECASE)),
    ("720p", 2, re.compile(r"\b720p\b", re.IGNORECASE)),
    ("HD", 1, re.compile(r"\bhd\b", re.IGNORECASE)),
    ("SD", 0, re.compile(r"(?:\bsd\b|\b480p\b|\b360p\b)", re.IGNORECASE)),
)

_GENRE_TERMS: Tuple[Tuple[str, str], ...] = (
    ("big tits", "Big Tits"),
    ("creampie", "Creampie"),
    ("threesome", "Threesome"),
    ("indonesian", "Indonesian"),
    ("indonesia", "Indonesian"),
    ("japanese", "Japanese"),
    ("jepang", "Japanese"),
    ("lesbian", "Lesbian"),
    ("amateur", "Amateur"),
    ("squirt", "Squirt"),
    ("hijab", "Hijab"),
    ("jilbab", "Hijab"),
    ("pijat", "Pijat"),
    ("viral", "Viral"),
    ("anal", "Anal"),
    ("milf", "MILF"),
    ("jav", "JAV"),
    ("indo", "Indonesian"),
)

# One replacement is enough per query.  The original query stays first, so a
# synonym can only widen recall, never replace what the user typed.
_QUERY_VARIANTS: Dict[str, Tuple[str, ...]] = {
    "bini orang": ("istri orang",),
    "istri orang": ("bini orang",),
    "selingkuh": ("selingkuhan", "perselingkuhan"),
    "selingkuhan": ("selingkuh", "perselingkuhan"),
    "perselingkuhan": ("selingkuh", "selingkuhan"),
    "ngentot": ("entot", "ngewe"),
    "entot": ("ngentot", "ngewe"),
    "memek": ("meki", "pepek"),
    "meki": ("memek", "pepek"),
    "pepek": ("memek", "meki"),
    "jilbab": ("hijab", "berhijab"),
    "jilbob": ("jilbab", "hijab"),
    "hijab": ("jilbab", "berhijab"),
    "berhijab": ("jilbab", "hijab"),
    "bugil": ("bogel",),
    "bogel": ("bugil",),
    "tetek": ("toket",),
    "toket": ("tetek",),
    "cindo": ("chindo",),
    "chindo": ("cindo",),
    "open bo": ("openbo",),
    "openbo": ("open bo",),
    "pijat plus": ("pijat",),
    "indonesia": ("indonesian",),
    "indo": ("indonesian",),
    "jav": ("japanese",),
}

def _genre_family() -> Dict[str, Tuple[str, ...]]:
    families: Dict[str, set] = {}
    for phrase, _label in _GENRE_TERMS:
        base = normalize_text(phrase)
        family = families.setdefault(base, {base})
        for source, alternatives in _QUERY_VARIANTS.items():
            variants = {
                normalize_text(source),
                *(normalize_text(row) for row in alternatives),
            }
            if base in variants:
                family.update(variants)
    return {base: tuple(sorted(values)) for base, values in families.items()}


_GENRE_FAMILY = _genre_family()

_INTENT_STOPWORDS = frozenset(
    {
        "yang", "di", "ke", "dari", "untuk", "dengan", "sama", "bareng",
        "bersama", "dan", "atau", "video", "film", "full", "lengkap",
        "terbaru", "baru", "lama", "paling", "cari", "carikan", "mau",
        "yang", "itu", "ini", "ada", "dong", "ya", "nih", "tuh",
        "cantik", "seksi", "montok", "muda", "hot",
    }
)

_YEAR_RE = re.compile(rf"\b({YEAR_MIN}|19[5-9]\d|20[0-3]\d)\b")
_QUALITY_WORDS_RE = re.compile(
    r"(?:\b4k\b|\b2160p\b|\buhd\b|\b1080p\b|\bfhd\b|\bfull\s*hd\b|\b720p\b|"
    r"\bhd\b|\bsd\b|\b480p\b|\b360p\b)",
    re.IGNORECASE,
)
_DURATION_UNIT = r"(?:menit|mnt|mins?|minutes?|jam|hours?)"
_DURATION_A_RE = re.compile(
    rf"\b(?:durasi|duration)\s*[:=]?\s*(?:(lebih\s+dari|di\s+atas|minimal|maksimal|kurang\s+dari|di\s+bawah|>|<)\s*)?"
    rf"(\d{{1,3}})\s*({_DURATION_UNIT})\b",
    re.IGNORECASE,
)
_DURATION_B_RE = re.compile(
    rf"\b(lebih\s+dari|di\s+atas|minimal|maksimal|kurang\s+dari|di\s+bawah|>|<)\s*"
    rf"(\d{{1,3}})\s*({_DURATION_UNIT})\b",
    re.IGNORECASE,
)
_DURATION_C_RE = re.compile(rf"\b(\d{{1,3}})\s*({_DURATION_UNIT})\b", re.IGNORECASE)
_DURATION_WORD_RE = re.compile(
    r"\b(?:video\s+)?(full|lengkap|penuh|panjang|pendek)\b", re.IGNORECASE
)

_PERSON_SPEC_RE = re.compile(
    r"\b(?:aktris|artis|pemain|bintang)\s*(?:[:=]\s*)?([a-z0-9][a-z0-9 .'-]{1,60})",
    re.IGNORECASE,
)
_PERSON_PATTERNS = (
    re.compile(
        r"\b(?:dibintangi(?:\s+oleh)?|bareng|bersama(?:\s+dengan)?|sama\s+dengan|sama|dengan)\s+"
        r"([a-z0-9][a-z0-9 .'-]{1,60})",
        re.IGNORECASE,
    ),
)

_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")

_TITLE_DURATION_RE = re.compile(r"\b\d{1,3}\s*(?:min|menit|mnt|sec|detik)\b", re.IGNORECASE)
_TITLE_EPISODE_RE = re.compile(r"\b\d{1,2}\s*x\s*\d{1,3}\b", re.IGNORECASE)
_TITLE_CLOCK_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_TITLE_QUALITY_RE = re.compile(
    r"^(?:\d{3,4}p|4k|8k|2160|1080|720|480|360|uhd|fhd|hd|sd|x264|x265|h264|h265|hevc|"
    r"web|webdl|webrip|bluray|brrip)$",
    re.IGNORECASE,
)


def _keyword_phrases() -> Tuple[str, ...]:
    return tuple(
        phrase
        for group in DEFAULT_KEYWORDS.values()
        for phrase in group
    )


_KEYWORD_PHRASES = _keyword_phrases()
_KEYWORD_TOKENS = frozenset(
    token
    for phrase in _KEYWORD_PHRASES
    for token in normalize_text(phrase).split()
)
_GENRE_IDS = frozenset(phrase for phrase, _label in _GENRE_TERMS)
_VARIANT_TOKENS = frozenset(
    token
    for phrase, alternatives in _QUERY_VARIANTS.items()
    for text in (phrase, *alternatives)
    for token in normalize_text(text).split()
)
_NON_NAME_TOKENS = _KEYWORD_TOKENS | _GENRE_IDS | _VARIANT_TOKENS

_QUERY_LEXICON = frozenset(
    token
    for phrase in (
        *_KEYWORD_PHRASES,
        *(phrase for phrase, _label in _GENRE_TERMS),
        *(phrase for phrase in _QUERY_VARIANTS),
        *(alt for alternatives in _QUERY_VARIANTS.values() for alt in alternatives),
        "viral", "digemari", "full", "lengkap", "penuh", "panjang", "pendek",
    )
    for token in normalize_text(phrase).split()
    if len(token) >= 4
)
_QUERY_LEXICON_SORTED = tuple(sorted(_QUERY_LEXICON))

_PROVIDER_NOISE = frozenset(
    token
    for key in providers.PROVIDER_ORDER
    for text in (key, (providers.PROVIDERS[key].get("label") or ""))
    for token in normalize_text(text).split()
    if len(token) >= 3
)
_TITLE_NOISE = _PROVIDER_NOISE | frozenset(
    {
        "video", "videos", "clip", "clips", "scene", "scenes", "movie", "movies",
        "full", "free", "new", "latest", "watch", "porn", "xxx", "hd", "fhd",
        "uhd", "sd", "web", "webdl", "webrip", "bluray", "brrip", "x264", "x265",
        "h264", "h265", "hevc", "stream", "streaming", "download",
    }
)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _padded(text: str, phrase: str) -> str:
    return f" {normalize_text(phrase)} " in f" {normalize_text(text)} "


def _tokens(value: Any) -> List[str]:
    text = normalize_text(value)
    return [token for token in text.split() if len(token) >= 2]


def _first_year(value: Any) -> int:
    match = _YEAR_RE.search(str(value or ""))
    return int(match.group(1)) if match else 0


def _duration_seconds(number: str, unit: str) -> int:
    unit_norm = unit.lower()
    seconds = 60 if unit_norm.startswith(("menit", "mnt", "min")) else 3600
    return int(number) * seconds


def _duration_label(min_sec: int, max_sec: int, target_sec: int) -> str:
    def fmt(seconds: int) -> str:
        if seconds and seconds % 3600 == 0:
            return f"{seconds // 3600} jam"
        if seconds % 60 == 0:
            return f"{seconds // 60} menit"
        return f"{seconds} detik"

    if target_sec:
        return f"±{fmt(target_sec)}"
    if min_sec and max_sec:
        return f"{fmt(min_sec)}–{fmt(max_sec)}"
    if min_sec:
        return f"≥{fmt(min_sec)}"
    return f"≤{fmt(max_sec)}"


def _strip_duration(text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Return one duration intent and the text with the phrase removed."""
    match = _DURATION_A_RE.search(text)
    comparator = ""
    if match:
        comparator, number, unit = match.group(1) or "", match.group(2), match.group(3)
        cleaned = text[: match.start()] + " " + text[match.end() :]
    else:
        match = _DURATION_B_RE.search(text)
        if match:
            comparator, number, unit = match.group(1), match.group(2), match.group(3)
            cleaned = text[: match.start()] + " " + text[match.end() :]
        else:
            match = _DURATION_C_RE.search(text)
            if match:
                number, unit = match.group(1), match.group(2)
                cleaned = text[: match.start()] + " " + text[match.end() :]
            else:
                match = _DURATION_WORD_RE.search(text)
                if not match:
                    return None, text
                word = match.group(1).lower()
                cleaned = text[: match.start()] + " " + text[match.end() :]
                if word in {"full", "lengkap", "penuh"}:
                    min_sec = 600
                    return {
                        "min_sec": min_sec,
                        "max_sec": 0,
                        "target_sec": 0,
                        "label": f"video penuh (≥{_duration_label(min_sec, 0, 0)[1:]})",
                    }, cleaned
                if word == "panjang":
                    return {
                        "min_sec": 1200,
                        "max_sec": 0,
                        "target_sec": 0,
                        "label": "panjang (≥20 menit)",
                    }, cleaned
                return {
                    "min_sec": 0,
                    "max_sec": 300,
                    "target_sec": 0,
                    "label": "pendek (≤5 menit)",
                }, cleaned

    seconds = _duration_seconds(number, unit)
    lowered = comparator.lower()
    min_sec = max_sec = target_sec = 0
    if lowered:
        if lowered in {">", "<"}:
            if lowered == ">":
                min_sec = seconds
            else:
                max_sec = seconds
        elif "kurang" in lowered or "bawah" in lowered or "maksimal" in lowered:
            max_sec = seconds
        else:
            min_sec = seconds
        label = _duration_label(min_sec, max_sec, target_sec)
    else:
        target_sec = seconds
        min_sec = max(60, int(seconds * 0.75))
        max_sec = max(min_sec, int(seconds * 1.25))
        label = _duration_label(min_sec, max_sec, target_sec)
    return {
        "min_sec": min_sec,
        "max_sec": max_sec,
        "target_sec": target_sec,
        "label": label,
    }, cleaned


def _valid_person(candidate: str, explicit: bool) -> bool:
    tokens = [token for token in normalize_text(candidate).split() if token]
    if not tokens or len(tokens) > 4:
        return False
    if any(token in _NON_NAME_TOKENS or token in _INTENT_STOPWORDS for token in tokens):
        return False
    if any(any(char.isdigit() for char in token) for token in tokens):
        return False
    if not explicit and len(tokens) == 1 and len(tokens[0]) < 3:
        return False
    return True


def _pretty_name(candidate: str) -> str:
    words = normalize_text(candidate).split()[:4]
    return " ".join(word[:1].upper() + word[1:] for word in words)


def _pick_name_words(raw: Any) -> Tuple[List[str], List[str]]:
    words = normalize_text(raw).split()
    picked: List[str] = []
    for word in words:
        if word in _INTENT_STOPWORDS or word in _NON_NAME_TOKENS:
            break
        picked.append(word)
        if len(picked) >= 4:
            break
    return picked, words[len(picked):]


def _replace_span(
    text: str, match: re.Match, picked: Sequence[str], tail: Sequence[str]
) -> str:
    name = _pretty_name(" ".join(picked)) if picked else ""
    return (
        text[: match.start()]
        + " "
        + name
        + " "
        + " ".join(tail)
        + " "
        + text[match.end():]
    )


def _strip_actress(
    text: str, known_performers: Sequence[str]
) -> Tuple[Optional[Dict[str, Any]], str]:
    for name in sorted(known_performers, key=len, reverse=True):
        normalized = normalize_text(name)
        if normalized and _padded(text, normalized):
            return {
                "name": _pretty_name(name),
                "confidence": 0.9,
                "source": "profile",
            }, text
    match = _PERSON_SPEC_RE.search(text)
    explicit = False
    candidate = ""
    if match:
        explicit = True
        picked, tail = _pick_name_words(match.group(1))
        candidate = " ".join(picked)
        cleaned = _replace_span(text, match, picked, tail)
    else:
        cleaned = text
        for pattern in _PERSON_PATTERNS:
            match = pattern.search(text)
            if not match:
                continue
            picked, tail = _pick_name_words(match.group(1))
            candidate = " ".join(picked)
            if not _valid_person(candidate, False):
                candidate = ""
                continue
            cleaned = _replace_span(text, match, picked, tail)
            break
    if not candidate or not _valid_person(candidate, explicit):
        return None, text
    return {
        "name": _pretty_name(candidate),
        "confidence": 0.8 if explicit else 0.55,
        "source": "explicit" if explicit else "pattern",
    }, cleaned


def parse_intent(
    query: Any, known_performers: Sequence[str] = ()
) -> Dict[str, Any]:
    """Parse Indonesian year/genre/actress/quality/duration hints from a query."""
    original = " ".join(str(query or "").split())[:120]
    if not original:
        return {
            "original": "",
            "search_query": "",
            "year": None,
            "quality": None,
            "duration": None,
            "genres": [],
            "actress": None,
            "notes": [],
            "has_intent": False,
        }

    work = normalize_text(original)
    notes: List[str] = []
    year = 0
    year_match = _YEAR_RE.search(work)
    if year_match:
        year = int(year_match.group(1))
        notes.append(f"tahun {year}")
        work = work[: year_match.start()] + " " + work[year_match.end() :]

    quality: Optional[Dict[str, Any]] = None
    for label, rank, pattern in _QUALITY_PATTERNS:
        match = pattern.search(work)
        if not match:
            continue
        quality = {"id": label.lower(), "label": label, "rank": rank}
        notes.append(f"kualitas {label}")
        break
    if quality:
        work = _QUALITY_WORDS_RE.sub(" ", work)

    duration, work = _strip_duration(work)
    if duration:
        notes.append(f"durasi {duration['label']}")

    genres: List[Dict[str, str]] = []
    seen_genres = set()
    for phrase, label in _GENRE_TERMS:
        if not _padded(work, phrase):
            continue
        if label in seen_genres:
            continue
        seen_genres.add(label)
        genres.append({"id": normalize_text(phrase), "label": label})
        if len(genres) >= 3:
            break
    if genres:
        notes.append("genre " + ", ".join(row["label"] for row in genres))

    actress, work = _strip_actress(work, known_performers)
    if actress:
        notes.append(f"aktris {actress['name']}")

    # Intent scaffolding words are not useful in a provider query.  Genre
    # names stay because a provider tag search handles them well.
    work = re.sub(
        r"\b(?:tahun|year|kualitas|quality|durasi|duration|genre|kategori|aktris|artis|pemain|bintang)\b",
        " ",
        work,
    )
    work = re.sub(r"\s+", " ", work).strip(" -_:,;.")
    search_query = normalize_text(work)
    if len(search_query) < 2:
        search_query = normalize_text(original)

    return {
        "original": original,
        "search_query": search_query,
        "year": year or None,
        "quality": quality,
        "duration": duration,
        "genres": genres,
        "actress": actress,
        "notes": notes,
        "has_intent": bool(notes),
    }


def _correct_tokens(text: str) -> Tuple[str, List[Dict[str, str]]]:
    corrections: List[Dict[str, str]] = []
    tokens: List[str] = []
    for token in text.split():
        if len(token) < 4 or not token.isalpha() or token in _QUERY_LEXICON:
            tokens.append(token)
            continue
        match = difflib.get_close_matches(
            token, _QUERY_LEXICON_SORTED, n=1, cutoff=0.80
        )
        if not match:
            tokens.append(token)
            continue
        candidate = match[0]
        ratio = difflib.SequenceMatcher(None, token, candidate).ratio()
        if ratio < 0.80:
            tokens.append(token)
            continue
        corrections.append({"from": token, "to": candidate})
        tokens.append(candidate)
    return " ".join(tokens), corrections


def expand_queries(query: Any) -> Dict[str, Any]:
    """Return up to two provider queries, typo-corrected and synonym-expanded."""
    original = normalize_text(query)
    if not original:
        return {
            "original": "",
            "corrected": "",
            "typo_fixed": False,
            "corrections": [],
            "variant": "",
            "queries": [],
            "notes": [],
            "summary": "",
        }

    corrected, corrections = _correct_tokens(original)
    base = corrected or original
    variant = ""
    variant_note = ""
    for phrase in sorted(_QUERY_VARIANTS, key=lambda row: (-len(row), row)):
        if not _padded(base, phrase):
            continue
        for alternative in _QUERY_VARIANTS[phrase]:
            normalized = normalize_text(alternative)
            if normalized and normalized != normalize_text(phrase):
                variant = re.sub(
                    rf"(?<!\w){re.escape(normalize_text(phrase))}(?!\w)",
                    normalized,
                    base,
                    count=1,
                )
                variant_note = f"{normalize_text(phrase)} → {normalized}"
                break
        if variant:
            break

    queries: List[str] = []
    for candidate in (base, variant, original if corrected != original else ""):
        cleaned = " ".join(candidate.split())
        if cleaned and cleaned not in queries:
            queries.append(cleaned)
        if len(queries) >= MAX_QUERY_VARIANTS:
            break

    notes: List[str] = []
    for row in corrections:
        notes.append(f"ejaan: {row['from']} → {row['to']}")
    if variant_note:
        notes.append(f"variasi: {variant_note}")
    summary = " · ".join(notes)
    return {
        "original": original,
        "corrected": corrected if corrected != original else "",
        "typo_fixed": bool(corrections),
        "corrections": corrections,
        "variant": variant,
        "queries": queries,
        "notes": notes,
        "summary": summary,
    }


def quality_of(item: Dict[str, Any]) -> Tuple[str, int]:
    explicit = str(item.get("quality") or "").strip()
    if explicit:
        upper = explicit.upper()
        if "4K" in upper or "2160" in upper or "UHD" in upper:
            return "4K", 4
        if "1080" in upper or "FHD" in upper:
            return "1080p", 3
        if "720" in upper:
            return "720p", 2
        if upper == "HD":
            return "HD", 1
        if upper == "SD" or "480" in upper or "360" in upper:
            return "SD", 0
    tags = item.get("tags") if isinstance(item.get("tags"), (list, tuple)) else []
    text = " ".join([str(item.get("title") or "")] + [str(tag or "") for tag in tags])
    for label, rank, pattern in _QUALITY_PATTERNS:
        if pattern.search(text):
            return label, rank
    return "", -1


def _recency(published: Any) -> Tuple[float, str]:
    text = str(published or "").strip()
    if not text:
        return 0.25, ""
    match = _DATE_RE.search(text)
    if not match:
        return 0.25, ""
    try:
        when = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return 0.25, ""
    days = (date.today() - when).days
    if days < 0:
        return 0.55, "mendatang"
    if days <= 7:
        return 1.0, "baru"
    if days <= 30:
        return 0.9, "baru"
    if days <= 90:
        return 0.72, "3 bulan"
    if days <= 365:
        return 0.5, "tahun ini"
    if days <= 730:
        return 0.3, "2 tahun"
    return 0.15, str(match.group(1))


def _host(row: Optional[Dict[str, Any]]) -> Tuple[float, str, str]:
    if not row:
        return 0.6, "", ""
    status = str(row.get("status") or "")
    score = {
        "ok": 1.0,
        "search_only": 0.72,
        "cooldown": 0.2,
        "blocked": 0.0,
        "disabled": 0.0,
    }.get(status, 0.5)
    rate = row.get("success_rate")
    if isinstance(rate, (int, float)) and row.get("samples"):
        score *= 0.5 + (max(0, min(100, float(rate))) / 200.0)
    failures = int(row.get("failures") or 0)
    if failures:
        score -= min(0.4, failures * 0.1)
    return _clamp(score), status, str(row.get("label") or "")


def _availability(item: Dict[str, Any]) -> Tuple[float, str]:
    webdl = str(item.get("webdl") or "").lower()
    if webdl == "ok":
        return 1.0, "WebDL"
    if webdl == "conditional":
        return 0.65, "WebDL?"
    if webdl == "unsupported":
        return 0.15, "tanpa WebDL"
    return 0.25, ""


def _token_hits(terms: Sequence[str], text: str) -> List[str]:
    tokens = text.split()
    hits: List[str] = []
    for term in terms:
        if term in tokens or any(
            len(term) >= 4 and token.startswith(term) for token in tokens
        ):
            hits.append(term)
    return hits


def _intent_details(item: Dict[str, Any], intent: Dict[str, Any]) -> Dict[str, Any]:
    title = normalize_text(item.get("title") or "")
    tags = normalize_text(" ".join(str(tag) for tag in (item.get("tags") or [])))
    text = f" {title} {tags} "
    year = intent.get("year") or 0
    title_year = _first_year(title)
    published_year = _first_year(item.get("published"))
    details: Dict[str, Any] = {
        "year": None,
        "quality": None,
        "duration": None,
        "genres": [],
        "actress": None,
    }
    if year:
        details["year"] = bool(title_year == year or published_year == year)
    quality = intent.get("quality")
    item_quality, item_rank = quality_of(item)
    if quality:
        details["quality"] = bool(item_rank >= int(quality.get("rank") or 0)) if item_rank >= 0 else None
    duration = intent.get("duration")
    if duration:
        seconds = int(item.get("duration_sec") or 0)
        if seconds > 0:
            low = int(duration.get("min_sec") or 0)
            high = int(duration.get("max_sec") or 0)
            details["duration"] = bool((not low or seconds >= low) and (not high or seconds <= high))
        else:
            details["duration"] = None
    for genre in intent.get("genres") or []:
        phrase = normalize_text(genre.get("id") or "")
        candidates = _GENRE_FAMILY.get(phrase, (phrase,)) if phrase else ()
        if any(_padded(text, candidate) for candidate in candidates):
            label = normalize_genre_label(genre.get("label") or phrase)
            if label and label not in details["genres"]:
                details["genres"].append(label)
    actress = intent.get("actress")
    if actress:
        name_tokens = normalize_text(actress.get("name") or "").split()
        details["actress"] = bool(
            name_tokens and all(_token_hits([token], text) for token in name_tokens)
        )
    return details


def fits_intent(item: Dict[str, Any], intent: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    """Hard-filter only when the item has a known value that contradicts intent."""
    details = _intent_details(item, intent)
    quality = intent.get("quality")
    item_quality, item_rank = quality_of(item)
    if quality and item_rank >= 0 and item_rank < int(quality.get("rank") or 0):
        return False, details
    duration = intent.get("duration")
    if duration:
        seconds = int(item.get("duration_sec") or 0)
        if seconds > 0:
            low = int(duration.get("min_sec") or 0)
            high = int(duration.get("max_sec") or 0)
            if (low and seconds < low) or (high and seconds > high):
                return False, details
    return True, details


def _relevance(
    item: Dict[str, Any], terms: Sequence[str], intent: Dict[str, Any]
) -> Tuple[float, List[str], Dict[str, Any]]:
    title = normalize_text(item.get("title") or "")
    tags = normalize_text(" ".join(str(tag) for tag in (item.get("tags") or [])))
    text = f" {title} {tags} "
    reasons: List[str] = []
    if terms:
        hits = _token_hits(terms, text)
        coverage = len(hits) / len(terms)
        phrase = f" {' '.join(terms)} " in text
        score = 0.75 * coverage + (0.25 if phrase else 0.0)
        if hits:
            reasons.append(f"cocok {len(hits)}/{len(terms)} kata")
    else:
        score = 0.55
    indo = item.get("indo_match") or {}
    indo_norm = min(1.0, max(0.0, float(indo.get("score") or 0) / 8.0))
    score = max(score, 0.35 * indo_norm)

    details = _intent_details(item, intent)
    if intent.get("year"):
        title_year = _first_year(title)
        published_year = _first_year(item.get("published"))
        if title_year == intent["year"] or published_year == intent["year"]:
            score += 0.05
            reasons.append(f"tahun {intent['year']}")
        elif title_year or published_year:
            score -= 0.04
    for genre in intent.get("genres") or []:
        if genre.get("label") in details.get("genres", []):
            score += 0.04
            reasons.append(f"genre {genre['label']}")
    actress = intent.get("actress")
    if actress:
        if details.get("actress"):
            score += 0.08
            reasons.append(f"aktris {actress['name']}")
        else:
            score -= 0.05
    duration = intent.get("duration") or {}
    target = int(duration.get("target_sec") or 0)
    seconds = int(item.get("duration_sec") or 0)
    if target and seconds > 0:
        score += 0.04 * (1.0 - min(1.0, abs(seconds - target) / target))
    return _clamp(score), reasons, details


def score_item(
    item: Dict[str, Any],
    terms: Sequence[str],
    intent: Dict[str, Any],
    host_row: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Attach relevance/quality/recency/host/availability scores to one item."""
    quality, quality_rank = quality_of(item)
    quality_score = 0.15 if quality_rank < 0 else (quality_rank + 1) / 5.0
    recency_score, recency_label = _recency(item.get("published"))
    host_score, host_status, host_label = _host(host_row)
    availability_score, availability_label = _availability(item)
    relevance_score, reasons, details = _relevance(item, terms, intent)

    score = (
        0.45 * relevance_score
        + 0.20 * quality_score
        + 0.15 * recency_score
        + 0.12 * host_score
        + 0.08 * availability_score
    )
    reasons.insert(0, f"relevansi {relevance_score:.2f}")
    if quality:
        reasons.append(quality)
    if recency_label:
        reasons.append(f"kebaruan {recency_label}")
    if host_status:
        reasons.append(f"host {host_status}")
    if availability_label:
        reasons.append(availability_label)

    if quality:
        item["quality"] = quality
    else:
        item.pop("quality", None)
    item["quality_rank"] = quality_rank
    item["relevance_score"] = round(relevance_score, 3)
    item["quality_score"] = round(quality_score, 3)
    item["recency_score"] = round(recency_score, 3)
    item["host_score"] = round(host_score, 3)
    item["availability_score"] = round(availability_score, 3)
    item["finder_score"] = round(_clamp(score), 3)
    item["finder_reasons"] = reasons[:6]
    item["provider_status"] = host_status
    item["provider_label"] = host_label or item.get("site_label") or item.get("provider") or ""
    item.setdefault("link_status", "unchecked")
    item.setdefault("dead_link", False)
    if host_row:
        item["provider_success_rate"] = host_row.get("success_rate")
        item["provider_cooldown_seconds"] = host_row.get("cooldown_seconds")
    item["intent_match"] = details
    return item


def apply_link_status(item: Dict[str, Any], status: str) -> None:
    """Mark one item alive/dead/unknown; dead links lose ranking weight."""
    status = str(status or "unchecked").lower()
    previous = str(item.get("link_status") or "unchecked").lower()
    item["link_status"] = status
    item["dead_link"] = status == "dead"
    if status == previous and status != "unchecked":
        return
    if status == "dead":
        item["finder_score"] = round(max(0.0, float(item.get("finder_score") or 0) - 0.35), 3)
        reasons = item.get("finder_reasons")
        if isinstance(reasons, list):
            reasons.insert(0, "link mati")
            item["finder_reasons"] = reasons[:6]
    elif status == "alive":
        item["finder_score"] = round(min(1.0, float(item.get("finder_score") or 0) + 0.03), 3)


def _reset_link_cache() -> None:
    with _LINK_CACHE_LOCK:
        _LINK_CACHE.clear()


def _cache_get(url: str, now: float) -> str:
    with _LINK_CACHE_LOCK:
        entry = _LINK_CACHE.get(url)
    if not entry:
        return ""
    saved_at, status = entry
    ttl = LINK_CACHE_TTL_UNKNOWN if status == "unknown" else LINK_CACHE_TTL
    return status if now - saved_at < ttl else ""


def _cache_put(url: str, status: str, now: float) -> None:
    with _LINK_CACHE_LOCK:
        if len(_LINK_CACHE) >= LINK_CACHE_MAX:
            oldest = min(_LINK_CACHE, key=lambda key: _LINK_CACHE[key][0])
            _LINK_CACHE.pop(oldest, None)
        _LINK_CACHE[url] = (now, status)


def _probe_one(url: str) -> str:
    """HEAD one release page; only an explicit 404/410 counts as dead.

    Bot walls, rate limits, and 5xx answers are reported as ``unknown`` because
    they do not prove the page is gone.  Nothing here bypasses a gate or a
    challenge; the request is a single ordinary HEAD with a short timeout.
    """
    headers = {"User-Agent": discovery.USER_AGENT, "Accept": "text/html,*/*;q=0.8"}
    try:
        response = requests.head(
            url, allow_redirects=True, timeout=LINK_TIMEOUT, headers=headers
        )
        if response.status_code in {405, 501}:
            response.close()
            response = requests.get(
                url,
                allow_redirects=True,
                timeout=LINK_TIMEOUT,
                headers=headers,
                stream=True,
            )
        code = int(response.status_code)
        response.close()
    except RequestException:
        return "unknown"
    if code in {404, 410}:
        return "dead"
    if 200 <= code < 400:
        return "alive"
    return "unknown"


def probe_links(
    items: Sequence[Dict[str, Any]],
    limit: int = LINK_PROBE_LIMIT,
    url_safe: Optional[Callable[[Dict[str, Any]], str]] = None,
) -> int:
    """Check a small, cached sample of release pages, best effort.

    Only pages whose URL passes the caller's allowlist are contacted (by
    default the adult discovery allowlist; the Indo finder passes its own site
    allowlist).  Three URLs per request keeps the extra traffic negligible, and
    results are reused for six hours so paging does not probe the same page
    again.  The return value counts items whose status was resolved.
    """
    now = time.time()
    selected: List[Tuple[Dict[str, Any], str]] = []
    for item in items:
        if len(selected) >= max(0, limit):
            break
        provider = str(item.get("provider") or "")
        if url_safe is not None:
            safe_url = str(url_safe(item) or "")
        else:
            safe_url = discovery._safe_page_url(item.get("page_url"), provider)
        if not safe_url:
            continue
        cached = _cache_get(safe_url, now)
        if cached:
            apply_link_status(item, cached)
        selected.append((item, safe_url))

    pending = [
        (item, url)
        for item, url in selected
        if not _cache_get(url, now)
    ]
    if not pending:
        return len(selected)

    resolved = 0
    workers = min(3, len(pending))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_probe_one, url): (item, url) for item, url in pending}
        for future in as_completed(futures):
            item, url = futures[future]
            try:
                status = str(future.result() or "unknown").lower()
            except Exception:
                status = "unknown"
            _cache_put(url, status, time.time())
            apply_link_status(item, status)
            resolved += 1
    return resolved


def _canonical_title_tokens(value: Any) -> List[str]:
    raw = str(value or "")
    raw = _TITLE_DURATION_RE.sub(" ", raw)
    raw = _TITLE_EPISODE_RE.sub(" ", raw)
    raw = _TITLE_CLOCK_RE.sub(" ", raw)
    text = normalize_text(raw)
    tokens: List[str] = []
    for token in text.split():
        if token in _TITLE_NOISE or _TITLE_QUALITY_RE.match(token):
            continue
        tokens.append(token)
    return tokens


def canonical_title(value: Any) -> str:
    return " ".join(_canonical_title_tokens(value))


def _title_numbers(tokens: Iterable[str]) -> frozenset:
    return frozenset(token for token in tokens if token.isdigit())


def title_similarity(left: Any, right: Any) -> float:
    left_tokens = _canonical_title_tokens(left)
    right_tokens = _canonical_title_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    left_set, right_set = set(left_tokens), set(right_tokens)
    inter = len(left_set & right_set)
    if not inter:
        return 0.0
    containment = inter / min(len(left_set), len(right_set))
    jaccard = inter / len(left_set | right_set)
    sequence = difflib.SequenceMatcher(
        None, " ".join(left_tokens), " ".join(right_tokens)
    ).ratio()
    return max(containment, jaccard, sequence)


def thumb_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    path = parts.path.strip("/").lower()
    return path or parts.netloc.lower()


def same_release(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    """Best-effort cross-provider identity: title, duration, and thumbnail.

    Fuzzy title matching only merges when a duration is known on both sides or
    the thumbnail path is identical.  A bare title match is not enough: tube
    providers often reuse generic titles such as "Indonesian Viral" for
    different videos.
    """
    left_url = str(left.get("page_url") or "")
    right_url = str(right.get("page_url") or "")
    if left_url and left_url == right_url:
        return True
    left_tokens = _canonical_title_tokens(left.get("title"))
    right_tokens = _canonical_title_tokens(right.get("title"))
    if not left_tokens or not right_tokens:
        return False
    if _title_numbers(left_tokens) != _title_numbers(right_tokens):
        return False
    similarity = title_similarity(left.get("title"), right.get("title"))
    left_duration = int(left.get("duration_sec") or 0)
    right_duration = int(right.get("duration_sec") or 0)
    both_known = left_duration > 0 and right_duration > 0
    difference = abs(left_duration - right_duration)
    duration_ok = not both_known or difference <= max(3, int(min(left_duration, right_duration) * 0.01))
    same_thumb = bool(thumb_key(left.get("thumb"))) and thumb_key(left.get("thumb")) == thumb_key(right.get("thumb"))
    shortest = min(len(left_tokens), len(right_tokens))
    if both_known and difference > 8:
        return False
    if same_thumb and similarity >= 0.55 and duration_ok:
        return True
    if both_known and duration_ok and similarity >= 0.90 and shortest >= 2:
        return True
    if both_known and duration_ok and similarity >= 0.97 and shortest >= 3 and difference <= 3:
        return True
    if similarity >= 0.99 and duration_ok and shortest >= 5:
        return True
    return False