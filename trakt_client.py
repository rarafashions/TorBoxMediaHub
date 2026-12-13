"""Trakt.tv client: PKCE OAuth 2.0, token refresh, feeds, search, and sync.

The app is a local, single-user tool served on loopback.  Trakt API apps
created today are PKCE-only and are issued no Client Secret, so this module
implements the Authorization Code Flow with PKCE (S256) and never sends a
secret.  Three personal surfaces are exposed as feeds:

* ``recommended`` - ``/recommendations/movies`` + ``/recommendations/shows``
* ``watchlist``   - ``/sync/watchlist/movies`` + ``/sync/watchlist/shows``
* ``liked``       - ``/users/me/likes/lists`` then each list's items

Contract rules:

* Only this module talks to Trakt.  The browser never sees a token, a client
  secret, or an arbitrary URL to fetch.
* Tokens and the client id live in server settings; the browser receives only
  a connected flag and the username.
* Feeds are normalized to the same card shape the Discovery grid consumes, so
  a title can be resolved to sources and sent to TorBox without a second UI.
"""

import base64
import hashlib
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode

import requests

import database_manager as db

API_BASE = "https://api.trakt.tv"
AUTH_BASE = "https://auth.trakt.tv"
AUTHORIZE_URL = f"{AUTH_BASE}/oauth/authorize"
TOKEN_URL = f"{AUTH_BASE}/oauth/token"
REVOKE_URL = f"{AUTH_BASE}/oauth/revoke"

DEFAULT_REDIRECT_PATH = "/api/trakt/callback"
REQUEST_TIMEOUT = 15.0
TOKEN_REFRESH_MARGIN = 300  # refresh five minutes before the 7-day expiry

# Setting keys owned by this module.  Client id is public in an authorize URL
# but is still stored server-side; tokens never leave the server.
SETTING_CLIENT_ID = "trakt_client_id"
SETTING_ACCESS_TOKEN = "trakt_access_token"
SETTING_REFRESH_TOKEN = "trakt_refresh_token"
SETTING_EXPIRES_AT = "trakt_expires_at"
SETTING_USERNAME = "trakt_username"
SETTING_REDIRECT_URI = "trakt_redirect_uri"

# In-memory PKCE state for one sign-in at a time.  A local app has a single
# user, so a small map plus TTL is enough; a restarted server simply asks the
# user to reconnect.
_PENDING: Dict[str, Dict[str, Any]] = {}
_PENDING_LOCK = threading.Lock()
PENDING_TTL = 900.0  # 15 minutes


