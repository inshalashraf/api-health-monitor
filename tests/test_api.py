"""Integration tests for the authenticated REST API."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from api_health_monitor.api import create_app
from api_health_monitor.monitor import CheckResult


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        app = create_app(database_path=str(Path(self.temp.name) / "test.db"), api_key="test-secret")
        self.client = TestClient(app)
        self.headers = {"X-API-Key": "test-secret"}

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def create_target(self):
        return self.client.post(
            "/api/v1/targets", headers=self.headers,
            json={"name": "Example API", "url": "https://example.com", "expected_status": 200},
        )

    def test_health_is_public(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_api_requires_valid_key(self):
        self.assertEqual(self.client.get("/api/v1/targets").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/targets", headers={"X-API-Key": "wrong"}).status_code, 401)

    def test_create_list_and_delete_target(self):
        created = self.create_target()
        self.assertEqual(created.status_code, 201)
        target_id = created.json()["id"]
        listed = self.client.get("/api/v1/targets", headers=self.headers)
        self.assertEqual(len(listed.json()), 1)
        deleted = self.client.delete(f"/api/v1/targets/{target_id}", headers=self.headers)
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get("/api/v1/targets", headers=self.headers).json(), [])

    def test_invalid_url_is_rejected(self):
        response = self.client.post(
            "/api/v1/targets", headers=self.headers,
            json={"name": "Bad", "url": "file:///etc/passwd"},
        )
        self.assertEqual(response.status_code, 422)

    def test_check_is_persisted_and_summary_updates(self):
        target_id = self.create_target().json()["id"]
        result = CheckResult(
            "Example API", "https://example.com", "2026-12-17T00:00:00+00:00",
            200, 12.5, True, attempts=1, total_duration_ms=12.5,
        )
        with patch("api_health_monitor.api.check_endpoint", return_value=result):
            checked = self.client.post(f"/api/v1/targets/{target_id}/check", headers=self.headers)
        self.assertEqual(checked.status_code, 200)
        self.assertTrue(checked.json()["healthy"])
        history = self.client.get("/api/v1/history", headers=self.headers).json()
        self.assertEqual(len(history), 1)
        summary = self.client.get("/api/v1/summary", headers=self.headers).json()
        self.assertEqual(summary[0]["uptime_percentage"], 100.0)
        self.assertEqual(summary[0]["checks"], 1)

    def test_missing_target_returns_404(self):
        response = self.client.post("/api/v1/targets/999/check", headers=self.headers)
        self.assertEqual(response.status_code, 404)

    def test_history_limit_is_bounded(self):
        response = self.client.get("/api/v1/history?limit=501", headers=self.headers)
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
