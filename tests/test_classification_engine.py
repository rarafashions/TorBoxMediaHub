import unittest

from classification_engine import classify_media, normalize_media_title
import indo_keyword_engine as indo_eng


class ClassificationGoldenTests(unittest.TestCase):
    def assert_classified(self, filename, expected, parent=""):
        result = classify_media(filename, parent)
        self.assertEqual(result["classification_status"], "classified", result)
        self.assertEqual(result["detected_category"], expected, result)
        return result

    def test_known_jav_code(self):
        result = self.assert_classified("[SomeGroup] IPX-123 1080p HEVC.mkv", "jav")
        self.assertEqual(result["detected_code"], "IPX-123")
        self.assertEqual(result["category_confidence"], 99)

    def test_fc2_code(self):
        result = self.assert_classified("FC2 PPV 1234567.mp4", "jav")
        self.assertEqual(result["detected_code"], "FC2-PPV-1234567")

    def test_bracketed_english_adult_studio(self):
        result = self.assert_classified("[Blacked] Riley Steele - The Wedding Singer.mp4", "english_adult")
        self.assertEqual(result["classification_method"], "explicit_adult_studio")

    def test_parenthesized_english_adult_studio(self):
        self.assert_classified("(Brazzers) Scene Title 2024.mp4", "english_adult")

    def test_anime_fansub(self):
        self.assert_classified("[SubsPlease] Anime Title - 03 [1080p].mkv", "anime")

    def test_anime_kana(self):
        self.assert_classified("進撃の巨人 第01話.mkv", "anime")

    def test_donghua_known_title(self):
        self.assert_classified("Soul Land S01E01 1080p.mkv", "donghua")

    def test_donghua_explicit_tag(self):
        self.assert_classified("Example Series Chinese Anime 01.mkv", "donghua")

    def test_japanese_release_parent_with_unknown_code_is_not_anime(self):
        # d2-multicat-10: SNOS is now a validated registry prefix (trusted local
        # JavWord catalog evidence), so this fixture uses NGHJ, which stays
        # unlisted and therefore unverified.
        result = classify_media(
            "hhd800.com@NGHJ-038.mp4",
            "+++ [FHD] NGHJ-038 AVデビュー1周年記念作品 最強ヒロインとSEXできるファン感謝祭",
        )
        self.assertEqual(result["classification_status"], "needs_review")
        self.assertEqual(result["classification_method"], "unverified_code")

    def test_episodic_korean_dual_audio_needs_review(self):
        result = classify_media(
            "[INDEX] Solo Leveling - S02E01 [A5D2C79C].mkv",
            "[INDEX] Solo Leveling Season 2 [JP.BD][AV1][10Bit] (Dual Audio + Korean)",
        )
        self.assertEqual(result["classification_status"], "needs_review")
        self.assertEqual(result["classification_method"], "ambiguous_episodic_language_hint")

    def test_tv_episode_structure(self):
        result = self.assert_classified("The Example Show S02E03 1080p.mkv", "tv_show")
        self.assertIn("season_episode_pattern", result["signals"])
        self.assertEqual(result["season_num"], 2)
        self.assertEqual(result["episode_num"], 3)

    def test_general_movie_with_year(self):
        self.assert_classified("The Example Movie 2024 1080p WEB-DL.mkv", "general_movie")

    def test_generic_code_is_not_assumed_jav(self):
        result = classify_media("ABC-123_Final_1080p.mp4")
        self.assertEqual(result["classification_status"], "needs_review")
        self.assertIsNone(result["detected_category"])
        self.assertEqual(result["classification_method"], "unverified_code")

    def test_hanzi_alone_needs_review(self):
        result = classify_media("某个电影 2023.mp4")
        self.assertEqual(result["classification_status"], "needs_review")
        self.assertIsNone(result["detected_category"])


    def test_brazzersexxtra_studio_alias_and_resolution_not_code(self):
        result = self.assert_classified(
            "brazzersexxtra.26.09.25.yasmina.khan.vips.in.the.club.480p.mp4",
            "english_adult",
        )
        self.assertNotEqual(result["detected_code"], "CLUB-480")

    def test_performer_like_name_without_year_needs_review(self):
        result = classify_media("Gabbie Carter.mp4")
        self.assertEqual(result["classification_status"], "needs_review")

    def test_unverified_jav_like_prefix_needs_review(self):
        result = classify_media("NGHJ-084.mp4")
        self.assertEqual(result["classification_status"], "needs_review")
        self.assertEqual(result["classification_method"], "unverified_code")

    def test_movie_title_with_year_is_classified(self):
        self.assert_classified("Love.2015.720p.BRRip.x264.AAC-ETRG.mp4", "general_movie")

    def test_release_year_in_filename_classifies_when_normalized_title_omits_it(self):
        result = self.assert_classified(
            "Battle.in.Heaven.2005.720p.DVDRip.Hindi.Dub.Dual-Audio.x264.mkv",
            "general_movie",
            parent="battleinheaven720pdvdripdualaudiox264",
        )
        # normalize_media_title() is passed through normally; verify the
        # explicit normalized title path too (the live Battle in Heaven shape).
        from classification_engine import classify_media as _classify

        explicit = _classify(
            "Battle.in.Heaven.2005.720p.DVDRip.Hindi.Dub.Dual-Audio.x264.mkv",
            "battleinheaven720pdvdripdualaudiox264",
            normalized_title="Battle in Heaven",
        )
        self.assertEqual(explicit["classification_status"], "classified", explicit)
        self.assertEqual(explicit["detected_category"], "general_movie", explicit)
        self.assertEqual(explicit["classification_method"], "title_plus_year", explicit)

    def test_uninformative_filename_needs_review(self):
        result = classify_media("video_001.mp4")
        self.assertEqual(result["classification_status"], "needs_review")

    def test_normalizer_preserves_meaningful_bracketed_title(self):
        self.assertEqual(normalize_media_title("[REC] 2007 1080p BluRay.mkv"), "REC")

    def test_normalizer_preserves_meaningful_suffix_after_year(self):
        filename = (
            "Apocalypse Z New World (2026) HQ HDRip - 1080p - x264 - "
            "[Tel + Tam + Hin + Eng] - (DD+5.1 - 640Kbps) - 3.3GB - ESub.mkv"
        )
        self.assertEqual(normalize_media_title(filename), "Apocalypse Z New World HQ")

    def test_normalizer_removes_release_tags(self):
        self.assertEqual(
            normalize_media_title("[SubsPlease] Anime.Title.S01E02.1080p.WEB-DL.mkv"),
            "Anime Title",
        )


