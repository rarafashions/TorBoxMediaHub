"""Single title-naming policy for TorBox Media Hub.

This module is the one authoritative implementation of the title rules in
``docs/TMH_TITLE_NAMING.md`` (N1-N9). It is pure: no network, database, or
provider calls, so it is safe to call from parsing, classification, import,
and identity helpers.

Two entry points:

* ``clean_title(value)`` - turns a filename/folder/title into the display and
  search title (rules N1-N7). It is idempotent: ``clean_title(clean_title(x))``
  equals ``clean_title(x)``.
* ``fold_identity_title(value)`` - folds a title into the fallback identity key
  (rule N8): NFKC, casefold, strip diacritics, ``&`` -> ``and``, punctuation to
  spaces, collapse whitespace. The leading article is kept.

Known release-group brackets are resolved lazily from ``metadata_engine`` so
this module can be imported from ``metadata_engine`` itself without a cycle.
"""
from __future__ import annotations

import os
import re
import unicodedata
from datetime import datetime

MAX_RELEASE_YEAR = datetime.now().year + 2
_YEAR_TOKEN = rf"(?:19\d\d|20[0-2]\d)"
_MEDIA_EXT_RE = re.compile(
    r"(?i)\.(?:mp4|mkv|avi|mov|wmv|flv|webm|m4v|ts|m2ts|iso|mpg|mpeg|srt|ass|ssa|vtt|sub)$"
)

# Technical / release / edition tokens (lower-case, matched case-insensitively).
_TECH_TOKENS = frozenset({
    "1080p", "720p", "2160p", "480p", "4k", "8k",
    "uhdrdv", "uhdh drdv", "uhdhdr", "uhddv", "uhd", "hdr10+", "hdr10", "hdr",
    "dv", "dovi", "dolbyvision", "dolby vision",
    "web-dl", "webdl", "webrip", "bluray", "blu-ray", "bdrip", "dvdrip",
    "hdrip", "remux", "cam", "hdts", "telesync", "workprint", "remastered",
    "readnfo", "nuked", "proper", "repack", "extended", "theatrical", "unrated",
    "amzn", "nf", "netflix", "dsnp", "hmax", "atvp", "bcore", "pcok", "hulu",
    "x264", "x265", "h264", "h265", "hevc", "av1", "10bit", "8bit",
    "aac", "ac3", "eac3", "ddp", "dd", "truehd", "dts", "dtshd", "flac",
    "atmos", "xxx", "multi", "dual", "dubbed", "subbed", "esub", "esubs",
    "hd", "mp4", "mkv", "avi", "wmv", "webrip", "web",
})
_LANGUAGE_TOKENS = frozenset({
    "ita", "eng", "spa", "fre", "ger", "rus", "hin", "ind", "lat", "jpn", "kor",
    "cz", "cze", "sk", "slo", "en",
})
_EDITION_MARKERS = frozenset({
    "extended", "theatrical", "unrated", "remastered", "directors", "director's",
    "cut", "edition", "final",
})
# Bracketed short uppercase tokens that are genuine titles, not release groups.
_BRACKET_TITLE_ALLOWLIST = frozenset({"rec", "rec2", "rec 2"})

