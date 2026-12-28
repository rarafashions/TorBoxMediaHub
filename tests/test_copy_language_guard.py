"""Fail when new Indonesian display copy reaches the English web surface.

The product copy is English sentence case.  This guard scans the browser
bundle, the templates, the Flask route modules, and ``app.py`` for a curated
list of Indonesian marker words.  It is deliberately lightweight (stdlib only)
so it runs as part of the ordinary test suite and therefore in CI.

Non-display literals that must stay Indonesian for contract reasons (the
``sumber``/``simpan`` detail tab ids) are recorded in ``ALLOWLIST``.  Keep that
list tiny: a new entry needs a comment explaining why the literal is not copy.
"""

import ast
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Distinctive Indonesian words used by this product. Short function words that
# are also English names or fragments are left out on purpose; the goal is to
# catch accidental copy, not to be a complete language detector.
MARKERS = frozenset("""
adalah aktif akan anda atau baru belum beranda berbayar berhasil besar bisa bukan
buka cepat cari dari dengan dibatalkan dibatasi dibuat dihapus diisi dijalankan dikenal
dipakai dipastikan diperbarui diperiksa diperlukan dipilih ditemukan gagal gratis
halaman hanya hapus harus hasil judul jika juga karena kembali ketersediaan kecil
kirim kosong lambat lanjut lebih maka masih membuka memilih memuat memproses
memutar menggunakan menghapus mengirim mengubah mengunduh menunggu menyimpan
menyalin menutup muat pada paket paling pencarian pengaturan penyimpanan periksa
permintaan perlu pilih putar rilis saat salah sebelum sedang sekarang selesai
semua sepi setelah silakan simpan sumber tambah tambahkan tanpa tayang tautan
terbaru tersedia tidak tombol tutup ubah ulang unduh unduhan untuk wajib yang
""".split())

# Functional Indonesian language data, not copy. Scanning these modules would
# only report the stopwords and weights that make the classifiers work.
LANGUAGE_DATA_MODULES = frozenset({
    "adult_smart_finder.py",
    "indo_keyword_engine.py",
    "reference_catalog_service.py",
    "subtitle_quality_audit.py",
    "taste_stopwords.py",
})

# Root service modules are discovered from disk so a new backend module cannot
# silently escape the guard. `app.py` and the route modules are added
# separately, and the functional language-data modules above stay excluded.
SERVICE_MODULES = tuple(
    path.name
    for path in sorted(ROOT.glob("*.py"))
    if path.name != "app.py"
    and not path.name.startswith("routes_")
    and path.name not in LANGUAGE_DATA_MODULES
)

# Only non-display identifiers kept on purpose. The two ids are the detail
# sheet tab ids (`sumber`/`simpan`) preserved for deep links and UI contracts.
ALLOWLIST = {
    ("static/ui/gui-v6.js", "sumber"),
    ("static/ui/gui-v6.js", "simpan"),
    # Login-wall detection marker, not copy: the resolver checks page text for
    # this phrase before flagging the page as gated.
    ("link_resolver.py", "masuk untuk melanjutkan"),
    # Browse category id kept in the site contract; only its label is English.
    ("indo_sites.py", "terbaru"),
}

_MARKER_RE = re.compile(
    r"\b(" + "|".join(sorted(MARKERS, key=len, reverse=True)) + r")\b", re.I
)

# URLs and absolute paths are data (endpoints, CDNs), never display copy.
_URL_RE = re.compile(r"(?:https?://|(?<![\w])/)\S*", re.I)

# One pass over JS source: comments are matched so they can be blanked out,
# then real string literals (single, double, template) are collected. Matching
# strings and comments in the same alternation keeps a `//` inside a string
# from being mistaken for a comment.
_JS_TOKEN_RE = re.compile(
    r"(?P<comment>/\*.*?\*/|//[^\n]*)"
    r"|(?P<string>'(?:\\.|[^'\\\n])*'"
    r"|\"(?:\\.|[^\"\\\n])*\""
    r"|`(?:\\.|[^`\\])*`)",
    re.S,
)

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_CSS_STRING_RE = re.compile(
    r"'((?:\\.|[^'\\\n])*)'|\"((?:\\.|[^\"\\\n])*)\""
)

# Calls whose string arguments are patterns, not copy.
_REGEX_FUNCS = {
    "compile", "match", "search", "findall", "finditer", "sub", "split",
    "fullmatch", "escape",
}


def _blank(text):
    """Replace text with spaces while keeping newlines (and line numbers)."""
    return "".join("\n" if char == "\n" else " " for char in text)


