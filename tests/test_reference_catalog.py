import unittest

import reference_catalog_service as ref_cat


class ReferenceCatalogTests(unittest.TestCase):
    def test_loads_both_adult_and_general_tracks(self):
        cat = ref_cat.load_reference_catalog()
        self.assertGreaterEqual(len(cat["adult"]["series"]), 10)
        self.assertGreaterEqual(len(cat["adult"]["releases"]), 10)
        self.assertGreaterEqual(len(cat["general"]["series"]), 10)
        self.assertGreaterEqual(len(cat["general"]["releases"]), 20)

    def test_blocks_hold_and_legal_research_terms(self):
        self.assertTrue(ref_cat.is_blocked_reference("Czech Casting episodes"))
        self.assertTrue(ref_cat.is_blocked_reference("Asian Sex Diary archive"))
        self.assertTrue(ref_cat.is_blocked_reference("UU Nomor 44 Tahun 2008"))
        self.assertFalse(ref_cat.is_blocked_reference("Swingers Wife Swap 5"))

    def test_flags_negative_reality_example(self):
        self.assertTrue(ref_cat.is_negative_reality_example("RBK-088 Sacrifice Death Game"))
        ctx = ref_cat.query_reference_context("adult", "RBK-088 Sacrifice Death Game")
        self.assertTrue(ctx["negative_reality"])

    def test_wife_swap_disambiguation_hint(self):
        ctx = ref_cat.query_reference_context("adult", "wife swap series")
        self.assertTrue(ctx["disambiguation_hints"])
        joined = " ".join(ctx["disambiguation_hints"][0]["suggested_queries"])
        self.assertIn("Swingers Wife Swap 5", joined)
        self.assertIn("TS Wife Swap", joined)

    def test_jav_prefix_context(self):
        ctx = ref_cat.query_reference_context("adult", "SDMM mirror car SOD")
        titles = [r["title"] for r in ctx["releases"]]
        self.assertIn("SDMM-103", titles)
        self.assertTrue(ctx["disambiguation_hints"])

    def test_general_movies_lanes_and_curated_picks(self):
        picks_4k = ref_cat.curated_feed_picks("general", lane="boutique_4k_vault", limit=5)
        self.assertTrue(any("Seven Samurai" in p["title"] for p in picks_4k))
        ctx_fest = ref_cat.query_reference_context("general", "Cannes Palme d'Or Oscar")
        self.assertTrue(any(r["title"] == "Anora" for r in ctx_fest["releases"]))
        self.assertTrue(ctx_fest["disambiguation_hints"])

    def test_smart_news_seed_version_3_and_agent_grounding(self):
        import news_ai_agent as agent
        import smart_news_service as news_svc

        seed = news_svc.load_seed_data()
        self.assertGreaterEqual(int(seed.get("seed_version") or 0), 3)
        art_keys = {a["article_key"] for a in seed.get("articles") or []}
        self.assertIn("adult_fanza_jav_charts", art_keys)
        self.assertIn("gen_digital_4k_drops", art_keys)

        blocked_plan = agent._heuristic_plan("adult", "Czech Casting episodes", {})
        self.assertEqual(blocked_plan["search_query"], "")
        self.assertIn("hold", blocked_plan["agent_note"].lower())

        ws_plan = agent._heuristic_plan("adult", "wife swap", {})
        self.assertTrue(ws_plan.get("adult_search_queries"))
        self.assertTrue(any("Swingers Wife Swap" in q for q in ws_plan["adult_search_queries"]))

    def test_adult_preference_guardrails_and_strong_signals(self):
        import news_ai_agent as agent

        self.assertEqual(len(ref_cat.strong_adult_preferences()), 42)
        self.assertTrue(ref_cat.is_excluded_adult_content("gay romance"))
        self.assertTrue(ref_cat.is_excluded_adult_content("LGBT anthology"))
        self.assertFalse(ref_cat.is_excluded_adult_content("softcore cinema erotica"))

        self.assertGreater(
            ref_cat.adult_preference_score_delta("Softcore Story-Driven Drama"),
            ref_cat.adult_preference_score_delta("Hardcore BDSM Anal"),
        )

        gay_plan = agent._heuristic_plan("adult", "gay romance movies", {})
        self.assertEqual(gay_plan["search_query"], "")
        self.assertIn("guardrails", gay_plan["agent_note"].lower())

        ctx = ref_cat.query_reference_context("adult", "softcore cinema erotica variety show")
        self.assertTrue(ctx["matched_preferences"])

    def test_search_reference_index_covers_excel_workbooks_and_guardrails(self):
        cat = ref_cat.load_reference_catalog()
        self.assertGreaterEqual(len(cat["adult"]["series"]), 50)
        self.assertGreaterEqual(len(cat["adult"]["releases"]), 80)
        self.assertGreaterEqual(len(cat["adult"]["search_seeds"]), 150)
        self.assertGreaterEqual(len(cat["adult"]["sources"]), 200)
        self.assertGreaterEqual(len(cat["general"]["series"]), 20)
        self.assertGreaterEqual(len(cat["general"]["releases"]), 25)
        self.assertGreaterEqual(len(cat["general"]["search_seeds"]), 30)
        self.assertGreaterEqual(len(cat["general"]["sources"]), 20)

        idx_eu = ref_cat.search_reference_index("adult", "Czech European studio", limit=20)
        self.assertIn("european", idx_eu["market_hints"])
        self.assertFalse(idx_eu["blocked"])

        idx_gen = ref_cat.search_reference_index("general", "4K Criterion restoration", limit=20)
        self.assertTrue(idx_gen["suggested_queries"])
        self.assertTrue(idx_gen["market_hints"])


if __name__ == "__main__":
    unittest.main()
