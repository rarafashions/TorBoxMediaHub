import unittest

import classification_engine as classifier
import metadata_engine as metadata


class ConfirmedSiteRipEvidenceTests(unittest.TestCase):
    def test_confirmed_adult_parents_override_episodic_tv_guess(self):
        fixtures = [
            ("cr10037_3000.mp4", "College Rules Siterip 1080p"),
            ("za10003-The Road To Sisterhood.mp4", "HazeHer.Haze 720p Full Site Rip Hot Sexy College Sorority Hazing"),
            ("001.mp4", "Massage Czech site rip"),
        ]
        for filename, parent in fixtures:
            with self.subTest(parent=parent):
                self.assertEqual(metadata.parse_release_structure(filename, parent)["pre_category"], "english_adult")
                result = classifier.classify_media(filename, parent)
                self.assertEqual(result["detected_category"], "english_adult")
                self.assertEqual(result["classification_method"], "known_adult_site_rip_parent")

    def test_name_without_site_rip_and_unrelated_folders_do_not_become_adult(self):
        for parent in ("College Rules S01", "Czech site rip", "Other Series site rip", "Massage Czech documentary"):
            with self.subTest(parent=parent):
                self.assertIsNone(metadata._known_adult_site_rip_parent(parent))
                self.assertNotEqual(classifier.classify_media("episode S01E01.mkv", parent)["detected_category"], "english_adult")


if __name__ == "__main__":
    unittest.main()
