"""DNS-over-HTTPS pinning: resolves hijacked hosts and fetches on the real IP.

The suite runs offline: DoH and the pinned connection are both replaced with
fakes, so these tests pin the policy (which hosts may be pinned, what happens
on malformed/private DNS answers, size caps, redirect handling) without making
any outbound request.
"""

import os
import unittest
from unittest.mock import patch

import dns_pin


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class PinnedHostPolicyTests(unittest.TestCase):
    def test_default_pins_film_adult_when_env_unset(self):
        env = {key: value for key, value in os.environ.items() if key != "TBH_PINNED_HOSTS"}
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(dns_pin.pinned_hosts(), frozenset({"film-adult.video"}))

    def test_env_extends_and_normalises(self):
        with patch.dict("os.environ", {"TBH_PINNED_HOSTS": " Film-Adult.video , cdn.example.com "}):
            self.assertEqual(dns_pin.pinned_hosts(), frozenset({"film-adult.video", "cdn.example.com"}))

    def test_blank_env_disables_pinning(self):
        with patch.dict("os.environ", {"TBH_PINNED_HOSTS": "  ,  "}):
            self.assertEqual(dns_pin.pinned_hosts(), frozenset())

    def test_host_is_pinned_accepts_urls_and_bare_hosts(self):
        self.assertTrue(dns_pin.host_is_pinned("https://film-adult.video/a.webp"))
        self.assertTrue(dns_pin.host_is_pinned("FILM-ADULT.VIDEO."))
        self.assertFalse(dns_pin.host_is_pinned("https://image.tmdb.org/a.jpg"))
        self.assertFalse(dns_pin.host_is_pinned(""))


class DohLookupTests(unittest.TestCase):
    def test_parses_answers_and_drops_private_addresses(self):
        payload = {
            "Answer": [
                {"type": 5, "data": "alias.example."},  # CNAME is not an address
                {"type": 1, "data": "104.21.77.178"},
                {"type": 1, "data": "10.0.0.5"},  # private → must be dropped
            ]
        }
        with patch.object(dns_pin.requests, "get", return_value=_FakeResponse(200, payload)) as get:
            self.assertEqual(dns_pin._doh_lookup("film-adult.video"), ["104.21.77.178"])
            self.assertEqual(get.call_count, 1)

    def test_falls_back_to_second_endpoint(self):
        first = _FakeResponse(500, {})
        second = _FakeResponse(200, {"Answer": [{"type": 1, "data": "172.67.210.235"}]})
        with patch.object(dns_pin.requests, "get", side_effect=[first, second]) as get:
            self.assertEqual(dns_pin._doh_lookup("film-adult.video"), ["172.67.210.235"])
            self.assertEqual(get.call_count, 2)

    def test_all_endpoints_failing_returns_empty(self):
        with patch.object(dns_pin.requests, "get", side_effect=RuntimeError("blocked")):
            self.assertEqual(dns_pin._doh_lookup("film-adult.video"), [])

    def test_resolve_ips_caches_successful_lookup(self):
        dns_pin._IP_CACHE.clear()
        with patch.object(dns_pin, "_doh_lookup", return_value=["104.21.77.178"]) as lookup:
            self.assertEqual(dns_pin.resolve_ips("film-adult.video"), ["104.21.77.178"])
            self.assertEqual(dns_pin.resolve_ips("film-adult.video"), ["104.21.77.178"])
            self.assertEqual(lookup.call_count, 1)
        dns_pin._IP_CACHE.clear()


class _FakePinnedConnection:
    instances = []
    next_body = None

    def __init__(self, hostname, ip, timeout=12.0):
        self.hostname = hostname
        self.ip = ip
        self.timeout = timeout
        self.requested = None
        self.closed = False
        self._response = type(self).next_body
        _FakePinnedConnection.instances.append(self)

    def request(self, method, target, headers=None):
        self.requested = (method, target, headers or {})

    def getresponse(self):
        return self._response

    def close(self):
        self.closed = True


class _FakePinnedBody:
    def __init__(self, status=200, headers=None, chunks=()):
        self.status = status
        self.headers = headers or {}
        self._chunks = list(chunks)

    def read(self, size=-1):
        return self._chunks.pop(0) if self._chunks else b""