class IndoKeywordPriorityTests(unittest.TestCase):
    """Indonesian regional vocabulary must win over generic English adult tags."""

    def test_selingkuh_alone_is_indo(self):
        verdict = indo_eng.classify_indo({"title": "lagi selingkuh laki nya nelpon Full"})
        self.assertTrue(verdict["is_indo"], verdict)
        self.assertIn("selingkuh", verdict["matched_keywords"])

    def test_selingkuh_variants_are_strong_signal(self):
        for title in (
            "Perselingkuhan di kontrakan",
            "Istri berselingkuh dengan tetangga",
            "Video selingkuhan Full",
        ):
            with self.subTest(title=title):
                self.assertTrue(indo_eng.classify_indo({"title": title})["is_indo"])

    def test_single_weak_supporting_word_still_needs_two_signals(self):
        verdict = indo_eng.classify_indo({"title": "Curhat malam minggu"})
        self.assertFalse(verdict["is_indo"], verdict)

    def test_classification_prefers_indo_over_english_adult_genres(self):
        result = classify_media(
            "lagi selingkuh laki nya nelpon full.mp4",
            normalized_title="lagi selingkuh laki nya nelpon Full",
            metadata={
                "genres": ["Teen", "Anal", "Asian", "Blowjob", "Bbw"],
                "description": "4:01 - Teen, Anal, Asian, Blowjob",
            },
        )
        self.assertEqual(result["classification_status"], "classified")
        self.assertEqual(result["detected_category"], "indo")
        self.assertEqual(result["classification_method"], "indo_keyword_classifier")

    def test_english_adult_without_indo_terms_keeps_its_category(self):
        result = classify_media("English Teen Anal Blowjob Scene.mp4")
        self.assertEqual(result["detected_category"], "english_adult")

    def test_two_supporting_clues_are_enough(self):
        verdict = indo_eng.classify_indo({"title": "Tante di Jakarta"})
        self.assertTrue(verdict["is_indo"], verdict)
        self.assertEqual(verdict["score"], 2)

    def test_single_supporting_clue_is_not_enough(self):
        verdict = indo_eng.classify_indo({"title": "Tante malam minggu"})
        self.assertFalse(verdict["is_indo"], verdict)

    def test_possessive_suffix_matches_regional_word(self):
        verdict = indo_eng.classify_indo({"title": "Tetangganya di kontrakan"})
        self.assertTrue(verdict["is_indo"], verdict)
        self.assertIn("tetangga", verdict["matched_keywords"])

    def test_filename_evidence_can_classify_indo(self):
        result = classify_media(
            "janda anak kos 720p.mp4",
            normalized_title="Generic Amateur Scene",
            metadata={"genres": ["Amateur"]},
        )
        self.assertEqual(result["classification_status"], "classified", result)
        self.assertEqual(result["detected_category"], "indo")
        # d2-multicat-10: JAV registry extension (hyphen-required prefixes, 2027-01-02).
        self.assertEqual(result["classifier_version"], "d2-multicat-10")

    def test_numeric_bracket_tags_never_become_or_match_release_group_rules(self):
        numeric_rule = [{
            "rule_type": "release_group", "pattern": "249",
            "category": "donghua", "hit_count": 10,
        }]
        result = classify_media(
            "Mystery Clip [249] 1080p.mkv", learned_rules=numeric_rule,
        )
        self.assertNotEqual(result["classification_method"], "learned_user_rule", result)
        named_rule = [{
            "rule_type": "release_group", "pattern": "subsgroup",
            "category": "donghua", "hit_count": 10,
        }]
        matched = classify_media(
            "Mystery Clip [SubsGroup] 1080p.mkv", learned_rules=named_rule,
        )
        self.assertEqual(matched["classification_method"], "learned_user_rule", matched)
        self.assertEqual(matched["detected_category"], "donghua")

    def test_neutral_filename_does_not_flip_english_adult(self):
        result = classify_media(
            "scene.2024.1080p.mp4",
            normalized_title="[Blacked] Riley Steele - The Wedding Singer",
        )
        self.assertEqual(result["detected_category"], "english_adult")

    def test_explicit_identity_token_classifies_on_its_own(self):
        for title, expected in (
            ("Indonesian Amateur Video", "indonesian"),
            ("Amateur Indo Clip", "indo"),
        ):
            with self.subTest(title=title):
                verdict = indo_eng.classify_indo({"title": title})
                self.assertTrue(verdict["is_indo"], verdict)
                self.assertIn(expected, verdict["matched_keywords"])

    def test_hyphenated_indo_compounds_are_not_identity_claims(self):
        for title in ("Indo-European History 2024", "Indo-China Relations"):
            with self.subTest(title=title):
                self.assertFalse(indo_eng.classify_indo({"title": title})["is_indo"], title)

    def test_identity_in_filename_alone_does_not_override_jav_code(self):
        result = classify_media(
            "Indonesian girl SILK-666.mp4",
            normalized_title="SILK-666",
        )
        self.assertEqual(result["detected_category"], "jav", result)
        self.assertEqual(result["classification_method"], "known_jav_code")


