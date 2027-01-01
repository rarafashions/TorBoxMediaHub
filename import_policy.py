"""Import hint sanitizing, provenance repair, and reclassification policy."""

import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

import classification_engine as class_eng
import database_manager as db
import dual_subtitle_engine as dual_subs
from genre_labels import normalize_genre_list
import subtitle_engine as sub_eng
from roxxy_module import ROXXY_ALL_SOURCES, source_category

_IMPORT_META_TEXT_FIELDS = (
    "name", "description", "poster", "background", "releaseInfo", "runtime",
    "studio", "jav_code", "original_name", "director",
)
_IMPORT_META_LIST_FIELDS = ("genres", "cast")
_IMPORT_METADATA_SOURCES = {
    "roxxy", "tmdb", "tvmaze", "anilist", "adult_provider", "adult_nzb", "theporndb",
    "drunkenslug", "registry_site", "adult_finder", "reference",
}

_ROXXY_MANIFEST_PROVENANCE_LOCK = threading.RLock()

_ADULT_CATEGORIES = {"jav", "english_adult", "indo"}
_NON_ADULT_CATEGORIES = {"general_movie", "tv_show", "anime", "donghua", "indo_movie"}
# Non-adult addon categories are sticky in every automatic pass. The adult
# addons stay refinable: an Indonesian file name may correctly promote an
# English Adult import to Indo, while a demotion to a non-adult category is
# already blocked above.
_STICKY_MANIFEST_CATEGORIES = {"jav", "indo_movie", "donghua"}

_EPISODIC_CATEGORIES = {"tv_show", "anime", "donghua"}
# Categories that came from a provider, a validated code, or a targeted parser.
# Only rows whose category is a plain filename guess may be re-filed by the batch.
# ``none`` is the schema/insert default for rows that never carried provider
# evidence; treating it as strong left uncategorized cloud rows unfixable.
_WEAK_CATEGORY_SOURCES = {"", "filename_parser", "uncategorized", "none"}
# A JAV code parsed from a file name still needs verification; codes stored by a
# provider are the evidence the JAV surface was built on.
_JAV_FILENAME_ONLY_SOURCES = {"jav_code_parser"}


