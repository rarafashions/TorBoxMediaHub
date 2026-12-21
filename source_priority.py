"""Single source of truth for download-source priority across TMH.

The product order is fixed:

1. DrunkenSlug NZB       (primary adult indexer)
2. Cached TorBox torrent (plays immediately)
3. Uncached torrent      (TorBox downloads from the swarm)
4. Other NZB indexer     (NZBGeek, NZBFinder, Newznab, NZBIndex, Binsearch, ...)
5. Prowlarr / Jackett    (slow, resolved in a second stage)
6. yt-dlp local stream   (local engine)
7. aria2 local download  (local engine)

Two more states are *not* download rows and therefore never take a rank:
``release_page`` (the original web/release page, always present) and ``webdl``
(a TorBox action for a supported host).  Both live beside the ranked rows.

Every screen imports this module instead of restating the order, so changing the
product decision means editing ``PRIORITY`` once.  The module is pure: no
network, database or clock access.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: Canonical ``(bucket id, label)`` order, highest priority first.
PRIORITY: Tuple[Tuple[str, str], ...] = (
    ("drunkenslug", "DrunkenSlug"),
    ("torbox_cached", "Cached TorBox"),
    ("torrent_uncached", "Torrent uncached"),
    ("nzb_other", "Other NZB indexers"),
    ("prowlarr", "Prowlarr / Jackett"),
    ("ytdlp", "Local yt-dlp stream"),
    ("aria2c", "Local aria2 download"),
)

PRIORITY_IDS: Tuple[str, ...] = tuple(bucket for bucket, _label in PRIORITY)
PRIORITY_LABELS: Dict[str, str] = dict(PRIORITY)
PRIORITY_RANK: Dict[str, int] = {
    bucket: index + 1 for index, (bucket, _label) in enumerate(PRIORITY)
}

#: Non-ranked states that ride along with a ranked payload.
AUXILIARY_IDS: Tuple[str, ...] = ("release_page", "webdl")

#: Raw indexer ids that map onto a canonical bucket.
DRUNKENSLUG_INDEXERS = frozenset({"drunkenslug"})
PROWLARR_INDEXERS = frozenset({"prowlarr", "jackett"})
USENET_INDEXERS = frozenset({"nzbgeek", "nzbfinder", "newznab", "nzbindex", "binsearch", "nzbking", "animetosho"})

#: Local engine aliases seen in row payloads.
LOCAL_ENGINES = {
    "ytdlp": "ytdlp",
    "yt-dlp": "ytdlp",
    "yt_dlp": "ytdlp",
    "aria2": "aria2c",
    "aria2c": "aria2c",
}

#: Legacy count keys used by older payloads before the split.
COUNT_ALIASES = {
    "cached": "torbox_cached",
    "torbox_cached": "torbox_cached",
    "uncached": "torrent_uncached",
    "torrent_uncached": "torrent_uncached",
    "nzb": "nzb_other",
    "nzb_other": "nzb_other",
    "drunkenslug": "drunkenslug",
    "prowlarr": "prowlarr",
    "ytdlp": "ytdlp",
    "aria2c": "aria2c",
    "local_full": "ytdlp",
}

#: WebDL states, kept identical to ``discovery_sources._WEBDL_SENDABLE`` so the
#: client's ``capabilitiesOf`` keeps working without a second vocabulary.
WEBDL_STATES = ("ok", "conditional", "unsupported", "unknown")
WEBDL_SENDABLE = frozenset({"ok", "conditional"})


def _text(value: Any, limit: int = 80) -> str:
    return " ".join(str(value or "").split())[:limit]


def bucket_for(row: Mapping[str, Any]) -> str:
    """Return the canonical bucket id for one source row.

    An explicit ``bucket``/``priority_bucket`` field wins so a caller can pin a
    row that cannot be inferred (for example a local engine row with no
    ``route_hint``).  Unknown shapes return ``""`` and sort last instead of
    raising, because a half-migrated payload must still render.
    """
    if not isinstance(row, Mapping):
        return ""
    explicit = _text(row.get("bucket") or row.get("priority_bucket"), 24).lower()
    if explicit in PRIORITY_IDS:
        return explicit

    kind = _text(row.get("kind") or row.get("source_kind"), 24).lower()
    engine = _text(row.get("engine") or row.get("source"), 24).lower()
    route = _text(row.get("route_hint"), 32).lower()

    # Usenet rows carry an indexer id and an item id, never a magnet.
    if kind == "usenet" or (row.get("nzb_item_id") and not row.get("magnet")):
        indexer = _text(row.get("indexer") or row.get("nzb_indexer"), 40).lower()
        if indexer in DRUNKENSLUG_INDEXERS:
            return "drunkenslug"
        if indexer in PROWLARR_INDEXERS:
            return "prowlarr"
        return "nzb_other"

    if route in {"yt_dlp_candidate", "yt-dlp", "ytdlp"}:
        return "ytdlp"
    if route in {"aria2_candidate", "aria2", "aria2c"}:
        return "aria2c"
    if engine in LOCAL_ENGINES and not row.get("magnet") and not row.get("hash"):
        return LOCAL_ENGINES[engine]

    # Torrent rows: cached plays immediately, uncached (or unknown) is sent to
    # TorBox and downloaded from the swarm.
    if kind == "torrent" or row.get("magnet") or row.get("hash"):
        return "torbox_cached" if row.get("cached") is True else "torrent_uncached"

    if engine in LOCAL_ENGINES:
        return LOCAL_ENGINES[engine]
    return ""


def _rank(row: Mapping[str, Any]) -> int:
    bucket = bucket_for(row)
    # Unknown rows render after every ranked row but keep their relative order.
    return PRIORITY_RANK.get(bucket, len(PRIORITY) + 1)


def rank_rows(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Return the rows sorted by canonical priority, stable inside a bucket."""
    if not rows:
        return []
    decorated = [(index, row) for index, row in enumerate(rows) if isinstance(row, Mapping)]
    decorated.sort(key=lambda pair: (_rank(pair[1]), pair[0]))
    return [dict(row) for _index, row in decorated]


