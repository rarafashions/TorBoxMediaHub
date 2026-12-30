"""Public torrent/NZB search providers and release parsing.

Extracted from app.py during the modularization. The aggregators that
orchestrate these providers stay in app.py so route-level test patches keep
working, while the HTTP adapters and candidate parsers live here.
"""

import hashlib
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from feed_parser import feed_tag, parse_feed

import database_manager as db
import discovery_indexers as disc_idx
import metadata_engine as meta_eng
from discovery_support import sanitize_api_key
from import_policy import _release_quality_score


def _extract_infohash_from_magnet(magnet: str) -> Optional[str]:
    m = re.search(r"urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", magnet or "", re.IGNORECASE)
    if m:
        return m.group(1).lower()
    return None


def _provider_outcome(
    diagnostics: Optional[List[Dict[str, Any]]],
    key: str,
    label: str,
    started: float,
    count: int,
    *,
    error: Optional[BaseException] = None,
    status_code: Optional[int] = None,
    headers: Any = None,
) -> None:
    """Record one provider attempt through the shared breaker + diagnostic shape.

    Every public provider must feed the same health registry; before this the
    legacy inline searches never tripped the breaker and stayed invisible in
    /api/discover/providers.
    """
    elapsed = int((time.monotonic() - started) * 1000)
    if error is not None:
        row = disc_idx.record_provider_failure(
            key, label, str(error), error=type(error).__name__, elapsed_ms=elapsed
        )
    elif status_code is not None and status_code != 200:
        row = disc_idx.record_provider_failure(
            key, label, f"HTTP {status_code}",
            http_status=status_code, elapsed_ms=elapsed, headers=headers,
        )
    else:
        row = disc_idx.record_provider_success(key, label, count, elapsed)
    if diagnostics is not None:
        diagnostics.append(row)


def _resolve_imdb_id_from_tmdb(tmdb_id: Optional[int], api_key: str, media_type: str = "tv") -> Optional[str]:
    """Resolves IMDb ID (tt...) from TMDb TV or Movie ID so Stremio addons (Torrentio) return full results."""
    if not tmdb_id or not api_key:
        return None
    endpoint_type = "movie" if media_type == "movie" else "tv"
    try:
        r = meta_eng.HTTP_SESSION.get(
            f"https://api.themoviedb.org/3/{endpoint_type}/{tmdb_id}/external_ids",
            params={"api_key": api_key.strip()},
            timeout=6,
        )
        if r.status_code == 200:
            imdb_id = (r.json().get("imdb_id") or "").strip()
            if imdb_id.startswith("tt"):
                return imdb_id
    except Exception:
        pass
    return None


def _extract_quality_tags(title: str) -> List[str]:
    """Extracts clean release quality badges (2160p, 1080p, BluRay, HDR, Uncensored, Sub) from release title."""
    t = (title or "").lower()
    tags: List[str] = []
    if any(k in t for k in ("2160p", "4k", "uhd")):
        tags.append("2160p 4K")
    elif "1080p" in t or "fhd" in t:
        tags.append("1080p")
    elif "720p" in t:
        tags.append("720p")

    if "remux" in t:
        tags.append("REMUX")
    elif any(k in t for k in ("bluray", "blu-ray", "bdrip")):
        tags.append("BluRay")
    elif any(k in t for k in ("web-dl", "webdl", "webrip")):
        tags.append("WEB-DL")

    if any(k in t for k in ("hdr", "dv", "dolby vision")):
        tags.append("HDR")
    if any(k in t for k in ("hevc", "x265", "h265", "av1")):
        tags.append("HEVC")
    if any(k in t for k in ("uncensored", "decensored", "leaked")):
        tags.append("Uncensored")
    if any(k in t for k in ("sub", "english", "eng", "indo", "multi")):
        tags.append("Sub")
    return tags[:4]


