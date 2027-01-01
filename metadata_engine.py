import difflib
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import ipaddress
import unicodedata
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
import dns_pin
import indo_keyword_engine as indo_eng
import title_policy
from genre_labels import normalize_genre_label

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Keep poster storage aligned with database_manager.TBH_DATA_DIR / DATA_DIR.
DATA_DIR = os.path.abspath(os.environ.get("TBH_DATA_DIR") or BASE_DIR)
POSTER_CACHE_DIR = os.path.join(DATA_DIR, "cache", "posters")
os.makedirs(POSTER_CACHE_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,ja;q=0.8",
}

HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update(HEADERS)
# Provider CDNs idle-close connections and urllib3 would otherwise hold dead
# sockets; a small pool plus one explicit retry for idempotent calls keeps the
# handle count bounded. POST is deliberately excluded from retries.
_HTTP_RETRY = Retry(
    total=1, connect=1, read=1, status=0,
    backoff_factor=0.2, allowed_methods=frozenset({"GET", "HEAD"}),
)
_adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=_HTTP_RETRY)
HTTP_SESSION.mount("http://", _adapter)
HTTP_SESSION.mount("https://", _adapter)

class _TpdbRateGate:
    """One shared provider circuit; never turn throttling into a no-match."""

    DEFAULT_COOLDOWN_SECONDS = 60
    MAX_COOLDOWN_SECONDS = 900
    MAX_BACKOFF_STEPS = 8

    def __init__(self, min_interval_seconds: float = 0.0):
        self.lock = threading.Lock()
        self.until = 0.0
        self._consecutive_429 = 0
        self.min_interval_seconds = max(0.0, float(min_interval_seconds or 0.0))
        self.last_request_at: Optional[float] = None

    def reset(self):
        with self.lock:
            self.until = 0.0
            self._consecutive_429 = 0
            self.last_request_at = None

    def remaining_seconds(self) -> int:
        """Seconds left in the shared cooldown (0 when requests may proceed)."""
        remaining = self.until - time.monotonic()
        return max(1, int(remaining + 0.999)) if remaining > 0 else 0

    def get(self, url, diagnostics, provider, **kwargs):
        return self._request("get", url, diagnostics, provider, **kwargs)

    def post(self, url, diagnostics, provider, **kwargs):
        return self._request("post", url, diagnostics, provider, **kwargs)

    def _request(self, method, url, diagnostics, provider, **kwargs):
        with self.lock:
            remaining = self.until - time.monotonic()
            if remaining > 0:
                diagnostics.append({"provider": provider, "status": "rate_limited", "http_status": 429,
                                    "retry_after_seconds": max(1, int(remaining + 0.999))})
                return None
            if self.min_interval_seconds and self.last_request_at is not None:
                wait_seconds = self.min_interval_seconds - (time.monotonic() - self.last_request_at)
                if wait_seconds > 0:
                    time.sleep(wait_seconds)
            self.last_request_at = time.monotonic()
            response = getattr(HTTP_SESSION, method)(url, **kwargs)
            if response.status_code == 429:
                raw = str((getattr(response, "headers", {}) or {}).get("Retry-After", "")).strip()
                seconds = None
                if raw:
                    try:
                        seconds = float(raw)
                    except ValueError:
                        try:
                            dt = parsedate_to_datetime(raw)
                            if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
                            seconds = (dt - datetime.now(timezone.utc)).total_seconds()
                        except (AttributeError, TypeError, ValueError, OverflowError):
                            seconds = None
                self._consecutive_429 = min(self._consecutive_429 + 1, self.MAX_BACKOFF_STEPS)
                if seconds is None:
                    # ThePornDB sends no Retry-After header; back off progressively
                    # for consecutive 429s instead of retrying every 60 seconds.
                    seconds = min(
                        self.MAX_COOLDOWN_SECONDS,
                        self.DEFAULT_COOLDOWN_SECONDS * (2 ** (self._consecutive_429 - 1)),
                    )
                seconds = max(1, min(86400, seconds))
                self.until = time.monotonic() + seconds
                diagnostics.append({"provider": provider, "status": "rate_limited", "http_status": 429,
                                    "retry_after_seconds": int(seconds)})
                return None
            if self._consecutive_429:
                self._consecutive_429 = 0
            return response


_tpdb_rate_gate = _TpdbRateGate()
# Slice B (2027-01-01): StashDB is a separate stash-box instance with its own
# quota, so it gets its own circuit instead of sharing ThePornDB's.
STASHDB_MIN_REQUEST_INTERVAL_SECONDS = 1.5
_stashdb_rate_gate = _TpdbRateGate(STASHDB_MIN_REQUEST_INTERVAL_SECONDS)
# Process-local cache for identical StashDB searchScenes terms. Positive and
# negative responses have different TTLs; provider errors are never cached.
_STASHDB_CACHE_MAX_ENTRIES = 256
_STASHDB_CACHE_TTL_SECONDS = 6 * 60 * 60
_STASHDB_NEGATIVE_CACHE_TTL_SECONDS = 15 * 60
_STASHDB_RESPONSE_CACHE: "OrderedDict[str, Tuple[float, List[Dict[str, Any]]]]" = OrderedDict()
_STASHDB_RESPONSE_CACHE_LOCK = threading.Lock()
# EM-04: TMDb shares the same provider circuit semantics as ThePornDB so a 429
# stops further TMDb calls across workers instead of hammering the endpoint.
_tmdb_rate_gate = _TpdbRateGate()


