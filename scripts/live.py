#!/usr/bin/env python3
"""Drive a visible Chrome window through GUI v6 like a live user.

``shots.py`` freezes screens for review and ``measure.py`` reads layout
numbers; this script does the opposite of a snapshot: it opens a real Chrome
window on the running app and performs genuine pointer clicks, hovers,
scrolls, and typing at human pace, so the app can be watched running in real
time while it is being developed.

Usage
-----
    python app.py                              # terminal 1, app on :5050
    powershell -File scripts/live.ps1          # terminal 2, visible Chrome
    powershell -File scripts/live.ps1 -Scenario discover -Pause 0.6

Options worth knowing:

``--scenario``  ``tour`` (default), ``discover``, ``finder``, ``mobile``.
``--pause``     seconds between steps; lower is faster, it never skips waits.
``--frames``    save one PNG per step (evidence for a UI review).
``--report``    write the step timeline as JSON.
``--keep-open`` leave Chrome running after the tour for manual follow-up.
``--headless``  run the same script without a visible window.

Chrome must live outside an agent job object, so in OpenCode use
``scripts/live.ps1`` (it owns the browser) or start Chrome yourself with
``--remote-debugging-port=N`` and pass ``--debug-port``. Direct
``python scripts/live.py`` also works when Chrome can be launched from the
current shell: it starts a throwaway profile through WMI, like measure.py.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys
import tempfile
import time

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from measure import (  # noqa: E402  (shared Chrome/CDP plumbing)
    CDP,
    REPO,
    find_chrome,
    free_port,
    kill_profile,
    launch_chrome,
    start_app,
    wait_for_target,
)

# The static template already contains #v6-main (with a "Memuat katalog…"
# placeholder) and the nav buttons, so checking the DOM alone would race the
# ES module. initHeaderShell() stamps data-shell-bound on the header in its
# first tick; the placeholder disappears once the first render replaces it.
BOOT = (
    "(() => {"
    " const nav = document.querySelector('.v6-nav');"
    " const header = document.querySelector('.v6-header');"
    " const main = document.getElementById('v6-main');"
    " if (!nav || !header || !main || header.dataset.shellBound !== '1') return false;"
    " if (!main.children.length) return false;"
    " return !/Loading TorBox Media Hub catalog/.test(main.textContent);"
    "})()"
)
VIEW_READY = (
    "(() => { const m = document.getElementById('v6-main');"
    " if (!m || !m.children.length) return false;"
    " return !m.querySelector('.v6-skeleton'); })()"
)
# The Home taste strip is ready once the summary, the basis facts, and at
# least one deep-link chip have painted inside the viewport.
HOME_TASTE_READY = (
    "(() => { const s = document.querySelector('.v6-taste');"
    " if (!s) return false;"
    " const summary = s.querySelector('.v6-taste__summary');"
    " if (!summary || !(summary.textContent || '').trim()) return false;"
    " const facts = s.querySelector('.v6-taste__facts');"
    " if (!facts || !(facts.textContent || '').trim()) return false;"
    " const links = [...s.querySelectorAll('.v6-taste__chip--link')];"
    " if (!links.length) return false;"
    " const text = s.innerText || '';"
    " return /Your taste/.test(text)"
    "   && !/Loading taste profile/.test(text)"
    "   && links.every((btn) => btn.getBoundingClientRect().height >= 30)"
    "   && s.scrollWidth <= s.clientWidth + 1; })()"
)
MODAL_OPEN = "!!document.querySelector('.v6-modal')"
CATALOG_SETTLED = (
    "(() => { const m = document.getElementById('v6-main');"
    " if (!m) return false;"
    " if (m.querySelector('.v6-skeleton')) return false;"
    " return !/(^|\\n)(Memuat|Loading)\\b/i.test(m.innerText); })()"
)

CHANNEL_TABS = '.v6-channel-tabs:not(.v6-channel-tabs--sub) .v6-channel-tab'

# Every supported step action and the keys it needs. Keeping this data-only
# makes the scenario list testable without Chrome.
ACTION_FIELDS = {
    "nav": ("view",),
    "tab": ("label",),
    "wait": (),
    "scroll": (),
    "hover": (),
    "card": (),
    "registry": (),
    "click": (),
    "key": ("key",),
    "type": ("text",),
    "close": (),
    "reload": (),
    "back": (),
    "screenshot": (),
    "note": ("note",),
}

# Scenarios are plain data: a reviewer can read the whole tour here.
SCENARIOS: dict[str, list[dict]] = {
    "tour": [
        {"action": "nav", "view": "home", "note": "Beranda"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "wait", "js": HOME_TASTE_READY,
         "timeout": 30, "note": "panel taste profile di beranda"},
        {"action": "click", "selector": ".v6-taste__chip--link",
         "note": "chip genre membuka Katalog terfilter",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " return [...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Genre:/.test(chip.textContent || '')); })()",
         "timeout": 30},
        {"action": "wait",
         "js": "location.pathname === '/library' && location.hash.indexOf('genre=') !== -1",
         "timeout": 10, "note": "filter genre tertulis di hash URL"},
        {"action": "reload",
         "js": "(() => { const main = document.getElementById('v6-main');"
               " if (!main || main.querySelector('.v6-skeleton')) return false;"
               " const active = [...main.querySelectorAll('.v6-chip.is-active')]"
               "   .some((chip) => /^Genre:/.test(chip.textContent || ''));"
               " return active && location.hash.indexOf('genre=') !== -1"
               "   && main.querySelectorAll('.v6-grid .v6-card').length >= 1; })()",
         "timeout": 40, "note": "reload memulihkan filter genre dari hash"},
        {"action": "click", "selector": ".v6-chip.is-active[aria-label^='Clear genre filter']",
         "note": "hapus filter genre dari chip",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " if (location.hash.indexOf('genre=') !== -1) return false;"
                  " return ![...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Genre:/.test(chip.textContent || '')); })()",
         "timeout": 20},
        {"action": "nav", "view": "home", "note": "kembali ke beranda"},
        {"action": "wait", "js": HOME_TASTE_READY, "timeout": 30},
        {"action": "click", "selector": ".v6-taste__group:nth-child(2) .v6-taste__chip--link",
         "note": "chip sutradara membuka Katalog terfilter",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " return [...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Director:/.test(chip.textContent || '')); })()",
         "timeout": 30},
        {"action": "wait",
         "js": "(() => { const main = document.getElementById('v6-main');"
               " if (!main || main.querySelector('.v6-skeleton')) return false;"
               " const chip = [...main.querySelectorAll('.v6-chip.is-active')]"
               "   .find((node) => /^Director:/.test(node.textContent || ''));"
               " if (!chip) return false;"
               " const name = String(chip.textContent || '')"
               "   .replace(/^Director:/, '').replace(/×$/, '').trim();"
               " const list = document.getElementById('v6-director-options');"
               " const suggested = !!list && [...list.options]"
               "   .some((opt) => opt.value === name);"
               " return suggested && location.hash.indexOf('director=') !== -1"
               "   && main.querySelectorAll('.v6-grid .v6-card').length >= 1; })()",
         "timeout": 30, "note": "hasil filter sutradara tampil, tersimpan di hash, dan ada di autocomplete"},
        {"action": "click", "selector": ".v6-chip.is-active[aria-label^='Clear director filter']",
         "note": "hapus filter sutradara dari chip",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " return ![...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Director:/.test(chip.textContent || '')); })()",
         "timeout": 20},
        {"action": "type", "selector": "input[aria-label='Any director']", "text": "Nol",
         "submit": True, "note": "ketik filter sutradara bebas"},
        {"action": "wait",
         "js": "(() => { const input = document.querySelector(\"input[aria-label='Any director']\");"
               " if (!input || input.getAttribute('list') !== 'v6-director-options') return false;"
               " const list = document.getElementById('v6-director-options');"
               " return !!list && [...list.options]"
               "   .some((opt) => /nolan/i.test(opt.value || '')); })()",
         "timeout": 30, "note": "autocomplete sutradara memuat nama dari katalog penuh"},
        {"action": "wait",
         "js": "(() => { const main = document.getElementById('v6-main');"
               " if (!main || main.querySelector('.v6-skeleton')) return false;"
               " const chip = [...main.querySelectorAll('.v6-chip.is-active')]"
               "   .some((node) => (node.textContent || '').trim() === 'Director: Nol ×');"
               " return chip && main.querySelectorAll('.v6-grid .v6-card').length >= 1; })()",
         "timeout": 20, "note": "filter sutradara bebas cocok sebagian"},
        {"action": "click", "selector": ".v6-chip.is-active[aria-label^='Clear director filter']",
         "note": "hapus filter sutradara bebas",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " return ![...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Director:/.test(chip.textContent || '')); })()",
         "timeout": 20},
        {"action": "nav", "view": "home", "note": "kembali ke beranda"},
        {"action": "wait", "js": HOME_TASTE_READY, "timeout": 30},
        {"action": "click", "selector": ".v6-taste__group:nth-child(3) .v6-taste__chip--link",
         "note": "chip pemeran membuka Katalog terfilter",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " return [...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Cast:/.test(chip.textContent || '')); })()",
         "timeout": 30},
        {"action": "wait",
         "js": "(() => { const main = document.getElementById('v6-main');"
               " if (!main || main.querySelector('.v6-skeleton')) return false;"
               " const chip = [...main.querySelectorAll('.v6-chip.is-active')]"
               "   .find((node) => /^Cast:/.test(node.textContent || ''));"
               " if (!chip) return false;"
               " const name = String(chip.textContent || '')"
               "   .replace(/^Cast:/, '').replace(/×$/, '').trim();"
               " const list = document.getElementById('v6-cast-options');"
               " const suggested = !!list && [...list.options]"
               "   .some((opt) => opt.value === name);"
               " const labelled = !!list && [...list.options]"
               "   .some((opt) => opt.label && opt.label !== opt.value);"
               " return suggested && labelled && location.hash.indexOf('cast=') !== -1"
               "   && main.querySelectorAll('.v6-grid .v6-card').length >= 1; })()",
         "timeout": 30, "note": "hasil filter pemeran tampil, tersimpan di hash, ada di autocomplete, dan saran populer berlabel hitungan"},
        {"action": "back", "js": HOME_TASTE_READY, "timeout": 30,
         "note": "tombol Back kembali ke panel taste asal"},
        {"action": "wait", "js": "location.pathname === '/' && location.hash === ''",
         "timeout": 10, "note": "URL kembali ke beranda tanpa hash filter"},
        {"action": "click", "selector": ".v6-taste__group:nth-child(3) .v6-taste__chip--link",
         "note": "buka lagi chip pemeran untuk uji hapus",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " return [...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Cast:/.test(chip.textContent || '')); })()",
         "timeout": 30},
        {"action": "click", "selector": ".v6-chip.is-active[aria-label^='Clear cast filter']",
         "note": "hapus filter pemeran dari chip",
         "after": "(() => { const main = document.getElementById('v6-main');"
                  " if (!main || main.querySelector('.v6-skeleton')) return false;"
                  " if (location.hash.indexOf('cast=') !== -1) return false;"
                  " return ![...main.querySelectorAll('.v6-chip.is-active')]"
                  "   .some((chip) => /^Cast:/.test(chip.textContent || '')); })()",
         "timeout": 20},
        {"action": "nav", "view": "home", "note": "kembali ke beranda"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "scroll", "to": "bottom", "note": "gulir beranda ke rail bawah"},
        {"action": "scroll", "to": "top"},
        {"action": "nav", "view": "discover", "note": "Jelajahi"},
        {"action": "tab", "label": "Movies & series", "note": "tab Movies & series"},
        {"action": "hover", "selector": ".v6-grid .v6-card", "note": "hover kartu poster"},
        {"action": "card", "selector": ".v6-grid .v6-card", "note": "buka detail film"},
        {"action": "scroll", "selector": ".v6-modal", "to": "bottom",
         "note": "gulir detail: sumber unduhan + subtitle"},
        {"action": "close", "note": "tutup detail (Escape)"},
        {"action": "scroll", "to": "grid", "note": "gulir ke grid"},
        {"action": "nav", "view": "library", "note": "Katalog"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "scroll", "to": "grid"},
        # Film Filters Fase 5: the Your Videos drawer carries the same local
        # panels, so exercise the fetch and the row buttons for real.
        {"action": "nav", "view": "yourvideos", "note": "Your Videos"},
        {"action": "wait", "js": "document.querySelectorAll('.yv-card').length > 0", "timeout": 30},
        {"action": "click", "selector": ".yv-card", "note": "buka drawer detail",
         "after": "(() => { const d = document.querySelector('#yv-detail-drawer');"
                  " return !!d && !d.hidden; })()", "timeout": 10},
        {"action": "wait",
         "js": "(() => { const r = document.querySelector('[data-yv-recs]');"
               " if (!r) return false;"
               " const text = r.innerText || '';"
               " const rows = [...r.querySelectorAll('.yv-recs__row')];"
               " return /Next to watch|Similar titles/.test(text)"
               " && !/Finding similar titles/.test(text)"
               " && rows.length >= 1"
               " && rows.every((row) => row.getBoundingClientRect().height >= 30)"
               " && r.scrollWidth <= r.clientWidth + 1; })()",
         "timeout": 30, "note": "similar & next to watch di drawer"},
        {"action": "scroll", "selector": "#yv-detail-drawer", "to": "bottom",
         "note": "gulir panel rekomendasi"},
        {"action": "key", "key": "Escape"},
        {"action": "wait", "js": "document.querySelector('#yv-detail-drawer').hidden", "timeout": 5},
        {"action": "nav", "view": "downloads", "note": "Unduhan"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "nav", "view": "settings", "note": "Pengaturan"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "scroll", "to": "bottom", "note": "gulir panel pengaturan"},
        {"action": "scroll", "to": "top"},
        {"action": "click", "selector": "[aria-controls='v6-menu-catalog']", "note": "buka drop-down Catalog"},
        {"action": "key", "key": "Escape", "note": "tutup drop-down Catalog"},
        {"action": "nav", "view": "intelligence", "note": "Intelligence lewat drop-down System"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "wait",
         "js": "(() => { const panels = [...document.querySelectorAll('.v6-panel')];"
               " const panel = panels.find((node) => {"
               "   const title = node.querySelector('.v6-panel__title');"
               "   return !!title && title.textContent.trim() === 'Your taste'; });"
               " if (!panel) return false;"
               " const facts = panel.querySelector('.v6-taste__facts');"
               " if (!facts || !(facts.textContent || '').trim()) return false;"
               " const text = panel.innerText || '';"
               " return !/Loading taste profile/.test(text)"
               "   && panel.querySelectorAll('.v6-taste__bar').length >= 1"
               "   && panel.querySelectorAll('.v6-taste__bar--link').length >= 1"
               "   && panel.querySelectorAll('.v6-taste__chip--link').length >= 1"
               "   && panel.scrollWidth <= panel.clientWidth + 1; })()",
         "timeout": 30, "note": "panel taste lengkap di Intelligence"},
        {"action": "nav", "view": "playlists", "note": "Playlists lewat drop-down Catalog"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
    ],
    "discover": [
        {"action": "nav", "view": "discover", "note": "Jelajahi"},
        {"action": "wait", "js": "!!document.querySelector('.v6-channel-tab')", "timeout": 25},
        {"action": "tab", "label": "Movies & series"},
        {"action": "hover", "selector": ".v6-grid .v6-card"},
        {"action": "tab", "label": "Curated films"},
        # Film Filters Fase 5: open a Sci-Fi seed so both local panels have
        # rows, then confirm the source section did not replace them.
        {"action": "click", "selector": ".v6-discover-toolbar .v6-segmented__btn", "index": 2,
         "note": "sub-kategori Sci-Fi",
         "after": "(() => { const m = document.getElementById('v6-main');"
                  " const g = document.querySelector('.v6-grid');"
                  " if (!m || !g) return false;"
                  " if (/Loading films from curated sites/i.test(m.innerText)) return false;"
                  " return g.querySelectorAll('.v6-card').length > 0; })()",
         "timeout": 30},
        {"action": "card", "selector": ".v6-grid .v6-card", "note": "buka detail film kurasi"},
        {"action": "wait",
         "js": "(() => { const m = document.querySelector('.v6-modal');"
               " if (!m || !/Source availability/.test(m.innerText || '')) return false;"
               " const heads = [...m.querySelectorAll('.v6-tool__title')]"
               "   .map((x) => x.textContent.trim());"
               " if (!heads.includes('Similar films') || !heads.includes('Next to watch')) return false;"
               " const rec = m.querySelector('.v6-recs');"
               " if (!rec) return false;"
               " const rows = [...rec.querySelectorAll('.v6-recs__row')];"
               " return rows.length >= 2"
               "   && rows.every((row) => row.getBoundingClientRect().height >= 30)"
               "   && rec.scrollWidth <= rec.clientWidth + 1; })()",
         "timeout": 45, "note": "similar & next to watch tetap ada setelah sumber selesai"},
        {"action": "scroll", "selector": ".v6-modal", "to": "bottom",
         "note": "gulir ke panel rekomendasi lokal"},
        {"action": "close"},
        {"action": "scroll", "to": "grid"},
        {"action": "tab", "label": "English adult 18+",
         "note": "tab 18+ (gate dev sudah diterima)"},
        {"action": "hover", "selector": ".v6-grid .v6-card", "note": "cover 18+ muncul saat hover"},
        {"action": "tab", "label": "DrunkenSlug"},
        {"action": "wait", "js": "!!document.querySelector('.v6-ds-status')", "timeout": 25},
        {"action": "scroll", "to": "grid"},
        {"action": "tab", "label": "Smart Indo Finder"},
        {"action": "scroll", "to": "grid"},
    ],
    "finder": [
        {"action": "nav", "view": "discover", "note": "Jelajahi"},
        {"action": "wait", "js": "!!document.querySelector('.v6-channel-tab')", "timeout": 25},
        {"action": "tab", "label": "Adults Media Finder"},
        {"action": "wait", "js": "document.querySelectorAll('.v6-registry-card').length > 0",
         "timeout": 30},
        {"action": "scroll", "to": "grid", "note": "grid kartu situs registry"},
        {"action": "registry", "index": 0, "note": "buka situs pertama (auto-load katalog)",
         "after": CATALOG_SETTLED},
        {"action": "scroll", "to": "grid"},
        {"action": "card", "selector": ".v6-release-list .v6-card", "note": "buka detail rilis"},
        {"action": "scroll", "selector": ".v6-modal", "to": "bottom",
         "note": "gulir panel sumber DrunkenSlug"},
        {"action": "close"},
    ],
    "selected": [
        {"action": "nav", "view": "discover", "note": "Jelajahi"},
        {"action": "wait", "js": "!!document.querySelector('.v6-channel-tab')", "timeout": 25},
        {"action": "tab", "label": "Selected Adults Media"},
        {"action": "wait",
         "js": "document.querySelectorAll('.v6-registry-card').length === 59",
         "timeout": 30},
        {"action": "scroll", "to": "grid", "note": "grid 59 kartu kata kunci"},
        {"action": "wait",
         "js": "(() => { const img = document.querySelector('.v6-registry-card img');"
               " return !!img && img.complete && img.naturalWidth > 0; })()",
         "timeout": 25},
        {"action": "registry", "index": 0, "note": "buka kartu adulttime",
         "after": "!!document.querySelector('.v6-section-title') && "
                  "document.querySelector('.v6-section-title').textContent.includes('DrunkenSlug')"},
        {"action": "wait", "js": "!!document.querySelector('.v6-release-list .v6-card')",
         "timeout": 30},
        {"action": "scroll", "to": "grid"},
        {"action": "card", "selector": ".v6-release-list .v6-card", "note": "buka detail rilis"},
        {"action": "scroll", "selector": ".v6-modal", "to": "bottom",
         "note": "gulir panel sumber DrunkenSlug"},
        {"action": "close"},
    ],
    "roxxy": [
        {"action": "nav", "view": "roxxy", "note": "Video feeds (Roxxy)"},
        {"action": "wait",
         "js": "!!document.querySelector('.v6-roxxy-toolbar')"
               " || !!document.querySelector('.v6-empty')",
         "timeout": 40},
        {"action": "click", "selector": ".v6-page-header button", "index": 1,
         "note": "buka dialog Roxxy settings",
         "after": "!!document.querySelector('.v6-modal .v6-field')", "timeout": 20},
        {"action": "close", "note": "tutup Roxxy settings"},
        {"action": "wait", "js": "!document.querySelector('.v6-modal')", "timeout": 5},
        {"action": "click", "selector": ".v6-page-header button", "index": 0,
         "note": "buka form WebDL",
         "after": "!!document.querySelector('.v6-modal')", "timeout": 10},
        {"action": "wait",
         "js": "(() => { const m = document.querySelector('.v6-modal');"
               " return !!m && !/Loading the TorBox hoster list/i.test(m.innerText); })()",
         "timeout": 20},
        {"action": "close", "note": "tutup form WebDL"},
        {"action": "wait", "js": "!document.querySelector('.v6-modal')", "timeout": 5},
    ],
    "mobile": [
        {"action": "nav", "view": "home", "note": "Beranda (390px)"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "wait",
         "js": "(() => { const s = document.querySelector('.v6-taste');"
               " if (!s) return false;"
               " const summary = s.querySelector('.v6-taste__summary');"
               " if (!summary || !(summary.textContent || '').trim()) return false;"
               " const facts = s.querySelector('.v6-taste__facts');"
               " if (!facts || !(facts.textContent || '').trim()) return false;"
               " const box = s.getBoundingClientRect();"
               " return /Your taste/.test(s.innerText || '')"
               "   && s.scrollWidth <= s.clientWidth + 1"
               "   && box.left >= -1 && box.right <= window.innerWidth + 1; })()",
         "timeout": 30, "note": "panel taste muat di 390px"},
        {"action": "scroll", "to": "bottom"},
        {"action": "nav", "view": "discover", "note": "Jelajahi di layar ponsel"},
        {"action": "tab", "label": "Movies & series"},
        {"action": "hover", "selector": ".v6-grid .v6-card"},
        {"action": "card", "selector": ".v6-grid .v6-card", "note": "detail sheet di 390px"},
        {"action": "close"},
        # Film Filters Fase 5 at 390px: the local panels must fit the sheet,
        # not just exist, so check row height and horizontal overflow.
        {"action": "tab", "label": "Curated films"},
        {"action": "click", "selector": ".v6-discover-toolbar .v6-segmented__btn", "index": 2,
         "note": "sub-kategori Sci-Fi di ponsel",
         "after": "(() => { const m = document.getElementById('v6-main');"
                  " const g = document.querySelector('.v6-grid');"
                  " if (!m || !g) return false;"
                  " if (/Loading films from curated sites/i.test(m.innerText)) return false;"
                  " return g.querySelectorAll('.v6-card').length > 0; })()",
         "timeout": 30},
        {"action": "card", "selector": ".v6-grid .v6-card", "note": "detail film kurasi di ponsel"},
        {"action": "wait",
         "js": "(() => { const m = document.querySelector('.v6-modal');"
               " if (!m) return false;"
               " const rec = m.querySelector('.v6-recs');"
               " if (!rec) return false;"
               " const rows = [...rec.querySelectorAll('.v6-recs__row')];"
               " if (!rows.length) return false;"
               " const sheet = m.getBoundingClientRect();"
               " const box = rec.getBoundingClientRect();"
               " return rows.every((row) => row.getBoundingClientRect().height >= 30)"
               "   && rec.scrollWidth <= rec.clientWidth + 1"
               "   && box.left >= sheet.left - 1 && box.right <= sheet.right + 1; })()",
         "timeout": 45, "note": "panel rekomendasi muat di sheet 390px"},
        {"action": "scroll", "selector": ".v6-modal", "to": "bottom"},
        {"action": "close"},
        {"action": "nav", "view": "downloads"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        # Film Filters Fase 5: the drawer is full-width at 390px, so the
        # recommendation rows have to fit without a sideways scroll.
        {"action": "nav", "view": "yourvideos", "note": "Your Videos di ponsel"},
        {"action": "wait", "js": "document.querySelectorAll('.yv-card').length > 0", "timeout": 30},
        {"action": "click", "selector": ".yv-card", "note": "buka drawer di ponsel",
         "after": "(() => { const d = document.querySelector('#yv-detail-drawer');"
                  " return !!d && !d.hidden; })()", "timeout": 10},
        {"action": "wait",
         "js": "(() => { const d = document.querySelector('#yv-detail-drawer');"
               " const r = d && d.querySelector('[data-yv-recs]');"
               " if (!r || !r.querySelector('.yv-recs__row')) return false;"
               " const rows = [...r.querySelectorAll('.yv-recs__row')];"
               " const box = r.getBoundingClientRect();"
               " return rows.every((row) => row.getBoundingClientRect().height >= 30)"
               "   && r.scrollWidth <= r.clientWidth + 1"
               "   && box.left >= d.getBoundingClientRect().left - 1"
               "   && box.right <= d.getBoundingClientRect().right + 1; })()",
         "timeout": 30, "note": "panel rekomendasi muat di drawer 390px"},
        {"action": "scroll", "selector": "#yv-detail-drawer", "to": "bottom"},
        {"action": "key", "key": "Escape"},
        {"action": "wait", "js": "document.querySelector('#yv-detail-drawer').hidden", "timeout": 5},
        {"action": "nav", "view": "settings", "note": "Pengaturan lewat menu di 390px"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "click", "selector": "#v6-more-btn", "note": "buka menu ponsel"},
        {"action": "click", "selector": "#v6-more-btn", "note": "tutup menu ponsel"},
        {"action": "click", "selector": "#v6-search-toggle", "note": "buka pencarian ponsel"},
        {"action": "wait", "js": "!!document.querySelector('.v6-header.is-searching')", "timeout": 5},
        {"action": "type", "selector": "#v6-search-input", "text": "dune", "note": "ketik di pencarian header"},
        {"action": "wait", "js": VIEW_READY, "timeout": 25},
        {"action": "click", "selector": "#v6-search-cancel", "note": "tutup pencarian"},
    ],
}


def validate_steps(steps: list[dict]) -> None:
    """Raise ``ValueError`` when a scenario step is malformed."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("scenario must be a non-empty list of steps")
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"step {index}: not a mapping")
        action = step.get("action")
        if action not in ACTION_FIELDS:
            raise ValueError(f"step {index}: unknown action {action!r}")
        for field in ACTION_FIELDS[action]:
            if not str(step.get(field) or "").strip():
                raise ValueError(f"step {index}: action {action!r} needs {field!r}")


