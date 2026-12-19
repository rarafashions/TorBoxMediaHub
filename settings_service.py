"""Provider API-key probes used by the settings screen."""

import os
import re
from typing import Any, Dict, Iterable, List, Optional

import metadata_engine as meta_eng
import subtitle_engine as sub_eng
from discovery_support import normalize_indexer_base_url, sanitize_api_key
from torbox_api import TORBOX_API_BASE

# Newznab/Torznab reserve 6000-6099 for XXX. The settings probe reports
# whether a configured indexer actually exposes any of those categories so a
# user can tell "connection works" apart from "no adult tracker is wired".
XXX_CATEGORY_MIN = 6000
XXX_CATEGORY_MAX = 6099
_CAPS_CATEGORY_RE = re.compile(r"<category\b[^>]*\bid=\"(\d{2,5})\"", re.IGNORECASE)
# DrunkenSlug answers a bad key with HTTP 200 plus an XML ``<error>`` body, so
# the probe must read the body instead of trusting the status code alone.
_ERROR_BODY_RE = re.compile(
    r"<error\b[^>]*\bcode=\"(\d{3})\"[^>]*\bdescription=\"([^\"]*)\"", re.IGNORECASE
)


def _newznab_error(text: Any) -> int:
    """Return the Newznab error code carried in the body, or 0 when absent."""
    match = _ERROR_BODY_RE.search(str(text or "")[:4096])
    if not match:
        return 0
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return 0


def _stored_indexer_url(source: str) -> str:
    try:
        import database_manager as db

        return str(db.get_settings().get(f"{source}_url") or "")
    except Exception:
        return ""


