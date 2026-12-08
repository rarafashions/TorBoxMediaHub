"""Category resolution for Roxxy manifest imports."""

from typing import Any, Dict

import database_manager as db
from import_policy import _classify_import_hint
from roxxy_module import ROXXY_SOURCE_CATEGORIES, source_category




def _resolve_import_category(
    category: str,
    hint_metadata: Dict[str, Any],
    expected_filename: str,
    parent_name: str = "",
) -> str:
    """Prefer a classified hint verdict over the caller-supplied category."""
    if not hint_metadata:
        return category
    verdict = _classify_import_hint(hint_metadata, expected_filename, parent_name)
    detected = verdict.get("detected_category")
    if verdict.get("classification_status") == "classified" and detected in db.VALID_CATEGORIES:
        return detected
    return category


_MANIFEST_LOCKED_CATEGORIES = set(ROXXY_SOURCE_CATEGORIES.values())


def _apply_manifest_category_lock(
    category: str,
    hint_metadata: Dict[str, Any],
    expected_filename: str,
    parent_name: str = "",
) -> str:
    """Keep an addon-defined category, otherwise let the hint re-classify.

    Roxxy's English Adult/OnlyFans, JAV, IndonesiaMovies and Donghua selectors
    keep the category their manifest declares. Unknown categories fall back to
    ``uncategorized``.
    """
    category = str(category or "").strip()
    source = str((hint_metadata or {}).get("_roxxySource") or "").strip().lower()
    declared = source_category(source)
    if declared:
        category = declared
    elif hint_metadata and category not in _MANIFEST_LOCKED_CATEGORIES:
        category = _resolve_import_category(
            category,
            hint_metadata,
            expected_filename,
            parent_name,
        )
    if category not in db.VALID_CATEGORIES:
        category = "uncategorized"
    return category