class PinnedFetchTests(unittest.TestCase):
    def setUp(self):
        dns_pin._IP_CACHE.clear()
        _FakePinnedConnection.instances = []
        _FakePinnedConnection.next_body = None

    def tearDown(self):
        dns_pin._IP_CACHE.clear()
        _FakePinnedConnection.next_body = None

    def _fake_pinned(self, body, ips=("104.21.77.178",)):
        connection_patch = patch.object(dns_pin, "_PinnedHTTPSConnection", _FakePinnedConnection)
        resolve_patch = patch.object(dns_pin, "resolve_ips", return_value=list(ips))
        connection_patch.start()
        resolve_patch.start()
        self.addCleanup(connection_patch.stop)
        self.addCleanup(resolve_patch.stop)
        _FakePinnedConnection.next_body = body
        return _FakePinnedConnection

    def test_non_pinned_host_falls_back_to_requests(self):
        response = _FakeResponse(200, {})
        response.content = b"data"
        response.headers = {"Content-Type": "image/jpeg"}
        with patch.object(dns_pin.requests, "get", return_value=response) as get:
            result = dns_pin.fetch("https://image.tmdb.org/a.jpg")
        self.assertEqual(result.status, 200)
        self.assertEqual(result.content, b"data")
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_pinned_host_requires_https(self):
        result = dns_pin.fetch("http://film-adult.video/a.jpg")
        self.assertEqual(result.error, "unsupported_scheme")

    def test_pinned_host_without_dns_answers_errors(self):
        with patch.object(dns_pin, "resolve_ips", return_value=[]):
            result = dns_pin.fetch("https://film-adult.video/a.jpg")
        self.assertEqual(result.error, "dns_lookup_failed")

    def test_pinned_fetch_connects_to_ips_with_sni_host_header(self):
        fake = self._fake_pinned(
            _FakePinnedBody(
                status=200,
                headers={"Content-Type": "image/webp", "Content-Length": "5"},
                chunks=[b"hello", b""],
            )
        )
        result = dns_pin.fetch(
            "https://film-adult.video/x/a.webp?q=1",
            headers={"User-Agent": "test"},
        )
        self.assertEqual(result.status, 200)
        self.assertEqual(result.content, b"hello")
        conn = fake.instances[0]
        self.assertEqual(conn.hostname, "film-adult.video")
        self.assertEqual(conn.ip, "104.21.77.178")
        self.assertEqual(conn.requested[1], "/x/a.webp?q=1")
        self.assertEqual(conn.requested[2], {"User-Agent": "test"})
        self.assertTrue(conn.closed)

    def test_pinned_fetch_enforces_max_bytes(self):
        self._fake_pinned(
            _FakePinnedBody(
                status=200,
                headers={"Content-Type": "image/webp"},
                chunks=[b"x" * 100, b""],
            )
        )
        result = dns_pin.fetch("https://film-adult.video/a.webp", max_bytes=10)
        self.assertEqual(result.error, "too_large")

    def test_pinned_fetch_reports_content_length_oversize(self):
        self._fake_pinned(
            _FakePinnedBody(
                status=200,
                headers={"Content-Type": "image/webp", "Content-Length": "99999"},
                chunks=[b""],
            )
        )
        result = dns_pin.fetch("https://film-adult.video/a.webp", max_bytes=1024)
        self.assertEqual(result.error, "too_large")

    def test_redirect_is_not_followed(self):
        self._fake_pinned(
            _FakePinnedBody(
                status=302,
                headers={"Location": "https://film-adult.video/moved.webp"},
                chunks=[b""],
            )
        )
        result = dns_pin.fetch("https://film-adult.video/a.webp")
        self.assertEqual(result.status, 302)
        self.assertEqual(result.headers["Location"], "https://film-adult.video/moved.webp")

    def test_fetch_forwards_params_to_pinned_target(self):
        fake = self._fake_pinned(
            _FakePinnedBody(status=200, headers={}, chunks=[b"ok", b""])
        )
        result = dns_pin.fetch(
            "https://film-adult.video/api/search?existing=1",
            params={"q": "a b", "page": 2},
        )
        self.assertEqual(result.content, b"ok")
        conn = fake.instances[0]
        self.assertIn("existing=1", conn.requested[1])
        self.assertIn("q=a+b", conn.requested[1])
        self.assertIn("page=2", conn.requested[1])

    def test_next_ip_is_tried_after_connection_failure(self):
        class _FlakyConnection(_FakePinnedConnection):
            def __init__(self, hostname, ip, timeout=12.0):
                if ip == "104.21.77.178":
                    raise OSError("unreachable")
                super().__init__(hostname, ip, timeout)

        _FlakyConnection.next_body = _FakePinnedBody(
            status=200, headers={"Content-Type": "image/webp"}, chunks=[b"ok", b""]
        )
        with patch.object(dns_pin, "_PinnedHTTPSConnection", _FlakyConnection), \
                patch.object(dns_pin, "resolve_ips", return_value=["104.21.77.178", "172.67.210.235"]):
            result = dns_pin.fetch("https://film-adult.video/a.webp")
        self.assertEqual(result.content, b"ok")
        self.assertEqual(len(_FlakyConnection.instances), 1)
        self.assertEqual(_FlakyConnection.instances[0].ip, "172.67.210.235")


