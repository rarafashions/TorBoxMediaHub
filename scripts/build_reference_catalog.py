"""Build and synchronize data/reference_catalog.json from the Excel preference workbooks.

Uses Python's standard library (zipfile + xml.etree.ElementTree) so it runs
without external dependencies like openpyxl. Preserves existing curated
guardrails, disambiguation rules, and lane mappings while indexing all rows
from:
  - docs/TorBoxMediaHub_Adults_Preferences.xlsx
  - docs/TorBoxMediaHub_General_Movies_Preferences.xlsx
"""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Tuple

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADULTS_XLSX = os.path.join(ROOT_DIR, "docs", "TorBoxMediaHub_Adults_Preferences.xlsx")
GENERAL_XLSX = os.path.join(ROOT_DIR, "docs", "TorBoxMediaHub_General_Movies_Preferences.xlsx")
CATALOG_PATH = os.path.join(ROOT_DIR, "data", "reference_catalog.json")


def _col_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return max(0, idx - 1)


def _read_xlsx_sheets(path: str) -> Dict[str, List[Dict[str, str]]]:
    """Read all sheets of an .xlsx file into {sheet_name: [row_dict, ...]}."""
    result: Dict[str, List[Dict[str, str]]] = {}
    with zipfile.ZipFile(path) as zf:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            ns_ss = {"s": ss_root.tag.split("}")[0].strip("{")}
            for si in ss_root.findall("s:si", ns_ss):
                shared_strings.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        ns_wb = {"s": wb_root.tag.split("}")[0].strip("{")}
        sheets = [(s.attrib.get("name") or f"Sheet{i+1}", i + 1) for i, s in enumerate(wb_root.findall(".//s:sheet", ns_wb))]

        for sheet_name, idx in sheets:
            xml_name = f"xl/worksheets/sheet{idx}.xml"
            if xml_name not in zf.namelist():
                continue
            sh_root = ET.fromstring(zf.read(xml_name))
            ns_sh = {"s": sh_root.tag.split("}")[0].strip("{")}
            rows_xml = sh_root.findall(".//s:row", ns_sh)
            if not rows_xml:
                result[sheet_name] = []
                continue

            parsed_rows: List[List[str]] = []
            for r_el in rows_xml:
                row_vals: Dict[int, str] = {}
                max_c = 0
                for c_el in r_el.findall("s:c", ns_sh):
                    c_idx = _col_index(c_el.attrib.get("r", "A1"))
                    max_c = max(max_c, c_idx)
                    c_type = c_el.attrib.get("t", "")
                    v_el = c_el.find("s:v", ns_sh)
                    is_el = c_el.find("s:is", ns_sh)
                    val = ""
                    if c_type == "s" and v_el is not None and v_el.text is not None:
                        s_idx = int(v_el.text)
                        val = shared_strings[s_idx] if 0 <= s_idx < len(shared_strings) else ""
                    elif c_type == "inlineStr" and is_el is not None:
                        val = "".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t"))
                    elif v_el is not None and v_el.text is not None:
                        val = v_el.text
                    row_vals[c_idx] = val.strip()
                parsed_rows.append([row_vals.get(i, "") for i in range(max_c + 1)])

            headers = [h.strip() for h in parsed_rows[0]]
            dict_rows: List[Dict[str, str]] = []
            for r in parsed_rows[1:]:
                if not any(r):
                    continue
                d = {headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers)) if headers[i]}
                dict_rows.append(d)
            result[sheet_name] = dict_rows
    return result