def _search_public_torrent_candidates(
    series_title: str,
    season_num: int,
    missing_episodes: List[int],
    category: str,
    tmdb_id: Optional[int] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
    resolve_tmdb_api: bool = True,
) -> List[Dict[str, Any]]:
    """
    Searches multiple public indexers (Torrentio via IMDb/TMDb, EZTV API, APIBay/TPB, and Nyaa RSS)
    to gather magnet links / infohashes for TorBox cache verification.
    """
    candidates: List[Dict[str, Any]] = []
    seen_hashes = set()
    settings = db.get_settings()
    tmdb_key = (settings.get("tmdb_api_key") or "").strip()
    imdb_id = _resolve_imdb_id_from_tmdb(tmdb_id, tmdb_key, media_type="tv") if tmdb_id and resolve_tmdb_api else None

    def _add_candidate(ih: str, title_txt: str, ep: Optional[int], source: str) -> None:
        clean_ih = (ih or "").lower().strip()
        if not clean_ih or len(clean_ih) < 32 or clean_ih in seen_hashes:
            return
        seen_hashes.add(clean_ih)
        clean_title = (title_txt or f"{series_title} S{season_num:02d}").split("\n")[0].strip()
        magnet = f"magnet:?xt=urn:btih:{clean_ih}&dn={quote_plus(clean_title)}"
        candidates.append(
            {
                "kind": "torrent",
                "hash": clean_ih,
                "title": clean_title,
                "episode": ep,
                "magnet": magnet,
                "source": source,
                "tags": _extract_quality_tags(clean_title),
            }
        )

    target_eps = missing_episodes[:4] if missing_episodes else [1]

    # 1. Torrentio Stremio Addon
    stremio_ids = [x for x in (imdb_id, f"tmdb:{tmdb_id}" if tmdb_id else None) if x]
    for sid in stremio_ids:
        found_for_sid = False
        for ep in target_eps:
            started = time.monotonic()
            try:
                t_url = f"https://torrentio.strem.fun/stream/series/{sid}:{season_num}:{ep}.json"
                r = meta_eng.HTTP_SESSION.get(t_url, timeout=8)
                if r.status_code == 200:
                    before_count = len(candidates)
                    streams = r.json().get("streams") or []
                    if streams:
                        found_for_sid = True
                    for st in streams[:8]:
                        _add_candidate(
                            st.get("infoHash") or "",
                            st.get("title") or st.get("name") or f"{series_title} S{season_num:02d}E{ep:02d}",
                            ep,
                            "Torrentio",
                        )
                    _provider_outcome(diagnostics, "torrentio", "Torrentio", started,
                                      len(candidates) - before_count)
                else:
                    _provider_outcome(diagnostics, "torrentio", "Torrentio", started, 0,
                                      status_code=int(r.status_code), headers=r.headers)
            except Exception as exc:
                _provider_outcome(diagnostics, "torrentio", "Torrentio", started, 0, error=exc)
                continue
        if found_for_sid:
            break

    # 2. EZTV API
    if imdb_id and imdb_id.startswith("tt"):
        numeric_imdb = imdb_id[2:]
        started = time.monotonic()
        try:
            eztv_url = f"https://eztvx.to/api/get-torrents?imdb_id={numeric_imdb}&limit=50"
            r = meta_eng.HTTP_SESSION.get(eztv_url, timeout=8)
            if r.status_code == 200:
                before_count = len(candidates)
                torrents = r.json().get("torrents") or []
                for tor in torrents:
                    t_season = int(tor.get("season") or 0)
                    t_ep = int(tor.get("episode") or 0)
                    if t_season == season_num and (not missing_episodes or t_ep in missing_episodes or t_ep == 0):
                        _add_candidate(
                            tor.get("hash") or "",
                            tor.get("title") or tor.get("filename") or "",
                            t_ep if t_ep > 0 else None,
                            "EZTV",
                        )
                _provider_outcome(diagnostics, "eztv", "EZTV", started,
                                  len(candidates) - before_count)
            else:
                _provider_outcome(diagnostics, "eztv", "EZTV", started, 0,
                                  status_code=int(r.status_code), headers=r.headers)
        except Exception as exc:
            _provider_outcome(diagnostics, "eztv", "EZTV", started, 0, error=exc)

    # 3. APIBay (ThePirateBay JSON API)
    ep0 = target_eps[0]
    tpb_queries = [f"{series_title} S{season_num:02d}E{ep0:02d}", f"{series_title} S{season_num:02d}"]
    for q in tpb_queries:
        started = time.monotonic()
        try:
            r = meta_eng.HTTP_SESSION.get(
                "https://apibay.org/q.php",
                params={"q": q, "cat": "205"},
                timeout=8,
            )
            if r.status_code == 200:
                before_count = len(candidates)
                rows = r.json()
                if isinstance(rows, list):
                    for row in rows[:10]:
                        ih = row.get("info_hash") or ""
                        if ih == "0000000000000000000000000000000000000000":
                            continue
                        t_name = row.get("name") or ""
                        _, ep_det = meta_eng._extract_season_episode(t_name)
                        _add_candidate(ih, t_name, ep_det, "TPB")
                _provider_outcome(diagnostics, "tpb", "TPB", started,
                                  len(candidates) - before_count)
            else:
                _provider_outcome(diagnostics, "tpb", "TPB", started, 0,
                                  status_code=int(r.status_code), headers=r.headers)
        except Exception as exc:
            _provider_outcome(diagnostics, "tpb", "TPB", started, 0, error=exc)
            continue

    # 4. Nyaa.si RSS Search
    if category in ("anime", "donghua") or not candidates:
        nyaa_queries = [f"{series_title} S{season_num:02d}E{ep0:02d}", f"{series_title} {ep0:02d}"]
        for q in nyaa_queries[:2]:
            started = time.monotonic()
            try:
                nyaa_url = f"https://nyaa.si/?page=rss&q={quote_plus(q)}&c=1_0&f=0"
                r = meta_eng.HTTP_SESSION.get(nyaa_url, timeout=8)
                if r.status_code == 200 and "<item>" in r.text:
                    before_count = len(candidates)
                    soup = parse_feed(r.text)
                    nyaa_items = soup.find_all("item")[:8]
                    for item in nyaa_items:
                        title_txt = item.title.get_text(strip=True) if item.title else ""
                        ih_tag = feed_tag(item, "nyaa:infoHash")
                        ih = ih_tag.get_text(strip=True) if ih_tag else ""
                        _, ep_detected = meta_eng._extract_season_episode(title_txt)
                        _add_candidate(ih, title_txt, ep_detected, "Nyaa")
                    _provider_outcome(diagnostics, "nyaa", "Nyaa", started,
                                      len(candidates) - before_count)
                elif r.status_code != 200:
                    _provider_outcome(diagnostics, "nyaa", "Nyaa", started, 0,
                                      status_code=int(r.status_code), headers=r.headers)
                else:
                    _provider_outcome(diagnostics, "nyaa", "Nyaa", started, 0)
            except Exception as exc:
                _provider_outcome(diagnostics, "nyaa", "Nyaa", started, 0, error=exc)
                continue

    return candidates


_CONFIGURED_PROVIDER_KEYS = frozenset({"prowlarr", "newznab", "nzbfinder", "nzbgeek", "drunkenslug"})


def _filter_provider_jobs(
    jobs: List[Tuple[str, str, Any]], configured_only: bool
) -> List[Tuple[str, str, Any]]:
    """Keep only the slow configured endpoints when a second stage asks for them."""
    if not configured_only:
        return jobs
    return [job for job in jobs if job[0] in _CONFIGURED_PROVIDER_KEYS]


