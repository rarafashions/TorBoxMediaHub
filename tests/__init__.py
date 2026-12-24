"""Test package bootstrap.

Point every test run at a throwaway data directory before any test module
imports ``app`` or ``database_manager``. This keeps destructive test setup
away from the developer's live database (and matches CI, which starts with an
empty checkout). An explicitly provided ``TBH_DATA_DIR`` is preserved.
"""

import os
import tempfile

os.environ.setdefault("TBH_DATA_DIR", tempfile.mkdtemp(prefix="tbh-tests-"))
# DrunkenSlug cover warming performs a real HTTPS image fetch in production;
# the offline suite must opt in explicitly when it exercises the cache.
os.environ.setdefault("TBH_DS_COVER_WARM", "0")