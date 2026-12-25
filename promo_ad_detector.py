"""Detection helpers for bundled promo, ad, and spam video files."""

import os
import re
from typing import Optional

# Files larger than 50 MiB are never treated as bundled promo clips.
PROMO_MAX_FILE_BYTES = 50 * 1024 * 1024

# Explicit promotional / spam / gambling / game-ad markers commonly bundled in
# Roxxy, JAV, and adult torrent packs.
_PROMO_MARKER_RE = re.compile(
    r"(?i)("
    r"★★★|免费|手游|游戏大全|H版|群淫傳|博彩|棋牌|娱乐城|威尼斯人|澳门|赌场|"
    r"最新网址|永久地址|扫码|下载APP|福利群|996gg\.cc|manko\.fun"
    r")"
)

# Standalone domain-only or promo-word clip stems when file size is small.
_STANDALONE_PROMO_STEM_RE = re.compile(
    r"(?i)^(?:"
    r"[a-z0-9-]+\.(?:fun|cc|vip|xyz|top|club|win|bet|icu|lol)|"
    r"(?:promo|advert|advertisement|commercial|intro[-_ ]?ad|spam|notice|readme)"
    r")$"
)

# Real media markers that protect a file from generic small-file heuristics.
_REAL_MEDIA_CODE_RE = re.compile(
    r"(?i)(?:\b[A-Z]{2,6}-\d{2,5}\b|S\d{1,2}E\d{1,3}|\b\d{1,2}x\d{1,3}\b)"
)


def detect_promo_ad_video(
    file_name: str,
    file_size: int = 0,
    parent_name: str = "",
    sibling_max_size: int = 0,
) -> Optional[str]:
    """Return a reason string if ``file_name`` is a bundled promo/ad video, else ``None``.

    Full-length movies/episodes (>= 50 MiB) are never flagged even when their
    filename carries a release-group domain tag such as ``-nyap2p.com``.
    """
    raw_name = str(file_name or "").strip()
    if not raw_name:
        return None
    size = int(file_size or 0)
    if size >= PROMO_MAX_FILE_BYTES:
        return None

    match = _PROMO_MARKER_RE.search(raw_name)
    if match:
        return f"Bundled promo/ad marker ({match.group(1)})"

    stem = os.path.splitext(os.path.basename(raw_name))[0].strip()
    if _STANDALONE_PROMO_STEM_RE.match(stem) and not _REAL_MEDIA_CODE_RE.search(stem):
        return f"Standalone promo/domain clip ({raw_name})"

    if (
        size > 0
        and sibling_max_size >= 10 * size
        and sibling_max_size >= 200 * 1024 * 1024
        and not _REAL_MEDIA_CODE_RE.search(stem)
        and re.search(r"[^\x00-\x7F]", stem)
        and re.search(r"(?:\.cc|\.com|\.net|\.fun|\.xyz|18\+|app|vip)", stem, re.I)
    ):
        return "Small non-media clip bundled with larger video"

    return None
