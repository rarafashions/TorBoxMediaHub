"""Static accessibility contracts for the News custom detail overlays."""

import unittest
from pathlib import Path


NEWS_JS = (Path(__file__).resolve().parents[1] / "static" / "ui" / "views" / "news-entry.js").read_text(encoding="utf-8")


class NewsOverlayFocusContractTests(unittest.TestCase):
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
        self.assertIn('const countScopes = isAdult ? ["western", "jav"] : ["all", "actor", "director"]', NEWS_JS)
        self.assertIn('const requestCategory = n.category || "general";', NEWS_JS)
        self.assertIn('aState.loadedKey === reqKey', NEWS_JS)
        self.assertIn("const isCurrentRequest = () =>", NEWS_JS)
        self.assertIn("if (!isCurrentRequest()) return;", NEWS_JS)
        self.assertIn('text: Number.isFinite(directoryCounts[rk]) ? `${rl} (${directoryCounts[rk]})` : rl', NEWS_JS)
        self.assertIn('["artists_western", "English Performers", "western"]', NEWS_JS)
        self.assertIn('["artists_jav", "JAV Performers", "jav"]', NEWS_JS)

    def test_news_category_reset_invalidates_stale_content_and_requests(self):
        self.assertIn("export function resetNewsCategory(state, category)", NEWS_JS)
        self.assertIn("n.loadRequestSeq = (Number(n.loadRequestSeq) || 0) + 1", NEWS_JS)
        self.assertIn("n.articleFilterCounts = {};", NEWS_JS)
        self.assertIn("n.watchesCategory = \"\";", NEWS_JS)
        self.assertIn("if ((n.category || \"general\") !== cat) return;", NEWS_JS)
        self.assertIn("n.loading = false;", NEWS_JS)


if __name__ == "__main__":
    unittest.main()