def split_nzb(rows: Sequence[Mapping[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Split NZB rows into ``drunkenslug`` and ``nzb_other`` buckets."""
    out: Dict[str, List[Dict[str, Any]]] = {"drunkenslug": [], "nzb_other": []}
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        bucket = bucket_for(row)
        if bucket in out:
            out[bucket].append(dict(row))
        elif bucket == "prowlarr":
            # Prowlarr rows stay in ``nzb_other`` for the adult panel; the
            # dedicated bucket is only used when a payload asks for it.
            out["nzb_other"].append(dict(row))
    return out


def normalize_counts(counts: Optional[Mapping[str, Any]]) -> Dict[str, int]:
    """Map legacy count keys onto canonical bucket ids."""
    normalised: Dict[str, int] = {}
    for key, value in (counts or {}).items():
        bucket = COUNT_ALIASES.get(_text(key, 32).lower())
        if not bucket:
            continue
        try:
            amount = max(0, int(value))
        except (TypeError, ValueError):
            amount = 0
        # ``nzb`` and ``nzb_other`` must not double count when both are present.
        normalised[bucket] = max(normalised.get(bucket, 0), amount)
    return normalised


def recommended_order(
    counts: Optional[Mapping[str, Any]] = None,
    *,
    include_empty: bool = True,
) -> List[Dict[str, Any]]:
    """The priority legend used by every panel that lists sources.

    ``include_empty`` keeps zero-count buckets in the legend so the user always
    sees the full order; panels that only show real rows pass ``False``.
    """
    normalised = normalize_counts(counts)
    rows: List[Dict[str, Any]] = []
    for bucket, label in PRIORITY:
        count = int(normalised.get(bucket, 0))
        if not include_empty and not count:
            continue
        rows.append(
            {
                "id": bucket,
                "rank": PRIORITY_RANK[bucket],
                "label": label,
                "count": count,
                "available": count > 0,
            }
        )
    return rows


def rank_of(bucket: Any) -> int:
    """The 1-based rank of a bucket id, or 0 when it is not ranked."""
    return PRIORITY_RANK.get(_text(bucket, 24).lower(), 0)


def label_for(bucket: Any) -> str:
    """The display label of a bucket id, unchanged for unknown ids."""
    key = _text(bucket, 24).lower()
    return PRIORITY_LABELS.get(key, _text(bucket, 40))


def webdl_state(value: Any) -> str:
    """Normalise a WebDL capability into the vocabulary the client expects.

    Server payloads use ``ok`` / ``conditional`` / ``unsupported`` / ``unknown``
    and ``static/ui/core/media-contract.js`` only sends ``ok`` + ``conditional``.
    """
    if isinstance(value, bool):
        return "ok" if value else "unsupported"
    text = _text(value, 24).lower()
    if text in WEBDL_STATES:
        return text
    if text in {"supported", "true", "1", "yes"}:
        return "ok"
    if text in {"conditional", "maybe"}:
        return "conditional"
    if text in {"unsupported", "false", "0", "no"}:
        return "unsupported"
    return "unknown"


def webdl_supported(value: Any) -> bool:
    return webdl_state(value) in WEBDL_SENDABLE