class TraktError(Exception):
    """Raised for any Trakt failure with a user-facing Indonesian message."""

    def __init__(self, message: str, status: int = 400, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


# --------------------------------------------------------------------------
# PKCE helpers
# --------------------------------------------------------------------------

def _base64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_verifier(length: int = 64) -> str:
    """A 43-128 char code verifier from the PKCE allowed alphabet."""
    length = max(43, min(128, int(length)))
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def challenge_for(verifier: str) -> str:
    """S256 challenge: base64url(sha256(verifier)) without padding."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _base64url(digest)


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
    force_login: bool = False,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if force_login:
        params["prompt"] = "login"
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


# --------------------------------------------------------------------------
# Pending sign-in state
# --------------------------------------------------------------------------

def _now() -> float:
    return time.time()


def _prune_pending() -> None:
    cutoff = _now() - PENDING_TTL
    for key in [k for k, v in _PENDING.items() if v.get("created_at", 0) < cutoff]:
        _PENDING.pop(key, None)


def start_pending(redirect_uri: str, force_login: bool = False) -> Dict[str, str]:
    """Create verifier/state, remember them, and return the authorize URL."""
    client_id = (db.get_settings().get(SETTING_CLIENT_ID) or "").strip()
    if not client_id:
        raise TraktError(
            "Trakt Client ID belum diatur. Buka Pengaturan > Trakt lalu simpan Client ID.",
            status=400,
            code="missing_client_id",
        )
    verifier = generate_verifier()
    state = secrets.token_urlsafe(24)
    challenge = challenge_for(verifier)
    with _PENDING_LOCK:
        _prune_pending()
        _PENDING[state] = {
            "verifier": verifier,
            "redirect_uri": redirect_uri,
            "created_at": _now(),
        }
    return {
        "authorize_url": build_authorize_url(
            client_id, redirect_uri, state, challenge, force_login=force_login
        ),
        "state": state,
    }


def take_pending(state: str) -> Optional[Dict[str, str]]:
    """Consume the pending record for ``state``; one state, one exchange."""
    if not state:
        return None
    with _PENDING_LOCK:
        _prune_pending()
        return _PENDING.pop(state, None)


# --------------------------------------------------------------------------
# Token lifecycle
# --------------------------------------------------------------------------

def _headers(client_id: str, access_token: str = "") -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "trakt-api-key": client_id,
        "trakt-api-version": "2",
        "User-Agent": "TorBoxMediaHub/1.0",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def _save_tokens(payload: Dict[str, Any]) -> None:
    access = str(payload.get("access_token") or "").strip()
    refresh = str(payload.get("refresh_token") or "").strip()
    try:
        expires_in = int(payload.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    expires_at = int(_now() + expires_in) if expires_in else 0
    updates: Dict[str, Any] = {
        SETTING_ACCESS_TOKEN: access,
        SETTING_REFRESH_TOKEN: refresh,
        SETTING_EXPIRES_AT: str(expires_at),
    }
    # Write directly: save_settings() intentionally skips masked secrets, and
    # the browser must never be the source of a token write.
    with db.get_connection() as conn:
        for key, value in updates.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        conn.commit()


def _clear_tokens() -> None:
    with db.get_connection() as conn:
        conn.execute(
            "DELETE FROM settings WHERE key IN (?, ?, ?, ?)",
            (
                SETTING_ACCESS_TOKEN,
                SETTING_REFRESH_TOKEN,
                SETTING_EXPIRES_AT,
                SETTING_USERNAME,
            ),
        )
        conn.commit()


def store_username(username: str) -> None:
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (SETTING_USERNAME, username or ""),
        )
        conn.commit()


def exchange_code(code: str, verifier: str, redirect_uri: str) -> Dict[str, Any]:
    settings = db.get_settings()
    client_id = (settings.get(SETTING_CLIENT_ID) or "").strip()
    if not client_id:
        raise TraktError("Trakt Client ID belum diatur.", code="missing_client_id")
    body = {
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    try:
        resp = requests.post(TOKEN_URL, json=body, headers=_headers(client_id), timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise TraktError(f"Tidak dapat menghubungi Trakt: {exc}", status=502, code="network") from exc
    if resp.status_code != 200:
        raise TraktError(
            "Trakt menolak penukaran kode otorisasi. Coba hubungkan ulang.",
            status=400,
            code="token_exchange_failed",
        )
    payload = resp.json() if resp.content else {}
    if not payload.get("access_token"):
        raise TraktError("Trakt tidak mengembalikan access token.", code="token_missing")
    _save_tokens(payload)
    return payload


def refresh_access_token() -> str:
    """Refresh using the single-use refresh token and persist the new pair."""
    settings = db.get_settings()
    client_id = (settings.get(SETTING_CLIENT_ID) or "").strip()
    refresh = (settings.get(SETTING_REFRESH_TOKEN) or "").strip()
    redirect_uri = (settings.get(SETTING_REDIRECT_URI) or "").strip()
    if not client_id or not refresh:
        raise TraktError("Sesi Trakt tidak dapat diperbarui; hubungkan ulang.", code="no_refresh")
    body = {
        "refresh_token": refresh,
        "client_id": client_id,
        "grant_type": "refresh_token",
    }
    if redirect_uri:
        body["redirect_uri"] = redirect_uri
    try:
        resp = requests.post(TOKEN_URL, json=body, headers=_headers(client_id), timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise TraktError(f"Tidak dapat menyegarkan sesi Trakt: {exc}", status=502, code="network") from exc
    if resp.status_code != 200:
        # A refresh token predating an auth migration is unusable; clearing
        # forces a clean reconnect instead of looping on a dead token.
        _clear_tokens()
        raise TraktError(
            "Sesi Trakt sudah tidak valid. Silakan hubungkan ulang akun.",
            status=401,
            code="refresh_failed",
        )
    payload = resp.json() if resp.content else {}
    if not payload.get("access_token"):
        _clear_tokens()
        raise TraktError("Gagal menyegarkan sesi Trakt.", status=401, code="token_missing")
    _save_tokens(payload)
    return payload["access_token"]


def _current_access_token(force_refresh: bool = False) -> str:
    settings = db.get_settings()
    access = (settings.get(SETTING_ACCESS_TOKEN) or "").strip()
    if not access:
        raise TraktError("Akun Trakt belum terhubung.", status=401, code="not_connected")
    try:
        expires_at = int(settings.get(SETTING_EXPIRES_AT) or 0)
    except (TypeError, ValueError):
        expires_at = 0
    if force_refresh or (expires_at and _now() >= (expires_at - TOKEN_REFRESH_MARGIN)):
        return refresh_access_token()
    return access


def revoke_and_clear() -> None:
    settings = db.get_settings()
    client_id = (settings.get(SETTING_CLIENT_ID) or "").strip()
    access = (settings.get(SETTING_ACCESS_TOKEN) or "").strip()
    refresh = (settings.get(SETTING_REFRESH_TOKEN) or "").strip()
    for token in (access, refresh):
        if not token or not client_id:
            continue
        try:
            requests.post(
                REVOKE_URL,
                json={"token": token, "client_id": client_id},
                headers=_headers(client_id),
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException:
            pass
    _clear_tokens()


# --------------------------------------------------------------------------
# Low-level API
# --------------------------------------------------------------------------

def api_get(path: str, params: Optional[Dict[str, Any]] = None, retry: bool = True) -> Any:
    """GET a Trakt API path with the stored token, refreshing once on 401."""
    settings = db.get_settings()
    client_id = (settings.get(SETTING_CLIENT_ID) or "").strip()
    if not client_id:
        raise TraktError("Trakt Client ID belum diatur.", code="missing_client_id")
    token = _current_access_token()
    url = f"{API_BASE}{path}"
    try:
        resp = requests.get(url, params=params, headers=_headers(client_id, token), timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise TraktError(f"Tidak dapat menghubungi Trakt: {exc}", status=502, code="network") from exc
    if resp.status_code == 401 and retry:
        token = _current_access_token(force_refresh=True)
        try:
            resp = requests.get(
                url, params=params, headers=_headers(client_id, token), timeout=REQUEST_TIMEOUT
            )
        except requests.RequestException as exc:
            raise TraktError(f"Tidak dapat menghubungi Trakt: {exc}", status=502, code="network") from exc
    if resp.status_code == 401:
        _clear_tokens()
        raise TraktError("Sesi Trakt sudah tidak valid. Hubungkan ulang.", status=401, code="unauthorized")
    if resp.status_code == 403:
        raise TraktError("Trakt menolak permintaan (akses ditolak).", status=403, code="forbidden")
    if resp.status_code == 429:
        raise TraktError("Terlalu banyak permintaan ke Trakt. Coba lagi sebentar.", status=429, code="rate_limited")
    if resp.status_code >= 400:
        raise TraktError(f"Trakt mengembalikan status {resp.status_code}.", status=502, code="http_error")
    return resp.json() if resp.content else []


def api_post(path: str, payload: Dict[str, Any], retry: bool = True) -> Any:
    """POST to Trakt with the stored token, refreshing once on 401."""
    settings = db.get_settings()
    client_id = (settings.get(SETTING_CLIENT_ID) or "").strip()
    if not client_id:
        raise TraktError("Trakt Client ID belum diatur.", code="missing_client_id")
    token = _current_access_token()
    url = f"{API_BASE}{path}"
    try:
        resp = requests.post(
            url, json=payload, headers=_headers(client_id, token), timeout=REQUEST_TIMEOUT
        )
    except requests.RequestException as exc:
        raise TraktError(f"Tidak dapat menghubungi Trakt: {exc}", status=502, code="network") from exc
    if resp.status_code == 401 and retry:
        token = _current_access_token(force_refresh=True)
        try:
            resp = requests.post(
                url, json=payload, headers=_headers(client_id, token), timeout=REQUEST_TIMEOUT
            )
        except requests.RequestException as exc:
            raise TraktError(f"Tidak dapat menghubungi Trakt: {exc}", status=502, code="network") from exc
    if resp.status_code == 401:
        _clear_tokens()
        raise TraktError("Sesi Trakt sudah tidak valid. Hubungkan ulang.", status=401, code="unauthorized")
    if resp.status_code == 403:
        raise TraktError("Trakt menolak permintaan (akses ditolak).", status=403, code="forbidden")
    if resp.status_code == 429:
        raise TraktError("Terlalu banyak permintaan ke Trakt. Coba lagi sebentar.", status=429, code="rate_limited")
    if resp.status_code >= 400:
        raise TraktError(f"Trakt mengembalikan status {resp.status_code}.", status=502, code="http_error")
    return resp.json() if resp.content else {}


def fetch_username() -> str:
    data = api_get("/users/me", {"extended": "full"})
    if isinstance(data, dict):
        return str(data.get("username") or data.get("name") or "").strip()
    return ""


def search_media(query: str, media_type: str = "movie", limit: int = 20) -> List[Dict[str, Any]]:
    """Search Trakt movies or shows and return the shared card shape."""
    query = str(query or "").strip()
    media_type = str(media_type or "movie").strip().lower()
    if len(query) < 2:
        raise TraktError("Kata pencarian Trakt minimal 2 karakter.", code="query_short")
    if media_type not in ("movie", "show"):
        raise TraktError("Jenis pencarian Trakt tidak dikenal.", code="invalid_type")
    limit = max(1, min(int(limit), 50))
    payload = api_get(
        f"/search/{media_type}",
        {"query": query, "limit": limit, "extended": "full,images"},
    )
    rows: List[Dict[str, Any]] = []
    if not isinstance(payload, list):
        return rows
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        media = entry.get(media_type)
        row = normalize_media(media, media_type) if isinstance(media, dict) else None
        if row:
            row["source"] = "trakt_search"
            rows.append(row)
    return _dedupe_sort(rows)


# --------------------------------------------------------------------------
# Feed normalization
# --------------------------------------------------------------------------

def _poster_url(media: Dict[str, Any]) -> str:
    """Extract a poster URL from the various shapes Trakt returns.

    ``extended=images`` may return poster as a plain string URL, a list of
    dicts, a list of strings, or a dict with ``full``/``thumb`` keys.  Handle
    every variant so a shape change on one endpoint never 500s the feed.
    """
    images = media.get("images") if isinstance(media, dict) else None
    if not isinstance(images, dict):
        return ""
    poster = images.get("poster")
    if not poster:
        return ""
    if isinstance(poster, str):
        return poster
    if isinstance(poster, dict):
        return str(poster.get("full") or poster.get("thumb") or "")
    if isinstance(poster, list):
        for entry in poster:
            if isinstance(entry, str) and entry:
                return entry
            if isinstance(entry, dict):
                val = entry.get("full") or entry.get("thumb")
                if val:
                    return str(val)
    return ""


def _absolute_image_url(raw: str) -> str:
    """Normalize a Trakt image reference to an absolute HTTPS URL.

    Trakt returns image paths without a scheme (``walter-r2.trakt.tv/...``),
    which a browser resolves relative to the page and fails to load.
    """
    url = str(raw or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if not url.lower().startswith(("http://", "https://")):
        return "https://" + url
    return url


def _proxied_poster_url(media: Dict[str, Any]) -> str:
    """Return a local proxy path for a Trakt poster.

    Trakt's terms forbid hotlinking: images must be fetched server-side and
    cached.  Routing through ``/api/discover/poster-proxy`` keeps the browser
    from ever contacting Trakt's CDN and satisfies that requirement.
    """
    raw = _poster_url(media)
    if not raw:
        return ""
    absolute = _absolute_image_url(raw)
    if not absolute.startswith("https://"):
        return ""
    return "/api/discover/poster-proxy?url=" + quote(absolute, safe="")


def _ids(media: Dict[str, Any]) -> Dict[str, Any]:
    ids = media.get("ids") or {}
    return ids if isinstance(ids, dict) else {}


def normalize_media(media: Dict[str, Any], media_type: str) -> Optional[Dict[str, Any]]:
    """Turn one Trakt movie/show object into a Discovery card row."""
    if not isinstance(media, dict):
        return None
    title = str(media.get("title") or "").strip()
    if not title:
        return None
    ids = _ids(media)
    tmdb_id = ids.get("tmdb")
    try:
        tmdb_int = int(tmdb_id) if tmdb_id else None
    except (TypeError, ValueError):
        tmdb_int = None
    try:
        year = int(media.get("year")) if media.get("year") else None
    except (TypeError, ValueError):
        year = None
    try:
        rating = round(float(media.get("rating") or 0), 1)
    except (TypeError, ValueError):
        rating = 0.0
    category = "tv_show" if media_type == "show" else "general_movie"
    row_id = f"trakt:{media_type}:{ids.get('trakt') or tmdb_int or title}"
    genres = media.get("genres")
    if isinstance(genres, str):
        genres = [genres]
    elif not isinstance(genres, list):
        genres = []
    runtime = media.get("runtime")
    try:
        runtime = int(runtime) if runtime else None
    except (TypeError, ValueError):
        runtime = None
    return {
        "id": row_id,
        "tmdb_id": tmdb_int,
        "trakt_id": ids.get("trakt"),
        "imdb_id": ids.get("imdb") or "",
        "anilist_id": None,
        "media_type": "tv" if media_type == "show" else "movie",
        "title": title,
        "year": year,
        "rating": rating,
        "poster_url": _proxied_poster_url(media),
        "poster_source": _absolute_image_url(_poster_url(media)),
        "overview": (str(media.get("overview") or ""))[:240],
        "category": category,
        "search_query": title,
        "genres": genres,
        "runtime": runtime,
        "source": "trakt",
    }


def _unwrap_entries(payload: Any, media_type: str) -> List[Dict[str, Any]]:
    """Recommendations return bare media; watchlist returns wrapped entries."""
    rows: List[Dict[str, Any]] = []
    if not isinstance(payload, list):
        return rows
    key = "show" if media_type == "show" else "movie"
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        media = entry.get(key) if isinstance(entry.get(key), dict) else entry
        row = normalize_media(media, media_type)
        if row:
            if entry.get("listed_at"):
                row["listed_at"] = entry.get("listed_at")
            if entry.get("notes"):
                row["notes"] = entry.get("notes")
            rows.append(row)
    return rows


def _dedupe_sort(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    result = []
    for row in rows:
        key = (row.get("media_type"), row.get("tmdb_id") or row.get("title", "").lower())
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


def fetch_recommended(limit: int = 40) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 100))
    movies = api_get("/recommendations/movies", {"limit": limit, "extended": "full,images"})
    shows = api_get("/recommendations/shows", {"limit": limit, "extended": "full,images"})
    return _dedupe_sort(_unwrap_entries(movies, "movie") + _unwrap_entries(shows, "show"))


def fetch_watchlist(limit: int = 100) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 100))
    movies = api_get("/sync/watchlist/movies", {"limit": limit, "extended": "full,images"})
    shows = api_get("/sync/watchlist/shows", {"limit": limit, "extended": "full,images"})
    return _dedupe_sort(_unwrap_entries(movies, "movie") + _unwrap_entries(shows, "show"))


def fetch_liked_lists(limit: int = 100) -> List[Dict[str, Any]]:
    """Liked personal lists, newest first, reduced to what the UI needs."""
    payload = api_get("/users/me/likes/lists", {"limit": limit, "extended": "full"})
    lists: List[Dict[str, Any]] = []
    if not isinstance(payload, list):
        return lists
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        lst = entry.get("list") if isinstance(entry.get("list"), dict) else {}
        ids = lst.get("ids") or {}
        user = lst.get("user") or {}
        slug = ids.get("slug") or ""
        if not slug:
            continue
        lists.append({
            "slug": slug,
            "name": str(lst.get("name") or "Daftar"),
            "description": str(lst.get("description") or ""),
            "item_count": lst.get("item_count"),
            "likes": lst.get("likes"),
            "user": str(user.get("username") or ""),
            "liked_at": entry.get("liked_at"),
        })
    return lists


def fetch_list_items(user: str, slug: str, limit: int = 100) -> List[Dict[str, Any]]:
    """Items of one personal list (movies + shows) as card rows."""
    limit = max(1, min(int(limit), 100))
    path = f"/users/{user}/lists/{slug}/items/movie,show"
    payload = api_get(path, {"limit": limit, "extended": "full,images"})
    rows: List[Dict[str, Any]] = []
    if not isinstance(payload, list):
        return rows
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        media_type = str(entry.get("type") or "").lower()
        media = entry.get("movie") if media_type == "movie" else entry.get("show") if media_type == "show" else None
        if not isinstance(media, dict):
            continue
        row = normalize_media(media, "movie" if media_type == "movie" else "show")
        if row:
            row["source"] = "trakt_list"
            rows.append(row)
    return _dedupe_sort(rows)


def _trakt_media_kind(row: Dict[str, Any]) -> str:
    """Classify a Library row as ``movie`` or ``show`` for Trakt.

    ``media_items`` has no ``media_type`` column; the catalog stores
    ``content_category`` plus season/episode numbers. Trakt rows from other
    callers may still carry ``media_type``, so honour it first and then fall
    back to the catalog fields instead of defaulting every row to a movie.
    """
    media_type = str(row.get("media_type") or "").lower()
    if media_type in ("tv", "show", "series"):
        return "show"
    if media_type in ("movie", "film"):
        return "movie"
    category = str(row.get("content_category") or "").lower()
    if category in ("tv_show", "anime", "donghua"):
        return "show"
    if row.get("season_num") is not None or row.get("episode_num") is not None:
        return "show"
    return "movie"


def _as_positive_int(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number >= 0 else 0


def _trakt_sync_count(value: Any) -> int:
    """Total a Trakt sync counter, which can be an int or a nested mapping.

    ``/sync/history`` answers ``{"added": {"movies": 2, "episodes": 3},
    "existing": {...}, "not_found": {...}}``. ``int(dict)`` raised a
    TypeError and turned every real sync into a 500.
    """
    if isinstance(value, dict):
        return sum(_trakt_sync_count(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return len(value)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def sync_watched_library(limit: int = 500) -> Dict[str, Any]:
    """Send watched Library items with TMDB IDs to Trakt history.

    This is deliberately one-way and explicit: the local Library is read,
    nothing is deleted or marked unwatched, and rows without a TMDB ID are
    skipped instead of guessing by title. Shows are pushed as exact episodes;
    a show row without season/episode numbers is skipped rather than marking
    an entire series watched.
    """
    limit = max(1, min(int(limit), 500))
    local_rows = db.query_media_items(watched_status="watched", limit=limit)
    movies: List[Dict[str, Any]] = []
    # tmdb id -> {season number -> set of episode numbers}
    show_episodes: Dict[int, Dict[int, set]] = {}
    skipped_no_id = 0
    skipped_no_episode = 0
    seen_movies = set()
    for row in local_rows:
        try:
            tmdb_id = int(row.get("tmdb_id") or 0)
        except (TypeError, ValueError):
            tmdb_id = 0
        if tmdb_id <= 0:
            skipped_no_id += 1
            continue
        if _trakt_media_kind(row) == "show":
            season_num = _as_positive_int(row.get("season_num"))
            episode_num = _as_positive_int(row.get("episode_num"))
            if episode_num <= 0:
                skipped_no_episode += 1
                continue
            seasons = show_episodes.setdefault(tmdb_id, {})
            seasons.setdefault(season_num, set()).add(episode_num)
            continue
        if tmdb_id in seen_movies:
            continue
        seen_movies.add(tmdb_id)
        movies.append({"ids": {"tmdb": tmdb_id}})

    shows: List[Dict[str, Any]] = []
    for tmdb_id, seasons in show_episodes.items():
        shows.append({
            "ids": {"tmdb": tmdb_id},
            "seasons": [
                {
                    "number": season_num,
                    "episodes": [{"number": episode_num} for episode_num in sorted(episodes)],
                }
                for season_num, episodes in sorted(seasons.items())
            ],
        })

    added = 0
    existing = 0
    not_found = 0
    for start in range(0, max(len(movies), len(shows)), 100):
        payload: Dict[str, Any] = {}
        if movies[start:start + 100]:
            payload["movies"] = movies[start:start + 100]
        if shows[start:start + 100]:
            payload["shows"] = shows[start:start + 100]
        if not payload:
            continue
        result = api_post("/sync/history", payload)
        if isinstance(result, dict):
            added += _trakt_sync_count(result.get("added"))
            existing += _trakt_sync_count(result.get("existing"))
            not_found += _trakt_sync_count(result.get("not_found"))
    return {
        "submitted": len(movies) + len(shows),
        "movies": len(movies),
        "shows": len(shows),
        "skipped": skipped_no_id + skipped_no_episode,
        "skipped_no_id": skipped_no_id,
        "skipped_no_episode": skipped_no_episode,
        "added": added,
        "existing": existing,
        "not_found": not_found,
    }


def _watched_keys(
    movies: Any,
    shows: Any,
) -> Tuple[set, set]:
    """Extract safe TMDB matching keys from Trakt watched responses.

    Movie keys are ``("movie", tmdb_id)``.  Episode keys are
    ``("show", tmdb_id, season, episode)``.  A show without episode data is
    intentionally ignored rather than marking an entire local series watched.
    """
    movie_keys = set()
    episode_keys = set()
    for entry in movies if isinstance(movies, list) else []:
        if not isinstance(entry, dict):
            continue
        media = entry.get("movie") if isinstance(entry.get("movie"), dict) else entry
        ids = _ids(media if isinstance(media, dict) else {})
        try:
            tmdb_id = int(ids.get("tmdb") or 0)
        except (TypeError, ValueError):
            tmdb_id = 0
        if tmdb_id > 0:
            movie_keys.add(("movie", tmdb_id))
    for entry in shows if isinstance(shows, list) else []:
        if not isinstance(entry, dict):
            continue
        media = entry.get("show") if isinstance(entry.get("show"), dict) else {}
        ids = _ids(media)
        try:
            tmdb_id = int(ids.get("tmdb") or 0)
        except (TypeError, ValueError):
            tmdb_id = 0
        if tmdb_id <= 0:
            continue
        seasons = entry.get("seasons")
        for season in seasons if isinstance(seasons, list) else []:
            if not isinstance(season, dict):
                continue
            try:
                season_num = int(season.get("number"))
            except (TypeError, ValueError):
                continue
            episodes = season.get("episodes")
            for episode in episodes if isinstance(episodes, list) else []:
                if not isinstance(episode, dict):
                    continue
                try:
                    episode_num = int(episode.get("number"))
                except (TypeError, ValueError):
                    continue
                if season_num >= 0 and episode_num > 0:
                    episode_keys.add(("show", tmdb_id, season_num, episode_num))
    return movie_keys, episode_keys


def pull_watched_library(limit: int = 5000) -> Dict[str, Any]:
    """Mark matching local Library rows watched from Trakt.

    Pull is additive by design: it never marks a local item unwatched.  Episode
    rows require an exact TMDB/season/episode match, preventing a watched show
    response from incorrectly marking an entire season or series.
    """
    limit = max(1, min(int(limit), 5000))
    movies = api_get("/sync/watched/movies", {"extended": "full,images"})
    shows = api_get("/sync/watched/shows", {"extended": "full,images"})
    movie_keys, episode_keys = _watched_keys(movies, shows)
    local_rows = db.query_media_items(limit=limit)
    matched = 0
    already_watched = 0
    for row in local_rows:
        try:
            tmdb_id = int(row.get("tmdb_id") or 0)
        except (TypeError, ValueError):
            tmdb_id = 0
        if _trakt_media_kind(row) == "movie":
            key_matches = ("movie", tmdb_id) in movie_keys
        else:
            try:
                season_num = int(row.get("season_num"))
                episode_num = int(row.get("episode_num"))
            except (TypeError, ValueError):
                key_matches = False
            else:
                key_matches = ("show", tmdb_id, season_num, episode_num) in episode_keys
        if not key_matches:
            continue
        if int(row.get("is_watched") or 0):
            already_watched += 1
            continue
        db.update_media_watched(int(row["id"]), 1)
        matched += 1
    return {
        "remote_movies": len(movie_keys),
        "remote_episodes": len(episode_keys),
        "matched": matched,
        "already_watched": already_watched,
    }


def sync_watched_two_way(limit: int = 500) -> Dict[str, Any]:
    """Push local watched state and additively pull Trakt watched state."""
    pushed = sync_watched_library(limit=limit)
    pulled = pull_watched_library()
    return {
        **pushed,
        "pulled": pulled["matched"],
        "already_watched": pulled["already_watched"],
        "remote_movies": pulled["remote_movies"],
        "remote_episodes": pulled["remote_episodes"],
    }


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------

def connection_status() -> Dict[str, Any]:
    settings = db.get_settings()
    client_id = (settings.get(SETTING_CLIENT_ID) or "").strip()
    access = (settings.get(SETTING_ACCESS_TOKEN) or "").strip()
    refresh = (settings.get(SETTING_REFRESH_TOKEN) or "").strip()
    username = (settings.get(SETTING_USERNAME) or "").strip()
    connected = bool(access or refresh)
    return {
        "configured": bool(client_id),
        "connected": connected,
        "username": username,
        "expires_at": int(settings.get(SETTING_EXPIRES_AT) or 0),
    }


def feed_rows(kind: str, limit: int = 40) -> List[Dict[str, Any]]:
    kind = (kind or "recommended").strip().lower()
    if kind == "watchlist":
        return fetch_watchlist(limit)
    if kind == "liked":
        return fetch_liked_lists(limit)
    return fetch_recommended(limit)
