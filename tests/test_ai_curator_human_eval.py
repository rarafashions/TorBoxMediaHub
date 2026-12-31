import csv
import json
import os
import sys
import tempfile
import unittest
import zipfile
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
        self.assertEqual(rows[0]["subtitle_label"], "")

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

    def test_evaluation_reports_subtitle_assessments_separately(self):
        rows = [
            {"query_id": "adult", "category": "adult", "rank": "1", "relevance_label": "relevant",
             "subtitle_label": "match"},
            {"query_id": "adult", "category": "adult", "rank": "2", "relevance_label": "relevant",
             "subtitle_label": "mismatch"},
            {"query_id": "adult", "category": "adult", "rank": "3", "relevance_label": "relevant",
             "subtitle_label": "unknown"},
            {"query_id": "general", "category": "general", "rank": "1", "relevance_label": "relevant"},
        ]
        report = eval_tool.evaluate_rows(rows, cutoff=20)
        self.assertEqual(report["subtitle_assessed_at_cutoff"], 3)
        self.assertEqual(report["subtitle_unknown_at_cutoff"], 1)
        self.assertEqual(report["subtitle_mismatches"], 1)
        self.assertEqual(report["queries"][1]["subtitle_assessed_at_cutoff"], 0)

    def test_invalid_subtitle_label_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "subtitle_label"):
            eval_tool.evaluate_rows([{"query_id": "adult", "rank": "1", "relevance_label": "relevant",
                                      "subtitle_label": "yes"}])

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

    def test_xlsx_sheet_scores_labels_and_subtitle_constraint(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "labels.xlsx"
            shared = [
                "query_id", "category", "rank", "title", "relevance_label", "market_label",
                "year_label", "subtitle_label", "adult-01", "adult", "1", "A title", "relevant",
                "match", "unknown", "mismatch",
            ]
            shared_xml = "<sst xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'>" + "".join(
                f"<si><t>{value}</t></si>" for value in shared
            ) + "</sst>"
            workbook_xml = (
                "<workbook xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main' "
                "xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'>"
                "<sheets><sheet name='Labels' sheetId='1' r:id='rId1'/></sheets></workbook>"
            )
            relationships_xml = (
                "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>"
                "<Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet' "
                "Target='worksheets/sheet1.xml'/></Relationships>"
            )
            worksheet_xml = (
                "<worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'><sheetData>"
                "<row r='1'><c r='A1' t='s'><v>0</v></c><c r='B1' t='s'><v>1</v></c>"
                "<c r='C1' t='s'><v>2</v></c><c r='D1' t='s'><v>3</v></c>"
                "<c r='E1' t='s'><v>4</v></c><c r='F1' t='s'><v>5</v></c>"
                "<c r='G1' t='s'><v>6</v></c><c r='H1' t='s'><v>7</v></c></row>"
                "<row r='2'><c r='A2' t='s'><v>8</v></c><c r='B2' t='s'><v>9</v></c>"
                "<c r='C2' t='s'><v>10</v></c><c r='D2' t='s'><v>11</v></c>"
                "<c r='E2' t='s'><v>12</v></c><c r='F2' t='s'><v>13</v></c>"
                "<c r='G2' t='s'><v>14</v></c><c r='H2' t='s'><v>15</v></c></row>"
                "</sheetData></worksheet>"
            )
            with zipfile.ZipFile(path, "w") as workbook:
                workbook.writestr("xl/workbook.xml", workbook_xml)
                workbook.writestr("xl/_rels/workbook.xml.rels", relationships_xml)
                workbook.writestr("xl/sharedStrings.xml", shared_xml)
                workbook.writestr("xl/worksheets/sheet1.xml", worksheet_xml)

            rows = eval_tool._read_sheet([path])
            report = eval_tool.evaluate_rows(rows, cutoff=20)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["rank"], "1")
            self.assertEqual(report["precision_at_cutoff"], 1.0)
            self.assertEqual(report["subtitle_mismatches"], 1)


if __name__ == "__main__":
    unittest.main()