def _line_of(text, index):
    return text.count("\n", 0, index) + 1


def _line_text(text, index):
    start = text.rfind("\n", 0, index) + 1
    end = text.find("\n", index)
    return text[start:end if end != -1 else len(text)].strip()


def _rel(path):
    """Repo-relative path for reports; throwaway files keep their file name."""
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def _scan_temp(scan, name, text):
    """Run one scanner on a throwaway file outside the repository tree."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_text(text, encoding="utf-8")
        return list(scan(path))


def markers_in(text):
    """Return the marker words present in one display string.

    URLs and endpoint paths are data, not copy: strip them first so a path
    segment such as ``/pada/`` cannot trip the guard.
    """
    text = _URL_RE.sub(" ", text)
    return {match.group(1).lower() for match in _MARKER_RE.finditer(text)}


def js_string_literals(source):
    """Yield ``(line, body)`` for every JS string literal outside comments."""
    cleaned = _JS_TOKEN_RE.sub(
        lambda match: _blank(match.group(0)) if match.group("comment") else match.group(0),
        source,
    )
    for match in _JS_TOKEN_RE.finditer(cleaned):
        token = match.group("string")
        if token is not None:
            yield _line_of(cleaned, match.start()), token[1:-1]


def _scan_js(path):
    rel = _rel(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    for line, literal in js_string_literals(text):
        if (rel, literal) in ALLOWLIST:
            continue
        found = markers_in(literal)
        if found:
            yield rel, line, literal, found


def _scan_markup(path, comment_re):
    rel = _rel(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    cleaned = comment_re.sub(lambda match: _blank(match.group(0)), text)
    cleaned = _URL_RE.sub(lambda match: _blank(match.group(0)), cleaned)
    for match in _MARKER_RE.finditer(cleaned):
        yield (
            rel,
            _line_of(cleaned, match.start()),
            _line_text(cleaned, match.start()),
            {match.group(1).lower()},
        )


def _scan_css(path):
    rel = _rel(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    cleaned = _CSS_COMMENT_RE.sub(lambda match: _blank(match.group(0)), text)
    for match in _CSS_STRING_RE.finditer(cleaned):
        body = match.group(1) if match.group(1) is not None else match.group(2)
        found = markers_in(body)
        if found:
            yield rel, _line_of(cleaned, match.start()), body, found


def _scan_python(path):
    rel = _rel(path)
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))

    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstrings.add(id(body[0].value))

    patterns = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _REGEX_FUNCS
        ):
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    patterns.add(id(arg))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if id(node) in docstrings or id(node) in patterns:
            continue
        if (rel, node.value) in ALLOWLIST:
            continue
        found = markers_in(node.value)
        if found:
            yield rel, node.lineno, node.value, found


def scanned_files():
    """Yield every file in the guard's scope (copy surfaces only)."""
    for path in sorted((ROOT / "static").rglob("*")):
        if path.is_file() and path.suffix.lower() in {".js", ".html", ".css"}:
            yield path
    for path in sorted((ROOT / "templates").rglob("*.html")):
        yield path
    for path in sorted(ROOT.glob("routes_*.py")):
        yield path
    yield ROOT / "app.py"
    for name in SERVICE_MODULES:
        yield ROOT / name


def violations():
    found = []
    for path in scanned_files():
        suffix = path.suffix.lower()
        if suffix == ".js":
            found.extend(_scan_js(path))
        elif suffix in {".html", ".htm"}:
            found.extend(_scan_markup(path, _HTML_COMMENT_RE))
        elif suffix == ".css":
            found.extend(_scan_css(path))
        elif suffix == ".py":
            found.extend(_scan_python(path))
    return sorted(found, key=lambda item: (item[0], item[1]))


def _report(found):
    lines = []
    for rel, line, text, found_markers in found:
        excerpt = " ".join(str(text).split())[:120]
        lines.append(f"  {rel}:{line}: {excerpt} [{', '.join(sorted(found_markers))}]")
    return "\n".join(lines)


