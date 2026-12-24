"""Curated keyword cards for the Selected Adults Media Discovery tab.

The tab is the registry-style counterpart of Adults Media Finder: instead of
studio rows from :mod:`adult_registry`, every card is one predefined keyword
and opening it searches DrunkenSlug for that exact keyword.  The list is
deliberately fixed and read-only — the browser never invents a keyword — and
it keeps the user's order and duplicates (for example two "Asian Sex Diary"
rows or two "SDJS" rows) so the catalogue reconciles to 59 cards.

Rules that keep the surface safe:

- Each card has a stable ASCII slug id; duplicates get a numeric suffix.
- ``keyword`` is the literal text sent to DrunkenSlug (bounded to 160 chars
  by the browse endpoint). ``Creator exact: Apollo Flux`` curates the query to
  the creator name only, because the "exact" qualifier is not indexer syntax.
- ``cover_url`` is an optional HTTPS artwork URL, or a registry cover when the
  keyword names a registry site.  Every non-HTTPS value is dropped so the
  payload can never hand the UI an unsafe scheme.
"""

from typing import Any, Dict, List, Optional, Tuple

import adult_registry

# Canonical card order: keep the user's sequence and duplicates intact.
_KEYWORD_ROWS: Tuple[Tuple[str, str, str], ...] = (
    # (id, label, keyword sent to DrunkenSlug)
    ("adulttime", "adulttime", "adulttime"),
    ("art-nude-photography", "Art nude photography", "Art nude photography"),
    ("asian-sex-diary", "Asian Sex Diary", "Asian Sex Diary"),
    ("asian-sex-diary-2", "Asian Sex Diary", "Asian Sex Diary"),
    ("bikini-lingerie-try-on", "Bikini | lingerie try-on", "Bikini lingerie try-on"),
    ("bikini-try-on", "Bikini try-on", "Bikini try-on"),
    ("body-painting", "Body painting", "Body painting"),
    ("boudoir", "Boudoir", "Boudoir"),
    ("candid", "candid", "candid"),
    ("cosplay", "Cosplay", "Cosplay"),
    ("creator-exact-apollo-flux", "Creator exact: Apollo Flux", "Apollo Flux"),
    ("czech-av-network", "Czech AV network", "Czech AV network"),
    ("czech-casting", "Czech Casting", "Czech Casting"),
    ("czech-game", "Czech Game", "Czech Game"),
    ("czech-streets", "Czech Streets", "Czech Streets"),
    ("czech-wife-swap", "Czech Wife Swap", "Czech Wife Swap"),
    ("first-time-auditions", "First Time Auditions", "First Time Auditions"),
    ("glory-quest", "Glory Quest", "Glory Quest"),
    ("in-the-vip", "In the VIP", "In the VIP"),
    ("intimacy-coaching", "Intimacy coaching", "Intimacy coaching"),
    ("jvid", "JVID", "JVID"),
    ("kawaii", "kawaii", "kawaii"),
    ("lingerie-patreon", "Lingerie Patreon", "Lingerie Patreon"),
    ("lingerie-try-on-haul", "Lingerie try-on haul", "Lingerie try-on haul"),
    ("madou-media", "Madou Media", "Madou Media"),
    ("mikes-apartment", "Mikes Apartment", "Mikes Apartment"),
    ("milfy", "MILFY", "MILFY"),
    ("moodyz", "MOODYZ", "MOODYZ"),
    ("naked-fashion-photography", "Naked fashion photography", "Naked fashion photography"),
    ("naughty-america", "Naughty America", "Naughty America"),
    ("nerd-pervert", "Nerd Pervert", "Nerd Pervert"),
    ("new-sensations", "New Sensations", "New Sensations"),
    ("nude-yoga", "Nude yoga", "Nude yoga"),
    ("onlyfans", "onlyfans", "onlyfans"),
    ("patreon", "patreon", "patreon"),
    ("public-agent", "Public Agent", "Public Agent"),
    ("public-agent-2", "Public Agent", "Public Agent"),
    ("pure-taboo", "Pure Taboo", "Pure Taboo"),
    ("r51", "R51", "R51"),
    ("rbk", "RBK", "RBK"),
    ("sdab", "SDAB", "SDAB"),
    ("sdde", "SDDE", "SDDE"),
    ("sddm", "SDDM", "SDDM"),
    ("sdjs", "SDJS", "SDJS"),
    ("sdjs-2", "SDJS", "SDJS"),
    ("sdmm", "SDMM", "SDMM"),
    ("sdmt", "SDMT", "SDMT"),
    ("sdmu", "SDMU", "SDMU"),
    ("sods", "SODS", "SODS"),
    ("see-my-wife", "See My Wife", "See My Wife"),
    ("sex-for-cash", "Sex for Cash", "Sex for Cash"),
    ("swingers-wife-swap", "Swingers Wife Swap", "Swingers Wife Swap"),
    ("swingers-wife-swap-2", "Swingers Wife Swap", "Swingers Wife Swap"),
    ("trike-patrol", "Trike Patrol", "Trike Patrol"),
    ("try-on-haul", "Try-on haul", "Try-on haul"),
    ("ts-wife-swap", "TS Wife Swap", "TS Wife Swap"),
    ("wife-swap", "wife swap", "wife swap"),
    ("wife-swap-parody", "Wife Swap parody", "Wife Swap parody"),
    ("wifey", "wifey", "wifey"),
)