def _search_universal_torrent_candidates(
    query: str,
    category: str = "general_movie",
    tmdb_id: Optional[int] = None,
    imdb_id: Optional[str] = None,
    year: Optional[int] = None,
    season: Optional[int] = None,
    episode: Optional[int] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
    include_configured: bool = True,
    configured_only: bool = False,
    resolve_tmdb_api: bool = True,
) -> List[Dict[str, Any]]:
    """
    Multi-indexer cache search for the four Discovery categories plus library labels.
    Runs public torrent providers in parallel and merges duplicate infohashes.

    ``include_configured`` / ``configured_only`` let the manual Finder split the
    work: public indexers first, then the slow configured endpoints
    (Prowlarr/Newznab) as a second stage.
    """
    include_configured = bool(include_configured)
    configured_only = bool(configured_only)
    raw_candidates: List[Dict[str, Any]] = []
    settings = db.get_settings()
    tmdb_key = (settings.get("tmdb_api_key") or "").strip()
    newznab_url = (settings.get("newznab_url") or "").strip()
    newznab_key = (settings.get("newznab_api_key") or "").strip()
    prowlarr_url = (settings.get("prowlarr_url") or "").strip()
    prowlarr_key = (settings.get("prowlarr_api_key") or "").strip()
    torbox_key = (settings.get("torbox_api_key") or "").strip()

    clean_q = (query or "").strip()
    if not clean_q and not tmdb_id and not imdb_id:
        return []

    if resolve_tmdb_api and tmdb_id and not imdb_id and category in ("general_movie", "tv_show", "anime", "donghua"):
        mtype = "movie" if category == "general_movie" else "tv"
        imdb_id = _resolve_imdb_id_from_tmdb(int(tmdb_id), tmdb_key, media_type=mtype)

    def _make_row(
        ih: str,
        title_txt: str,
        source: str,
        ep_num: Optional[int] = None,
        seeders: Any = None,
        leechers: Any = None,
        size_bytes: Any = None,
    ) -> Optional[Dict[str, Any]]:
        clean_ih = (ih or "").lower().strip()
        if not clean_ih or len(clean_ih) < 32:
            return None
        clean_title = (title_txt or clean_q or "Release").split("\n")[0].strip()
        return {
            "kind": "torrent",
            "hash": clean_ih,
            "title": clean_title,
            "episode": ep_num,
            "magnet": disc_idx.build_magnet(clean_ih, clean_title),
            "source": source,
            "seeders": disc_idx.parse_count(seeders),
            "leechers": disc_idx.parse_count(leechers),
            "size": disc_idx.parse_size_bytes(size_bytes),
            "tags": _extract_quality_tags(clean_title),
        }

    # A. GENERAL MOVIE
    if category == "general_movie":
        stremio_ids = [x for x in (imdb_id, f"tmdb:{tmdb_id}" if tmdb_id else None) if x]
        q_search = f"{clean_q} {year}" if (clean_q and year and str(year) not in clean_q) else clean_q
        jobs: List[Tuple[str, str, Any]] = []

        if stremio_ids:
            def _job_torrentio() -> List[Dict[str, Any]]:
                out: List[Dict[str, Any]] = []
                for sid in stremio_ids:
                    r = meta_eng.HTTP_SESSION.get(f"https://torrentio.strem.fun/stream/movie/{sid}.json", timeout=8)
                    if r.status_code != 200:
                        continue
                    for st in (r.json().get("streams") or [])[:15]:
                        detail = str(st.get("title") or st.get("name") or clean_q)
                        seeds_m = re.search(r"👤\s*(\d+)", detail)
                        size_m = re.search(r"💾\s*([\d.]+\s*[KMGT]i?B)", detail, re.I)
                        row = _make_row(
                            st.get("infoHash") or "",
                            detail,
                            "Torrentio",
                            seeders=seeds_m.group(1) if seeds_m else None,
                            size_bytes=size_m.group(1) if size_m else None,
                        )
                        if row:
                            out.append(row)
                    if out:
                        break
                return out

            jobs.append(("torrentio_movie", "Torrentio", _job_torrentio))

            def _job_comet() -> List[Dict[str, Any]]:
                out: List[Dict[str, Any]] = []
                for sid in stremio_ids:
                    out = disc_idx.search_comet_stremio(
                        sid, media_type="movie", fallback_title=clean_q,
                        torbox_api_key=torbox_key,
                    )
                    if out:
                        break
                return out

            jobs.append(("comet_movie", "Comet", _job_comet))

        if q_search:
            def _job_tpb() -> List[Dict[str, Any]]:
                r = meta_eng.HTTP_SESSION.get("https://apibay.org/q.php", params={"q": q_search, "cat": "201"}, timeout=8)
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                rows = r.json()
                out: List[Dict[str, Any]] = []
                if isinstance(rows, list):
                    for entry in rows[:15]:
                        ih = entry.get("info_hash") or ""
                        if ih == "0000000000000000000000000000000000000000":
                            continue
                        item = _make_row(
                            ih,
                            entry.get("name") or "",
                            "TPB",
                            seeders=entry.get("seeders"),
                            leechers=entry.get("leechers"),
                            size_bytes=entry.get("size"),
                        )
                        if item:
                            out.append(item)
                return out

            jobs.append(("tpb_movie", "TPB", _job_tpb))
            jobs.append(("knaben_movie", "Knaben", lambda: disc_idx.search_knaben_torrents(q_search, category="general_movie", limit=20)))
            jobs.append(("torrentscsv_movie", "TorrentsCSV", lambda: disc_idx.search_torrentscsv_torrents(q_search, limit=20)))
            jobs.append(("solidtorrents_movie", "SolidTorrents", lambda: disc_idx.search_solidtorrents_torrents(q_search, category="general_movie", limit=20)))
            jobs.append(("internet_archive_movie", "Internet Archive", lambda: disc_idx.search_internet_archive_torrents(q_search, limit=15)))
            if include_configured and newznab_key and newznab_url:
                jobs.append(("newznab", "Newznab", lambda: disc_idx.search_newznab(
                    q_search, category="general_movie", limit=20,
                    base_url=newznab_url, api_key=newznab_key, want="torrent")))
            if include_configured and prowlarr_key and prowlarr_url:
                jobs.append(("prowlarr", "Prowlarr", lambda: disc_idx.search_prowlarr(
                    clean_q or q_search, category="general_movie", limit=60,
                    base_url=prowlarr_url, api_key=prowlarr_key, want="torrent",
                    year=int(year) if year else None)))
            jobs.append(("x1337", "1337x", lambda: disc_idx.search_1337x_torrents(q_search, limit=15)))
            jobs.append(("btdigg", "BTDigg", lambda: disc_idx.search_btdigg_torrents(q_search, limit=15)))

        yts_query = clean_q or (imdb_id or "")
        if yts_query:
            def _job_yts() -> List[Dict[str, Any]]:
                yts_endpoints = (
                    "https://yts.mx/api/v2/list_movies.json",
                    "https://movies-api.accel.li/api/v2/list_movies.json",
                )
                last_err: Optional[Exception] = None
                for yts_endpoint in yts_endpoints:
                    try:
                        r = meta_eng.HTTP_SESSION.get(
                            yts_endpoint,
                            params={"query_term": yts_query, "limit": 10, "sort_by": "seeds"},
                            timeout=8,
                        )
                        payload = r.json() if r.status_code == 200 else {}
                        data = payload.get("data") if isinstance(payload, dict) else None
                        if r.status_code == 200 and isinstance(data, dict) and "movies" in data:
                            out: List[Dict[str, Any]] = []
                            for movie in (data.get("movies") or []):
                                if not isinstance(movie, dict):
                                    continue
                                movie_title = str(movie.get("title") or clean_q).strip()
                                movie_year = movie.get("year")
                                for torrent in movie.get("torrents") or []:
                                    if not isinstance(torrent, dict):
                                        continue
                                    release_title = " ".join(
                                        part for part in (
                                            movie_title,
                                            str(movie_year or "").strip(),
                                            str(torrent.get("quality") or "").strip(),
                                            str(torrent.get("type") or "").strip(),
                                        ) if part
                                    )
                                    row = _make_row(
                                        str(torrent.get("hash") or ""),
                                        release_title,
                                        "YTS",
                                        seeders=torrent.get("seeds"),
                                        leechers=torrent.get("peers"),
                                        size_bytes=torrent.get("size_bytes") or torrent.get("size"),
                                    )
                                    if row:
                                        out.append(row)
                            return out
                        last_err = RuntimeError(f"HTTP {r.status_code}")
                    except Exception as exc:
                        last_err = exc
                if last_err:
                    raise last_err
                return []

            jobs.append(("yts_movie", "YTS", _job_yts))

        job_items, job_diag = disc_idx.run_provider_jobs(_filter_provider_jobs(jobs, configured_only))
        raw_candidates.extend(job_items)
        if diagnostics is not None:
            diagnostics.extend(job_diag)

    # B. TV SHOW / ANIME / DONGHUA
    elif category in ("tv_show", "anime", "donghua"):
        s_num = int(season or 1)
        ep_list = [int(episode)] if episode else [1]
        ep0 = ep_list[0]
        if not configured_only:
            series_cands = _search_public_torrent_candidates(
                clean_q, s_num, ep_list, category, tmdb_id=int(tmdb_id) if tmdb_id else None,
                diagnostics=diagnostics, resolve_tmdb_api=resolve_tmdb_api,
            )
            raw_candidates.extend(series_cands)

        ep_q = f"{clean_q} S{s_num:02d}E{ep0:02d}" if (clean_q and episode) else (f"{clean_q} S{s_num:02d}" if (clean_q and season) else clean_q)
        extra_jobs: List[Tuple[str, str, Any]] = []
        if ep_q:
            extra_jobs.append(("knaben_tv", "Knaben", lambda: disc_idx.search_knaben_torrents(ep_q, category=category, limit=20)))
            extra_jobs.append(("torrentscsv_tv", "TorrentsCSV", lambda: disc_idx.search_torrentscsv_torrents(ep_q, limit=15)))
            extra_jobs.append(("solidtorrents_tv", "SolidTorrents", lambda: disc_idx.search_solidtorrents_torrents(ep_q, category=category, limit=15)))
            if include_configured and newznab_key and newznab_url:
                extra_jobs.append(("newznab", "Newznab", lambda: disc_idx.search_newznab(
                    ep_q, category=category, limit=20,
                    base_url=newznab_url, api_key=newznab_key, want="torrent")))
            if include_configured and prowlarr_key and prowlarr_url:
                extra_jobs.append(("prowlarr", "Prowlarr", lambda: disc_idx.search_prowlarr(
                    clean_q or ep_q, category=category, limit=60,
                    base_url=prowlarr_url, api_key=prowlarr_key, want="torrent",
                    season=s_num, episode=ep0 if episode else None)))
            extra_jobs.append(("x1337", "1337x", lambda: disc_idx.search_1337x_torrents(ep_q, limit=15)))
            extra_jobs.append(("btdigg", "BTDigg", lambda: disc_idx.search_btdigg_torrents(ep_q, limit=15)))
        if category == "tv_show" and clean_q:
            extra_jobs.append(("internet_archive_tv", "Internet Archive", lambda: disc_idx.search_internet_archive_torrents(clean_q, limit=15)))
        if category in ("anime", "donghua") and clean_q:
            anime_q = f"{clean_q} {ep0:02d}" if episode else clean_q
            extra_jobs.append(("animetosho_torrent", "AnimeTosho", lambda: disc_idx.search_animetosho_feed(anime_q, only_nzb=False, limit=20)))
            extra_jobs.append(("anidex", "AniDex", lambda: disc_idx.search_anidex_torrents(anime_q, limit=20)))
            extra_jobs.append(("nyaa_broad", "Nyaa", lambda: _nyaa_episode_candidates(clean_q, s_num, ep0)))
        if category == "anime" and clean_q:
            if episode:
                extra_jobs.append(("subsplease_anime", "SubsPlease", lambda: _subsplease_episode_candidates(clean_q, s_num, int(episode))))
            else:
                extra_jobs.append(("subsplease_anime", "SubsPlease", lambda: disc_idx.search_subsplease_feed(clean_q, limit=30)))
        stremio_id = imdb_id or (f"tmdb:{int(tmdb_id)}" if tmdb_id else "")
        if stremio_id:
            extra_jobs.append(("comet_series", "Comet", lambda: disc_idx.search_comet_stremio(
                stremio_id, media_type="series", season=s_num, episode=ep0,
                fallback_title=clean_q, torbox_api_key=torbox_key,
            )))

        if extra_jobs:
            extra_items, extra_diag = disc_idx.run_provider_jobs(
                _filter_provider_jobs(extra_jobs, configured_only)
            )
            raw_candidates.extend(extra_items)
            if diagnostics is not None:
                diagnostics.extend(extra_diag)

    elif category in ("english_adult", "jav"):
        # Adult/JAV releases have no TMDb/IMDb identifier and use their own
        # indexer set. Reuse the adult torrent discovery providers with the same
        # fast/configured stage split as the general categories: fast =
        # public/local indexers, configured = Prowlarr/Newznab only, default =
        # both. The branch stays category-isolated: no general provider or
        # metadata lookup is mixed in, and no provider-specific secret or raw
        # URL is added to the candidate rows.
        if clean_q:
            stage = "configured" if configured_only else ("local" if not include_configured else "all")
            started = time.monotonic()
            try:
                import adult_torrent_discovery as adult_tor

                payload = adult_tor.search(clean_q, stage=stage) or {}
            except Exception as exc:
                _provider_outcome(
                    diagnostics, "adult_torrents", "Adult torrent indexers", started, 0, error=exc
                )
            else:
                for entry in payload.get("items") or []:
                    if not isinstance(entry, dict):
                        continue
                    source = str(entry.get("source") or "").strip() or "Adult indexer"
                    row = disc_idx._torrent_candidate(
                        source,
                        entry.get("title"),
                        entry.get("hash") or "",
                        magnet=str(entry.get("magnet") or ""),
                        seeders=entry.get("seeders"),
                        leechers=entry.get("leechers"),
                        size_bytes=entry.get("size_bytes") or entry.get("size"),
                        url=str(entry.get("url") or ""),
                    )
                    if not row:
                        continue
                    if isinstance(entry.get("sources"), list) and entry["sources"]:
                        row["sources"] = [
                            str(src) for src in entry["sources"] if str(src).strip()
                        ]
                    raw_candidates.append(row)
                if diagnostics is not None:
                    for state in payload.get("providers") or []:
                        if not isinstance(state, dict):
                            continue
                        label = str(state.get("provider") or "").strip() or "Adult indexer"
                        key = re.sub(r"[^a-z0-9]+", "", label.lower()) or "adult_torrent"
                        status = str(state.get("status") or "").strip().lower()
                        count = int(state.get("count") or 0)
                        if status == "error":
                            diagnostics.append(
                                disc_idx.provider_diagnostic(
                                    label,
                                    key,
                                    "request_error",
                                    error=str(state.get("error") or "")[:160],
                                    message=(
                                        f"{label} could not be reached. "
                                        "Other sources are still used."
                                    ),
                                )
                            )
                        elif status in ("results", "no_results"):
                            diagnostics.append(
                                disc_idx.provider_diagnostic(
                                    label,
                                    key,
                                    "results" if count else "no_results",
                                    count=count,
                                )
                            )

    return disc_idx.merge_torrent_candidates(raw_candidates)