class CopyLanguageGuardTests(unittest.TestCase):
    def test_detector_flags_indonesian_copy(self):
        for sample in ("Hapus semua", "Muat ulang", "Pengaturan", "Unduhan gagal"):
            with self.subTest(sample=sample):
                self.assertTrue(markers_in(sample))

    def test_detector_ignores_english_copy(self):
        for sample in ("Remove all", "Reload", "Settings", "Invalid parameter"):
            with self.subTest(sample=sample):
                self.assertFalse(markers_in(sample))

    def test_detector_ignores_urls_and_paths(self):
        for sample in (
            "https://example.com/pada/anda",
            "/api/system/pengaturan",
            "/static/ui/simpan.js",
        ):
            with self.subTest(sample=sample):
                self.assertFalse(markers_in(sample))

    def test_js_scanner_ignores_comments(self):
        source = "// Hapus semua\nconst label = 'Remove all';\n"
        self.assertEqual([(2, "Remove all")], list(js_string_literals(source)))

    def test_js_scanner_reports_real_strings(self):
        source = "const label = 'Hapus semua';\n"
        self.assertEqual([(1, "Hapus semua")], list(js_string_literals(source)))

    def test_markup_scanner_ignores_comments_and_paths(self):
        source = (
            "<!-- Hapus semua dari pengaturan -->\n"
            '<a href="/api/pengaturan">Settings</a>\n'
            "<p>Pengaturan</p>\n"
        )
        found = _scan_temp(
            lambda path: _scan_markup(path, _HTML_COMMENT_RE), "probe.html", source
        )
        self.assertEqual(1, len(found))
        rel, line, _text, markers = found[0]
        self.assertEqual("probe.html", rel)
        self.assertEqual(3, line)
        self.assertEqual({"pengaturan"}, markers)

    def test_css_scanner_ignores_comments_and_urls(self):
        source = (
            "/* Hapus semua */\n"
            '.pada { background: url("https://example.com/anda.png"); }\n'
            '.judul { content: "Pengaturan"; }\n'
        )
        found = _scan_temp(_scan_css, "probe.css", source)
        self.assertEqual(1, len(found))
        rel, line, _text, markers = found[0]
        self.assertEqual("probe.css", rel)
        self.assertEqual(3, line)
        self.assertEqual({"pengaturan"}, markers)

    def test_python_scanner_ignores_docstrings_patterns_and_urls(self):
        source = (
            '"""Hapus semua dari pengaturan."""\n'
            "import re\n"
            'PATTERN = re.compile("pengaturan")\n'
            'URL = "https://example.com/pengaturan"\n'
            'MESSAGE = "Pengaturan gagal dimuat."\n'
        )
        found = _scan_temp(_scan_python, "probe.py", source)
        self.assertEqual(1, len(found))
        rel, line, _text, markers = found[0]
        self.assertEqual("probe.py", rel)
        self.assertEqual(5, line)
        self.assertEqual({"pengaturan", "gagal"}, markers)

    def test_python_scanner_applies_allowlist(self):
        source = (
            'MARKER = "masuk untuk melanjutkan"\n'
            'MESSAGE = "Pengaturan"\n'
        )
        found = _scan_temp(_scan_python, "link_resolver.py", source)
        self.assertEqual(1, len(found))
        self.assertEqual({"pengaturan"}, found[0][3])

    def test_allowlist_entries_are_still_present(self):
        # A stale exception hides nothing and only weakens the review signal.
        for rel, literal in ALLOWLIST:
            with self.subTest(file=rel, literal=literal):
                text = (ROOT / rel).read_text(encoding="utf-8")
                self.assertIn(f'"{literal}"', text)

    def test_backend_service_modules_are_scanned(self):
        scanned = {path.relative_to(ROOT).as_posix() for path in scanned_files()}
        for name in SERVICE_MODULES:
            with self.subTest(module=name):
                self.assertIn(name, scanned)

    def test_language_data_modules_are_excluded(self):
        scanned = {path.relative_to(ROOT).as_posix() for path in scanned_files()}
        for name in LANGUAGE_DATA_MODULES:
            with self.subTest(module=name):
                self.assertTrue((ROOT / name).is_file())
                self.assertNotIn(name, scanned)

    def test_every_root_module_is_scanned_or_excluded(self):
        root_modules = {
            path.name
            for path in ROOT.glob("*.py")
            if path.name != "app.py" and not path.name.startswith("routes_")
        }
        scanned = {path.relative_to(ROOT).as_posix() for path in scanned_files()}
        missing = sorted(
            name for name in root_modules
            if name not in scanned and name not in LANGUAGE_DATA_MODULES
        )
        self.assertEqual([], missing, "Root modules escaped the copy guard")

    def test_copy_surfaces_have_no_indonesian_copy(self):
        found = violations()
        self.assertFalse(
            found,
            "New Indonesian copy reached the English copy surfaces:\n" + _report(found),
        )


if __name__ == "__main__":
    unittest.main()
