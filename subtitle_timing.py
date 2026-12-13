"""Offline subtitle timing shifts (Fase 11.11).

The most common real complaint on JAV/older releases is a subtitle that is
consistently ahead or behind. This module shifts an existing local subtitle
file by a number of milliseconds, keeps one ``.bak`` copy of the original, and
never touches embedded tracks or provider files it cannot resolve.

Supported formats: SubRip (.srt), WebVTT (.vtt), SubStation Alpha (.ass/.ssa),
MicroDVD (.sub is treated as text and left untouched because its timing lives
in frame numbers, not timestamps).
"""
from __future__ import annotations

import os
import re
import shutil
from typing import Dict, Optional, Tuple

SUBTITLE_EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt")
ASS_EXTENSIONS = (".ass", ".ssa")
MAX_SHIFT_MS = 60000

_SRT_TS = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})(?P<sep>[,.])(?P<ms>\d{3})")
_ASS_TS = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})\.(?P<cs>\d{2})\b")


def _clamp_ms(total_millis: int) -> int:
    return max(0, int(total_millis))


def _shift_srt_timestamp(match: re.Match, offset_ms: int) -> str:
    total = (
        int(match.group("h")) * 3600000
        + int(match.group("m")) * 60000
        + int(match.group("s")) * 1000
        + int(match.group("ms"))
        + offset_ms
    )
    total = _clamp_ms(total)
    hours, rest = divmod(total, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{match.group('sep')}{millis:03d}"


def _shift_ass_timestamp(match: re.Match, offset_ms: int) -> str:
    total_cs = (
        int(match.group("h")) * 360000
        + int(match.group("m")) * 6000
        + int(match.group("s")) * 100
        + int(match.group("cs"))
        + offset_ms // 10
    )
    total_cs = max(0, total_cs)
    hours, rest = divmod(total_cs, 360000)
    minutes, rest = divmod(rest, 6000)
    seconds, centis = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def shift_subtitle_text(text: str, offset_ms: int) -> str:
    """Move every timestamp in an SRT/VTT/ASS/SSA body by ``offset_ms``.

    Timestamps that would fall before zero are clamped to ``00:00:00``. Text
    outside timestamps (styling, dialogue, notes) is preserved byte for byte.
    """
    body = text or ""
    offset = int(offset_ms)
    if not offset:
        return body
    if body.lstrip().startswith("[Script Info]") or "\nDialogue:" in body or body.startswith("Dialogue:"):
        # Shift only the two timestamp fields of each Dialogue line, leaving the
        # layer/style/actor/text columns intact.
        def shift_line(line: str) -> str:
            if not line.startswith("Dialogue:"):
                return line
            fields = line.split(",", 9)
            if len(fields) < 10:
                return line
            fields[1] = _ASS_TS.sub(lambda m: _shift_ass_timestamp(m, offset), fields[1])
            fields[2] = _ASS_TS.sub(lambda m: _shift_ass_timestamp(m, offset), fields[2])
            return ",".join(fields)

        return "\n".join(shift_line(line) for line in body.split("\n"))
    return _SRT_TS.sub(lambda m: _shift_srt_timestamp(m, offset), body)


def read_subtitle_text(path: str) -> Tuple[str, str]:
    """Read a subtitle file with the server's encoding fallbacks.

    The returned encoding only includes ``utf-8-sig`` when the file really had a
    BOM, so writing it back cannot add a BOM that was never there.
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def backup_path(path: str) -> str:
    return f"{path}.bak"


def shift_subtitle_file(path: str, offset_ms: int, *, keep_backup: bool = True) -> Dict[str, object]:
    """Shift a local subtitle file in place; raise ValueError on bad input."""
    raw_path = str(path or "").strip()
    if not raw_path or not os.path.isfile(raw_path):
        raise ValueError("File subtitle tidak ditemukan di server.")
    if os.path.splitext(raw_path)[1].lower() not in SUBTITLE_EXTENSIONS:
        raise ValueError("Format subtitle ini tidak mendukung geser timing.")
    offset = int(offset_ms)
    if offset == 0:
        raise ValueError("Offset 0 ms tidak mengubah apa pun.")
    if abs(offset) > MAX_SHIFT_MS:
        raise ValueError(f"Offset maksimum {MAX_SHIFT_MS // 1000} detik per langkah.")

    text, encoding = read_subtitle_text(raw_path)
    shifted = shift_subtitle_text(text, offset)
    if shifted == text:
        raise ValueError("Tidak ada timestamp yang bisa digeser di file ini.")

    backup: Optional[str] = None
    if keep_backup:
        backup = backup_path(raw_path)
        if not os.path.isfile(backup):
            shutil.copy2(raw_path, backup)
    with open(raw_path, "w", encoding=encoding, newline="") as handle:
        handle.write(shifted)
    return {"path": raw_path, "offset_ms": offset, "backup": backup, "encoding": encoding}
