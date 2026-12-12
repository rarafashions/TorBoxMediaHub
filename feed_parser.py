"""Feed parsing helpers that work without the optional lxml parser.

The application only depends on ``beautifulsoup4``. BeautifulSoup's ``"xml"``
tree builder needs lxml, which is not part of ``requirements.txt``; asking for
it raises ``FeatureNotFound`` and silently breaks RSS-based discovery. Try the
XML builder first (best when lxml happens to be installed), then fall back to
the bundled HTML parser.
"""

from __future__ import annotations

import warnings
from typing import Any, Optional

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning


def parse_feed(markup: Any) -> BeautifulSoup:
    """Parse RSS/Atom markup with the best available tree builder."""
    try:
        return BeautifulSoup(markup, "xml")
    except Exception:
        # html.parser lowercases namespaced tag names; ``feed_tag`` compares
        # case-insensitively so callers can keep using ``nyaa:infoHash`` etc.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
            return BeautifulSoup(markup, "html.parser")


def feed_tag(node: Any, name: str) -> Optional[Any]:
    """Find a direct descendant tag by name, ignoring parser case changes."""
    wanted = str(name or "").strip().lower()
    if not wanted or not hasattr(node, "find_all"):
        return None
    wanted_local = wanted.rsplit(":", 1)[-1]
    for tag in node.find_all():
        tag_name = str(getattr(tag, "name", "") or "").lower()
        # The XML builder may expose a namespaced element as only its local
        # name (``nyaa:infoHash`` -> ``infoHash``), while html.parser keeps
        # the prefix. Accept both representations.
        if tag_name == wanted or tag_name.rsplit(":", 1)[-1] == wanted_local:
            return tag
    return None