def _search_public_nzb_candidates(
    series_title: str,
    season_num: Optional[int] = None,
    missing_episodes: Optional[List[int]] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
    category: str = "general_movie",
    nzbgeek_api_key: str = "",
    include_configured: bool = True,
    configured_only: bool = False,
) -> List[Dict[str, Any]]:
    """Search public free NZB indexers (NZBIndex, Binsearch, NZBKing, AnimeTosho) + optional NZBGeek."""
    include_configured = bool(include_configured)
    configured_only = bool(configured_only)
    clean_q = " ".join(str(series_title or "").split())[:160]
    if not clean_q:
        return []
    settings = db.get_settings()
    newznab_url = (settings.get("newznab_url") or "").strip()
    newznab_key = sanitize_api_key(settings.get("newznab_api_key"))
    prowlarr_url = (settings.get("prowlarr_url") or "").strip()
    prowlarr_key = sanitize_api_key(settings.get("prowlarr_api_key"))
    nzbfinder_key = sanitize_api_key(settings.get("nzbfinder_api_key"))
    drunkenslug_key = sanitize_api_key(settings.get("drunkenslug_api_key"))

    def _note_incomplete(
        key: str, label: str, url: str, api_key: str, url_name: str, key_name: str
    ) -> None:
        """Surface a half-filled indexer instead of silently skipping it."""
        if diagnostics is None or bool(url) == bool(api_key):
            return
        diagnostics.append(disc_idx.provider_skipped(
            label, key, "incomplete_config",
            message=f"{label} skipped: set both {url_name} and {key_name} in Settings.",
        ))

    _note_incomplete(
        "newznab", "Newznab", newznab_url, newznab_key, "URL Newznab", "API key Newznab"
    )
    _note_incomplete(
        "prowlarr", "Prowlarr", prowlarr_url, prowlarr_key, "URL Prowlarr", "API key Prowlarr"
    )
    q_list: List[str] = []
    if season_num is not None:
        if missing_episodes:
            q_list.append(f"{clean_q} S{season_num:02d}E{missing_episodes[0]:02d}")
        q_list.append(f"{clean_q} S{season_num:02d}")
    else:
        q_list.append(clean_q)
    primary_q = q_list[0]

    def _tag_ep(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for row in rows:
            if row.get("episode") is None:
                _, ep_det = meta_eng._extract_season_episode(row.get("title") or "")
                row["episode"] = ep_det
        return rows

    jobs: List[Tuple[str, str, Any]] = [
        ("nzbindex", "NZBIndex", lambda: _tag_ep(disc_idx.search_nzbindex_rss(primary_q, sort="newest", limit=15))),
        ("binsearch", "Binsearch", lambda: _tag_ep(disc_idx.search_binsearch_html(primary_q, limit=15))),
        ("nzbking", "NZBKing", lambda: _tag_ep(disc_idx.search_nzbking_html(primary_q, limit=15))),
    ]
    if category in ("anime", "donghua"):
        anime_q = f"{clean_q} {missing_episodes[0]:02d}" if missing_episodes else clean_q
        jobs.append(("animetosho_nzb", "AnimeTosho NZB", lambda: _tag_ep(disc_idx.search_animetosho_feed(anime_q, only_nzb=True, limit=15))))
    if include_configured and newznab_key and newznab_url:
        jobs.append(("newznab", "Newznab", lambda: _tag_ep(disc_idx.search_newznab(
            primary_q, category=category, limit=20,
            base_url=newznab_url, api_key=newznab_key, want="nzb"))))
    if include_configured and prowlarr_key and prowlarr_url:
        jobs.append(("prowlarr", "Prowlarr", lambda: _tag_ep(disc_idx.search_prowlarr(
            clean_q, category=category, limit=20,
            base_url=prowlarr_url, api_key=prowlarr_key, want="nzb",
            season=season_num,
            episode=missing_episodes[0] if missing_episodes else None))))
    if include_configured and nzbfinder_key:
        jobs.append(("nzbfinder", "NZBFinder", lambda: _tag_ep(disc_idx.search_nzbfinder(
            primary_q, category=category, limit=20, api_key=nzbfinder_key, want="nzb"))))
    if include_configured and nzbgeek_api_key:
        def _job_nzbgeek() -> List[Dict[str, Any]]:
            resp = meta_eng.HTTP_SESSION.get(
                "https://api.nzbgeek.info/api",
                params={"t": "search", "q": primary_q, "apikey": nzbgeek_api_key.strip(), "o": "json", "limit": "20"},
                timeout=8,
            )
            resp.raise_for_status()
            payload = resp.json()
            channel = payload.get("channel")
            items = (channel or {}).get("item") if isinstance(channel, dict) else None
            if not items:
                items = payload.get("item") or []
            if isinstance(items, dict):
                items = [items]
            out: List[Dict[str, Any]] = []
            for entry in items[:15]:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("title") or "").strip()
                nzb_url = str(entry.get("link") or entry.get("guid") or "").strip()
                size_bytes = entry.get("size")
                for attr in entry.get("attr") or []:
                    if isinstance(attr, dict) and str(attr.get("name") or "").lower() in ("size", "usenetrage", "filesize"):
                        size_bytes = attr.get("value") or size_bytes
                if not name or not nzb_url:
                    continue
                _, ep_det = meta_eng._extract_season_episode(name)
                row = disc_idx._nzb_candidate(
                    "nzbgeek",
                    "NZBGeek",
                    name,
                    nzb_url=nzb_url,
                    nzb_item_id=nzb_url,
                    size_bytes=size_bytes,
                    episode=ep_det,
                )
                if row:
                    out.append(row)
            return out

        jobs.append(("nzbgeek", "NZBGeek", _job_nzbgeek))
    if include_configured and drunkenslug_key:
        # Same setting the Adults Media Finder uses, but the mainstream search
        # asks the typed Newznab endpoints so season/episode filters apply.
        ds_search_type = (
            "tvsearch"
            if season_num is not None or category in ("tv_show", "anime", "donghua")
            else "movie"
        )
        ds_query = clean_q if ds_search_type == "tvsearch" else primary_q
        ds_episode = missing_episodes[0] if missing_episodes else None

        def _job_drunkenslug() -> List[Dict[str, Any]]:
            return _tag_ep(disc_idx.search_drunkenslug(
                ds_query,
                category=category,
                limit=20,
                api_key=drunkenslug_key,
                search_type=ds_search_type,
                season=season_num,
                episode=ds_episode,
            ))

        jobs.append(("drunkenslug", "DrunkenSlug", _job_drunkenslug))

    raw_items, job_diag = disc_idx.run_provider_jobs(
        _filter_provider_jobs(jobs, configured_only), max_workers=5
    )
    if diagnostics is not None:
        diagnostics.extend(job_diag)

    seen_keys = set()
    unique: List[Dict[str, Any]] = []
    for item in raw_items:
        k = (item.get("indexer"), item.get("nzb_item_id") or item.get("hash"))
        if k in seen_keys:
            continue
        seen_keys.add(k)
        unique.append(item)
    return unique


