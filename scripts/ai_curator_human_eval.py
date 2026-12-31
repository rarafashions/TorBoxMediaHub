"""Prepare private human-label sheets and score AI Curator relevance exports."""

from __future__ import annotations

import argparse
import csv
import json
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List


LABEL_FIELDS = {
    "relevance_label": {"relevant", "not_relevant", "uncertain"},
    "market_label": {"match", "mismatch", "unknown"},
    "year_label": {"match", "mismatch", "unknown"},
    "subtitle_label": {"match", "mismatch", "unknown"},
}
ANNOTATION_COLUMNS = [
    "query_id", "category", "prompt", "rank", "title", "year", "source_name",
    "evidence", "relevance_label", "market_label", "year_label", "subtitle_label",
    "reviewer", "note",
]
_SAFE_TEXT_FIELDS = ("description", "overview", "summary", "reason", "plot", "tags", "genres")


def _text(value: Any, limit: int) -> str:
    if isinstance(value, (list, tuple, set)):
        value = "; ".join(str(item) for item in value if item)
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = re.sub(r"https?://\S+", "[URL omitted]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b[A-Za-z]:\\[^\s|]+", "[path omitted]", text)
    return text[:limit]


def load_result_items(path: Path) -> List[Dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("items") or payload.get("picks") or []
    else:
        items = []
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("Input must contain an items or picks array of result objects.")
    return items


def prepare_rows(
    items: Iterable[Dict[str, Any]], *, query_id: str, category: str, prompt: str,
    offset: int = 0, limit: int = 50,
) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for position, item in enumerate(items):
        if position >= limit:
            break
        title = _text(item.get("title") or item.get("name"), 300)
        if not title:
            continue
        evidence = " | ".join(
            part for part in (_text(item.get(field), 800) for field in _SAFE_TEXT_FIELDS) if part
        )[:1600]
        rows.append({
            "query_id": query_id,
            "category": category,
            "prompt": prompt,
            "rank": str(offset + position + 1),
            "title": title,
            "year": _text(item.get("year"), 12),
            "source_name": _text(item.get("source_name") or item.get("source") or item.get("provider"), 120),
            "evidence": evidence,
            "relevance_label": "",
            "market_label": "",
            "year_label": "",
            "subtitle_label": "",
            "reviewer": "",
            "note": "",
        })
    return rows


def write_annotation_sheet(rows: List[Dict[str, str]], path: Path, *, append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not append or not path.exists() or path.stat().st_size == 0
    with path.open("a" if append else "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ANNOTATION_COLUMNS, extrasaction="ignore")
        if write_header:
            writer.writeheader()
        safe_rows = []
        for row in rows:
            safe_rows.append({
                key: ("'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) else value)
                for key, value in row.items()
            })
        writer.writerows(safe_rows)


def _label(row: Dict[str, str], field: str, *, required: bool) -> str:
    value = str(row.get(field) or "").strip().lower()
    if not value and not required:
        return ""
    if value not in LABEL_FIELDS[field]:
        choices = ", ".join(sorted(LABEL_FIELDS[field]))
        raise ValueError(f"{field} must be one of: {choices}; got {value or '<blank>'}.")
    return value


def evaluate_rows(rows: Iterable[Dict[str, str]], *, cutoff: int = 20) -> Dict[str, Any]:
    grouped: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    all_rows = list(rows)
    for row in all_rows:
        _label(row, "relevance_label", required=True)
        _label(row, "market_label", required=False)
        _label(row, "year_label", required=False)
        _label(row, "subtitle_label", required=False)
        grouped[str(row.get("query_id") or "unassigned")].append(row)

    summaries = []
    for query_id, query_rows in sorted(grouped.items()):
        query_rows.sort(key=lambda row: int(row.get("rank") or 0))
        top = query_rows[:cutoff]
        decisive = [row for row in top if row["relevance_label"].strip().lower() in {"relevant", "not_relevant"}]
        relevant_count = sum(row["relevance_label"].strip().lower() == "relevant" for row in decisive)
        uncertain_count = sum(row["relevance_label"].strip().lower() == "uncertain" for row in top)
        complete = len(top) == min(cutoff, len(query_rows)) and len(decisive) == len(top)
        summaries.append({
            "query_id": query_id,
            "category": query_rows[0].get("category", ""),
            "candidate_count": len(query_rows),
            "cutoff": cutoff,
            "available_at_cutoff": len(top),
            "judged_at_cutoff": len(decisive),
            "uncertain_at_cutoff": uncertain_count,
            "precision_at_cutoff": relevant_count / len(top) if complete and top else None,
            "precision_on_decisive_labels": relevant_count / len(decisive) if decisive else None,
            "coverage_at_cutoff": len(decisive) / len(top) if top else 0.0,
            "market_mismatches": sum(str(row.get("market_label") or "").strip().lower() == "mismatch" for row in top),
            "year_mismatches": sum(str(row.get("year_label") or "").strip().lower() == "mismatch" for row in top),
            "subtitle_assessed_at_cutoff": sum(
                str(row.get("subtitle_label") or "").strip().lower() in LABEL_FIELDS["subtitle_label"]
                for row in top
            ),
            "subtitle_unknown_at_cutoff": sum(
                str(row.get("subtitle_label") or "").strip().lower() == "unknown" for row in top
            ),
            "subtitle_mismatches": sum(
                str(row.get("subtitle_label") or "").strip().lower() == "mismatch" for row in top
            ),
        })

    ranked = [summary for summary in summaries if summary["available_at_cutoff"]]
    relevant_total = sum(
        row["relevance_label"].strip().lower() == "relevant"
        for row in all_rows
        if int(row.get("rank") or 0) <= cutoff
        and row["relevance_label"].strip().lower() in {"relevant", "not_relevant"}
    )
    decisive_total = sum(summary["judged_at_cutoff"] for summary in summaries)
    top_count = sum(summary["available_at_cutoff"] for summary in summaries)
    uncertain_total = sum(summary["uncertain_at_cutoff"] for summary in summaries)
    complete_all = bool(ranked) and all(summary["precision_at_cutoff"] is not None for summary in ranked)
    return {
        "query_count": len(summaries),
        "cutoff": cutoff,
        "top_candidates": top_count,
        "decisively_judged": decisive_total,
        "uncertain": uncertain_total,
        "coverage": decisive_total / top_count if top_count else 0.0,
        "precision_at_cutoff": relevant_total / top_count if complete_all and top_count else None,
        "precision_on_decisive_labels": relevant_total / decisive_total if decisive_total else None,
        "market_mismatches": sum(item["market_mismatches"] for item in summaries),
        "year_mismatches": sum(item["year_mismatches"] for item in summaries),
        "subtitle_assessed_at_cutoff": sum(item["subtitle_assessed_at_cutoff"] for item in summaries),
        "subtitle_unknown_at_cutoff": sum(item["subtitle_unknown_at_cutoff"] for item in summaries),
        "subtitle_mismatches": sum(item["subtitle_mismatches"] for item in summaries),
        "queries": summaries,
    }


def _column_index(reference: str) -> int:
    index = 0
    for character in reference:
        if not character.isalpha():
            break
        index = index * 26 + ord(character.upper()) - ord("A") + 1
    return index - 1


def _read_xlsx_sheet(path: Path) -> List[Dict[str, str]]:
    namespaces = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "office_rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "package_rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    with zipfile.ZipFile(path) as workbook:
        workbook_xml = ET.fromstring(workbook.read("xl/workbook.xml"))
        relationships_xml = ET.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
        relationships = {
            relationship.attrib["Id"]: relationship.attrib["Target"]
            for relationship in relationships_xml.findall("package_rel:Relationship", namespaces)
        }
        sheet = workbook_xml.find("main:sheets/main:sheet", namespaces)
        if sheet is None:
            raise ValueError(f"Workbook contains no worksheets: {path}")
        target = relationships.get(sheet.attrib.get(f"{{{namespaces['office_rel']}}}id"), "")
        if not target:
            raise ValueError(f"Workbook worksheet relationship is missing: {path}")
        worksheet_path = target.lstrip("/")
        if not worksheet_path.startswith("xl/"):
            worksheet_path = posixpath.normpath(posixpath.join("xl", worksheet_path))
        worksheet_xml = ET.fromstring(workbook.read(worksheet_path))

        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in workbook.namelist():
            shared_xml = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(node.text or "" for node in item.findall(".//main:t", namespaces))
                for item in shared_xml.findall("main:si", namespaces)
            ]

        data_rows: List[Dict[int, str]] = []
        for row in worksheet_xml.findall(".//main:sheetData/main:row", namespaces):
            values: Dict[int, str] = {}
            for cell in row.findall("main:c", namespaces):
                cell_type = cell.attrib.get("t")
                value_node = cell.find("main:v", namespaces)
                if cell_type == "inlineStr":
                    value = "".join(node.text or "" for node in cell.findall(".//main:t", namespaces))
                elif cell_type == "s" and value_node is not None:
                    value = shared_strings[int(value_node.text or "0")]
                else:
                    value = value_node.text if value_node is not None else ""
                values[_column_index(cell.attrib.get("r", ""))] = value
            data_rows.append(values)

    if not data_rows:
        return []
    column_count = max((max(row, default=-1) for row in data_rows), default=-1) + 1
    headers = [data_rows[0].get(index, "").strip() for index in range(column_count)]
    rows: List[Dict[str, str]] = []
    for values in data_rows[1:]:
        row = {
            header: values.get(index, "")
            for index, header in enumerate(headers)
            if header
        }
        if any(row.values()):
            rows.append(row)
    return rows


def _read_sheet(paths: List[Path]) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for path in paths:
        if path.suffix.lower() == ".xlsx":
            rows.extend(_read_xlsx_sheet(path))
            continue
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows.extend(dict(row) for row in csv.DictReader(handle))
    return rows


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", help="Make a private annotation sheet from actual Curator result JSON.")
    prepare.add_argument("input", type=Path)
    prepare.add_argument("output", type=Path)
    prepare.add_argument("--query-id", required=True)
    prepare.add_argument("--category", choices=("general", "adult", "english_adult", "jav"), required=True)
    prepare.add_argument("--prompt", required=True)
    prepare.add_argument("--offset", type=int, default=0)
    prepare.add_argument("--limit", type=int, default=50)
    prepare.add_argument("--append", action="store_true")
    score = commands.add_parser("score", help="Compute metrics from completed human annotation CSV or XLSX files.")
    score.add_argument("sheets", nargs="+", type=Path)
    score.add_argument("--cutoff", type=int, default=20)
    args = parser.parse_args(argv)

    try:
        if args.command == "prepare":
            if args.offset < 0 or args.limit < 1:
                raise ValueError("offset must be nonnegative and limit must be positive.")
            items = load_result_items(args.input)
            rows = prepare_rows(items, query_id=args.query_id, category=args.category, prompt=args.prompt,
                                offset=args.offset, limit=args.limit)
            write_annotation_sheet(rows, args.output, append=args.append)
            print(f"Prepared {len(rows)} unlabeled rows in {args.output}. Keep this file private.")
            return 0
        if args.cutoff < 1:
            raise ValueError("cutoff must be positive.")
        print(json.dumps(evaluate_rows(_read_sheet(args.sheets), cutoff=args.cutoff), indent=2))
        return 0
    except (OSError, zipfile.BadZipFile, KeyError, IndexError, ET.ParseError, json.JSONDecodeError, ValueError) as exc:
        print(f"Evaluation error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
