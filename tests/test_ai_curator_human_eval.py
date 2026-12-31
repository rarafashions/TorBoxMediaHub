import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_curator_human_eval as eval_tool


class AiCuratorHumanEvaluationTests(unittest.TestCase):
    def test_prepare_rows_keeps_label_evidence_and_strips_source_urls(self):
        rows = eval_tool.prepare_rows(
            [{"title": "Real Film", "year": 2020, "source_name": "Public Index",
              "description": "A mystery drama.", "source_url": "https://example.test/?token=secret"}],
            query_id="general-01", category="general", prompt="film misteri",
        )
        self.assertEqual(rows[0]["rank"], "1")
        self.assertEqual(rows[0]["evidence"], "A mystery drama.")
        self.assertNotIn("source_url", rows[0])
        self.assertEqual(rows[0]["relevance_label"], "")

    def test_prepare_rows_respects_offset_and_limit(self):
        rows = eval_tool.prepare_rows(
            [{"title": f"Film {index}"} for index in range(4)],
            query_id="q", category="general", prompt="prompt", offset=20, limit=2,
        )
        self.assertEqual([row["rank"] for row in rows], ["21", "22"])

    def test_evaluation_reports_precision_and_constraint_violations(self):
        rows = [
            {"query_id": "q1", "category": "general", "rank": "1", "relevance_label": "relevant",
             "market_label": "match", "year_label": "match"},
            {"query_id": "q1", "category": "general", "rank": "2", "relevance_label": "not_relevant",
             "market_label": "mismatch", "year_label": "unknown"},
        ]
        report = eval_tool.evaluate_rows(rows, cutoff=2)
        self.assertEqual(report["precision_at_cutoff"], 0.5)
        self.assertEqual(report["coverage"], 1.0)
        self.assertEqual(report["market_mismatches"], 1)
        self.assertEqual(report["year_mismatches"], 0)

    def test_incomplete_or_uncertain_labels_do_not_claim_precision_at_20(self):
        rows = [
            {"query_id": "q1", "category": "adult", "rank": "1", "relevance_label": "relevant"},
            {"query_id": "q1", "category": "adult", "rank": "2", "relevance_label": "uncertain"},
        ]
        report = eval_tool.evaluate_rows(rows, cutoff=2)
        self.assertIsNone(report["precision_at_cutoff"])
        self.assertEqual(report["uncertain"], 1)
        self.assertEqual(report["precision_on_decisive_labels"], 1.0)

    def test_invalid_human_label_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "relevance_label"):
            eval_tool.evaluate_rows([{"query_id": "q", "rank": "1", "relevance_label": "maybe"}])

    def test_sheet_round_trip_does_not_add_non_annotation_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "labels.csv"
            rows = eval_tool.prepare_rows([{"title": "Film", "source_url": "https://private.test"}],
                                          query_id="q", category="general", prompt="local prompt")
            eval_tool.write_annotation_sheet(rows, path)
            with path.open(encoding="utf-8-sig", newline="") as handle:
                loaded = next(csv.DictReader(handle))
            self.assertEqual(loaded["prompt"], "local prompt")
            self.assertNotIn("source_url", loaded)


if __name__ == "__main__":
    unittest.main()