for _name, _steps in SCENARIOS.items():
    validate_steps(_steps)


# --------------------------------------------------------------------------- #
# Page helpers
# --------------------------------------------------------------------------- #


def list_js(selector: str, *, index: int = 0, text: str | None = None) -> str:
    """JS that returns the centre of one visible element, scrolled into view.

    The nav rail scrolls smoothly, so the rectangle is read only after the
    scroll settles; reading it immediately would click whatever was under the
    old coordinates. The promise resolves through ``Runtime.evaluate``'s
    ``awaitPromise``.
    """
    items = f"[...document.querySelectorAll({json.dumps(selector)})]"
    if text is not None:
        items += f".filter((x) => x.textContent.trim() === {json.dumps(text)})"
    return (
        "(() => {"
        f" const list = {items};"
        " /* A view link can exist twice (header pill + phone menu sheet); only"
        "    the rendered one is clickable. */"
        " const visible = list.filter((x) => x.checkVisibility && x.checkVisibility());"
        f" const el = visible[{int(index)}];"
        " if (!el) return null;"
        " /* Scrollers (the nav rail, the modal body) use scroll-behavior: smooth"
        "    and scroll-snap, so scrollIntoView either animates or snaps back to"
        "    the active tab and a click fired mid-flight lands on the wrong"
        "    element. Move each scrollable ancestor by hand, without behaviour. */"
        " const scrollers = [];"
        " let p = el.parentElement;"
        " while (p && p !== document.body) {"
        "   const cs = getComputedStyle(p);"
        "   if (/(auto|scroll)/.test(cs.overflowX + cs.overflowY)) scrollers.push([p, cs]);"
        "   p = p.parentElement;"
        " }"
        " for (const [s] of scrollers) { s.style.scrollBehavior = 'auto'; s.style.scrollSnapType = 'none'; }"
        " for (const [s, cs] of scrollers) {"
        "   const sr = s.getBoundingClientRect();"
        "   const er = el.getBoundingClientRect();"
        "   if (/(auto|scroll)/.test(cs.overflowX)) {"
        "     s.scrollLeft += (er.left + er.width / 2) - (sr.left + sr.width / 2);"
        "   }"
        "   if (/(auto|scroll)/.test(cs.overflowY)) {"
        "     s.scrollTop += (er.top + er.height / 2) - (sr.top + sr.height / 2);"
        "   }"
        " }"
        " for (const [s] of scrollers) { s.style.scrollBehavior = ''; s.style.scrollSnapType = ''; }"
        " const er2 = el.getBoundingClientRect();"
        " /* A tab strip that is not sticky scrolls off-screen with the page;"
        "    bring it back into the viewport before aiming at it. Read the rect"
        "    again afterwards: documentElement can carry scroll-behavior: smooth,"
        "    which would otherwise leave the click aimed at the old position. */"
        " if (er2.top < 0 || er2.bottom > window.innerHeight"
        "     || er2.left < 0 || er2.right > window.innerWidth) {"
        "   const root = document.documentElement;"
        "   const previous = root.style.scrollBehavior;"
        "   root.style.scrollBehavior = 'auto';"
        "   window.scrollTo("
        "     Math.max(0, Math.round(window.scrollX + er2.left + er2.width / 2 - window.innerWidth / 2)),"
        "     Math.max(0, Math.round(window.scrollY + er2.top + er2.height / 2 - window.innerHeight / 2)));"
        "   root.style.scrollBehavior = previous;"
        " }"
        " const r = el.getBoundingClientRect();"
        " if (r.width < 2 || r.height < 2) return null;"
        " const x = Math.round(r.left + r.width / 2);"
        " const y = Math.round(r.top + r.height / 2);"
        " const hit = document.elementFromPoint(x, y);"
        " if (!hit || (hit !== el && !el.contains(hit) && !hit.contains(el))) return null;"
        " return {"
        "   x, y,"
        "   label: (el.getAttribute('aria-label') || el.textContent || '')"
        "     .replace(/\\s+/g, ' ').trim().slice(0, 90),"
        " };"
        "})()"
    )


