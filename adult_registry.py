"""Declarative registry for adult studios, networks and platforms.

The registry is the stable identity layer for Adults Media Finder.  It does not
scrape sites and it never stores media: every entry only says *who* publishes
the release, which ThePornDB endpoint can resolve its metadata, and — when the
site exposes one — the public search URL :mod:`adult_site_search` may read.

Rules that keep the surface safe:

- IDs are stable ASCII slugs.  The API only accepts these IDs; free-form site
  names never reach an upstream request.
- ``tpdb_name`` was verified against ``GET /sites`` for every entry.  Entries
  stay disabled (``metadata_ready`` false) when no verified name exists.
- ``tpdb_site_operation`` is only set for container brands (networks and
  platforms) whose own site row has no scenes.  ``Network`` makes ThePornDB
  include the brand's child sites, so Reality Kings, Mofos, OnlyFans and
  ManyVids return metadata instead of an empty page.
- ``search`` is present only for sites whose public result page was verified
  to be readable without JavaScript, a login or Cloudflare.  Sites without it
  are reported as ``manual_only`` and the UI offers their official URL.
- ``content`` is limited to categories the app already understands:
  ``english_adult`` and ``jav``.  Indo releases stay in Smart Indo Finder.
- The registry is read-only and contains no credentials, URLs with tokens or
  user data.  Domains are canonical public origins for display only.
"""

from typing import Any, Dict, List, Optional, Tuple
import re

CONTENT_LABELS: Dict[str, str] = {
    "english_adult": "English Adult",
    "jav": "JAV",
}

KIND_LABELS: Dict[str, str] = {
    "network": "Jaringan",
    "studio": "Studio",
    "platform": "Platform",
    "tube": "Situs tube",
}

_CONTENT_KEYS = frozenset(CONTENT_LABELS)
_KIND_KEYS = frozenset(KIND_LABELS)
TPDB_SITE_OPERATIONS = frozenset(
    {"Network", "Parent", "Site", "Site/Network", "Site/Parent", "Site/Parent/Network"}
)