_EPISODE_SEARCH_MAX_EPISODES = 24
_EPISODE_SEARCH_TIMEOUT = 6
_TVMAZE_TITLE_CACHE: Dict[str, Tuple[float, str]] = {}
_TVMAZE_TITLE_TTL = 6 * 3600

_SIZE_UNITS = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024 ** 2,
    "mib": 1024 ** 2,
    "gb": 1024 ** 3,
    "gib": 1024 ** 3,
    "tb": 1024 ** 4,
    "tib": 1024 ** 4,
}


def _parse_size_bytes(raw: Any) -> Optional[int]:
    """Parse "1.4 GB", "700 MiB" or a plain byte count into bytes."""
    text = str(raw or "").strip().replace(",", ".")
    if not text:
        return None
    if re.fullmatch(r"\d+", text):
        value = int(text)
        return value if value > 0 else None
    match = re.match(r"^([\d.]+)\s*([a-zA-Z]+)$", text)
    if not match:
        return None
    try:
        number = float(match.group(1))
    except ValueError:
        return None
    unit = _SIZE_UNITS.get(match.group(2).lower())
    if not unit or number <= 0:
        return None
    return int(number * unit)


def _release_quality_label(title: str) -> str:
    score = _release_quality_score(title)
    return f"{score}p" if score else ""