def wait_js(cdp: CDP, expression: str, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if cdp.eval(expression):
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def wait_center(cdp: CDP, selector: str, *, index: int = 0, text: str | None = None,
                timeout: float = 12.0) -> dict | None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            point = cdp.eval(list_js(selector, index=index, text=text))
        except Exception:
            point = None
        if point:
            return point
        time.sleep(0.15)
    return None


def flash(cdp: CDP, x: int, y: int) -> None:
    """Paint a short cyan ring where the pointer lands (dev view only)."""
    cdp.eval(
        "(() => {"
        f" const d = document.createElement('div');"
        f" d.style.cssText = 'position:fixed;left:{x}px;top:{y}px;width:22px;"
        "height:22px;border-radius:50%;border:2px solid #22d3ee;"
        "background:rgba(34,211,238,.22);transform:translate(-50%,-50%);"
        "z-index:2147483647;pointer-events:none;transition:opacity .45s;';"
        " document.body.append(d);"
        " requestAnimationFrame(() => { d.style.opacity = '0'; });"
        " setTimeout(() => d.remove(), 600);"
        " return 'ok';"
        "})()"
    )


def click_at(cdp: CDP, point: dict) -> None:
    flash(cdp, point["x"], point["y"])
    for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
        cdp.send(
            "Input.dispatchMouseEvent",
            {
                "type": kind,
                "x": point["x"],
                "y": point["y"],
                "button": "left" if kind != "mouseMoved" else "none",
                "buttons": 0 if kind != "mousePressed" else 1,
                "clickCount": 1 if kind != "mouseMoved" else 0,
            },
        )
        time.sleep(0.03)


def move_to(cdp: CDP, point: dict) -> None:
    cdp.send(
        "Input.dispatchMouseEvent",
        {"type": "mouseMoved", "x": point["x"], "y": point["y"],
         "button": "none", "buttons": 0},
    )


KEY_CODES = {
    "Escape": ("Escape", 27),
    "Enter": ("Enter", 13),
    "Tab": ("Tab", 9),
    "ArrowDown": ("ArrowDown", 40),
}


def press_key(cdp: CDP, key: str) -> None:
    code, vk = KEY_CODES.get(key, (key, 0))
    for kind in ("rawKeyDown", "keyUp"):
        cdp.send(
            "Input.dispatchKeyEvent",
            {
                "type": kind,
                "key": key,
                "code": code if kind == "rawKeyDown" else "",
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
            },
        )
        time.sleep(0.03)


def type_text(cdp: CDP, text: str, delay: float = 0.06) -> None:
    for ch in text:
        cdp.send(
            "Input.dispatchKeyEvent",
            {"type": "keyDown", "key": ch, "text": ch, "unmodifiedText": ch},
        )
        cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": ch})
        time.sleep(delay)


# --------------------------------------------------------------------------- #
# Step execution
# --------------------------------------------------------------------------- #


class LiveSession:
    def __init__(self, cdp: CDP, args, out_dir: pathlib.Path | None):
        self.cdp = cdp
        self.args = args
        self.out_dir = out_dir
        self.timeline: list[dict] = []
        self.number = 0

    def pause(self, seconds: float | None = None) -> None:
        time.sleep(self.args.pause if seconds is None else seconds)

    def capture(self, tag: str) -> None:
        if not self.out_dir:
            return
        try:
            from shots import capture as shot_capture

            path = self.out_dir / f"{self.number:02d}-{tag}.png"
            shot_capture(self.cdp, path, full=False)
        except Exception as exc:
            print(f"     frame skipped: {type(exc).__name__}: {str(exc)[:120]}")

    # -- individual actions ------------------------------------------------

    def do_nav(self, step: dict) -> None:
        view = str(step["view"])
        # Existence is enough for the active state: the same data-v6-view link
        # lives in the pill, its dropdown, or the phone Menu sheet.
        active_selector = f'[data-v6-view="{view}"].is-active'
        active_js = (
            "(() => { return !!document.querySelector("
            + json.dumps(active_selector)
            + "); })()"
        )
        selector = f'[data-v6-view="{view}"]'
        for _ in range(3):
            point = wait_center(self.cdp, selector, timeout=4)
            if not point:
                # Phone: the pill is hidden until the Menu sheet opens.
                more = wait_center(self.cdp, "#v6-more-btn", timeout=1.5)
                if more:
                    click_at(self.cdp, more)
                    point = wait_center(self.cdp, selector, timeout=4)
            if not point:
                # Desktop: sub-views sit in the Catalog / Discovery / System
                # dropdown; open only the panel that owns this link.
                self.cdp.eval(
                    "(() => {"
                    f" const link = document.querySelector({json.dumps(selector)});"
                    " const panel = link && link.closest('.v6-menu-panel');"
                    " if (!panel) return false;"
                    " const trigger = document.querySelector('[aria-controls=\"' + panel.id + '\"]');"
                    " if (trigger && trigger.getAttribute('aria-expanded') !== 'true') trigger.click();"
                    " return true; })()"
                )
                point = wait_center(self.cdp, selector, timeout=4)
            if not point:
                raise RuntimeError(f"nav button {view!r} not found")
            click_at(self.cdp, point)
            if wait_js(self.cdp, active_js, 8):
                break
        else:
            raise RuntimeError(f"nav {view!r} did not become active")
        wait_js(self.cdp, VIEW_READY, 25)
        if view == "discover":
            wait_js(self.cdp, "!!document.querySelector('.v6-channel-tab')", 25)

    def do_tab(self, step: dict) -> None:
        label = str(step["label"])
        active_js = (
            "(() => { const t = document.querySelector("
            f"{json.dumps(CHANNEL_TABS + '.is-active')});"
            f" return !!t && t.textContent.trim() === {json.dumps(label)}; }})()"
        )
        for _ in range(3):
            point = wait_center(self.cdp, CHANNEL_TABS, text=label)
            if not point:
                raise RuntimeError(f"channel tab {label!r} not found")
            click_at(self.cdp, point)
            if wait_js(self.cdp, active_js, 10):
                break
        else:
            raise RuntimeError(f"channel tab {label!r} did not activate")
        if label == "DrunkenSlug":
            wait_js(self.cdp, "!!document.querySelector('.v6-ds-status')", 25)
        wait_js(self.cdp, VIEW_READY, 25)
        # Cards arrive after the tab frame; wait for the first one (or the
        # documented empty state) before hover/click steps look for it.
        wait_js(
            self.cdp,
            "!!document.querySelector('.v6-grid .v6-card, .v6-release-list .v6-card')"
            " || !!document.querySelector('.v6-panel__empty')",
            30,
        )

    def do_click(self, step: dict) -> None:
        selector = str(step.get("selector") or ".v6-grid .v6-card, .v6-release-list .v6-card")
        index = int(step.get("index") or 0)
        point = wait_center(self.cdp, selector, index=index, timeout=25)
        if not point:
            raise RuntimeError(f"click target {selector!r} not found")
        click_at(self.cdp, point)
        after = step.get("after")
        if after:
            wait_js(self.cdp, str(after), float(step.get("timeout") or 30))

    def do_card(self, step: dict) -> None:
        self.do_click({"selector": step.get("selector") or ".v6-grid .v6-card, .v6-release-list .v6-card",
                       "index": step.get("index") or 0})
        wait_js(self.cdp, MODAL_OPEN, 12)

    def do_registry(self, step: dict) -> None:
        self.do_click({"selector": ".v6-registry-card",
                       "index": step.get("index") or 0,
                       "after": step.get("after") or CATALOG_SETTLED,
                       "timeout": step.get("timeout") or 30})

    def do_hover(self, step: dict) -> None:
        selector = str(step.get("selector") or ".v6-grid .v6-card")
        point = wait_center(self.cdp, selector, index=int(step.get("index") or 0), timeout=25)
        if not point:
            raise RuntimeError(f"hover target {selector!r} not found")
        move_to(self.cdp, point)

    def do_scroll(self, step: dict) -> None:
        selector = step.get("selector")
        target = step.get("to") or step.get("by") or "grid"
        expression = "(() => {"
        if selector:
            expression += f" const el = document.querySelector({json.dumps(selector)});"
        else:
            expression += " const el = null;"
        expression += f" const mode = {json.dumps(str(target))};"
        expression += (
            " const box = el || document.scrollingElement || document.documentElement;"
            " const max = Math.max(0, (box.scrollHeight || 0) - (box.clientHeight || 0));"
            " let top;"
            " if (mode === 'top') top = 0;"
            " else if (mode === 'bottom') top = max;"
            " else if (mode === 'grid') {"
            "   const grid = document.querySelector('.v6-grid, .v6-release-list');"
            "   top = grid ? Math.max(0, window.scrollY + grid.getBoundingClientRect().top - 140)"
            "               : Math.min(max, box.scrollTop + 400);"
            " } else top = Math.min(max, Math.max(0, box.scrollTop + (parseInt(mode, 10) || 0)));"
            " if (el && mode !== 'grid') el.scrollTo({ top: top, behavior: 'smooth' });"
            " else window.scrollTo({ top: top, behavior: 'smooth' });"
            " return top;"
            "})()"
        )
        self.cdp.eval(expression)
        time.sleep(0.7)  # smooth-scroll animation

    def do_key(self, step: dict) -> None:
        press_key(self.cdp, str(step["key"]))

    def do_type(self, step: dict) -> None:
        selector = str(step.get("selector") or ".v6-discover-search__input")
        point = wait_center(self.cdp, selector, index=int(step.get("index") or 0))
        if not point:
            raise RuntimeError(f"input {selector!r} not found")
        click_at(self.cdp, point)
        type_text(self.cdp, str(step["text"]))
        if step.get("submit"):
            press_key(self.cdp, "Enter")
            wait_js(self.cdp, VIEW_READY, 30)

    def do_reload(self, step: dict) -> None:
        # Refresh like a bookmark: the route and its filter hash must rebuild
        # the same view, not bounce back to Home.
        self.cdp.send("Page.reload", {"ignoreCache": True})
        if not wait_js(self.cdp, BOOT, 25):
            raise RuntimeError("GUI v6 did not boot after reload")
        wait_js(self.cdp, VIEW_READY, 25)
        self.do_wait(step)

    def do_back(self, step: dict) -> None:
        # Browser Back after a deep-link must land on the panel that opened it.
        self.cdp.eval("history.back(); 'ok'")
        self.do_wait(step)

    def do_close(self, step: dict | None = None) -> None:
        if not self.cdp.eval(MODAL_OPEN):
            return
        press_key(self.cdp, "Escape")
        wait_js(self.cdp, "!document.querySelector('.v6-modal')", 8)

    def do_wait(self, step: dict) -> None:
        expression = str(step.get("js") or "")
        if expression and not wait_js(self.cdp, expression, float(step.get("timeout") or 20)):
            raise RuntimeError("wait timed out")

    def do_screenshot(self, step: dict | None = None) -> None:
        self.capture("frame")

    def do_note(self, step: dict) -> None:
        pass  # the note is already printed by run_step

    # -- driver ------------------------------------------------------------

    def run_step(self, step: dict) -> None:
        action = str(step["action"])
        handler = getattr(self, f"do_{action}")
        started = time.time()
        entry = {"step": self.number, "action": action,
                 "note": step.get("note", ""), "status": "ok"}
        label = step.get("note") or self._describe(step)
        print(f"[{self.number:>2}] {label}", flush=True)
        try:
            handler(step)
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            print(f"     failed: {entry['error']}", flush=True)
            if self.args.strict:
                raise
        finally:
            entry["ms"] = int((time.time() - started) * 1000)
            self.timeline.append(entry)
            self.capture(f"{step['action']}")
        self.pause()

    @staticmethod
    def _describe(step: dict) -> str:
        action = step["action"]
        if action == "nav":
            return f"nav → {step['view']}"
        if action == "tab":
            return f"tab → {step['label']}"
        if action in {"card", "registry", "click"}:
            return f"{action} → {(step.get('selector') or 'kartu pertama')}"
        return action


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def run_scenario(session: LiveSession, name: str) -> int:
    steps = SCENARIOS[name]
    failures = 0
    session.number = 0
    for step in steps:
        session.number += 1
        session.run_step(step)
        if session.timeline[-1].get("status") == "error":
            failures += 1
    return failures


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to cp1252; the timeline prints arrows and the
    # UI labels contain non-ASCII names, so force UTF-8 when the stream allows.
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(
        description="Simulate a live GUI v6 session in Chrome (clicks, views, typing)"
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:5050")
    parser.add_argument("--chrome", default=None, help="path to chrome.exe")
    parser.add_argument("--debug-port", type=int, default=None,
                        help="attach to a running Chrome with --remote-debugging-port=N")
    parser.add_argument("--start-server", action="store_true", help="spawn app.py first")
    parser.add_argument("--scenario", default="tour", choices=sorted(SCENARIOS))
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--pause", type=float, default=1.0,
                        help="seconds between steps (default 1.0)")
    parser.add_argument("--frames", default=None,
                        help="save one PNG per step in this directory")
    parser.add_argument("--report", default=None, help="write the step timeline as JSON")
    parser.add_argument("--loop", action="store_true", help="repeat the scenario until Ctrl+C")
    parser.add_argument("--headless", action="store_true", help="no visible window")
    parser.add_argument("--keep-open", action="store_true",
                        help="leave the browser running after the tour")
    parser.add_argument("--respect-gate", action="store_true",
                        help="do not pre-accept the 18+ gate in the throwaway profile")
    parser.add_argument("--strict", action="store_true", help="stop on the first failed step")
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")
    out_dir = None
    if args.frames:
        out_dir = pathlib.Path(args.frames)
        if not out_dir.is_absolute():
            out_dir = REPO / out_dir
        out_dir.mkdir(parents=True, exist_ok=True)

    server = None
    profile_dir = None
    cdp = None
    launched = False
    session: LiveSession | None = None
    failures = 0
    try:
        if args.start_server:
            server = start_app(base)
        try:
            requests.get(base + "/", timeout=5).raise_for_status()
        except Exception:
            raise SystemExit(f"no app on {base}; start it or pass --start-server")

        if args.debug_port:
            target = wait_for_target(args.debug_port, base, timeout=15)
            print(f"attaching to Chrome DevTools on port {args.debug_port}")
        else:
            chrome_bin = find_chrome(args.chrome)
            profile_dir = tempfile.mkdtemp(prefix="tbh-live-")
            debug_port = free_port()
            chrome_args = [
                "--disable-gpu",
                "--mute-audio",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-background-timer-throttling",
                f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={profile_dir}",
                f"--window-size={args.width},{args.height + 120}",
                base + "/#home",
            ]
            if args.headless:
                chrome_args.insert(0, "--headless=new")
            launch_chrome(chrome_bin, chrome_args, profile_dir)
            launched = True
            target = wait_for_target(debug_port, base, timeout=25)

        cdp = CDP(target["webSocketDebuggerUrl"])
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Log.enable")
        cdp.send("Emulation.setDeviceMetricsOverride", {
            "width": args.width, "height": args.height,
            "deviceScaleFactor": 1, "mobile": args.width < 860,
        })
        if not args.headless:
            try:
                cdp.send("Page.bringToFront")
            except Exception:
                pass
            # A window opened from an agent harness can still report
            # visibilityState "hidden"; Chrome then drops the synthetic mouse
            # events this script sends and every click times out. Focus
            # emulation flips the page back to visible so clicks register.
            try:
                cdp.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
            except Exception:
                pass

        if not wait_js(cdp, BOOT, 25):
            raise SystemExit("GUI v6 did not boot")
        if not args.respect_gate:
            # The gate flag is read while the app boots, so store it and reload
            # exactly like a returning user (measure.py does the same).
            cdp.eval("localStorage.setItem('tbh_adult_v2_gate', '1'); 'ok'")
        # Always reload once so an attached profile picks up the current JS/CSS
        # instead of whatever it cached from an earlier run.
        cdp.send("Page.reload", {"ignoreCache": True})
        if not wait_js(cdp, BOOT, 25):
            raise SystemExit("GUI v6 did not boot after reload")
        wait_js(cdp, VIEW_READY, 25)
        try:
            if not args.headless and cdp.eval("document.visibilityState") == "hidden":
                print(
                    "warning: Chrome still reports the tab as hidden; clicks may be"
                    " dropped. Rerun with -Headless if steps time out.",
                    flush=True,
                )
        except Exception:
            pass

        session = LiveSession(cdp, args, out_dir)
        run = 0
        while True:
            run += 1
            if args.loop and run > 1:
                cdp.eval("location.hash = '#home'; 'ok'")
                wait_js(cdp, VIEW_READY, 20)
            print(f"\nscenario {args.scenario!r} at {args.width}x{args.height} (run {run})",
                  flush=True)
            failures += run_scenario(session, args.scenario)
            if not args.loop:
                break
            time.sleep(max(0.5, args.pause))
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        if args.report:
            path = pathlib.Path(args.report)
            if not path.is_absolute():
                path = REPO / path
            path.write_text(
                json.dumps({"scenario": args.scenario, "base": base,
                            "width": args.width, "height": args.height,
                            "steps": session.timeline if session else []},
                           indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            print(f"timeline: {path}")
        if cdp is not None:
            cdp.close()
        if launched and not args.keep_open:
            if profile_dir:
                kill_profile(profile_dir)
                shutil.rmtree(profile_dir, ignore_errors=True)
        elif launched and args.keep_open:
            print("Chrome left open (--keep-open); close the window to end the session.")
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except Exception:
                server.kill()

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
