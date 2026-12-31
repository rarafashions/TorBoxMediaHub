"""Local keyword classifier for the Indo Discovery category.

No metadata or subtitle services are called here. The classifier evaluates
provider-supplied title, tags, description, canonical page URL, plus the
downloaded file name and parent folder when the caller provides them.

Scoring is field-weighted. Direct identifiers (title, file name, parent folder,
provider tags) count in full; long descriptions, overviews, and URLs count less
because they are easier to stuff with keywords. A phrase is counted once at its
best field, nested phrases such as "bokep" inside "bokep indo" are collapsed,
and weak clues need a second independent clue before they can classify a title.
An explicit Indonesian identity token (Indo/Indonesia/Indonesian) in the title,
tags, or parent folder counts as identity evidence on its own; a hyphenated
compound such as "Indo-European" does not.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Tuple

# Strong terms can classify a result on their own. Explicit Indonesian adult
# vocabulary belongs here: it is regional language evidence and unambiguous in
# the context of this classifier. Ambiguous short labels stay in the supporting
# group and need a second clue.
DEFAULT_KEYWORDS: Dict[str, Dict[str, int]] = {
    "strong": {
        # Regional identity and infidelity vocabulary.
        "binor": 4, "bini orang": 4, "istri orang": 4, "suami orang": 3,
        "bokep indo": 4, "bokep indonesia": 4, "video indo": 4,
        "bahasa indonesia": 4, "cindo": 3, "chindo": 3,
        "di selingkuhi": 3, "diselingkuhi": 3,
        # The infidelity terms are unambiguous Indonesian/Malay regional
        # vocabulary; titles like "lagi selingkuh ..." must land in Indo even
        # when the provider also attaches English adult genre tags.
        "selingkuh": 3, "selingkuhan": 3, "perselingkuhan": 3, "berselingkuh": 3,
        "cinta satu malam": 3,
        # Explicit Indonesian adult vocabulary. These are language-specific
        # terms, not English adult descriptors, so they are strong evidence for
        # the Indo category even when providers tag the scene as generic adult.
        "indonesian porn": 4, "indonesia porn": 4, "indo porn": 4,
        "porn indonesia": 4, "porn indo": 4,
        "panlok": 4, "pan lok": 4,
        "memek": 5, "meki": 4, "pepek": 4, "puki": 4, "itil": 4, "tempik": 4,
        "jilmek": 5, "jilat memek": 5,
        "kontol": 5, "titit": 4,
        "ngentot": 5, "ngentod": 5, "entot": 4, "ngewe": 4, "diewe": 4,
        "colmek": 4,
        "bokep": 4,
        "igo": 3, "koleksi igo": 5, "igo collection": 5, "koleksi igo": 5,
        "sange": 3, "sangean": 3,
        "sepong": 4,
        "crot dalem": 4, "crot dalam": 4,
        "bogel": 3, "bugil": 3, "telanjang": 3,
        "mesum": 3, "sundal": 4, "pelacur": 3, "jablay": 3,
        "open bo": 4, "openbo": 4, "pijat plus": 4,
        "tetek": 3, "toket": 3,
    },
    "supporting": {
        "curhat": 2,
        "indo": 2,
        "indonesia": 2, "indonesian": 2,
        "hijab": 1, "jilbab": 1, "berhijab": 1, "jilbob": 1,
        "lokal": 1, "amatir": 1,
        # Kinship and household roles. These are regional vocabulary, not
        # English adult descriptors, so they stay in the supporting group.
        "janda": 1, "duda": 1, "mertua": 1, "ipar": 1, "keponakan": 1,
        "sepupu": 1, "pembantu": 1, "majikan": 1, "tante": 1, "bos": 1,
        "pasangan": 1, "tetangga": 1, "istri": 1, "suami": 1,
        "pacar": 1, "mantan": 1, "adik": 1, "kakak": 1,
        # Work and social roles.
        "guru": 1, "dosen": 1, "perawat": 1, "bidan": 1, "pramugari": 1,
        "satpam": 1, "ojol": 1, "tukang": 1, "petani": 1, "nelayan": 1,
        "karyawan": 1, "buruh": 1, "pabrik": 1, "tambang": 1,
        "kades": 1, "artis": 1, "selebgram": 1,
        # Settings that are specific to Indonesian housing and daily life.
        # "kos" intentionally stands alone: keeping both "kos" and "anak kos"
        # would count one phrase as two independent clues.
        "kos": 1, "kontrakan": 1, "kampung": 1,
        "sawah": 1, "kebun": 1, "warung": 1, "pasar": 1,
        # Indonesian function words and particles. Two of them already prove the
        # language even when the title has no regional noun.
        "udah": 1, "sudah": 1, "belum": 1, "masih": 1, "tidak": 1,
        "banget": 1, "bgt": 1, "gak": 1, "nggak": 1, "enggak": 1, "tak": 1,
        "aja": 1, "lagi": 1, "sama": 1, "buat": 1, "biar": 1, "juga": 1,
        "ayang": 1, "dari": 1, "kalau": 1, "kalo": 1, "karena": 1, "jadi": 1,
        "emang": 1, "memang": 1, "cuma": 1, "doang": 1, "bikin": 1,
        "bisa": 1, "mau": 1, "harus": 1, "punya": 1, "orang": 1,
        "ini": 1, "itu": 1, "gitu": 1, "gini": 1, "kayak": 1,
        "sih": 1, "deh": 1, "dong": 1, "kok": 1, "nih": 1, "tuh": 1,
        "sampe": 1, "sampek": 1, "mainnya": 1,
        # Address terms that are Indonesian rather than English.
        "mas": 1, "mbak": 1, "kak": 1, "abang": 1, "bapak": 1, "ibu": 1,
        # Regions, ethnic groups, and cities.
        "sunda": 1, "jawa": 1, "batak": 1, "bugis": 1, "madura": 1,
        "banjar": 1, "aceh": 1, "padang": 1, "manado": 1, "ambon": 1,
        "papua": 1, "lombok": 1,
        "jakarta": 1, "bandung": 1, "surabaya": 1, "medan": 1,
        "bali": 1, "semarang": 1, "yogyakarta": 1, "jogja": 1, "malang": 1,
        "makassar": 1, "palembang": 1, "bekasi": 1, "depok": 1,
        "tangerang": 1, "bogor": 1, "cirebon": 1, "jember": 1,
        "banyuwangi": 1, "sukabumi": 1, "cikarang": 1,
        # Context words that are common in Indonesian adult titles but are too
        # ambiguous to pass on their own ("IGO Episode 1", "VCS tutorial").
        "jilat": 2,
        "pantat": 2,
        "perawan": 2,
        "vcs": 2,
        "crot": 2,
        # These are adult in Indonesian usage but also ordinary English words
        # ("ewe" means a female sheep, "E. coli" is a bacterium), so they need a
        # second clue instead of classifying a title on their own.
        "ewe": 2, "coli": 2,
        "abg": 1,
        "anak": 1,
        "cewek": 1, "cowok": 1,
        "cewe": 1, "cantik": 1,
        "pasutri": 2, "pengantin": 1,
        "siswi": 1, "sekolah": 1, "dipaksa": 1,
        "rezeki": 1, "nomplok": 1,
        "tapi": 1, "bareng": 1, "habis": 1, "mandi": 1,
        "muka": 1, "judes": 1, "kenceng": 1, "ngulek": 1,
        "koleksi": 1,
        "pijat": 1,
        "pamer": 1,
        "becek": 1,
        "pesing": 1,
        "lendir": 1,
        "busa": 1, "berbusa": 1,
        "nangis": 1,
        "kejer": 1,
        "dugem": 1,
        "birahi": 1,
        "ukhty": 1, "ukhti": 1, "akhwat": 1,
    },
}

# Strong terms that describe adult content itself, not merely Indonesian
# identity. They are exposed in the verdict so the category guard can tell a
# genuine adult title from a mainstream film with an Indonesian-language plot.
ADULT_KEYWORDS = frozenset({
    "bokep", "bokep indo", "bokep indonesia", "video indo",
    "indonesian porn", "indonesia porn", "indo porn", "porn indonesia", "porn indo",
    "panlok", "pan lok", "memek", "meki", "pepek", "puki", "itil", "tempik",
    "jilmek", "jilat memek", "kontol", "titit", "ngentot", "ngentod", "entot", "ngewe",
    "ewe", "diewe", "colmek", "coli", "igo", "koleksi igo", "igo collection",
    "sange", "sangean", "sepong", "crot dalem", "crot dalam",
    "bogel", "bugil", "telanjang", "mesum", "sundal", "pelacur", "jablay",
    "open bo", "openbo", "pijat plus", "tetek", "toket",
})

# Provider SEO often stuffs "Indonesian porn" into the file name or parent
# folder of a JAV release that also carries a valid production code. The claim
# is meaningful in a real title or provider tag, but not as file-name spam.
_FIELD_LIMITED_KEYWORDS: Dict[str, frozenset] = {
    "indonesian porn": frozenset({"title", "tags"}),
    "indonesia porn": frozenset({"title", "tags"}),
    "indo porn": frozenset({"title", "tags"}),
    "porn indonesia": frozenset({"title", "tags"}),
    "porn indo": frozenset({"title", "tags"}),
}

# How much a clue in each field contributes. Title and file name describe the
# scene directly; provider tags and the parent folder are equally direct. Long
# descriptions and overviews are easier to keyword-stuff, so they count less.
# Taking the maximum per phrase also prevents a title repeated as a file name or
# as the description from being counted twice.
_FIELD_WEIGHTS: Tuple[Tuple[str, float], ...] = (
    ("title", 1.0),
    ("filename", 1.0),
    ("tags", 1.0),
    ("parent_name", 1.0),
    ("description", 0.6),
    ("overview", 0.6),
    ("original_url", 0.8),
    ("url", 0.8),
)
_FIELD_WEIGHT_MAP: Dict[str, float] = dict(_FIELD_WEIGHTS)
_DIRECT_FIELDS = frozenset({"title", "filename", "tags", "parent_name"})
# An explicit regional identity word in the title, tags, or parent folder is
# strong enough on its own. The file name is deliberately excluded: provider SEO
# often stuffs "Indonesian" into JAV file names. Hyphenated compounds such as
# "Indo-European" or "Indo-China" are not identity claims.
_IDENTITY_RAW_PATTERN = re.compile(
    r"(?i)(?<![a-z0-9-])(?:indonesian|indonesia|indo)(?![a-z0-9-])"
)
_IDENTITY_FIELDS = ("title", "tags", "parent_name")

# Indonesian titles routinely attach possessive and emphatic suffixes to a
# base word ("tetangganya", "jandanya", "tantenya"). Exact phrase matching
# misses all of them, so every dictionary phrase also accepts these suffixes.
_SUFFIX_VARIANTS = ("nya", "ku", "mu", "lah", "kah", "pun")


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"[_./\\-]+", " ", text)
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


# Surface form -> (base phrase, group, weight, allowed fields). Built once so
# classifying many items never re-normalizes the dictionary or scans every
# phrase against every field. Suffix variants are pre-registered instead of
# generated per call.
_PHRASE_INDEX: Dict[str, Tuple[str, str, int, Any]] = {}
_MAX_PHRASE_WORDS = 1


def _build_phrase_index() -> None:
    global _MAX_PHRASE_WORDS
    index: Dict[str, Tuple[str, str, int, Any]] = {}
    max_words = 1
    for group, entries in DEFAULT_KEYWORDS.items():
        for phrase, weight in entries.items():
            base = normalize_text(phrase)
            if not base:
                continue
            allowed_fields = _FIELD_LIMITED_KEYWORDS.get(phrase)
            max_words = max(max_words, len(base.split()))
            for surface in (base, *(f"{base}{suffix}" for suffix in _SUFFIX_VARIANTS)):
                existing = index.get(surface)
                if existing is None or (len(base), weight) > (len(existing[0]), existing[2]):
                    index[surface] = (base, group, weight, allowed_fields)
    _PHRASE_INDEX.clear()
    _PHRASE_INDEX.update(index)
    _MAX_PHRASE_WORDS = max_words


_build_phrase_index()


def _contains_phrase(text: str, phrase: str) -> bool:
    # Word-boundary-like matching prevents e.g. 'bali' matching inside a longer word.
    return f" {normalize_text(phrase)} " in f" {text} "


def _has_explicit_indo_identity(item: Dict[str, Any]) -> bool:
    """True when title/tags/parent carry a standalone Indo/Indonesia/Indonesian token."""
    if not isinstance(item, dict):
        return False
    for key in _IDENTITY_FIELDS:
        value = item.get(key)
        if isinstance(value, (list, tuple, set)):
            value = " ".join(str(part) for part in value)
        raw = str(value or "")
        if raw and _IDENTITY_RAW_PATTERN.search(raw):
            return True
    return False


def _field_texts(item: Dict[str, Any]) -> Dict[str, str]:
    texts: Dict[str, str] = {}
    for key, _weight in _FIELD_WEIGHTS:
        value = item.get(key)
        if isinstance(value, (list, tuple, set)):
            value = " ".join(str(part) for part in value)
        normalized = normalize_text(value)
        if normalized:
            texts[key] = normalized
    return texts


def _iter_matches(text: str) -> Iterable[Tuple[str, str, int, Any]]:
    tokens = text.split()
    limit = min(_MAX_PHRASE_WORDS, len(tokens))
    for size in range(1, limit + 1):
        for start in range(len(tokens) - size + 1):
            entry = _PHRASE_INDEX.get(" ".join(tokens[start:start + size]))
            if entry is not None:
                yield entry


def _collect_matches(field_texts: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    matches: Dict[str, Dict[str, Any]] = {}
    for field, _field_weight in _FIELD_WEIGHTS:
        text = field_texts.get(field)
        if not text:
            continue
        for phrase, group, weight, allowed_fields in _iter_matches(text):
            if allowed_fields is not None and field not in allowed_fields:
                continue
            entry = matches.get(phrase)
            if entry is None:
                entry = {"group": group, "weight": weight, "fields": []}
                matches[phrase] = entry
            if field not in entry["fields"]:
                entry["fields"].append(field)
    for phrase, entry in matches.items():
        best_field = max(entry["fields"], key=lambda name: _FIELD_WEIGHT_MAP[name])
        entry["best_field"] = best_field
        entry["field_weight"] = _FIELD_WEIGHT_MAP[best_field]
    return matches


def _without_nested_matches(matches: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Keep the longest phrase when one dictionary term contains another.

    "bokep indo" also contains "bokep" and "indo"; counting all three would
    inflate the score without adding independent evidence.
    """
    kept: Dict[str, Dict[str, Any]] = {}
    for phrase in sorted(matches, key=lambda value: (-len(value), value)):
        if any(_contains_phrase(longer, phrase) for longer in kept):
            continue
        kept[phrase] = matches[phrase]
    return kept