def _sanitize_import_metadata(raw: Any) -> Dict[str, Any]:
    """Keep only bounded, known Roxxy meta fields for the import hint."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}
    for key in _IMPORT_META_TEXT_FIELDS:
        value = raw.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = str(value).strip()
            if text:
                out[key] = text[:5000]
    try:
        year = int(raw.get("year") or 0)
        if 1800 <= year <= 2200:
            out["year"] = year
    except (TypeError, ValueError):
        pass
    try:
        rating = float(raw.get("imdbRating") or 0)
        if 0 < rating <= 10:
            out["imdbRating"] = rating
    except (TypeError, ValueError):
        pass
    try:
        rating = float(raw.get("rating") or 0)
        if 0 < rating <= 10:
            out["rating"] = rating
    except (TypeError, ValueError):
        pass
    for key in ("tmdb_id", "anilist_id"):
        try:
            value = int(raw.get(key) or 0)
            if value > 0:
                out[key] = value
        except (TypeError, ValueError):
            pass
    for key in _IMPORT_META_LIST_FIELDS:
        value = raw.get(key)
        if isinstance(value, list):
            items = [str(v).strip()[:200] for v in value if isinstance(v, (str, int, float)) and str(v).strip()]
            if items:
                out[key] = items[:20]
    # The addon a download came from decides its category, so the sanitized
    # hint must keep the selector; only known values are accepted.
    source = str(raw.get("_roxxySource") or "").strip().lower()
    if source in ROXXY_ALL_SOURCES:
        out["_roxxySource"] = source
    metadata_source = str(raw.get("_metadataSource") or "").strip().lower()
    if metadata_source in _IMPORT_METADATA_SOURCES:
        out["_metadataSource"] = metadata_source
    return out


def _sanitize_import_subtitles(raw: Any) -> List[Dict[str, str]]:
    """Bound subtitle-track hints; URLs are validated again at download time."""
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, str]] = []
    for entry in raw[:20]:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url.startswith(("http://", "https://")) or len(url) > 2048:
            continue
        out.append(
            {
                "url": url,
                "lang": str(
                    entry.get("lang") or entry.get("language") or entry.get("langName") or ""
                ).strip()[:32],
                "name": str(entry.get("name") or "").strip()[:120],
            }
        )
        if len(out) >= 8:
            break
    return out


def _import_hint_media_payload(metadata: Dict[str, Any]) -> Dict[str, Any]:
    """Translate a sanitized Discovery/Roxxy metadata snapshot into media fields."""
    if not metadata:
        return {}
    payload: Dict[str, Any] = {}
    name = str(metadata.get("name") or metadata.get("title") or "").strip()
    if name:
        payload["title"] = name[:300]
        payload["normalized_title"] = name[:300]
    if str(metadata.get("_roxxySource") or "").strip().lower() == "jav":
        code = str(metadata.get("jav_code") or "").strip().upper()
        if code:
            payload["code_id"] = code[:64]
    plot = str(metadata.get("description") or "").strip()
    if plot:
        payload["plot"] = plot[:5000]
    original = str(metadata.get("original_name") or "").strip()
    if original:
        payload["original_title"] = original[:300]
    studio = str(metadata.get("studio") or "").strip()
    if studio:
        payload["studio"] = studio[:200]
    director = str(metadata.get("director") or "").strip()
    if director:
        payload["director"] = director[:200]
    cast = metadata.get("cast")
    if isinstance(cast, list) and cast:
        payload["cast"] = [str(v).strip()[:120] for v in cast if str(v).strip()][:20]
    try:
        year = int(metadata.get("year") or 0)
        if 1800 <= year <= 2200:
            payload["year"] = year
    except (TypeError, ValueError):
        pass
    runtime_match = re.search(r"(\d{1,4})", str(metadata.get("runtime") or ""))
    if runtime_match:
        payload["runtime"] = int(runtime_match.group(1))
    genres = metadata.get("genres")
    if isinstance(genres, list) and genres:
        payload["genres"] = normalize_genre_list(genres, limit=20, max_length=80)
    try:
        rating = float(metadata.get("rating") or metadata.get("imdbRating") or 0)
        if 0 < rating <= 10:
            payload["rating"] = rating
    except (TypeError, ValueError):
        pass
    for key in ("tmdb_id", "anilist_id"):
        try:
            value = int(metadata.get(key) or 0)
            if value > 0:
                payload[key] = value
        except (TypeError, ValueError):
            pass
    source = str(metadata.get("_metadataSource") or "roxxy").strip().lower()
    if source in _IMPORT_METADATA_SOURCES:
        payload["metadata_source"] = source
    if any(key in payload for key in ("title", "plot", "original_title", "studio", "year", "runtime", "genres", "rating")):
        payload["has_metadata"] = 1
    return payload


def _apply_roxxy_manifest_provenance(
    item: Dict[str, Any], metadata: Dict[str, Any]
) -> Dict[str, Any]:
    with _ROXXY_MANIFEST_PROVENANCE_LOCK:
        return _apply_roxxy_manifest_provenance_locked(item, metadata)


def _apply_roxxy_manifest_provenance_locked(
    item: Dict[str, Any], metadata: Dict[str, Any]
) -> Dict[str, Any]:
    """Restore the category and explicit code provided by the Roxxy selector.

    This also repairs older cloud imports when their saved import hint still
    carries the original manifest metadata. Manual/locked classifications win.
    """
    if not item or not item.get("id") or not isinstance(metadata, dict):
        return item or {}
    source = str(metadata.get("_roxxySource") or "").strip().lower()
    declared = source_category(source)
    if not declared:
        return item
    if item.get("classification_locked") or item.get("classification_status") == "manually_classified":
        return item

    code = str(metadata.get("jav_code") or "").strip().upper() if source == "jav" else ""
    if code and not item.get("code_id"):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET code_id=COALESCE(NULLIF(code_id,''),?), updated_at=? "
                "WHERE id=? AND COALESCE(classification_locked,0)=0 "
                "AND classification_status!='manually_classified'",
                (code[:64], datetime.now().isoformat(timespec="seconds"), int(item["id"])),
            )
            conn.commit()

    verdict = {
        "classification_status": "classified",
        "detected_category": declared,
        "normalized_title": item.get("normalized_title") or item.get("title") or "",
        "classification_method": f"roxxy_source_{source}",
        "category_confidence": 100,
        "signals": [f"roxxy_source:{source}"],
        "classifier_version": class_eng.CLASSIFIER_VERSION,
    }
    try:
        db.save_classification_result(
            int(item["id"]), verdict, changed_by="roxxy_manifest",
            note=f"Roxxy {source} manifest category is authoritative.",
        )
    except PermissionError:
        return db.get_media_item(int(item["id"])) or item
    return db.get_media_item(int(item["id"])) or item


def _restore_roxxy_manifest_provenance(item: Dict[str, Any]) -> Dict[str, Any]:
    """Use the persisted TorBox import hint to repair an older cloud item."""
    if not item or item.get("source_type") != "cloud":
        return item or {}
    kind = str(item.get("torbox_kind") or "").strip()
    item_id = str(item.get("torbox_item_id") or "").strip()
    if not kind or not item_id:
        return item
    try:
        hint = db.get_torbox_import_hint(kind, item_id)
    except Exception:
        return item
    metadata = (hint.get("metadata") or {}).get("meta") or {}
    if not isinstance(metadata, dict) or not metadata.get("_roxxySource"):
        return item
    return _apply_roxxy_manifest_provenance(item, metadata)


def _import_origin_label(metadata: Dict[str, Any], category: str = "") -> str:
    roxxy_source = str((metadata or {}).get("_roxxySource") or "").strip().lower()
    if roxxy_source:
        return f"Roxxy · {roxxy_source.replace('_', ' ').title()}"
    source = str((metadata or {}).get("_metadataSource") or "").strip().lower()
    labels = {
        "tmdb": "Discovery Hub · TMDb",
        "reference": "Discovery Hub · Reference",
        "tvmaze": "Discovery Hub · TVMaze",
        "anilist": "Discovery Hub · AniList",
        "adult_provider": "English Adult Discovery",
        "adult_nzb": "English Adult Discovery · NZB",
        "theporndb": "English Adult Discovery · ThePornDB",
        "drunkenslug": "English Adult Discovery · DrunkenSlug",
        "registry_site": "Adults Media Finder",
        "adult_finder": "Adults Media Finder",
    }
    if source in labels:
        return labels[source]
    category = str(category or "").strip().lower()
    if category in db.VALID_CATEGORIES:
        return f"Discovery Hub · {category.replace('_', ' ').title()}"
    return "Impor TorBox"


def _process_import_subtitles(
    media_id: int,
    item: Dict[str, Any],
    settings: Dict[str, str],
    *,
    indonesian_enabled: bool,
    torbox_sub_index: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Check EN/ID tracks for one new import and fetch only missing languages."""
    known = db.get_media_subtitles(media_id)
    usable = dual_subs.filter_usable_subtitle_tracks(known, db.CACHE_DIR)
    missing = dual_subs.plan_missing_languages(usable, indonesian_enabled=indonesian_enabled)
    if missing:
        for track in dual_subs.scan_item_subtitles(
            item,
            torbox_api_key=(settings.get("torbox_api_key") or "").strip(),
        ):
            language = str(track.get("language") or "").lower()
            if language not in {row.get("language") for row in known}:
                db.upsert_media_subtitle(
                    media_id,
                    language,
                    track.get("subtitle_path") or "",
                    track.get("subtitle_source") or "embedded",
                    is_embedded=bool(track.get("is_embedded")),
                    stream_index=track.get("stream_index"),
                    verified=True,
                    track_kind=track.get("track_kind") or dual_subs.track_kind(track),
                )
                known = db.get_media_subtitles(media_id)
        usable = dual_subs.filter_usable_subtitle_tracks(known, db.CACHE_DIR)
        missing = dual_subs.plan_missing_languages(usable, indonesian_enabled=indonesian_enabled)

    failure_reasons: List[str] = []
    for language in missing:
        diagnostics: List[str] = []
        try:
            result = sub_eng.fetch_subtitle_for_language(
                item,
                language,
                torbox_api_key=(settings.get("torbox_api_key") or "").strip(),
                torbox_sub_index=torbox_sub_index,
                opensubtitles_api_key=(settings.get("opensubtitles_api_key") or "").strip(),
                subdl_api_key=(settings.get("subdl_api_key") or "").strip(),
                available_tracks=usable,
                diagnostics=diagnostics,
            )
        except sub_eng.SubtitleProviderError:
            failure_reasons.append("provider_unavailable")
            continue
        if result and result.get("subtitle_path") and result.get("subtitle_lang") == language:
            db.upsert_media_subtitle(
                media_id,
                language,
                result["subtitle_path"],
                result.get("subtitle_source") or "auto",
                is_embedded=bool(result.get("is_embedded", False)),
                stream_index=result.get("stream_index"),
                verified=True,
                track_kind=result.get("track_kind") or dual_subs.track_kind(result),
            )
            known = db.get_media_subtitles(media_id)
            usable = dual_subs.filter_usable_subtitle_tracks(known, db.CACHE_DIR)
        else:
            failure_reasons.extend(diagnostics)

    languages = sorted({str(row.get("language") or "") for row in usable if row.get("language")})
    status = dual_subs.subtitle_status(usable, indonesian_enabled=indonesian_enabled)
    return {
        "languages": languages,
        "status": status,
        "reasons": sorted(set(failure_reasons)),
        "message": (
            f"subtitle {status.lower()}: "
            f"{'+'.join(lang.upper() for lang in languages) if languages else 'none'}"
            + (
                f" (alasan: {', '.join(sorted(set(failure_reasons)))})"
                if failure_reasons else ""
            )
        ),
    }


