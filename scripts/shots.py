#!/usr/bin/env python3
"""Capture the GUI v6 screens as PNG evidence for UI/UX review.

``measure.py`` proves the layout numbers; this script produces the pictures a
human or a vision model needs to judge look and feel. It walks every top-level
view, every Discovery tab, and a handful of meaningful states (detail modal,
fold open, hover cover, 18+ gate, search with and without results), saves one
PNG per screen, and writes a manifest with the light evidence that is cheap to
compute from the DOM: horizontal overflow, scroll height, small tap targets,
and the console errors the page logged while it was being driven.

Usage
-----
    python scripts/shots.py                      # app already on :5050
    python scripts/shots.py --out tmp/shots       # where the PNGs go
    python scripts/shots.py --only discover       # scene key substring
    python scripts/shots.py --width 1440 --width 390
    python scripts/shots.py --full                # full-page instead of viewport

Chrome must be started outside the agent's job object, so in OpenCode use::

    powershell -File scripts/shots.ps1 -Out tmp/shots

or start Chrome yourself and pass ``--debug-port``.

Output: ``<out>/<scene>.png`` plus ``<out>/manifest.json`` and
``<out>/manifest.md``. ``manifest.md`` is the short brief to hand to a vision
model together with the images.
"""

from __future__ import annotations

import argparse
import base64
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

# --------------------------------------------------------------------------- #
# What to capture
# --------------------------------------------------------------------------- #

VIEWS = [
    "home",
    "discover",
    "library",
    "yourvideos",
    "trakt",
    "series",
    "roxxy",
    "playlists",
    "downloads",
    "intelligence",
    "stats",
    "settings",
]

# key, channel-tab label
DISCOVER_TABS = [
    ("mainstream", "Movies & series"),
    ("movies", "Curated films"),
    ("adult", "English adult 18+"),
    ("drunkenslug", "DrunkenSlug"),
    ("indo", "Smart Indo Finder"),
]

VIEW_WIDTHS = [1440, 390]
TAB_WIDTHS = [1440, 1100, 860, 390]

CLICK_TAB = (
    "(() => {"
    " const t = [...document.querySelectorAll("
    "   '.v6-channel-tabs:not(.v6-channel-tabs--sub) .v6-channel-tab')]"
    "  .find((x) => x.textContent.trim() === %s);"
    " if (!t) return false;"
    " t.click(); return true;"
    "})()"
)

ACTIVE_TAB_READY = (
    "(() => {"
    " const main = document.getElementById('v6-main');"
    " if (!main) return false;"
    " const tab = main.querySelector("
    "   '.v6-channel-tabs:not(.v6-channel-tabs--sub) .v6-channel-tab.is-active');"
    " return !!tab && tab.textContent.trim() === %s;"
    "})()"
)

BOOT = "!!document.getElementById('v6-main') && !!document.querySelector('.v6-nav__btn')"

CONTENT = (
    "(() => { const m = document.getElementById('v6-main');"
    " return !!m && m.children.length > 0; })()"
)

# A skeleton is a loading frame, not a screen. Home and Katalog mount
# `skeletonGrid()` while the bootstrap fetch is in flight, so a shot taken at
# CONTENT time can show six empty tiles and an empty hero. Wait for the real
# render (rails, rows) or the documented empty state instead.
VIEW_READY = (
    "(() => { const m = document.getElementById('v6-main');"
    " if (!m || !m.children.length) return false;"
    " return !m.querySelector('.v6-skeleton'); })()"
)

