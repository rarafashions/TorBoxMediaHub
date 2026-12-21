"""One table for every Discovery download source (Fase 12.5 / D4b).

Before this module the Library category, the 18+ gate, the import metadata, and
the download capabilities of a Discovery surface were decided in five different
places: a JavaScript table in ``gui-v6.js``, inline ternaries in the renderers,
the manifest policy, and two capability helpers. A new surface had to remember
all five.

Now the server owns the table. A request only names its ``source_key``; the
category, gate, metadata defaults, and capabilities come from here. The old
endpoints stay alive as shims and an unknown key keeps the caller's own values,
so no existing client changes behaviour on its own.

The table is intentionally data, not code: provider-specific rules are flags,
not branches inside a renderer.
"""

from typing import Any, Dict, Iterable, List, Optional

# ---------------------------------------------------------------------------
# Source table
# ---------------------------------------------------------------------------
# ``category``  Library shelf the download is filed under when the client does
#               not send one ("" = let the import policy decide).
# ``gate``      the surface may only be shown after the 18+ gate is accepted.
# ``capabilities`` which channels make sense for rows of this source. They are
#               defaults; a row can still publish ``webdl: "unsupported"``.
# ``metadata``  keys stamped into the import hint so the import worker knows
#               the provenance without a second lookup.

SOURCE_TABLE: Dict[str, Dict[str, Any]] = {
    # Mainstream catalog: the category comes from the browse tab, not here.
    "mainstream": {
        "label": "Movies & series",
        "category": "",
        "gate": False,
        "capabilities": {"torbox": True, "webdl": False, "stream": True, "nzb": True, "local": True},
        "metadata": {},
    },
    "curated": {
        "label": "Curated films",
        "category": "",
        "gate": False,
        "capabilities": {"torbox": True, "webdl": False, "stream": True, "nzb": True, "local": True},
        "metadata": {},
    },
    "curated_adult": {
        "label": "Curated films 18+",
        "category": "english_adult",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": False, "stream": True, "nzb": True, "local": True},
        "metadata": {},
    },
    # Automated English Adult providers.
    "adult_feed": {
        "label": "Discovery Feeds 18+",
        "category": "english_adult",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {},
    },
    "adult_finder": {
        "label": "Adults Media Finder",
        "category": "english_adult",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {},
    },
    "manual": {
        "label": "Manual finder",
        "category": "english_adult",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {},
    },
    # Indonesian shelves. Site pages are never a TorBox source.
    "indo": {
        "label": "Smart Indo Finder",
        "category": "indo",
        "gate": True,
        "capabilities": {"torbox": False, "webdl": False, "stream": True, "nzb": False, "local": True},
        "metadata": {},
    },
    "indo_site": {
        "label": "Indo site",
        "category": "indo",
        "gate": True,
        "capabilities": {"torbox": False, "webdl": False, "stream": True, "nzb": False, "local": True},
        "metadata": {},
    },
    # Roxxy addons. The manifest selector is trusted provenance; the category
    # is enforced on import, so the download request can leave it empty.
    "jav": {
        "label": "JAV",
        "category": "jav",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {"_roxxySource": "jav"},
    },
    "english_adult": {
        "label": "English Adult",
        "category": "english_adult",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {"_roxxySource": "english_adult"},
    },
    "onlyfans": {
        "label": "OnlyFans",
        "category": "english_adult",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {"_roxxySource": "onlyfans"},
    },
    "indo_movie": {
        "label": "Indonesia Movies",
        "category": "indo_movie",
        "gate": True,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {"_roxxySource": "indo_movie"},
    },
    "donghua": {
        "label": "Donghua",
        "category": "donghua",
        "gate": False,
        "capabilities": {"torbox": True, "webdl": True, "stream": True, "nzb": True, "local": True},
        "metadata": {"_roxxySource": "donghua"},
    },
}

# Legacy addon selectors kept as aliases so an old payload never invents a
# category the server cannot explain.
SOURCE_ALIASES: Dict[str, str] = {"main": "english_adult", "extra": "donghua"}

CAPABILITY_KEYS = ("torbox", "webdl", "stream", "nzb", "local")