def _apply_series_hint(payload: Dict[str, Any], series_hint: Any) -> Dict[str, Any]:
    """Pin an import to the season/episode the user explicitly requested.

    Only a complete (title, season, episode) triple is applied; season packs
    keep their per-file parsing. The hint is server-side state, never provider
    text, so it cannot be spoofed through a release title.
    """
    if not isinstance(series_hint, dict):
        return payload
    title = str(series_hint.get("title") or "").strip()
    try:
        season = int(series_hint.get("season") or 0)
        episode = int(series_hint.get("episode") or 0)
    except (TypeError, ValueError):
        return payload
    if not title or not (1 <= season <= 200) or not (1 <= episode <= 10000):
        return payload
    payload["series_title"] = title[:300]
    payload["season_num"] = season
    payload["episode_num"] = episode
    return payload


def normalize_media_entry_payload(
    payload: Dict[str, Any],
    *,
    hint_metadata: Optional[Dict[str, Any]] = None,
    series_hint: Any = None,
    is_new: bool = True,
) -> Dict[str, Any]:
    """Single canonical standard for preparing a Library upsert payload across
    Scan local, Sync Cloud, Discovery auto-add, and Roxxy imports."""
    import metadata_engine as meta_eng

    out = dict(payload or {})
    fname = str(out.get("file_name") or "").strip()
    parent_name = str(out.get("parent_name") or "").strip()
    hint_fields = _import_hint_media_payload(hint_metadata or {})
    if hint_fields:
        out.update(hint_fields)
    else:
        parsed = meta_eng.parse_release_structure(fname, parent_name)
        clean_initial = (
            parsed.get("clean_series_title")
            or class_eng.normalize_media_title(fname, parent_name)
            or os.path.splitext(fname)[0]
        ).strip()
        if clean_initial:
            out.setdefault("title", clean_initial[:300])
            if is_new or out.get("title") == fname:
                out["title"] = clean_initial[:300]
            out.setdefault("normalized_title", clean_initial[:300])
            if not str(out.get("normalized_title") or "").strip():
                out["normalized_title"] = clean_initial[:300]
        if parsed.get("year") and not out.get("year"):
            out["year"] = parsed["year"]
        if parsed.get("pre_category") != "jav":
            if parsed.get("season_num") is not None and out.get("season_num") is None:
                out["season_num"] = parsed["season_num"]
            if parsed.get("episode_num") is not None and out.get("episode_num") is None:
                out["episode_num"] = parsed["episode_num"]
            if parsed.get("is_episodic") and clean_initial and not out.get("series_title"):
                out["series_title"] = clean_initial[:300]
    _apply_series_hint(out, series_hint)
    if not is_new:
        out.pop("title", None)
    return out


