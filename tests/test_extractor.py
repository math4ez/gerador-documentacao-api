from pathlib import Path
import unittest

from app.extractor import SourceFile, analyze_files
from app.generator import generate_markdown, generate_openapi
from app.github_client import parse_repository_url, read_local_repository


ROOT = Path(__file__).resolve().parents[1]


class ExtractorTests(unittest.TestCase):
    def test_sample_api(self):
        files, source, warnings = read_local_repository(ROOT / "examples" / "sample_api")
        analysis = analyze_files(files, source)
        paths = {(item.method, item.path) for item in analysis.endpoints}
        self.assertIn(("POST", "/api/v1/orders"), paths)
        self.assertIn(("GET", "/api/v1/orders/{order_id}"), paths)
        self.assertEqual({item["name"] for item in analysis.schemas}, {"OrderCreate", "OrderResponse"})
        self.assertTrue(any(item["name"] == "orders" for item in analysis.database["tables"]))
        self.assertTrue(any(item["mechanism"] == "HTTPBearer" for item in analysis.authentication))
        self.assertTrue(any(item["service"] == "billing.example.com" for item in analysis.external_services))
        self.assertTrue(any(item["name"] == "DATABASE_URL" for item in analysis.environment_variables))
        self.assertTrue(any(item["status_code"] == 422 for item in analysis.errors))
        self.assertFalse(warnings)

    def test_markdown_and_openapi_have_evidence(self):
        files, source, _ = read_local_repository(ROOT / "examples" / "sample_api")
        analysis = analyze_files(files, source)
        markdown = generate_markdown(analysis)
        self.assertIn("## Decisões de arquitetura observadas", markdown)
        self.assertIn("main.py:", markdown)
        openapi = generate_openapi(analysis)
        self.assertIn("/api/v1/orders", openapi["paths"])
        self.assertIn("OrderCreate", openapi["components"]["schemas"])

    def test_partial_analysis_on_syntax_error(self):
        analysis = analyze_files(
            [SourceFile("broken.py", "def broken(:\n"), SourceFile("ok.py", "value = 1\n")],
            {"repository": "teste"},
        )
        self.assertTrue(any("sintaxe inválida" in warning for warning in analysis.warnings))

    def test_repository_url(self):
        self.assertEqual(
            parse_repository_url("https://github.com/math4ez/assistente-suporte-rag/tree/main/app"),
            ("math4ez", "assistente-suporte-rag", "main"),
        )
        self.assertEqual(parse_repository_url("math4ez/projeto"), ("math4ez", "projeto", None))


if __name__ == "__main__":
    unittest.main()
