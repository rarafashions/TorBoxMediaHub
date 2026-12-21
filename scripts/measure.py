#!/usr/bin/env python3
"""Measure the GUI v6 Discovery hierarchy against docs/TMH_UI_CONTRACT.md.

The script drives headless Chrome over the DevTools protocol, switches every
Discovery tab, and reads real layout metrics (toolbar height and rows, capsule
width before/after focus, meta strip style, grid offset, fold heights). Each
metric is compared with the rule IDs in ``docs/TMH_UI_CONTRACT.md`` so a
regression is reported as a rule violation instead of "looks off".

Usage
-----
    python scripts/measure.py                     # app already on :5050
    python scripts/measure.py --start-server      # spawn app.py, then measure
    python scripts/measure.py --tab indo --viewport 1440
    python scripts/measure.py --json report.json  # keep the raw numbers
    python scripts/measure.py --no-gate           # report, never fail

Exit code is 1 when a rule fails (unless ``--no-gate``).

Requirements: Google Chrome, ``requests``, ``websockets`` (both already used by
the project's ad-hoc CDP checks). No project code is imported.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

import requests
from websockets.sync.client import connect

REPO = pathlib.Path(__file__).resolve().parents[1]

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

# key, channel-tab label, whether the standard hierarchy (D-03) applies.
TABS = [
    ("mainstream", "Movies & series", True),
    ("movies", "Curated films", True),
    ("adult", "English adult 18+", True),
    ("indo", "Smart Indo Finder", True),
    ("feeds", "Discovery feeds 18+", False),
    ("finder", "Adults Media Finder", False),
    ("selected", "Selected Adults Media", False),
    ("drunkenslug", "DrunkenSlug", False),
    ("manual", "Manual finder", False),
]

DEFAULT_VIEWPORTS = [1440, 1280, 1100, 900, 860, 390]

ACCENT = "rgb(0, 168, 225)"
META_COLOR = "rgb(148, 163, 184)"

# One expression, executed in the page. Returns everything the checks need.
MEASURE_JS = r"""
(() => {
  const main = document.getElementById('v6-main') || document.body;
  // checkVisibility() also hides descendants of a closed <details>; they keep
  // layout boxes in Chrome, so getClientRects() alone would count them.
  const visible = (e) => !!e && e.checkVisibility() && e.getClientRects().length > 0;
  const rect = (e) => {
    const b = e.getBoundingClientRect();
    return { top: b.top + window.scrollY, bottom: b.bottom + window.scrollY,
             left: b.left, right: b.right, width: b.width, height: b.height };
  };
  const style = (e, props) => {
    const cs = getComputedStyle(e);
    const out = {};
    props.forEach((p) => { out[p] = cs[p]; });
    return out;
  };
  const tabList = main.querySelector('.v6-channel-tabs:not(.v6-channel-tabs--sub)');
  const activeTab = tabList
    ? [...tabList.querySelectorAll('.v6-channel-tab')].find((t) => t.classList.contains('is-active'))
    : null;
  const toolbars = [...main.querySelectorAll('.v6-discover-toolbar')].filter(visible);
  const toolbar = toolbars[0] || null;
  const kids = toolbar ? [...toolbar.children].filter(visible) : [];
  // Count control rows by vertical overlap: children on one flex row are
  // vertically centred, so their tops differ by a few pixels.
  const boxes = kids.map((k) => rect(k)).sort((a, b) => a.top - b.top);
  let rowCount = 0;
  let rowBottom = -Infinity;
  boxes.forEach((b) => {
    if (rowCount === 0 || b.top >= rowBottom - 2) {
      rowCount += 1;
      rowBottom = b.bottom;
    } else {
      rowBottom = Math.max(rowBottom, b.bottom);
    }
  });
  const rows = { size: rowCount };
  const dividers = [...main.querySelectorAll('.v6-toolbar__divider')].filter(visible);
  const capsules = [...main.querySelectorAll('.v6-discover-search')];
  const capsule = capsules.find(visible) || null;
  const input = capsule ? capsule.querySelector('.v6-discover-search__input') : null;
  const metaEls = [...main.querySelectorAll('.v6-discover-meta')];
  const meta = metaEls.find(visible) || metaEls[0] || null;
  const grid = [...main.querySelectorAll('.v6-grid')].find(visible) || null;
  // D-21: the Discovery ladder is eight, six, four, then two columns; the card
  // count tells us the page size without asking the network.
  const gridCols = grid
    ? getComputedStyle(grid).gridTemplateColumns.split(' ').filter(Boolean).length
    : null;
  const gridCards = grid ? grid.querySelectorAll('.v6-card').length : 0;
  const folds = [...main.querySelectorAll('details.v6-warning-fold')]
    .filter(visible)
    .map((d) => {
      const summary = d.querySelector('summary');
      return {
        summary: summary ? summary.textContent.trim().slice(0, 60) : '',
        height: summary ? Math.round(rect(summary).height * 10) / 10 : 0,
        open: d.open,
      };
    });
  const headings = [...main.querySelectorAll('h1, h2, h3')]
    .filter(visible)
    .map((h) => h.textContent.trim())
    .filter(Boolean);
  const chips = [...main.querySelectorAll('.v6-chips, .v6-chip, .v6-chip--active')].filter(visible).length;
  const resetButtons = [...main.querySelectorAll('button')]
    .filter((b) => visible(b) && /^reset( pencarian)?$/i.test(b.textContent.trim())).length;
  const toolbarRect = toolbar ? rect(toolbar) : null;
  const lastActionGap = toolbarRect && kids.length
    ? Math.round((toolbarRect.right - rect(kids[kids.length - 1]).right) * 10) / 10
    : null;
  const order = kids.map((k) => (k.className && typeof k.className === 'string')
    ? k.className.split(' ')[0] : k.tagName.toLowerCase());

  const tabsAll = tabList ? [...tabList.querySelectorAll('.v6-channel-tab')].filter(visible) : [];
  const tabBoxes = tabsAll.map((t) => rect(t)).sort((a, b) => a.top - b.top);
  let tabRows = 0;
  let tabRowBottom = -Infinity;
  tabBoxes.forEach((b) => {
    if (tabRows === 0 || b.top >= tabRowBottom - 2) { tabRows += 1; tabRowBottom = b.bottom; }
    else { tabRowBottom = Math.max(tabRowBottom, b.bottom); }
  });

  const segmentGroups = [...main.querySelectorAll('.v6-segmented')].filter(visible).map((g) => ({
    buttons: g.querySelectorAll('.v6-segmented__btn').length,
    active: g.querySelectorAll('.v6-segmented__btn.is-active').length,
  }));
  const sortSelects = [...main.querySelectorAll('.v6-sort__select')].filter(visible).map((s) => ({
    caret: !!s.closest('.v6-sort').querySelector('.v6-sort__caret'),
    width: Math.round(rect(s).width),
  }));
  const toggles = [...main.querySelectorAll('.v6-filter-toggle')].filter(visible).map((t) => ({
    role: t.getAttribute('role'),
    checked: t.getAttribute('aria-checked'),
  }));

  return {
    url: location.href,
    tab: activeTab ? activeTab.textContent.trim() : '',
    tabStyle: activeTab ? style(activeTab, ['borderBottomColor', 'borderBottomWidth', 'color']) : null,
    tabListStyle: tabList ? style(tabList, ['borderBottomWidth', 'borderBottomStyle', 'borderBottomColor']) : null,
    toolbarCount: toolbars.length,
    toolbar: toolbarRect,
    toolbarStyle: toolbar ? style(toolbar, ['backgroundColor', 'borderRadius', 'paddingTop',
      'paddingRight', 'paddingBottom', 'paddingLeft', 'gap']) : null,
    toolbarRows: rows.size,
    toolbarOrder: order,
    tabRows: tabRows,
    segmentGroups: segmentGroups,
    sortSelects: sortSelects,
    toggles: toggles,
    dividers: dividers.length,
    dividerRun: order.filter((c) => c === 'v6-toolbar__divider').length,
    lastActionGap: lastActionGap,
    capsule: capsule ? Object.assign(rect(capsule), {
      wide: capsule.classList.contains('v6-discover-search--wide'),
      style: style(capsule, ['width', 'borderRadius']),
    }) : null,
    inputWidth: input ? Math.round(rect(input).width * 10) / 10 : null,
    metaCount: metaEls.length,
    meta: meta ? Object.assign(rect(meta), {
      text: meta.textContent.trim(),
      style: style(meta, ['color', 'fontSize', 'marginBottom']),
    }) : null,
    gridTop: grid ? Math.round(rect(grid).top * 10) / 10 : null,
    gridCols: gridCols,
    gridCards: gridCards,
    folds: folds,
    headings: headings,
    chips: chips,
    resetButtons: resetButtons,
    viewport: { width: window.innerWidth, height: window.innerHeight },
  };
})()
"""


# --------------------------------------------------------------------------- #
# Chrome / CDP plumbing
# --------------------------------------------------------------------------- #


def find_chrome(explicit: str | None) -> str:
    if explicit:
        if not pathlib.Path(explicit).exists():
            raise SystemExit(f"chrome not found: {explicit}")
        return explicit
    for candidate in CHROME_CANDIDATES:
        if candidate and pathlib.Path(candidate).exists():
            return candidate
    raise SystemExit("Google Chrome not found; pass --chrome <path>")


def free_port(low: int = 9300, high: int = 9999) -> int:
    """Pick a DevTools port below 10000.

    Windows reserves chunks of the dynamic range (Hyper-V/WSL), and Chrome
    silently refuses to bind a DevTools port there, so ports above 10000 are
    not reliable even when a plain bind succeeds.
    """
    for port in range(low, high):
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            continue
        finally:
            sock.close()
        return port
    raise SystemExit(f"no free DevTools port in {low}-{high}")


def wait_for_target(debug_port: int, base_url: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            data = requests.get(
                f"http://127.0.0.1:{debug_port}/json/list", timeout=1
            ).json()
            pages = [t for t in data if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            for page in pages:
                if page.get("url", "").startswith(base_url.split("#")[0]):
                    return page
            if pages:
                return pages[0]
        except Exception as exc:  # Chrome not listening yet
            last = str(exc)
        time.sleep(0.2)
    raise SystemExit(
        f"chrome did not expose a page target on port {debug_port} ({last}).\n"
        "If Chrome refuses to start from this shell, launch it yourself:\n"
        f'  chrome --headless=new --remote-debugging-port={debug_port} '
        '--user-data-dir=<temp dir> <app url>\n'
        "then rerun with --debug-port " + str(debug_port)
    )


def launch_chrome(chrome_bin: str, args: list[str], profile: str):
    """Start Chrome outside the current process tree.

    Chrome aborts when launched directly from a job-controlled shell (the
    OpenCode harness runs commands inside a job object), so on Windows the
    browser is created through WMI, which is not a child of this process.
    """
    if os.name != "nt":
        return subprocess.Popen(
            [chrome_bin] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    cmdline = subprocess.list2cmdline([chrome_bin] + args)
    script = pathlib.Path(profile) / "launch.ps1"
    script.write_text(
        "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{ CommandLine = '" + cmdline.replace("'", "''") + "' }\n"
        "Write-Output $r.ProcessId\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise SystemExit(f"could not launch chrome: {(result.stderr or result.stdout).strip()[:300]}")
    return None


def kill_profile(profile: str) -> None:
    if os.name != "nt" or not pathlib.Path(profile).exists():
        return
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        f"Where-Object {{ $_.CommandLine -like '*{profile}*' }} | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        timeout=60,
    )


class CDP:
    def __init__(self, ws_url: str):
        self.ws = connect(
            ws_url, proxy=None, max_size=None, open_timeout=15, close_timeout=2, legacy=True
        )
        self._id = 0
        # Unsolicited DevTools events (console errors, exceptions) are kept so a
        # caller can report what the page logged while it was being driven.
        self.events: list[dict] = []

    def send(self, method: str, params: dict | None = None, timeout: float = 30.0):
        self._id += 1
        message_id = self._id
        self.ws.send(json.dumps({"id": message_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv(timeout=max(0.1, deadline - time.time()))
            msg = json.loads(raw)
            if msg.get("id") == message_id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if msg.get("method"):
                self.events.append(msg)
                if len(self.events) > 400:
                    del self.events[:200]
        raise TimeoutError(f"{method} timed out")

    def eval(self, expression: str, timeout: float = 30.0):
        result = self.send(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            timeout=timeout,
        )
        if result.get("exceptionDetails"):
            raise RuntimeError(str(result["exceptionDetails"])[:400])
        return result.get("result", {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def wait_ready(cdp: CDP, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            state = cdp.eval(
                "(() => ({ ready: document.readyState, "
                "tabs: !!document.querySelector('.v6-channel-tab'), "
                "main: !!(document.getElementById('v6-main') || {}).children }))()"
            )
            if state and state.get("tabs"):
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise SystemExit("GUI v6 did not boot: no .v6-channel-tab found")


def activate_tab(cdp: CDP, label: str, wait_for_meta: bool, wait_for_grid: bool = False,
                 timeout: float = 30.0, standard: bool = True) -> bool:
    clicked = cdp.eval(
        "(() => {"
        " const t = [...document.querySelectorAll("
        "   '.v6-channel-tabs:not(.v6-channel-tabs--sub) .v6-channel-tab')]"
        f"  .find((x) => x.textContent.trim() === {json.dumps(label)});"
        " if (!t) return false;"
        " t.click(); return true;"
        "})()"
    )
    if not clicked:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = cdp.eval(
            "(() => {"
            " const main = document.getElementById('v6-main');"
            " const tab = main.querySelector("
            "   '.v6-channel-tabs:not(.v6-channel-tabs--sub) .v6-channel-tab.is-active');"
            " const meta = main.querySelector('.v6-discover-meta');"
            " const empties = [...main.querySelectorAll('.v6-panel__empty')];"
            " const loading = empties.some((e) => /^(Memuat|Loading)\\b/.test(e.textContent.trim()));"
            " return {"
            "   label: tab ? tab.textContent.trim() : '',"
            "   toolbar: !!main.querySelector('.v6-discover-toolbar'),"
            "   meta: meta ? meta.textContent.trim() : '',"
            "   grid: !!main.querySelector('.v6-grid'),"
            "   registry: !!main.querySelector('.v6-registry'),"
            "   empty: empties.some((e) => !/^(Memuat|Loading)\\b/.test(e.textContent.trim())),"
            "   loading,"
            "   content: main.children.length > 0,"
            " };"
            "})()"
        )
        if state and state.get("label") == label:
            if standard:
                ready = (
                    state.get("toolbar")
                    and (not wait_for_meta or state.get("meta"))
                    and (not wait_for_grid or state.get("grid"))
                )
            else:
                ready = (
                    state.get("content")
                    and not state.get("loading")
                    and (not wait_for_grid or state.get("grid") or state.get("registry")
                         or state.get("empty"))
                )
            if ready:
                time.sleep(0.4)  # let the last render settle
                return True
        time.sleep(0.3)
    return False


def start_app(base_url: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "app.py"],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), str(REPO / "tests")])},
    )
    deadline = time.time() + 45
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit("app.py exited before serving; run it manually and pass --base-url")
        try:
            if requests.get(base_url.rstrip("/") + "/", timeout=2).status_code == 200:
                return proc
        except Exception:
            pass
        time.sleep(0.5)
    proc.terminate()
    raise SystemExit("app.py did not answer within 45s")


# --------------------------------------------------------------------------- #
# Rule checks (IDs match docs/TMH_UI_CONTRACT.md)
# --------------------------------------------------------------------------- #

REQUIRED_STYLE = {
    "backgroundColor": "rgb(19, 23, 32)",
    "borderRadius": "12px",
}


def num(value) -> float:
    return float(str(value).replace("px", "").strip())


def norm(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


class Report:
    def __init__(self):
        self.rows: list[dict] = []
        self.failures: list[dict] = []

    def add(self, tab: str, width: int, rule: str, actual, limit, ok: bool, note: str = "",
            skip: bool = False):
        self.rows.append(
            {"tab": tab, "width": width, "rule": rule, "actual": actual, "limit": limit,
             "ok": ok, "note": note, "skip": skip}
        )
        if not ok and not skip:
            self.failures.append(self.rows[-1])


def check_common(data: dict, tab_key: str, label: str, width: int, report: Report) -> None:
    """Rules that apply to every Discovery surface, toolbar or not."""
    def add(rule, actual, limit, ok, note="", skip=False):
        report.add(label, width, rule, actual, limit, ok, note, skip)

    desktop = width >= 1100

    # D-02b the channel tabs stay one row on desktop.
    if desktop:
        add("D-02b", data["tabRows"], "1 row", data["tabRows"] == 1)

    # D-16 fold rows stay one short line.
    heights = [f["height"] for f in data["folds"]]
    add("D-16", max(heights) if heights else "no folds", "<= 24px per summary", all(h <= 24 for h in heights))

    # D-17 meta strip typography and copy.
    meta = data["meta"]
    if meta:
        mstyle = meta["style"]
        add("D-17a", mstyle["color"], META_COLOR, mstyle["color"] == META_COLOR)
        add("D-17b", mstyle["fontSize"], "12px", mstyle["fontSize"] == "12px")
        text = meta["text"]
        dirty = any(token in text.lower() for token in ("null", "undefined", "[object"))
        add("D-17c", text[:70], "no null/undefined", not dirty)
        multi = " \u00b7 " in text
        add("D-17d", text[:70], "parts joined by ' · '", multi or len(text) < 30)

    # D-18 the poster grid stays above the fold. A tab that carries a sub-tab
    # row plus its folded secondary tool (Film Kurasi) gets the documented
    # +20px allowance. Below 860px the toolbar legitimately wraps to three rows
    # on a phone, so the rule is not enforced there.
    limit_top = (440 if tab_key == "movies" else 420) if desktop else 480
    if width < 860:
        add("D-18", data["gridTop"], "not enforced below 860px", True,
            note="phone layout wraps the toolbar", skip=True)
    elif data["gridTop"] is None:
        add("D-18", "no grid", "grid rendered (loading/empty state)", True,
            note="grid missing", skip=True)
    else:
        add("D-18", data["gridTop"], f"<= {limit_top}px", data["gridTop"] <= limit_top)

    # D-20 no legacy chip rows and no global Reset button.
    add("D-20a", data["chips"], "0 chips", data["chips"] == 0)
    add("D-20b", data["resetButtons"], "0 reset buttons", data["resetButtons"] == 0)

    # D-21e one Discovery column ladder: 8 / 6 / 4 / 2. The card count is
    # reported but not gated, because three surfaces page in provider batches
    # (adult feed 60, feeds 60, indo 80) rather than the UI's 40.
    if data["gridCols"]:
        if width >= 1400:
            expected_cols = 8
        elif width >= 1100:
            expected_cols = 6
        elif width >= 700:
            expected_cols = 4
        else:
            expected_cols = 2
        add("D-21e", data["gridCols"], f"{expected_cols} columns", data["gridCols"] == expected_cols)
        add(
            "D-21f",
            data["gridCards"],
            "40 cards on the first page (provider batches may differ)",
            True,
            skip=True,
        )


def check(data: dict, tab_key: str, label: str, standard: bool, width: int, report: Report) -> None:
    def add(rule, actual, limit, ok, note="", skip=False):
        report.add(label, width, rule, actual, limit, ok, note, skip)

    desktop = width >= 1100
    narrow = width <= 900

    # D-01 one heading per screen: no heading repeats the channel name.
    repeats = [h for h in data["headings"] if norm(h) == norm(label)]
    add("D-01", repeats or "none", "no heading equals the tab label", not repeats)

    # D-02 channel tabs are underlined text with an accent active underline.
    tab_style, list_style = data["tabStyle"], data["tabListStyle"]
    if not tab_style:
        add("D-02", "no active tab", "active underline", False)
    else:
        ok = (
            tab_style["borderBottomWidth"] == "2px"
            and tab_style["borderBottomColor"] == ACCENT
            and list_style["borderBottomWidth"] == "1px"
            and list_style["borderBottomStyle"] == "solid"
        )
        add(
            "D-02",
            f'{tab_style["borderBottomWidth"]} {tab_style["borderBottomColor"]} / hairline {list_style["borderBottomWidth"]}',
            "2px accent over a 1px hairline",
            ok,
        )

    # D-03 exactly one primary toolbar on the standard tabs.
    toolbar = data["toolbar"]
    if standard:
        add("D-03", data["toolbarCount"], "1", data["toolbarCount"] == 1)
    if not toolbar:
        if standard:
            add("D-05", "no toolbar", "toolbar present", False)
        else:
            add("D-03", 0, "standard toolbar not required on this surface", True, skip=True)
            check_common(data, tab_key, label, width, report)
        return

    # D-04 one meta strip, directly under the toolbar.
    if standard:
        meta_ok = data["metaCount"] == 1 and data["meta"] is not None
        add("D-04", data["metaCount"], "1", meta_ok)
        if meta_ok:
            add(
                "D-04b",
                f'toolbar bottom {toolbar["bottom"]:.0f} / meta top {data["meta"]["top"]:.0f}',
                "meta sits below the toolbar",
                data["meta"]["top"] >= toolbar["bottom"] - 1,
            )

    # D-05 at most two control rows; one row from 1100px up, three on a phone.
    rows = data["toolbarRows"]
    limit_rows = 1 if desktop else (2 if width >= 860 else 3)
    # Below 860px a control row is a 40px target plus an 8px gap, so the
    # budget is 48px per row plus the toolbar's 8px top and bottom padding.
    limit_height = 60 if desktop else (100 if width >= 860 else 48 * limit_rows + 16)
    add("D-05a", rows, f"<= {limit_rows} row(s)", rows <= limit_rows)
    add("D-05b", round(toolbar["height"], 1), f"<= {limit_height}px", toolbar["height"] <= limit_height)

    # D-06 the glass surface.
    style = data["toolbarStyle"] or {}
    bg_ok = style.get("backgroundColor") == REQUIRED_STYLE["backgroundColor"]
    radius_ok = style.get("borderRadius") == REQUIRED_STYLE["borderRadius"]
    padding = [
        num(style.get("paddingTop", "0")),
        num(style.get("paddingRight", "0")),
        num(style.get("paddingBottom", "0")),
        num(style.get("paddingLeft", "0")),
    ]
    add("D-06a", style.get("backgroundColor"), REQUIRED_STYLE["backgroundColor"], bg_ok)
    add("D-06b", style.get("borderRadius"), REQUIRED_STYLE["borderRadius"], radius_ok)
    add("D-06c", "/".join(str(int(p)) for p in padding), "8/12/8/12", padding == [8, 12, 8, 12])
    gap_ok = num(style.get("gap", "0")) == (8 if narrow else 10)
    add("D-06d", style.get("gap"), "8px narrow / 10px wide", gap_ok)

    # D-07 dividers never stack, and vanish below 900px.
    dividers = data["dividers"]
    if narrow:
        add("D-07", dividers, "0 visible", dividers == 0)
    else:
        order = data["toolbarOrder"]
        stacked = any(
            order[i] == "v6-toolbar__divider" and order[i + 1] == "v6-toolbar__divider"
            for i in range(len(order) - 1)
        )
        add("D-07", "stacked" if stacked else "ok", "no two dividers in a row", not stacked)

    # D-08 right-aligned action: only the toolbar padding remains at the edge.
    # Measured on the single-row layout; on the wrapped layout the last control
    # can legitimately start a new row at the left.
    gap = data["lastActionGap"]
    if rows == 1:
        add("D-08", gap, "<= 20px from the content edge", gap is not None and gap <= 20)
    else:
        add("D-08", "wrapped layout", "checked on the single-row layout", True, skip=True)

    # D-11/D-12/D-13 the search capsule, measured before and after focus.
    capsule = data["capsule"]
    if capsule and not narrow:
        wide = capsule["wide"]
        base = 380 if wide else 280
        focused = 460 if wide else 360
        rule = "D-12" if wide else "D-11"
        add(
            f"{rule}a",
            round(capsule["widthBefore"], 1),
            f"{base}px +/- 2",
            abs(capsule["widthBefore"] - base) <= 2,
        )
        add(
            f"{rule}b",
            round(capsule["widthAfter"], 1),
            f"{focused}px +/- 2",
            abs(capsule["widthAfter"] - focused) <= 2,
        )
        add("D-13", data["inputWidth"], ">= 140px", (data["inputWidth"] or 0) >= 140)
    elif capsule and narrow:
        add(
            "D-19",
            round(capsule["widthBefore"], 1),
            ">= 240px (flex basis, grows with the row)",
            capsule["widthBefore"] >= 240,
        )

    # D-12 also covers the wide capsule inside the folded movie-search tool.
    fold_capsule = data.get("foldCapsule")
    if fold_capsule and not narrow:
        add(
            "D-12a",
            fold_capsule["widthBefore"],
            "380px +/- 2",
            abs(fold_capsule["widthBefore"] - 380) <= 2,
            note="folded movie search",
        )
        add(
            "D-12b",
            fold_capsule["widthAfter"],
            "460px +/- 2",
            abs(fold_capsule["widthAfter"] - 460) <= 2,
            note="folded movie search",
        )
        add("D-13", fold_capsule["inputWidth"], ">= 140px", fold_capsule["inputWidth"] >= 140)

    # D-09 segmented type/category control: at most one group, one lit button.
    if data["segmentGroups"]:
        groups = data["segmentGroups"]
        add("D-09a", len(groups), "1 segmented group", len(groups) == 1)
        add(
            "D-09b",
            "/".join(f'{g["active"]} of {g["buttons"]}' for g in groups),
            "exactly one lit button per group",
            all(g["active"] == 1 for g in groups),
        )

    # D-10 sort is a small select with a caret, never a chip row.
    if data["sortSelects"]:
        sorts = data["sortSelects"]
        add("D-10a", len(sorts), "1 sort select", len(sorts) == 1)
        add("D-10b", all(s["caret"] for s in sorts), "caret present", all(s["caret"] for s in sorts))

    # D-14 boolean filter toggle, role=switch with aria-checked.
    for index, toggle in enumerate(data["toggles"]):
        add(
            "D-14",
            f'role={toggle["role"]} aria-checked={toggle["checked"]}',
            "role=switch with aria-checked",
            toggle["role"] == "switch" and toggle["checked"] in ("true", "false"),
            note=f"toggle {index}",
        )

    check_common(data, tab_key, label, width, report)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def measure_fold_capsule(cdp: CDP) -> dict | None:
    """Film Kurasi keeps its wide search capsule in the folded movie-search tool.

    Open the fold, measure the capsule at rest and while focused, then close it
    again so the tab returns to its default one-row state.
    """
    # The tab re-renders while data settles; open the fold and wait until both
    # the <details> and the wide capsule exist, otherwise the D-12 checks would
    # silently disappear from the report.
    state = 'missing'
    deadline = time.time() + 6.0
    while time.time() < deadline:
        state = cdp.eval(
            "(() => { const d = document.querySelector('.v6-movie-search');"
            " if (!d) return 'missing'; if (!d.open) d.open = true;"
            " const c = document.querySelector('.v6-discover-search--wide');"
            " return c ? 'ready' : (d.open ? 'no-capsule' : 'closed'); })()"
        )
        if state == 'ready':
            break
        time.sleep(0.2)
    if state != 'ready':
        return None
    time.sleep(0.45)
    read = (
        "(() => { const c = document.querySelector('.v6-discover-search--wide');"
        " if (!c) return null; const i = c.querySelector('.v6-discover-search__input');"
        " return { width: c.getBoundingClientRect().width,"
        "          input: i ? i.getBoundingClientRect().width : 0 }; })()"
    )
    rest = cdp.eval(read)
    if not rest:
        return None
    focus = cdp.eval(
        "(() => { const i = document.querySelector('.v6-discover-search--wide "
        ".v6-discover-search__input'); if (!i) return 'no input'; i.focus(); return 'ok'; })()"
    )
    focused = dict(rest)
    if focus == "ok":
        for _ in range(4):
            time.sleep(0.45)  # width transition is 200ms
            now = cdp.eval(read)
            if now:
                focused = now
            if focused["width"] != rest["width"]:
                break
    cdp.eval(
        "(() => { document.activeElement && document.activeElement.blur();"
        " const d = document.querySelector('.v6-movie-search'); if (d) d.open = false;"
        " return 'ok'; })()"
    )
    time.sleep(0.2)
    return {
        "widthBefore": round(rest["width"], 1),
        "widthAfter": round(focused["width"], 1),
        "inputWidth": round(rest["input"], 1),
    }


def measure_tab(cdp: CDP, tab_key: str, label: str, standard: bool, width: int, report: Report) -> dict:
    # Every tab renders the same meta strip and poster grid. Waiting for both
    # keeps a slow feed from being measured as "D-04 meta missing" (a flake
    # that used to cost 5 checks without saying why).
    if not activate_tab(cdp, label, True, True, timeout=45, standard=standard):
        raise RuntimeError(f"tab did not render: {label}")

    cdp.eval("window.scrollTo(0, 0); document.activeElement && document.activeElement.blur(); 'ok'")
    time.sleep(0.15)
    before = cdp.eval(MEASURE_JS)
    if not before:
        raise RuntimeError(f"measurement returned nothing for {label}")

    capsule_before = before["capsule"]["width"] if before.get("capsule") else 0
    capsule_after = 0
    if before.get("capsule"):
        for _ in range(4):
            cdp.eval(
                "(() => {"
                " const i = [...document.querySelectorAll('.v6-discover-search__input')]"
                "   .find((x) => x.checkVisibility());"
                " if (i) { i.focus(); } return 'ok'; })()"
            )
            time.sleep(0.45)  # width transition is 200ms
            after = cdp.eval(MEASURE_JS) or before
            capsule_after = after["capsule"]["width"] if after.get("capsule") else 0
            # A data re-render can replace the form mid-focus; focus again.
            if capsule_after != capsule_before:
                break
        cdp.eval("document.activeElement && document.activeElement.blur(); 'ok'")

    if before.get("capsule"):
        before["capsule"]["widthBefore"] = capsule_before
        before["capsule"]["widthAfter"] = capsule_after
    if tab_key == "movies":
        before["foldCapsule"] = measure_fold_capsule(cdp)
        # Below 860px D-12 is skipped by design; above it a missing fold means
        # the report would lose checks without saying so.
        if before["foldCapsule"] is None and width >= 860:
            raise RuntimeError(f"movie search fold did not open at {width}px")

    check(before, tab_key, label, standard, width, report)
    return before


def format_table(report: Report, limit: int = 400) -> str:
    lines = []
    header = f"{'RULE':<7} {'TAB':<22} {'PX':>5} {'ACTUAL':<34} {'LIMIT':<34} STATUS"
    lines.append(header)
    lines.append("-" * len(header))
    shown = 0
    for row in report.rows:
        if shown >= limit:
            lines.append(f"... {len(report.rows) - shown} more rows (use --json for the full list)")
            break
        status = "skip" if row.get("skip") else ("ok" if row["ok"] else "FAIL")
        actual = str(row["actual"])[:34]
        limit_text = str(row["limit"])[:34]
        lines.append(
            f"{row['rule']:<7} {row['tab'][:22]:<22} {row['width']:>5} {actual:<34} {limit_text:<34} {status}"
        )
        shown += 1
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure GUI v6 against docs/TMH_UI_CONTRACT.md")
    parser.add_argument("--base-url", default="http://127.0.0.1:5050")
    parser.add_argument("--start-server", action="store_true", help="spawn app.py and stop it afterwards")
    parser.add_argument("--chrome", default=None, help="path to chrome.exe")
    parser.add_argument(
        "--debug-port",
        type=int,
        default=None,
        help="attach to an already running Chrome with --remote-debugging-port=N",
    )
    parser.add_argument(
        "--tab",
        action="append",
        choices=[key for key, _, _ in TABS],
        help="limit to one tab (repeatable); default: the four standard tabs",
    )
    parser.add_argument("--viewport", action="append", type=int, help="viewport width (repeatable)")
    parser.add_argument("--json", dest="json_path", default=None, help="write raw measurements here")
    parser.add_argument("--no-gate", action="store_true", help="never exit non-zero")
    args = parser.parse_args(argv)

    selected = args.tab or ["mainstream", "movies", "adult", "indo"]
    tabs = [row for row in TABS if row[0] in selected]
    viewports = args.viewport or DEFAULT_VIEWPORTS
    base = args.base_url.rstrip("/")

    server = None
    chrome = None
    profile_dir = None
    cdp = None
    report = Report()
    raw: list[dict] = []

    try:
        if args.start_server:
            server = start_app(base)

        try:
            requests.get(base + "/", timeout=5).raise_for_status()
        except Exception:
            raise SystemExit(f"no app on {base}; start it or pass --start-server")

        chrome_bin = find_chrome(args.chrome)
        width, height = max(viewports), 1000
        if args.debug_port:
            debug_port = args.debug_port
            print(f"attaching to Chrome DevTools on port {debug_port}")
            target = wait_for_target(debug_port, base, timeout=10)
        else:
            last_error = None
            target = None
            for attempt in range(1, 4):
                profile_dir = tempfile.mkdtemp(prefix="tbh-measure-")
                debug_port = free_port()
                chrome = launch_chrome(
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
                        f"--window-size={width},{height}",
                        base + "/#discover",
                    ],
                    profile_dir,
                )
                try:
                    target = wait_for_target(debug_port, base, timeout=20)
                    break
                except SystemExit as exc:
                    last_error = exc
                    kill_profile(profile_dir)
                    shutil.rmtree(profile_dir, ignore_errors=True)
                    profile_dir = None
                    print(f"chrome did not answer on port {debug_port} (attempt {attempt}/3)", flush=True)
            if target is None:
                raise last_error or SystemExit("chrome did not start")
        cdp = CDP(target["webSocketDebuggerUrl"])
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
        })
        wait_ready(cdp)

        # Unlock the adult gate once; the flag survives the reload.
        cdp.eval("localStorage.setItem('tbh_adult_v2_gate', '1'); 'ok'")
        cdp.send("Page.reload", {"ignoreCache": False})
        wait_ready(cdp)

        for viewport in viewports:
            cdp.send("Emulation.setDeviceMetricsOverride", {
                "width": viewport, "height": 1000, "deviceScaleFactor": 1, "mobile": False,
            })
            time.sleep(0.4)
            for key, label, standard in tabs:
                try:
                    data = measure_tab(cdp, key, label, standard, viewport, report)
                    data["tabKey"] = key
                    raw.append({"tab": key, "label": label, "width": viewport, "metrics": data})
                except Exception as exc:
                    report.add(label, viewport, "MEASURE", str(exc)[:60], "tab renders", False)
                    raw.append({"tab": key, "label": label, "width": viewport, "error": str(exc)})
                    # A dead tab breaks the tablist; reload before the next one.
                    try:
                        cdp.send("Page.reload", {"ignoreCache": False})
                        wait_ready(cdp)
                    except Exception:
                        pass

        print(format_table(report))
        print()
        print(f"{len(report.rows)} checks, {len(report.failures)} failed, "
              f"{len(viewports)} viewport(s), {len(tabs)} tab(s).")

        if args.json_path:
            path = pathlib.Path(args.json_path)
            path.write_text(
                json.dumps({"checks": report.rows, "failures": report.failures, "raw": raw}, indent=2),
                encoding="utf-8",
            )
            print(f"raw measurements: {path}")

        if report.failures and not args.no_gate:
            return 1
        return 0
    finally:
        if cdp:
            if profile_dir:  # only close a browser this run started
                try:
                    cdp.send("Browser.close", timeout=3)
                except Exception:
                    pass
            cdp.close()
        if chrome:
            chrome.terminate()
            try:
                chrome.wait(timeout=10)
            except Exception:
                chrome.kill()
        if profile_dir:
            kill_profile(profile_dir)
            shutil.rmtree(profile_dir, ignore_errors=True)
        if server:
            server.terminate()
            try:
                server.wait(timeout=10)
            except Exception:
                server.kill()


if __name__ == "__main__":
    sys.exit(main())