# Views whose first paint is a text placeholder rather than a skeleton need
# their own predicate, otherwise the shot shows "Memuat …" instead of content.
VIEW_READY_BY_VIEW = {
    "trakt": (
        "(() => { const m = document.getElementById('v6-main');"
        " if (!m) return false;"
        " const loading = [...m.querySelectorAll('.v6-panel__empty')]"
        "   .some((e) => /^(Memuat|Loading)\\b/i.test(e.textContent.trim()));"
        " return !loading; })()"
    ),
    # Roxxy paints the header first, then swaps the manifest placeholder for
    # either the toolbar (configured) or an empty state (missing/failed). Wait
    # for one of those instead of stopping at the "Loading ..." frame.
    "roxxy": (
        "(() => { const m = document.getElementById('v6-main');"
        " if (!m) return false;"
        " const loading = [...m.querySelectorAll('.v6-panel__empty')]"
        "   .some((e) => /^Loading\\b/i.test(e.textContent.trim()));"
        " return !loading && (!!m.querySelector('.v6-roxxy-toolbar')"
        "   || !!m.querySelector('.v6-empty')); })()"
    ),
}

# The channel tab turns .is-active immediately; the cards arrive later. Each
# tab therefore needs its own "content rendered" predicate before the shot.
TAB_READY = {
    "mainstream": (
        "!!document.querySelector('.v6-discover-toolbar')"
        " && document.querySelectorAll('.v6-grid .v6-card').length > 0"
    ),
    "movies": (
        "!!document.querySelector('.v6-movie-search')"
        " && !!document.querySelector('.v6-discover-toolbar')"
        " && document.querySelectorAll('.v6-grid .v6-card').length > 0"
    ),
    "adult": (
        "!!document.querySelector('.v6-discover-toolbar')"
        " && document.querySelectorAll('.v6-grid .v6-card').length > 0"
    ),
    "indo": (
        "!!document.querySelector('.v6-discover-toolbar')"
        " && document.querySelectorAll('.v6-grid .v6-card').length > 0"
    ),
    "drunkenslug": (
        "!!document.querySelector('.v6-ds-status')"
        " && (document.querySelectorAll('.v6-grid .v6-card').length > 0"
        " || !!document.querySelector('.v6-panel__empty'))"
    ),
}

GATE_NODE = "!!document.querySelector('.v6-gate')"
LAST_ERROR = [""]

