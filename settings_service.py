"""Provider API-key probes used by the settings screen."""

import os
from typing import Any, Dict

import metadata_engine as meta_eng
import subtitle_engine as sub_eng
from discovery_support import normalize_indexer_base_url, sanitize_api_key
from torbox_api import TORBOX_API_BASE


def _stored_indexer_url(source: str) -> str:
    try:
        import database_manager as db

        return str(db.get_settings().get(f"{source}_url") or "")
    except Exception:
        return ""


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
            return {"valid": True, "message": f"Key {label} valid."}
        if resp.status_code in (401, 403):
            return {"valid": False, "message": f"{label} menolak API key (HTTP {resp.status_code})."}
        return {
            "valid": None,
            "message": f"{label} membalas HTTP {resp.status_code}; key belum dapat dipastikan.",
        }
    return {"valid": None, "message": "Uji key belum didukung untuk provider ini."}