SITES: Tuple[Dict[str, Any], ...] = (
    # --- English Adult: networks and studios ---------------------------------
    {
        "id": "brazzers",
        "label": "Brazzers",
        "network": "Aylo",
        "content": "english_adult",
        "kind": "network",
        "domains": ("brazzers.com",),
        "aliases": ("Brazzers Network",),
        "tpdb_name": "Brazzers",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "realitykings",
        "label": "Reality Kings",
        "network": "Aylo",
        "content": "english_adult",
        "kind": "network",
        "domains": ("realitykings.com",),
        "aliases": ("RealityKings",),
        "tpdb_name": "Reality Kings",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "reality"),
        "note": "",
    },
    {
        "id": "mofos",
        "label": "Mofos",
        "network": "Aylo",
        "content": "english_adult",
        "kind": "network",
        "domains": ("mofos.com",),
        "aliases": ("MOFOS",),
        "tpdb_name": "Mofos",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "amateur"),
        "note": "",
    },
    {
        "id": "twistys",
        "label": "Twistys",
        "network": "Aylo",
        "content": "english_adult",
        "kind": "network",
        "domains": ("twistys.com",),
        "aliases": ("Twistys Network",),
        "tpdb_name": "Twistys",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "lesbian"),
        "note": "",
    },
    {
        "id": "babes",
        "label": "Babes",
        "network": "Aylo",
        "content": "english_adult",
        "kind": "network",
        "domains": ("babes.com",),
        "aliases": ("Babes Network",),
        "tpdb_name": "Babes",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "glamour"),
        "note": "",
    },
    {
        "id": "digitalplayground",
        "label": "Digital Playground",
        "network": "Aylo",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("digitalplayground.com",),
        "aliases": ("DP",),
        "tpdb_name": "Digital Playground",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "naughtyamerica",
        "label": "Naughty America",
        "network": "Naughty America",
        "content": "english_adult",
        "kind": "network",
        "domains": ("naughtyamerica.com",),
        "aliases": ("Naughty America Network",),
        "tpdb_name": "Naughty America",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "bangbros",
        "label": "Bang Bros",
        "network": "Bang Bros",
        "content": "english_adult",
        "kind": "network",
        "domains": ("bangbros.com",),
        "aliases": ("BangBros", "Bang Bros Network"),
        "tpdb_name": "Bang Bros",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "teamskeet",
        "label": "Team Skeet",
        "network": "Team Skeet",
        "content": "english_adult",
        "kind": "network",
        "domains": ("teamskeet.com",),
        "aliases": ("TeamSkeet",),
        "tpdb_name": "Team Skeet",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "search": {
            "url": "https://www.teamskeet.com/search?filter={query}",
            "browse": "https://www.teamskeet.com/movies",
            "page_param": "page",
        },
        "note": "",
    },
    {
        "id": "vixen",
        "label": "Vixen",
        "network": "Vixen Media Group",
        "content": "english_adult",
        "kind": "network",
        "domains": ("vixen.com",),
        "aliases": ("VIXEN",),
        "tpdb_name": "Vixen",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "glamour"),
        "note": "",
    },
    {
        "id": "blacked",
        "label": "Blacked",
        "network": "Vixen Media Group",
        "content": "english_adult",
        "kind": "network",
        "domains": ("blacked.com",),
        "aliases": ("Blacked Raw",),
        "tpdb_name": "Blacked",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "tushy",
        "label": "Tushy",
        "network": "Vixen Media Group",
        "content": "english_adult",
        "kind": "network",
        "domains": ("tushy.com",),
        "aliases": ("Tushy Raw",),
        "tpdb_name": "Tushy",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "anal"),
        "note": "",
    },
    {
        "id": "deeper",
        "label": "Deeper",
        "network": "Vixen Media Group",
        "content": "english_adult",
        "kind": "network",
        "domains": ("deeper.com",),
        "aliases": (),
        "tpdb_name": "Deeper",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "adulttime",
        "label": "Adult Time",
        "network": "Adult Time",
        "content": "english_adult",
        "kind": "platform",
        "domains": ("adulttime.com",),
        "aliases": ("AdultTime",),
        "tpdb_name": "Adult Time",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("platform", "studio"),
        "note": "Platform multi-studio; metadata mengikuti judul adegan.",
    },
    {
        "id": "fantasymassage",
        "label": "Fantasy Massage",
        "network": "Adult Time",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("fantasymassage.com",),
        "aliases": ("FantasyMassage",),
        "tpdb_name": "Fantasy Massage",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "massage"),
        "note": "",
    },
    {
        "id": "girlsway",
        "label": "Girlsway",
        "network": "Adult Time",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("girlsway.com",),
        "aliases": ("Girl Swag",),
        "tpdb_name": "Girlsway",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "lesbian"),
        "note": "",
    },
    {
        "id": "sweetheartvideo",
        "label": "Sweetheart Video",
        "network": "Adult Time",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("sweetheartvideo.com",),
        "aliases": ("Sweetheart",),
        "tpdb_name": "Sweetheart Video",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "lesbian"),
        "note": "",
    },
    {
        "id": "elegantangel",
        "label": "Elegant Angel",
        "network": "Elegant Angel",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("elegantangel.com",),
        "aliases": ("ElegantAngel",),
        "tpdb_name": "Elegant Angel",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "evilangel",
        "label": "Evil Angel",
        "network": "Evil Angel",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("evilangel.com",),
        "aliases": ("EvilAngel",),
        "tpdb_name": "Evil Angel",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "julesjordan",
        "label": "Jules Jordan",
        "network": "Jules Jordan",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("julesjordan.com",),
        "aliases": ("JulesJordan",),
        "tpdb_name": "Jules Jordan",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "kink",
        "label": "Kink",
        "network": "Kink",
        "content": "english_adult",
        "kind": "network",
        "domains": ("kink.com",),
        "aliases": ("Kink.com",),
        "tpdb_name": "Kink",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "fetish", "bdsm"),
        "note": "Katalog mencakup beberapa genre: lesbian, gay, trans, dan fetish.",
    },
    {
        "id": "playboyplus",
        "label": "Playboy Plus",
        "network": "Playboy",
        "content": "english_adult",
        "kind": "network",
        "domains": ("playboyplus.com",),
        "aliases": ("PlayboyPlus", "Playboy Plus"),
        "tpdb_name": "Playboy Plus",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "glamour"),
        "note": "",
    },
    {
        "id": "onlyfans",
        "label": "OnlyFans",
        "network": "OnlyFans",
        "content": "english_adult",
        "kind": "platform",
        "domains": ("onlyfans.com",),
        "aliases": ("Only Fans",),
        "tpdb_name": "OnlyFans",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("platform", "creator"),
        "note": "Metadata per kreator bervariasi; tidak semua unggahan masuk ThePornDB.",
    },
    {
        "id": "manyvids",
        "label": "ManyVids",
        "network": "ManyVids",
        "content": "english_adult",
        "kind": "platform",
        "domains": ("manyvids.com",),
        "aliases": ("Many Vids",),
        "tpdb_name": "ManyVids",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("platform", "creator"),
        "note": "Metadata per kreator bervariasi; tidak semua unggahan masuk ThePornDB.",
    },
    {
        "id": "scoreland",
        "label": "Scoreland",
        "network": "Scoreland",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("scoreland.com", "pornmegaload.com"),
        "aliases": ("Score Land", "PornMegaLoad"),
        "tpdb_name": "Scoreland",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "bbw"),
        "note": "",
    },
    {
        "id": "private",
        "label": "Private",
        "network": "Private",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("private.com",),
        "aliases": ("Private Media Group",),
        "tpdb_name": "Private",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "european"),
        "search": {
            "url": "https://www.private.com/search.php?query={query}",
            "browse": "https://www.private.com/scenes",
            "page_param": "page",
        },
        "note": "",
    },
    {
        "id": "dorcel",
        "label": "Dorcel",
        "network": "Dorcel",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("dorcel.com",),
        "aliases": ("Marc Dorcel",),
        "tpdb_name": "Dorcel",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "european"),
        "note": "",
    },
    {
        "id": "21sextury",
        "label": "21Sextury",
        "network": "21Sextury",
        "content": "english_adult",
        "kind": "network",
        "domains": ("21sextury.com",),
        "aliases": ("21 Sextury",),
        "tpdb_name": "21Sextury",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "european"),
        "note": "",
    },
    {
        "id": "ddfnetwork",
        "label": "DDF Network",
        "network": "DDF Network",
        "content": "english_adult",
        "kind": "network",
        "domains": ("ddfnetwork.com",),
        "aliases": ("DDF",),
        "tpdb_name": "DDF Network",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "european"),
        "note": "",
    },
    {
        "id": "wicked",
        "label": "Wicked",
        "network": "Wicked",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("wicked.com",),
        "aliases": ("Wicked Pictures",),
        "tpdb_name": "Wicked",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "parody"),
        "note": "",
    },
    {
        "id": "newsensations",
        "label": "New Sensations",
        "network": "New Sensations",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("newsensations.com",),
        "aliases": ("NewSensations",),
        "tpdb_name": "New Sensations",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "milehighmedia",
        "label": "Mile High Media",
        "network": "Mile High Media",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("milehighmedia.com",),
        "aliases": ("Mile High",),
        "tpdb_name": "Mile High Media",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "hardx",
        "label": "Hard X",
        "network": "XEmpire",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("hardx.com", "xempire.com"),
        "aliases": ("HardX",),
        "tpdb_name": "Hard X",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "xempire",
        "label": "XEmpire",
        "network": "XEmpire",
        "content": "english_adult",
        "kind": "network",
        "domains": ("xempire.com",),
        "aliases": ("X Empire",),
        "tpdb_name": "XEmpire",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "burningangel",
        "label": "Burning Angel",
        "network": "Burning Angel",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("burningangel.com",),
        "aliases": ("BurningAngel",),
        "tpdb_name": "Burning Angel",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "alt"),
        "note": "",
    },
    {
        "id": "cherrypimps",
        "label": "Cherry Pimps",
        "network": "Cherry Pimps",
        "content": "english_adult",
        "kind": "network",
        "domains": ("cherrypimps.com",),
        "aliases": ("CherryPimps",),
        "tpdb_name": "Cherry Pimps",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "search": {
            "url": "https://cherrypimps.com/search.php?query={query}",
            "browse": "https://cherrypimps.com/trailers",
            "page_param": "page",
        },
        "note": "",
    },
    {
        "id": "pornpros",
        "label": "Porn Pros",
        "network": "Porn Pros",
        "content": "english_adult",
        "kind": "network",
        "domains": ("pornpros.com",),
        "aliases": ("PornPros",),
        "tpdb_name": "Porn Pros",
        "tpdb_endpoint": "scenes",
        "tpdb_site_operation": "Network",
        "tags": ("paysite", "studio"),
        "note": "",
    },
    {
        "id": "trueanal",
        "label": "True Anal",
        "network": "True Anal",
        "content": "english_adult",
        "kind": "studio",
        "domains": ("trueanal.com",),
        "aliases": ("TrueAnal",),
        "tpdb_name": "True Anal",
        "tpdb_endpoint": "scenes",
        "tags": ("paysite", "anal"),
        "note": "",
    },
    # --- English Adult: public tube sites -----------------------------------
    # A tube site has no ThePornDB site row, so it never claims metadata
    # readiness.  Selecting one searches DrunkenSlug with ``ds_query`` (the
    # brand word that appears in release names) instead of the site itself;
    # ``site_public`` only exposes the resulting boolean as ``nzb_ready``.
    {
        "id": "eporner",
        "label": "Eporner",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("eporner.com",),
        "aliases": ("EPORNER",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "Eporner",
        "note": "",
    },
    {
        "id": "pornhub",
        "label": "Pornhub",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("pornhub.com",),
        "aliases": ("PornHub", "Porn Hub"),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "Pornhub",
        "note": "",
    },
    {
        "id": "xhamster",
        "label": "XHamster",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("xhamster.com",),
        "aliases": ("xHamster",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "XHamster",
        "note": "",
    },
    {
        "id": "xvideos",
        "label": "XVideos",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("xvideos.com",),
        "aliases": ("xVideos",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "XVideos",
        "note": "",
    },
    {
        "id": "xnxx",
        "label": "XNXX",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("xnxx.com",),
        "aliases": ("XNNX",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "XNXX",
        "note": "",
    },
    {
        "id": "youporn",
        "label": "YouPorn",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("youporn.com",),
        "aliases": ("You Porn",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "YouPorn",
        "note": "",
    },
    {
        "id": "youjizz",
        "label": "YouJizz",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("youjizz.com",),
        "aliases": ("You Jizz",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "YouJizz",
        "note": "",
    },
    {
        "id": "xxxymovies",
        "label": "XXXyMovies",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("xxxymovies.com",),
        "aliases": ("XXXY Movies",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "XXXymovies",
        "note": "",
    },
    {
        "id": "sunporno",
        "label": "SunPorno",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("sunporno.com",),
        "aliases": ("Sun Porno",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "SunPorno",
        "note": "",
    },
    {
        "id": "beeg",
        "label": "Beeg",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("beeg.com",),
        "aliases": ("BEEG",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "Beeg",
        "note": "",
    },
    {
        "id": "spankbang",
        "label": "SpankBang",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("spankbang.com",),
        "aliases": ("Spank Bang",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "SpankBang",
        "note": "",
    },
    {
        "id": "redtube",
        "label": "RedTube",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("redtube.com",),
        "aliases": ("Red Tube",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "RedTube",
        "note": "",
    },
    {
        "id": "dr_tuber",
        "label": "DrTuber",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("drtuber.com",),
        "aliases": ("Dr. Tuber", "Dr Tuber"),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "DrTuber",
        "note": "",
    },
    {
        "id": "porntrex",
        "label": "Porntrex",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("porntrex.com",),
        "aliases": ("Porn Trex",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "Porntrex",
        "note": "",
    },
    {
        "id": "hdzog",
        "label": "HDZog",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("hdzog.com",),
        "aliases": ("HD Zog",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "HDZog",
        "note": "",
    },
    {
        "id": "pornhat",
        "label": "PornHat",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("pornhat.com",),
        "aliases": ("Porn Hat",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "PornHat",
        "note": "",
    },
    {
        "id": "hqporner",
        "label": "HQPorner",
        "content": "english_adult",
        "kind": "tube",
        "domains": ("hqporner.com",),
        "aliases": ("HQ Porner",),
        "tpdb_name": "",
        "tpdb_endpoint": "scenes",
        "tags": ("tube",),
        "ds_query": "HQPorner",
        "note": "",
    },
    # --- JAV: studios and label sites ---------------------------------------
    {
        "id": "s1",
        "label": "S1 NO.1 STYLE",
        "network": "S1",
        "content": "jav",
        "kind": "studio",
        "domains": ("s1s1s1.com",),
        "aliases": ("S1", "S1 No.1 Style", "S1NO1STYLE"),
        "tpdb_name": "S1 NO.1 STYLE",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "moodyz",
        "label": "Moodyz",
        "network": "Moodyz",
        "content": "jav",
        "kind": "studio",
        "domains": ("moodyz.com",),
        "aliases": ("MOODYZ",),
        "tpdb_name": "Moodyz",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "ideapocket",
        "label": "Idea Pocket",
        "network": "Idea Pocket",
        "content": "jav",
        "kind": "studio",
        "domains": ("ideapocket.com",),
        "aliases": ("IdeaPocket", "IP"),
        "tpdb_name": "Idea Pocket",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "madonna",
        "label": "Madonna",
        "network": "Madonna",
        "content": "jav",
        "kind": "studio",
        "domains": ("madonna-av.com",),
        "aliases": ("MADONNA",),
        "tpdb_name": "Madonna",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "mature"),
        "note": "",
    },
    {
        "id": "faleno",
        "label": "Faleno",
        "network": "Faleno",
        "content": "jav",
        "kind": "studio",
        "domains": ("faleno.jp",),
        "aliases": ("FALENO",),
        "tpdb_name": "Faleno",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "kawaii",
        "label": "Kawaii",
        "network": "Kawaii",
        "content": "jav",
        "kind": "studio",
        "domains": ("kawaiikawaii.jp",),
        "aliases": ("Kawaii Kawaii",),
        "tpdb_name": "Kawaii",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "muku",
        "label": "Muku",
        "network": "Muku",
        "content": "jav",
        "kind": "studio",
        "domains": ("muku.tv",),
        "aliases": ("MUKU",),
        "tpdb_name": "Muku",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "ebod",
        "label": "E-BODY",
        "network": "E-BODY",
        "content": "jav",
        "kind": "studio",
        "domains": ("ebody.com",),
        "aliases": ("E-Body", "EBODY"),
        "tpdb_name": "E-BODY",
        "tpdb_endpoint": "jav",
        "tags": ("jav", "studio"),
        "note": "",
    },
    {
        "id": "tokyohot",
        "label": "Tokyo Hot",
        "network": "Tokyo Hot",
        "content": "jav",
        "kind": "studio",
        "domains": ("tokyohot.com",),
        "aliases": ("TokyoHot", "Tokyo-Hot"),
        "tpdb_name": "Tokyo Hot",
        "tpdb_endpoint": "scenes",
        "tags": ("jav", "amateur"),
        "note": "",
    },
    {
        "id": "caribbeancom",
        "label": "Caribbeancom",
        "network": "Caribbeancom",
        "content": "jav",
        "kind": "studio",
        "domains": ("caribbeancom.com",),
        "aliases": ("Caribbean Com",),
        "tpdb_name": "Caribbeancom",
        "tpdb_endpoint": "scenes",
        "tags": ("jav", "amateur"),
        "note": "",
    },
    {
        "id": "1pondo",
        "label": "1Pondo",
        "network": "1Pondo",
        "content": "jav",
        "kind": "studio",
        "domains": ("1pondo.tv",),
        "aliases": ("1 Pondo", "1Pondo TV"),
        "tpdb_name": "1Pondo",
        "tpdb_endpoint": "scenes",
        "tags": ("jav", "amateur"),
        "note": "",
    },
    {
        "id": "heyzo",
        "label": "HEYZO",
        "network": "HEYZO",
        "content": "jav",
        "kind": "studio",
        "domains": ("heyzo.com",),
        "aliases": ("Heyzo",),
        "tpdb_name": "HEYZO",
        "tpdb_endpoint": "scenes",
        "tags": ("jav", "amateur"),
        "note": "",
    },
)


SOURCE_LABELS: Dict[str, str] = {
    "direct_full": "Video penuh via halaman resmi (yt-dlp/aria2c)",
    "trailer": "Trailer/sampel resmi + TorBox",
    "torbox": "TorBox cached/NZB/torrent",
    "mixed": "TorBox + trailer resmi bila tersedia",
}

SOURCE_NOTES: Dict[str, str] = {
    "direct_full": (
        "Halaman resmi situs ini sudah terbukti memberi stream video penuh yang "
        "bisa dianalisis yt-dlp. TorBox cached tetap pilihan pertama."
    ),
    "trailer": (
        "Situs ini hanya memberi trailer/sampel resmi. Unduhan penuh bergantung "
        "pada TorBox cached, NZB lengkap, atau torrent uncached."
    ),
    "torbox": (
        "Tidak ada halaman resmi registry yang bisa diprobe. Sumber penuh "
        "bergantung pada TorBox cached, NZB lengkap, atau torrent uncached."
    ),
    "mixed": (
        "Sumber penuh bergantung pada TorBox cached/NZB/torrent; trailer resmi "
        "ditampilkan bila ThePornDB menyediakannya."
    ),
}

# Covers are public CDN assets published by ThePornDB for each site row.  They
# are curated here (like the rest of the registry) so the grid renders without
# 50 upstream lookups.  Only HTTPS URLs are accepted.
_SITE_COVERS: Dict[str, str] = {
    "brazzers": "https://cdn.theporndb.net/sites/8c/8f/b1/659bf8dbf50583a8cbedfff00f89672/poster/poster.jpg",
    "realitykings": "https://cdn.theporndb.net/sites/61/d1/2b/0dea2e5dac951736d7b1783e2842765/poster/poster.jpg",
    "mofos": "https://cdn.theporndb.net/sites/4f/f4/71/d80ea9d3274c7238e3dad3ee807a971/poster/Mofos.png",
    "twistys": "https://cdn.theporndb.net/sites/14/6a/e8/1ab3ef2ed7d3dee15bf7db074975b2c/poster/poster.jpg",
    "babes": "https://cdn.theporndb.net/sites/4a/cd/48/8bb154df4d1bfa3d21d583ba21bf1e6/poster/poster.jpg",
    "digitalplayground": "https://cdn.theporndb.net/sites/a7/cc/29/dda0cdb81165207f395f47539b0702e/poster/poster.jpg",
    "naughtyamerica": "https://cdn.theporndb.net/sites/4d/bc/1c/3879e482a2945c64dcf97b26e93a2dc/poster/poster.jpg",
    "bangbros": "https://cdn.theporndb.net/sites/29/74/cc/17683387be6884919803efcb2c2a42c/poster/bangbros-poster.jpg",
    "teamskeet": "https://cdn.theporndb.net/sites/92/af/f4/9168b9ffc9b7fa50683f671a5061a80/poster/poster.jpg",
    "vixen": "https://cdn.theporndb.net/sites/7b/46/51/38b286d58db5f1b6d6b2a7bccc10e41/poster/01J4FSKP3KZTWQ0H099P5TJXPN.png",
    "blacked": "https://cdn.theporndb.net/sites/39/ba/42/4c362d9c57a2129d675f5157877e352/poster/poster.jpg",
    "tushy": "https://cdn.theporndb.net/sites/ce/6b/fd/6970d531c4f80526abba7e3112a0b6a/poster/tushy-poster.jpg",
    "deeper": "https://cdn.theporndb.net/sites/fb/64/6f/911ad7006dc6cd3420a143ebbe68106/poster/deeper-poster.jpg",
    "adulttime": "https://cdn.theporndb.net/sites/a0/2c/09/4533541781d54e9a7b9f1073de599bb/poster/01HYRTE9GCX9SAB3RSTJN6SRP0.jpg",
    "fantasymassage": "https://cdn.theporndb.net/sites/f7/ea/8f/00a4cb43c37f2dce95dbd776e434cdb/poster/fantasymassage-poster.jpg",
    "girlsway": "https://cdn.theporndb.net/sites/3c/ee/4f/ddbb6c09d1a0ff3b4bfab6dfe28d0f3/poster/mark.jpg",
    "sweetheartvideo": "https://cdn.theporndb.net/sites/9c/2f/4b/90abcd6e644b235b057325c600c08f3/poster/poster.jpg",
    "elegantangel": "https://cdn.theporndb.net/sites/dc/30/42/5a7cd5338592aa310a836f1d5ecebb4/poster/poster.jpg",
    "evilangel": "https://cdn.theporndb.net/sites/f9/3c/10/e180030df9256132cdbe5f45d14c859/poster/evilangel-poster.jpg",
    "julesjordan": "https://cdn.theporndb.net/sites/a1/4b/ed/4aa873bb939df8db8fbdaf51f5fd94c/poster/poster.jpg",
    "kink": "https://cdn.theporndb.net/sites/c8/c3/4d/0f370203c74ae7a99c033c75c46243c/poster/poster.jpg",
    "playboyplus": "https://cdn.theporndb.net/sites/e4/93/dc/12a824f2e5de8c42fbd7c1c27e472dc/poster/playboyplus-poster.jpg",
    "onlyfans": "https://cdn.theporndb.net/sites/9c/03/66/5c8aed64e7654e28db4f9585d031946/poster/01J92G70DC12Q5RR94YSPREKSF.png",
    "manyvids": "https://cdn.theporndb.net/sites/fd/65/a4/afcbd802a3c8e6a17850d012d6178a5/poster/manyvids-poster.jpg",
    "scoreland": "https://cdn.theporndb.net/sites/3e/97/de/88b99ab4639a5d86fba009b183314ff/poster/scoreland-poster.jpg",
    "private": "https://cdn.theporndb.net/sites/48/ec/93/c568f9aa3e25c4875aaf25c7c272cf3/poster/poster.jpg",
    "dorcel": "https://cdn.theporndb.net/sites/6e/17/bf/6c765c6554ad15aed35a39d11f4871c/poster/dorcel-poster.jpg",
    "21sextury": "https://cdn.theporndb.net/sites/58/38/ad/0d7f8d833ded24181bc9ebc804b554e/poster/21sextury-poster.jpg",
    "ddfnetwork": "https://cdn.theporndb.net/sites/91/4e/b0/a240cedf50cad6f0a15d1390aa6f415/poster/poster.jpg",
    "wicked": "https://cdn.theporndb.net/sites/bc/6f/5a/9fe01ac2e5c54c1f8bde99e76a9ded5/poster/01HSXXRC35BC7BHWPF3CVB18DD.jpg",
    "newsensations": "https://cdn.theporndb.net/sites/da/76/58/a6e4bbe63a94bfd508ef4a689eb23eb/poster/01HT3RZ00C1ZA8YSAJBVFFT2XF.png",
    "milehighmedia": "https://cdn.theporndb.net/sites/e9/22/de/8ed6c859ac4e747d46d2af34c72a7a7/poster/01HTBVM3A3NDYJJW1FHMWQHJ70.png",
    "hardx": "https://cdn.theporndb.net/sites/6a/cb/f3/eea4e0271ab7ec4b4553f6e60de2f5d/poster/hardx-poster.jpg",
    "xempire": "https://cdn.theporndb.net/sites/d9/4c/6a/5c598890203117f308a02b0f20b6d2c/poster/01HSXZ9WEY1VJX5RRCQWX8CC90.jpg",
    "burningangel": "https://cdn.theporndb.net/sites/0d/f5/5c/94583ef0d57ceed597bf5247f2a02e2/poster/burningangel-poster.jpg",
    "cherrypimps": "https://cdn.theporndb.net/sites/db/cf/65/cb5d4793f2d96925beab12859a521fb/poster/01HT5TEYTJ3Y3N4BYGVW98BK8F.png",
    "pornpros": "https://cdn.theporndb.net/sites/23/e2/2e/e1c9a406de1e78f9bfaa6f86bd08973/poster/poster.jpg",
    "trueanal": "https://cdn.theporndb.net/sites/37/7e/67/0a5c5aa0e776cc9e5eee3d5db38d77d/poster/poster.jpg",
    "s1": "https://cdn.theporndb.net/sites/a6/30/35/c91273c862c48b22b9e5ce2ce9dc7da/poster/s1no1style-poster.jpg",
    "moodyz": "https://cdn.theporndb.net/sites/95/e5/09/3e9d50e8fda9a50c0255448afa88a16/poster/moodyz-poster.jpg",
    "madonna": "https://cdn.theporndb.net/sites/0f/de/b6/9fc3424bf9d407dc11031ff33ebb433/favicon/madonna-logo.png",
    "faleno": "https://cdn.theporndb.net/sites/73/f7/96/f20b98bbc4925d4ccdb854794614b41/poster/faleno-poster.jpg",
    "kawaii": "https://cdn.theporndb.net/sites/a1/98/dd/e3f0d62131857feac8f233182ff3438/favicon/kawaii-logo.png",
    "tokyohot": "https://cdn.theporndb.net/sites/c6/e2/fc/9a05ce94e90175f94d197df51f6eac0/favicon/tokyohot-logo.png",
    "caribbeancom": "https://cdn.theporndb.net/sites/33/60/33/cb121f492025a7ad231aeafaf2285d0/poster/caribbeancom-poster.jpg",
    "1pondo": "https://cdn.theporndb.net/sites/88/a2/af/33a63afe7706ff12d05d13ff747519f/poster/1pondo-poster.jpg",
    "heyzo": "https://cdn.theporndb.net/sites/8c/1e/c6/f01ffbb10d21e05cf30f559830cd29d/poster/heyzo-poster.jpg",
    # ThePornDB has no image rows for these three labels, so their public
    # official-site brand images are pinned instead of showing initials.
    "ideapocket": "https://cdn.up-timely.com/image/4/site_design/base/logo_image/g3mwbZSWpdR7apWDpXfPjTVw9zaHJ575QRPXd6AS.png",
    "muku": "https://cdn.up-timely.com/image/14/site_design/base/logo_image/QlobBxxWmNgonUex0ZWgzSwPjCHlfT0F0UjSeSue.jpg",
    "ebod": "https://cdn.up-timely.com/image/6/site_design/base/logo_image/411Drwym11l7sTHwe22Vn70WQcM1aQapfRDsGL7F.png",
    # Tube brands publish no ThePornDB site row; their public brand mark is
    # served by the favicon endpoint (verified live, 128 px) so the card shows
    # the brand instead of an initial.
    "eporner": "https://www.google.com/s2/favicons?domain=eporner.com&sz=128",
    "pornhub": "https://www.google.com/s2/favicons?domain=pornhub.com&sz=128",
    "xhamster": "https://www.google.com/s2/favicons?domain=xhamster.com&sz=128",
    "xvideos": "https://www.google.com/s2/favicons?domain=xvideos.com&sz=128",
    "xnxx": "https://www.google.com/s2/favicons?domain=xnxx.com&sz=128",
    "youporn": "https://www.google.com/s2/favicons?domain=youporn.com&sz=128",
    "youjizz": "https://www.google.com/s2/favicons?domain=youjizz.com&sz=128",
    "xxxymovies": "https://www.google.com/s2/favicons?domain=xxxymovies.com&sz=128",
    "sunporno": "https://www.google.com/s2/favicons?domain=sunporno.com&sz=128",
    "beeg": "https://www.google.com/s2/favicons?domain=beeg.com&sz=128",
    "spankbang": "https://www.google.com/s2/favicons?domain=spankbang.com&sz=128",
    "redtube": "https://www.google.com/s2/favicons?domain=redtube.com&sz=128",
    "dr_tuber": "https://www.google.com/s2/favicons?domain=drtuber.com&sz=128",
    "porntrex": "https://www.google.com/s2/favicons?domain=porntrex.com&sz=128",
    "hdzog": "https://www.google.com/s2/favicons?domain=hdzog.com&sz=128",
    "pornhat": "https://www.google.com/s2/favicons?domain=pornhat.com&sz=128",
    "hqporner": "https://www.google.com/s2/favicons?domain=hqporner.com&sz=128",
}

# Only entries verified in real smoke runs are pinned; everything else stays
# honest ("mixed") instead of guessing that yt-dlp will work.
_SOURCE_CAPABILITY: Dict[str, str] = {
    "heyzo": "direct_full",
    "brazzers": "trailer",
    "1pondo": "trailer",
    "kink": "trailer",
    "caribbeancom": "torbox",
    "tokyohot": "torbox",
}


def _validate_registry() -> None:
    seen = set()
    for site in SITES:
        site_id = site.get("id")
        if not site_id or not isinstance(site_id, str):
            raise RuntimeError("adult_registry: setiap entri wajib punya id.")
        if site_id in seen:
            raise RuntimeError(f"adult_registry: id duplikat: {site_id}")
        seen.add(site_id)
        if site.get("content") not in _CONTENT_KEYS:
            raise RuntimeError(f"adult_registry: content tidak valid: {site_id}")
        if site.get("kind") not in _KIND_KEYS:
            raise RuntimeError(f"adult_registry: kind tidak valid: {site_id}")
        if not str(site.get("label") or "").strip():
            raise RuntimeError(f"adult_registry: label kosong: {site_id}")
        if not site.get("domains") or not all(isinstance(x, str) and x for x in site["domains"]):
            raise RuntimeError(f"adult_registry: domains tidak valid: {site_id}")
        if site.get("tpdb_endpoint") not in ("scenes", "jav"):
            raise RuntimeError(f"adult_registry: endpoint tidak valid: {site_id}")
        operation = site.get("tpdb_site_operation")
        if operation and operation not in TPDB_SITE_OPERATIONS:
            raise RuntimeError(f"adult_registry: site_operation tidak valid: {site_id}")
        cover = _SITE_COVERS.get(site_id)
        if cover is not None and not cover.startswith("https://"):
            raise RuntimeError(f"adult_registry: cover tidak HTTPS: {site_id}")
        capability = _SOURCE_CAPABILITY.get(site_id, "mixed")
        if capability not in SOURCE_LABELS:
            raise RuntimeError(f"adult_registry: source capability tidak valid: {site_id}")
        search = site.get("search")
        if search is not None:
            if not isinstance(search, dict):
                raise RuntimeError(f"adult_registry: search harus dict: {site_id}")
            url = str(search.get("url") or "")
            browse = str(search.get("browse") or "")
            if not (url or browse):
                raise RuntimeError(
                    f"adult_registry: search butuh url atau browse: {site_id}"
                )
            for candidate in (url, browse):
                if candidate and not candidate.startswith("https://"):
                    raise RuntimeError(
                        f"adult_registry: search URL tidak HTTPS: {site_id}"
                    )
            page_param = search.get("page_param")
            if page_param is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(page_param)):
                raise RuntimeError(
                    f"adult_registry: page_param tidak valid: {site_id}"
                )
        ds_query = site.get("ds_query")
        if ds_query is not None:
            if not isinstance(ds_query, str) or not ds_query.strip():
                raise RuntimeError(
                    f"adult_registry: ds_query kosong: {site_id}"
                )
            if len(ds_query) > 40 or not re.fullmatch(r"[A-Za-z0-9 ._'-]+", ds_query):
                raise RuntimeError(
                    f"adult_registry: ds_query tidak valid: {site_id}"
                )
        if site["kind"] == "tube" and not str(site.get("ds_query") or "").strip():
            raise RuntimeError(
                f"adult_registry: situs tube wajib punya ds_query: {site_id}"
            )
        keyword = ds_keyword(site)
        if (
            not keyword
            or len(keyword) > 40
            or not re.fullmatch(r"[A-Za-z0-9 ._'-]+", keyword)
        ):
            raise RuntimeError(
                f"adult_registry: kata kunci DrunkenSlug tidak valid: {site_id}"
            )


def ds_keyword(site: Dict[str, Any]) -> str:
    """Keyword DrunkenSlug uses for a registry site.

    Tube brands curate ``ds_query`` (a short brand string that matches how
    releases are named). Every other entry falls back to its verified
    ThePornDB name, then its label, so selecting any registry site can search
    DrunkenSlug instead of stopping at a manual link.
    """
    for field in ("ds_query", "tpdb_name"):
        value = str(site.get(field) or "").strip()
        if value:
            return value
    return str(site.get("label") or "").strip()


def cover_url(site: Dict[str, Any]) -> str:
    """Registry cover for a site, or "" when none is pinned."""
    return str(_SITE_COVERS.get(str(site.get("id") or ""), "")).strip()


def _title_needle(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def cover_for_title(title: Any) -> str:
    """Best-effort registry cover for an indexer release title.

    DrunkenSlug sends no artwork, so a release named after its studio can reuse
    that studio's registry cover. Only brand strings of five or more
    alphanumeric characters are matched, and the longest match wins, so short
    aliases ("IP", "S1") never tag an unrelated release.
    """
    haystack = _title_needle(title)
    if len(haystack) < 5:
        return ""
    best_length = 0
    best_cover = ""
    for site in SITES:
        candidates = {
            site.get("ds_query"),
            site.get("tpdb_name"),
            site.get("label"),
            site.get("network"),
            *site.get("aliases", ()),
        }
        for candidate in candidates:
            needle = _title_needle(candidate)
            if len(needle) < 5 or needle not in haystack or len(needle) <= best_length:
                continue
            cover = cover_url(site)
            if not cover:
                continue
            best_length = len(needle)
            best_cover = cover
    return best_cover


_validate_registry()


def site_public(site: Dict[str, Any]) -> Dict[str, Any]:
    """Return the fields the GUI may see; upstream names stay private."""
    capability = _SOURCE_CAPABILITY.get(site["id"], "mixed")
    spec = site.get("search") if isinstance(site.get("search"), dict) else None
    domains = list(site.get("domains") or ())
    site_url = f"https://www.{domains[0]}" if domains else ""
    return {
        "id": site["id"],
        "label": site["label"],
        "network": site.get("network") or site["label"],
        "content": site["content"],
        "content_label": CONTENT_LABELS.get(site["content"], site["content"]),
        "kind": site["kind"],
        "kind_label": KIND_LABELS.get(site["kind"], site["kind"]),
        "domains": domains,
        "aliases": list(site.get("aliases") or ()),
        "tags": list(site.get("tags") or ()),
        "cover_url": _SITE_COVERS.get(site["id"], ""),
        "source_capability": capability,
        "source_label": SOURCE_LABELS[capability],
        "source_note": SOURCE_NOTES[capability],
        "site_url": site_url,
        "search_ready": bool(spec),
        "search_manual_only": not bool(spec),
        "nzb_ready": bool(ds_keyword(site)),
        "metadata_source": "website",
        "metadata_ready": bool(str(site.get("tpdb_name") or "").strip()),
        "note": str(site.get("note") or ""),
    }


def get_site(site_id: str) -> Optional[Dict[str, Any]]:
    wanted = str(site_id or "").strip().casefold()
    if not wanted:
        return None
    for site in SITES:
        if site["id"] == wanted:
            return site
    return None


def source_advice(site: Dict[str, Any]) -> Dict[str, Any]:
    """Public capability text shown when a registry site is selected."""
    capability = _SOURCE_CAPABILITY.get(str(site.get("id") or ""), "mixed")
    return {
        "capability": capability,
        "label": SOURCE_LABELS[capability],
        "note": SOURCE_NOTES[capability],
    }


def _matches(site: Dict[str, Any], query: str) -> bool:
    if not query:
        return True
    haystack = " ".join(
        [
            site["id"],
            site["label"],
            str(site.get("network") or ""),
            str(site.get("ds_query") or ""),
            *site.get("domains", ()),
            *site.get("aliases", ()),
            *site.get("tags", ()),
        ]
    ).casefold()
    return query in haystack


def list_sites(
    query: str = "",
    content: str = "",
    kind: str = "",
) -> List[Dict[str, Any]]:
    """Filter the public registry. Invalid filters simply select everything."""
    clean_query = " ".join(str(query or "").split()).casefold()[:120]
    clean_content = str(content or "").strip()
    clean_kind = str(kind or "").strip()
    rows: List[Dict[str, Any]] = []
    for site in SITES:
        if clean_content and site["content"] != clean_content:
            continue
        if clean_kind and site["kind"] != clean_kind:
            continue
        if not _matches(site, clean_query):
            continue
        rows.append(site_public(site))
    rows.sort(key=lambda row: (row["content"], row["label"].casefold()))
    return rows


def payload(query: str = "", content: str = "", kind: str = "") -> Dict[str, Any]:
    rows = list_sites(query=query, content=content, kind=kind)
    return {
        "ok": True,
        "total": len(SITES),
        "count": len(rows),
        "items": rows,
        "content_labels": dict(CONTENT_LABELS),
        "kind_labels": dict(KIND_LABELS),
        "search_ready": sum(1 for row in rows if row["search_ready"]),
        "nzb_ready": sum(1 for row in rows if row["nzb_ready"]),
        "note": (
            f"Registry {len(SITES)} situs: studio, jaringan, platform, dan situs "
            "tube. Memilih situs mencari rilisnya lewat DrunkenSlug NZB dengan "
            "kata kunci merek situs; ketersediaan TorBox dicek lewat indexer."
        ),
    }