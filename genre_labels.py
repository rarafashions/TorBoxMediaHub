"""Canonical genre/tag labels shared by the metadata writers and the tag wall.

The library stores whatever each provider returns: TMDb sends `Fantasy`, an
adult scraper sends `fantasy`, one feed sends `Hd`, another `Hi-Def`. Rendering
those side by side made the Intelligence tag wall read as a raw metadata dump
(UX-07, finding #29), so every writer normalises through this module and the
tag wall normalises once more for rows stored before the fix.

Rules: title case for words, uppercase for acronyms and format tokens, keep
`&`/`and`/`of` lowercase inside a phrase, and drop provider placeholders such as
the literal string `Genres`.
"""

from typing import Iterable, List

MAX_LABEL_LENGTH = 100

# Format tokens and acronyms that must never be title-cased (`Vr`, `4k`, `Hd`).
ACRONYM_LABELS = frozenset({
    "vr", "4k", "8k", "hd", "uhd", "hdr", "jav", "xxx", "pov", "3d", "tv",
    "ai", "ii", "iii", "iv",
})

# Values some providers emit as a genre name; they carry no information.
PLACEHOLDER_LABELS = frozenset({
    "genres", "genre", "tags", "tag", "n/a", "na", "unknown", "uncategorized",
})

# Small words stay lowercase unless they open the label.
MINOR_WORDS = frozenset({
    "&", "and", "of", "the", "a", "an", "to", "in", "for", "with", "vs", "at",
})


def _title_word(word: str) -> str:
    """Capitalise a word while keeping deliberate inner capitals (`OnlyFans`)."""
    if any(char.isupper() for char in word[1:]):
        return word
    parts = word.split("-")
    return "-".join(part[:1].upper() + part[1:].lower() for part in parts)


def normalize_genre_label(value: object, max_length: int = MAX_LABEL_LENGTH) -> str:
    """Return a display-safe genre label, or "" for blanks and placeholders."""
    text = " ".join(str(value or "").split())[:max_length]
    if not text:
        return ""
    if text.casefold() in PLACEHOLDER_LABELS:
        return ""
    words: List[str] = []
    for word in text.split(" "):
        folded = word.casefold()
        if folded in ACRONYM_LABELS:
            words.append(word.upper())
        elif folded in MINOR_WORDS and words:
            words.append(folded)
        else:
            words.append(_title_word(word))
    return " ".join(words)


def normalize_genre_list(values: Iterable[object], limit: int = 20,
                         max_length: int = MAX_LABEL_LENGTH) -> List[str]:
    """Normalise, de-duplicate, and cap a provider genre list."""
    labels: List[str] = []
    seen = set()
    for value in values or []:
        label = normalize_genre_label(value, max_length=max_length)
        if not label:
            continue
        key = label.casefold()
        if key in seen:
            continue
        seen.add(key)
        labels.append(label)
        if len(labels) >= limit:
            break
    return labels