def _episode_release_candidate(
    kind: str,
    source: str,
    title: str,
    episode: Optional[int] = None,
    magnet: str = "",
    nzb_url: str = "",
    seeders: Any = None,
    leechers: Any = None,
    size_bytes: Any = None,
    indexer: str = "",
    nzb_indexer: str = "",
    nzb_item_id: str = "",
) -> Optional[Dict[str, Any]]:
    clean_title = " ".join(str(title or "").split())[:300]
    clean_magnet = str(magnet or "").strip()
    clean_nzb = str(nzb_url or "").strip()
    clean_indexer = str(nzb_indexer or "").strip()[:80]
    clean_item = str(nzb_item_id or "").strip()[:1024]
    torrent_hash = _extract_infohash_from_magnet(clean_magnet) or ""
    if kind == "torrent" and not torrent_hash:
        return None
    if kind == "usenet":
        if not clean_nzb and not (clean_indexer and clean_item):
            return None
        if clean_indexer and clean_item:
            torrent_hash = hashlib.md5(
                f"{clean_indexer}:{clean_item}".encode("utf-8")
            ).hexdigest().lower()
        else:
            torrent_hash = hashlib.md5(clean_title.encode("utf-8")).hexdigest().lower()

    def _count(value: Any) -> Optional[int]:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            return None
        return number if number >= 0 else None

    try:
        ep_num = int(episode) if episode is not None else None
    except (TypeError, ValueError):
        ep_num = None
    seeds = _count(seeders)
    leech = _count(leechers)
    row = {
        "kind": kind,
        "source": source,
        "indexer": indexer or clean_indexer or source,
        "title": clean_title,
        "episode": ep_num,
        "hash": torrent_hash,
        "magnet": clean_magnet,
        "nzb_url": clean_nzb,
        "seeders": seeds,
        "leechers": leech,
        "peers": (seeds or 0) + (leech or 0) if (seeds is not None or leech is not None) else None,
        "size": _parse_size_bytes(size_bytes),
        "quality": _release_quality_label(clean_title),
        "tags": _extract_quality_tags(clean_title),
        "cached": False,
    }
    if clean_indexer:
        row["nzb_indexer"] = clean_indexer
    if clean_item:
        row["nzb_item_id"] = clean_item
    return row


_SECRET_QUERY_RE = re.compile(r"(?i)\b(apikey|api_key|token|key|pass|password)=([^&\s\"']+)")
_RELEASE_MARKER_RE = re.compile(
    r"(?i)\bS\d{1,2}E\d{1,3}(?:v\d+)?\b|\bS\d{1,2}\b|\b(?:season|episode|ep)\s*\d{1,3}\b|\s-\s\d{1,4}(?:v\d+)?\b"
)
_RELEASE_ALLOWED_EXTRA = {
    "the", "a", "an", "of", "and", "season", "complete", "series", "part",
    "movie", "nf", "nfs", "tv", "hd", "uk", "us", "au", "ca", "uncut", "uncensored",
}


def _release_show_matches(release_title: Any, query_title: Any) -> bool:
    """Reject indexer hits for a different show whose name merely contains the query.

    TPB/NZB search engines match tokens loosely, so "Dark" also returns
    "Dark Matter 2024". Compare the show part (before SxxExx) against the query
    and only allow small, known extras such as years or region tags.
    """
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", str(release_title or ""))
    marker = _RELEASE_MARKER_RE.search(text)
    show = text[: marker.start()] if marker else text
    show_tokens = [t for t in re.split(r"[^a-z0-9]+", show.lower()) if t]
    query_tokens = [t for t in re.split(r"[^a-z0-9]+", str(query_title or "").lower()) if t]
    if not show_tokens or not query_tokens:
        return True
    if not set(show_tokens) & set(query_tokens):
        return False

    def _allowed(token: str) -> bool:
        return token in _RELEASE_ALLOWED_EXTRA or token.isdigit()

    return all(_allowed(t) for t in set(show_tokens) - set(query_tokens)) and all(
        _allowed(t) for t in set(query_tokens) - set(show_tokens)
    )


def _sanitize_error_text(value: Any, limit: int = 200) -> str:
    """Keep indexer errors useful without leaking API keys or query tokens."""
    text = str(value or "")
    text = re.sub(r"https?://[^\s\"']+", lambda m: m.group(0).split("?")[0], text)
    text = _SECRET_QUERY_RE.sub(lambda m: f"{m.group(1)}=***", text)
    return " ".join(text.split())[:limit]


def _tvmaze_series_title(series_title: str, category: str) -> Tuple[str, str]:
    """Canonical search title: TVMaze for TV shows, library title otherwise."""
    clean = (series_title or "").strip()
    if not clean or category != "tv_show":
        return clean, "library"
    key = clean.lower()
    now = time.time()
    cached = _TVMAZE_TITLE_CACHE.get(key)
    if cached and now - cached[0] < _TVMAZE_TITLE_TTL:
        return cached[1], "tvmaze"
    try:
        response = meta_eng.HTTP_SESSION.get(
            "https://api.tvmaze.com/singlesearch/shows",
            params={"q": clean},
            timeout=_EPISODE_SEARCH_TIMEOUT,
        )
        if response.status_code == 200:
            name = str(response.json().get("name") or "").strip()
            if name:
                _TVMAZE_TITLE_CACHE[key] = (now, name)
                return name, "tvmaze"
    except Exception:
        pass
    return clean, "library"


def _tpb_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    response = meta_eng.HTTP_SESSION.get(
        "https://apibay.org/q.php", params={"q": query, "cat": "205"}, timeout=_EPISODE_SEARCH_TIMEOUT
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list) or (rows and rows[0].get("name") == "No results returned"):
        return []
    out: List[Dict[str, Any]] = []
    for row in rows[:12]:
        info_hash = str(row.get("info_hash") or "").strip()
        if not info_hash or set(info_hash) == {"0"}:
            continue
        name = str(row.get("name") or "")
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        candidate = _episode_release_candidate(
            "torrent",
            "TPB",
            name,
            episode=parsed_ep,
            magnet=f"magnet:?xt=urn:btih:{info_hash.lower()}&dn={quote_plus(name)}",
            seeders=row.get("seeders"),
            leechers=row.get("leechers"),
            size_bytes=row.get("size"),
        )
        if candidate:
            out.append(candidate)
    return out


def _nyaa_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    queries = [f"{query_title} S{int(season):02d}E{int(episode):02d}", f"{query_title} {int(episode):02d}"]
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for query in queries:
        try:
            response = meta_eng.HTTP_SESSION.get(
                f"https://nyaa.si/?page=rss&q={quote_plus(query)}&c=1_0&f=0",
                timeout=_EPISODE_SEARCH_TIMEOUT,
            )
            if response.status_code != 200 or "<item>" not in response.text:
                continue
            soup = parse_feed(response.text)
        except Exception:
            continue
        for item in soup.find_all("item")[:10]:
            title_tag = item.find("title")
            info_tag = feed_tag(item, "nyaa:infoHash")
            name = title_tag.get_text(strip=True) if title_tag else ""
            info_hash = info_tag.get_text(strip=True) if info_tag else ""
            if not info_hash or info_hash.lower() in seen:
                continue
            seen.add(info_hash.lower())
            _, parsed_ep = meta_eng._extract_season_episode(name)
            seeders = item.find("nyaa:seeders")
            leechers = item.find("nyaa:leechers")
            size = item.find("nyaa:size")
            candidate = _episode_release_candidate(
                "torrent",
                "Nyaa",
                name,
                episode=parsed_ep,
                magnet=f"magnet:?xt=urn:btih:{info_hash.lower()}&dn={quote_plus(name)}",
                seeders=seeders.get_text(strip=True) if seeders else None,
                leechers=leechers.get_text(strip=True) if leechers else None,
                size_bytes=size.get_text(strip=True) if size else None,
            )
            if candidate:
                out.append(candidate)
        if out:
            break
    return out