def _clean_score(value: float) -> Any:
    rounded = round(value, 2)
    return int(rounded) if float(rounded).is_integer() else rounded


def _ordered(matches: Dict[str, Dict[str, Any]], phrases: Iterable[str]) -> List[str]:
    return sorted(
        phrases,
        key=lambda phrase: (-(matches[phrase]["weight"] * matches[phrase]["field_weight"]), phrase),
    )


def classify_indo(item: Dict[str, Any], min_score: float = 2) -> Dict[str, Any]:
    """Return field-weighted Indo evidence; never mutates the input item.

    A strong regional/adult phrase may classify a title on its own, and so may
    an explicit Indonesian identity token in the title, tags, or parent folder.
    Otherwise two independent supporting clues are required, and at least one of
    them must come from a direct identifier (title, file name, parent folder, or
    provider tags). This blocks keyword-stuffed descriptions from turning an
    unrelated scene into Indo.
    """
    field_texts = _field_texts(item if isinstance(item, dict) else {})
    matches = _without_nested_matches(_collect_matches(field_texts))
    matched: List[str] = _ordered(matches, matches)
    strong_matches = _ordered(matches, [p for p in matched if matches[p]["group"] == "strong"])
    supporting_matches = _ordered(matches, [p for p in matched if matches[p]["group"] == "supporting"])
    score = _clean_score(
        sum(matches[phrase]["weight"] * matches[phrase]["field_weight"] for phrase in matched)
    )
    try:
        threshold = max(1.0, float(min_score))
    except (TypeError, ValueError):
        threshold = 2.0
    has_direct_support = any(
        set(matches[phrase]["fields"]) & _DIRECT_FIELDS for phrase in supporting_matches
    )
    identity_signal = _has_explicit_indo_identity(item) and has_direct_support
    # A single generic clue is never enough. Explicit regional/adult vocabulary
    # may pass alone; an explicit Indonesian identity token in title/tags/parent
    # also passes alone; otherwise two independent supporting clues are required,
    # including at least one direct identifier rather than a synopsis only.
    accepted = score >= threshold and bool(
        strong_matches
        or identity_signal
        or (len(supporting_matches) >= 2 and has_direct_support)
    )
    return {
        "category": "indo" if accepted else None,
        "is_indo": accepted,
        "score": score,
        "matched_keywords": matched,
        "strong_matches": strong_matches,
        "supporting_matches": supporting_matches,
        "adult_matches": [phrase for phrase in matched if phrase in ADULT_KEYWORDS],
        "matched_fields": {
            phrase: matches[phrase]["fields"] for phrase in matched
        },
        "classifier": "indo-keyword-v3-field-weighted",
    }


def filter_indo_items(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return copies of matching items tagged with the Indo category."""
    results: List[Dict[str, Any]] = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        verdict = classify_indo(item)
        if not verdict["is_indo"]:
            continue
        identity = str(item.get("id") or item.get("original_url") or item.get("url") or "").strip().casefold()
        if identity and identity in seen:
            continue
        if identity:
            seen.add(identity)
        enriched = dict(item)
        enriched["category"] = "indo"
        enriched["indo_match"] = verdict
        results.append(enriched)
    return results