# Registry entries whose curated site artwork already matches a keyword. The
# cover is resolved at import time so there is one source of truth.
_REGISTRY_COVER_IDS: Dict[str, str] = {
    "adulttime": "adulttime",
    "kawaii": "kawaii",
    "moodyz": "moodyz",
    "naughty-america": "naughtyamerica",
    "new-sensations": "newsensations",
    "onlyfans": "onlyfans",
}

# Curated HTTPS artwork for keywords without a registry row (public Wikimedia
# Commons files, resized to card width). Values are validated below; a keyword
# without artwork simply renders its initial.
_COVERS: Dict[str, str] = {
    "art-nude-photography": "https://upload.wikimedia.org/wikipedia/commons/5/57/Female_nude_by_Charles_Gilhousen.jpg",
    "asian-sex-diary": "https://www.google.com/s2/favicons?domain=asiansexdiary.com&sz=128",
    "asian-sex-diary-2": "https://www.google.com/s2/favicons?domain=asiansexdiary.com&sz=128",
    "bikini-lingerie-try-on": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7b/Lingerie.jpg/960px-Lingerie.jpg",
    "bikini-try-on": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/03/Three_Girls_Surfers_Paradise_in_bikinis.jpg/960px-Three_Girls_Surfers_Paradise_in_bikinis.jpg",
    "body-painting": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/91/Body_painting_-_Emitter.jpg/960px-Body_painting_-_Emitter.jpg",
    "boudoir": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7b/Lingerie.jpg/960px-Lingerie.jpg",
    "candid": "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c9/Albion_Street_blue_door_and_windows_and_woman_with_Yorkshire_Terrier_at_Broadstairs_Kent_England_1.jpg/960px-Albion_Street_blue_door_and_windows_and_woman_with_Yorkshire_Terrier_at_Broadstairs_Kent_England_1.jpg",
    "cosplay": "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d4/Anime_Milwaukee_030826%2C_Woman_1.jpg/960px-Anime_Milwaukee_030826%2C_Woman_1.jpg",
    "creator-exact-apollo-flux": "https://www.google.com/s2/favicons?domain=onlyfans.com&sz=128",
    "czech-av-network": "https://www.google.com/s2/favicons?domain=czechav.com&sz=128",
    "czech-casting": "https://www.google.com/s2/favicons?domain=czechcasting.com&sz=128",
    "czech-game": "https://www.google.com/s2/favicons?domain=czechgame.com&sz=128",
    "czech-streets": "https://www.google.com/s2/favicons?domain=czechstreets.com&sz=128",
    "czech-wife-swap": "https://www.google.com/s2/favicons?domain=czechwifeswap.com&sz=128",
    "first-time-auditions": "https://www.google.com/s2/favicons?domain=firsttimeauditions.com&sz=128",
    "glory-quest": "https://www.google.com/s2/favicons?domain=gloryquest.tv&sz=128",
    "in-the-vip": "https://www.google.com/s2/favicons?domain=inthevip.com&sz=128",
    "intimacy-coaching": "https://upload.wikimedia.org/wikipedia/commons/8/80/KamaSutra24.jpg",
    "jvid": "https://www.google.com/s2/favicons?domain=jvid.com&sz=128",
    "lingerie-patreon": "https://www.google.com/s2/favicons?domain=patreon.com&sz=128",
    "lingerie-try-on-haul": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7b/Lingerie.jpg/960px-Lingerie.jpg",
    "madou-media": "https://www.google.com/s2/favicons?domain=madou.tv&sz=128",
    "mikes-apartment": "https://www.google.com/s2/favicons?domain=mikesapartment.com&sz=128",
    "milfy": "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/dd/Kristi_A_-_Glamour_Model_02.jpg/960px-Kristi_A_-_Glamour_Model_02.jpg",
    "naked-fashion-photography": "https://upload.wikimedia.org/wikipedia/commons/5/53/Olive_Cotton_Fashion_Shot_Cronulla.jpg",
    "nerd-pervert": "https://www.google.com/s2/favicons?domain=nerdpervert.com&sz=128",
    "nude-yoga": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/73/Antoinette_02.jpg/960px-Antoinette_02.jpg",
    "patreon": "https://www.google.com/s2/favicons?domain=patreon.com&sz=128",
    "public-agent": "https://www.google.com/s2/favicons?domain=publicagent.com&sz=128",
    "public-agent-2": "https://www.google.com/s2/favicons?domain=publicagent.com&sz=128",
    "pure-taboo": "https://www.google.com/s2/favicons?domain=puretaboo.com&sz=128",
    "r51": "https://www.google.com/s2/favicons?domain=r51.com&sz=128",
    "rbk": "https://www.google.com/s2/favicons?domain=adulttime.com&sz=128",
    "sdab": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sdde": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sddm": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sdjs": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sdjs-2": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sdmm": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sdmt": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sdmu": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "sods": "https://www.google.com/s2/favicons?domain=sod.co.jp&sz=128",
    "see-my-wife": "https://www.google.com/s2/favicons?domain=seemywife.com&sz=128",
    "sex-for-cash": "https://www.google.com/s2/favicons?domain=sexforcash.com&sz=128",
    "swingers-wife-swap": "https://www.google.com/s2/favicons?domain=wifeswap.com&sz=128",
    "swingers-wife-swap-2": "https://www.google.com/s2/favicons?domain=wifeswap.com&sz=128",
    "trike-patrol": "https://www.google.com/s2/favicons?domain=trikepatrol.com&sz=128",
    "try-on-haul": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/96/Clothes.jpg/960px-Clothes.jpg",
    "ts-wife-swap": "https://www.google.com/s2/favicons?domain=tswifeswap.com&sz=128",
    "wife-swap": "https://www.google.com/s2/favicons?domain=wifeswap.com&sz=128",
    "wife-swap-parody": "https://www.google.com/s2/favicons?domain=wifeswap.com&sz=128",
    "wifey": "https://www.google.com/s2/favicons?domain=wifeys.com&sz=128",
}


