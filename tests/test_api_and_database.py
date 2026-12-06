from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.database import AnalysisStore
from app.main import app
from app.service import analyze_local


ROOT = Path(__file__).resolve().parents[1]


class ApiAndDatabaseTests(unittest.TestCase):
    def test_store_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AnalysisStore(Path(directory) / "analyses.db")
            result = analyze_local(ROOT / "examples" / "sample_api", store=store)
            loaded = store.get(result["id"])
            self.assertIsNotNone(loaded)
            self.assertIn("/api/v1/orders", loaded["markdown"])
            self.assertEqual(len(store.list()), 1)
            self.assertTrue(store.delete(result["id"]))

    def test_api_health_and_validation(self):
        client = TestClient(app)
        self.assertEqual(client.get("/health").json(), {"status": "ok"})
        with patch("app.main.analyze_repository", side_effect=__import__("app.github_client", fromlist=["RepositoryError"]).RepositoryError("inválido")):
            response = client.post("/analyses", json={"repository_url": "https://example.com/x/y"})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
