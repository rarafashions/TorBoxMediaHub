"""Fase 11.10: provider status honesty and the background job registry."""

import threading
import time
import unittest
from unittest.mock import patch

import discovery_indexers as disc_idx
import job_registry
import search_providers


class LimitHintTests(unittest.TestCase):
    def test_quota_pairs_are_read_from_messages(self):
        hint = disc_idx.parse_limit_hint("Daily limit reached (4998/5000)")
        self.assertEqual(hint["limit_used"], 4998)
        self.assertEqual(hint["limit_total"], 5000)
        self.assertEqual(hint["limit_note"], "4998/5000")

    def test_retry_hints_are_read_in_each_unit(self):
        self.assertEqual(disc_idx.parse_limit_hint("retry in 120 seconds")["retry_after_seconds"], 120)
        self.assertEqual(disc_idx.parse_limit_hint("Retry-After: 60s")["retry_after_seconds"], 60)
        self.assertEqual(disc_idx.parse_limit_hint("retry in 2 minutes")["retry_after_seconds"], 120)
        self.assertEqual(disc_idx.parse_limit_hint("retry after 1 h")["retry_after_seconds"], 3600)
        self.assertEqual(disc_idx.parse_limit_hint("retry in 500 ms")["retry_after_seconds"], 1)
        self.assertEqual(disc_idx.parse_limit_hint("no hint here"), {})

    def test_retry_after_header_parsing(self):
        self.assertEqual(disc_idx.retry_after_seconds({"Retry-After": "90"}), 90)
        self.assertIsNone(disc_idx.retry_after_seconds({}))
        self.assertIsNone(disc_idx.retry_after_seconds(None))
        self.assertIsNone(disc_idx.retry_after_seconds({"Retry-After": "soon"}))

    def test_paused_until_only_for_positive_cooldowns(self):
        self.assertEqual(disc_idx._cooldown_fields(0), {"cooldown_seconds": 0, "paused_until": ""})
        fields = disc_idx._cooldown_fields(60)
        self.assertEqual(fields["cooldown_seconds"], 60)
        self.assertTrue(fields["paused_until"])


class ProviderDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self._state = patch.dict(disc_idx._BREAKER_STATE, {}, clear=True)
        self._state.start()
        self.addCleanup(self._state.stop)
        settings = patch.object(disc_idx, "_configured_settings", return_value={
            "newznab_url": "http://localhost:9117",
            "newznab_api_key": "k",
            "prowlarr_url": "http://localhost:9696",
            "prowlarr_api_key": "k",
            "nzbfinder_api_key": "k",
        })
        settings.start()
        self.addCleanup(settings.stop)

    def test_success_shape_is_shared(self):
        row = disc_idx.record_provider_success("knaben", "Knaben", 3, 120)
        self.assertEqual(row["status"], "results")
        self.assertEqual(row["count"], 3)
        self.assertEqual(row["provider"], "Knaben")
        self.assertEqual(row["key"], "knaben")

    def test_rate_limit_honours_retry_after(self):
        row = disc_idx.record_provider_failure(
            "nzbgeek", "NZBGeek", "Daily limit reached (5000/5000)",
            http_status=429, headers={"Retry-After": "600"},
        )
        self.assertEqual(row["status"], "rate_limited")
        self.assertEqual(row["retry_after_seconds"], 600)
        self.assertEqual(row["limit_note"], "5000/5000")
        self.assertEqual(row["cooldown_seconds"], 600)
        self.assertTrue(row["paused_until"])
        self.assertGreater(disc_idx._breaker_remaining("nzbgeek"), 500)

    def test_rate_limit_without_header_uses_message_hint(self):
        row = disc_idx.record_provider_failure(
            "prowlarr", "Prowlarr", "HTTP 429 retry in 120 seconds", http_status=429,
        )
        self.assertEqual(row["retry_after_seconds"], 120)
        self.assertEqual(row["status"], "rate_limited")

    def test_auth_error_trips_the_breaker_immediately(self):
        row = disc_idx.record_provider_failure(
            "nzbfinder", "NZBFinder", "HTTP 401", http_status=401,
        )
        self.assertEqual(row["status"], "auth_error")
        self.assertGreater(disc_idx._breaker_remaining("nzbfinder"), 0)
        self.assertEqual(disc_idx._BREAKER_STATE["nzbfinder"]["failures"], disc_idx._BREAKER_THRESHOLD)

    def test_plain_failure_is_named_not_generic(self):
        row = disc_idx.record_provider_failure("tpb", "TPB", "Connection reset")
        self.assertEqual(row["status"], "request_error")
        self.assertIsNone(row["http_status"])
        self.assertEqual(row["error_message"], "Connection reset")

    def test_skipped_rows_carry_reason_and_pause(self):
        row = disc_idx.provider_skipped("EZTV", "eztv", "cooldown", cooldown_seconds=30)
        self.assertTrue(row["skipped"])
        self.assertEqual(row["reason"], "cooldown")
        self.assertEqual(row["cooldown_seconds"], 30)
        self.assertEqual(row["status"], "cooldown")

    def test_health_payload_reports_rate_limit_and_pause(self):
        disc_idx.record_provider_failure(
            "newznab", "Newznab", "Daily limit reached (4990/5000)",
            http_status=429, headers={"Retry-After": "240"},
        )
        payload = disc_idx.provider_health_payload()
        row = next(entry for entry in payload["providers"] if entry["id"] == "newznab")
        self.assertEqual(row["status"], "rate_limited")
        self.assertEqual(row["cooldown_seconds"], 240)
        self.assertTrue(row["paused_until"])
        self.assertEqual(row["limit_note"], "4990/5000")

    def test_health_payload_reports_auth_error_while_cooling(self):
        disc_idx.record_provider_failure("prowlarr", "Prowlarr", "HTTP 401", http_status=401)
        payload = disc_idx.provider_health_payload()
        row = next(entry for entry in payload["providers"] if entry["id"] == "prowlarr")
        self.assertEqual(row["status"], "auth_error")

    def test_403_is_reported_as_blocked_not_a_bad_key(self):
        row = disc_idx.record_provider_failure(
            "x1337", "1337x", "HTTP 403", http_status=403,
        )
        self.assertEqual(row["status"], "blocked")
        self.assertIn("blocked", disc_idx.provider_notice_text(row))

    def test_cooling_skip_rows_are_reported_by_the_runner(self):
        for _ in range(disc_idx._BREAKER_THRESHOLD):
            disc_idx._record_provider_fail("knaben", "HTTP 500", http_status=500)
        _items, diag = disc_idx.run_provider_jobs(
            [("knaben", "Knaben", lambda: [])]
        )
        self.assertEqual(diag[0]["status"], "cooldown")
        self.assertTrue(diag[0]["skipped"])


class ProviderNoticeTests(unittest.TestCase):
    def test_notices_name_the_actual_problem(self):
        self.assertEqual(disc_idx.provider_notice_text({"status": "results"}), "")
        self.assertIn(
            "cooldown",
            disc_idx.provider_notice_text(
                {"status": "cooldown", "provider": "EZTV", "cooldown_seconds": 45}
            ),
        )
        rate = disc_idx.provider_notice_text({
            "status": "rate_limited", "provider": "NZBGeek",
            "retry_after_seconds": 600, "limit_note": "5000/5000",
        })
        self.assertIn("5000/5000", rate)
        self.assertIn("600", rate)
        self.assertIn("key", disc_idx.provider_notice_text(
            {"status": "auth_error", "provider": "NZBFinder", "http_status": 401, "message": ""}
        ))
        self.assertIn("configuration", disc_idx.provider_notice_text(
            {"status": "incomplete_config", "provider": "Prowlarr"}
        ))
        self.assertIn("HTTP 500", disc_idx.provider_notice_text(
            {"status": "http_error", "provider": "TPB", "http_status": 500}
        ))