def _subsplease_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    """Pick the requested episode from the recent SubsPlease 1080p release feed."""
    rows = disc_idx.search_subsplease_feed(query_title, limit=50)
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for row in rows:
        name = str(row.get("title") or "")
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        if parsed_ep is not None and int(parsed_ep) != int(episode):
            continue
        info_hash = str(row.get("hash") or "").lower()
        if info_hash and info_hash in seen:
            continue
        seen.add(info_hash)
        candidate = _episode_release_candidate(
            "torrent",
            "SubsPlease",
            name,
            episode=parsed_ep or int(episode),
            magnet=str(row.get("magnet") or ""),
            seeders=row.get("seeders"),
            leechers=row.get("leechers"),
            size_bytes=row.get("size") or row.get("size_bytes"),
        )
        if candidate:
            out.append(candidate)
    return out


def _eztv_episode_candidates(imdb_id: Optional[str], season: int, episodes: List[int]) -> List[Dict[str, Any]]:
    if not imdb_id or not str(imdb_id).startswith("tt"):
        return []
    wanted = set(int(ep) for ep in episodes)
    response = meta_eng.HTTP_SESSION.get(
        f"https://eztvx.to/api/get-torrents?imdb_id={str(imdb_id)[2:]}&limit=100",
        timeout=_EPISODE_SEARCH_TIMEOUT,
    )
    response.raise_for_status()
    out: List[Dict[str, Any]] = []
    for torrent in response.json().get("torrents") or []:
        try:
            t_season = int(torrent.get("season") or 0)
            t_episode = int(torrent.get("episode") or 0)
        except (TypeError, ValueError):
            continue
        if t_season != int(season) or t_episode not in wanted:
            continue
        name = str(torrent.get("title") or torrent.get("filename") or "")
        info_hash = str(torrent.get("hash") or "").strip()
        magnet = str(torrent.get("magnet_url") or "").strip()
        if not magnet and info_hash:
            magnet = f"magnet:?xt=urn:btih:{info_hash.lower()}&dn={quote_plus(name)}"
        try:
            seeds = int(torrent.get("seeds") or 0)
            peers = int(torrent.get("peers") or 0)
        except (TypeError, ValueError):
            seeds, peers = 0, 0
        candidate = _episode_release_candidate(
            "torrent",
            "EZTV",
            name,
            episode=t_episode,
            magnet=magnet,
            seeders=seeds,
            leechers=max(0, peers - seeds),
            size_bytes=torrent.get("size_bytes"),
        )
        if candidate:
            out.append(candidate)
    return out


def _torrentio_episode_candidates(stremio_id: str, season: int, episode: int) -> List[Dict[str, Any]]:
    url = f"https://torrentio.strem.fun/stream/series/{stremio_id}:{int(season)}:{int(episode)}.json"
    response = meta_eng.HTTP_SESSION.get(url, timeout=_EPISODE_SEARCH_TIMEOUT)
    response.raise_for_status()
    out: List[Dict[str, Any]] = []
    for stream in (response.json().get("streams") or [])[:10]:
        info_hash = str(stream.get("infoHash") or "").strip()
        if not info_hash:
            continue
        detail = str(stream.get("title") or stream.get("name") or "")
        seeds_match = re.search(r"👤\s*(\d+)", detail)
        size_match = re.search(r"💾\s*([\d.]+\s*[KMGT]i?B)", detail, re.I)
        candidate = _episode_release_candidate(
            "torrent",
            "Torrentio",
            detail or f"{stremio_id} S{int(season):02d}E{int(episode):02d}",
            episode=episode,
            magnet=f"magnet:?xt=urn:btih:{info_hash.lower()}&dn={quote_plus(detail[:200])}",
            seeders=seeds_match.group(1) if seeds_match else None,
            size_bytes=size_match.group(1) if size_match else None,
        )
        if candidate:
            out.append(candidate)
    return out


def _nzbindex_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    response = meta_eng.HTTP_SESSION.get(
        f"https://nzbindex.com/rss/?q={quote_plus(query)}&sort=agedesc&max=10",
        timeout=_EPISODE_SEARCH_TIMEOUT,
    )
    if response.status_code != 200 or "<item>" not in response.text:
        return []
    soup = parse_feed(response.text)
    out: List[Dict[str, Any]] = []
    for item in soup.find_all("item")[:10]:
        title_tag = item.find("title")
        name = title_tag.get_text(strip=True) if title_tag else ""
        enclosure = item.find("enclosure")
        link_tag = item.find("link")
        nzb_url = (
            str(enclosure.get("url") or "").strip()
            if enclosure
            else (link_tag.get_text(strip=True) if link_tag else "")
        )
        if not name or not nzb_url:
            continue
        if not _release_show_matches(name, query_title):
            continue
        size_bytes = str(enclosure.get("length") or "").strip() if enclosure else None
        for tag in item.find_all(True):
            local_name = str(tag.name or "").split(":")[-1]
            attr_name = str(tag.get("name") or "").lower()
            if local_name == "attr" and attr_name in ("size", "usenetrage", "filesize"):
                size_bytes = tag.get("value") or size_bytes
                break
        _, parsed_ep = meta_eng._extract_season_episode(name)
        candidate = _episode_release_candidate(
            "usenet",
            "NZBIndex",
            name,
            episode=parsed_ep,
            nzb_url=nzb_url,
            size_bytes=size_bytes,
        )
        if candidate:
            out.append(candidate)
    return out


def _nzbgeek_episode_candidates(
    query_title: str, season: int, episode: int, api_key: str
) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    response = meta_eng.HTTP_SESSION.get(
        "https://api.nzbgeek.info/api",
        params={"t": "search", "q": query, "apikey": api_key, "o": "json", "limit": "20"},
        timeout=_EPISODE_SEARCH_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    channel = payload.get("channel")
    items = (channel or {}).get("item") if isinstance(channel, dict) else None
    if not items:
        items = payload.get("item") or []
    if isinstance(items, dict):
        items = [items]
    out: List[Dict[str, Any]] = []
    for item in items[:12]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("title") or "").strip()
        nzb_url = str(item.get("link") or item.get("guid") or "").strip()
        size_bytes = item.get("size")
        for attr in item.get("attr") or []:
            if isinstance(attr, dict) and str(attr.get("name") or "").lower() in ("size", "usenetrage", "filesize"):
                size_bytes = attr.get("value") or size_bytes
        if not name or not nzb_url:
            continue
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        candidate = _episode_release_candidate(
            "usenet",
            "NZBGeek",
            name,
            episode=parsed_ep,
            nzb_url=nzb_url,
            size_bytes=size_bytes,
        )
        if candidate:
            out.append(candidate)
    return out


