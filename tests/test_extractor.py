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


class WebExtractorTests(unittest.TestCase):
    def test_html_css_typescript_sample(self):
        files, source, warnings = read_local_repository(ROOT / "examples" / "sample_web")
        analysis = analyze_files(files, source)
        self.assertFalse(warnings)
        self.assertEqual(analysis.languages["HTML"], 1)
        self.assertEqual(analysis.languages["CSS"], 1)
        self.assertEqual(analysis.languages["TypeScript"], 2)
        self.assertIn("Express", analysis.frameworks)
        self.assertIn(("GET", "/api/orders/{id}"), {(item.method, item.path) for item in analysis.endpoints})
        self.assertIn(("POST", "/api/orders"), {(item.method, item.path) for item in analysis.endpoints})
        self.assertTrue(any(item["name"] == "OrderInput" for item in analysis.schemas))
        self.assertTrue(any(item["name"] == "orderSchema" for item in analysis.schemas))
        self.assertEqual(analysis.web["pages"][0]["title"], "Pedidos Web")
        self.assertEqual(analysis.web["pages"][0]["forms"][0]["method"], "POST")
        self.assertTrue(any(item["name"] == "--brand" for item in analysis.web["styles"][0]["variables"]))
        self.assertTrue(any("max-width" in item["query"] for item in analysis.web["styles"][0]["media_queries"]))
        self.assertTrue(any(item["url"] == "/api/orders" for item in analysis.web["api_calls"]))
        self.assertTrue(any(item["key"] == "access_token" for item in analysis.web["storage"]))
        markdown = generate_markdown(analysis)
        self.assertIn("## Interface web (HTML, CSS, JavaScript e TypeScript)", markdown)
        self.assertIn("Pedidos Web", markdown)
        self.assertIn("--brand", markdown)
        openapi = generate_openapi(analysis)
        self.assertIn("/api/orders", openapi["paths"])

    def test_react_and_nestjs_patterns(self):
        analysis = analyze_files(
            [
                SourceFile(
                    "src/App.tsx",
                    "import React from 'react';\nexport function Dashboard(){ return <main>Oi</main>; }\n",
                ),
                SourceFile(
                    "src/users.controller.ts",
                    "import { Controller, Get } from '@nestjs/common';\n@Controller('users')\nexport class UsersController { @Get(':id') findOne() { return {}; } }\n",
                ),
            ],
            {"repository": "web"},
        )
        self.assertTrue(any(item["name"] == "Dashboard" for item in analysis.web["components"]))
        self.assertIn(("GET", "/users/{id}"), {(item.method, item.path) for item in analysis.endpoints})
        self.assertIn("React", analysis.frameworks)
        self.assertIn("NestJS", analysis.frameworks)


class EnterpriseExtractorTests(unittest.TestCase):
    def test_java_spring_and_csharp_aspnet_sample(self):
        files, source, warnings = read_local_repository(ROOT / "examples" / "sample_java_csharp")
        analysis = analyze_files(files, source)
        self.assertFalse(warnings)
        self.assertEqual(analysis.languages["Java"], 2)
        self.assertEqual(analysis.languages["C#"], 1)
        paths = {(item.method, item.path, item.framework) for item in analysis.endpoints}
        self.assertIn(("POST", "/api/orders", "Spring MVC"), paths)
        self.assertIn(("GET", "/api/orders/{id}", "Spring MVC"), paths)
        self.assertIn(("POST", "/api/Orders", "ASP.NET Core"), paths)
        self.assertIn(("GET", "/api/Orders/{id}", "ASP.NET Core"), paths)
        self.assertIn("Spring Boot", analysis.frameworks)
        self.assertIn("ASP.NET Core", analysis.frameworks)
        self.assertIn("Entity Framework Core", analysis.frameworks)
        self.assertTrue(any(item["kind"] == "Java record" for item in analysis.schemas))
        self.assertTrue(any(item["kind"] == "C# record" for item in analysis.schemas))
        self.assertTrue(any(item["name"] == "orders" for item in analysis.database["tables"]))
        self.assertTrue(any(item["name"] == "Orders" for item in analysis.database["tables"]))
        self.assertTrue(any(item["mechanism"] == "PreAuthorize" for item in analysis.authentication))
        self.assertTrue(any(item["mechanism"] == "Authorize" for item in analysis.authentication))
        self.assertTrue(any(item["service"] == "billing.example.com" for item in analysis.external_services))
        self.assertTrue(any(item["name"] == "OrderController" for item in analysis.code["classes"]))
        self.assertTrue(any(item["name"] == "OrdersController" for item in analysis.code["classes"]))
        markdown = generate_markdown(analysis)
        self.assertIn("## Código Java e C#", markdown)
        self.assertIn("Spring MVC", markdown)
        self.assertIn("ASP.NET Core", markdown)
        openapi = generate_openapi(analysis)
        self.assertIn("/api/orders", openapi["paths"])
        self.assertIn("/api/Orders", openapi["paths"])
        self.assertGreaterEqual(len(openapi["components"]["schemas"]), 4)