_SPLIT_RE = re.compile(
    r"(?:^|\s)(?:"
    r"(?i:S\d{1,2}\s*E\d{1,4}|"
    r"\d{1,2}x\d{1,4}|"
    r"S\d{1,2}|"
    r"Season\s*\d+|"
    r"Episode\s*\d+|"
    r"Ep\.?\s*\d+|"
    r"1080p|720p|2160p|480p|4K|8K|"
    r"UHDRDV|UHDHDRDV|UHDHDR|UHDDV|UHD|HDR10\+?|HDR|DV|DoVi|DolbyVision|"
    r"WEB-?DL|WEBRip|BluRay|BDRip|DVDRip|HDRip|REMUX|CAM|HDTS|TELESYNC|WORKPRINT|"
    r"REMASTERED|READNFO|NUKED|"
    r"AMZN|NF|NETFLIX|DSNP|HMAX|ATVP|BCORE|PCOK|HULU|"
    r"x264|x265|H\s*264|H\s*265|HEVC|AV1|10bit|8bit|"
    r"AAC(?:\d+(?:\s+\d+)?)?|AC3|EAC3|DDP(?:\d+(?:\s+\d+)?)?|DD(?:\d+(?:\s+\d+)?)?|"
    r"TrueHD|DTS(?:HD)?|FLAC|ATMOS|"
    r"(?:ITA|ENG|SPA|FRE|GER|RUS|HIN|IND|LAT|JPN|KOR|CZ|CZE|SK|SLO|EN)"
    r"(?:[-+._ ](?:ITA|ENG|SPA|FRE|GER|RUS|HIN|IND|LAT|JPN|KOR|CZ|CZE|SK|SLO|EN))*|"
    r"XXX|MULTI|DUAL|DUBBED|SUBBED|PROPER|REPACK|EXTENDED|THEATRICAL|UNRATED)"
    r")(?:$|\s|-)"
)
# A hyphen-attached trailing release group is only stripped when release
# context exists (digit before the hyphen, e.g. "Movie 2025-FLUX"). This keeps
# hyphenated titles such as SPIDER-MAN and X-MEN intact.
_TRAILING_GROUP_RE = re.compile(r"(?<=\d)-[A-Z0-9]{2,12}$")
_TRAILING_EPISODE_RE = re.compile(r"\s+-\s*\d{1,4}(?:v\d+)?$")
_TRAILING_EDITION_RE = re.compile(
    r"(?i)\s+\b(?:final cut|director'?s? cut|extended cut|extended edition|"
    r"theatrical cut|unrated cut|remastered edition)\b.*$"
)
_TRAILING_RQ_RE = re.compile(r"(?i)\s+rq$")
_WATERMARK_RE = re.compile(
    r"(?i)^\s*(?:www\.[a-z0-9.-]+\.[a-z]{2,6}|[a-z0-9-]+\.(?:org|com|net|io|cc|tv|me|xyz|club|site|top))"
    r"\s*(?:[-–—:@|]+|\s+)"
)
_BRACKET_RE = re.compile(r"\[([^\]]*)\]|\(([^\)]*)\)")
_YEAR_ONLY_RE = re.compile(rf"^{_YEAR_TOKEN}$")
_HASH_RE = re.compile(r"(?i)^(?:[0-9a-f]{8,}|(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{8,})$")
_UPPER_ONLY_RE = re.compile(r"^(?=.*[A-Z])[A-Z0-9 '&!.:-]{2,12}$")
_GROUP_SUFFIX_RE = re.compile(r"(?i)(?:raws|subs|fansub|encodes?|rips?|team|group)$")
_TECH_UNIT_RE = re.compile(r"(?i)\b\d+(?:\.\d+)?(?:kbps|mbps|gb|mb|fps)\b|\b\d\.\d\b")


def strip_media_extension(value: str) -> str:
    return _MEDIA_EXT_RE.sub("", str(value or ""))


def _known_groups() -> frozenset:
    try:
        import metadata_engine as meta_eng
        return frozenset(str(g).strip().lower() for g in getattr(meta_eng, "ANIME_FANSUB_GROUPS", ()))
    except Exception:
        return frozenset()


