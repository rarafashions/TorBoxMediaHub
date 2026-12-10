"""Phase 7.1 conservative subtitle candidate matching and diagnostics.

This module never declares a subtitle a guaranteed match. It scores provider metadata,
rejects only explicit language/season/episode/year conflicts, and exposes reasons.
"""
from __future__ import annotations
import re
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Tuple

_WORD_RE = re.compile(r"[a-z0-9]+", re.I)
_SOURCE_GROUPS = {
    "web": {"web", "webdl", "webrip", "amzn", "nf", "dsnp", "hmax", "atvp"},
    "bluray": {"bluray", "bdrip", "brrip", "remux", "bd"},
    "hdtv": {"hdtv", "pdtv", "tvrip"},
    "dvd": {"dvdrip", "dvd", "dvdscr"},
    "cam": {"cam", "hdcam", "ts", "telesync", "tc"},
}
_NAME_NOISE = {
    "2160p", "4k", "1080p", "720p", "576p", "480p", "360p",
    "uhd", "fhd", "hd", "sd", "proper", "repack", "extended",
    "uncut", "remastered", "limited", "complete", "season", "episode",
    "web", "webdl", "webrip", "bluray", "brrip", "bdrip", "remux",
    "hdtv", "pdtv", "dvdrip", "dvd", "cam", "hdcam", "ts", "tc",
    "x264", "x265", "h264", "h265", "hevc", "av1", "aac", "ac3",
    "dts", "truehd", "atmos", "hdr", "dv", "10bit", "8bit",
    "multi", "dual", "audio", "dubbed", "sub", "subs", "subtitle",
    "english", "indonesian", "indonesia", "eng", "ind", "en", "id",
}


def _tokens(value: Any) -> set[str]:
    return {x for x in _WORD_RE.findall(str(value or "").lower()) if len(x) > 1}


def normalized_name_tokens(value: Any) -> set[str]:
    """Return identity-bearing release tokens, excluding technical suffix noise."""
    text = re.sub(
        r"\.(?:mkv|mp4|avi|mov|webm|srt|ass|ssa|vtt|sub)$", "", str(value or "").strip(),
        flags=re.I,
    )
    text = text.replace("web-dl", "webdl").replace("blu-ray", "bluray")
    return {
        token for token in _tokens(text)
        if token not in _NAME_NOISE
        and not re.fullmatch(r"\d{3,4}p", token)
        and not re.fullmatch(r"(?:19|20)\d{2}", token)
    }


def release_name_match_score(expected: Any, candidate: Any) -> Tuple[float, List[str]]:
    """Score two media/subtitle names after removing release-only decoration."""
    wanted = normalized_name_tokens(expected)
    got = normalized_name_tokens(candidate)
    if not wanted or not got:
        return 0.0, ["name_metadata_missing"]
    overlap = len(wanted & got) / max(1, min(len(wanted), len(got)))
    wanted_text = " ".join(sorted(wanted))
    got_text = " ".join(sorted(got))
    sequence = SequenceMatcher(None, wanted_text, got_text).ratio()
    score = max(overlap, sequence)
    reasons = ["name_match"] if score >= 0.55 else ["weak_name_match"]
    return round(score, 3), reasons


def _extract_source_family(value: Any) -> set[str]:
    toks = _tokens(str(value or "").replace("web-dl", "webdl"))
    return {family for family, aliases in _SOURCE_GROUPS.items() if toks & aliases}


def _extract_release_group(value: Any) -> str:
    stem = re.sub(r"\.(?:mkv|mp4|avi|srt|ass|ssa|vtt|sub)$", "", str(value or "").strip(), flags=re.I)
    m = re.search(r"-([A-Za-z0-9]{2,16})$", stem)
    if m:
        grp = m.group(1).lower()
        if grp not in {"dl", "rip", "x264", "x265", "hevc", "aac", "ac3", "1080p", "720p", "2160p", "480p"}:
            return grp
    bracket = re.match(r"^\s*\[([A-Za-z0-9_-]{2,20})\]", stem)
    return bracket.group(1).lower() if bracket else ""


