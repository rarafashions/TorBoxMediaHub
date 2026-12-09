import unittest
from unittest.mock import patch

import app
import routes_system


class ApiContractTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def test_unknown_api_route_uses_error_contract(self):
        response = self.client.get("/api/does-not-exist")
        self.assertEqual(response.status_code, 404)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("error", body)

    def test_uncaught_api_error_uses_error_contract(self):
        with patch.object(routes_system.db, "run_with_sqlite_retry", side_effect=RuntimeError("boom")):
            response = self.client.get("/api/health")
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("error", body)

    def test_success_payload_without_ok_is_normalized(self):
        with patch.object(routes_system.db, "get_connection") as connection:
            connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
            connection.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = []
            response = self.client.get("/api/health")
        self.assertIn("ok", response.get_json())


if __name__ == "__main__":
    unittest.main()