# Library categories the table is allowed to produce.
CATEGORIES = frozenset(
    {
        "general_movie",
        "tv_show",
        "anime",
        "donghua",
        "jav",
        "english_adult",
        "indo",
        "indo_movie",
        "uncategorized",
        "",
    }
)

_WEBDL_SENDABLE = frozenset({"ok", "conditional"})


def canonical_key(source_key: Any) -> str:
    """Lower-case a source key and expand the legacy addon aliases."""
    value = str(source_key or "").strip().lower()
    return SOURCE_ALIASES.get(value, value)


def resolve(source_key: Any) -> Optional[Dict[str, Any]]:
    """Return the table entry for a source key, or ``None`` when unknown."""
    key = canonical_key(source_key)
    if not key:
        return None
    entry = SOURCE_TABLE.get(key)
    if entry is None:
        return None
    return {"key": key, **entry}


def category_for(source_key: Any, default: str = "") -> str:
    """Library category the source declares, or ``default`` when unknown."""
    entry = resolve(source_key)
    if not entry:
        return default
    return str(entry.get("category") or default)


def gate_for(source_key: Any) -> bool:
    entry = resolve(source_key)
    return bool(entry.get("gate")) if entry else False


def label_for(source_key: Any, default: str = "") -> str:
    entry = resolve(source_key)
    return str(entry.get("label") or default) if entry else default


def metadata_for(source_key: Any) -> Dict[str, str]:
    entry = resolve(source_key)
    return dict(entry.get("metadata") or {}) if entry else {}


def capabilities_for_source(source_key: Any) -> Dict[str, bool]:
    """Default capabilities for a source; unknown keys allow nothing."""
    entry = resolve(source_key)
    caps = dict(entry.get("capabilities") or {}) if entry else {}
    return {channel: bool(caps.get(channel)) for channel in CAPABILITY_KEYS}


def capabilities_for_item(item: Any, source_kind: str = "") -> Dict[str, bool]:
    """Capabilities of one row.

    The row's own fields say what it can do; the source table may only take a
    channel away, never add one. An Indonesian site page is never a TorBox
    source (the TorBox host cannot fetch it), whatever the registry says.
    """
    row = item if isinstance(item, dict) else {}
    kind = str(source_kind or row.get("source_kind") or row.get("source") or "").strip().lower()
    page_url = bool(str(row.get("page_url") or row.get("url") or "").strip())
    webdl = str(row.get("webdl") or ("ok" if row.get("webdl_supported") else "")).strip().lower()
    row_kind = str(row.get("kind") or "").strip().lower()

    if kind == "indo_site":
        return {"torbox": False, "webdl": False, "stream": page_url, "nzb": False, "local": page_url}

    sendable = webdl in _WEBDL_SENDABLE
    caps = {
        "torbox": bool(sendable or row_kind in {"torrent", "usenet"}),
        "webdl": sendable,
        "stream": page_url,
        "nzb": row_kind == "usenet",
        "local": page_url,
    }
    entry = resolve(kind) if kind else None
    if entry:
        allowed = entry.get("capabilities") or {}
        for channel in CAPABILITY_KEYS:
            caps[channel] = bool(caps[channel] and allowed.get(channel))
    return caps


def normalize_category(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in CATEGORIES else ""


def prepare(payload: Any) -> Dict[str, Any]:
    """Fill a download request from its ``source_key``.

    The caller's explicit category always wins; the table only supplies what
    the request left empty. Metadata gained from the table is additive, so a
    caller that already stamped provenance keeps it.
    """
    data = dict(payload) if isinstance(payload, dict) else {}
    key = canonical_key(data.get("source_key") or data.get("surface") or "")
    if not key:
        return data
    data["source_key"] = key

    declared = category_for(key)
    if declared and normalize_category(data.get("category")) in {"", "uncategorized"}:
        data["category"] = declared

    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    defaults = metadata_for(key)
    if defaults:
        merged = dict(defaults)
        merged.update(metadata)
        data["metadata"] = merged
    return data


def source_keys() -> List[str]:
    return list(SOURCE_TABLE)


def iter_sources() -> Iterable[Dict[str, Any]]:
    for key in SOURCE_TABLE:
        entry = resolve(key)
        if entry:
            yield entry
