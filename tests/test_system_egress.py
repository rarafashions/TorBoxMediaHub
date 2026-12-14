"""Contract tests for the outbound-identity probe added for full-tunnel VPN users.

The route must never leak proxy credentials and must stay a 200 even when the
public-IP lookup cannot reach the internet.
"""

import os
import unittest
from unittest.mock import patch

import requests as requests_mod

import app
import routes_system


class _FakeResponse:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _clean_proxy_env():
    return {
        key: value
        for key, value in os.environ.items()
        if key.lower() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
    }


class SystemEgressTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def test_proxy_summary_masks_credentials(self):
        env = _clean_proxy_env()
        env["HTTPS_PROXY"] = "http://user:secret@127.0.0.1:8888"
        with patch.dict("os.environ", env, clear=True):
            response = self.client.get("/api/system/egress?ip=0")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["proxy"]["configured"])
        entry = body["proxy"]["entries"][0]
        self.assertEqual(entry["scheme"], "http")
        self.assertEqual(entry["host"], "127.0.0.1")
        self.assertEqual(entry["port"], 8888)
        self.assertTrue(entry["has_credentials"])
        self.assertNotIn("secret", response.get_data(as_text=True))

    def test_no_proxy_reports_direct_connection(self):
        with patch.dict("os.environ", _clean_proxy_env(), clear=True):
            body = self.client.get("/api/system/egress?ip=0").get_json()
        self.assertFalse(body["proxy"]["configured"])
        self.assertEqual(body["proxy"]["entries"], [])

    def test_pinned_hosts_are_reported(self):
        env = _clean_proxy_env()
        env["TBH_PINNED_HOSTS"] = "film-adult.video, cdn.example.com"
        with patch.dict("os.environ", env, clear=True):
            body = self.client.get("/api/system/egress?ip=0").get_json()
        self.assertEqual(body["pinned_hosts"], ["cdn.example.com", "film-adult.video"])

    def test_public_ip_is_read_from_json(self):
        fake = _FakeResponse(200, {"ip": "203.0.113.7"})
        with patch.object(routes_system.requests, "get", return_value=fake):
            body = self.client.get("/api/system/egress").get_json()
        self.assertEqual(body["public_ip"], "203.0.113.7")
        self.assertEqual(body["ip_error"], "")

    def test_public_ip_falls_back_to_cdn_cgi_trace(self):
        fake = _FakeResponse(200, None, text="fl=abc\nip=198.51.100.9\n")
        with patch.object(routes_system.requests, "get", return_value=fake):
            body = self.client.get("/api/system/egress").get_json()
        self.assertEqual(body["public_ip"], "198.51.100.9")

    def test_lookup_failure_stays_ok_with_error_note(self):
        with patch.object(
            routes_system.requests, "get", side_effect=requests_mod.RequestException("boom")
        ):
            response = self.client.get("/api/system/egress")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertIsNone(body["public_ip"])
        self.assertTrue(body["ip_error"])

    def test_ip_lookup_can_be_skipped(self):
        with patch.object(routes_system.requests, "get") as get:
            body = self.client.get("/api/system/egress?ip=0").get_json()
        get.assert_not_called()
        self.assertIsNone(body["public_ip"])


if __name__ == "__main__":
    unittest.main()
