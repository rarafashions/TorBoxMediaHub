# Your Videos Responsive and Action Parity

Roadmap: **Fase 4 — Your Videos premium experience**.

Manual verification target: `/#/yourvideos` in GUI v6.

## Responsive matrix

| Viewport | Expected layout |
| --- | --- |
| 390px | Two poster columns, one-column spotlight, wrapped utility controls, full-width drawer action grid, no card jump on touch |
| 768px | Collapsible sidebar, full-width search row, wrapped controls and bulk actions, readable poster grid |
| 1280px | Fixed sidebar, inline utility bar, multi-column poster grid, slide-over detail drawer |

## Action parity checklist

- [ ] Search: debounce, server error, stale request cancellation.
- [ ] Category/source/quality/watch/advanced filters: active state, reload,
      empty result, and reset.
- [ ] Poster card: keyboard Enter/Space opens detail drawer.
- [ ] Browser playback: action busy state and player error toast.
- [ ] VLC/MPV playback: action error surfaced with browser fallback.
- [ ] Detail drawer: close button, Escape, backdrop, and focus return.
- [ ] Watched toggle: busy state, success/error toast, drawer refresh.
- [ ] Playlist action: picker opens and errors remain visible.
- [ ] Sync Cloud / Scan Lokal: busy state, task-start error, task chip.
- [ ] Bulk selection: selection count, cancel, watched operation, partial
      failure summary, and disabled duplicate submit.
- [ ] Bulk playlist: prompt cancellation, busy state, success/error handling.
- [ ] Retry mount and reload: busy state and recoverable error path.
- [ ] Mobile sidebar: open, Escape/backdrop close, and focus return.

Manual reproduction note: at each viewport, open `Your Videos`, exercise the
checklist from top to bottom, then repeat after navigating away and back. The
expected result is no duplicate request, no stuck busy button, no lost focus,
and no horizontal overflow.