# State scenes: same shape as a tab shot, plus prep/wait/hover/gate hooks.
STATE_SCENES = [
    {
        "key": "state-detail-modal",
        "tab": "mainstream",
        "prep": (
            "(() => { const c = document.querySelector('.v6-grid .v6-card');"
            " if (!c) return false; c.click(); return true; })()"
        ),
        "wait": "!!document.querySelector('.v6-modal')",
        "note": "detail modal for the first poster card",
    },
    {
        "key": "state-search-typing",
        "tab": "mainstream",
        "prep": (
            "(() => {"
            " const i = [...document.querySelectorAll('.v6-discover-search__input')]"
            "   .find((x) => x.checkVisibility());"
            " if (!i) return false;"
            " i.focus(); i.value = 'dune';"
            " i.dispatchEvent(new Event('input', { bubbles: true }));"
            " return true; })()"
        ),
        "settle": 1.2,
        "note": "capsule focused and filled: try the clear button and Enter",
    },
    {
        "key": "state-search-touch",
        "tab": "mainstream",
        "width": 390,
        "prep": (
            "(() => {"
            " const i = [...document.querySelectorAll('.v6-discover-search__input')]"
            "   .find((x) => x.checkVisibility());"
            " if (!i) return false;"
            " i.focus(); i.value = 'dune';"
            " i.dispatchEvent(new Event('input', { bubbles: true }));"
            " return true; })()"
        ),
        "settle": 1.2,
        "note": "phone: capsule + clear button at a 40x40 touch target",
    },
    {
        "key": "state-search-empty",
        "tab": "mainstream",
        "prep": (
            "(() => {"
            " const i = [...document.querySelectorAll('.v6-discover-search__input')]"
            "   .find((x) => x.checkVisibility());"
            " if (!i) return false;"
            " i.focus(); i.value = 'zzqxjv';"
            " i.dispatchEvent(new Event('input', { bubbles: true }));"
            # Typing alone only fills the capsule; the empty state appears after
            # the query is submitted, so press the capsule's own Search button.
            " const form = i.closest('form');"
            " const submit = form && form.querySelector('.v6-discover-search__submit');"
            " if (submit) submit.click();"
            " return true; })()"
        ),
        "settle": 0.4,
        # The request replaces the grid with a loading line first; wait for the
        # settled state so the shot is the empty state, not the spinner.
        "wait": (
            "(() => { const m = document.getElementById('v6-main');"
            " if (!m) return false;"
            " return !/Loading TorBox Media Hub catalog/i.test(m.innerText); })()"
        ),
        "note": "search with no results: empty state copy and grid collapse",
    },
    {
        "key": "state-movies-fold",
        "tab": "movies",
        "prep": (
            "(() => { const d = document.querySelector('.v6-movie-search');"
            " if (!d) return false; d.open = true; return true; })()"
        ),
        "wait": "(() => { const d = document.querySelector('.v6-movie-search');"
                " return !!d && d.open; })()",
        "note": "folded movie search panel expanded",
    },
    {
        "key": "state-indo-fold",
        "tab": "indo",
        "prep": (
            "(() => { const d = document.querySelector('.v6-indo-catalog-bar');"
            " if (!d) return false; d.open = true; return true; })()"
        ),
        "wait": "(() => { const d = document.querySelector('.v6-indo-catalog-bar');"
                " return !!d && d.open; })()",
        "note": "Indo catalog + paste-link folds expanded",
    },
    {
        "key": "state-adult-hover",
        "tab": "adult",
        "prep": (
            "(() => {"
            " const c = [...document.querySelectorAll('.v6-grid .v6-card--hover-cover')]"
            "   .find((x) => x.checkVisibility());"
            " if (!c) return false;"
            " const r = c.getBoundingClientRect();"
            " window.__hover = { x: Math.round(r.left + r.width / 2),"
            "                    y: Math.round(r.top + r.height / 2) };"
            " return true; })()"
        ),
        "wait": "!!window.__hover",
        "hover": True,
        "settle": 1.0,
        "note": "poster revealed by mouse hover (cover is hidden at rest)",
    },
    {
        "key": "state-adult-gate",
        "tab": "adult",
        "gate": True,
        "wait": GATE_NODE,
        "note": "18+ gate before approval",
    },
    {
        "key": "state-roxxy-detail",
        "view": "roxxy",
        "prep": (
            "(() => { const c = document.querySelector('.v6-roxxy-grid .v6-poster-card');"
            " if (!c) return false; c.click(); return true; })()"
        ),
        "wait": (
            "(() => { const m = document.querySelector('.v6-modal');"
            " return !!m && !/Loading metadata and video sources/i.test(m.innerText); })()"
        ),
        "settle": 1.0,
        "note": "Roxxy metadata sheet: synopsis, TorBox status, stream sources",
    },
    {
        "key": "state-roxxy-webdl",
        "view": "roxxy",
        "prep": (
            "(() => { const b = [...document.querySelectorAll('.v6-page-header button')]"
            "   .find((x) => x.textContent.trim() === 'WebDL from a link');"
            " if (!b) return false; b.click(); return true; })()"
        ),
        "wait": (
            "(() => { const m = document.querySelector('.v6-modal');"
            " if (!m) return false;"
            " return !/Loading the TorBox hoster list/i.test(m.innerText); })()"
        ),
        "note": "WebDL link form with hoster coverage and limits",
    },
    {
        "key": "state-roxxy-settings",
        "view": "roxxy",
        "prep": (
            "(() => { const b = [...document.querySelectorAll('.v6-page-header button')]"
            "   .find((x) => x.textContent.trim() === 'Roxxy settings');"
            " if (!b) return false; b.click(); return true; })()"
        ),
        "wait": (
            "(() => { const m = document.querySelector('.v6-modal');"
            " if (!m) return false;"
            " if (/Configuration failed|Loading the Feed Video configuration/i.test(m.innerText))"
            "   return false;"
            " return !!m.querySelector('.v6-field'); })()"
        ),
        "note": "Roxxy settings dialog: manifest per addon and download folder",
    },
]

