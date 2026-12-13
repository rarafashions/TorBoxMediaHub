# TMH UI/UX Contract

Status: **active foundation for GUI v6**  
Scope: Home, Katalog, Your Videos, Series, Discovery Hub, Video Feeds/Roxxy,
Trakt, Playlist, Downloads, Intelligence, Settings, and all adult-gated
surfaces.

## Product boundary

- GUI v6 is the only actively developed application shell.
- v2, v3, v4, v5, `index.html`, and `templates/roxxy.html` are retired
  compatibility surfaces. They must not receive new features.
- Roxxy functionality is native inside the v6 `roxxy` view. `/roxxy` is not a
  second application UI.
- Adult provider boundaries, PornDB's separate catalogue, 18+ gates, and
  source-specific safety rules remain intact.

## Component contracts

### Buttons

Use shared v6 button classes and semantic roles:

| Role | Visual meaning |
| --- | --- |
| Primary | Main next action |
| Secondary | Supporting action |
| Success | Completed/available/send cached |
| Warning | Incomplete, uncertain, upgrade |
| Danger | Delete, disconnect, destructive action |
| Cancel | Abort an active operation; red outline/fill |

Every async button must disable itself, show progress text, restore itself in
`finally`, and expose the server error. Disabled buttons must explain why.

### Status vocabulary

Library state is exactly one of:

- `IN LIBRARY`
- `WAS IN LIBRARY`
- `NOT IN LIBRARY`

Other state families must not be mixed into Library badges:

- watch: `UNWATCHED`, `IN PROGRESS`, `WATCHED`
- source cache: `CACHED`, `UNCACHED`, `CACHE UNKNOWN`
- operation: `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`

### Video cards

The compact order is poster, relevant state badges, title, one metadata line,
and one primary action. Secondary metadata belongs in hover/focus detail or the
detail drawer. Do not put a paragraph of provider text inside a card.

Library-state badges answer a discovery question: whether a provider result
already exists in the user's Library, existed there before, or has never been
added. Therefore:

- **Discovery, Video Feeds, Adult/Indo Finder, and Home discovery rails** may
  show `IN LIBRARY`, `WAS IN LIBRARY`, or `NOT IN LIBRARY`.
- **Finder Manual** is a dedicated Discovery tab immediately after Smart Indo
  Finder. It remains behind the adult gate and is limited to text/code
  availability searches plus cached/uncached/NZB submission actions.
- **Katalog** is already the Library surface, so its cards must not show an
  `IN LIBRARY` badge. The category badge remains visible.
- **Your Videos** is also a Library subset, so its cards and detail drawer must
  not show an `IN LIBRARY` badge.
- **Home local/smart rails** are Library rows and must not show the badge;
  only discovery-backed Home rails use the three-state status.

### Search and filters

Search fields are compact by default and expand on focus. Filters use compact
chips or small inline selects; large standalone form boxes are prohibited
unless the field is multi-line or requires explanation.

### Async operations

Long operations use the shared operation contract: loading state, partial
results, provider-level diagnostics, progress where available, and a visible
red **Batal** control. User cancellation is not shown as a network failure.

Every API step that can take more than about a second must explain what is
happening instead of leaving a bare spinner: name the stage ("tahap 1",
"tahap 2", "indexer publik", "Prowlarr/Jackett"), say that already-rendered
results are usable, and keep the note visible until the step finishes or
fails. When a slow step is split into stages, render the fast stage first and
append the slow stage afterwards; never block the whole panel on the slowest
provider.

## Surface rules

### Home

Home is a cinematic dashboard: continue watching, recently added, smart rails,
and discovery highlights. It must not duplicate the complete Katalog browser
or expose a second Browse Katalog control.

### Your Videos

Your Videos is the premium/luxury home-theater surface. Cards are artwork-first
and command-light: no action-button rows on cards. Filtering is limited to
search, category, watched state, source, and compact advanced filters. Playback
and editing actions belong in the focused detail drawer.

### Discovery and Video Feeds

Discovery cards use the shared Library state, source card, capability, and
operation contracts. Direct Link, playback, torrents, NZB, and local engines
retain their provider-specific rules but share presentation.

### Status vocabulary

Every status on every surface comes from `static/ui/core/status.js`. The module
exports, for each state, a `label`, `tone`, `icon`, `hint`, and `aria`:

- `LIBRARY_STATUS` — `IN LIBRARY`, `WAS IN LIBRARY`, `NOT IN LIBRARY`.
- `OPERATION_STATUS` — queued, downloading, running, starting, completed, ok,
  failed, cancelled, skipped, deleted, idle.
- `AUDIT_STATUS` — verified, flagged, missing, failed.

Views must not hard-code a status label or tone class. `statusToneClass()`
maps a tone to the CSS family (`v6-badge`, `v6-tag`, `library-status`, `tag`,
`card__lib-badge`, `v6-pill`, `pill`), so one state cannot render with a
different colour in another view. Removal reasons come from
`removalReasonLabel()`, and every date rendered inside a status uses
`formatStatusDate()` (id-ID, e.g. `13 Des 2026, 01.01`) instead of a raw ISO
string.

### Trakt

Trakt follows the existing `docs/TraktTV-Base-Design.md` cinema dashboard
direction, while using TMH's shared card, badge, button, loading, and error
contracts.

The Trakt view is presented as a cinema dashboard: a branded hero/status area,
compact search controls and feed summary cards that also act as the
Recommended/Watchlist/Liked Lists navigator. It provides a read-only
movie/serial title search and an explicit **Sync watched** action. Sync is
one-way from local watched Library items to Trakt History, skips rows without
TMDB IDs, and never runs automatically.

`POST /api/trakt/sync` (`scope: "watched" | "two_way"`) returns
`submitted`, `movies`, `shows`, `skipped`, `skipped_no_id`,
`skipped_no_episode`, `added`, `existing`, and `not_found`. Counters are
flattened from Trakt's per-type objects (`added.movies`, `added.episodes`, …)
so a successful call never fails with a cast error. Shows are pushed as exact
episodes (`seasons[].episodes[]`); a show row without an episode number is
skipped rather than marking the whole series watched. `media_items` has no
`media_type` column, so the client/server derive movie vs show from
`content_category` and season/episode fields. The UI toast reports the skipped
breakdown and says so explicitly when nothing was submitted.

## Accessibility and responsive requirements

- Keyboard focus must be visible.
- Modals trap focus and return focus to the opener.
- Async changes use `aria-live` and `aria-busy`.
- No status may rely on color alone.
- Touch targets should be at least 44px.
- Layouts are verified at 390px, 768px, and 1280px.

## Migration rule

New UI work goes into v6 modules/components only. A legacy surface may receive
only a security, data-integrity, or compatibility fix. Before removing a
retired route or file, confirm no active v6 route, redirect, test fixture, or
API consumer still depends on its page shell.