class LegacyProviderTests(unittest.TestCase):
    def setUp(self):
        self._state = patch.dict(disc_idx._BREAKER_STATE, {}, clear=True)
        self._state.start()
        self.addCleanup(self._state.stop)

    def test_legacy_series_search_feeds_the_shared_registry(self):
        class Resp:
            status_code = 429
            headers = {"Retry-After": "300"}

            def json(self):
                return {}

        diagnostics = []
        with patch.object(search_providers.db, "get_settings", return_value={}), \
                patch.object(search_providers, "_resolve_imdb_id_from_tmdb", return_value="tt123"), \
                patch.object(search_providers.meta_eng.HTTP_SESSION, "get", return_value=Resp()):
            search_providers._search_public_torrent_candidates(
                "Show", 1, [1], "tv", tmdb_id=603, diagnostics=diagnostics,
            )
        keys = {row.get("key") for row in diagnostics}
        self.assertIn("torrentio", keys)
        self.assertIn("eztv", keys)
        eztv = next(row for row in diagnostics if row.get("key") == "eztv")
        self.assertEqual(eztv["status"], "rate_limited")
        self.assertEqual(eztv["retry_after_seconds"], 300)
        self.assertGreater(disc_idx._breaker_remaining("eztv"), 0)

    def test_legacy_nzb_incomplete_config_is_a_skip(self):
        diagnostics = []
        with patch.object(search_providers.db, "get_settings", return_value={
            "newznab_url": "http://localhost:9117", "newznab_api_key": "",
        }):
            search_providers._search_public_nzb_candidates(
                "Show", 1, [1], diagnostics=diagnostics,
            )
        row = next(row for row in diagnostics if row.get("key") == "newznab")
        self.assertEqual(row["status"], "incomplete_config")
        self.assertTrue(row["skipped"])


class JobRegistryTests(unittest.TestCase):
    def test_spawn_records_running_then_finished_jobs(self):
        gate = threading.Event()
        job_registry.spawn("unit-gate", gate.wait, label="Unit gate")
        names = {row["name"] for row in job_registry.active_jobs()}
        self.assertIn("unit-gate", names)
        gate.set()
        deadline = time.time() + 5
        while time.time() < deadline:
            row = next((r for r in job_registry.active_jobs() if r["name"] == "unit-gate"), None)
            if row and not row["running"]:
                break
            time.sleep(0.02)
        row = next(r for r in job_registry.active_jobs() if r["name"] == "unit-gate")
        self.assertFalse(row["running"])
        self.assertEqual(row["error"], "")

    def test_spawn_reports_worker_errors(self):
        def boom():
            raise RuntimeError("kaput")

        job_registry.spawn("unit-boom", boom)
        deadline = time.time() + 5
        row = None
        while time.time() < deadline:
            row = next((r for r in job_registry.active_jobs() if r["name"] == "unit-boom"), None)
            if row and not row["running"]:
                break
            time.sleep(0.02)
        self.assertIsNotNone(row)
        self.assertIn("RuntimeError", row["error"])

    def test_shutdown_budget_shares_one_deadline(self):
        gate = threading.Event()
        job_registry.spawn("unit-budget-a", gate.wait)
        job_registry.spawn("unit-budget-b", gate.wait)
        started = time.monotonic()
        result = job_registry.shutdown_budget(0.3, names=["unit-budget-a", "unit-budget-b"])
        elapsed = time.monotonic() - started
        self.assertEqual(sorted(result["lingering"]), ["unit-budget-a", "unit-budget-b"])
        self.assertLess(elapsed, 1.5)
        gate.set()
        job_registry.shutdown_budget(2.0, names=["unit-budget-a", "unit-budget-b"])

    def test_summary_counts_running_jobs(self):
        gate = threading.Event()
        job_registry.spawn("unit-summary", gate.wait)
        summary = job_registry.job_summary()
        self.assertGreaterEqual(summary["active"], 1)
        self.assertTrue(any(row["name"] == "unit-summary" for row in summary["jobs"]))
        gate.set()
        job_registry.shutdown_budget(2.0, names=["unit-summary"])


class TaskStatusRouteTests(unittest.TestCase):
    def test_status_payload_exposes_jobs(self):
        import app as app_module

        response = app_module.app.test_client().get("/api/task/status")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertIn("jobs", payload)
        self.assertIn("active", payload["jobs"])
        self.assertIsInstance(payload["jobs"]["jobs"], list)


if __name__ == "__main__":
    unittest.main()