def _bracket_is_noise(content: str, known_groups: frozenset) -> bool:
    raw = (content or "").strip()
    if not raw:
        return True
    low = re.sub(r"[._-]+", " ", raw.lower()).strip()
    if low in known_groups or low in _TECH_TOKENS:
        return True
    norm = re.sub(r"[^a-z0-9+ ]+", " ", low)
    norm = " ".join(norm.split())
    if norm in _BRACKET_TITLE_ALLOWLIST:
        return False
    if norm and norm not in ("rec 2",) and _YEAR_ONLY_RE.match(norm):
        return True
    tokens = [t for t in re.split(r"\s+", norm) if t]
    if tokens and all(t in _TECH_TOKENS or t in _LANGUAGE_TOKENS for t in tokens):
        return True
    if re.fullmatch(r"[a-z]{2,12}", norm) and _GROUP_SUFFIX_RE.search(norm):
        return True
    if _HASH_RE.match(re.sub(r"[\s._-]+", "", raw)):
        # Hash/crc bracket (e.g. [ABCD1234]); short numeric titles like (500)
        # are not hashes because they contain no letters.
        return True
    if _UPPER_ONLY_RE.match(raw) and norm not in _BRACKET_TITLE_ALLOWLIST:
        return True
    # Technical payload brackets such as "(DD+5.1 - 640Kbps)" or "[1080p]".
    stripped = _TECH_UNIT_RE.sub(" ", norm)
    leftover = [
        t for t in re.split(r"[\s+\-]+", stripped)
        if t and t not in _TECH_TOKENS and t not in _LANGUAGE_TOKENS and not t.isdigit()
    ]
    if not leftover and _TECH_UNIT_RE.search(norm):
        return True
    return False


def _process_brackets(text: str, keep_brackets: bool, known_groups: frozenset) -> str:
    def repl(match: re.Match) -> str:
        square = match.group(1)
        paren = match.group(2)
        content = square if square is not None else (paren or "")
        if not keep_brackets or _bracket_is_noise(content, known_groups):
            return " "
        if square is not None:
            # Square brackets are labels; the title text inside is kept but the
            # brackets themselves are dropped: "[REC]2" -> "REC 2".
            return f" {content.strip()} "
        return f" ({content.strip()}) "

    return _BRACKET_RE.sub(repl, text)


def _strip_release_year(text: str) -> str:
    """Strip release years while keeping a year-only title.

    "Nosferatu 1922" -> "Nosferatu", "1917 2019" -> "1917", "2012 2009" ->
    "2012", "1917" -> "1917", "2012" -> "2012".
    """
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    upper_year = rf"(?:19\d\d|20[0-2]\d)"
    stripped = re.sub(rf"^(.+?)\s+{upper_year}$", r"\1", cleaned)
    if stripped:
        cleaned = stripped
    return cleaned.strip(" -_") or cleaned


def clean_title(value: str, *, keep_brackets: bool = True) -> str:
    """Apply rules N1-N7/N9 and return a display/search-ready title.

    ``keep_brackets=False`` drops all bracketed content entirely (used by the
    pack/site-rip parent title rule, where brackets are studio/group labels).
    """
    base = strip_media_extension(value or "").strip()
    if not base:
        return ""
    text = _WATERMARK_RE.sub(" ", base)
    known_groups = _known_groups()
    text = _process_brackets(text, keep_brackets, known_groups)
    text = re.sub(r"[._]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""

    # Cut at the first release/episode token; everything after is metadata.
    cut = _SPLIT_RE.split(text)
    text = cut[0] if cut else text
    # Episode suffixes: "Show - 12", "Show - 1085", "Show - 12v2".
    text = _TRAILING_EPISODE_RE.sub("", text)
    # Edition markers at the tail ("Blade Runner 2049 Final Cut").
    edition_stripped = _TRAILING_EDITION_RE.sub("", text)
    if edition_stripped.strip(" -_"):
        text = edition_stripped
    # Trailing hyphen-attached release group only with digit context.
    text = _TRAILING_GROUP_RE.sub("", text.strip())
    text = _TRAILING_RQ_RE.sub("", text)
    text = _strip_release_year(text)
    # Leading release year ("2024 Title ..."); never for a year-only title.
    text = re.sub(rf"^(?:19\d\d|20[0-2]\d)\s+(.+)$", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip(" -_")
    return text or base


def fold_identity_title(value: str) -> str:
    """Rule N8: canonical folding for fallback identity keys only."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )
    text = text.replace("&", " and ")
    text = re.sub(r"[\W_]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())