class IndoAdultVocabularyTests(unittest.TestCase):
    """Explicit Indonesian adult vocabulary must be scored, not ignored."""

    def test_explicit_adult_vocabulary_is_strong_on_its_own(self):
        for title in (
            "Panlok malam minggu",
            "Memek becek",
            "Jilmek pacar",
            "Ngentot tetangga",
            "Colmek di kamar",
            "Koleksi IGO",
            "IGO",
        ):
            with self.subTest(title=title):
                verdict = indo_eng.classify_indo({"title": title})
                self.assertTrue(verdict["is_indo"], verdict)
                self.assertTrue(verdict["adult_matches"], verdict)

    def test_indonesian_porn_phrase_is_strong_in_title(self):
        verdict = indo_eng.classify_indo(
            {"title": "Latest Indonesian porn - Beautiful Instagram celebrity"}
        )
        self.assertTrue(verdict["is_indo"], verdict)
        self.assertEqual(verdict["matched_keywords"], ["indonesian porn"])

    def test_nested_adult_phrases_count_once(self):
        verdict = indo_eng.classify_indo({"title": "Koleksi IGO"})
        self.assertEqual(verdict["matched_keywords"], ["koleksi igo"])
        self.assertEqual(verdict["score"], 5)
        verdict = indo_eng.classify_indo({"title": "Bokep Indo"})
        self.assertEqual(verdict["matched_keywords"], ["bokep indo"])
        self.assertEqual(verdict["score"], 4)

    def test_title_and_filename_are_not_counted_twice(self):
        verdict = indo_eng.classify_indo(
            {"title": "Tante di Jakarta", "filename": "Tante di Jakarta.mp4"}
        )
        self.assertEqual(verdict["score"], 2)
        self.assertTrue(verdict["is_indo"], verdict)

    def test_description_weight_is_lower_than_title(self):
        weak = indo_eng.classify_indo(
            {"title": "Generic Scene", "description": "cerita selingkuh"}
        )
        self.assertFalse(weak["is_indo"], weak)
        strong = indo_eng.classify_indo(
            {"title": "Generic Scene", "description": "jilat memek"}
        )
        self.assertTrue(strong["is_indo"], strong)

    def test_evidence_without_a_direct_identifier_cannot_use_weak_clues_alone(self):
        verdict = indo_eng.classify_indo(
            {"title": "Generic Scene", "description": "tante jakarta", "overview": "tante jakarta"}
        )
        self.assertFalse(verdict["is_indo"], verdict)

    def test_ambiguous_short_terms_need_a_second_clue(self):
        for title in ("The Ewe Documentary", "E. coli study", "VCS tutorial"):
            with self.subTest(title=title):
                self.assertFalse(
                    indo_eng.classify_indo({"title": title})["is_indo"],
                    title,
                )

    def test_indonesian_adult_scene_moves_out_of_english_adult(self):
        result = classify_media(
            "Indo terbaru Ngewe pacar cantik panlok sebelum otw dugem - 1080p.mp4",
            metadata={"genres": ["Teen", "Asian", "Blowjob"]},
        )
        self.assertEqual(result["detected_category"], "indo", result)
        self.assertEqual(result["classification_method"], "indo_keyword_classifier")

    def test_ngentod_variant_is_strong_adult_vocabulary(self):
        verdict = indo_eng.classify_indo({"title": "Reuni SMA Berakhir Ngentod"})
        self.assertTrue(verdict["is_indo"], verdict)
        self.assertIn("ngentod", verdict["matched_keywords"])
        self.assertIn("ngentod", verdict["adult_matches"])

    def test_common_indonesian_slang_pairs_classify_as_indo(self):
        for title in (
            "Cewek Cantik",
            "Abg Cantik",
            "Pasutri Cikarang",
            "Siswi SMA Dipaksa Kepala Sekolah",
            "Rezeki Nomplok",
            "Mukanya Judes Tapi",
            "Cewenya Jago Ngulek",
            "Dinda Superindo VCS Bareng",
            "Abg Asiah Habis Mandi",
        ):
            with self.subTest(title=title):
                self.assertTrue(indo_eng.classify_indo({"title": title})["is_indo"], title)

    def test_explicit_adult_term_overrides_mainstream_metadata(self):
        result = classify_media(
            "Memek becek 2024.mp4",
            metadata={
                "tmdb_id": 999999,
                "type": "movie",
                "genres": ["Drama", "Romance"],
                "description": "A romantic drama.",
            },
        )
        self.assertEqual(result["detected_category"], "indo", result)

    def test_indonesian_provider_tags_can_classify_english_title(self):
        result = classify_media(
            "Finally Able To Enjoy This Beauty Again.mp4",
            metadata={
                "genres": ["homemade", "bokep indo", "jilat memek", "blowjob"],
                "description": "homemade, bokep indo, jilat memek",
            },
        )
        self.assertEqual(result["detected_category"], "indo", result)

    def test_seo_filename_claim_does_not_override_valid_jav_code(self):
        result = classify_media(
            "Indonesian dangdut singer with super smooth body, latest Indonesian porn.mp4",
            normalized_title="SILK-666",
            metadata={"genres": ["Big Ass", "Big Tits", "Cosplay"]},
        )
        self.assertEqual(result["detected_category"], "jav", result)
        self.assertEqual(result["classification_method"], "known_jav_code")


if __name__ == "__main__":
    unittest.main()