def provider_cooldown_for_item(item: Dict[str, Any], settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Active provider cooldown that would block this item's lookup, if any.

    Only English Adult is pre-deferred. StashDB is its primary provider and
    ThePornDB is the fallback (Product Owner decision 2027-01-01). When one
    circuit is cooling but the other configured provider is ready, the lookup
    proceeds so the ready provider can answer; items neither configured provider
    can serve stay pending through the normal rate-limit deferral, so a cooldown
    never becomes a false no-match. JAV also uses the local JavWord catalog,
    JavDatabase and StashDB before ThePornDB JAV, and mainstream categories may
    fall back to TVmaze/AniList, so those are deferred only after an actual
    rate-limited lookup result.
    """
    if not isinstance(item, dict):
        return {}
    category = str(item.get("content_category") or "").strip().lower()
    source = str(item.get("metadata_source") or "").strip().lower()
    if category != "english_adult" or source == "unmatched_adult_fallback":
        return {}
    stash_key = bool(str((settings or {}).get("stashdb_api_key") or "").strip())
    tpdb_key = bool(str((settings or {}).get("tpdb_api_key") or "").strip())
    if not stash_key and not tpdb_key:
        # Legacy pacing: with no English Adult key configured, honor the
        # ThePornDB circuit cooldown as before.
        with_tpdb = _tpdb_rate_gate.remaining_seconds()
        if with_tpdb > 0:
            return {"provider": "theporndb", "retry_after_seconds": max(1, int(with_tpdb))}
        return {}
    stash_remaining = _stashdb_rate_gate.remaining_seconds() if stash_key else 0
    tpdb_remaining = _tpdb_rate_gate.remaining_seconds() if tpdb_key else 0
    if stash_key and stash_remaining <= 0:
        return {}
    if tpdb_key and tpdb_remaining <= 0:
        return {}
    cooling = []
    if stash_key:
        cooling.append(("stashdb", stash_remaining))
    if tpdb_key:
        cooling.append(("theporndb", tpdb_remaining))
    provider, remaining = min(cooling, key=lambda pair: pair[1])
    return {"provider": provider, "retry_after_seconds": max(1, int(remaining))}


def adult_stashdb_available(settings: Optional[Dict[str, Any]] = None) -> bool:
    """True when StashDB can currently serve English Adult/JAV lookups (key + ready circuit)."""
    key = str((settings or {}).get("stashdb_api_key") or "").strip()
    return bool(key) and _stashdb_rate_gate.remaining_seconds() <= 0


def adult_tpdb_available(settings: Optional[Dict[str, Any]] = None) -> bool:
    """True when ThePornDB can currently serve the English Adult fallback (key + ready circuit)."""
    key = str((settings or {}).get("tpdb_api_key") or "").strip()
    return bool(key) and _tpdb_rate_gate.remaining_seconds() <= 0


def adult_fallback_available(settings: Optional[Dict[str, Any]] = None) -> bool:
    """True when any English Adult provider can serve lookups right now.

    English Adult uses StashDB first and ThePornDB as fallback; either ready
    configured provider can absorb the backlog while the other circuit cools.
    """
    return adult_stashdb_available(settings) or adult_tpdb_available(settings)


def adult_provider_ready_wait_seconds(settings: Optional[Dict[str, Any]] = None) -> int:
    """Seconds until a configured English Adult provider can answer again.

    Returns 0 when any configured provider is ready now. When every configured
    provider is cooling, returns the shortest remaining cooldown so gradual
    re-enrichment waits only until the next provider can serve. With no
    English Adult key configured, ThePornDB's cooldown is used to preserve the
    legacy pacing.
    """
    if adult_fallback_available(settings):
        return 0
    stash_key = bool(str((settings or {}).get("stashdb_api_key") or "").strip())
    tpdb_key = bool(str((settings or {}).get("tpdb_api_key") or "").strip())
    waits: List[int] = []
    if stash_key:
        waits.append(stashdb_cooldown_remaining_seconds())
    if tpdb_key:
        waits.append(tpdb_cooldown_remaining_seconds())
    if waits:
        return max(0, min(int(value) for value in waits))
    return max(0, int(tpdb_cooldown_remaining_seconds()))


def stashdb_cooldown_remaining_seconds() -> int:
    """Seconds until the StashDB circuit accepts requests again (0 = ready)."""
    return _stashdb_rate_gate.remaining_seconds()


def _stashdb_cached_scenes(clean_query: str) -> Optional[List[Dict[str, Any]]]:
    cache_key = hashlib.sha256(clean_query.casefold().encode("utf-8")).hexdigest()
    now = time.monotonic()
    with _STASHDB_RESPONSE_CACHE_LOCK:
        entry = _STASHDB_RESPONSE_CACHE.get(cache_key)
        if not entry:
            return None
        expires_at, rows = entry
        if expires_at <= now:
            _STASHDB_RESPONSE_CACHE.pop(cache_key, None)
            return None
        _STASHDB_RESPONSE_CACHE.move_to_end(cache_key)
        return [dict(row) for row in rows]


def _cache_stashdb_scenes(clean_query: str, rows: List[Dict[str, Any]]) -> None:
    cache_key = hashlib.sha256(clean_query.casefold().encode("utf-8")).hexdigest()
    ttl = _STASHDB_CACHE_TTL_SECONDS if rows else _STASHDB_NEGATIVE_CACHE_TTL_SECONDS
    with _STASHDB_RESPONSE_CACHE_LOCK:
        _STASHDB_RESPONSE_CACHE[cache_key] = (time.monotonic() + ttl, [dict(row) for row in rows])
        _STASHDB_RESPONSE_CACHE.move_to_end(cache_key)
        while len(_STASHDB_RESPONSE_CACHE) > _STASHDB_CACHE_MAX_ENTRIES:
            _STASHDB_RESPONSE_CACHE.popitem(last=False)


def _clear_stashdb_response_cache() -> None:
    """Clear process-local StashDB response cache (tests and maintenance)."""
    with _STASHDB_RESPONSE_CACHE_LOCK:
        _STASHDB_RESPONSE_CACHE.clear()


def tpdb_cooldown_remaining_seconds() -> int:
    """Seconds until the shared ThePornDB circuit accepts requests again (0 = ready)."""
    return _tpdb_rate_gate.remaining_seconds()


def _series_identity_score(query: str, candidate: str) -> float:
    """Do not conflate a show with a podcast, documentary, or derived title."""
    def normalize(value):
        return re.sub(r"[^a-z0-9]+", " ", _ascii_fold(value).casefold()).strip()
    a, b = normalize(query), normalize(candidate)
    if not a or not b: return 0.0
    if a == b: return 1.0
    if a in b or b in a: return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


JAV_MAKER_PREFIXES = {
    p.upper()
    for p in {
        "SSIS", "SSNI", "SONE", "IPX", "IPZZ", "IPZ", "MIDV", "MIDE", "MIRD", "MIAA", "MIMK",
        "ABP", "ABW", "ABF", "ABK", "ABS", "PRED", "PPPD", "PPPE", "JUL", "JUQ", "JUY", "JUX", "URE",
        "STARS", "STAR", "SDDE", "SDJS", "SDMM", "SDNM", "SDAB", "FSDSS", "DLDSS", "MUDR",
        "CAWD", "KAWD", "KWBD", "EBOD", "EYAN", "CJOD", "MEYD", "VENX", "VENU", "VEMA",
        "HND", "HNDS", "MVSD", "BLK", "BBI", "BBAN", "WAAA", "WANZ", "DASD", "DAZD", "DANDY",
        "GVH", "GVG", "CLUB", "ROYD", "RBD", "SHKD", "ATID", "ADN", "JUSD", "NGOD",
        "NSFS", "NKKD", "MOND", "ROE", "ROA", "OFJE", "PBD", "BGN", "CHN", "DIC", "EDD", "FCH",
        "GNI", "HAR", "IDBD", "JFD", "KBI", "LXV", "MGT", "NHDTB", "RCTD", "SW", "T28",
        "VRTM", "XVSR", "YMDD", "ZUKO", "300MIUM", "300MAAN", "300NTK", "259LUXU",
        "200GANA", "SIRO", "261ARA", "390JAC", "422ION", "435MFC", "459TEN", "483SGK",
        "534IND", "546EROFV", "FC2", "PPV", "HEYZO", "CARIB", "CARIBPR", "1PON", "1PONDO",
        "PACO", "PACOPACOMAMA", "10MUSUME", "MURAMURA", "GACHIP", "CWPBD", "LAFBD", "SMD", "SMBD",
        "MKD", "MKBD", "DRG", "DSAM", "MESU", "NYB", "RED", "SKY", "SKYHD", "RHJ", "SKMJ",
        "S2MBD", "S2M", "CW3D2BD", "MCB3DBD", "H4610", "H0930", "C0930", "KIN8", "KIN8TENGOKU",
        "REAL", "SCOOP", "KMP", "BAZX", "MDBK", "MDTM", "HUNTA", "HUNTC", "HUNTB", "APNS",
        "APAA", "APAK", "DOCP", "JKSR", "SABA", "UMSO", "MCSR", "IENE", "IESP", "IDOL",
        "NTRD", "NTR", "SDMT", "MTALL", "SILK", "TKI", "EKDV", "HODV", "DNJR", "CESD",
        "CEAD", "CEMD", "OAE", "DVAJ", "ALDN", "AQSH", "AUKG", "AVOP", "AVSA", "BANK",
        "BF", "BIJN", "BKD", "BOBB", "CADV", "CCV", "CHRV", "CKW", "CMC", "CMD",
        "COGM", "CORE", "CPDE", "CRMN", "CSCT", "DASS", "DBER", "DDK", "DDT", "DFDM",
        "DGCEMD", "DGL", "DIGI", "DJSK", "DKD", "DMAT", "DMDG", "DOA", "DOCD", "DOKS",
        "DPMX", "DTT", "DVDES", "DVDMS", "DXMB", "EMBZ", "EMOT", "ENDX",
        "ENFD", "ERTD", "ESK", "EUUD", "EXD", "FAA", "FAAP", "FCDC", "FNEO", "FSET",
        "FSDS", "FUGA", "FWAY", "GANA", "GAREA", "GAS", "GDHH", "GDQN", "GENM", "GETS",
        "GIGL", "GIRO", "GKI", "GLOD", "GMED", "GNAB", "GOJU", "GOLD", "GONE",
        "GPROP", "GRCH", "GTJ", "GTRL", "GUN", "GYAN", "HAWA",
        "HBAD", "HDKA", "HERR", "HERX", "HERY", "HFD", "HGOT", "HHKL", "HIKR", "HITMA",
        "HJMO", "HKD", "HNDB", "HOI", "HOKS", "HOLD", "HONB",
        "HONE", "HOPE", "HOT", "HOW", "HPD", "HRD", "HRV", "HSD",
        "HSM", "HTHD", "HTMS", "HUNT", "HYK", "HZGD", "IBW", "IGU", "IHT", "IKHR",
    }
}

# Extended production-code prefixes evidenced by the trusted local JavWord catalog
# (jav_local_catalog, Agent 1 registry review 2027-01-02). These prefixes are honored
# only when an explicit hyphen separates prefix and digits, so generic word/year tokens
# (for example "<word> 2020" or "<word> 1080p") cannot be misread as JAV codes.
# Legacy JAV_MAKER_PREFIXES behavior is intentionally unchanged.
JAV_EXTENDED_MAKER_PREFIXES = {
    "AARM", "ABFK", "ACHJ", "AGAV", "AGKC", "AGMX", "AIAS", "APGH", "AQUFRO", "AQULA",
    "AQUMA", "ARTV", "ASTR", "ATYA", "AVSW", "BARE", "BBTU", "BHG", "BITU", "BMW",
    "BNST", "BOMNVD", "BONY", "CAWB", "CJOB", "CRVR", "DEAB", "DMKON", "DSD", "DSDF",
    "DSOD", "DVEH", "DVMM", "DVRT", "EBWH", "ERDX", "FJIN", "FKOU", "FNS", "FPRE",
    "GARA", "GGG", "GMA", "GQE", "HALE", "HMIX", "HMN", "HNAMH", "HQIS", "IDPC",
    "IPVR", "JBD", "JERA", "JIMMY", "JJDA", "JQJ", "JUFE", "JUR", "JUYU", "JYMA",
    "KAM", "KANZ", "KAVR", "KDMI", "KIWVR", "KMDS", "KOJA", "KPP", "KRBV", "KUSE",
    "LUCY", "LULU", "LZBS", "MAAN", "MADM", "MADV", "MANX", "MDBM", "MDHR", "MDVR",
    "MFYD", "MGHT", "MIAB", "MIAE", "MIDA", "MIDD", "MIFD", "MIGD", "MIHD", "MIKR",
    "MISM", "MIZD", "MKCK", "MKMP", "MMPB", "MMPV", "MNGS", "MOGI", "MQNC", "MREC",
    "MUCD", "MUKD", "MVG", "MXGS", "MYBA", "MYBAB", "NACT", "NACX", "NAMH", "NASK",
    "NHDTC", "NIMA", "NSODN", "NSPS", "OFES", "ONCG", "OOMNVD", "PFES", "PKPD", "PMFT",
    "PPBD", "PTS", "PYM", "RAF", "RBK", "REBD", "RKI", "RLMP", "SAME", "SAN",
    "SAVR", "SBP", "SCSS", "SDAM", "SIVR", "SNIS", "SNOS", "SODAH", "SODS", "SOE",
    "SORA", "SPJQJ", "SPONE", "SQTE", "SSPD", "START", "STCV", "STCVS", "STZY", "SUJI",
    "SUPD", "SVDVD", "SVFLA", "SYKH", "TEK", "TIKB", "TKD", "TKSK", "TOMNVD", "UMAN",
    "URKK", "USBA", "VEC", "VOD", "VRKM", "VTMN", "WREBSV", "WSA", "YMDS", "YUJ",
}

JAV_NOISE_PREFIXES = {
    "H264", "H265", "X264", "X265", "AVC", "HEVC", "AAC", "AC3", "DTS", "FLAC", "MP3", "MP4",
    "MKV", "AVI", "WMV", "FHD", "UHD", "HD", "SD", "4K", "8K", "1080P", "720P", "2160P", "480P",
    "60FPS", "30FPS", "10BIT", "8BIT", "HDR", "DV", "WEB", "WEBRIP", "WEBDL", "BLURAY", "BDRIP",
    "DVDRIP", "HDRIP", "CAM", "TS", "UNCENSORED", "UNCENCORED", "LEAKED", "LEAK", "CHINESE",
    "SUB", "ENG", "ITA", "JPN", "KOR", "SPA", "FRE", "GER", "RUS", "IND", "AMZN", "NF", "DSNP",
    "HMAX", "ATVP", "RAW", "PART", "DISC", "CD", "VOL", "EP", "CH", "SEASON", "NO", "VER",
    "NEW", "FULL", "VIP", "PRO", "MAX", "PLUS", "NET", "COM", "ORG", "JAV", "PORN", "XXX",
    "SEX", "VR", "DDP", "ATMOS", "TRUEHD", "REMUX", "PROPER", "REPACK", "EXTENDED",
    "THEATRICAL", "UNRATED", "FPS", "BIT", "PCM", "EAC3", "OPUS", "VORBIS", "MPEG", "XVID",
    "S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10",
    "E01", "E02", "E03", "E04", "E05", "E06", "E07", "E08", "E09", "E10",
    "EP01", "EP02", "EP03", "EP04", "EP05", "EP06", "EP07", "EP08", "EP09", "EP10",
}

ENGLISH_ADULT_STUDIOS = [
    "brazzers", "brazzersexxtra", "brazzers exxtra", "realitykings", "reality kings", "bangbros", "bang bros", "naughtyamerica",
    "naughty america", "mofos", "digitalplayground", "digital playground", "twistys", "babes",
    "vixen", "tushy", "blacked", "blackedraw", "deeper", "slayed", "julesjordan",
    "jules jordan", "evilangel", "evil angel", "kink", "teamskeet", "team skeet", "mylf",
    "nubiles", "nubilefilms", "fakehub", "faketaxi", "fakeagent", "publicagent", "propertysex",
    "adulttime", "adult time", "girlsway", "puretaboo", "pure taboo", "sweetheartvideo",
    "mypearl", "passionhd", "passion-hd", "tiny4k", "exotic4k", "fantasyhd", "povd",
    "castingcouch", "backroomcastingcouch", "21sextury", "marc dorcel", "dorcel",
    "penthouse", "hustler", "playboy", "new sensations", "zero tolerance",
    "sweet sinner", "elegant angel", "hard x", "dark x", "erotica x", "metart", "sexart",
    "x-art", "joymii", "hegre", "wowgirls", "alsscan", "ftvgirls", "scoreland",
    "onlyfans", "manyvids", "fansly", "chaturbate", "stripchat", "cam4", "myfreecams",
    "pervmom", "brattysis", "familyxxx", "stepmom", "stepsis",
    "pornhub", "xvideos", "xnxx", "spankbang", "redtube", "youporn", "tube8",
    "lethalhardcore", "devilsfilm", "devil's film", "milehigh", "mile high", "dogfart",
    "facialabuse", "burningangel", "suicidegirls", "ddfnetwork", "woodmancastingx",
    "legalporno", "analvids", "21naturals", "momxxx", "dadcrush", "spyfam",
    "shoplyfter", "holed", "tushyraw", "brazzersexxtra", "rkprime", "mofosnetwork",
    "milfslikeitbig", "bigtitsatschool", "bigtitsatwork", "doctorsadventures",
    "momsincontrol", "teeside", "nubilesporn", "badteenspunished", "stepsecrets",
]

# Curated exact-name adult series/franchises. Keep these separate from generic
# words so a country adjective (e.g. "Czech") never classifies a title alone.
ENGLISH_ADULT_SERIES = [
    "czech street", "czech harem", "czech casting", "czech first video",
]

ADULT_EXPLICIT_WORDS = {
    "xxx", "porn", "porno", "nsfw", "hentai", "creampie", "blowjob",
    "handjob", "gangbang", "threesome", "foursome", "orgy", "anal", "bukkake",
    "cumshot", "facial", "squirt", "squirting", "milf", "gilf", "pawg", "bbw",
    "bdsm", "bondage", "femdom", "cuckold", "hotwife", "swinger", "shemale",
    "transsexual", "futanari", "masturbation", "dildo", "vibrator", "striptease",
    "hardcore", "softcore", "slut", "whore", "pussy", "cock",
    "boobs", "tits", "assfuck", "deepthroat", "defloration",
}

DONGHUA_SPECIFIC_KEYWORDS = [
    "soul land", "douluo dalu", "battle through the heavens", "doupo cangqiong",
    "martial universe", "wu dong qian kun", "the king's avatar", "quanzhi gaoshou",
    "swallowed star", "tunshi xingkong", "perfect world", "wanmei shijie",
    "throne of seal", "shen yin wangzuo", "renegade immortal", "xian ni",
    "a record of a mortal's journey", "fanren xiu xian", "mortal's journey",
    "stellar transformations", "xingchen bian", "tales of demons and gods", "yaoshenji",
    "spare me great lord", "da wang raoming", "link click", "shiguang dailiren",
    "scumbag system", "chuan shu zijiu zhinan", "heaven official's blessing", "tian guan ci fu",
    "grandmaster of demonic cultivation", "mo dao zu shi", "the daily life of the immortal king",
    "xian wang de richang shenghuo", "fog hill of five elements", "wu shan wu xing",
    "white cat legend", "dali si rizhi", "scissors seven", "wu liuqi", "killer seven",
    "blade of the guardians", "biao ren", "the outcast", "yi ren zhixia",
    "rakshasa street", "zhen hun jie", "fox spirit matchmaker", "huyao xiao hongniang",
    "spirit cage", "ling long", "yuan long", "carp reborn",
    "against the sky supreme", "ni tian zhizun", "martial master", "wu shen zhuzai",
    "peerless martial spirit", "jueshi wuhun", "spirit sword sovereign", "ling jian zun",
    "ten thousand worlds", "wan jie du zun", "wan jie xian zong",
    "legend of exorcism", "tianbao fuyao lu", "thousand autumns", "shanhe jianxin",
    "donghua", "chinese anime", "guoman",
]

ANIME_FANSUB_GROUPS = {
    "subsplease", "erai-raws", "horriblesubs", "judas", "ember", "asw", "dkb", "golumpa",
    "yameii", "varyg", "hatsu", "commie", "fff", "utw", "coalgirls", "doki",
    "mazui", "hadena", "kawaiika", "beatrice-raws", "reinforce",
    "ohys-raws", "leopard-raws", "zeroraws", "anidl", "anime time", "animetime", "cleoraws",
    "kawaiika-raws", "lostyears", "neohevc", "pyr0", "samir755", "scryous", "shikuro",
    "tenrai-sensei", "trix", "vcb-studio", "yakuboencodes", "zarx", "mtbb", "gjm",
}

GENERIC_FILE_STEMS = {
    "video", "movie", "film", "episode", "ep", "scene", "part", "sample", "full",
    "1080p", "720p", "2160p", "4k", "hd", "mp4", "mkv", "avi", "untitled",
}


def _title_similarity(a: str, b: str) -> float:
    na = re.sub(r"[^a-z0-9]+", " ", (a or "").lower()).strip()
    nb = re.sub(r"[^a-z0-9]+", " ", (b or "").lower()).strip()
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if len(na) >= 5 and len(nb) >= 5 and (na in nb or nb in na):
        return 0.92
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _dedupe_text_values(values: Any, exclude: Any = (), limit: int = 12) -> List[str]:
    """Return unique, trimmed non-empty title strings bounded to ``limit``."""
    excluded = {
        " ".join(str(item or "").split()).strip().casefold()
        for item in (exclude or ())
        if str(item or "").strip()
    }
    out: List[str] = []
    seen = set()
    for raw in values or []:
        text = " ".join(str(raw or "").split()).strip()
        if not text or len(text) > 300:
            continue
        folded = text.casefold()
        if folded in seen or folded in excluded:
            continue
        seen.add(folded)
        out.append(text)
        if len(out) >= max(1, int(limit or 12)):
            break
    return out


def _tmdb_aliases(det: Dict[str, Any], endpoint: str, resolved_title: str, original_title: Optional[str]) -> List[str]:
    """Collect alternative titles/translations returned by a TMDb detail call."""
    values: List[str] = []
    alt = det.get("alternative_titles") or {}
    if isinstance(alt, dict):
        rows = alt.get("titles") if endpoint == "movie" else alt.get("results")
        if not isinstance(rows, list):
            rows = alt.get("titles") or alt.get("results") or []
        for row in rows or []:
            if isinstance(row, dict):
                values.append(row.get("title") or row.get("name"))
    translations = det.get("translations") or {}
    trans_rows = translations.get("translations") if isinstance(translations, dict) else []
    for row in trans_rows or []:
        if not isinstance(row, dict):
            continue
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        values.append(data.get("title") or data.get("name") or row.get("title") or row.get("name"))
    return _dedupe_text_values(values, exclude=(resolved_title, original_title), limit=12)


def _stored_series_aliases(item: Dict[str, Any], category: Any, fallback_title: str) -> List[str]:
    """Read stored provider aliases for fallback search queries (DB-backed items only)."""
    if not (item.get("id") or item.get("series_key")):
        return []
    cat = str(category or item.get("content_category") or "").strip().lower()
    if not cat or cat == "uncategorized":
        return []
    try:
        import database_manager as db
        key = item.get("series_key") or db.series_identity_key(
            cat,
            item.get("series_title") or fallback_title,
            item.get("tmdb_id"),
            item.get("anilist_id"),
        )
        if not key:
            return []
        meta = db.get_series_meta(cat, key) or {}
        raw = meta.get("aliases") or []
        if not isinstance(raw, list):
            return []
        return _dedupe_text_values(
            raw,
            exclude=(item.get("title"), item.get("series_title"), fallback_title),
            limit=6,
        )
    except Exception:
        return []


def persist_enrichment_aliases(enriched: Dict[str, Any]) -> bool:
    """Persist provider aliases returned by enrichment into ``series_meta.aliases_json``."""
    aliases = enriched.get("aliases") if isinstance(enriched, dict) else None
    if not isinstance(aliases, list) or not aliases:
        return False
    cat = str(enriched.get("content_category") or "").strip().lower()
    if not cat or cat == "uncategorized":
        return False
    try:
        import database_manager as db
        key = db.series_identity_key(
            cat,
            enriched.get("series_title") or enriched.get("title"),
            enriched.get("tmdb_id"),
            enriched.get("anilist_id"),
        )
        if not key:
            return False
        db.merge_series_meta_aliases(cat, key, aliases)
        return True
    except Exception:
        return False


def _extract_year(text: str) -> Optional[int]:
    m = re.search(rf"(?:^|[\s._\-\(\[])({title_policy._YEAR_TOKEN})(?:$|[\s._\-\)\]])", text or "")
    if m:
        return int(m.group(1))
    return None


def _extract_season_episode(name: str) -> Tuple[Optional[int], Optional[int]]:
    s_num: Optional[int] = None
    e_num: Optional[int] = None

    m = re.search(r"(?i)(?:^|[\s._\-\[\(])S(\d{1,2})[\s._-]*E(\d{1,4})(?:$|[\s._\-\]\)])", name)
    if m:
        return int(m.group(1)), int(m.group(2))

    m = re.search(r"(?i)(?:^|[\s._\-\[\(])(\d{1,2})x(\d{1,4})(?:$|[\s._\-\]\)])", name)
    if m:
        return int(m.group(1)), int(m.group(2))

    m_s = re.search(r"(?i)(?:^|[\s._\-\[\(])(?:Season|S)[\s._-]*(\d{1,2})(?:$|[\s._\-\]\)])", name)
    if m_s:
        s_num = int(m_s.group(1))

    m_e = re.search(r"(?i)(?:^|[\s._\-\[\(])(?:Episode|Ep|E)[\s._-]*(\d{1,4})(?:$|[\s._\-\]\)])", name)
    if m_e:
        e_num = int(m_e.group(1))
        return s_num or 1, e_num

    m_dash = re.search(r"(?:^|\s)-\s*(\d{1,4})(?:\s*(?:v\d|END|FIN|\[|\(|$))", name, re.IGNORECASE)
    if m_dash:
        ep_val = int(m_dash.group(1))
        if 0 < ep_val < 10000:
            return s_num or 1, ep_val

    return s_num, e_num


_MEDIA_FILE_EXT_RE = re.compile(
    r"(?i)\.(?:mp4|mkv|avi|mov|wmv|flv|webm|m4v|ts|m2ts|iso|mpg|mpeg|srt|ass|ssa|vtt|sub)$"
)


def _strip_media_ext(text: str) -> str:
    return _MEDIA_FILE_EXT_RE.sub("", text or "")


def extract_jav_code(text: str, allow_generic_fallback: bool = True) -> Optional[str]:
    base = _strip_media_ext(text)
    cleaned = re.sub(r"\[[^\]]*\]", " ", base)
    cleaned = re.sub(r"\([^\)]*\)", " ", cleaned)
    upper = cleaned.upper()

    m_fc2 = re.search(r"(?<![A-Z0-9])FC2[\s._-]*(?:PPV[\s._-]*)?(\d{5,8})(?![A-Z0-9])", upper)
    if m_fc2:
        return f"FC2-PPV-{m_fc2.group(1)}"

    m_heyzo = re.search(r"(?<![A-Z0-9])HEYZO[\s._-]*(\d{4})(?![A-Z0-9])", upper)
    if m_heyzo:
        return f"HEYZO-{m_heyzo.group(1)}"

    m_carib = re.search(r"(?<![A-Z0-9])(\d{6})[\s._-](\d{3})(?![A-Z0-9])", upper)
    if m_carib and any(k in upper for k in ("CARIB", "1PON", "10MU", "PACO", "MURA", "GACHI")):
        return f"{m_carib.group(1)}-{m_carib.group(2)}"

    for m in re.finditer(r"(?<![A-Z0-9])(\d{0,3}[A-Z]{2,6})[\s._-]?(\d{2,5})(?:[A-Z])?(?![A-Z0-9.])", upper):
        prefix = m.group(1)
        digits = m.group(2)
        if prefix in JAV_NOISE_PREFIXES:
            continue
        if re.match(r"^(?:H26[45]|X26[45]|AAC|AC|DDP|DTS|AVC|HEVC|VP|AV)$", prefix):
            continue

        full_span = upper[m.start() : m.end()]
        has_hyphen = "-" in full_span or "_" in full_span

        if prefix in JAV_MAKER_PREFIXES:
            return f"{prefix}-{digits}"

        if prefix in JAV_EXTENDED_MAKER_PREFIXES and "-" in full_span:
            return f"{prefix}-{digits}"

        if allow_generic_fallback and has_hyphen and len(prefix) >= 3 and not prefix.isdigit():
            if not re.match(r"^(?:S\d+|E\d+|EP\d+|CD\d+|PT\d+|VOL\d+|PART\d+|DISC\d+)$", prefix):
                return f"{prefix}-{digits}"

    return None


def _has_hanzi(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _has_kana(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff]", text or ""))


def _has_explicit_english_adult_studio(combined_text: str) -> Optional[str]:
    # Normalize punctuation (including square brackets) so tags such as
    # "[Blacked]" and "(Brazzers)" are treated like ordinary studio tokens.
    low = re.sub(r"[^a-z0-9]+", " ", (combined_text or "").lower()).strip()
    for st in sorted(ENGLISH_ADULT_STUDIOS, key=len, reverse=True):
        studio_norm = re.sub(r"[^a-z0-9]+", " ", st.lower()).strip()
        if studio_norm and re.search(rf"(?:^|\s){re.escape(studio_norm)}(?:$|\s)", low):
            return st.title()
    # Exact franchise/series names are strong adult signals, but generic words
    # such as "Czech" are deliberately not used as standalone triggers.
    for series in sorted(ENGLISH_ADULT_SERIES, key=len, reverse=True):
        series_norm = re.sub(r"[^a-z0-9]+", " ", series.lower()).strip()
        if series_norm and re.search(rf"(?:^|\s){re.escape(series_norm)}(?:$|\s)", low):
            return series.title()
    return None


def _has_explicit_english_adult_series(combined_text: str) -> Optional[str]:
    low = re.sub(r"[^a-z0-9]+", " ", (combined_text or "").lower()).strip()
    for series in sorted(ENGLISH_ADULT_SERIES, key=len, reverse=True):
        phrase = re.sub(r"[^a-z0-9]+", " ", series.lower()).strip()
        if phrase and re.search(rf"(?:^|\s){re.escape(phrase)}(?:$|\s)", low):
            return series.title()
    return None


def _compound_brand_evidence_text(value: str) -> str:
    """Separate glued brand tokens such as ``ShoplyfterMYLF`` for brand lookup."""
    text = str(value or "")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return re.sub(r"[^A-Za-z0-9]+", " ", text)


def _known_adult_site_rip_parent(parent_name: str) -> Optional[str]:
    """Known adult studio/series inside a site-rip/video-pack parent.

    The pack marker is required. Besides the explicit user-confirmed sources,
    known adult brands are also checked after separating glued CamelCase tokens
    (for example ``ShoplyfterMYLF`` -> ``Shoplyfter MYLF``); a bare adult word
    in an unrelated parent remains insufficient.
    """
    normalized = re.sub(r"[^a-z0-9]+", " ", str(parent_name or "").lower()).strip()
    if not re.search(r"(?:^|\s)(?:sites?\s*rip|videos?\s*pack)(?:$|\s)", normalized):
        return None
    for title in ("college rules", "hazeher haze", "massage czech"):
        if re.search(rf"^{re.escape(title)}(?:$|\s)", normalized):
            return title.title()
    brand_text = _compound_brand_evidence_text(parent_name)
    known_brand = _has_explicit_english_adult_studio(brand_text)
    if known_brand:
        return known_brand
    return None


def _detect_english_adult_details(combined_text: str, filename: str, parent_name: str = "") -> Optional[Dict[str, Any]]:
    low = re.sub(r"[._-]+", " ", combined_text.lower())
    matched_studio = _has_explicit_english_adult_studio(combined_text)
    matched_series = _has_explicit_english_adult_series(combined_text) or _known_adult_site_rip_parent(parent_name)
    matched_brand = matched_studio or matched_series

    tokens = set(re.findall(r"[a-z0-9]+", low))
    has_explicit_word = bool(tokens & ADULT_EXPLICIT_WORDS)
    has_scene_date = bool(re.search(r"(?:^|[\s._-])(\d{2})\.(\d{2})\.(\d{2})(?:$|[\s._-])", combined_text))

    if not matched_brand and not has_explicit_word:
        return None

    rel_date = None
    year_val = _extract_year(combined_text)
    m_dt = re.search(r"(?:^|[\s._-])(\d{2})\.(\d{2})\.(\d{2})(?:$|[\s._-])", combined_text)
    if m_dt:
        yy, mm, dd = int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            full_y = 2000 + yy if yy <= 35 else 1900 + yy
            year_val = full_y
            rel_date = f"{full_y}-{mm:02d}-{dd:02d}"

    raw_stem = os.path.splitext(filename)[0]
    if (raw_stem.lower() in GENERIC_FILE_STEMS or re.fullmatch(r"\d{1,3}", raw_stem)) and combined_text != filename:
        raw_stem = parent_name or combined_text

    # A short word/name directly before a scene date (BrandX.23.08.15...) is the
    # brand/studio, not part of the scene title.
    implicit_studio = ""
    m_dt_stem = re.search(r"(?:^|[\s._-])(\d{2}\.\d{2}\.\d{2})(?:$|[\s._-])", raw_stem)
    if m_dt_stem:
        prefix = raw_stem[:m_dt_stem.start()].strip(" ._-")
        if prefix and len(prefix) <= 32 and not re.search(r"\d", prefix) and not re.search(r"[\s._-]", prefix):
            implicit_studio = prefix

    cleaned = re.sub(r"\[[^\]]*\]|\([^\)]*\)", " ", raw_stem)
    if matched_brand:
        cleaned = re.sub(re.escape(matched_brand), " ", cleaned, flags=re.IGNORECASE)
    if implicit_studio:
        cleaned = re.sub(rf"(?i)^\s*{re.escape(implicit_studio)}(?=$|[\s._-])[\s._-]*", " ", cleaned)
    cleaned = re.sub(r"\b\d{2}\.\d{2}\.\d{2}\b", " ", cleaned)
    cleaned = re.sub(r"[._]+", " ", cleaned)
    cleaned = re.split(
        r"(?i)(?:^|[\s._-])(?:XXX|1080p|720p|2160p|480p|4K|HD|MP4|WMV|MKV|x264|x265|HEVC|WEBRip|WEB-DL|DVDRip|BluRay)(?:$|[\s._-])",
        cleaned,
    )[0]
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")

    return {
        "title": cleaned or clean_search_title(filename),
        "studio": matched_studio or matched_series or implicit_studio,
        "year": year_val,
        "release_date": rel_date,
        "is_scene": has_scene_date or bool(matched_brand) or bool(implicit_studio),
    }


def _is_strong_donghua_signal(combined_text: str) -> bool:
    low = re.sub(r"[._-]+", " ", combined_text.lower())
    for kw in DONGHUA_SPECIFIC_KEYWORDS:
        if re.search(rf"(?:^|\s){re.escape(kw)}(?:$|\s)", low):
            return True
    if _has_hanzi(combined_text) and not _has_kana(combined_text):
        return True
    return False


def _is_strong_anime_signal(combined_text: str) -> bool:
    if _has_kana(combined_text):
        return True
    low = combined_text.lower()
    if re.search(r"(?:^|[\s._\-\[\(])anime(?:$|[\s._\-\]\)])", low):
        return True
    brackets = re.findall(r"\[([^\]]+)\]", low)
    for b in brackets:
        b_clean = b.strip()
        if b_clean in ANIME_FANSUB_GROUPS:
            return True
    return False


def _strip_release_year(text: str) -> str:
    """Remove leading/trailing release years while keeping years that are the title itself (e.g. 2012, 2049)."""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return title_policy._strip_release_year(cleaned) or cleaned


def clean_search_title(filename: str) -> str:
    """Remove release/container noise while retaining meaningful title words.

    Single policy: delegates to ``title_policy.clean_title`` (N1-N9). The only
    local rule is preserving a bare product/JAV code intact for classification.
    """
    base = _strip_media_ext(filename or "")
    # Preserve opaque product-like identifiers intact; classification decides
    # whether a code is a verified JAV code or requires manual review.
    if re.fullmatch(r"(?i)[A-Z]{2,8}[-_]\d{2,6}", base.strip()):
        return re.sub(r"_", "-", base.strip()).upper()
    cleaned = title_policy.clean_title(base)
    return cleaned or base


def parse_release_structure(filename: str, parent_name: str = "") -> Dict[str, Any]:
    """
    Menganalisis nama file dan folder induk secara menyeluruh untuk menghasilkan:
    - clean_series_title: Judul serial/film bersih tanpa subjudul episode
    - season_num, episode_num, is_episodic
    - year, release_date
    - pre_category: 'jav' | 'english_adult' | 'donghua' | 'anime' | 'tv_show' | 'general_movie'
    """
    stem = os.path.splitext(filename or "")[0]
    combined = f"{parent_name} {stem}".strip()

    # 1. Ekstrak Season & Episode dari filename maupun parent folder
    season_num, episode_num = _extract_season_episode(stem)
    if season_num is None or episode_num is None:
        p_s, p_e = _extract_season_episode(parent_name)
        season_num = season_num if season_num is not None else p_s
        episode_num = episode_num if episode_num is not None else p_e

    is_episodic = (
        season_num is not None
        or episode_num is not None
        or bool(
            re.search(
                r"(?i)(?:^|[\s._\-\[\(])(?:S\d{1,2}E\d{1,4}|\d{1,2}x\d{1,4}|Season\s*\d+|Episode\s*\d+|Ep\.?\s*\d+|Complete\s*Series)(?:$|[\s._\-\]\)])",
                combined,
            )
        )
    )

    year_val = _extract_year(combined)

    # 2. Cek JAV & English Adult terlebih dahulu (prioritas tertinggi)
    explicit_western_studio = _has_explicit_english_adult_studio(combined)
    jav_code = extract_jav_code(combined, allow_generic_fallback=(explicit_western_studio is None))
    jav_code_validated = bool(jav_code) and (
        jav_code.split("-")[0] in JAV_MAKER_PREFIXES
        or jav_code.split("-")[0] in JAV_EXTENDED_MAKER_PREFIXES
        or jav_code.startswith(("FC2-PPV-", "HEYZO-"))
        or bool(re.match(r"^\d{6}-\d{3}$", jav_code))
    )
    if jav_code:
        return {
            "clean_series_title": jav_code,
            "jav_code": jav_code,
            "jav_code_validated": jav_code_validated,
            "season_num": None,
            "episode_num": None,
            "is_episodic": False,
            "year": year_val,
            "pre_category": "jav",
        }

    adult_info = _detect_english_adult_details(combined, filename, parent_name)
    if adult_info:
        return {
            "clean_series_title": adult_info["title"],
            "adult_info": adult_info,
            "season_num": None,
            "episode_num": None,
            "is_episodic": False,
            "year": adult_info.get("year") or year_val,
            "pre_category": "english_adult",
        }

    # 3. Indo detection follows JAV and English Adult, but precedes Anime/Donghua.
    indo_verdict = indo_eng.classify_indo({
        "title": stem,
        "filename": filename,
        "parent_name": parent_name,
        "description": parent_name,
        "original_url": "",
    })
    if indo_verdict.get("is_indo"):
        return {
            "clean_series_title": clean_search_title(stem) or stem,
            "season_num": None,
            "episode_num": None,
            "is_episodic": False,
            "year": year_val,
            "pre_category": "indo",
            "indo_match": indo_verdict,
        }

    # 4. Bersihkan judul inti dari filename (atau fallback ke parent folder jika nama file hanya nomor episode)
    core_title = clean_search_title(stem)
    if (not core_title or len(core_title) < 3 or core_title.lower() in GENERIC_FILE_STEMS) and parent_name:
        parent_core = clean_search_title(parent_name)
        if parent_core and len(parent_core) >= 3:
            core_title = parent_core

    # 4. Tentukan sinyal Donghua / Anime / TV Show / Movie
    if _is_strong_donghua_signal(combined):
        pre_cat = "donghua"
    elif _is_strong_anime_signal(combined):
        pre_cat = "anime"
    elif is_episodic:
        pre_cat = "tv_show"
    else:
        pre_cat = "general_movie"

    return {
        "clean_series_title": core_title or stem,
        "season_num": season_num if is_episodic else None,
        "episode_num": episode_num if is_episodic else None,
        "is_episodic": is_episodic,
        "year": year_val,
        "pre_category": pre_cat,
    }


def _poster_url_is_public(url: str) -> Tuple[bool, str]:
    """Allow only public HTTP(S) destinations; reject local/private targets and unsafe schemes."""
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return False, "Poster URL must use HTTP or HTTPS."
        if parsed.username or parsed.password:
            return False, "Poster URL credentials are not allowed."
        host = parsed.hostname.rstrip(".").lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            return False, "Local network poster hosts are not allowed."
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                addresses = [ipaddress.ip_address(info[4][0]) for info in socket.getaddrinfo(host, None)]
            except OSError:
                return False, "Poster host DNS lookup failed."
        if not addresses or any(not address.is_global for address in addresses):
            return False, "Poster URL resolves to a non-public network address."
        return True, ""
    except Exception:
        return False, "Poster URL is invalid."


def _detect_poster_image(content: bytes) -> Optional[Tuple[str, str]]:
    """Validate image signatures without relying on optional imaging libraries."""
    if not content:
        return None
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


def _read_poster_response(response: Any, max_bytes: int = 15 * 1024 * 1024) -> Tuple[Optional[bytes], Optional[str]]:
    """Read at most max_bytes from a streamed response."""
    try:
        content_length = (getattr(response, "headers", {}) or {}).get("Content-Length")
        if content_length and int(content_length) > max_bytes:
            return None, "Poster exceeds the 15 MB safety limit."
    except (TypeError, ValueError):
        pass
    iterator = getattr(response, "iter_content", None)
    if callable(iterator):
        chunks: List[bytes] = []
        total = 0
        for chunk in iterator(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                return None, "Poster exceeds the 15 MB safety limit."
            chunks.append(chunk)
        return b"".join(chunks), None
    content = getattr(response, "content", b"") or b""
    if len(content) > max_bytes:
        return None, "Poster exceeds the 15 MB safety limit."
    return content, None


class _PinnedPosterResponse:
    """Minimal response shim so pinned fetches reuse the shared poster tail."""

    def __init__(self, status_code: int, headers: Dict[str, str], content: bytes):
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content or b""

    def iter_content(self, chunk_size=65536):  # noqa: ARG002 - requests-shaped API
        yield self.content

    def close(self):
        pass


def download_poster_image_result(
    poster_url: Optional[str], unique_key: str, force_download: bool = False
) -> Dict[str, Any]:
    """Download and validate a poster; return an explicit status and never write partial files."""
    url = (poster_url or "").strip()
    if not url:
        return {"local_poster_path": None, "poster_status": "missing", "poster_error": "Provider returned no poster URL."}

    url_digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    key_digest = hashlib.sha256((unique_key or url).encode("utf-8")).hexdigest()[:20]
    cache_prefix = f"{key_digest}_{url_digest}"
    if not force_download:
        try:
            for cached_name in os.listdir(POSTER_CACHE_DIR):
                if not cached_name.startswith(cache_prefix):
                    continue
                cached_candidate = os.path.join(POSTER_CACHE_DIR, cached_name)
                with open(cached_candidate, "rb") as cached_file:
                    if _detect_poster_image(cached_file.read(64)):
                        return {"local_poster_path": cached_candidate, "poster_status": "found", "poster_error": None}
        except OSError:
            pass
    last_error = "Poster download failed."
    current_url = url
    response = None

    # Follow a small number of redirects manually so every redirect target is revalidated.
    for _ in range(5):
        allowed, validation_error = _poster_url_is_public(current_url)
        if not allowed:
            return {"local_poster_path": None, "poster_status": "invalid_url", "poster_error": validation_error}
        if dns_pin.host_is_pinned(current_url):
            # ISP DNS sinkholes cannot serve the cover; fetch through DoH + a
            # pinned address, then reuse the shared validation/read tail below.
            pinned = dns_pin.fetch(
                current_url,
                headers=dict(HTTP_SESSION.headers),
                timeout=(5, 12),
                max_bytes=15 * 1024 * 1024,
            )
            if pinned.error:
                last_error = f"Poster request failed: {pinned.error}."
                response = None
                break
            if pinned.status in (301, 302, 303, 307, 308):
                location = pinned.headers.get("Location")
                if not location:
                    last_error = "Poster host returned a redirect without a destination."
                    response = None
                    break
                current_url = urljoin(current_url, location)
                continue
            response = _PinnedPosterResponse(pinned.status, pinned.headers, pinned.content)
            break
        try:
            response = dns_pin.fetch_response(
                current_url,
                session=HTTP_SESSION,
                timeout=(5, 12),
                allow_redirects=False,
                stream=True,
                max_bytes=15 * 1024 * 1024,
            )
        except Exception as exc:
            last_error = f"Poster request failed: {type(exc).__name__}."
            response = None
            break
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location") if getattr(response, "headers", None) else None
            if hasattr(response, "close"):
                response.close()
            if not location:
                last_error = "Poster host returned a redirect without a destination."
                response = None
                break
            current_url = urljoin(current_url, location)
            continue
        break
    else:
        response = None
        last_error = "Poster redirect limit exceeded."

    if response is None:
        return {"local_poster_path": None, "poster_status": "unreachable", "poster_error": last_error}
    if response.status_code != 200:
        status_code = response.status_code
        if hasattr(response, "close"):
            response.close()
        return {
            "local_poster_path": None,
            "poster_status": "unreachable",
            "poster_error": f"Poster host returned HTTP {status_code}.",
        }

    try:
        content, read_error = _read_poster_response(response)
    except Exception as exc:
        return {"local_poster_path": None, "poster_status": "unreachable", "poster_error": f"Poster response read failed: {type(exc).__name__}."}
    finally:
        if hasattr(response, "close"):
            response.close()
    if read_error:
        return {"local_poster_path": None, "poster_status": "invalid_image", "poster_error": read_error}
    content = content or b""
    if len(content) < 1500:
        return {"local_poster_path": None, "poster_status": "invalid_image", "poster_error": "Image response is empty or too small."}

    detected = _detect_poster_image(content)
    if not detected:
        return {"local_poster_path": None, "poster_status": "invalid_image", "poster_error": "Response is not a supported JPEG, PNG, or WebP image."}
    content_type, extension = detected
    response_type = (getattr(response, "headers", {}) or {}).get("Content-Type", "").split(";", 1)[0].strip().lower()
    if response_type and not response_type.startswith("image/") and response_type not in ("application/octet-stream", "binary/octet-stream"):
        return {"local_poster_path": None, "poster_status": "invalid_image", "poster_error": f"Unexpected content type: {response_type}."}

    try:
        os.makedirs(POSTER_CACHE_DIR, exist_ok=True)
        dest_path = os.path.join(POSTER_CACHE_DIR, f"{key_digest}_{url_digest}{extension}")
    except OSError as exc:
        return {"local_poster_path": None, "poster_status": "unreachable", "poster_error": f"Unable to prepare poster cache: {type(exc).__name__}."}

    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix=".poster_", suffix=".tmp", dir=POSTER_CACHE_DIR)
        with os.fdopen(fd, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_path, dest_path)
        temp_path = None
        return {"local_poster_path": dest_path, "poster_status": "found", "poster_error": None}
    except OSError as exc:
        return {"local_poster_path": None, "poster_status": "unreachable", "poster_error": f"Unable to save poster: {type(exc).__name__}."}
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def download_poster_image(poster_url: Optional[str], unique_key: str, force_download: bool = False) -> Optional[str]:
    """Backward-compatible wrapper; new callers should use download_poster_image_result."""
    return download_poster_image_result(poster_url, unique_key, force_download).get("local_poster_path")


# Documented fallback order for the Discovery "Cari cover" action. The client
# reads the same keys through `core/cover.js`; the server repeats them so a
# detail sheet can recover a cover without trusting a client-supplied value.
COVER_RESOLVE_KEYS = (
    "poster_url",
    "thumb",
    "background_url",
    "cover_url",
    "image",
    "poster.url",
    "page_meta.poster",
    "tpdb.poster_url",
)


def _cover_item_value(item: Dict[str, Any], key: str) -> str:
    value: Any = item
    for part in key.split("."):
        if not isinstance(value, dict):
            return ""
        value = value.get(part)
    return value.strip() if isinstance(value, str) else ""


def resolve_cover_url(
    item: Dict[str, Any],
    settings: Optional[Dict[str, str]] = None,
    force_download: bool = False,
    allow_tmdb: bool = True,
) -> Dict[str, Any]:
    """Resolve and cache a cover for a Discovery item.

    Order: URLs already on the item (documented key order), then a provider
    lookup chosen from ``category``. English Adult tries StashDB first and falls
    back to ThePornDB; JAV tries StashDB's exact-code fallback first and falls
    back to ThePornDB JAV; otherwise TMDb. Every candidate is validated and
    downloaded through the same SSRF guard and poster cache as Library posters,
    so the result reports `found` only when a real image was stored. Returns
    ``{url, source, status, error, attempts}``.
    """
    item = item or {}
    settings = settings or {}
    title = str(item.get("title") or item.get("name") or "").strip()
    unique_key = str(item.get("unique_key") or item.get("id") or title or "discovery-cover")
    attempts: List[Dict[str, Any]] = []
    seen = set()

    def try_url(url: Any, source: str) -> Optional[Dict[str, Any]]:
        candidate = str(url or "").strip()
        if not candidate or candidate in seen:
            return None
        seen.add(candidate)
        allowed, reason = _poster_url_is_public(candidate)
        if not allowed:
            attempts.append({"source": source, "status": "invalid_url", "error": reason})
            return None
        result = download_poster_image_result(
            candidate, f"{unique_key}:cover", force_download=force_download
        )
        status = result.get("poster_status") or "unreachable"
        attempts.append({"source": source, "status": status, "error": result.get("poster_error")})
        if status != "found":
            return None
        return {
            "url": candidate,
            "source": source,
            "status": "found",
            "error": None,
            "local_poster_path": result.get("local_poster_path"),
            "attempts": attempts,
        }

    for key in COVER_RESOLVE_KEYS:
        found = try_url(_cover_item_value(item, key), key)
        if found:
            return found

    category = str(item.get("category") or item.get("content_category") or "").strip().lower()
    diagnostics: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    try:
        jav_code = str(item.get("jav_code") or item.get("code") or item.get("external_id") or "").strip()
        stashdb_key = (settings.get("stashdb_api_key") or "").strip()
        if category == "jav" or jav_code:
            if jav_code:
                if stashdb_key:
                    # StashDB is the JAV fallback after the local JavWord/JavDatabase
                    # ladder; cover resolution has no local step, so try it before TPDB.
                    meta = _fetch_stashdb_jav_metadata(
                        jav_code, stashdb_key, diagnostics=diagnostics
                    ) or {}
                if not meta.get("poster_url"):
                    tpdb_meta = _fetch_tpdb_jav_metadata(
                        jav_code, settings.get("tpdb_api_key", ""), item=item, diagnostics=diagnostics
                    ) or {}
                    if tpdb_meta.get("poster_url") or not meta:
                        meta = tpdb_meta
        elif category in ("english_adult", "adult") or int(item.get("is_adult") or 0):
            studio = str(item.get("site") or item.get("provider") or item.get("network") or "").strip()
            if stashdb_key:
                # StashDB is the primary English Adult provider.
                meta = _fetch_stashdb_metadata(
                    title, stashdb_key, studio_hint=studio or None, diagnostics=diagnostics,
                ) or {}
            if not meta.get("poster_url"):
                tpdb_meta = _fetch_tpdb_metadata(
                    title, settings.get("tpdb_api_key", ""), studio_hint=studio or None,
                    diagnostics=diagnostics,
                ) or {}
                if tpdb_meta.get("poster_url") or not meta:
                    meta = tpdb_meta
        elif title and allow_tmdb:
            year = item.get("year")
            try:
                year = int(year) if year else None
            except (TypeError, ValueError):
                year = None
            meta = _fetch_tmdb_metadata(
                title,
                settings.get("tmdb_api_key", ""),
                year=year,
                prefer_tv=bool(item.get("is_series") or category in ("tv_show", "series")),
                diagnostics=diagnostics,
            ) or {}
    except Exception as exc:  # provider lookup must never break the detail sheet
        attempts.append({"source": "provider", "status": "error", "error": type(exc).__name__})

    provider_url = str(meta.get("poster_url") or "").strip()
    if provider_url:
        found = try_url(provider_url, str(meta.get("metadata_source") or "provider"))
        if found:
            return found

    return {
        "url": "",
        "source": "none",
        "status": "missing",
        "error": "No cover found for this item.",
        "attempts": attempts,
    }


def probe_video_duration_minutes(target: Optional[str]) -> int:
    """Probes actual video duration in minutes using ffprobe (supports local paths and HTTP streams)."""
    if not target or not shutil.which("ffprobe"):
        return 0
    cmd = [
        "ffprobe",
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        target,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if proc.returncode != 0 or not proc.stdout:
            return 0
        info = json.loads(proc.stdout)
        dur_sec = float((info.get("format") or {}).get("duration") or 0)
        if dur_sec > 0:
            return max(1, int(round(dur_sec / 60.0)))
    except Exception:
        pass
    return 0


def _strip_jav_code_prefix(title: str, code_id: str) -> str:
    """Drop a leading JAV code from a provider title; the code is shown as a chip."""
    text = str(title or "").strip()
    code = str(code_id or "").strip()
    if not text or not code:
        return text
    match = re.match(
        rf"(?i)^\s*{re.escape(code)}\s*[-–—:._]*\s*(.+)$",
        text,
    )
    if match and match.group(1).strip():
        return match.group(1).strip()
    return text


def _fetch_tpdb_jav_metadata(
    code_id: str,
    tpdb_api_key: str,
    item: Optional[Dict[str, Any]] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Search ThePornDB's dedicated /jav endpoint using its documented parse query."""
    if not tpdb_api_key:
        if diagnostics is not None:
            diagnostics.append({"provider": "theporndb_jav", "status": "skipped", "reason": "TPDB API key is not configured."})
        return None

    item = item or {}
    headers = {"Authorization": f"Bearer {tpdb_api_key.strip()}", "Accept": "application/json"}
    filename = item.get("file_name") or ""
    parent = item.get("parent_name") or ""

    # Site is extracted only from known site tokens; do not send arbitrary folder names
    # as a TPDB site identifier.
    site_aliases = ("caribbeancom", "1pondo", "10musume", "heyzo", "pacopacomama", "muramura", "gachip")
    folded_parent = _ascii_fold(parent).casefold()
    site = next((x for x in site_aliases if x in folded_parent), None)

    # Build the title part separately. clean_search_title intentionally cuts at a
    # standalone year, which is useful for movies but would discard a JAV title when
    # the date appears before it in a Caribbeancom folder name.
    title_hint = parent if parent else os.path.splitext(filename)[0]
    title_hint = re.sub(rf"(?i)\b{re.escape(code_id)}\b", " ", title_hint)
    if site:
        title_hint = re.sub(rf"(?i)\b{re.escape(site)}\b", " ", title_hint)
    title_hint = re.sub(r"(?<!\d)(?:19|20)\d{2}[- ._]\d{1,2}[- ._]\d{1,2}(?!\d)", " ", title_hint)
    title_hint = re.sub(r"(?<!\d)\d{1,2}[ ._-]+\d{1,2}[ ._-]+(?:19|20)\d{2}(?!\d)", " ", title_hint)
    title_hint = re.sub(r"(?i)\b(?:JAV|UNCENSORED|UNEDITED|1080P|720P|2160P|480P|4K|UHD|HDR|HEVC|H264|H265|MP4|MKV)\b.*$", " ", title_hint)
    title_hint = re.sub(r"[._]+", " ", title_hint)
    title_hint = re.sub(r"\s+", " ", title_hint).strip(" -_")

    parse_queries = [code_id]
    date_match = re.search(r"(?<!\d)(\d{6})-(\d{3})(?!\d)", code_id or "")
    release_date = None
    if date_match:
        mmddyy = date_match.group(1)
        month, day, yy = int(mmddyy[:2]), int(mmddyy[2:4]), int(mmddyy[4:6])
        year = 2000 + yy if yy <= 79 else 1900 + yy
        if 1 <= month <= 12 and 1 <= day <= 31:
            release_date = f"{year:04d}-{month:02d}-{day:02d}"
    if site and title_hint:
        parse_parts = [site]
        if release_date:
            parse_parts.append(release_date)
        parse_parts.append(title_hint)
        parse_queries.append(".".join(parse_parts))

    seen = set()
    for parse_query in parse_queries:
        if parse_query in seen:
            continue
        seen.add(parse_query)
        try:
            resp = _tpdb_rate_gate.get(
                "https://api.theporndb.net/jav", diagnostics if diagnostics is not None else [], "theporndb_jav",
                params={"parse": parse_query, "limit": 10}, headers=headers, timeout=12,
            )
            if resp is None:
                return None
            if resp.status_code != 200:
                if diagnostics is not None:
                    diagnostics.append({"provider": "theporndb_jav", "status": "http_error", "http_status": resp.status_code})
                continue
            payload = resp.json() or {}
            rows = payload.get("data") or []
            if isinstance(rows, dict):
                rows = [rows]
            if not rows:
                if diagnostics is not None:
                    diagnostics.append({"provider": "theporndb_jav", "status": "no_results", "query": parse_query})
                continue

            def row_score(row: Dict[str, Any]) -> float:
                labels = " ".join(str(row.get(k) or "") for k in ("title", "sku", "external_id", "slug"))
                score = _title_similarity(code_id, labels)
                if code_id.casefold() in labels.casefold():
                    score += 0.5
                if title_hint:
                    score = max(score, _title_similarity(title_hint, row.get("title") or ""))
                return score

            match = max(rows, key=row_score)
            match_score = row_score(match)
            if match_score < 0.35 and len(rows) > 1:
                if diagnostics is not None:
                    diagnostics.append({"provider": "theporndb_jav", "status": "low_confidence", "query": parse_query})
                continue

            detail = match
            identifier = match.get("_id") or match.get("id") or match.get("uuid") or match.get("slug")
            if identifier and not (match.get("poster") or match.get("image")):
                detail_resp = _tpdb_rate_gate.get(
                    f"https://api.theporndb.net/jav/{quote_plus(str(identifier))}",
                    diagnostics if diagnostics is not None else [], "theporndb_jav", headers=headers, timeout=10,
                )
                if detail_resp is not None and detail_resp.status_code == 200:
                    detail_payload = detail_resp.json() or {}
                    detail = detail_payload.get("data") or detail

            site_data = detail.get("site") or {}
            if isinstance(site_data, str):
                site_name = site_data
            else:
                site_name = site_data.get("name")
            background = detail.get("background") or {}
            poster = detail.get("poster") or detail.get("image") or background.get("large") or background.get("medium")
            performers = [x.get("name") for x in (detail.get("performers") or []) if isinstance(x, dict) and x.get("name")]
            tags = [x.get("name") for x in (detail.get("tags") or []) if isinstance(x, dict) and x.get("name")]
            rel_date = detail.get("date")
            raw_title = detail.get("title") or title_hint or code_id
            title = _strip_jav_code_prefix(raw_title, code_id)
            original_title = raw_title if raw_title.strip().casefold() != title.strip().casefold() else ""
            if diagnostics is not None:
                diagnostics.append({"provider": "theporndb_jav", "status": "matched", "query": parse_query,
                                    "matched_title": title, "poster_available": bool(poster)})
            return {
                "code_id": code_id,
                "title": title,
                "series_title": title,
                "original_title": original_title,
                "year": _extract_year(rel_date or ""),
                "release_date": rel_date,
                "runtime": int((detail.get("duration") or 0) // 60) if detail.get("duration") else 0,
                "studio": site_name,
                "plot": detail.get("description") or "",
                "content_category": "jav",
                "is_adult": 1,
                "has_metadata": 1,
                "metadata_source": "theporndb_jav",
                "poster_url": poster,
                "actresses": performers,
                "genres": tags or ["JAV"],
                "rating": float(detail.get("rating") or 0.0),
                "_lookup": {"provider": "theporndb_jav", "status": "metadata_found", "query": parse_query,
                            "matched_title": title},
            }
        except Exception as exc:
            if diagnostics is not None:
                diagnostics.append({"provider": "theporndb_jav", "status": "request_error", "error": type(exc).__name__})
    return None


def _fetch_jav_metadata(
    code_id: str,
    tpdb_api_key: str = "",
    item: Optional[Dict[str, Any]] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
    stashdb_api_key: str = "",
) -> Dict[str, Any]:
    diagnostics = diagnostics if diagnostics is not None else []
    code_upper = code_id.upper().strip()
    code_slug = code_upper.lower()

    def _normalize_javword(meta: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not isinstance(meta, dict):
            return meta
        raw_title = str(meta.get("title") or "").strip()
        title = _strip_jav_code_prefix(raw_title, code_upper)
        normalized = dict(meta)
        normalized["title"] = title or code_upper
        normalized["series_title"] = (
            _strip_jav_code_prefix(str(meta.get("series_title") or title), code_upper)
            or normalized["title"]
        )
        raw_original = str(meta.get("original_title") or "").strip()
        original = raw_original or raw_title
        normalized["original_title"] = (
            original if original.casefold() != normalized["title"].casefold() else ""
        )
        return normalized

    # 0. Local-first JavWord catalog (/en/v/<CODE_ID> cached in jav_local_catalog)
    try:
        import javword_catalog_service as jw_cat

        local_jw = jw_cat.get_local_jav_metadata(code_upper)
        if local_jw and local_jw.get("poster_url"):
            local_jw = _normalize_javword(local_jw)
            if diagnostics is not None:
                diagnostics.append({"provider": "javword_local", "status": "matched", "matched_title": local_jw.get("title"), "poster_available": True})
            return local_jw
        live_jw = local_jw or jw_cat.fetch_and_cache_javword_movie(code_upper)
        if live_jw and live_jw.get("poster_url"):
            live_jw = _normalize_javword(live_jw)
            if diagnostics is not None:
                diagnostics.append({"provider": "javword", "status": "matched", "matched_title": live_jw.get("title"), "poster_available": True})
            return live_jw
    except Exception as exc:
        if diagnostics is not None:
            diagnostics.append({"provider": "javword", "status": "request_error", "error": type(exc).__name__})

    try:
        jdb_url = f"https://www.javdatabase.com/movies/{quote_plus(code_slug)}/"
        resp = HTTP_SESSION.get(jdb_url, timeout=10)
        if diagnostics is not None:
            diagnostics.append({"provider": "javdatabase", "status": "http_response", "http_status": resp.status_code})
        if resp.status_code == 200 and code_upper in resp.text.upper():
            soup = BeautifulSoup(resp.text, "html.parser")
            h1 = soup.select_one("h1.entry-title, h1")
            raw_title = h1.get_text(strip=True) if h1 else code_upper
            title = _strip_jav_code_prefix(raw_title, code_upper)

            poster_url = None
            og_img = soup.select_one('meta[property="og:image"]')
            if og_img and og_img.get("content"):
                poster_url = og_img["content"].strip()
            if not poster_url:
                img_el = soup.select_one(".movie-poster img, .entry-content img")
                if img_el and img_el.get("src"):
                    poster_url = img_el["src"].strip()

            actresses = list(
                dict.fromkeys(
                    a.get_text(strip=True)
                    for a in soup.select('a[href*="/idols/"]')
                    if a.get_text(strip=True)
                )
            )
            genres = list(
                dict.fromkeys(
                    a.get_text(strip=True)
                    for a in soup.select('a[href*="/genres/"]')
                    if a.get_text(strip=True)
                )
            )
            studio_el = soup.select_one('a[href*="/studios/"]')
            studio = studio_el.get_text(strip=True) if studio_el else None

            page_text = soup.get_text(" ", strip=True)
            rel_date = None
            m_date = re.search(r"Release Date:\s*(\d{4}-\d{2}-\d{2})", page_text)
            if m_date:
                rel_date = m_date.group(1)

            runtime = 0
            m_rt = re.search(r"Runtime:\s*(\d+)\s*min", page_text, re.IGNORECASE)
            if m_rt:
                runtime = int(m_rt.group(1))

            jdb_meta = {
                "code_id": code_upper,
                "title": title,
                "series_title": title,
                "original_title": (
                    raw_title if raw_title.strip().casefold() != title.strip().casefold() else ""
                ),
                "year": _extract_year(rel_date or ""),
                "release_date": rel_date,
                "runtime": runtime,
                "studio": studio,
                "plot": f"JAV Release {code_upper}" + (f" starring {', '.join(actresses)}" if actresses else ""),
                "content_category": "jav",
                "is_adult": 1,
                "has_metadata": 1,
                "metadata_source": "javdatabase",
                "poster_url": poster_url,
                "actresses": actresses,
                "genres": genres or ["JAV"],
                "rating": 0.0,
                "_lookup": {"provider": "javdatabase", "status": "metadata_found", "poster_available": bool(poster_url)},
            }
            if poster_url:
                if diagnostics is not None:
                    diagnostics.append({"provider": "javdatabase", "status": "matched", "matched_title": title, "poster_available": True})
                return jdb_meta
            if diagnostics is not None:
                diagnostics.append({"provider": "javdatabase", "status": "matched_no_poster", "matched_title": title})
            # JavDatabase page exists but has no cover; try the StashDB exact-code
            # fallback, then ThePornDB, before accepting the poster-less record.
            stash_meta = (
                _fetch_stashdb_jav_metadata(code_upper, stashdb_api_key, diagnostics=diagnostics)
                if stashdb_api_key else None
            )
            if stash_meta and stash_meta.get("poster_url"):
                return stash_meta
            tpdb_meta = _fetch_tpdb_jav_metadata(code_upper, tpdb_api_key, item=item, diagnostics=diagnostics)
            if tpdb_meta and tpdb_meta.get("poster_url"):
                return tpdb_meta
            return stash_meta or tpdb_meta or jdb_meta
    except Exception as exc:
        if diagnostics is not None:
            diagnostics.append({"provider": "javdatabase", "status": "request_error", "error": type(exc).__name__})

    stash_meta = (
        _fetch_stashdb_jav_metadata(code_upper, stashdb_api_key, diagnostics=diagnostics)
        if stashdb_api_key else None
    )
    if stash_meta and stash_meta.get("poster_url"):
        return stash_meta
    tpdb_meta = _fetch_tpdb_jav_metadata(code_upper, tpdb_api_key, item=item, diagnostics=diagnostics)
    if tpdb_meta:
        return tpdb_meta
    if stash_meta:
        return stash_meta
    unavailable = any(
        d.get("provider") in ("theporndb_jav", "stashdb")
        and d.get("status") in ("rate_limited", "http_error", "request_error")
        for d in diagnostics
    )
    attempted_providers = ["javdatabase"]
    if stashdb_api_key:
        attempted_providers.append("stashdb")
    if tpdb_api_key:
        attempted_providers.append("theporndb_jav")
    return {
        "code_id": code_upper,
        "title": code_upper,
        "series_title": code_upper,
        "content_category": "jav",
        "is_adult": 1,
        "has_metadata": 0,
        "metadata_source": "jav_code_parser",
        "genres": ["JAV"],
        "_lookup": {"provider": "+".join(attempted_providers),
                    "status": "provider_unavailable" if unavailable else "not_found",
                    "message": "A JAV metadata provider could not complete the search." if unavailable else
                               "No matching JAV metadata record was returned by configured providers."},
    }


def _fetch_tpdb_graphql_metadata(
    query_text: str,
    tpdb_api_key: str,
    studio_hint: Optional[str] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Search ThePornDB through its stash-box GraphQL ``searchScene`` query.

    The GraphQL index returns scene, studio, cover, tags, performers and
    duration in one request and matches studio-qualified titles better than the
    REST ``q`` search. It is tried first; the REST endpoints stay the fallback.
    The shared ``_tpdb_rate_gate`` circuit is reused so both transports can
    never double-burst the provider.
    """
    diag = diagnostics if diagnostics is not None else []
    clean_q = clean_search_title(query_text)
    if not tpdb_api_key or not clean_q:
        return None
    headers = {
        "Authorization": None,
        "ApiKey": tpdb_api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    headers = {k: v for k, v in headers.items() if v is not None}
    body = {
        "query": (
            "query($term: String!, $limit: Int) { searchScene(term: $term, limit: $limit) { "
            "id title details date release_date duration "
            "studio { name } tags { name } images { url } "
            "performers { performer { name } } } }"
        ),
        "variables": {"term": clean_q, "limit": 5},
    }
    try:
        resp = _tpdb_rate_gate.post(
            "https://theporndb.net/graphql", diag, "theporndb",
            json=body, headers=headers, timeout=12,
        )
        if resp is None:
            return None
        if resp.status_code != 200:
            diag.append({
                "provider": "theporndb", "endpoint": "graphql",
                "status": "http_error", "http_status": int(resp.status_code),
            })
            return None
        payload = resp.json() if hasattr(resp, "json") else json.loads(resp.text)
        if isinstance(payload, dict) and payload.get("errors"):
            diag.append({
                "provider": "theporndb", "endpoint": "graphql",
                "status": "graphql_error",
                "error": str(payload["errors"][0].get("message") or "")[:120],
            })
            return None
        rows = ((payload or {}).get("data") or {}).get("searchScene") or []
        rows = [row for row in rows if isinstance(row, dict)]
        if not rows:
            diag.append({"provider": "theporndb", "endpoint": "graphql", "status": "no_results"})
            return None

        def _row_score(row: Dict[str, Any]) -> float:
            row_title = str(row.get("title") or "")
            score = _title_similarity(clean_q, row_title)
            studio_obj = row.get("studio") if isinstance(row.get("studio"), dict) else {}
            studio_name = str(studio_obj.get("name") or "")
            if studio_hint and studio_name:
                score = max(
                    score,
                    _title_similarity(f"{studio_hint} {clean_q}", f"{studio_name} {row_title}"),
                )
            return score

        best = max(rows, key=_row_score)
        match_score = _row_score(best)
        if match_score < 0.35:
            diag.append({
                "provider": "theporndb", "endpoint": "graphql",
                "status": "low_confidence", "match_score": round(match_score, 3),
            })
            return None
        studio_obj = best.get("studio") if isinstance(best.get("studio"), dict) else {}
        site = studio_obj.get("name") or studio_hint
        performers = [
            (p.get("performer") or {}).get("name")
            for p in (best.get("performers") or [])
            if isinstance(p, dict) and (p.get("performer") or {}).get("name")
        ]
        tags = [t.get("name") for t in (best.get("tags") or []) if isinstance(t, dict) and t.get("name")]
        images = [
            img.get("url") for img in (best.get("images") or [])
            if isinstance(img, dict) and img.get("url")
        ]
        rel_date = best.get("release_date") or best.get("date")
        duration_sec = int(best.get("duration") or 0)
        t_val = best.get("title") or clean_q
        diag.append({
            "provider": "theporndb", "endpoint": "graphql",
            "status": "matched", "match_score": round(match_score, 3),
        })
        return {
            "title": t_val,
            "series_title": t_val,
            # ThePornDB has no separate original title; never duplicate the scene title.
            "original_title": "",
            "year": _extract_year(rel_date or ""),
            "release_date": rel_date,
            "runtime": max(0, round(duration_sec / 60)) if duration_sec else 0,
            "studio": site,
            "plot": best.get("details") or "",
            "content_category": "english_adult",
            "is_adult": 1,
            "has_metadata": 1,
            "metadata_source": "theporndb",
            "poster_url": images[0] if images else None,
            "actresses": performers,
            "genres": tags[:15] or ["Adult"],
            "_lookup": {
                "provider": "theporndb",
                "status": "metadata_found",
                "diagnostics": diag,
            },
        }
    except Exception as exc:
        diag.append({
            "provider": "theporndb", "endpoint": "graphql",
            "status": "request_error", "error": type(exc).__name__,
        })
        return None


def _fetch_stashdb_metadata(
    query_text: str,
    stashdb_api_key: str,
    studio_hint: Optional[str] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Query StashDB (canonical stash-box GraphQL) for an English Adult scene.

    Primary English Adult provider since the Product Owner decision 2027-01-01,
    with ThePornDB as fallback; never a public mainstream provider
    (AGENTS.md §1.2.3). Uses ``searchScenes`` with the cleaned search title and
    the studio hint as a scoring signal; the shared ``_stashdb_rate_gate``
    circuit keeps a 429 here from turning into a false no-match.
    """
    diag = diagnostics if diagnostics is not None else []
    clean_q = clean_search_title(query_text)
    if not stashdb_api_key:
        diag.append({"provider": "stashdb", "status": "skipped", "reason": "api_key_missing"})
        return None
    if not clean_q:
        diag.append({"provider": "stashdb", "status": "skipped", "reason": "empty_query"})
        return None
    headers = {
        "ApiKey": stashdb_api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    # StashDB's ``queryScenes`` filters ``title`` against scene titles only and
    # its ``parentStudio`` argument expects a studio UUID, so a studio *name*
    # there is a GraphQL error (verified live 2027-01-01). ``searchScenes`` is
    # the full-text route that matches scene titles, studios and performers and
    # is the shape that actually returns data; the studio hint stays a scoring
    # signal instead of a server-side filter.
    body = {
        "query": (
            "query($term: String!) { searchScenes(term: $term, page: 1, per_page: 8) { count scenes { "
            "id title details date release_date duration "
            "studio { name } tags { name } images { url } "
            "performers { performer { name } } } } }"
        ),
        "variables": {"term": clean_q},
    }
    try:
        rows = _stashdb_cached_scenes(clean_q)
        cache_hit = rows is not None
        if not cache_hit:
            resp = _stashdb_rate_gate.post(
                "https://stashdb.org/graphql", diag, "stashdb",
                json=body, headers=headers, timeout=12,
            )
            if resp is None:
                return None
            if resp.status_code != 200:
                diag.append({
                    "provider": "stashdb", "endpoint": "graphql",
                    "status": "http_error", "http_status": int(resp.status_code),
                })
                return None
            payload = resp.json() if hasattr(resp, "json") else json.loads(resp.text)
            if isinstance(payload, dict) and payload.get("errors"):
                diag.append({
                    "provider": "stashdb", "endpoint": "graphql",
                    "status": "graphql_error",
                    "error": str(payload["errors"][0].get("message") or "")[:120],
                })
                return None
            result = ((payload or {}).get("data") or {}).get("searchScenes") or {}
            rows = [row for row in (result.get("scenes") or []) if isinstance(row, dict)]
            _cache_stashdb_scenes(clean_q, rows)
        if not rows:
            diag.append({
                "provider": "stashdb", "endpoint": "graphql", "status": "no_results",
                "cache_hit": cache_hit,
            })
            return None

        def _row_score(row: Dict[str, Any]) -> float:
            row_title = str(row.get("title") or "")
            score = _title_similarity(clean_q, row_title)
            studio_obj = row.get("studio") if isinstance(row.get("studio"), dict) else {}
            studio_name = str(studio_obj.get("name") or "")
            if studio_hint and studio_name:
                score = max(
                    score,
                    _title_similarity(f"{studio_hint} {clean_q}", f"{studio_name} {row_title}"),
                )
            return score

        best = max(rows, key=_row_score)
        match_score = _row_score(best)
        if match_score < 0.35:
            diag.append({
                "provider": "stashdb", "endpoint": "graphql",
                "status": "low_confidence", "match_score": round(match_score, 3),
                "cache_hit": cache_hit,
            })
            return None
        studio_obj = best.get("studio") if isinstance(best.get("studio"), dict) else {}
        site = studio_obj.get("name") or studio_hint
        performers = [
            (p.get("performer") or {}).get("name")
            for p in (best.get("performers") or [])
            if isinstance(p, dict) and (p.get("performer") or {}).get("name")
        ]
        tags = [t.get("name") for t in (best.get("tags") or []) if isinstance(t, dict) and t.get("name")]
        images = [
            img.get("url") for img in (best.get("images") or [])
            if isinstance(img, dict) and img.get("url")
        ]
        rel_date = best.get("release_date") or best.get("date")
        duration_sec = int(best.get("duration") or 0)
        t_val = best.get("title") or clean_q
        diag.append({
            "provider": "stashdb", "endpoint": "graphql",
            "status": "matched", "match_score": round(match_score, 3),
            "cache_hit": cache_hit,
        })
        return {
            "title": t_val,
            "series_title": t_val,
            # StashDB has no separate original title; never duplicate the scene title.
            "original_title": "",
            "year": _extract_year(rel_date or ""),
            "release_date": rel_date,
            "runtime": max(0, round(duration_sec / 60)) if duration_sec else 0,
            "studio": site,
            "plot": best.get("details") or "",
            "content_category": "english_adult",
            "is_adult": 1,
            "has_metadata": 1,
            "metadata_source": "stashdb",
            "poster_url": images[0] if images else None,
            "actresses": performers,
            "genres": tags[:15] or ["Adult"],
            "_lookup": {
                "provider": "stashdb",
                "status": "metadata_found",
                "diagnostics": diag,
            },
        }
    except Exception as exc:
        diag.append({
            "provider": "stashdb", "endpoint": "graphql",
            "status": "request_error", "error": type(exc).__name__,
        })
        return None


def _jav_code_in_title(code_id: str, title: str) -> bool:
    """True only when the full JAV code appears as a token in a scene title.

    StashDB full-text search returns scenes sharing only the numeric suffix
    (MIMK-267 -> MIRD-267), so a similarity score alone would file the wrong
    scene. Require every code part in order with optional separators.
    """
    code = str(code_id or "").strip().upper()
    if not code or not title:
        return False
    parts = [re.escape(part) for part in re.split(r"[^A-Z0-9]+", code) if part]
    if not parts:
        return False
    pattern = r"(?<![A-Z0-9])" + r"[\s._-]*".join(parts) + r"(?![A-Z0-9])"
    return re.search(pattern, _ascii_fold(str(title)).upper()) is not None


def _fetch_stashdb_jav_metadata(
    code_id: str,
    stashdb_api_key: str,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Query StashDB for a JAV scene whose title contains the exact code.

    JAV fallback after the local JavWord/JavDatabase ladder (Product Owner
    decision 2027-01-01), never a public mainstream provider. StashDB has no JAV
    code field, so only candidates whose title carries the exact code token are
    accepted; fuzzy number-only neighbours stay ``low_confidence`` instead of
    filing the wrong scene. The shared ``_stashdb_rate_gate`` circuit keeps a
    429 here from turning into a false no-match.
    """
    diag = diagnostics if diagnostics is not None else []
    code_upper = str(code_id or "").strip().upper()
    if not stashdb_api_key:
        diag.append({"provider": "stashdb", "status": "skipped", "reason": "api_key_missing"})
        return None
    if not code_upper:
        diag.append({"provider": "stashdb", "status": "skipped", "reason": "empty_query"})
        return None
    headers = {
        "ApiKey": stashdb_api_key.strip(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body = {
        "query": (
            "query($term: String!) { searchScenes(term: $term, page: 1, per_page: 8) { count scenes { "
            "id title details date release_date duration "
            "studio { name } tags { name } images { url } "
            "performers { performer { name } } } } }"
        ),
        "variables": {"term": code_upper},
    }
    try:
        resp = _stashdb_rate_gate.post(
            "https://stashdb.org/graphql", diag, "stashdb",
            json=body, headers=headers, timeout=12,
        )
        if resp is None:
            return None
        if resp.status_code != 200:
            diag.append({
                "provider": "stashdb", "endpoint": "graphql",
                "status": "http_error", "http_status": int(resp.status_code),
            })
            return None
        payload = resp.json() if hasattr(resp, "json") else json.loads(resp.text)
        if isinstance(payload, dict) and payload.get("errors"):
            diag.append({
                "provider": "stashdb", "endpoint": "graphql",
                "status": "graphql_error",
                "error": str(payload["errors"][0].get("message") or "")[:120],
            })
            return None
        result = ((payload or {}).get("data") or {}).get("searchScenes") or {}
        rows = [row for row in (result.get("scenes") or []) if isinstance(row, dict)]
        if not rows:
            diag.append({"provider": "stashdb", "endpoint": "graphql", "status": "no_results"})
            return None

        exact = [
            row for row in rows
            if _jav_code_in_title(code_upper, str(row.get("title") or ""))
        ]
        if not exact:
            best_score = max(
                _title_similarity(code_upper, str(row.get("title") or ""))
                for row in rows
            )
            diag.append({
                "provider": "stashdb", "endpoint": "graphql", "scope": "jav",
                "status": "low_confidence", "match_score": round(best_score, 3),
            })
            return None

        def _row_score(row: Dict[str, Any]) -> float:
            score = _title_similarity(code_upper, str(row.get("title") or ""))
            if any(isinstance(img, dict) and img.get("url") for img in (row.get("images") or [])):
                score += 0.05
            return score

        best = max(exact, key=_row_score)
        studio_obj = best.get("studio") if isinstance(best.get("studio"), dict) else {}
        raw_title = str(best.get("title") or "").strip() or code_upper
        title = _strip_jav_code_prefix(raw_title, code_upper) or code_upper
        original_title = raw_title if raw_title.strip().casefold() != title.strip().casefold() else ""
        performers = [
            (p.get("performer") or {}).get("name")
            for p in (best.get("performers") or [])
            if isinstance(p, dict) and (p.get("performer") or {}).get("name")
        ]
        tags = [t.get("name") for t in (best.get("tags") or []) if isinstance(t, dict) and t.get("name")]
        images = [
            img.get("url") for img in (best.get("images") or [])
            if isinstance(img, dict) and img.get("url")
        ]
        rel_date = best.get("release_date") or best.get("date")
        duration_sec = int(best.get("duration") or 0)
        match_score = _row_score(best)
        diag.append({
            "provider": "stashdb", "endpoint": "graphql", "scope": "jav",
            "status": "matched", "match_score": round(match_score, 3),
        })
        return {
            "code_id": code_upper,
            "title": title,
            "series_title": title,
            "original_title": original_title,
            "year": _extract_year(rel_date or ""),
            "release_date": rel_date,
            "runtime": max(0, round(duration_sec / 60)) if duration_sec else 0,
            "studio": studio_obj.get("name"),
            "plot": best.get("details") or "",
            "content_category": "jav",
            "is_adult": 1,
            "has_metadata": 1,
            "metadata_source": "stashdb",
            "poster_url": images[0] if images else None,
            "actresses": performers,
            "genres": tags[:15] or ["JAV"],
            "_lookup": {
                "provider": "stashdb",
                "status": "metadata_found",
                "diagnostics": diag,
            },
        }
    except Exception as exc:
        diag.append({
            "provider": "stashdb", "endpoint": "graphql",
            "status": "request_error", "error": type(exc).__name__,
        })
        return None


def _fetch_tpdb_metadata(
    query_text: str,
    tpdb_api_key: str,
    studio_hint: Optional[str] = None,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    diag = diagnostics if diagnostics is not None else []
    clean_q = clean_search_title(query_text)
    if not tpdb_api_key:
        diag.append({"provider": "theporndb", "status": "skipped", "reason": "api_key_missing"})
        return None
    if not clean_q:
        diag.append({"provider": "theporndb", "status": "skipped", "reason": "empty_query"})
        return None

    headers = {
        "Authorization": f"Bearer {tpdb_api_key.strip()}",
        "Accept": "application/json",
    }
    # GraphQL searchScene first: one request returns studio/cover/tags/performers
    # and matches studio-qualified titles better. REST stays the fallback so an
    # empty or throttled GraphQL answer never loses the older lookup path.
    graphql_meta = _fetch_tpdb_graphql_metadata(
        clean_q, tpdb_api_key, studio_hint=studio_hint, diagnostics=diag,
    )
    if graphql_meta:
        return graphql_meta
    search_queries = [f"{studio_hint} {clean_q}".strip(), clean_q] if studio_hint else [clean_q]

    for sq in search_queries:
        for endpoint in ("scenes", "movies"):
            try:
                resp = _tpdb_rate_gate.get(
                    f"https://api.theporndb.net/{endpoint}", diag, "theporndb",
                    params={"q": sq, "per_page": 3}, headers=headers, timeout=10,
                )
                if resp is None:
                    return None
                if resp.status_code != 200:
                    diag.append({
                        "provider": "theporndb",
                        "endpoint": endpoint,
                        "status": "http_error",
                        "http_status": int(resp.status_code),
                    })
                    continue
                data = resp.json().get("data") or []
                if not data:
                    diag.append({"provider": "theporndb", "endpoint": endpoint, "status": "no_results"})
                    continue

                rows = [row for row in data if isinstance(row, dict)]
                if not rows:
                    diag.append({"provider": "theporndb", "endpoint": endpoint, "status": "no_results"})
                    continue

                def _row_score(row: Dict[str, Any]) -> float:
                    row_title = str(row.get("title") or "")
                    score = _title_similarity(clean_q, row_title)
                    site_obj = row.get("site") if isinstance(row.get("site"), dict) else {}
                    site_name = str(site_obj.get("name") or "")
                    if studio_hint and site_name:
                        score = max(
                            score,
                            _title_similarity(f"{studio_hint} {clean_q}", f"{site_name} {row_title}"),
                        )
                    return score

                sc = max(rows, key=_row_score)
                match_score = _row_score(sc)
                if match_score < 0.35:
                    diag.append({
                        "provider": "theporndb",
                        "endpoint": endpoint,
                        "status": "low_confidence",
                        "match_score": round(match_score, 3),
                    })
                    continue
                performers = [p.get("name") for p in (sc.get("performers") or []) if p.get("name")]
                tags = [t.get("name") for t in (sc.get("tags") or []) if t.get("name")]
                site = (sc.get("site") or {}).get("name") or studio_hint
                rel_date = sc.get("date")
                bg = sc.get("background") or {}
                poster = (
                    sc.get("poster")
                    or bg.get("large")
                    or bg.get("full")
                    or bg.get("medium")
                    or sc.get("image")
                )
                t_val = sc.get("title") or clean_q
                diag.append({
                    "provider": "theporndb",
                    "endpoint": endpoint,
                    "status": "matched",
                    "match_score": round(match_score, 3),
                })
                return {
                    "title": t_val,
                    "series_title": t_val,
                    # ThePornDB has no separate original title; never duplicate the scene title.
                    "original_title": "",
                    "year": _extract_year(rel_date or ""),
                    "release_date": rel_date,
                    "runtime": int((sc.get("duration") or 0) // 60) if sc.get("duration") else 0,
                    "studio": site,
                    "plot": sc.get("description") or "",
                    "content_category": "english_adult",
                    "is_adult": 1,
                    "has_metadata": 1,
                    "metadata_source": "theporndb",
                    "poster_url": poster,
                    "actresses": performers,
                    "genres": tags[:15] or ["Adult"],
                    "rating": float(sc.get("rating") or 0.0),
                    "_lookup": {
                        "provider": "theporndb",
                        "status": "metadata_found",
                        "diagnostics": diag,
                    },
                }
            except Exception as exc:
                diag.append({
                    "provider": "theporndb",
                    "endpoint": endpoint,
                    "status": "request_error",
                    "error": type(exc).__name__,
                })
                continue
    return None


def _ascii_fold(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in value if not unicodedata.combining(ch))


# Trailing release flags that never belong to a title. They survive
# clean_search_title() because that helper splits on technical tags, so a name
# like "Apocalypse Z New World (2026) HQ HDRip" keeps the "HQ" suffix and TMDb
# then returns zero results for the whole query.
_RELEASE_NOISE_TAIL_TOKENS = {
    "hq", "hd", "sd", "retail", "dksubs", "dubbed", "subbed",
    "sub", "subs", "multi", "proper", "repack", "extended", "unrated",
    "remux", "nf", "yify", "yts",
    # Source/quality/codec labels that can survive in a stored normalized title.
    "hdtc", "hdrip", "webrip", "web-dl", "webdl", "bluray", "blu-ray",
    "dvdrip", "hdtv", "bdrip", "brrip", "x264", "x265", "h264", "h265",
    "hevc", "avc", "10bit", "8bit", "aac", "ac3", "dts",
}
# Audio/subtitle language labels often trail a release name ("Barfi Hindi").
# They are trimmed only from the end and only as an extra fallback candidate.
_LANGUAGE_TAIL_TOKENS = {
    "hindi", "indonesia", "indo", "melayu", "malay", "tamil", "telugu",
    "kannada", "malayalam", "english", "japanese", "korean", "spanish",
    "italian", "french", "german", "russian", "portuguese", "dutch",
    "arabic", "thai", "vietnamese", "filipino",
}


def _is_release_tail_noise(token: str, year: Optional[int] = None) -> bool:
    if token in _RELEASE_NOISE_TAIL_TOKENS or token in _LANGUAGE_TAIL_TOKENS:
        return True
    if re.fullmatch(r"\d{3,4}p", token):
        return True
    if year and re.fullmatch(r"\d{4}", token) and int(token) == int(year):
        return True
    return False


def _trim_release_tail(
    title: str, max_steps: int = 4, year: Optional[int] = None
) -> List[str]:
    """Return progressively shorter variants of a noisy release title.

    Only trailing, well-known release noise is removed; the original title is
    never mutated. Callers keep the untouched title as the first candidate, so
    these variants merely widen the provider search instead of replacing it.
    A trailing four-digit token is treated as release noise only when it equals
    the known release year, so a year that belongs to the title stays intact.
    """
    current = re.sub(r"\s+", " ", title or "").strip(" :.-_")
    variants: List[str] = []
    trailer = re.search(
        r"(?i)\s*[-–—:]?\s*\b(?:subtitle|sub)\s+(?:indonesia|indo|melayu|english)\b.*$",
        current,
    )
    if trailer and trailer.start() > 0:
        current = current[: trailer.start()].strip(" -–—:,")
        if current:
            variants.append(current)
    for _ in range(max_steps):
        parts = current.split()
        if len(parts) < 2:
            break
        tail = parts[-1].strip("()[]{}.,:;-_").casefold()
        if not _is_release_tail_noise(tail, year):
            break
        current = " ".join(parts[:-1]).strip(" -_")
        if len(current) < 3:
            break
        variants.append(current)
    return variants


def _build_tmdb_search_candidates(title_query: str, year: Optional[int] = None) -> List[str]:
    """Create conservative title variants for TMDb without broad fuzzy guessing."""
    clean = clean_search_title(title_query)
    clean = re.sub(r"\s+", " ", clean).strip()
    candidates: List[str] = []

    def add(value: str) -> None:
        value = re.sub(r"\s+", " ", value or "").strip(" :.-_")
        if value and value.casefold() not in {x.casefold() for x in candidates}:
            candidates.append(value)

    folded = _ascii_fold(clean).casefold()
    compact = re.sub(r"[^a-z0-9]+", " ", folded).strip()

    # Known localized/release-name alias present in the user's Spider-Man sample.
    # The Czech phrase "Zbrusu nový den" is the localized title for Brand New Day.
    if "spider man" in compact and ("zbrusu novy den" in compact or "brand new day" in compact):
        add("Spider-Man: Brand New Day")

    # A release name such as "Spider-Man 9 Zbrusu nový den" often carries a
    # local sequel index. Keep the franchise-only query as a secondary candidate.
    spider_franchise = re.match(r"^(Spider[ -]?Man)\s+\d{1,2}(?:\s|$)", clean, re.IGNORECASE)
    if spider_franchise:
        if year == 2026 or year is None:
            add("Spider-Man: Brand New Day")
        add("Spider-Man")

    sequel = re.match(r"^(.*\b[a-z][a-z0-9-]{2,})\s+(\d{1,2})$", clean, re.IGNORECASE)
    if sequel:
        franchise = sequel.group(1).strip()
        if "spider" in franchise.casefold() and (year == 2026 or year is None):
            add("Spider-Man: Brand New Day")
        add(franchise)

    add(clean)

    # Release-noise variants ("... HQ", "... RETAIL DKSUBS", "... Hindi") and
    # titles carrying a "Subtitle Indonesia" blurb. These run after the exact
    # title so a clean match always wins first.
    for variant in _trim_release_tail(clean, year=year):
        add(variant)

    # Remove a trailing standalone sequel index for a fallback query. The year
    # filter is retained by the caller to avoid matching an older franchise film.
    if sequel:
        add(sequel.group(1))

    return candidates[:6]


def _tmdb_cast(credits: Dict[str, Any], limit: int = 8) -> List[Dict[str, Any]]:
    """Return top-billed cast rows with a public TMDb profile photo when available."""
    rows = []
    for row in ((credits or {}).get("cast") or [])[:limit]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        profile_path = str(row.get("profile_path") or "").strip()
        rows.append({
            "name": name[:120],
            "character": str(row.get("character") or "").strip()[:120],
            "profile_url": f"https://image.tmdb.org/t/p/w185{profile_path}" if profile_path else "",
        })
    return rows


def _tmdb_age_rating(detail: Dict[str, Any], endpoint: str) -> Optional[str]:
    """Return a display certification (e.g. ``R``, ``PG-13``, ``TV-MA``).

    TMDb stores movie certifications under ``release_dates`` and TV ratings
    under ``content_ratings``; both are lists keyed by ``iso_3166_1``. The US
    entry is preferred because it is the most consistently populated, with any
    non-empty entry as fallback.
    """
    if endpoint == "tv":
        results = (detail.get("content_ratings") or {}).get("results") or []
        value_key = "rating"
    else:
        results = (detail.get("release_dates") or {}).get("results") or []
        value_key = "certification"
    entries: List[Tuple[str, str]] = []
    for row in results or []:
        if not isinstance(row, dict):
            continue
        country = str(row.get("iso_3166_1") or "").upper()
        if endpoint == "tv":
            raw = str(row.get(value_key) or "")
        else:
            raw = next(
                (
                    str(rel.get(value_key) or "")
                    for rel in (row.get("release_dates") or [])
                    if isinstance(rel, dict) and str(rel.get(value_key) or "").strip()
                ),
                "",
            )
        raw = raw.strip()
        if raw and country:
            entries.append((country, raw))
    if not entries:
        return None
    for country, value in entries:
        if country == "US":
            return value[:12]
    return entries[0][1][:12]


def _tmdb_trailer(videos: Any) -> Tuple[str, str]:
    """Pick the best YouTube trailer key and title from TMDb ``videos``."""
    best: Optional[Dict[str, Any]] = None
    for want_type in ("Trailer", "Teaser"):
        for row in videos or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("site") or "") != "YouTube" or str(row.get("type") or "") != want_type:
                continue
            key = str(row.get("key") or "").strip()
            if not key:
                continue
            if best is None or (row.get("official") and not best.get("official")):
                best = row
        if best:
            break
    if not best:
        return "", ""
    key = str(best.get("key")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", key):
        return "", ""
    return key, str(best.get("name") or "").strip()[:160]


def _fetch_tmdb_metadata(
    title_query: str,
    tmdb_api_key: str,
    year: Optional[int] = None,
    prefer_tv: bool = False,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
    language: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    if not tmdb_api_key or not title_query:
        if diagnostics is not None:
            diagnostics.append({"provider": "tmdb", "status": "skipped", "reason": "TMDb API key or title is missing."})
        return None

    api_key = tmdb_api_key.strip()
    lang = str(language or "en-US").strip() or "en-US"
    endpoints = ["tv"] if prefer_tv else ["movie", "tv"]
    candidates = _build_tmdb_search_candidates(title_query, year)
    best_match: Optional[Dict[str, Any]] = None
    best_score = -1.0
    best_endpoint = "movie"
    best_query = ""

    for ep in endpoints:
        for query_index, query in enumerate(candidates):
            params: Dict[str, Any] = {
                "api_key": api_key, "query": query, "include_adult": "false", "language": lang,
            }
            year_param = "first_air_date_year" if ep == "tv" else "year"
            if year and ep != "tv":
                params[year_param] = year
            try:
                resp = _tmdb_rate_gate.get(
                    f"https://api.themoviedb.org/3/search/{ep}",
                    diagnostics if diagnostics is not None else [],
                    "tmdb",
                    params=params,
                    timeout=10,
                )
                if resp is None:
                    return None
                if resp.status_code != 200:
                    if diagnostics is not None:
                        diagnostics.append({"provider": "tmdb", "endpoint": ep, "query": query,
                                            "status": "http_error", "http_status": resp.status_code})
                    continue
                results = (resp.json() or {}).get("results") or []
                # If a year-filtered search is empty, retry the same query without
                # year, but rank exact-year results decisively above other releases.
                if not results and year and ep != "tv":
                    retry_params = {
                        "api_key": api_key, "query": query, "include_adult": "false", "language": lang,
                    }
                    resp = _tmdb_rate_gate.get(
                        f"https://api.themoviedb.org/3/search/{ep}",
                        diagnostics if diagnostics is not None else [],
                        "tmdb",
                        params=retry_params,
                        timeout=10,
                    )
                    if resp is None:
                        return None
                    if resp.status_code == 200:
                        results = (resp.json() or {}).get("results") or []
                if diagnostics is not None:
                    diagnostics.append({"provider": "tmdb", "endpoint": ep, "query": query,
                                        "status": "results" if results else "no_results", "result_count": len(results)})
                for cand in results[:10]:
                    c_name = cand.get("name") if ep == "tv" else cand.get("title")
                    c_orig = cand.get("original_name") if ep == "tv" else cand.get("original_title")
                    sim = max(_title_similarity(query, c_name or ""), _title_similarity(query, c_orig or ""))
                    if ep == "tv":
                        sim = max(_series_identity_score(title_query, c_name or ""),
                                  _series_identity_score(title_query, c_orig or ""))
                        if sim < 0.80:
                            continue
                    c_rel = (cand.get("first_air_date") if ep == "tv" else cand.get("release_date")) or ""
                    cand_year = int(c_rel[:4]) if len(c_rel) >= 4 and c_rel[:4].isdigit() else None
                    year_diff = abs(cand_year - int(year)) if (year and cand_year) else None
                    year_match = year_diff == 0
                    near_year_match = year_diff == 1
                    if ep == "tv":
                        pass  # A season's release year is not the show's first-air year.
                    elif year_match:
                        sim += 0.18
                    elif near_year_match:
                        sim += 0.08
                    elif year and query_index > 0:
                        # Broad franchise fallbacks must not drift to a different year.
                        continue
                    elif year_diff is not None and year_diff >= 3:
                        sim -= 0.18
                    if sim > best_score:
                        best_score = sim
                        best_match = cand
                        best_endpoint = ep
                        best_query = query
            except Exception as exc:
                if diagnostics is not None:
                    diagnostics.append({"provider": "tmdb", "endpoint": ep, "query": query,
                                        "status": "request_error", "error": type(exc).__name__})
                continue

    if not best_match or best_score < 0.60:
        return None

    try:
        tmdb_id = int(best_match["id"])
        append = (
            "credits,content_ratings,videos,alternative_titles,translations"
            if best_endpoint == "tv"
            else "credits,release_dates,videos,alternative_titles,translations"
        )
        det_resp = _tmdb_rate_gate.get(
            f"https://api.themoviedb.org/3/{best_endpoint}/{tmdb_id}",
            diagnostics if diagnostics is not None else [],
            "tmdb",
            params={"api_key": api_key, "append_to_response": append, "language": lang},
            timeout=10,
        )
        if det_resp is None:
            return None
        det = det_resp.json() if det_resp.status_code == 200 else best_match
        genres = [
            label
            for label in (
                normalize_genre_label(g.get("name"))
                for g in (det.get("genres") or [])
                if g.get("name")
            )
            if label
        ]
        genre_ids = set(best_match.get("genre_ids") or [g.get("id") for g in (det.get("genres") or [])])
        origin_countries = [c.upper() for c in (det.get("origin_country") or best_match.get("origin_country") or [])]
        orig_lang = (det.get("original_language") or best_match.get("original_language") or "").lower()
        is_animation = 16 in genre_ids or any("animation" in g.lower() for g in genres)
        if is_animation and ("CN" in origin_countries or "TW" in origin_countries or orig_lang == "zh"):
            cat = "donghua"
        elif is_animation and ("JP" in origin_countries or orig_lang == "ja"):
            cat = "anime"
        else:
            cat = "tv_show" if (best_endpoint == "tv" or prefer_tv) else "general_movie"

        rel_date = det.get("first_air_date") if best_endpoint == "tv" else det.get("release_date")
        if best_endpoint == "tv":
            rt_list = det.get("episode_run_time") or []
            runtime = int(rt_list[0]) if rt_list else 45
        else:
            runtime = int(det.get("runtime") or 0)
        companies = [c.get("name") for c in (det.get("production_companies") or []) if c.get("name")]
        director = next((c.get("name") for c in (det.get("credits") or {}).get("crew", []) if c.get("job") == "Director"), None)
        cast_rows = _tmdb_cast(det.get("credits") or {})
        cast = [row["name"] for row in cast_rows]
        age_rating = _tmdb_age_rating(det, best_endpoint)
        trailer_key, trailer_name = _tmdb_trailer((det.get("videos") or {}).get("results") or [])
        poster_path = det.get("poster_path") or best_match.get("poster_path")
        poster_url = f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else None
        resolved_title = (det.get("name") if best_endpoint == "tv" else det.get("title")) or title_query
        resolved_original = det.get("original_name") if best_endpoint == "tv" else det.get("original_title")
        aliases = _tmdb_aliases(det, best_endpoint, resolved_title, resolved_original)
        resolved_year = _extract_year(rel_date or "") or year
        year_aligned = (abs(int(resolved_year) - int(year)) <= 1) if (year and resolved_year) else None
        confidence = "high" if best_score >= 0.90 else ("medium" if best_score >= 0.72 else "low")
        return {
            "title": resolved_title,
            "series_title": resolved_title,
            "original_title": resolved_original,
            "aliases": aliases,
            "year": resolved_year,
            "release_date": rel_date,
            "runtime": runtime,
            "studio": companies[0] if companies else None,
            "director": director,
            "plot": det.get("overview") or "",
            "content_category": cat,
            "tmdb_id": tmdb_id,
            "is_adult": 0,
            "has_metadata": 1,
            "metadata_source": "tmdb",
            "poster_url": poster_url,
            "actresses": cast,
            "genres": genres,
            "cast": cast_rows,
            "age_rating": age_rating,
            "trailer_key": trailer_key or None,
            "trailer_name": trailer_name or None,
            "rating": round(float(det.get("vote_average") or 0.0), 1),
            "_lookup": {
                "provider": "tmdb",
                "status": "metadata_found",
                "query": best_query,
                "matched_title": resolved_title,
                "tmdb_id": tmdb_id,
                "match_score": round(best_score, 3),
                "confidence": confidence,
                "year_aligned": year_aligned,
            },
        }
    except Exception as exc:
        if diagnostics is not None:
            diagnostics.append({"provider": "tmdb", "status": "detail_error", "error": type(exc).__name__})
        return None


def _fetch_anilist_metadata(
    title_query: str,
    force_donghua: bool = False,
    year: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    if not title_query:
        return None

    if force_donghua:
        query = """
        query ($search: String) {
          Media(search: $search, type: ANIME, countryOfOrigin: CN, sort: SEARCH_MATCH) {
            id
            countryOfOrigin
            episodes
            title { romaji english native userPreferred }
            synonyms
            format
            status
            seasonYear
            duration
            description(asHtml: false)
            averageScore
            genres
            studios(isMain: true) { nodes { name } }
            coverImage { extraLarge large }
          }
        }
        """
    else:
        query = """
        query ($search: String) {
          Media(search: $search, type: ANIME, sort: SEARCH_MATCH) {
            id
            countryOfOrigin
            episodes
            title { romaji english native userPreferred }
            synonyms
            format
            status
            seasonYear
            duration
            description(asHtml: false)
            averageScore
            genres
            studios(isMain: true) { nodes { name } }
            coverImage { extraLarge large }
          }
        }
        """

    def _lookup(search_term: str) -> Optional[Dict[str, Any]]:
        try:
            resp = HTTP_SESSION.post(
                "https://graphql.anilist.co",
                json={"query": query, "variables": {"search": search_term}},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=10,
            )
            if resp.status_code == 200:
                media = (resp.json().get("data") or {}).get("Media")
                if media:
                    t_obj = media.get("title") or {}
                    candidates = [
                        t_obj.get("english"), t_obj.get("romaji"), t_obj.get("native"),
                        t_obj.get("userPreferred"),
                    ]
                    sim = max((_title_similarity(title_query, c) for c in candidates if c), default=0.0)
                    season_year = media.get("seasonYear")
                    year_aligned = None
                    if year and season_year:
                        diff = abs(int(season_year) - int(year))
                        year_aligned = diff <= 1
                        if diff == 0:
                            sim += 0.12
                        elif diff == 1:
                            sim += 0.05
                        elif diff >= 3:
                            sim -= 0.12
                    if sim < 0.65:
                        return None

                    origin = (media.get("countryOfOrigin") or "").upper()
                    if origin in ("CN", "TW") or force_donghua:
                        cat = "donghua"
                    elif origin == "JP":
                        cat = "anime"
                    else:
                        return None

                    best_title = (
                        t_obj.get("english") or t_obj.get("romaji")
                        or t_obj.get("userPreferred") or title_query
                    )
                    base_series = re.sub(
                        r"(?i)\s*(?:Season\s*\d+|2nd\s*Season|3rd\s*Season|\d+th\s*Season|Part\s*\d+)\s*$",
                        "",
                        best_title,
                    ).strip() or best_title
                    native_title = t_obj.get("native") or t_obj.get("romaji")
                    alias_values = list(media.get("synonyms") or []) + [
                        t_obj.get("userPreferred"), t_obj.get("romaji"), t_obj.get("english"),
                    ]
                    aliases = _dedupe_text_values(
                        alias_values,
                        exclude=(best_title, native_title),
                        limit=12,
                    )
                    studios = [s.get("name") for s in ((media.get("studios") or {}).get("nodes") or []) if s.get("name")]
                    cover = (media.get("coverImage") or {}).get("extraLarge") or (media.get("coverImage") or {}).get("large")
                    desc = re.sub(r"<[^>]+>", "", media.get("description") or "").strip()
                    score = round((media.get("averageScore") or 0) / 10.0, 1)
                    return {
                        "title": best_title,
                        "series_title": base_series,
                        "original_title": native_title,
                        "aliases": aliases,
                        "anilist_format": media.get("format"),
                        "anilist_status": media.get("status"),
                        "year": media.get("seasonYear"),
                        "runtime": int(media.get("duration") or 24),
                        "studio": studios[0] if studios else None,
                        "plot": desc,
                        "content_category": cat,
                        "anilist_id": int(media["id"]),
                        "is_adult": 0,
                        "has_metadata": 1,
                        "metadata_source": "anilist",
                        "poster_url": cover,
                        "genres": media.get("genres") or [],
                        "rating": score,
                    }
        except Exception:
            return None
        return None

    # Release suffixes ("NF", "Subtitle Indonesia ...") break AniList search the
    # same way they break TMDb, so retry with the trimmed variants.
    search_terms = [title_query]
    for variant in _trim_release_tail(title_query)[:2]:
        if variant.casefold() not in {t.casefold() for t in search_terms}:
            search_terms.append(variant)
    for term in search_terms:
        result = _lookup(term)
        if result:
            return result
    return None


def _fetch_tvmaze_fallback(title_query: str) -> Optional[Dict[str, Any]]:
    if not title_query:
        return None
    try:
        resp = HTTP_SESSION.get("https://api.tvmaze.com/singlesearch/shows", params={"q": title_query}, timeout=8)
        if resp.status_code == 200:
            show = resp.json()
            if _title_similarity(title_query, show.get("name") or "") < 0.68:
                return None
            rel = show.get("premiered")
            net = (show.get("network") or show.get("webChannel") or {}).get("name")
            img = (show.get("image") or {}).get("original") or (show.get("image") or {}).get("medium")
            summary = re.sub(r"<[^>]+>", "", show.get("summary") or "").strip()
            lang = (show.get("language") or "").lower()
            genres = show.get("genres") or []
            cat = "tv_show"
            if "Anime" in genres:
                cat = "donghua" if lang == "chinese" else "anime"
            s_name = show.get("name") or title_query
            return {
                "title": s_name,
                "series_title": s_name,
                # TVmaze has one name only; do not store a duplicate original title.
                "original_title": "",
                "year": _extract_year(rel or ""),
                "release_date": rel,
                "runtime": int(show.get("runtime") or show.get("averageRuntime") or 45),
                "studio": net,
                "plot": summary,
                "content_category": cat,
                "is_adult": 0,
                "has_metadata": 1,
                "metadata_source": "tvmaze",
                "poster_url": img,
                "genres": genres,
                "rating": float((show.get("rating") or {}).get("average") or 0.0),
            }
    except Exception:
        pass
    return None


def search_series_matches(
    series_title: str,
    category: str,
    tmdb_api_key: str = "",
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """Search the provider catalogue for fix-match candidates (never saves)."""
    clean_q = clean_search_title(series_title)
    cat = str(category or "").strip().lower()
    try:
        max_results = max(1, min(int(limit or 5), 10))
    except (TypeError, ValueError):
        max_results = 5
    if not clean_q or cat in ("english_adult", "jav", "indo", "indo_movie"):
        return []

    if cat in ("anime", "donghua"):
        gql = """
        query ($search: String, $perPage: Int) {
          Page(page: 1, perPage: $perPage) {
            media(search: $search, type: ANIME, sort: SEARCH_MATCH) {
              id
              episodes
              format
              seasonYear
              countryOfOrigin
              title { english romaji native }
              coverImage { large }
            }
          }
        }
        """
        try:
            resp = HTTP_SESSION.post(
                "https://graphql.anilist.co",
                json={"query": gql, "variables": {"search": clean_q, "perPage": max_results * 2}},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=10,
            )
            if resp.status_code != 200:
                return []
            rows = (((resp.json().get("data") or {}).get("Page") or {}).get("media") or [])
        except Exception:
            return []
        matches: List[Dict[str, Any]] = []
        for media in rows:
            title_obj = media.get("title") or {}
            display = title_obj.get("english") or title_obj.get("romaji") or title_obj.get("native") or ""
            if not display or not media.get("id"):
                continue
            similarity = max(
                (_title_similarity(clean_q, candidate) for candidate in title_obj.values() if candidate),
                default=0.0,
            )
            if similarity < 0.45:
                continue
            origin = str(media.get("countryOfOrigin") or "").upper()
            item_category = "donghua" if origin in ("CN", "TW") else "anime"
            matches.append({
                "provider": "anilist",
                "provider_id": str(media["id"]),
                "title": display,
                "original_title": title_obj.get("native") or title_obj.get("romaji") or "",
                "year": media.get("seasonYear"),
                "episodes": int(media.get("episodes") or 0),
                "format": media.get("format") or "",
                "category": item_category,
                "poster_url": ((media.get("coverImage") or {}).get("large") or ""),
                "score": round(float(similarity), 3),
            })
        matches.sort(key=lambda row: (-float(row.get("score") or 0), int(row.get("year") or 9999)))
        return matches[:max_results]

    if cat == "tv_show":
        api_key = str(tmdb_api_key or "").strip()
        if not api_key:
            return []
        try:
            resp = _tmdb_rate_gate.get(
                "https://api.themoviedb.org/3/search/tv",
                [],
                "tmdb",
                params={"api_key": api_key, "query": clean_q, "include_adult": "false"},
                timeout=10,
            )
            if resp is None or resp.status_code != 200:
                return []
            rows = resp.json().get("results") or []
        except Exception:
            return []
        matches = []
        for row in rows:
            name = row.get("name") or row.get("original_name") or ""
            if not name or not row.get("id"):
                continue
            similarity = max(
                (_title_similarity(clean_q, cand) for cand in (row.get("name"), row.get("original_name")) if cand),
                default=0.0,
            )
            if similarity < 0.45:
                continue
            poster_path = row.get("poster_path") or ""
            matches.append({
                "provider": "tmdb",
                "provider_id": str(row["id"]),
                "title": name,
                "original_title": row.get("original_name") or "",
                "year": _extract_year(row.get("first_air_date") or ""),
                "episodes": int(row.get("number_of_episodes") or 0),
                "format": "TV",
                "category": "tv_show",
                "poster_url": f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else "",
                "score": round(float(similarity), 3),
            })
        matches.sort(key=lambda row: (-float(row.get("score") or 0), int(row.get("year") or 9999)))
        return matches[:max_results]

    return []


def fetch_official_series_seasons(
    series_title: str,
    category: str,
    tmdb_api_key: str = "",
    tmdb_id: Optional[int] = None,
    anilist_id: Optional[int] = None,
) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """
    Returns (external_id, seasons_list) where each season dict is:
    {"season_number": int, "name": str, "episode_count": int, "year": Optional[int], "source": str}
    - TV Show uses TMDb (with TVMaze fallback).
    - Anime & Donghua use AniList GraphQL + Jikan v4 fallback (never TMDb).
    """
    clean_q = clean_search_title(series_title)
    if not clean_q:
        return None, []

    # Adult packs (site rips) have no external season catalogue. Returning early
    # stops a TMDb TV lookup from matching an unrelated show and inventing an
    # official episode count for a Library-only series.
    if category in ("english_adult", "jav", "indo", "indo_movie"):
        return None, []

    if category in ("anime", "donghua"):
        seasons: List[Dict[str, Any]] = []
        ext_id: Optional[str] = str(anilist_id) if anilist_id else None

        try:
            gql = """
            query ($search: String, $id: Int) {
              Media(search: $search, id: $id, type: ANIME, sort: SEARCH_MATCH) {
                id
                episodes
                format
                seasonYear
                title { english romaji }
                relations {
                  edges {
                    relationType
                    node {
                      id
                      type
                      format
                      episodes
                      seasonYear
                      title { english romaji }
                    }
                  }
                }
              }
            }
            """
            variables: Dict[str, Any] = {"id": int(anilist_id)} if anilist_id else {"search": clean_q}
            resp = HTTP_SESSION.post(
                "https://graphql.anilist.co",
                json={"query": gql, "variables": variables},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=10,
            )
            if resp.status_code == 200:
                media = (resp.json().get("data") or {}).get("Media")
                if media:
                    ext_id = str(media.get("id"))
                    main_eps = int(media.get("episodes") or 0)
                    main_format = str(media.get("format") or "").upper()
                    if main_format in ("MOVIE", "OVA", "SPECIAL"):
                        # Movies/OVAs/specials are never counted as missing regular episodes.
                        return ext_id, []
                    seasons.append(
                        {
                            "season_number": 1,
                            "name": "Season 1",
                            "episode_count": main_eps,
                            "year": media.get("seasonYear"),
                            "source": "anilist",
                        }
                    )
                    sequels = []
                    for edge in ((media.get("relations") or {}).get("edges") or []):
                        if edge.get("relationType") == "SEQUEL":
                            node = edge.get("node") or {}
                            if node.get("type") == "ANIME" and node.get("format") in ("TV", "ONA", "TV_SHORT", None):
                                sequels.append(node)
                    sequels.sort(key=lambda x: int(x.get("seasonYear") or 9999))
                    for idx, sq in enumerate(sequels, start=2):
                        sq_title = (sq.get("title") or {}).get("english") or (sq.get("title") or {}).get("romaji") or f"Season {idx}"
                        seasons.append(
                            {
                                "season_number": idx,
                                "name": f"Season {idx} ({sq_title[:28]})",
                                "episode_count": int(sq.get("episodes") or 0),
                                "year": sq.get("seasonYear"),
                                "source": "anilist",
                            }
                        )
        except Exception:
            pass

        if not seasons or all(s.get("episode_count", 0) <= 0 for s in seasons):
            try:
                j_resp = HTTP_SESSION.get(
                    "https://api.jikan.moe/v4/anime",
                    params={"q": clean_q, "limit": 5},
                    timeout=10,
                )
                if j_resp.status_code == 200:
                    j_rows = j_resp.json().get("data") or []
                    tv_rows = [
                        r for r in j_rows
                        if (r.get("type") or "").upper() in ("TV", "ONA")
                        and _title_similarity(clean_q, r.get("title_english") or r.get("title") or "") >= 0.62
                    ]
                    tv_rows.sort(key=lambda r: int(r.get("year") or 9999))
                    if tv_rows:
                        ext_id = ext_id or f"mal:{tv_rows[0].get('mal_id')}"
                        seasons = []
                        for idx, r in enumerate(tv_rows, start=1):
                            seasons.append(
                                {
                                    "season_number": idx,
                                    "name": f"Season {idx}",
                                    "episode_count": int(r.get("episodes") or 0),
                                    "year": r.get("year"),
                                    "source": "jikan",
                                }
                            )
            except Exception:
                pass

        return ext_id, seasons

    if tmdb_api_key:
        api_key = tmdb_api_key.strip()
        resolved_tmdb_id = tmdb_id
        try:
            if not resolved_tmdb_id:
                s_resp = _tmdb_rate_gate.get(
                    "https://api.themoviedb.org/3/search/tv",
                    [],
                    "tmdb",
                    params={"api_key": api_key, "query": clean_q, "include_adult": "false"},
                    timeout=10,
                )
                if s_resp is not None and s_resp.status_code == 200:
                    results = s_resp.json().get("results") or []
                    for cand in results[:5]:
                        if _title_similarity(clean_q, cand.get("name") or cand.get("original_name") or "") >= 0.65:
                            resolved_tmdb_id = int(cand["id"])
                            break
            if resolved_tmdb_id:
                d_resp = _tmdb_rate_gate.get(
                    f"https://api.themoviedb.org/3/tv/{resolved_tmdb_id}",
                    [],
                    "tmdb",
                    params={"api_key": api_key},
                    timeout=10,
                )
                if d_resp is not None and d_resp.status_code == 200:
                    det = d_resp.json()
                    seasons_out = []
                    for s in (det.get("seasons") or []):
                        s_no = int(s.get("season_number") or 0)
                        if s_no <= 0:
                            continue
                        seasons_out.append(
                            {
                                "season_number": s_no,
                                "name": s.get("name") or f"Season {s_no}",
                                "episode_count": int(s.get("episode_count") or 0),
                                "year": _extract_year(s.get("air_date") or ""),
                                "source": "tmdb",
                            }
                        )
                    if seasons_out:
                        return str(resolved_tmdb_id), seasons_out
        except Exception:
            pass

    try:
        m_resp = HTTP_SESSION.get("https://api.tvmaze.com/singlesearch/shows", params={"q": clean_q}, timeout=8)
        if m_resp.status_code == 200:
            show = m_resp.json()
            sid = show.get("id")
            if sid:
                ep_resp = HTTP_SESSION.get(f"https://api.tvmaze.com/shows/{sid}/episodes", timeout=8)
                if ep_resp.status_code == 200:
                    eps = ep_resp.json() or []
                    by_season: Dict[int, int] = {}
                    for ep in eps:
                        raw_season = ep.get("season")
                        sn = int(raw_season if raw_season is not None else 1)
                        if sn <= 0:
                            continue
                        by_season[sn] = by_season.get(sn, 0) + 1
                    seasons_out = [
                        {
                            "season_number": sn,
                            "name": f"Season {sn}",
                            "episode_count": cnt,
                            "year": None,
                            "source": "tvmaze",
                        }
                        for sn, cnt in sorted(by_season.items())
                    ]
                    return f"tvmaze:{sid}", seasons_out
    except Exception:
        pass

    return None, []


def _builtin_hints(item: Dict[str, Any]) -> Dict[str, Any]:
    """Extract non-manual NFO or embedded container metadata hints if available."""
    empty: Dict[str, Any] = {
        "titles": [], "year": None, "showtitle": "", "season": None,
        "episode": None, "sorttitle": "",
    }
    media_id = item.get("id")
    if not media_id:
        return empty
    try:
        import builtin_inspection as builtin
        inv = builtin.read_inventory(int(media_id))
    except Exception:
        return empty
    if not isinstance(inv, dict):
        return empty
    hints: List[str] = []
    year_val: Optional[int] = None
    showtitle = ""
    sorttitle = ""
    season_val: Optional[int] = None
    episode_val: Optional[int] = None

    def _nfo_int(value: Any) -> Optional[int]:
        try:
            parsed_int = int(str(value).strip())
        except (TypeError, ValueError):
            return None
        return parsed_int if 0 <= parsed_int <= 100000 else None

    for sidecar in inv.get("metadata_sidecars") or []:
        if not isinstance(sidecar, dict):
            continue
        parsed = sidecar.get("parsed") if isinstance(sidecar.get("parsed"), dict) else sidecar
        for field in ("title", "originaltitle"):
            value = str(parsed.get(field) or "").strip()
            if value and value not in hints:
                hints.append(value)
        if not showtitle:
            showtitle = str(parsed.get("showtitle") or "").strip()
        if not sorttitle:
            sorttitle = str(parsed.get("sorttitle") or "").strip()
        if season_val is None:
            season_val = _nfo_int(parsed.get("season"))
        if episode_val is None:
            episode_val = _nfo_int(parsed.get("episode"))
        if not year_val:
            try:
                y = int(parsed.get("year") or 0)
                if 1900 <= y <= 2100:
                    year_val = y
            except (TypeError, ValueError):
                pass
    intrinsic = inv.get("intrinsic") or {}
    tags = intrinsic.get("tags") if isinstance(intrinsic.get("tags"), dict) else intrinsic
    emb_title = str(tags.get("title") or "").strip()
    if emb_title and emb_title.casefold() not in GENERIC_FILE_STEMS and emb_title not in hints:
        hints.append(emb_title)
    return {
        "titles": hints,
        "year": year_val,
        "showtitle": showtitle,
        "season": season_val,
        "episode": episode_val,
        "sorttitle": sorttitle,
    }


def _builtin_title_hints(item: Dict[str, Any]) -> Tuple[List[str], Optional[int]]:
    """Compatibility wrapper returning only title hints and year."""
    info = _builtin_hints(item)
    return info["titles"], info["year"]


def _search_title_candidates(primary: str, extras: Tuple[str, ...] = ()) -> List[str]:
    """Ordered provider search titles: the confirmed/parsed title first, then
    parent folder and stored series/title aliases as fallback queries.

    Localized release folders often carry an English alias (for example an
    Italian episode whose parent folder also names "The Rings of Power"), so a
    failed exact search can still succeed on the next query without guessing.
    """
    titles: List[str] = []

    def add(value: str) -> None:
        value = re.sub(r"\s+", " ", str(value or "")).strip()
        if len(value) < 2:
            return
        if value.casefold() in {t.casefold() for t in titles}:
            return
        titles.append(value)

    add(primary)
    for raw in extras:
        cleaned = clean_search_title(raw)
        if cleaned:
            add(cleaned)
    return titles[:4]


def _provider_hard_failure(
    diagnostics: Optional[List[Dict[str, Any]]],
    provider: str = "tmdb",
) -> Optional[Dict[str, Any]]:
    """First auth/rate-limit/transport failure recorded for a provider.

    A provider that could not be reached (invalid key, quota, offline, 5xx) has
    not "found no match". Callers must not file a movie as English Adult just
    because the lookup never ran.
    """
    for entry in diagnostics or []:
        if str(entry.get("provider") or "") != provider:
            continue
        status = str(entry.get("status") or "")
        if status in ("request_error", "detail_error"):
            return {"status": status, "http_status": 0}
        if status == "rate_limited":
            return {"status": status, "http_status": int(entry.get("http_status") or 429)}
        if status == "http_error" and int(entry.get("http_status") or 0) in (
            401, 403, 429, 500, 502, 503, 504
        ):
            return {"status": status, "http_status": int(entry.get("http_status") or 0)}
    return None


# Sources that carry a category decision from Discovery Hub, Roxxy, a provider,
# or a targeted parser. Once a row has one of these sources (or a saved verdict),
# enrichment may fill metadata/cover but must not silently re-file the category.
_ENRICH_AUTHORITATIVE_SOURCES = {
    "roxxy", "tmdb", "tvmaze", "anilist", "adult_provider", "adult_nzb",
    "theporndb", "theporndb_jav", "jav_provider", "adult_scene_parser",
}
_ENRICH_ADULT_CATEGORIES = {"jav", "english_adult", "indo"}


def _enrich_category_is_authoritative(item: Dict[str, Any]) -> bool:
    """True when an existing category already reflects a source decision.

    Discovery Hub and Roxxy write their verdict at import time. General movies
    are the only provisional bucket, so they stay refinable when they came from a
    plain filename guess and have no source behind them.
    """
    current = str(item.get("content_category") or "").strip().lower()
    if int(item.get("classification_locked") or 0):
        return True
    if not current or current == "uncategorized":
        return False
    source = str(item.get("metadata_source") or "").strip().lower()
    # The legacy unmatched-adult fallback exists precisely to be repaired once a
    # real provider match is available.
    if source == "unmatched_adult_fallback":
        return False
    if current != "general_movie":
        return True
    status = str(item.get("classification_status") or "").strip().lower()
    if status in {"classified", "manually_classified", "needs_review"}:
        return True
    return source in _ENRICH_AUTHORITATIVE_SOURCES


def apply_enrichment_category_guard(
    item: Dict[str, Any], enriched: Dict[str, Any]
) -> Dict[str, Any]:
    """Keep a source-authoritative category while enriching metadata and cover.

    Enrichment is the first-run metadata/cover pass for videos that did not come
    from Discovery Hub or Roxxy. It may assign the first category to an
    ``uncategorized``/provisional row, but it must not overwrite a category that
    already came from Discovery/Roxxy, a provider, a manual lock, or a saved
    classifier verdict. Indo corrections belong to the explicit Klasifikasi
    ulang pass, which runs the Indo keyword engine across every source.
    """
    if not isinstance(item, dict) or not isinstance(enriched, dict):
        return enriched
    current = str(item.get("content_category") or "").strip().lower()
    incoming = str(enriched.get("content_category") or "").strip().lower()
    if not current or not incoming or current == incoming:
        return enriched
    if not _enrich_category_is_authoritative(item):
        return enriched
    guarded = dict(enriched)
    guarded["content_category"] = current
    if current not in ("general_movie", "tv_show"):
        # Rich detail (cast/age/trailer) is scoped to mainstream shelves only.
        for key in ("cast", "age_rating", "trailer_key", "trailer_name"):
            guarded.pop(key, None)
    guarded["is_adult"] = int(
        item.get("is_adult")
        if item.get("is_adult") is not None
        else (1 if current in _ENRICH_ADULT_CATEGORIES else 0)
    )
    # The local Indo branch and the legacy unmatched-adult fallback both supply a
    # replacement category with adult genres. Those belong to the classification
    # pass, not to a metadata refresh that deliberately kept the source category.
    re_filed_source = str(guarded.get("metadata_source") or "").strip().lower()
    if re_filed_source in {"indo_keyword_classifier", "unmatched_adult_fallback"}:
        guarded["metadata_source"] = item.get("metadata_source") or ""
        guarded.pop("genres", None)
    if re_filed_source == "indo_keyword_classifier":
        lookup = guarded.get("_lookup")
        if isinstance(lookup, dict):
            guarded["_lookup"] = {
                **lookup,
                "status": "kept",
                "message": "Source category kept; enrich only fills metadata/cover.",
            }
    return guarded


def enrich_media_item(
    item: Dict[str, Any],
    settings: Dict[str, str],
    preserve_category: bool = False,
) -> Dict[str, Any]:
    # Keep the immutable source filename for product-code parsing, but prefer the
    # user's confirmed normalized title for provider searches.
    fname = item.get("file_name") or item.get("title") or ""
    fpath = item.get("file_path") or ""
    parent_name = item.get("parent_name") or (os.path.basename(os.path.dirname(fpath)) if fpath else "")

    unique_key = item.get("unique_key") or fname
    tmdb_key = settings.get("tmdb_api_key", "")
    tmdb_language = str(settings.get("tmdb_language") or "en-US").strip() or "en-US"
    tpdb_key = settings.get("tpdb_api_key", "")
    stashdb_key = (settings.get("stashdb_api_key") or "").strip()

    parsed = parse_release_structure(fname, parent_name)
    # normalized_title is the explicit search title saved by classification/manual edit.
    # Legacy series_title can contain the unclean original release name, so do not
    # treat it as confirmed unless the user explicitly locked the title.
    title_is_confirmed = bool(
        int(item.get("title_is_manual") or 0)
        or int(item.get("classification_locked") or 0)
        or item.get("classification_method") == "manual"
        or item.get("classification_status") == "manually_classified"
    )
    confirmed_title = (item.get("normalized_title") or (item.get("series_title") if title_is_confirmed else "") or "").strip()
    clean_title = confirmed_title or parsed["clean_series_title"]
    # Search the parsed title first, then the parent folder and stored aliases.
    # A confirmed/manual title stays authoritative and is used alone.
    # Broad parent folders such as "Movies" or "Sports" describe a collection,
    # not the individual file. Only use folder/series aliases for episodic media;
    # confirmed manual search titles remain authoritative for all media.
    episodic_evidence = bool(parsed.get("is_episodic") or item.get("season_num") is not None
                             or item.get("episode_num") is not None
                             or item.get("content_category") in ("tv_show", "anime", "donghua"))
    builtin_info: Dict[str, Any] = {
        "titles": [], "year": None, "showtitle": "", "season": None,
        "episode": None, "sorttitle": "",
    } if title_is_confirmed else _builtin_hints(item)
    builtin_hints = list(builtin_info.get("titles") or [])
    if builtin_info.get("sorttitle") and builtin_info["sorttitle"] not in builtin_hints:
        builtin_hints.append(builtin_info["sorttitle"])
    builtin_year = builtin_info.get("year")
    extra_candidates: List[str] = list(builtin_hints)
    if episodic_evidence and builtin_info.get("showtitle"):
        extra_candidates.append(builtin_info["showtitle"])
    if not title_is_confirmed:
        extra_candidates.extend(
            _stored_series_aliases(item, item.get("content_category"), clean_title)
        )
    if episodic_evidence and not title_is_confirmed:
        extra_candidates.extend([parent_name, str(item.get("series_title") or ""), str(item.get("title") or "")])
    search_titles = _search_title_candidates(
        clean_title,
        tuple(extra_candidates),
    )
    # Generic collection labels do not identify an individual video. This also
    # handles generic file stems whose parser fell back to a broad folder name.
    generic_queries = GENERIC_FILE_STEMS | {"movies", "films", "videos", "sports", "downloads", "media", "library"}
    if not title_is_confirmed and not episodic_evidence and clean_title.strip().casefold() in generic_queries:
        search_titles = []
    provider_diagnostics: List[Dict[str, Any]] = []
    season_num = item.get("season_num") if item.get("season_num") is not None else parsed["season_num"]
    if season_num is None and builtin_info.get("season") is not None:
        season_num = builtin_info["season"]
    episode_num = item.get("episode_num") if item.get("episode_num") is not None else parsed["episode_num"]
    if episode_num is None and builtin_info.get("episode") is not None:
        episode_num = builtin_info["episode"]
    is_episodic = bool(parsed["is_episodic"] or item.get("content_category") == "tv_show")
    year_hint = item.get("year") or parsed["year"] or builtin_year
    confirmed_category = item.get("content_category")
    classification_status = str(item.get("classification_status") or "").strip().lower()
    classification_method = str(item.get("classification_method") or "").strip().lower()
    # A previous Enrich pass could overwrite the category while leaving the
    # classifier verdict intact. Restore the category for this unambiguous
    # verdict before selecting a metadata provider.
    if classification_status == "classified" and classification_method == "indo_keyword_classifier":
        confirmed_category = "indo"
    manually_locked = bool(
        int(item.get("classification_locked") or 0)
        or int(item.get("title_is_manual") or 0)
        or item.get("classification_method") == "manual"
        or item.get("classification_status") == "manually_classified"
    )
    # Rows that were auto-filed as English Adult only because the metadata
    # provider was unreachable are re-checked as movies. A confident TMDb match
    # restores them to the movie/TV shelves; real adult scenes (which carry an
    # ``adult_scene_parser`` source) are never touched by this path.
    repair_adult_fallback = bool(
        str(item.get("metadata_source") or "").strip().lower() == "unmatched_adult_fallback"
        and str(confirmed_category or "") == "english_adult"
        and not int(item.get("has_metadata") or 0)
        and not str(item.get("code_id") or "").strip()
        and not manually_locked
        # An explicit adult/JAV signal in the name is real evidence; only rows
        # that had no such signal were filed Adult by the broken fallback.
        and parsed.get("pre_category") not in ("jav", "english_adult")
    )
    # Keep a saved category stable during metadata enrichment. Parser guesses are
    # used only when no category has been assigned; explicit reclassification is
    # responsible for changing the category. ``general_movie`` is the one
    # provisional bucket: the legacy adult fallback and the Indo keyword check
    # exist precisely to refine it, so it is re-examined on every pass.
    has_saved_category = bool(confirmed_category) and confirmed_category != "uncategorized"
    provisional_saved = confirmed_category == "general_movie"
    if manually_locked and confirmed_category:
        pre_cat = confirmed_category
    elif (
        preserve_category
        and has_saved_category
        and _enrich_category_is_authoritative(item)
    ):
        # A Discovery/Roxxy/provider category is a source decision. Skip the
        # Indo shortcut and let this pass fetch metadata/cover for that category.
        pre_cat = confirmed_category
    elif has_saved_category and not provisional_saved:
        # Enrichment may fill metadata, poster, and runtime. Category changes
        # belong to the explicit classification/review workflow.
        pre_cat = confirmed_category
    elif parsed.get("pre_category") in ("jav", "english_adult") and (
        parsed.get("pre_category") == "english_adult"
        or parsed.get("jav_code_validated")
        or not has_saved_category
    ):
        pre_cat = parsed["pre_category"]
    elif confirmed_category in ("jav", "english_adult"):
        pre_cat = confirmed_category
    else:
        indo_verdict = indo_eng.classify_indo({
            "title": fname,
            "filename": fname,
            "parent_name": item.get("parent_name") or "",
            "tags": item.get("genres") or item.get("genres_json") or [],
            "description": " ".join(str(item.get(k) or "") for k in ("parent_name", "title", "series_title", "original_title", "plot")),
            "overview": item.get("plot") or "",
            "original_url": item.get("original_url") or "",
        })
        if confirmed_category == "indo" or indo_verdict.get("is_indo"):
            pre_cat = "indo"
            parsed["indo_match"] = indo_verdict
        elif confirmed_category in ("anime", "donghua", "tv_show", "general_movie", "indo_movie"):
            pre_cat = confirmed_category
        else:
            pre_cat = parsed["pre_category"]
    if repair_adult_fallback:
        # Look the row up as a movie instead of trusting the fallback category.
        pre_cat = "general_movie"
    if pre_cat in ("anime", "donghua", "tv_show", "general_movie", "indo_movie") and confirmed_title:
        # Classification is authoritative once saved; filename heuristics must not override it.
        parsed["clean_series_title"] = clean_title
    if pre_cat == "jav":
        parsed["jav_code"] = parsed.get("jav_code") or item.get("code_id") or extract_jav_code(confirmed_title or fname)
    if pre_cat == "english_adult":
        if not parsed.get("adult_info"):
            parsed["adult_info"] = {
                "title": clean_title,
                "studio": item.get("studio"),
                "year": year_hint,
                "release_date": item.get("release_date"),
            }
        elif confirmed_title:
            parsed["adult_info"]["title"] = clean_title

    def _finalize(meta_dict: Dict[str, Any]) -> Dict[str, Any]:
        if (
            not repair_adult_fallback
            and confirmed_category
            and confirmed_category not in ("uncategorized", "general_movie")
        ):
            # Metadata providers can return a different media type or a title
            # that conflicts with prior classification. Keep the stored verdict;
            # the explicit reclassification action is responsible for changes.
            # ``general_movie`` is provisional: this pass may refine it to Indo
            # or the legacy adult fallback, so it must not be forced back while
            # ``is_adult`` keeps the refined verdict.
            meta_dict["content_category"] = confirmed_category

        # Kunci item episodik agar tidak pernah turun menjadi general_movie
        if is_episodic and meta_dict.get("content_category") in ("general_movie", "uncategorized", None):
            meta_dict["content_category"] = pre_cat if pre_cat in ("anime", "donghua") else "tv_show"

        if season_num is not None:
            meta_dict["season_num"] = season_num
        if episode_num is not None:
            meta_dict["episode_num"] = episode_num

        # Kunci series_title ke judul kanonik serial (bukan subjudul episode)
        # Only explicit user confirmation locks the canonical title. Automatically
        # normalized filenames remain useful search hints, but must not override a
        # better canonical series title returned by a metadata provider.
        manual_title_confirmed = bool(
            int(item.get("title_is_manual") or 0)
            or int(item.get("classification_locked") or 0)
            or item.get("classification_method") == "manual"
            or item.get("classification_status") == "manually_classified"
        )
        if (
            not manual_title_confirmed
            and builtin_info.get("showtitle")
            and str(meta_dict.get("content_category") or pre_cat) in ("tv_show", "anime", "donghua")
            and not int(meta_dict.get("has_metadata") or 0)
        ):
            # NFO showtitle is the user-supplied series hint when no provider matched.
            meta_dict["series_title"] = builtin_info["showtitle"]
        canonical_series = (
            (confirmed_title if manual_title_confirmed else None)
            or meta_dict.get("series_title")
            or clean_title
            or meta_dict.get("title")
            or fname
        ).strip()
        meta_dict["series_title"] = canonical_series
        jav_normalized = False
        if not manual_title_confirmed and (
            str(meta_dict.get("content_category") or pre_cat) == "jav"
            or pre_cat == "jav"
        ):
            jav_code = str(meta_dict.get("code_id") or item.get("code_id") or "").strip()
            if jav_code:
                # JAV is searched by code, never by its human title.
                meta_dict["normalized_title"] = jav_code.upper()[:300]
                jav_normalized = True
        if int(meta_dict.get("has_metadata") or 0) == 1 and not manual_title_confirmed and not jav_normalized:
            canonical_norm = (
                canonical_series if is_episodic else (meta_dict.get("title") or canonical_series)
            ).strip()[:300]
            if canonical_norm:
                meta_dict["normalized_title"] = canonical_norm

        if not int(meta_dict.get("runtime") or 0):
            existing_rt = int(item.get("runtime") or 0)
            if existing_rt > 0:
                meta_dict["runtime"] = existing_rt
            # Runtime that is still 0 is left for the explicit cloud-inspection
            # or builtin-retry task; enrichment never runs ffprobe on streams.
        else:
            existing_rt = int(item.get("runtime") or 0)
            provider_rt = int(meta_dict.get("runtime") or 0)
            if existing_rt > 0 and provider_rt > 0 and not is_episodic:
                diff_min = abs(existing_rt - provider_rt)
                ratio = max(existing_rt, provider_rt) / max(1, min(existing_rt, provider_rt))
                aligned = not (diff_min > 40 and ratio >= 2.0)
                lookup_obj = meta_dict.get("_lookup")
                if isinstance(lookup_obj, dict):
                    lookup_obj["runtime_aligned"] = aligned
                    if not aligned:
                        lookup_obj["confidence"] = "low"
                        lookup_obj["warning"] = (
                            f"Video runtime ({existing_rt}m) differs significantly from metadata runtime ({provider_rt}m)."
                        )

        if int(item.get("poster_is_manual") or 0):
            meta_dict["poster_url"] = item.get("poster_url")
            meta_dict["local_poster_path"] = item.get("local_poster_path")
            meta_dict["poster_status"] = "manual"
            meta_dict["poster_error"] = item.get("poster_error")
            meta_dict["poster_source"] = "manual"
        else:
            poster_result = download_poster_image_result(meta_dict.get("poster_url"), unique_key)
            # Keep an existing cached image visible if a refresh fails; expose the failure separately.
            meta_dict["local_poster_path"] = poster_result.get("local_poster_path") or item.get("local_poster_path")
            meta_dict["poster_status"] = poster_result.get("poster_status", "not_checked")
            meta_dict["poster_error"] = poster_result.get("poster_error")
            meta_dict["poster_source"] = meta_dict.get("metadata_source") or "metadata_provider"
        # Rich detail (cast photos, age rating, trailer) is only rendered for
        # the two mainstream shelves. Drop it everywhere else so JAV/adult/
        # anime rows keep their existing compact detail card.
        if meta_dict.get("content_category") not in ("general_movie", "tv_show"):
            for key in ("cast", "age_rating", "trailer_key", "trailer_name"):
                meta_dict.pop(key, None)

        lookup = dict(meta_dict.get("_lookup") or {})
        if not lookup:
            lookup = {
                "provider": meta_dict.get("metadata_source") or "unknown",
                "status": "metadata_found" if int(meta_dict.get("has_metadata") or 0) else "not_found",
            }
        lookup["poster_status"] = meta_dict.get("poster_status", "not_checked")
        if meta_dict.get("poster_status") == "missing" and lookup.get("status") == "metadata_found":
            lookup["status"] = "metadata_found_poster_missing"
            lookup["message"] = "Metadata matched, but the provider did not return a poster URL."
        elif meta_dict.get("poster_status") in ("invalid_image", "invalid_url", "unreachable"):
            lookup["status"] = "metadata_found_poster_download_failed"
            lookup["message"] = meta_dict.get("poster_error") or "Poster download failed validation."
        if provider_diagnostics:
            lookup["attempts"] = provider_diagnostics[-12:]
        meta_dict["_lookup"] = lookup
        return meta_dict

    # 1. JAV
    if pre_cat == "jav":
        jav_code = parsed.get("jav_code")
        if jav_code:
            jav_meta = _fetch_jav_metadata(
                jav_code, tpdb_key, item=item, diagnostics=provider_diagnostics,
                stashdb_api_key=stashdb_key,
            )
            finalized_jav = _finalize(jav_meta)
            # If JavDatabase supplied a poster URL but the image host is broken,
            # make one alternate-provider attempt (StashDB exact-code fallback,
            # then ThePornDB JAV) before accepting the failure.
            if (
                (stashdb_key or tpdb_key)
                and not int(item.get("poster_is_manual") or 0)
                and jav_meta.get("metadata_source") == "javdatabase"
                and finalized_jav.get("poster_status") != "found"
            ):
                if stashdb_key:
                    stash_meta = _fetch_stashdb_jav_metadata(
                        jav_code, stashdb_key, diagnostics=provider_diagnostics
                    )
                    if stash_meta and stash_meta.get("poster_url"):
                        rescued = _finalize(stash_meta)
                        if rescued.get("poster_status") == "found":
                            return rescued
                if tpdb_key:
                    tpdb_meta = _fetch_tpdb_jav_metadata(
                        jav_code, tpdb_key, item=item, diagnostics=provider_diagnostics
                    )
                    if tpdb_meta and tpdb_meta.get("poster_url"):
                        return _finalize(tpdb_meta)
            return finalized_jav
        return _finalize({
            "title": clean_title,
            "series_title": clean_title,
            "code_id": item.get("code_id"),
            "content_category": "jav",
            "is_adult": 1,
            "has_metadata": 0,
            "metadata_source": "manual_classification_parser",
            "_lookup": {"provider": "javdatabase+theporndb_jav", "status": "not_found",
                        "message": "JAV code was parsed, but no provider metadata record was found."},
            "genres": ["JAV"],
        })

    # 2. English Adult
    if pre_cat == "english_adult":
        adult_info = parsed["adult_info"]
        meta = None
        if stashdb_key:
            # StashDB is the primary English Adult provider (Product Owner
            # decision 2027-01-01), tried before ThePornDB GraphQL/REST.
            meta = _fetch_stashdb_metadata(
                adult_info["title"],
                stashdb_key,
                studio_hint=adult_info.get("studio"),
                diagnostics=provider_diagnostics,
            )
        if not meta and tpdb_key:
            # ThePornDB GraphQL/REST is the fallback when StashDB has no match.
            meta = _fetch_tpdb_metadata(
                adult_info["title"],
                tpdb_key,
                studio_hint=adult_info.get("studio"),
                diagnostics=provider_diagnostics,
            )
        if not meta:
            failed_attempts = [
                d for d in provider_diagnostics
                if d.get("provider") in ("theporndb", "stashdb")
                and d.get("status") in ("http_error", "request_error", "rate_limited")
            ]
            attempted_providers = []
            if stashdb_key:
                attempted_providers.append("stashdb")
            if tpdb_key:
                attempted_providers.append("theporndb")
            provider_label = {
                ("stashdb",): "StashDB",
                ("theporndb",): "ThePornDB",
                ("stashdb", "theporndb"): "StashDB and ThePornDB",
                ("theporndb", "stashdb"): "ThePornDB and StashDB",
            }.get(tuple(attempted_providers), "ThePornDB")
            if not tpdb_key and not stashdb_key:
                lookup_status = "provider_unavailable"
                lookup_message = "No English Adult metadata provider API key is set (StashDB or ThePornDB)."
            elif failed_attempts:
                lookup_status = "provider_unavailable"
                failed_labels = []
                for failed in failed_attempts:
                    failed_label = "StashDB" if failed.get("provider") == "stashdb" else "ThePornDB"
                    if failed_label not in failed_labels:
                        failed_labels.append(failed_label)
                lookup_message = (
                    f"{' and '.join(failed_labels)} could not complete the search; "
                    "check the provider status in the log."
                )
            else:
                lookup_status = "not_found"
                lookup_message = f"{provider_label} found no matching metadata."
            meta = {
                "title": adult_info["title"],
                "series_title": adult_info["title"],
                "year": adult_info["year"],
                "release_date": adult_info["release_date"],
                "studio": adult_info["studio"],
                "content_category": "english_adult",
                "is_adult": 1,
                "has_metadata": 0,
                "metadata_source": "adult_scene_parser",
                "_lookup": {
                    "provider": "+".join(attempted_providers) or "theporndb",
                    "status": lookup_status,
                    "message": lookup_message,
                    "diagnostics": provider_diagnostics,
                },
                "genres": ["Adult", adult_info["studio"]] if adult_info["studio"] else ["Adult"],
            }
        return _finalize(meta)

    # 3. Indonesian Adult / Indo category. No external metadata provider is
    # queried here; the local keyword verdict is persisted through normal upsert.
    if pre_cat == "indo_movie":
        # IndonesiaMovies keeps the Roxxy-supplied meta, cover and subtitles.
        # No external provider is allowed to replace them automatically.
        return _finalize({
            "title": clean_title,
            "series_title": clean_title,
            "year": year_hint,
            "poster_url": item.get("poster_url"),
            "content_category": "indo_movie",
            "is_adult": 0,
            "has_metadata": 1 if (item.get("plot") or item.get("poster_url")) else 0,
            "metadata_source": item.get("metadata_source") or "roxxy",
            "_lookup": {
                "provider": "roxxy",
                "status": "kept",
                "message": "IndonesiaMovies metadata is kept from Roxxy; missing fields are filled manually.",
            },
            "genres": item.get("genres") or ["Indonesia"],
        })

    if pre_cat == "indo":
        indo_match = parsed.get("indo_match") or indo_eng.classify_indo({
            "title": fname,
            "tags": item.get("genres") or item.get("genres_json") or [],
            "description": " ".join(str(item.get(k) or "") for k in ("parent_name", "title", "series_title", "original_title", "plot")),
            "overview": item.get("plot") or "",
            "original_url": item.get("original_url") or "",
        })
        return _finalize({
            "title": clean_title,
            "series_title": clean_title,
            "year": year_hint,
            "content_category": "indo",
            "is_adult": 1,
            "has_metadata": 0,
            "metadata_source": "indo_keyword_classifier",
            "_lookup": {
                "provider": "local_indo_keyword_engine",
                "status": "classified",
                "message": "Classified as Indo using local keyword signals.",
                "indo_match": indo_match,
            },
            "genres": ["Indo", "Adult"],
        })

    # 4. Donghua / Anime
    if pre_cat in ("donghua", "anime"):
        meta = None
        for query in search_titles:
            meta = _fetch_anilist_metadata(query, force_donghua=(pre_cat == "donghua"))
            if meta:
                if year_hint and meta.get("year"):
                    diff = abs(int(meta["year"]) - int(year_hint))
                    if isinstance(meta.get("_lookup"), dict):
                        meta["_lookup"]["year_aligned"] = diff <= 1
                break
        if not meta and tmdb_key:
            for query in search_titles:
                meta = _fetch_tmdb_metadata(
                    query, tmdb_key, year=year_hint, prefer_tv=True,
                    diagnostics=provider_diagnostics, language=tmdb_language,
                )
                if meta:
                    break
        if not meta:
            meta = {
                "title": clean_title,
                "series_title": clean_title,
                "year": year_hint,
                "content_category": pre_cat,
                "is_adult": 0,
                "has_metadata": 0,
                "metadata_source": "anime_parser",
                "_lookup": {"provider": "anilist+tmdb", "status": "not_found", "message": "No AniList or TMDb metadata match was returned."},
                "genres": ["Donghua" if pre_cat == "donghua" else "Anime"],
            }
        return _finalize(meta)

    # 5. TV Show / General Movie via TMDb (jika is_episodic, kunci ke TV endpoint)
    meta = None
    for query in search_titles:
        meta = _fetch_tmdb_metadata(
            query, tmdb_key, year=year_hint, prefer_tv=is_episodic,
            diagnostics=provider_diagnostics, language=tmdb_language,
        )
        if meta:
            break

    if not meta and is_episodic:
        for query in search_titles:
            meta = _fetch_tvmaze_fallback(query)
            if meta:
                break

    if meta and repair_adult_fallback:
        # TMDb finally matched a row that the broken/absent key had pushed into
        # English Adult. Restore the provider verdict and mark it for audit.
        meta = dict(meta)
        meta["content_category"] = str(meta.get("content_category") or "general_movie")
        meta["is_adult"] = 0
        meta["metadata_source"] = "provider_match_repair"
        meta["_lookup"] = {**(meta.get("_lookup") or {}), "repair": True}

    if not meta:
        tmdb_failure = _provider_hard_failure(provider_diagnostics, "tmdb")
        if tmdb_failure:
            # The key was rejected, the quota was hit, or the provider was
            # unreachable. Nothing was learned about this title, so the stored
            # category must not be rewritten. A row that already sits in English
            # Adult stays there until a later run can prove otherwise.
            if repair_adult_fallback:
                fallback_category = "english_adult"
                fallback_adult = 1
                fallback_source = "unmatched_adult_fallback"
            else:
                fallback_category = "tv_show" if is_episodic else "general_movie"
                fallback_adult = 0
                fallback_source = "tmdb_unavailable"
            status_code = int(tmdb_failure.get("http_status") or 0)
            reason = (
                f"TMDb rejected the request (HTTP {status_code})." if status_code
                else "TMDb could not be reached."
            )
            meta = {
                "title": clean_title,
                "series_title": clean_title,
                "year": year_hint,
                "content_category": fallback_category,
                "is_adult": fallback_adult,
                "has_metadata": 0,
                "metadata_source": fallback_source,
                "_lookup": {
                    "provider": "tmdb",
                    "status": "provider_unavailable",
                    "http_status": status_code,
                    "query": search_titles[0] if search_titles else "",
                    "message": (
                        f"{reason} Adult category fallback kept until the lookup succeeds."
                        if repair_adult_fallback else
                        f"{reason} Category was not changed to Adult; check the API key in Settings."
                    ),
                },
                "genres": ["Adult"] if fallback_adult else [],
            }
            return _finalize(meta)

        # No provider match is not evidence of adult content. Preserve a
        # previously stored category and leave unknown items for review.
        # Legacy adult fallback rows retain their prior category until an
        # explicit classifier or a reliable match supplies contrary evidence.
        fallback_category = ("tv_show" if is_episodic else
                             (confirmed_category if confirmed_category else "uncategorized"))
        fallback_adult = int(item.get("is_adult") or 0)
        meta = {
            "title": clean_title,
            "series_title": clean_title,
            "year": year_hint,
            "content_category": fallback_category,
            "is_adult": fallback_adult,
            "has_metadata": 0,
            "metadata_source": "unmatched_adult_fallback" if repair_adult_fallback else "filename_parser",
            "_lookup": {"provider": "tmdb", "status": "not_found",
                        "query": search_titles[0] if search_titles else "",
                        "message": "No matching TMDb record was found; review the title and category."},
            "genres": [],
        }

    return _finalize(meta)
    
def fetch_discovery_catalog(
    category: str,
    mode: str = "trending",
    query: str = "",
    settings: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """
    Mengambil daftar katalog Trending / Popular / Search untuk Discovery & Search Hub Modal.
    Output seragam: [{title, code_id, year, rating, overview, poster_url, tmdb_id, anilist_id, category}]
    """
    settings = settings or {}
    tmdb_key = (settings.get("tmdb_api_key") or "").strip()
    tpdb_key = (settings.get("tpdb_api_key") or "").strip()
    q = (query or "").strip()
    results_out: List[Dict[str, Any]] = []

    # 1. ANIME & DONGHUA -> AniList GraphQL
    if category in ("anime", "donghua"):
        origin_filter = ", countryOfOrigin: CN" if category == "donghua" else ", countryOfOrigin: JP"
        if mode == "search" and q:
            gql = f"""
            query ($search: String) {{
              Page(page: 1, perPage: 25) {{
                media(search: $search, type: ANIME{origin_filter}, sort: SEARCH_MATCH) {{
                  id
                  title {{ english romaji }}
                  seasonYear
                  averageScore
                  description(asHtml: false)
                  coverImage {{ large extraLarge }}
                }}
              }}
            }}
            """
            variables: Dict[str, Any] = {"search": q}
        else:
            sort_key = "TRENDING_DESC" if mode == "trending" else "POPULARITY_DESC"
            gql = f"""
            query {{
              Page(page: 1, perPage: 25) {{
                media(type: ANIME{origin_filter}, sort: {sort_key}) {{
                  id
                  title {{ english romaji }}
                  seasonYear
                  averageScore
                  description(asHtml: false)
                  coverImage {{ large extraLarge }}
                }}
              }}
            }}
            """
            variables = {}

        try:
            resp = HTTP_SESSION.post(
                "https://graphql.anilist.co",
                json={"query": gql, "variables": variables},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=12,
            )
            if resp.status_code == 200:
                media_list = ((resp.json().get("data") or {}).get("Page") or {}).get("media") or []
                for m in media_list:
                    t_obj = m.get("title") or {}
                    title = t_obj.get("english") or t_obj.get("romaji") or "Untitled"
                    cover = (m.get("coverImage") or {}).get("large") or (m.get("coverImage") or {}).get("extraLarge")
                    desc = re.sub(r"<[^>]+>", "", m.get("description") or "").strip()
                    results_out.append({
                        "title": title,
                        "code_id": "",
                        "year": m.get("seasonYear"),
                        "rating": round((m.get("averageScore") or 0) / 10.0, 1),
                        "overview": desc,
                        "poster_url": cover,
                        "tmdb_id": None,
                        "anilist_id": int(m["id"]),
                        "category": category,
                    })
        except Exception:
            pass
        return results_out

    # 2. JAV -> JAVDatabase Search / Direct Code Lookup
    if category == "jav":
        jav_code = extract_jav_code(q, allow_generic_fallback=True) if q else None
        if jav_code:
            meta = _fetch_jav_metadata(jav_code)
            results_out.append({
                "title": meta.get("title") or jav_code,
                "code_id": jav_code,
                "year": meta.get("year"),
                "rating": 0.0,
                "overview": meta.get("plot") or "",
                "poster_url": meta.get("poster_url"),
                "tmdb_id": None,
                "anilist_id": None,
                "category": "jav",
            })
            return results_out

        try:
            search_url = (
                f"https://www.javdatabase.com/?s={quote_plus(q)}"
                if (mode == "search" and q)
                else "https://www.javdatabase.com/movies/"
            )
            resp = HTTP_SESSION.get(search_url, timeout=12)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                cards = soup.select("article, .movie-card, .post")[:24]
                for c in cards:
                    a_tag = c.select_one("h2 a, h3 a, a[href*='/movies/']")
                    if not a_tag:
                        continue
                    raw_t = a_tag.get_text(" ", strip=True)
                    c_code = extract_jav_code(raw_t, allow_generic_fallback=True) or ""
                    img = c.select_one("img")
                    p_url = (img.get("data-src") or img.get("src")) if img else None
                    results_out.append({
                        "title": raw_t,
                        "code_id": c_code,
                        "year": _extract_year(raw_t),
                        "rating": 0.0,
                        "overview": "",
                        "poster_url": p_url,
                        "tmdb_id": None,
                        "anilist_id": None,
                        "category": "jav",
                    })
        except Exception:
            pass
        return results_out

    # 3. ENGLISH ADULT -> ThePornDB API
    if category == "english_adult":
        if not tpdb_key:
            return []
        headers = {"Authorization": f"Bearer {tpdb_key}", "Accept": "application/json"}
        params: Dict[str, Any] = {"per_page": 24}
        if mode == "search" and q:
            params["q"] = q
        elif mode == "trending":
            params["orderBy"] = "trending"
        else:
            params["orderBy"] = "date"
        try:
            resp = HTTP_SESSION.get("https://api.theporndb.net/scenes", params=params, headers=headers, timeout=12)
            if resp.status_code == 200:
                for sc in (resp.json().get("data") or []):
                    bg = sc.get("background") or {}
                    poster = sc.get("poster") or bg.get("medium") or bg.get("large") or sc.get("image")
                    rel_date = sc.get("date") or ""
                    site = (sc.get("site") or {}).get("name") or ""
                    results_out.append({
                        "title": sc.get("title") or "Untitled Scene",
                        "code_id": site,
                        "year": _extract_year(rel_date),
                        "rating": float(sc.get("rating") or 0.0),
                        "overview": sc.get("description") or "",
                        "poster_url": poster,
                        "tmdb_id": None,
                        "anilist_id": None,
                        "category": "english_adult",
                    })
        except Exception:
            pass
        return results_out

    # 4. GENERAL MOVIE & TV SHOW -> TMDb API
    if not tmdb_key:
        return []
    ep = "tv" if category == "tv_show" else "movie"
    if mode == "search" and q:
        url = f"https://api.themoviedb.org/3/search/{ep}"
        params = {"api_key": tmdb_key, "query": q, "include_adult": "false"}
    elif mode == "popular":
        url = f"https://api.themoviedb.org/3/{ep}/popular"
        params = {"api_key": tmdb_key}
    else:
        url = f"https://api.themoviedb.org/3/trending/{ep}/week"
        params = {"api_key": tmdb_key}

    try:
        resp = _tmdb_rate_gate.get(url, [], "tmdb", params=params, timeout=12)
        if resp is not None and resp.status_code == 200:
            for item in (resp.json().get("results") or [])[:24]:
                title = item.get("name") if ep == "tv" else item.get("title")
                rel = item.get("first_air_date") if ep == "tv" else item.get("release_date")
                p_path = item.get("poster_path")
                results_out.append({
                    "title": title or "Untitled",
                    "code_id": "",
                    "year": _extract_year(rel or ""),
                    "rating": round(float(item.get("vote_average") or 0.0), 1),
                    "overview": item.get("overview") or "",
                    "poster_url": f"https://image.tmdb.org/t/p/w500{p_path}" if p_path else None,
                    "tmdb_id": int(item["id"]),
                    "anilist_id": None,
                    "category": category,
                })
    except Exception:
        pass

    return results_out
