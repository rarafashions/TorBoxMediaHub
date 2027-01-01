"""Strict JAV production-code registry golden tests (d2-multicat-10)."""

import unittest

import classification_engine as class_eng
import metadata_engine as meta_eng


class JavCodeRegistryTests(unittest.TestCase):
    def test_extended_registry_is_disjoint_and_canonical(self):
        self.assertEqual(len(meta_eng.JAV_EXTENDED_MAKER_PREFIXES), 170)
        for prefix in meta_eng.JAV_EXTENDED_MAKER_PREFIXES:
            self.assertTrue(prefix.isalpha() and prefix.isupper(), prefix)
            self.assertGreaterEqual(len(prefix), 3, prefix)
            self.assertNotIn(prefix, meta_eng.JAV_MAKER_PREFIXES)
            self.assertNotIn(prefix, meta_eng.JAV_NOISE_PREFIXES)

    def test_every_extended_prefix_accepts_explicit_hyphen_code(self):
        for prefix in sorted(meta_eng.JAV_EXTENDED_MAKER_PREFIXES):
            self.assertEqual(
                meta_eng.extract_jav_code(f"{prefix}-123", allow_generic_fallback=False),
                f"{prefix}-123",
            )

    def test_extended_prefix_rejects_unseparated_and_non_hyphen_forms(self):
        for prefix in sorted(meta_eng.JAV_EXTENDED_MAKER_PREFIXES):
            for variant in (f"{prefix} 123", f"{prefix}.123", f"{prefix}_123", f"{prefix}123"):
                self.assertIsNone(
                    meta_eng.extract_jav_code(variant, allow_generic_fallback=False),
                    variant,
                )

    def test_common_word_year_and_resolution_titles_are_not_jav_codes(self):
        for sample in (
            "Start 2020 1080p.mkv",
            "START.2020.1080p.WEB-DL.mkv",
            "Same 2019 Movie.mp4",
            "Sora 1080p.mp4",
        ):
            self.assertIsNone(
                meta_eng.extract_jav_code(sample, allow_generic_fallback=False),
                sample,
            )
        self.assertEqual(
            meta_eng.extract_jav_code("Start-672.mp4", allow_generic_fallback=False),
            "START-672",
        )

    def test_unlisted_two_letter_prefixes_remain_rejected(self):
        self.assertIsNone(meta_eng.extract_jav_code("EK-123", allow_generic_fallback=False))
        self.assertIsNone(meta_eng.extract_jav_code("HR-456", allow_generic_fallback=False))

    def test_legacy_maker_prefix_matching_is_unchanged(self):
        self.assertEqual(
            meta_eng.extract_jav_code("SSIS001", allow_generic_fallback=False),
            "SSIS-001",
        )
        self.assertEqual(
            meta_eng.extract_jav_code("[Group] IPX-123 1080p HEVC.mkv", allow_generic_fallback=False),
            "IPX-123",
        )

    def test_release_structure_validates_extended_code(self):
        parsed = meta_eng.parse_release_structure("SNIS-123.mp4")
        self.assertEqual(parsed.get("jav_code"), "SNIS-123")
        self.assertTrue(parsed.get("jav_code_validated"))
        self.assertEqual(parsed.get("pre_category"), "jav")

    def test_release_structure_does_not_treat_common_word_year_as_jav(self):
        parsed = meta_eng.parse_release_structure("Start 2020 1080p.mkv")
        self.assertIsNone(parsed.get("jav_code"))
        self.assertNotEqual(parsed.get("pre_category"), "jav")

    def test_classifier_accepts_extended_production_code(self):
        result = class_eng.classify_media("[Group] SNIS-123 1080p.mkv")
        self.assertEqual(result["classification_status"], "classified", result)
        self.assertEqual(result["detected_category"], "jav")
        self.assertEqual(result["detected_code"], "SNIS-123")
        self.assertEqual(result["classification_method"], "known_jav_code")
        self.assertEqual(result["classifier_version"], "d2-multicat-10")

    def test_classifier_does_not_treat_common_word_year_as_jav(self):
        result = class_eng.classify_media("Start 2020 1080p.mkv")
        self.assertNotEqual(result["detected_category"], "jav", result)

    def test_previously_unverified_catalog_prefix_is_now_validated_jav(self):
        # d2-multicat-10: SNOS arrives from trusted local JavWord catalog evidence.
        result = class_eng.classify_media("hhd800.com@SNOS-038.mp4")
        self.assertEqual(result["classification_status"], "classified", result)
        self.assertEqual(result["detected_category"], "jav")
        self.assertEqual(result["detected_code"], "SNOS-038")
        self.assertEqual(result["classification_method"], "known_jav_code")
        self.assertEqual(result["classifier_version"], "d2-multicat-10")

    def test_extended_registry_matches_live_catalog_coverage(self):
        # 170 trusted prefixes were derived from jav_local_catalog evidence
        # (955 legacy-valid + 1,216 extended = 2,171 of 2,173 live catalog codes;
        # the 2 two-letter-prefix codes stay review-only). Keep this test
        # deterministic without reading any owner database.
        self.assertEqual(len(meta_eng.JAV_EXTENDED_MAKER_PREFIXES), 170)
        self.assertNotIn("EK", meta_eng.JAV_EXTENDED_MAKER_PREFIXES)
        self.assertNotIn("HR", meta_eng.JAV_EXTENDED_MAKER_PREFIXES)
        self.assertTrue(all(len(p) >= 3 for p in meta_eng.JAV_EXTENDED_MAKER_PREFIXES))


if __name__ == "__main__":
    unittest.main()