MEASURE_JS = r"""
(() => {
  const doc = document.documentElement;
  const mobile = window.innerWidth < 860;
  const min = mobile ? 40 : 28;
  const controls = [...document.querySelectorAll(
    'button, a[href], select, input, textarea, [role="button"], [role="tab"], [role="switch"]'
  )].filter((e) => {
    if (!e.checkVisibility()) return false;
    // A control nobody can hit is not a tap target: the back-to-top button
    // sits at opacity 0 (scaled down) until the page is scrolled.
    const s = getComputedStyle(e);
    return s.pointerEvents !== 'none' && s.opacity !== '0' && s.visibility !== 'hidden';
  });
  const small = [];
  controls.forEach((e) => {
    // A checkbox is hit through its label: measure the wrapping or associated
    // label, not the 16-20px glyph inside it.
    let box = e.getBoundingClientRect();
    if (e.type === 'checkbox' || e.type === 'radio') {
      const label = e.closest('label')
        || (e.id ? document.querySelector('label[for="' + CSS.escape(e.id) + '"]') : null);
      const lr = label ? label.getBoundingClientRect() : null;
      if (lr && lr.width && lr.height) box = lr;
    }
    if (box.width === 0 || box.height === 0) return;
    if (box.height < min || box.width < min) {
      const label = (e.getAttribute('aria-label') || e.textContent || e.tagName)
        .replace(/\s+/g, ' ').trim().slice(0, 28);
      small.push(label + ' ' + Math.round(box.width) + 'x' + Math.round(box.height));
    }
  });
  const active = [...document.querySelectorAll('[data-v6-view].is-active')]
    .find((n) => n.checkVisibility && n.checkVisibility());
  return {
    hash: location.hash,
    activeNav: active ? active.textContent.trim() : '',
    overflowX: doc.scrollWidth > window.innerWidth,
    scrollWidth: doc.scrollWidth,
    innerWidth: window.innerWidth,
    scrollHeight: doc.scrollHeight,
    controls: controls.length,
    smallTargets: small.length,
    smallSample: small.slice(0, 5),
    modalOpen: !!document.querySelector('.v6-modal'),
    gateOpen: !!document.querySelector('.v6-gate'),
  };
})()
"""


# --------------------------------------------------------------------------- #
# Driving Chrome
# --------------------------------------------------------------------------- #


def pump(cdp: CDP) -> None:
    """Round-trip through the protocol so queued DevTools events get delivered."""
    try:
        cdp.send("Runtime.evaluate", {"expression": "0"}, timeout=10)
    except Exception:
        pass


def wait_event(cdp: CDP, method: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        for event in list(cdp.events):
            if event.get("method") == method:
                cdp.events.remove(event)
                return True
        pump(cdp)
        time.sleep(0.05)
    return False



def wait_for_idle(cdp: CDP, hold: float = 0.6, timeout: float = 12.0) -> bool:
    """Wait until no visible API request has been in flight for `hold` seconds.

    The app can finish one request and start the next a few milliseconds
    later (status, then the feed it unlocks), so a single not-busy sample is
    not enough: the busy pill would reappear right before the screenshot.
    """
    deadline = time.time() + timeout
    calm = 0.0
    while time.time() < deadline:
        try:
            busy = cdp.eval("document.documentElement.classList.contains('is-api-busy')")
        except Exception:
            busy = True
        if busy:
            calm = 0.0
        else:
            calm += 0.25
            if calm >= hold:
                return True
        time.sleep(0.25)
    return False


def wait_for(cdp: CDP, expression: str, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if cdp.eval(expression):
                LAST_ERROR[0] = ''
                return True
        except Exception as exc:
            LAST_ERROR[0] = f"{type(exc).__name__}: {str(exc)[:200]}"
        time.sleep(0.25)
    return False


def console_errors(cdp: CDP) -> list[str]:
    out: list[str] = []
    for event in cdp.events:
        method = event.get("method", "")
        params = event.get("params", {})
        if method == "Runtime.exceptionThrown":
            detail = params.get("exceptionDetails", {})
            text = detail.get("text") or ""
            desc = (detail.get("exception") or {}).get("description") or ""
            out.append(("exception: " + (text + " " + desc).strip())[:220])
        elif method == "Log.entryAdded":
            entry = params.get("entry", {})
            if entry.get("level") == "error":
                where = str(entry.get("url") or "")[-48:]
                out.append((f"log: {entry.get('text')} {where}").strip()[:220])
        elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
            args = " ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", []))
            out.append(("console: " + args)[:220])
    cdp.events.clear()
    return out[:10]


