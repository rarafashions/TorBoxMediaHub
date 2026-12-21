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
    "asian-sex-diary": "https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f0/Asa_Akira_at_AVN_Awards_2016_%282%29.jpg/960px-Asa_Akira_at_AVN_Awards_2016_%282%29.jpg",
    "asian-sex-diary-2": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/24/Pornographies_of_Japan.jpg/960px-Pornographies_of_Japan.jpg",
    "bikini-lingerie-try-on": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7b/Lingerie.jpg/960px-Lingerie.jpg",
    "bikini-try-on": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/03/Three_Girls_Surfers_Paradise_in_bikinis.jpg/960px-Three_Girls_Surfers_Paradise_in_bikinis.jpg",
    "body-painting": "https://upload.wikimedia.org/wikipedia/commons/3/33/Deas_Wa-kon-cha-hi-re-ga.jpg",
    "boudoir": "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/4b/Dasha_%2824707525422%29.jpg/960px-Dasha_%2824707525422%29.jpg",
    "candid": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/02/Biograph_Theatre%2C_North_Lincoln_Avenue%2C_Chicago%2C_August_1988%3B_photographer%2C_Jeff_Wassmann.jpg/960px-Biograph_Theatre%2C_North_Lincoln_Avenue%2C_Chicago%2C_August_1988%3B_photographer%2C_Jeff_Wassmann.jpg",
    "cosplay": "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a2/LBCC_2014_-_Loki_and_Friends_%2815239112498%29.jpg/960px-LBCC_2014_-_Loki_and_Friends_%2815239112498%29.jpg",
    "creator-exact-apollo-flux": "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/e4/Self_portrait_of_Edward_Sheriff_Curtis.jpg/960px-Self_portrait_of_Edward_Sheriff_Curtis.jpg",
    "czech-av-network": "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/36/Porn_Set_5.jpg/960px-Porn_Set_5.jpg",
    "czech-casting": "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c1/Sketches_of_women_at_audition_for_the_chorus_at_Delmar_Garden_theater_in_St._Louis%2C_1906.jpg/960px-Sketches_of_women_at_audition_for_the_chorus_at_Delmar_Garden_theater_in_St._Louis%2C_1906.jpg",
    "czech-game": "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/40/Cptvdisplay.jpg/960px-Cptvdisplay.jpg",
    "czech-streets": "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/a7/Prague_%286365119737%29.jpg/960px-Prague_%286365119737%29.jpg",
    "czech-wife-swap": "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/10/PeterFendi_Erotic_Scene.jpg/960px-PeterFendi_Erotic_Scene.jpg",
    "first-time-auditions": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/6e/Montre-moi_du_rose_tournage_2.jpg/960px-Montre-moi_du_rose_tournage_2.jpg",
    "glory-quest": "https://thumb.wikimedia.org/wikipedia/commons/thumb/e/ec/AKB48_20090703_Japan_Expo_52.jpg/960px-AKB48_20090703_Japan_Expo_52.jpg",
    "in-the-vip": "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c0/1_times_square_night_2013.jpg/960px-1_times_square_night_2013.jpg",
    "intimacy-coaching": "https://upload.wikimedia.org/wikipedia/commons/8/80/KamaSutra24.jpg",
    "jvid": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/51/Akari_Asahina_13.jpg/960px-Akari_Asahina_13.jpg",
    "lingerie-patreon": "https://upload.wikimedia.org/wikipedia/commons/f/f5/Marilyn_Monroe._Earl_Moran.jpg",
    "lingerie-try-on-haul": "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b6/Souk_in_Tunisia_1.jpg/960px-Souk_in_Tunisia_1.jpg",
    "madou-media": "https://thumb.wikimedia.org/wikipedia/commons/thumb/c/c6/Multi-camera_video_production_setup.jpg/960px-Multi-camera_video_production_setup.jpg",
    "mikes-apartment": "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/80/2019.07.10_metro_California-housing_Blog-post_related.webp/960px-2019.07.10_metro_California-housing_Blog-post_related.webp",
    "milfy": "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/81/Jennifer_Coolidge_-_Cropped.jpg/960px-Jennifer_Coolidge_-_Cropped.jpg",
    "naked-fashion-photography": "https://upload.wikimedia.org/wikipedia/commons/5/53/Olive_Cotton_Fashion_Shot_Cronulla.jpg",
    "nerd-pervert": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/08/Nerd_11.jpg/960px-Nerd_11.jpg",
    "nude-yoga": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/73/Antoinette_02.jpg/960px-Antoinette_02.jpg",
    "patreon": "https://thumb.wikimedia.org/wikipedia/commons/thumb/5/54/MrBeast_2023.jpg/960px-MrBeast_2023.jpg",
    "public-agent": "https://thumb.wikimedia.org/wikipedia/commons/thumb/4/44/Prague_07-2016_View_from_Old_Town_Hall_Tower_img3.jpg/960px-Prague_07-2016_View_from_Old_Town_Hall_Tower_img3.jpg",
    "public-agent-2": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/94/Interview_Radio_4_%286840565867%29.jpg/960px-Interview_Radio_4_%286840565867%29.jpg",
    "pure-taboo": "https://upload.wikimedia.org/wikipedia/commons/0/09/FYN_04.jpg",
    "r51": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/25/BigComboTrailer.jpg/960px-BigComboTrailer.jpg",
    "rbk": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2f/Hollywood_sign_%288485145044%29.jpg/960px-Hollywood_sign_%288485145044%29.jpg",
    "sdab": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/90/Ax10akb18_%28cropped%29.jpg/960px-Ax10akb18_%28cropped%29.jpg",
    "sdde": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2b/2019.01.26%E3%80%8C%E7%AC%AC14%E5%9B%9E_KKBOX_MUSIC_AWARDS_in_Taiwan%E3%80%8D%E4%B9%83%E6%9C%A8%E5%9D%8246_%40%E5%8F%B0%E5%8C%97%E5%B0%8F%E5%B7%A8%E8%9B%8B_%2846830410112%29.jpg/960px-2019.01.26%E3%80%8C%E7%AC%AC14%E5%9B%9E_KKBOX_MUSIC_AWARDS_in_Taiwan%E3%80%8D%E4%B9%83%E6%9C%A8%E5%9D%8246_%40%E5%8F%B0%E5%8C%97%E5%B0%8F%E5%B7%A8%E8%9B%8B_%2846830410112%29.jpg",
    "sddm": "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/19/SKE48%E3%80%81%E6%B8%8B%E8%B0%B7%E3%81%AE%E3%81%A9%E7%9C%9F%E3%82%93%E4%B8%AD%E3%81%AB%E6%9C%9F%E9%96%93%E9%99%90%E5%AE%9A%E3%82%AB%E3%83%95%E3%82%A7%E3%82%92%E3%82%AA%E3%83%BC%E3%83%97%E3%83%B3_03.jpg/960px-SKE48%E3%80%81%E6%B8%8B%E8%B0%B7%E3%81%AE%E3%81%A9%E7%9C%9F%E3%82%93%E4%B8%AD%E3%81%AB%E6%9C%9F%E9%96%93%E9%99%90%E5%AE%9A%E3%82%AB%E3%83%95%E3%82%A7%E3%82%92%E3%82%AA%E3%83%BC%E3%83%97%E3%83%B3_03.jpg",
    "sdjs": "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/df/161006_AMN_%EB%B9%85_%EC%BD%98%EC%84%9C%ED%8A%B8_-_%EB%AA%A8%EB%8B%9D%EA%B5%AC%EB%AC%B4%EC%8A%A4%EB%A9%94_16_%EC%9A%B0%ED%83%80%EC%B9%B4%ED%83%80_%EC%83%88%ED%84%B0%EB%8D%B0%EC%9D%B4%EB%82%98%EC%9D%B4%ED%8A%B8_%EC%A7%81%EC%BA%A0_by_DaftTaengk_3m50s.jpg/960px-161006_AMN_%EB%B9%85_%EC%BD%98%EC%84%9C%ED%8A%B8_-_%EB%AA%A8%EB%8B%9D%EA%B5%AC%EB%AC%B4%EC%8A%A4%EB%A9%94_16_%EC%9A%B0%ED%83%80%EC%B9%B4%ED%83%80_%EC%83%88%ED%84%B0%EB%8D%B0%EC%9D%B4%EB%82%98%EC%9D%B4%ED%8A%B8_%EC%A7%81%EC%BA%A0_by_DaftTaengk_3m50s.jpg",
    "sdjs-2": "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/33/Hinatazaka46_members_at_Yokohama_Stadium.jpg/960px-Hinatazaka46_members_at_Yokohama_Stadium.jpg",
    "sdmm": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/99/NMB48_Theater_entrance_20110112.jpg/960px-NMB48_Theater_entrance_20110112.jpg",
    "sdmt": "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b1/Sakura_Gakuin_Exclusive_Interview_with_Japanese_Station_1m48s.jpg/960px-Sakura_Gakuin_Exclusive_Interview_with_Japanese_Station_1m48s.jpg",
    "sdmu": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/03/Bashkirtseff_-_In_the_Studio.jpg/960px-Bashkirtseff_-_In_the_Studio.jpg",
    "sods": "https://thumb.wikimedia.org/wikipedia/commons/thumb/8/84/MDR_Kripo_live.jpg/960px-MDR_Kripo_live.jpg",
    "see-my-wife": "https://thumb.wikimedia.org/wikipedia/commons/thumb/0/07/Kustodiev_Merchants_Wife.jpg/960px-Kustodiev_Merchants_Wife.jpg",
    "sex-for-cash": "https://thumb.wikimedia.org/wikipedia/commons/thumb/f/f5/Toulouse-Lautrec_Prostitutes_DMA.jpg/960px-Toulouse-Lautrec_Prostitutes_DMA.jpg",
    "swingers-wife-swap": "https://thumb.wikimedia.org/wikipedia/commons/thumb/d/d1/Peter_Fendi_scene_erotique.jpg/960px-Peter_Fendi_scene_erotique.jpg",
    "swingers-wife-swap-2": "https://thumb.wikimedia.org/wikipedia/commons/thumb/7/7f/Antwerp_Pride_2025_at_Jordaenskaai_04.jpg/960px-Antwerp_Pride_2025_at_Jordaenskaai_04.jpg",
    "trike-patrol": "https://thumb.wikimedia.org/wikipedia/commons/thumb/1/1e/Tricycle.yellow.arp.jpg/960px-Tricycle.yellow.arp.jpg",
    "try-on-haul": "https://thumb.wikimedia.org/wikipedia/commons/thumb/9/96/Clothes.jpg/960px-Clothes.jpg",
    "ts-wife-swap": "https://upload.wikimedia.org/wikipedia/commons/b/bc/TransgenreatParis2005.JPG",
    "wife-swap": "https://thumb.wikimedia.org/wikipedia/commons/thumb/6/63/Hindu_wedding_rituals_b_%28cropped%29.jpg/960px-Hindu_wedding_rituals_b_%28cropped%29.jpg",
    "wife-swap-parody": "https://thumb.wikimedia.org/wikipedia/commons/thumb/3/3e/Paparazzi_La_Dolce_Vita.jpg/960px-Paparazzi_La_Dolce_Vita.jpg",
    "wifey": "https://thumb.wikimedia.org/wikipedia/commons/thumb/2/2d/Wed-dress-001.jpg/960px-Wed-dress-001.jpg",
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
