import unittest
from unittest.mock import patch

import app
import routes_system


class ApiHealthTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def test_health_reports_database_and_dependency(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["checks"]["database"]["ok"])

    def test_health_returns_error_contract_when_database_fails(self):
        with patch.object(routes_system.db, "run_with_sqlite_retry", side_effect=RuntimeError("locked")):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("error", body)
        self.assertFalse(body["checks"]["database"]["ok"])


if __name__ == "__main__":
    unittest.main()