def _classify_import_hint(
    metadata: Dict[str, Any],
    expected_filename: str,
    parent_name: str = "",
    learned_rules: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Return the full classifier verdict for a TorBox import.

    The file name and parent folder travel with the import so regional evidence
    is not lost when the provider title is generic or English. Learned user
    rules participate only after the deterministic engines fail (or an
    unverified code is the only signal), so a manual correction can teach later
    imports without overriding stronger evidence.
    """
    if learned_rules is None:
        try:
            learned_rules = db.get_learned_classification_rules(limit=500)
        except Exception:
            learned_rules = []
    try:
        # The JAV code is valid evidence, so include it when Roxxy did not
        # provide a usable filename for the torrent.
        code = str(metadata.get("jav_code") or "").strip()
        filename_hint = expected_filename or code
        normalized_title = str(metadata.get("name") or "")
        if code and code.lower() not in normalized_title.lower():
            normalized_title = f"{normalized_title} {code}".strip()
        if not normalized_title and not filename_hint:
            return {}
        return class_eng.classify_media(
            filename=filename_hint,
            parent_name=parent_name or "",
            normalized_title=normalized_title or None,
            metadata=metadata,
            learned_rules=learned_rules,
        )
    except Exception:
        return {}


def _guard_adult_reclassification(
    item: Dict[str, Any],
    result: Dict[str, Any],
    source: str = "",
) -> Dict[str, Any]:
    """Never strip an adult addon category because weaker evidence appeared later.

    Reclassification runs from stored media fields, which can be thinner than the
    original provider metadata. An Indo item is never demoted, an adult item is
    never moved into a non-adult category, and IndonesiaMovies/Donghua titles
    keep their addon category in every automatic pass. Each of those cases
    becomes Needs Review while the previous category stays visible; only a
    manual classification may move them elsewhere. ``source`` is the Roxxy addon
    the download came from, when it is still known.
    """
    old_category = str(item.get("content_category") or "uncategorized")
    new_category = result.get("detected_category")
    if result.get("classification_status") != "classified":
        return result
    demoted_indo = old_category == "indo" and new_category != "indo"
    # An adult row whose stored category came from a provider keeps it:
    # the classifier only sees media_items fields, which are thinner than
    # the original provider response (e.g. studio lives in the provider
    # record but not in media_items.studio).  Without this check every
    # reclassification would demote correctly-classified adult rows into
    # Needs Review just because the stored fields lack adult keywords.
    demoted_adult = (
        old_category in _ADULT_CATEGORIES
        and new_category in _NON_ADULT_CATEGORIES
        and not _row_category_is_evidence_backed(item)
    )
    # Download categories defined by a Roxxy manifest are authoritative: a
    # Donghua episode must not turn into a plain TV show just because the file
    # name looks episodic.
    demoted_manifest = (
        old_category in _STICKY_MANIFEST_CATEGORIES and new_category != old_category
    )
    # The stored row may still be provisional (e.g. ``uncategorized``), but the
    # download is known to come from an addon whose selector defines its
    # category. That selector keeps the title out of a family bucket.
    source_cat = source_category(str(source or "").strip().lower())
    demoted_source = (
        bool(source_cat)
        and new_category != source_cat
        and new_category in _NON_ADULT_CATEGORIES
    )
    if demoted_indo or demoted_adult or demoted_manifest or demoted_source:
        guarded = dict(result)
        guarded["classification_status"] = "needs_review"
        guarded["detected_category"] = None
        guarded["warnings"] = list(result.get("warnings") or []) + [
            "Reclassification suggested a weaker category; the previous addon category was kept for review."
        ]
        return guarded
    return result


def _row_category_is_evidence_backed(item: Dict[str, Any]) -> bool:
    """True when the stored category came from provider/parser evidence."""
    if str(item.get("code_id") or "").strip():
        return True
    source = str(item.get("metadata_source") or "").strip().lower()
    return source not in _WEAK_CATEGORY_SOURCES


def _reclassification_category_change_allowed(
    old_category: str,
    result: Dict[str, Any],
    item: Optional[Dict[str, Any]] = None,
) -> bool:
    """Decide whether a batch verdict may move an existing row's category.

    Every candidate gets its verdict recorded, but a category only moves on
    provable evidence: a provisional empty bucket accepts any classified
    verdict, stronger adult signals may always re-file a row, and an English
    Adult download may be promoted to Indo. Rows whose category came from a
    provider, a validated JAV code, or a targeted parser keep it — a
    filename-only second opinion must not rewrite provider metadata. For the
    remaining filename-parsed rows only provisional buckets and the episodic
    family may move; manifest categories never do.
    """
    if result.get("classification_status") != "classified":
        return False
    new_category = result.get("detected_category")
    if not new_category:
        return False
    old_category = str(old_category or "uncategorized")
    if old_category in _STICKY_MANIFEST_CATEGORIES:
        return False
    # An empty bucket is provisional: keeping it empty while recording a
    # classified status would produce a classified row with no category.
    if old_category == "uncategorized":
        return True
    if new_category in _ADULT_CATEGORIES and old_category not in _ADULT_CATEGORIES:
        return True
    if old_category == "english_adult" and new_category == "indo":
        return True
    if _row_category_is_evidence_backed(item or {}):
        return False
    if old_category in _ADULT_CATEGORIES:
        # Any adult demotion was already turned into Needs Review by the guard.
        return True
    if old_category == "general_movie":
        return new_category in _EPISODIC_CATEGORIES
    if old_category in _EPISODIC_CATEGORIES:
        return new_category in _EPISODIC_CATEGORIES
    return False


def _preserve_evidence_backed_category(
    old_category: str,
    item: Dict[str, Any],
    result: Dict[str, Any],
) -> Dict[str, Any]:
    """Record a "category kept" verdict when provider evidence disagrees.

    A batch pass only sees the fields stored in ``media_items``, which are
    thinner than the provider response that produced the original category: a
    TMDb episode keeps its show category even when its stripped file name no
    longer proves an episode. Turning those rows into Needs Review would fill the
    queue with false alarms, so the stored category is recorded as the verdict
    instead. Adult surfaces, manifest categories, and unprotected buckets are
    left to the caller's guards, and a verdict that already agrees passes through.
    """
    if not _row_category_is_evidence_backed(item):
        return result
    old_category = str(old_category or "uncategorized")
    if (
        old_category == "uncategorized"
        or old_category in _ADULT_CATEGORIES
        or old_category in _STICKY_MANIFEST_CATEGORIES
    ):
        return result
    status = result.get("classification_status")
    verdict = result.get("detected_category")
    if status == "classified" and verdict == old_category:
        return result

    kept = dict(result)
    kept["classification_status"] = "classified"
    kept["detected_category"] = old_category
    kept["classification_method"] = "kept_stored_category"
    signals = list(result.get("signals") or []) + [f"stored_category:{old_category}"]
    if status == "classified" and verdict:
        signals.append(f"classifier_verdict:{verdict}")
    kept["signals"] = signals
    if status != "classified":
        kept["warnings"] = list(result.get("warnings") or []) + [
            "Classifier could not confirm the category from stored fields; provider category kept."
        ]
    return kept


def _unmatched_movie_should_be_adult(item: Dict[str, Any]) -> bool:
    """A filename-only movie that provider enrichment could not match is adult.

    General Movie only ever collected adult scenes after a failed TMDb match; no
    provider will return a poster for them. This requires that enrichment was
    actually attempted (``poster_checked_at``) so a freshly imported film is
    never re-filed before its provider lookup had a chance to succeed.
    """
    if str(item.get("content_category") or "") != "general_movie":
        return False
    if int(item.get("has_metadata") or 0):
        return False
    if str(item.get("code_id") or "").strip():
        return False
    source = str(item.get("metadata_source") or "").strip().lower()
    if source not in {"filename_parser", "unmatched_adult_fallback"}:
        return False
    if not str(item.get("poster_checked_at") or "").strip():
        return False
    if str(item.get("classification_method") or "") == "indo_keyword_classifier":
        return False
    return True


def _release_quality_score(name: str) -> int:
    """Resolution rank parsed from a release name, for ordering duplicate episodes."""
    text = str(name or "").lower()
    for pattern, value in (
        (r"\b(2160p|4k|uhd)\b", 2160),
        (r"\b(1440p|qhd)\b", 1440),
        (r"\b(1080p|fhd|fullhd)\b", 1080),
        (r"\b(720p)\b", 720),
        (r"\b(576p|540p)\b", 576),
        (r"\b(480p|sd)\b", 480),
        (r"\b(360p)\b", 360),
    ):
        if re.search(pattern, text):
            return value
    return 0
