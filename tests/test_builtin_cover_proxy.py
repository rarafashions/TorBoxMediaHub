import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from builtin_cover_proxy import cover_range_proxy


class FakeResponse:
    def __init__(self, status=206, headers=None, data=b"example image bytes"):
        self.status_code = status
        self.headers = headers or {"Content-Length": str(len(data)), "Content-Range": "bytes 0-18/19"}
        self.data = data
        self.closed = False

    def iter_content(self, _size):
        yield self.data

    def close(self):
        self.closed = True


class CoverRangeProxyTests(unittest.TestCase):
    @patch("builtin_cover_proxy.requests.get")
    @patch("builtin_cover_proxy._is_public", return_value=True)
    def test_relays_only_capability_path_and_range(self, _public, get):
        response = FakeResponse()
        get.return_value = response
        with cover_range_proxy("https://example.invalid/private") as local:
            with urlopen(Request(local, headers={"Range": "bytes=0-18"}), timeout=4) as fetched:
                self.assertEqual(fetched.status, 206)
                self.assertEqual(fetched.read(), b"example image bytes")
            self.assertEqual(get.call_args.kwargs["headers"], {"Range": "bytes=0-18"})
            with self.assertRaises(HTTPError) as error:
                urlopen(local.rsplit("/", 1)[0] + "/wrong", timeout=4)
            self.assertEqual(error.exception.code, 404)
            self.assertEqual(get.call_count, 1)
        self.assertTrue(response.closed)

    @patch("builtin_cover_proxy.requests.get")
    def test_rejects_redirect_to_non_public_host(self, get):
        get.return_value = FakeResponse(status=302, headers={"Location": "http://127.0.0.1/private"})
        with patch("builtin_cover_proxy._is_public", side_effect=lambda u: u.startswith("https://")):
            with cover_range_proxy("https://example.invalid/video") as local:
                with self.assertRaises(HTTPError) as error:
                    urlopen(local, timeout=4)
                self.assertEqual(error.exception.code, 502)
        self.assertEqual(get.call_count, 1)

    @patch("builtin_cover_proxy.requests.get")
    @patch("builtin_cover_proxy._is_public", return_value=True)
    def test_rejects_multiple_byte_ranges(self, _public, get):
        with cover_range_proxy("https://example.invalid/video") as local:
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(local, headers={"Range": "bytes=0-2,5-9"}), timeout=4)
            self.assertEqual(error.exception.code, 416)
        get.assert_not_called()

    @patch("builtin_cover_proxy.requests.get")
    @patch("builtin_cover_proxy._is_public", return_value=True)
    def test_transfer_budget_closes_stream(self, _public, get):
        import http.client
        response = FakeResponse(data=b"123456789")
        get.return_value = response
        with cover_range_proxy("https://example.invalid/video", max_total_bytes=3) as local:
            try:
                with urlopen(local, timeout=4) as fetched:
                    data = fetched.read()
            except http.client.IncompleteRead as error:
                data = error.partial
            self.assertEqual(data, b"123")
        self.assertTrue(response.closed)

    @patch("builtin_cover_proxy.requests.get")
    @patch("builtin_cover_proxy._is_public", return_value=True)
    def test_limits_number_of_requests(self, _public, get):
        get.side_effect = lambda *a, **k: FakeResponse()
        with cover_range_proxy("https://example.invalid/video", max_requests=1) as local:
            with urlopen(local, timeout=4) as fetched:
                fetched.read()
            with self.assertRaises(HTTPError) as error:
                urlopen(local, timeout=4)
            self.assertEqual(error.exception.code, 429)
        self.assertEqual(get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