def _payload_node(node: Any) -> Any:
    """Best-effort JSON body from a response without assuming a test double."""
    getter = getattr(node, "json", None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            return None
    return None


def _walk_category_ids(node: Any, ids: set) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() in ("id", "_id", "categoryid", "category_id"):
                try:
                    ids.add(int(str(value).strip()))
                except (TypeError, ValueError):
                    pass
            else:
                _walk_category_ids(value, ids)
    elif isinstance(node, list):
        for item in node:
            _walk_category_ids(item, ids)


def _caps_category_ids(resp: Any) -> List[int]:
    """Extract category ids from a Newznab cap either as XML or JSON."""
    ids: set = set()
    text = getattr(resp, "text", None)
    if isinstance(text, str) and text:
        for match in _CAPS_CATEGORY_RE.finditer(text):
            ids.add(int(match.group(1)))
    if not ids:
        payload = _payload_node(resp)
        if isinstance(payload, (dict, list)):
            _walk_category_ids(payload, ids)
    return sorted(ids)


def _prowlarr_category_ids(indexers: Any) -> List[int]:
    ids: set = set()
    if not isinstance(indexers, list):
        return []
    for indexer in indexers:
        capabilities = (indexer or {}).get("capabilities") if isinstance(indexer, dict) else None
        categories = (capabilities or {}).get("categories") if isinstance(capabilities, dict) else None
        for category in categories or []:
            raw = category.get("id") if isinstance(category, dict) else category
            try:
                ids.add(int(str(raw).strip()))
            except (TypeError, ValueError):
                continue
    return sorted(ids)


def _has_xxx_category(ids: Iterable[int]) -> Optional[bool]:
    """True/False only when the caps listed at least one category."""
    values = list(ids or [])
    if not values:
        return None
    return any(XXX_CATEGORY_MIN <= cid <= XXX_CATEGORY_MAX for cid in values)


def _category_notes(details: Dict[str, Any]) -> str:
    flag = details.get("xxx_categories")
    count = details.get("indexer_count")
    categories = details.get("categories_count")
    parts: List[str] = []
    if flag is True:
        parts.append("Kategori XXX terdeteksi.")
    elif flag is False:
        parts.append(
            "Kategori XXX (6000-6099) tidak terdeteksi; tambahkan indexer XXX di Prowlarr/Jackett."
        )
    if isinstance(count, int) and count > 0:
        parts.append(f"{count} indexer terdaftar di Prowlarr.")
    elif isinstance(categories, int) and categories > 0:
        parts.append(f"{categories} kategori terbaca dari caps.")
    return " ".join(parts)


def _prowlarr_summary(base: str, key: str) -> Dict[str, Any]:
    """Read the indexer list to report indexer count and XXX category support."""
    try:
        resp = meta_eng.HTTP_SESSION.get(
            f"{base}/api/v1/indexer",
            headers={"X-Api-Key": key, "Accept": "application/json"},
            timeout=12,
        )
    except Exception:
        return {}
    if getattr(resp, "status_code", None) != 200:
        return {}
    indexers = _payload_node(resp)
    if not isinstance(indexers, list):
        return {}
    ids = _prowlarr_category_ids(indexers)
    details: Dict[str, Any] = {"indexer_count": len(indexers)}
    flag = _has_xxx_category(ids)
    if flag is not None:
        details["xxx_categories"] = flag
    return details


def _probe_api_key(setting: str, value: str, url: str = "") -> Dict[str, Any]:
    """Validate an API key against its provider.

    ``valid`` is True/False only when the provider answered definitively; it is
    None when the check could not run (offline, unsupported provider, 5xx), so
    callers can save with a warning instead of blocking an offline user.
    """
    key = sanitize_api_key(value)
    if not key:
        return {"valid": None, "message": "Key kosong."}
    if setting == "torbox_api_key":
        try:
            resp = meta_eng.HTTP_SESSION.get(
                f"{TORBOX_API_BASE}/user/me",
                headers={"Authorization": f"Bearer {key}"},
                params={"settings": "false"},
                timeout=12,
            )
        except Exception as exc:
            return {"valid": None, "message": f"Tidak dapat menghubungi TorBox: {exc}"}
        if resp.status_code == 200:
            return {"valid": True, "message": "Key TorBox valid."}
        if resp.status_code in (401, 403):
            return {
                "valid": False,
                "message": f"TorBox menolak API key (HTTP {resp.status_code}).",
            }
        return {
            "valid": None,
            "message": f"TorBox membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    if setting == "tmdb_api_key":
        if len(key) < 20:
            return {
                "valid": False,
                "message": "Key TMDb terlalu pendek. Gunakan API Key v3 (32 karakter).",
            }
        try:
            resp = meta_eng.HTTP_SESSION.get(
                "https://api.themoviedb.org/3/authentication",
                params={"api_key": key},
                timeout=12,
            )
        except Exception as exc:
            return {"valid": None, "message": f"Tidak dapat menghubungi TMDb: {exc}"}
        if resp.status_code == 200:
            return {"valid": True, "message": "Key TMDb valid."}
        if resp.status_code in (401, 403):
            return {
                "valid": False,
                "message": "TMDb menolak API key (HTTP 401). Gunakan API Key v3 (32 karakter).",
            }
        return {
            "valid": None,
            "message": f"TMDb membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    if setting == "tpdb_api_key":
        try:
            resp = meta_eng.HTTP_SESSION.get(
                "https://api.theporndb.net/scenes",
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
                params={"per_page": 1},
                timeout=12,
            )
        except Exception:
            return {"valid": None, "message": "Tidak dapat menghubungi ThePornDB."}
        if resp.status_code == 200:
            return {"valid": True, "message": "Key ThePornDB valid."}
        if resp.status_code in (401, 403):
            return {"valid": False, "message": f"ThePornDB menolak API key (HTTP {resp.status_code})."}
        return {
            "valid": None,
            "message": f"ThePornDB membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    if setting == "opensubtitles_api_key":
        try:
            resp = meta_eng.HTTP_SESSION.get(
                f"{sub_eng.OPENSUBTITLES_API_BASE}/subtitles",
                headers={"Api-Key": key, "User-Agent": sub_eng.OPENSUBTITLES_USER_AGENT,
                         "Accept": "application/json"},
                params={"query": "the matrix", "languages": "en", "type": "movie"},
                timeout=12,
            )
        except Exception:
            return {"valid": None, "message": "Tidak dapat menghubungi OpenSubtitles."}
        if resp.status_code == 200:
            return {"valid": True, "message": "Key OpenSubtitles valid."}
        if resp.status_code in (401, 403):
            return {"valid": False, "message": f"OpenSubtitles menolak API key (HTTP {resp.status_code})."}
        return {"valid": None, "message": f"OpenSubtitles membalas HTTP {resp.status_code}; key belum dapat dipastikan."}
    if setting == "nzbfinder_api_key":
        base = (os.environ.get("TBH_NZBFINDER_BASE") or "https://nzbfinder.ws").rstrip("/")
        try:
            resp = meta_eng.HTTP_SESSION.get(
                f"{base}/api",
                params={"t": "search", "q": "matrix", "apikey": key, "limit": 1},
                timeout=12,
            )
        except Exception:
            return {"valid": None, "message": "Tidak dapat menghubungi NZBFinder."}
        if resp.status_code == 200:
            return {"valid": True, "message": "Key NZBFinder valid (uji 1 hit API)."}
        if resp.status_code in (401, 403):
            return {
                "valid": False,
                "message": (
                    f"NZBFinder menolak API key (HTTP {resp.status_code}). "
                    "Pastikan key berasal dari halaman akun NZBFinder utama (bukan Spotweb), "
                    "sudah di-generate/aktif, dan tidak tercampur URL atau spasi."
                ),
            }
        if resp.status_code == 429:
            return {
                "valid": None,
                "message": "Kuota/rate limit NZBFinder tercapai; key belum dapat dipastikan.",
            }
        return {
            "valid": None,
            "message": f"NZBFinder membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    if setting == "trakt_client_id":
        try:
            resp = meta_eng.HTTP_SESSION.get(
                "https://api.trakt.tv/movies/trending",
                headers={
                    "trakt-api-key": key,
                    "trakt-api-version": "2",
                    "User-Agent": "TorBoxMediaHub/1.0",
                },
                params={"limit": 1},
                timeout=12,
            )
        except Exception:
            return {"valid": None, "message": "Tidak dapat menghubungi Trakt."}
        if resp.status_code == 200:
            return {"valid": True, "message": "Client ID Trakt valid."}
        if resp.status_code in (401, 403):
            return {"valid": False, "message": f"Trakt menolak Client ID (HTTP {resp.status_code})."}
        return {"valid": None, "message": f"Trakt membalas HTTP {resp.status_code}; Client ID belum dapat dipastikan."}
    if setting == "nzbgeek_api_key":
        base = (os.environ.get("TBH_NZBGEEK_BASE") or "https://api.nzbgeek.info").rstrip("/")
        try:
            resp = meta_eng.HTTP_SESSION.get(
                f"{base}/api",
                params={"t": "caps", "o": "json", "apikey": key},
                timeout=12,
            )
        except Exception:
            return {"valid": None, "message": "Tidak dapat menghubungi NZBGeek."}
        if resp.status_code == 200:
            details: Dict[str, Any] = {}
            ids = _caps_category_ids(resp)
            flag = _has_xxx_category(ids)
            if flag is not None:
                details["xxx_categories"] = flag
            if ids:
                details["categories_count"] = len(ids)
            message = "Key NZBGeek valid (uji caps). " + _category_notes(details)
            return {"valid": True, "message": message.strip(), **details}
        if resp.status_code in (401, 403):
            return {
                "valid": False,
                "message": (
                    f"NZBGeek menolak API key (HTTP {resp.status_code}). "
                    "Pastikan key diambil dari halaman akun NZBGeek dan akun berstatus premium."
                ),
            }
        if resp.status_code == 429:
            return {
                "valid": None,
                "message": "Kuota/rate limit NZBGeek tercapai; key belum dapat dipastikan.",
            }
        return {
            "valid": None,
            "message": f"NZBGeek membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    if setting == "drunkenslug_api_key":
        base = (os.environ.get("TBH_DRUNKENSLUG_BASE") or "https://drunkenslug.com").rstrip("/")
        try:
            resp = meta_eng.HTTP_SESSION.get(
                f"{base}/api",
                params={
                    "t": "search",
                    "q": "torboxmediahub-key-check",
                    "apikey": key,
                    "o": "json",
                    "limit": 1,
                },
                timeout=12,
            )
        except Exception:
            return {"valid": None, "message": "Tidak dapat menghubungi DrunkenSlug."}
        body_code = _newznab_error(getattr(resp, "text", ""))
        if resp.status_code in (401, 403) or body_code in (401, 403):
            return {
                "valid": False,
                "message": (
                    f"DrunkenSlug menolak API key (HTTP {body_code or resp.status_code}). "
                    "Salin key dari halaman drunkenslug.com/apihelp saat sudah login."
                ),
            }
        if resp.status_code == 429 or body_code == 429:
            return {
                "valid": None,
                "message": "Kuota/rate limit DrunkenSlug tercapai; key belum dapat dipastikan.",
            }
        if resp.status_code != 200:
            return {
                "valid": None,
                "message": f"DrunkenSlug membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
            }
        if body_code:
            return {
                "valid": False,
                "message": f"DrunkenSlug membalas error {body_code}; key belum dapat dipastikan.",
            }
        details: Dict[str, Any] = {}
        try:
            caps = meta_eng.HTTP_SESSION.get(
                f"{base}/api",
                params={"t": "caps", "o": "json", "apikey": key},
                timeout=12,
            )
            if getattr(caps, "status_code", None) == 200:
                ids = _caps_category_ids(caps)
                flag = _has_xxx_category(ids)
                if flag is not None:
                    details["xxx_categories"] = flag
                if ids:
                    details["categories_count"] = len(ids)
        except Exception:
            pass
        message = "Key DrunkenSlug valid (uji pencarian). " + _category_notes(details)
        return {"valid": True, "message": message.strip(), **details}
    if setting in ("newznab_api_key", "prowlarr_api_key"):
        source = "newznab" if setting == "newznab_api_key" else "prowlarr"
        base, _err = normalize_indexer_base_url(url or _stored_indexer_url(source))
        if not base:
            return {
                "valid": None,
                "message": "Isi dan simpan URL indexer dulu agar API key bisa diuji.",
            }
        label = "Newznab" if source == "newznab" else "Prowlarr"
        try:
            if source == "newznab":
                endpoint = base if base.lower().endswith("/api") else f"{base}/api"
                resp = meta_eng.HTTP_SESSION.get(
                    endpoint,
                    params={"t": "caps", "apikey": key, "o": "json"},
                    timeout=12,
                )
            else:
                resp = meta_eng.HTTP_SESSION.get(
                    f"{base}/api/v1/system/status",
                    headers={"X-Api-Key": key, "Accept": "application/json"},
                    timeout=12,
                )
        except Exception:
            return {"valid": None, "message": f"Tidak dapat menghubungi {label}."}
        if resp.status_code == 200:
            details: Dict[str, Any] = {}
            if source == "newznab":
                ids = _caps_category_ids(resp)
                flag = _has_xxx_category(ids)
                if flag is not None:
                    details["xxx_categories"] = flag
                if ids:
                    details["categories_count"] = len(ids)
            else:
                details.update(_prowlarr_summary(base, key))
                # A successful connection test usually follows a URL/key or
                # indexer change, so drop cached searches for the old state.
                try:
                    import discovery_indexers as disc_idx

                    disc_idx.clear_prowlarr_cache()
                except Exception:
                    pass
            message = f"Key {label} valid. " + _category_notes(details)
            return {"valid": True, "message": message.strip(), **details}
        if resp.status_code in (401, 403):
            return {"valid": False, "message": f"{label} menolak API key (HTTP {resp.status_code})."}
        return {
            "valid": None,
            "message": f"{label} membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    return {"valid": None, "message": "Uji key belum didukung untuk provider ini."}