def capture(cdp: CDP, path: pathlib.Path, full: bool, max_height: int = 6000) -> int:
    params: dict = {"format": "png"}
    if full:
        metrics = cdp.send("Page.getLayoutMetrics")
        size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
        width = size.get("width") or 1440
        height = min(size.get("height") or 1000, max_height)
        params["captureBeyondViewport"] = True
        params["clip"] = {"x": 0, "y": 0, "width": width, "height": height, "scale": 1}
    data = cdp.send("Page.captureScreenshot", params, timeout=60).get("data", "")
    raw = base64.b64decode(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return len(raw)


# --------------------------------------------------------------------------- #
# Scene planning
# --------------------------------------------------------------------------- #


def plan_scenes(args) -> list[dict]:
    widths = args.width or None
    scenes: list[dict] = []

    for width in (widths or VIEW_WIDTHS):
        for view in VIEWS:
            scenes.append({
                "key": f"view-{view}-{width}",
                "view": view,
                "width": width,
                "note": f"{view} view",
            })

    for width in (widths or TAB_WIDTHS):
        for key, label in DISCOVER_TABS:
            scenes.append({
                "key": f"discover-{key}-{width}",
                "view": "discover",
                "tab": label,
                "tab_key": key,
                "width": width,
                "note": f"Discovery · {label}",
            })

    state_width = args.state_width or 1440
    labels = dict(DISCOVER_TABS)
    for spec in STATE_SCENES:
        # A state can pin its own width (e.g. the phone touch target of the
        # search capsule), otherwise it follows --state-width.
        width = spec.get("width") or state_width
        if widths and width not in widths:
            continue
        scene = dict(spec)
        scene.setdefault("view", "discover")
        scene["width"] = width
        scene["key"] = f"{spec['key']}-{width}"
        # State scenes name the channel by key; the DOM click needs the label.
        scene["tab_key"] = spec.get("tab", "")
        scene["tab"] = labels.get(scene["tab_key"], scene["tab_key"])
        scenes.append(scene)

    if args.only:
        needles = [n.lower() for n in args.only]
        scenes = [s for s in scenes if any(n in s["key"].lower() for n in needles)]
    return scenes


def viewport_height(width: int) -> int:
    return 1600 if width >= 1440 else (1400 if width >= 1100 else (1200 if width >= 860 else 932))


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture GUI v6 screens for UI/UX review")
    parser.add_argument("--base-url", default="http://127.0.0.1:5050")
    parser.add_argument("--out", default="tmp/shots", help="output directory for PNG + manifest")
    parser.add_argument("--chrome", default=None, help="path to chrome.exe")
    parser.add_argument("--debug-port", type=int, default=None,
                        help="attach to a running Chrome with --remote-debugging-port=N")
    parser.add_argument("--start-server", action="store_true", help="spawn app.py, then capture")
    parser.add_argument("--width", action="append", type=int,
                        help="limit to these viewport widths (repeatable)")
    parser.add_argument("--state-width", type=int, default=1440,
                        help="width used for the state scenes (default 1440)")
    parser.add_argument("--only", action="append",
                        help="only scenes whose key contains this text (repeatable)")
    parser.add_argument("--full", action="store_true", help="full-page screenshots")
    parser.add_argument("--dry-run", action="store_true", help="list the scenes and exit")
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")
    scenes = plan_scenes(args)
    if not scenes:
        raise SystemExit("no scenes selected")
    if args.dry_run:
        for scene in scenes:
            print(f"{scene['key']:<34} {scene.get('note', '')}")
        print(f"\n{len(scenes)} scene(s)")
        return 0

    out_dir = pathlib.Path(args.out)
    if not out_dir.is_absolute():
        out_dir = REPO / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    server = None
    profile_dir = None
    cdp = None
    target = None
    manifest: list[dict] = []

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
            profile_dir = tempfile.mkdtemp(prefix="tbh-shots-")
            debug_port = free_port()
            launch_chrome(
                chrome_bin,
                [
                    "--headless=new",
                    "--disable-gpu",
                    "--mute-audio",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-background-networking",
                    f"--remote-debugging-port={debug_port}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1440,1600",
                    base + "/#home",
                ],
                profile_dir,
            )
            target = wait_for_target(debug_port, base, timeout=25)

        cdp = CDP(target["webSocketDebuggerUrl"])
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Log.enable")

        for index, scene in enumerate(scenes, 1):
            width = scene["width"]
            height = viewport_height(width)
            started = time.time()
            entry = {
                "key": scene["key"],
                "note": scene.get("note", ""),
                "view": scene.get("view", "home"),
                "tab": scene.get("tab", ""),
                "width": width,
                "height": height,
                "file": f"{scene['key']}.png",
            }
            try:
                cdp.send("Emulation.setDeviceMetricsOverride", {
                    "width": width, "height": height, "deviceScaleFactor": 1,
                    "mobile": width < 860,
                })
                if scene.get("gate"):
                    cdp.eval("localStorage.removeItem('tbh_adult_v2_gate'); 'ok'")
                else:
                    cdp.eval("localStorage.setItem('tbh_adult_v2_gate', '1'); 'ok'")

                # The query makes every scene a real document load: a hash-only
                # change is a same-document navigation and never fires
                # Page.loadEventFired. The app strips the query on boot.
                url = f"{base}/?shot={index}#{scene.get('view', 'home')}"
                cdp.events.clear()
                cdp.send("Page.navigate", {"url": url})
                if not wait_event(cdp, "Page.loadEventFired", 30):
                    raise RuntimeError("page load event never fired")
                if not wait_for(cdp, BOOT, 20):
                    raise RuntimeError("GUI v6 did not boot")
                if scene.get("tab"):
                    # Discover mounts its toolbar after the first data render;
                    # clicking earlier lands on a tablist that is about to be
                    # replaced.
                    wait_for(cdp, "!!document.querySelector('.v6-discover-toolbar')", 20)
                    for attempt in range(3):
                        cdp.eval(CLICK_TAB % json.dumps(scene["tab"]))
                        if wait_for(cdp, ACTIVE_TAB_READY % json.dumps(scene["tab"]), 10):
                            break
                        time.sleep(0.6)
                    else:
                        entry["warning"] = "channel tab did not activate"
                    if not scene.get("gate"):
                        ready_js = TAB_READY.get(scene.get("tab_key", ""))
                        if ready_js and not wait_for(cdp, ready_js, 30):
                            detail = f" ({LAST_ERROR[0]})" if LAST_ERROR[0] else ""
                            entry["warning"] = (
                                entry.get("warning", "") + f"; content did not render{detail}"
                            ).strip("; ")
                else:
                    wait_for(cdp, CONTENT, 20)
                    ready = VIEW_READY_BY_VIEW.get(scene.get("view", ""), VIEW_READY)
                    if not wait_for(cdp, ready, 25):
                        entry["warning"] = (
                            entry.get("warning", "") + "; view still showing a loading state"
                        ).strip("; ")
                time.sleep(scene.get("settle", 0.9))

                prep_ok = True
                if scene.get("prep"):
                    prep_ok = bool(cdp.eval(scene["prep"]))
                    if not prep_ok:
                        entry["warning"] = "prep selector missing"
                if scene.get("wait"):
                    if not wait_for(cdp, scene["wait"], 15):
                        entry["warning"] = (entry.get("warning", "") + "; wait timed out").strip("; ")
                if scene.get("hover"):
                    point = cdp.eval("window.__hover || null")
                    if point:
                        for kind in ("mouseMoved",):
                            cdp.send("Input.dispatchMouseEvent", {
                                "type": kind, "x": point["x"], "y": point["y"],
                                "button": "none", "buttons": 0,
                            })
                        time.sleep(0.5)

                cdp.eval("window.__hover = null; 'ok'")
                # The busy pill is a transient overlay: let the last background
                # request land so the shot is the settled screen, not a frame
                # with "Memproses..." across the footer.
                wait_for_idle(cdp)
                metrics = cdp.eval(MEASURE_JS) or {}
                size = capture(cdp, out_dir / entry["file"], args.full)
                entry.update({
                    "bytes": size,
                    "ms": int((time.time() - started) * 1000),
                    "metrics": metrics,
                    "errors": console_errors(cdp),
                })
                if scene.get("gate"):
                    cdp.eval("localStorage.setItem('tbh_adult_v2_gate', '1'); 'ok'")
            except Exception as exc:  # keep going: one bad scene must not stop the set
                entry["error"] = str(exc)[:300]
                entry["ms"] = int((time.time() - started) * 1000)
            manifest.append(entry)
            flag = "ok" if not entry.get("error") else "ERR"
            if entry.get("warning"):
                flag += "!"
                print(f"     warning: {entry['warning'][:220]}")
            print(f"[{index:>2}/{len(scenes)}] {scene['key']:<34} {flag}", flush=True)

        write_manifest(out_dir, manifest, base)
        failed = [m for m in manifest if m.get("error")]
        print(f"\n{len(manifest) - len(failed)} captured, {len(failed)} failed -> {out_dir}")
        print(f"brief: {out_dir / 'manifest.md'}")
        return 1 if failed else 0
    finally:
        if cdp is not None:
            cdp.close()
        if profile_dir:
            kill_profile(profile_dir)
            shutil.rmtree(profile_dir, ignore_errors=True)
        if server is not None:
            server.terminate()


def write_manifest(out_dir: pathlib.Path, manifest: list[dict], base: str) -> None:
    (out_dir / "manifest.json").write_text(
        json.dumps({"base": base, "captured": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "scenes": manifest}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    lines = [
        "# GUI v6 screenshot set",
        "",
        f"Captured {time.strftime('%Y-%m-%d %H:%M')} from `{base}`.",
        "Each row is one screen: open the PNG, then judge it against "
        "`docs/TMH_UI_CONTRACT.md`. Overflow and small-target columns are "
        "measured, not judged — treat them as facts, not opinions.",
        "",
        "| Scene | Size | File | Overflow | Small targets | Console errors |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for entry in manifest:
        metrics = entry.get("metrics") or {}
        overflow = "yes" if metrics.get("overflowX") else "no"
        small = metrics.get("smallTargets")
        small_text = "-" if small is None else f"{small} (min {40 if entry['width'] < 860 else 28}px)"
        errors = entry.get("errors") or []
        err_text = f"{len(errors)}" if errors else "0"
        status = entry.get("error")
        if status:
            err_text += f" — {status[:60]}"
        elif entry.get("warning"):
            err_text += f" — {entry['warning'][:60]}"
        lines.append(
            f"| `{entry['key']}` | {entry['width']}×{entry['height']} | "
            f"`{entry['file']}` | {overflow} | {small_text} | {err_text} |"
        )
    lines += [
        "",
        "## Per-scene notes",
        "",
    ]
    for entry in manifest:
        metrics = entry.get("metrics") or {}
        bits = [entry.get("note") or entry["key"]]
        if metrics.get("activeNav"):
            bits.append(f"active nav: {metrics['activeNav']}")
        if metrics.get("modalOpen"):
            bits.append("modal open")
        if metrics.get("gateOpen"):
            bits.append("18+ gate open")
        if metrics.get("scrollHeight"):
            bits.append(f"page height {metrics['scrollHeight']}px")
        if metrics.get("smallSample"):
            bits.append("small targets: " + "; ".join(metrics["smallSample"]))
        if entry.get("errors"):
            bits.append("errors: " + " | ".join(entry["errors"][:3]))
        lines.append(f"- **{entry['key']}** — " + " · ".join(bits))
    (out_dir / "manifest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