class FetchResponseTests(unittest.TestCase):
    """session.get wrapper: normal path untouched, pinned retry on sinkhole."""

    class _Session:
        def __init__(self, response=None, error=None):
            self.response = response
            self.error = error
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            if self.error:
                raise self.error
            return self.response

    def test_plain_success_is_returned_unchanged(self):
        import requests as requests_mod
        response = requests_mod.Response()
        response.status_code = 200
        response._content = b"hi"
        session = self._Session(response=response)
        out = dns_pin.fetch_response("https://cdn.example.com/a.jpg", session=session)
        self.assertIs(out, response)
        self.assertEqual(len(session.calls), 1)

    def test_ssl_error_triggers_pinned_retry(self):
        from requests.exceptions import SSLError
        session = self._Session(error=SSLError("certificate verify failed"))
        result = dns_pin.FetchResult(status=200, headers={"Content-Type": "text/html"}, content=b"<html>")
        with patch.object(dns_pin, "fetch", return_value=result) as pinned:
            out = dns_pin.fetch_response("https://blocked.example/", session=session, max_bytes=1000)
        self.assertEqual(out.status_code, 200)
        self.assertEqual(out.content, b"<html>")
        self.assertTrue(out.ok)
        self.assertIn(b"html", b"".join(out.iter_content(10)))
        self.assertEqual(out.text, "<html>")
        pinned.assert_called_once()
        self.assertTrue(pinned.call_args.kwargs["force_pin"])

    def test_connect_timeout_triggers_pinned_retry(self):
        from requests.exceptions import ConnectTimeout
        session = self._Session(error=ConnectTimeout("sinkhole dropped"))
        result = dns_pin.FetchResult(status=200, headers={}, content=b"page")
        with patch.object(dns_pin, "fetch", return_value=result):
            out = dns_pin.fetch_response("https://blocked.example/", session=session)
        self.assertEqual(out.content, b"page")

    def test_plain_timeout_is_not_retried(self):
        from requests.exceptions import Timeout
        session = self._Session(error=Timeout("slow"))
        with patch.object(dns_pin, "fetch") as pinned:
            with self.assertRaises(Timeout):
                dns_pin.fetch_response("https://slow.example/", session=session)
        pinned.assert_not_called()

    def test_failed_pinned_retry_reraises_original(self):
        from requests.exceptions import SSLError
        session = self._Session(error=SSLError("bad"))
        with patch.object(dns_pin, "fetch", return_value=dns_pin.FetchResult(error="dns_lookup_failed")):
            with self.assertRaises(SSLError):
                dns_pin.fetch_response("https://blocked.example/", session=session)

    def test_http_url_is_never_pinned(self):
        from requests.exceptions import SSLError
        session = self._Session(error=SSLError("bad"))
        with patch.object(dns_pin, "fetch") as pinned:
            with self.assertRaises(SSLError):
                dns_pin.fetch_response("http://blocked.example/", session=session)
        pinned.assert_not_called()

    def test_params_are_forwarded_to_pinned_fetch(self):
        from requests.exceptions import SSLError
        session = self._Session(error=SSLError("bad"))
        result = dns_pin.FetchResult(status=200, headers={}, content=b"")
        with patch.object(dns_pin, "fetch", return_value=result) as pinned:
            dns_pin.fetch_response(
                "https://blocked.example/api", session=session, params={"q": "x", "page": 1}
            )
        self.assertEqual(pinned.call_args.kwargs["params"], {"q": "x", "page": 1})


class ParamsMergeTests(unittest.TestCase):
    def test_merge_query_encodes_and_preserves_existing(self):
        self.assertEqual(
            dns_pin._merge_query("/api/search?existing=1", {"q": "a b", "page": 2}),
            "/api/search?existing=1&q=a+b&page=2",
        )
        self.assertEqual(dns_pin._merge_query("/path", None), "/path")
        self.assertEqual(dns_pin._merge_query("/path", {"skip": None}), "/path")


if __name__ == "__main__":
    unittest.main()