def _knaben_episode_candidates(query_title: str, season: int, episode: int, category: str = "tv_show") -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_knaben_torrents(query, category=category, limit=15)
    out: List[Dict[str, Any]] = []
    for row in rows:
        name = row.get("title") or ""
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        cand = _episode_release_candidate(
            "torrent",
            "Knaben",
            name,
            episode=parsed_ep or episode,
            magnet=row.get("magnet") or "",
            seeders=row.get("seeders"),
            leechers=row.get("leechers"),
            size_bytes=row.get("size"),
        )
        if cand:
            out.append(cand)
    return out


def _animetosho_episode_candidates(query_title: str, season: int, episode: int, *, only_nzb: bool = False) -> List[Dict[str, Any]]:
    queries = [f"{query_title} S{int(season):02d}E{int(episode):02d}", f"{query_title} {int(episode):02d}"]
    out: List[Dict[str, Any]] = []
    for q in queries:
        rows = disc_idx.search_animetosho_feed(q, only_nzb=only_nzb, limit=15)
        for row in rows:
            name = row.get("title") or ""
            if not _release_show_matches(name, query_title):
                continue
            _, parsed_ep = meta_eng._extract_season_episode(name)
            cand = _episode_release_candidate(
                "usenet" if only_nzb else "torrent",
                "AnimeTosho NZB" if only_nzb else "AnimeTosho",
                name,
                episode=parsed_ep or episode,
                magnet="" if only_nzb else (row.get("magnet") or ""),
                nzb_url=(row.get("nzb_url") or "") if only_nzb else "",
                seeders=None if only_nzb else row.get("seeders"),
                leechers=None if only_nzb else row.get("leechers"),
                size_bytes=row.get("size"),
            )
            if cand:
                out.append(cand)
        if out:
            break
    return out


def _binsearch_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_binsearch_html(query, limit=12)
    out: List[Dict[str, Any]] = []
    for row in rows:
        name = row.get("title") or ""
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        cand = _episode_release_candidate(
            "usenet",
            "Binsearch",
            name,
            episode=parsed_ep or episode,
            nzb_url=row.get("nzb_url") or "",
            size_bytes=row.get("size"),
        )
        if cand:
            cand["nzb_indexer"] = "binsearch"
            cand["nzb_item_id"] = row.get("nzb_item_id") or ""
            out.append(cand)
    return out


def _nzbking_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_nzbking_html(query, limit=12, video_only=True)
    out: List[Dict[str, Any]] = []
    for row in rows:
        name = row.get("title") or ""
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        cand = _episode_release_candidate(
            "usenet",
            "NZBKing",
            name,
            episode=parsed_ep or episode,
            nzb_url=row.get("nzb_url") or "",
            size_bytes=row.get("size"),
        )
        if cand:
            cand["nzb_indexer"] = "nzbking"
            cand["nzb_item_id"] = row.get("nzb_item_id") or ""
            out.append(cand)
    return out


def _public_torrent_episode_candidates(
    rows: List[Dict[str, Any]], query_title: str, episode: int
) -> List[Dict[str, Any]]:
    """Normalize torrent indexer rows into per-episode release candidates."""
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for row in rows:
        name = row.get("title") or ""
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        if parsed_ep is not None and int(parsed_ep) != int(episode):
            continue
        info_hash = str(row.get("hash") or "").lower()
        if not info_hash or info_hash in seen:
            continue
        seen.add(info_hash)
        cand = _episode_release_candidate(
            "torrent",
            row.get("source") or "Public",
            name,
            episode=parsed_ep or int(episode),
            magnet=row.get("magnet") or "",
            seeders=row.get("seeders"),
            leechers=row.get("leechers"),
            size_bytes=row.get("size") or row.get("size_bytes"),
        )
        if cand:
            out.append(cand)
    return out


def _configured_nzb_episode_candidates(
    rows: List[Dict[str, Any]], query_title: str, episode: int
) -> List[Dict[str, Any]]:
    """Normalize configured-indexer NZBs without exposing download URLs."""
    out: List[Dict[str, Any]] = []
    for row in rows:
        name = row.get("title") or ""
        if not _release_show_matches(name, query_title):
            continue
        _, parsed_ep = meta_eng._extract_season_episode(name)
        if parsed_ep is not None and int(parsed_ep) != int(episode):
            continue
        cand = _episode_release_candidate(
            "usenet",
            row.get("source") or "Newznab",
            name,
            episode=parsed_ep or int(episode),
            nzb_indexer=row.get("nzb_indexer") or row.get("indexer") or "",
            nzb_item_id=row.get("nzb_item_id") or "",
            size_bytes=row.get("size") or row.get("file_size"),
        )
        if cand:
            out.append(cand)
    return out


def _newznab_episode_candidates(
    query_title: str,
    season: int,
    episode: int,
    base_url: str,
    api_key: str,
    category: str = "tv_show",
) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_newznab(
        query, category=category, limit=15, base_url=base_url, api_key=api_key, want="nzb"
    )
    return _configured_nzb_episode_candidates(rows, query_title, episode)


def _prowlarr_episode_candidates(
    query_title: str,
    season: int,
    episode: int,
    base_url: str,
    api_key: str,
    category: str = "tv_show",
) -> List[Dict[str, Any]]:
    rows = disc_idx.search_prowlarr(
        query_title, category=category, limit=15, base_url=base_url, api_key=api_key,
        want="auto", season=int(season), episode=int(episode),
    )
    torrents = [row for row in rows if row.get("kind") == "torrent"]
    usenet = [row for row in rows if row.get("kind") == "usenet"]
    return (
        _public_torrent_episode_candidates(torrents, query_title, episode)
        + _configured_nzb_episode_candidates(usenet, query_title, episode)
    )


def _nzbfinder_episode_candidates(
    query_title: str,
    season: int,
    episode: int,
    api_key: str,
    category: str = "tv_show",
) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_nzbfinder(
        query, category=category, limit=15, api_key=api_key, want="nzb"
    )
    return _configured_nzb_episode_candidates(rows, query_title, episode)


def _drunkenslug_episode_candidates(
    query_title: str,
    season: int,
    episode: int,
    api_key: str,
    category: str = "tv_show",
) -> List[Dict[str, Any]]:
    rows = disc_idx.search_drunkenslug(
        query_title, category=category, limit=15, api_key=api_key,
        search_type="tvsearch", season=int(season), episode=int(episode),
    )
    return _configured_nzb_episode_candidates(rows, query_title, episode)


def _1337x_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_1337x_torrents(query, limit=15)
    return _public_torrent_episode_candidates(rows, query_title, episode)


def _anidex_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} {int(episode):02d}"
    rows = disc_idx.search_anidex_torrents(query, limit=20)
    return _public_torrent_episode_candidates(rows, query_title, episode)


def _btdigg_episode_candidates(query_title: str, season: int, episode: int) -> List[Dict[str, Any]]:
    query = f"{query_title} S{int(season):02d}E{int(episode):02d}"
    rows = disc_idx.search_btdigg_torrents(query, limit=15)
    return _public_torrent_episode_candidates(rows, query_title, episode)