def _registry_cover(key: str) -> str:
    site_id = _REGISTRY_COVER_IDS.get(key, "")
    if not site_id:
        return ""
    site = adult_registry.get_site(site_id)
    if site is None:
        return ""
    return adult_registry.cover_url(site)


def _cover_for(key: str) -> str:
    raw = str(_COVERS.get(key, "") or "").strip()
    if raw.startswith("https://"):
        return raw
    return _registry_cover(key)


SELECTED_KEYWORDS: Tuple[Dict[str, Any], ...] = tuple(
    {
        "id": key,
        "label": label,
        "keyword": keyword,
        "cover_url": _cover_for(key),
        "group": "selected",
    }
    for key, label, keyword in _KEYWORD_ROWS
)


def _validate() -> None:
    if len(SELECTED_KEYWORDS) != 59:
        raise RuntimeError(
            f"adult_selected: expected 59 keyword cards, got {len(SELECTED_KEYWORDS)}"
        )
    seen = set()
    for row in SELECTED_KEYWORDS:
        key = row["id"]
        if not key or key in seen:
            raise RuntimeError(f"adult_selected: duplicate card id {key!r}")
        seen.add(key)
        if not row["label"].strip() or not row["keyword"].strip():
            raise RuntimeError(f"adult_selected: empty label or keyword for {key!r}")
        if len(row["keyword"]) > 160:
            raise RuntimeError(f"adult_selected: keyword too long for {key!r}")
        cover = row["cover_url"]
        if cover and not cover.startswith("https://"):
            raise RuntimeError(f"adult_selected: cover is not HTTPS for {key!r}")


_validate()


def get_card(card_id: Any) -> Optional[Dict[str, Any]]:
    key = str(card_id or "").strip().lower()
    for row in SELECTED_KEYWORDS:
        if row["id"] == key:
            return dict(row)
    return None


def payload() -> Dict[str, Any]:
    """Public payload for ``GET /api/adult/selected``.

    No credentials, upstream calls, or user data: the list is static and the
    browser only sends a card id back to the DrunkenSlug browse endpoint.
    """
    items: List[Dict[str, Any]] = []
    for row in SELECTED_KEYWORDS:
        items.append({
            "id": row["id"],
            "label": row["label"],
            "keyword": row["keyword"],
            "cover_url": row["cover_url"],
            "group": row["group"],
            "nzb_ready": True,
        })
    return {
        "ok": True,
        "items": items,
        "total": len(items),
        "title": "Selected Adults Media",
        "note": (
            f"{len(items)} keyword cards \u00B7 Opening a card searches "
            "releases via DrunkenSlug NZB; the keyword is sent as-is."
        ),
    }