def _int_or_none(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def evaluate_candidate(candidate: Dict[str, Any], *, title: str = "", title_aliases: Optional[Iterable[str]] = None,
                       year: Any = None,
                       season: Any = None, episode: Any = None,
                       language: Optional[str] = None,
                       release_hint: str = "") -> Dict[str, Any]:
    """Return {accepted, confidence, reasons}; accepted only fails on explicit conflicts."""
    reasons: List[str] = []
    score = 0.50
    requested = (language or "").lower()
    actual = str(candidate.get("SubLanguageID") or candidate.get("ISO639") or "").lower()
    aliases = {"eng": "en", "english": "en", "ind": "id", "indonesian": "id"}
    actual = aliases.get(actual, actual)
    if requested in ("en", "id") and actual:
        if actual != requested:
            return {"accepted": False, "confidence": 0.0, "reasons": ["language_conflict"]}
        score += 0.15
        reasons.append("language_match")
    elif requested:
        reasons.append("language_unconfirmed")

    title_values = [str(title or "").strip()]
    title_values.extend(str(value).strip() for value in (title_aliases or []) if str(value).strip())
    title_values = list(dict.fromkeys(value for value in title_values if value))
    release = " ".join(str(candidate.get(k) or "") for k in
                       ("MovieReleaseName", "MovieName", "SeriesName", "SubFileName"))
    got_tokens = _tokens(release)
    if title_values and got_tokens:
        matches = [
            release_name_match_score(value, release)[0]
            for value in title_values
        ]
        best_match = max(matches, default=0.0)
        if best_match < 0.30:
            return {"accepted": False, "confidence": 0.0, "reasons": ["title_mismatch"]}
        score += min(0.25, best_match * 0.25)
        reasons.append("title_match" if best_match >= 0.55 else "weak_title_overlap")
    else:
        reasons.append("title_metadata_missing")

    requested_year = _int_or_none(year)
    candidate_year = _int_or_none(candidate.get("MovieYear"))
    if requested_year and candidate_year:
        if requested_year != candidate_year:
            return {"accepted": False, "confidence": 0.0, "reasons": ["year_conflict"]}
        score += 0.10
        reasons.append("year_match")

    for key, wanted, label in (("SeriesSeason", season, "season"),
                               ("SeriesEpisode", episode, "episode")):
        w = _int_or_none(wanted)
        got = _int_or_none(candidate.get(key))
        if w is not None and got is not None:
            if w != got:
                return {"accepted": False, "confidence": 0.0, "reasons": [f"{label}_conflict"]}
            score += 0.10
            reasons.append(f"{label}_match")

    if release_hint:
        cand_release = str(candidate.get("MovieReleaseName") or candidate.get("SubFileName") or "")
        hint_families = _extract_source_family(release_hint)
        cand_families = _extract_source_family(cand_release)
        if hint_families and cand_families:
            if hint_families & cand_families:
                score += 0.08
                reasons.append("release_source_match")
            elif ("cam" in cand_families) != ("cam" in hint_families):
                score = max(0.05, score - 0.12)
                reasons.append("release_source_mismatch")
        hint_group = _extract_release_group(release_hint)
        cand_group = _extract_release_group(cand_release)
        if hint_group and cand_group and hint_group == cand_group:
            score += 0.07
            reasons.append("release_group_match")

    return {"accepted": True, "confidence": round(min(score, 1.0), 3), "reasons": reasons or ["metadata_sparse"]}

def rank_candidates(candidates: Iterable[Dict[str, Any]], **expected: Any) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    ranked = []
    for candidate in candidates:
        verdict = evaluate_candidate(candidate, **expected)
        if verdict["accepted"]:
            ranked.append((candidate, verdict))
    return sorted(ranked, key=lambda pair: pair[1]["confidence"], reverse=True)
