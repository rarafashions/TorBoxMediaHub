"""Genre label canonicalisation (UX-07, finding #29).

Providers send the same genre in different shapes (`Fantasy`/`fantasy`,
`Hi-Def`/`Hd`, `VR`/`vr`), so the Intelligence tag wall read as a raw metadata
dump. Writers normalise through `genre_labels`, and the tag endpoint normalises
once more for rows stored before the fix.
"""

import unittest
from unittest.mock import patch

import app as app_module
from genre_labels import normalize_genre_label, normalize_genre_list


class GenreLabelTests(unittest.TestCase):
    def test_title_case_with_acronyms_and_placeholders(self):
        cases = {
            "fantasy": "Fantasy",
            "Fantasy": "Fantasy",
            "reality": "Reality",
            "black Man": "Black Man",
            "blond Hair": "Blond Hair",
            "hardcore": "Hardcore",
            "  big   tits ": "Big Tits",
            "VR": "VR",
            "vr": "VR",
            "4K": "4K",
            "Hd": "HD",
            "Hi-Def": "Hi-Def",
            "Sci-Fi & Fantasy": "Sci-Fi & Fantasy",
            "Action & Adventure": "Action & Adventure",
            "OnlyFans": "OnlyFans",
            "Genres": "",
            "n/a": "",
            "  ": "",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(expected, normalize_genre_label(raw))

    def test_lists_deduplicate_case_insensitively_and_cap(self):
        self.assertEqual(
            ["Fantasy", "4K", "Drama"],
            normalize_genre_list(["Fantasy", "fantasy", "Genres", "4k", "4K", "Drama"]),
        )
        many = [f"Tag {index}" for index in range(30)]
        self.assertEqual(20, len(normalize_genre_list(many)))
        self.assertEqual(["Action"], normalize_genre_list(["Action", ""], limit=20))

    def test_tag_wall_merges_casing_variants_and_drops_placeholders(self):
        items = [
            {"genres": ["fantasy", "Fantasy", "Genres", "4K"]},
            {"genres": ["Fantasy", "VR", "vr"]},
            {"genres": "Drama"},
            {"genres": None},
        ]
        with patch("database_manager.query_media_items", return_value=items), \
                patch("database_manager.get_library_search_history", return_value=[]), \
                patch("routes_admin._library_intelligence_related", return_value=[]):
            client = app_module.app.test_client()
            response = client.get("/api/library-intelligence")
        self.assertEqual(200, response.status_code)
        payload = response.get_json()
        tags = {row["tag"]: row["count"] for row in payload["tags"]}
        self.assertEqual({"Fantasy": 2, "4K": 1, "VR": 1, "Drama": 1}, tags)
        self.assertNotIn("Genres", tags)
        self.assertNotIn("fantasy", tags)


if __name__ == "__main__":
    unittest.main()
