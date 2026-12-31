"""Static accessibility contracts for the News custom detail overlays."""

import unittest
from pathlib import Path


NEWS_JS = (Path(__file__).resolve().parents[1] / "static" / "ui" / "views" / "news-entry.js").read_text(encoding="utf-8")


class NewsOverlayFocusContractTests(unittest.TestCase):
    def test_taste_feedback_controls_are_present_and_accessible(self):
        self.assertIn('"/api/news/agent/feedback"', NEWS_JS)
        self.assertIn('"aria-pressed": String(pick.user_feedback === value)', NEWS_JS)
        self.assertIn('["like", "More like this"], ["dislike", "Not for me"]', NEWS_JS)
        self.assertIn('showTaste: true', NEWS_JS)
        self.assertIn('text: `${pick.taste_score}% Taste fit`', NEWS_JS)

    def test_custom_detail_overlays_share_keyboard_focus_management(self):
        self.assertIn("function containNewsOverlayFocus(overlay, onEscape)", NEWS_JS)
        self.assertIn('overlay.addEventListener("keydown", onKeyDown)', NEWS_JS)
        self.assertIn('if (event.key !== "Tab") return;', NEWS_JS)
        self.assertIn('if (event.key === "Escape")', NEWS_JS)
        self.assertIn("opener.isConnected", NEWS_JS)
        self.assertEqual(NEWS_JS.count("containNewsOverlayFocus(overlay, close)"), 2)

    def test_custom_detail_overlays_are_labelled_modal_dialogs(self):
        self.assertEqual(NEWS_JS.count('"aria-modal": "true"'), 2)
        self.assertIn('"aria-label": title || "Curated picks"', NEWS_JS)
        self.assertIn('"aria-label": artistSeed.name || "Artist details"', NEWS_JS)

    def test_news_filters_expose_matching_result_counts(self):
        self.assertIn("const countTypes = [\"all\", \"recommendation\", \"awards\", \"hot_news\"]", NEWS_JS)
        self.assertIn("text: Number.isFinite(count) ? `${label} (${count})` : label", NEWS_JS)
        self.assertIn('"aria-live": "polite"', NEWS_JS)
        self.assertIn("text: `${segLabel} (${count})`", NEWS_JS)
        self.assertIn("const segmentCounts = visiblePicks.reduce", NEWS_JS)

    def test_artist_directory_counts_cover_filters_and_guard_stale_category_responses(self):
        self.assertIn('directoryCounts: {},', NEWS_JS)
        self.assertIn("async function loadArtistFilterCounts(ctx)", NEWS_JS)
        self.assertIn('if (!activeType.startsWith("artists")) void loadArtistFilterCounts(ctx);', NEWS_JS)
        self.assertIn('"data-news-filter-key": key', NEWS_JS)
        self.assertIn('host.querySelector(`[data-news-filter-key="${key}"]`)', NEWS_JS)
        self.assertIn('const countScopes = isAdult ? ["western", "jav"] : ["all", "actor", "director"]', NEWS_JS)
        self.assertIn('const requestCategory = n.category || "general";', NEWS_JS)
        self.assertIn('aState.loadedKey === reqKey', NEWS_JS)
        self.assertIn("const isCurrentRequest = () =>", NEWS_JS)
        self.assertIn("if (!isCurrentRequest()) return;", NEWS_JS)
        self.assertIn('text: Number.isFinite(directoryCounts[rk]) ? `${rl} (${directoryCounts[rk]})` : rl', NEWS_JS)
        self.assertIn('["artists_western", "English Performers", "western"]', NEWS_JS)
        self.assertIn('["artists_jav", "JAV Performers", "jav"]', NEWS_JS)

    def test_opening_artist_detail_syncs_library_before_loading_works(self):
        start = NEWS_JS.index("async function openArtistDetailModal(ctx, artistSeed)")
        end = NEWS_JS.index("function buildArtistsDirectorySection(ctx)", start)
        detail_modal = NEWS_JS[start:end]
        sync_index = detail_modal.index('await api(`/api/artists/${encodeURIComponent(artistSeed.id)}/sync-library`, { method: "POST" })')
        profile_index = detail_modal.index('await api(`/api/artists/${encodeURIComponent(artistSeed.id)}`)')
        self.assertLess(sync_index, profile_index)
        self.assertIn('await api(`/api/artists/${encodeURIComponent(artistSeed.id)}`)', detail_modal)
        self.assertIn('text: "Sync Library"', NEWS_JS)
        self.assertIn('await api("/api/artists/sync-library", { method: "POST" })', NEWS_JS)

    def test_performer_filmography_supports_search_status_filters_and_covers(self):
        start = NEWS_JS.index("async function openArtistDetailModal(ctx, artistSeed)")
        end = NEWS_JS.index("function buildArtistsDirectorySection(ctx)", start)
        detail_modal = NEWS_JS[start:end]
        self.assertIn('"aria-label": "Filter filmography by title or release code"', detail_modal)
        self.assertIn('"aria-label": "Filter filmography by status"', detail_modal)
        self.assertIn('el("option", { value: "subtitled", text: "Subtitled" })', detail_modal)
        self.assertIn('el("option", { value: "with_cover", text: "With cover" })', detail_modal)
        self.assertIn('class: "tmh-news-work-card__cover"', detail_modal)
        self.assertIn('work.poster_url', detail_modal)
        self.assertIn("Showing ${visible} of ${works.length} films", detail_modal)
        self.assertIn('class: "tmh-news-magnet-source-group"', detail_modal)
        self.assertIn('class: "tmh-news-magnet-variant"', detail_modal)
        self.assertIn('text: variant.hasSub ? "Subtitled" : "No subtitles"', detail_modal)
        self.assertIn('const initialMagnets = Array.isArray(w.magnets) ? w.magnets : []', detail_modal)
        self.assertIn('if (initialMagnets.length) renderMagnetItems(magnetDrawer, w, initialMagnets)', detail_modal)
        self.assertIn('if (Array.isArray(w.magnets) && w.magnets.length)', detail_modal)

    def test_performer_can_search_configured_indexers_by_jav_code(self):
        start = NEWS_JS.index("async function openArtistDetailModal(ctx, artistSeed)")
        end = NEWS_JS.index("function buildArtistsDirectorySection(ctx)", start)
        detail_modal = NEWS_JS[start:end]
        self.assertIn('text: "Search Prowlarr + DrunkenSlug"', detail_modal)
        self.assertIn('q: w.release_code, content: "jav", stage, nzb: true', detail_modal)
        self.assertIn('Promise.all(["local", "configured"]', detail_modal)
        self.assertIn('const groups = new Map([["Prowlarr", []], ["DrunkenSlug", []]])', detail_modal)
        self.assertIn('text: "Send to TorBox"', detail_modal)

    def test_news_category_reset_invalidates_stale_content_and_requests(self):
        self.assertIn("export function resetNewsCategory(state, category)", NEWS_JS)
        self.assertIn("n.loadRequestSeq = (Number(n.loadRequestSeq) || 0) + 1", NEWS_JS)
        self.assertIn("n.articleFilterCounts = {};", NEWS_JS)
        self.assertIn("n.watchesCategory = \"\";", NEWS_JS)
        self.assertIn("if ((n.category || \"general\") !== cat) return;", NEWS_JS)
        self.assertIn("n.loading = false;", NEWS_JS)


if __name__ == "__main__":
    unittest.main()