def _tokens(text: str) -> List[str]:
    return [t for t in re.split(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9faf]+", (text or "").lower()) if len(t) >= 2]


def _infer_adult_lane(text: str, feeder_status: str = "") -> str:
    low = f"{text} {feeder_status}".lower()
    if any(w in low for w in ("avn", "xbiz", "award")):
        return "awards_showcase"
    if any(w in low for w in ("jav", "fanza", "dmm", "sod", "sdjs", "sdmm", "sddm", "sdmt", "rbk", "ipvr", "mudr", "jp")):
        return "jav_charts"
    if any(w in low for w in ("reality", "variety", "game", "wife swap", "public agent", "czech", "wifey", "experiment", "documentary")):
        return "reality_style"
    return "cinema_erotica"


def _infer_general_lane(feeder_id: str, format_cluster: str = "") -> str:
    low = f"{feeder_id} {format_cluster}".lower()
    if "4k" in low or "criterion" in low or "arrow" in low or "boutique" in low:
        return "boutique_4k_vault"
    if "digital" in low or "pvod" in low:
        return "digital_4k_drops"
    if "festival" in low or "award" in low or "oscar" in low or "cannes" in low:
        return "festival_awards_radar"
    if "critic" in low:
        return "critics_desk"
    if "anime" in low or "animation" in low:
        return "anime_animation_features"
    if "indonesia" in low:
        return "indonesian_cinema_watch"
    if "world" in low:
        return "world_cinema_gems"
    if "auteur" in low:
        return "auteur_production_watch"
    return "trending_mainstream"


def _merge_list(existing: List[Dict[str, Any]], incoming: List[Dict[str, Any]], key_fields: Tuple[str, ...]) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    index_by_key: Dict[str, int] = {}

    def _row_key(row: Dict[str, Any]) -> str:
        for kf in key_fields:
            val = str(row.get(kf) or "").strip().lower()
            if val:
                return f"{kf}:{val}"
        return ""

    for row in existing:
        item = dict(row)
        k = _row_key(item)
        if k:
            index_by_key[k] = len(merged)
        merged.append(item)

    for row in incoming:
        k = _row_key(row)
        if k and k in index_by_key:
            target = merged[index_by_key[k]]
            for fk, fv in row.items():
                if fv not in (None, "", []):
                    if fk not in target or target[fk] in (None, "", []):
                        target[fk] = fv
                    elif fk == "tags" and isinstance(target[fk], list) and isinstance(fv, list):
                        for t in fv:
                            if t not in target[fk]:
                                target[fk].append(t)
        else:
            if k:
                index_by_key[k] = len(merged)
            merged.append(dict(row))
    return merged


def _build_adult_bucket(sheets: Dict[str, List[Dict[str, str]]], existing: Dict[str, Any]) -> Dict[str, Any]:
    series_in: List[Dict[str, Any]] = []
    for r in sheets.get("Series", []):
        title = r.get("canonical_title") or ""
        if not title:
            continue
        series_in.append({
            "title": title,
            "lane": _infer_adult_lane(f"{title} {r.get('series_type', '')} {r.get('Movie Theme', '')} {r.get('origin_country', '')}"),
            "series_type": r.get("series_type") or "",
            "theme": r.get("Movie Theme") or "",
            "movie_theme_classification": r.get("movie_theme_classification") or "",
            "scripted_status": r.get("scripted_status") or "",
            "origin_country": r.get("origin_country") or "",
            "feeder_status": r.get("feeder_status") or "",
            "priority": r.get("priority") or "P2",
            "example_title": r.get("example_title") or "",
            "source_url": r.get("source_url") or "",
            "tags": sorted(set(_tokens(f"{title} {r.get('Movie Theme', '')} {r.get('origin_country', '')} {r.get('series_type', '')}"))),
        })

    releases_in: List[Dict[str, Any]] = []
    for r in sheets.get("Releases", []):
        title = r.get("primary_title") or ""
        if not title:
            continue
        releases_in.append({
            "release_id": r.get("release_id") or "",
            "title": title,
            "display_title": title,
            "lane": _infer_adult_lane(f"{title} {r.get('release_type', '')} {r.get('origin_country', '')}", r.get("feeder_status", "")),
            "origin_country": r.get("origin_country") or "",
            "format_type": r.get("release_type") or "",
            "classification": r.get("classification") or "",
            "feeder_status": r.get("feeder_status") or "",
            "source_url": r.get("release_url") or "",
            "notes": r.get("notes") or "",
            "tags": sorted(set(_tokens(f"{title} {r.get('release_type', '')} {r.get('origin_country', '')} {r.get('classification', '')}"))),
        })

    seeds_in: List[Dict[str, Any]] = []
    for r in sheets.get("Search_Seeds", []):
        qt = r.get("query_text") or ""
        if not qt:
            continue
        seeds_in.append({
            "query_id": r.get("query_id") or "",
            "feeder_id": r.get("feeder_id") or "",
            "market": r.get("market") or "",
            "language": r.get("language") or "",
            "query_type": r.get("query_type") or "",
            "query_text": qt,
            "target_label": r.get("target_label") or qt,
            "priority": r.get("priority") or "P2",
            "enabled": str(r.get("enabled") or "").lower() in ("true", "1", "yes"),
            "guardrail": r.get("guardrail") or "",
            "source_url": r.get("source_url") or "",
            "default_status": r.get("default_status") or "",
            "tags": sorted(set(_tokens(f"{qt} {r.get('target_label', '')} {r.get('feeder_id', '')} {r.get('market', '')}"))),
        })

    sources_in: List[Dict[str, Any]] = []
    for r in sheets.get("Sources", []):
        title = r.get("source_title") or ""
        url = r.get("url") or ""
        if not title and not url:
            continue
        sources_in.append({
            "source_id": r.get("source_id") or "",
            "title": title,
            "publisher": r.get("publisher") or "",
            "source_type": r.get("source_type") or "",
            "url": url,
            "what_it_supports": r.get("what_it_supports") or "",
        })

    return {
        "series": _merge_list(existing.get("series") or [], series_in, ("title",)),
        "releases": _merge_list(existing.get("releases") or [], releases_in, ("title", "release_id")),
        "search_seeds": _merge_list(existing.get("search_seeds") or [], seeds_in, ("query_text", "query_id")),
        "sources": _merge_list(existing.get("sources") or [], sources_in, ("url", "title", "source_id")),
    }


def _build_general_bucket(sheets: Dict[str, List[Dict[str, str]]], existing: Dict[str, Any]) -> Dict[str, Any]:
    series_in: List[Dict[str, Any]] = []
    for r in sheets.get("Series", []):
        title = r.get("canonical_title") or ""
        if not title:
            continue
        series_in.append({
            "series_id": r.get("series_id") or "",
            "title": title,
            "lane": _infer_general_lane(r.get("market", ""), r.get("format_cluster", "")),
            "market": r.get("market") or "",
            "origin_country": r.get("origin_country") or "",
            "language": r.get("language") or "",
            "series_type": r.get("series_type") or "",
            "format_cluster": r.get("format_cluster") or "",
            "theme": r.get("format_cluster") or "",
            "reality_classification": r.get("reality_classification") or "",
            "scripted_status": r.get("scripted_status") or "",
            "feeder_status": r.get("feeder_status") or "",
            "priority": r.get("priority") or "P2",
            "example_title": r.get("example_title") or "",
            "source_url": r.get("source_url") or "",
            "tags": sorted(set(_tokens(f"{title} {r.get('market', '')} {r.get('format_cluster', '')} {r.get('origin_country', '')}"))),
        })

    releases_in: List[Dict[str, Any]] = []
    for r in sheets.get("Releases", []):
        title = r.get("primary_title") or ""
        if not title:
            continue
        year_val: Any = None
        if str(r.get("year") or "").isdigit():
            year_val = int(r["year"])
        releases_in.append({
            "title": title,
            "display_title": title,
            "year": year_val,
            "lane": _infer_general_lane(r.get("market", ""), r.get("format_type", "")),
            "market": r.get("market") or "",
            "origin_country": r.get("origin_country") or "",
            "language": r.get("language") or "",
            "format_type": r.get("format_type") or "",
            "classification": r.get("classification") or "",
            "feeder_status": r.get("feeder_status") or "",
            "source_url": r.get("source_url") or "",
            "notes": r.get("notes") or "",
            "tags": sorted(set(_tokens(f"{title} {r.get('market', '')} {r.get('format_type', '')} {r.get('origin_country', '')}"))),
        })

    seeds_in: List[Dict[str, Any]] = []
    for r in sheets.get("Search_Seeds", []):
        qt = r.get("query_text") or ""
        if not qt:
            continue
        seeds_in.append({
            "query_id": r.get("query_id") or "",
            "feeder_id": r.get("feeder_id") or "",
            "market": r.get("market") or "",
            "language": r.get("language") or "",
            "query_type": r.get("query_type") or "",
            "query_text": qt,
            "target_label": r.get("target_label") or qt,
            "priority": r.get("priority") or "P2",
            "enabled": str(r.get("enabled") or "").lower() in ("true", "1", "yes"),
            "guardrail": r.get("guardrail") or "",
            "source_url": r.get("source_url") or "",
            "default_status": r.get("default_status") or "",
            "tags": sorted(set(_tokens(f"{qt} {r.get('target_label', '')} {r.get('feeder_id', '')} {r.get('market', '')}"))),
        })

    sources_in: List[Dict[str, Any]] = []
    for r in sheets.get("Sources", []):
        title = r.get("source_title") or ""
        url = r.get("url") or ""
        if not title and not url:
            continue
        sources_in.append({
            "source_id": r.get("source_id") or "",
            "title": title,
            "publisher": r.get("publisher") or "",
            "source_type": r.get("source_type") or "",
            "url": url,
            "what_it_supports": r.get("what_it_supports") or "",
        })

    return {
        "series": _merge_list(existing.get("series") or [], series_in, ("title", "series_id")),
        "releases": _merge_list(existing.get("releases") or [], releases_in, ("title",)),
        "search_seeds": _merge_list(existing.get("search_seeds") or [], seeds_in, ("query_text", "query_id")),
        "sources": _merge_list(existing.get("sources") or [], sources_in, ("url", "title", "source_id")),
    }


def build_catalog() -> Dict[str, Any]:
    with open(CATALOG_PATH, "r", encoding="utf-8") as fh:
        catalog = json.load(fh)

    if os.path.exists(ADULTS_XLSX):
        adults_sheets = _read_xlsx_sheets(ADULTS_XLSX)
        catalog["adult"] = _build_adult_bucket(adults_sheets, catalog.get("adult") or {})

    if os.path.exists(GENERAL_XLSX):
        general_sheets = _read_xlsx_sheets(GENERAL_XLSX)
        catalog["general"] = _build_general_bucket(general_sheets, catalog.get("general") or {})

    catalog["catalog_version"] = max(int(catalog.get("catalog_version") or 1), 2)
    return catalog


def main() -> None:
    catalog = build_catalog()
    with open(CATALOG_PATH, "w", encoding="utf-8") as fh:
        json.dump(catalog, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    for cat in ("adult", "general"):
        b = catalog.get(cat) or {}
        print(
            f"{cat}: series={len(b.get('series') or [])}, "
            f"releases={len(b.get('releases') or [])}, "
            f"search_seeds={len(b.get('search_seeds') or [])}, "
            f"sources={len(b.get('sources') or [])}"
        )


if __name__ == "__main__":
    main()
