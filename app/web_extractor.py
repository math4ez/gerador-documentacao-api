"""Extração estática de HTML, CSS, JavaScript e TypeScript.

O módulo usa parsers e regras auditáveis, sem executar o código analisado.
Ele complementa o extrator Python: documenta interface, estilos, componentes,
chamadas feitas pelo cliente e rotas comuns de Express, Fastify, NestJS e
Next.js, sempre com evidência de arquivo e linha.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class SourceFile:
    path: str
    content: str


@dataclass
class Evidence:
    file: str
    line: int
    detail: str = ""


@dataclass
class Endpoint:
    method: str
    path: str
    handler: str
    framework: str
    summary: str = ""
    status_code: int | None = None
    parameters: list[dict[str, Any]] = field(default_factory=list)
    response_model: str = ""
    dependencies: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    evidence: Evidence | None = None


HTML_EXTENSIONS = {".html", ".htm"}
CSS_EXTENSIONS = {".css", ".scss", ".sass", ".less"}
JS_EXTENSIONS = {".js", ".mjs", ".cjs", ".jsx"}
TS_EXTENSIONS = {".ts", ".tsx", ".mts", ".cts"}
WEB_EXTENSIONS = HTML_EXTENSIONS | CSS_EXTENSIONS | JS_EXTENSIONS | TS_EXTENSIONS | {".vue", ".prisma"}
WEB_CONFIG_NAMES = {
    "package.json", "tsconfig.json", "jsconfig.json", "vite.config.js",
    "vite.config.ts", "next.config.js", "next.config.mjs", "next.config.ts",
    "angular.json", "svelte.config.js", "nuxt.config.ts", "tailwind.config.js",
    "tailwind.config.ts",
}

FRAMEWORK_PACKAGES = {
    "express": "Express",
    "fastify": "Fastify",
    "@nestjs/core": "NestJS",
    "next": "Next.js",
    "react": "React",
    "vue": "Vue",
    "nuxt": "Nuxt",
    "@angular/core": "Angular",
    "@ionic/angular": "Ionic",
    "@ionic/react": "Ionic",
    "svelte": "Svelte",
    "vite": "Vite",
    "tailwindcss": "Tailwind CSS",
    "prisma": "Prisma",
    "@prisma/client": "Prisma",
    "typeorm": "TypeORM",
    "mongoose": "Mongoose",
    "sequelize": "Sequelize",
    "zod": "Zod",
    "axios": "Axios",
}

SECRET_NAME = re.compile(r"(api[_-]?key|secret|password|passwd|token|private[_-]?key)", re.I)
URL_LITERAL = re.compile(r"https?://[^\s\"'<>`)]+")


def language_for_path(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    name = PurePosixPath(path).name
    if suffix == ".py":
        return "Python"
    if suffix == ".java":
        return "Java"
    if suffix == ".cs":
        return "C#"
    if suffix in HTML_EXTENSIONS:
        return "HTML"
    if suffix in CSS_EXTENSIONS:
        return "CSS"
    if suffix in JS_EXTENSIONS:
        return "JavaScript"
    if suffix in TS_EXTENSIONS:
        return "TypeScript"
    if suffix == ".vue":
        return "Vue"
    if suffix == ".prisma":
        return "Prisma"
    if name in WEB_CONFIG_NAMES or name in {"requirements.txt", "pyproject.toml", "Dockerfile", "README.md", "pom.xml", "build.gradle", "build.gradle.kts", "appsettings.json", "appsettings.Development.json", "gradle.properties", "settings.gradle", "settings.gradle.kts", "application.properties", "application.yml", "application.yaml"} or suffix == ".csproj":
        return "Configuração"
    return "Outro"


def is_web_relevant(path: str) -> bool:
    pure = PurePosixPath(path)
    suffix = pure.suffix.lower()
    if pure.name.endswith((".min.js", ".min.css", ".map")):
        return False
    return suffix in WEB_EXTENSIONS or pure.name in WEB_CONFIG_NAMES


def _line(content: str, index: int) -> int:
    return content.count("\n", 0, max(0, index)) + 1


def _evidence(file: SourceFile, content: str, index: int, detail: str = "") -> dict[str, Any]:
    return asdict(Evidence(file.path, _line(content, index), detail))


def _clean_text(value: str, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", value or "").strip()[:limit]


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc
    except ValueError:
        return ""


def _empty_result() -> dict[str, Any]:
    return {
        "endpoints": [], "schemas": [], "tables": [], "authentication": [],
        "external_services": [], "environment_variables": [], "errors": [],
        "frameworks": set(), "database_technologies": set(), "dependencies": set(),
        "imports": set(), "pages": [], "styles": [], "components": [],
        "api_calls": [], "interactions": [], "storage": [], "warnings": [],
    }


class _HTMLDocumentParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.lang = ""
        self.meta: dict[str, str] = {}
        self.headings: list[dict[str, Any]] = []
        self.sections: list[dict[str, Any]] = []
        self.forms: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []
        self.assets: list[dict[str, Any]] = []
        self.ids: Counter[str] = Counter()
        self.classes: Counter[str] = Counter()
        self.tags: Counter[str] = Counter()
        self.aria: Counter[str] = Counter()
        self.inline_handlers: Counter[str] = Counter()
        self.inline_scripts = 0
        self.inline_styles = 0
        self._capture: tuple[str, dict[str, Any], list[str]] | None = None
        self._current_form: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs = {key.lower(): value or "" for key, value in attrs_list}
        line = self.getpos()[0]
        self.tags[tag] += 1
        if attrs.get("id"):
            self.ids[attrs["id"]] += 1
        for class_name in attrs.get("class", "").split():
            self.classes[class_name] += 1
        for key in attrs:
            if key.startswith("aria-") or key == "role":
                self.aria[key] += 1
            if key.startswith("on") and len(key) > 2:
                self.inline_handlers[key] += 1
        if tag == "html":
            self.lang = attrs.get("lang", "")
        elif tag == "meta":
            key = attrs.get("name") or attrs.get("property")
            if key and attrs.get("content"):
                self.meta[key] = _clean_text(attrs["content"], 240)
        elif tag in {"h1", "h2", "h3"}:
            self._capture = (tag, {"level": int(tag[1]), "id": attrs.get("id", ""), "line": line}, [])
        elif tag == "title":
            self._capture = (tag, {"line": line}, [])
        elif tag in {"section", "article", "main", "nav", "header", "footer", "aside", "dialog", "details"}:
            self.sections.append({
                "tag": tag, "id": attrs.get("id", ""),
                "class": attrs.get("class", ""), "line": line,
            })
        elif tag == "form":
            self._current_form = {
                "id": attrs.get("id", ""), "action": attrs.get("action", ""),
                "method": (attrs.get("method") or "GET").upper(), "fields": [], "line": line,
            }
            self.forms.append(self._current_form)
        elif tag in {"input", "select", "textarea", "button"} and self._current_form is not None:
            self._current_form["fields"].append({
                "tag": tag, "name": attrs.get("name", ""), "id": attrs.get("id", ""),
                "type": attrs.get("type", "text" if tag == "input" else tag),
                "required": "required" in attrs,
            })
        elif tag == "a" and attrs.get("href"):
            href = attrs["href"]
            kind = "âncora" if href.startswith("#") else "externo" if href.startswith(("http://", "https://")) else "interno"
            self.links.append({"href": href, "kind": kind, "line": line})
        elif tag == "script":
            if attrs.get("src"):
                self.assets.append({"kind": "script", "url": attrs["src"], "line": line})
            else:
                self.inline_scripts += 1
        elif tag == "link" and attrs.get("href"):
            self.assets.append({
                "kind": attrs.get("rel") or "link", "url": attrs["href"], "line": line,
            })
        elif tag == "img" and attrs.get("src"):
            self.assets.append({"kind": "imagem", "url": attrs["src"], "alt": attrs.get("alt", ""), "line": line})
        elif tag == "style":
            self.inline_styles += 1

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._capture and self._capture[0] == tag:
            _, data, chunks = self._capture
            text = _clean_text(" ".join(chunks))
            if tag == "title":
                self.title = text
            elif text:
                self.headings.append({**data, "text": text})
            self._capture = None
        if tag == "form":
            self._current_form = None

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._capture[2].append(data)


def _extract_html(file: SourceFile, result: dict[str, Any]) -> None:
    parser = _HTMLDocumentParser()
    try:
        parser.feed(file.content)
        parser.close()
    except Exception:
        result["warnings"].append(f"HTML analisado parcialmente: {file.path}.")
    page = {
        "path": file.path,
        "title": parser.title,
        "lang": parser.lang,
        "description": parser.meta.get("description", ""),
        "viewport": parser.meta.get("viewport", ""),
        "headings": parser.headings[:40],
        "sections": parser.sections[:60],
        "forms": parser.forms[:30],
        "links": parser.links[:80],
        "assets": parser.assets[:80],
        "ids": [name for name, _ in parser.ids.most_common(60)],
        "classes": [name for name, _ in parser.classes.most_common(80)],
        "accessibility": dict(parser.aria),
        "inline_handlers": dict(parser.inline_handlers),
        "inline_scripts": parser.inline_scripts,
        "inline_styles": parser.inline_styles,
        "evidence": {"file": file.path, "line": 1, "detail": "documento HTML"},
    }
    result["pages"].append(page)
    for asset in parser.assets:
        host = _host(asset["url"])
        if host:
            result["external_services"].append({
                "service": host, "operation": f"asset {asset['kind']}", "url": asset["url"],
                "evidence": {"file": file.path, "line": asset["line"], "detail": asset["kind"]},
            })
    for form in parser.forms:
        if form["action"]:
            result["api_calls"].append({
                "method": form["method"], "url": form["action"], "client": "formulário HTML",
                "evidence": {"file": file.path, "line": form["line"], "detail": "form"},
            })
    # Scripts inline também podem conter chamadas e interações.
    for match in re.finditer(r"<script\b[^>]*>(.*?)</script>", file.content, re.I | re.S):
        if match.group(1).strip():
            _extract_script_text(file, match.group(1), result, offset=match.start(1), inline=True)


def _extract_css(file: SourceFile, result: dict[str, Any]) -> None:
    content = re.sub(r"/\*.*?\*/", "", file.content, flags=re.S)
    selectors = []
    for match in re.finditer(r"(^|[{}])\s*([^{}@][^{}]*)\{", content):
        selector = _clean_text(match.group(2), 180)
        if selector and not selector.startswith(("%", "from", "to")):
            selectors.append(selector)
    classes = sorted(set(re.findall(r"\.([A-Za-z_][\w-]*)", " ".join(selectors))))
    ids = sorted(set(re.findall(r"#([A-Za-z_][\w-]*)", " ".join(selectors))))
    variables = []
    for match in re.finditer(r"(--[\w-]+)\s*:\s*([^;{}]+)", content):
        variables.append({
            "name": match.group(1), "value": _clean_text(match.group(2), 100),
            "line": _line(content, match.start()),
        })
    media = []
    for match in re.finditer(r"@media\s*([^{]+)\{", content):
        media.append({"query": _clean_text(match.group(1), 160), "line": _line(content, match.start())})
    keyframes = [
        {"name": match.group(1), "line": _line(content, match.start())}
        for match in re.finditer(r"@keyframes\s+([\w-]+)", content)
    ]
    imports = []
    for match in re.finditer(r"@import\s+(?:url\()?['\"]([^'\")]+)", content):
        imports.append({"url": match.group(1), "line": _line(content, match.start())})
        host = _host(match.group(1))
        if host:
            result["external_services"].append({
                "service": host, "operation": "CSS @import", "url": match.group(1),
                "evidence": {"file": file.path, "line": _line(content, match.start()), "detail": "@import"},
            })
    features = []
    for label, pattern in [
        ("CSS Grid", r"display\s*:\s*grid"), ("Flexbox", r"display\s*:\s*flex"),
        ("variáveis CSS", r"var\(--"), ("animações", r"animation\s*:"),
        ("transições", r"transition\s*:"), ("prefers-reduced-motion", r"prefers-reduced-motion"),
        ("dark mode", r"prefers-color-scheme\s*:\s*dark"),
    ]:
        if re.search(pattern, content, re.I):
            features.append(label)
    result["styles"].append({
        "path": file.path,
        "selectors": selectors[:120],
        "classes": classes[:160],
        "ids": ids[:80],
        "variables": variables[:100],
        "media_queries": media[:60],
        "keyframes": keyframes[:60],
        "imports": imports[:40],
        "features": features,
        "evidence": {"file": file.path, "line": 1, "detail": "folha de estilos"},
    })


def _imports(content: str) -> set[str]:
    found = set()
    patterns = [
        r"\bfrom\s+['\"]([^'\"]+)['\"]",
        r"\bimport\s*\(\s*['\"]([^'\"]+)['\"]\s*\)",
        r"\brequire\s*\(\s*['\"]([^'\"]+)['\"]\s*\)",
        r"^\s*import\s+['\"]([^'\"]+)['\"]",
    ]
    for pattern in patterns:
        found.update(re.findall(pattern, content, re.M))
    return found


def _package_root(module: str) -> str:
    if module.startswith("@"):
        return "/".join(module.split("/")[:2])
    return module.split("/")[0]


def _fields_from_block(block: str) -> list[dict[str, Any]]:
    fields = []
    for line in block.splitlines():
        match = re.match(
            r"\s*(?:readonly\s+)?([A-Za-z_$][\w$]*)(\?)?\s*:\s*([^;,\n]+)[;,]?\s*$",
            line,
        )
        if match:
            fields.append({
                "name": match.group(1), "type": _clean_text(match.group(3), 100),
                "required": not bool(match.group(2)),
            })
    return fields[:80]


def _extract_schemas(file: SourceFile, content: str, result: dict[str, Any], offset: int) -> None:
    for match in re.finditer(
        r"\b(?:export\s+)?(?:interface|type)\s+([A-Za-z_$][\w$]*)\s*(?:extends\s+[^{=]+)?(?:=\s*)?\{([^{}]*)\}",
        content,
        re.S,
    ):
        fields = _fields_from_block(match.group(2))
        if fields:
            result["schemas"].append({
                "name": match.group(1), "kind": "TypeScript", "fields": fields,
                "evidence": _evidence(file, file.content, offset + match.start(), "interface/type"),
            })
    for match in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*z\.object\s*\(\s*\{([^{}]*)\}",
        content,
        re.S,
    ):
        fields = []
        for field in re.finditer(r"([A-Za-z_$][\w$]*)\s*:\s*z\.([A-Za-z]+)([^\n,}]*)", match.group(2)):
            fields.append({
                "name": field.group(1), "type": field.group(2),
                "required": ".optional()" not in (field.group(3) or ""),
            })
        result["schemas"].append({
            "name": match.group(1), "kind": "Zod", "fields": fields,
            "evidence": _evidence(file, file.content, offset + match.start(), "z.object"),
        })
        result["frameworks"].add("Zod")
    for match in re.finditer(r"@Entity\s*(?:\(\s*['\"]([^'\"]+)['\"]\s*\))?\s*(?:export\s+)?class\s+(\w+)", content):
        columns = []
        tail = content[match.end():match.end() + 5000]
        for column in re.finditer(r"@(?:Column|PrimaryGeneratedColumn|PrimaryColumn)[^\n]*\n\s*([A-Za-z_$][\w$]*)\s*[?:]?\s*:\s*([^;\n]+)", tail):
            columns.append({"name": column.group(1), "type": _clean_text(column.group(2), 80)})
        result["tables"].append({
            "name": match.group(1) or match.group(2), "model": match.group(2), "columns": columns,
            "evidence": _evidence(file, file.content, offset + match.start(), "TypeORM @Entity"),
        })
        result["database_technologies"].add("TypeORM")
    for match in re.finditer(r"\b(?:new\s+)?(?:mongoose\.)?Schema\s*\(\s*\{([^{}]*)\}", content, re.S):
        columns = [
            {"name": item.group(1), "type": item.group(2)}
            for item in re.finditer(r"([A-Za-z_$][\w$]*)\s*:\s*(?:\{\s*type\s*:\s*)?([A-Za-z]+)", match.group(1))
        ]
        model_match = re.search(r"mongoose\.model\s*\(\s*['\"]([^'\"]+)['\"]", content)
        result["tables"].append({
            "name": model_match.group(1) if model_match else "MongooseSchema",
            "model": "Mongoose", "columns": columns,
            "evidence": _evidence(file, file.content, offset + match.start(), "Mongoose Schema"),
        })
        result["database_technologies"].add("Mongoose")


def _route_parameters(path: str) -> list[dict[str, Any]]:
    names = re.findall(r":([A-Za-z_$][\w$]*)|\{([^}]+)\}|\[([^\]]+)\]", path)
    result = []
    for groups in names:
        name = next((item for item in groups if item), "").strip(".")
        if name:
            result.append({"name": name, "type": "string", "required": True})
    return result


def _add_endpoint(
    file: SourceFile, content: str, offset: int, index: int, result: dict[str, Any],
    *, method: str, path: str, handler: str, framework: str,
) -> None:
    normalized = "/" + path.strip("/") if path.strip("/") else "/"
    normalized = re.sub(r":([A-Za-z_$][\w$]*)", r"{\1}", normalized)
    normalized = re.sub(r"\[(\.\.\.)?([^\]]+)\]", r"{\2}", normalized)
    result["endpoints"].append(Endpoint(
        method=method.upper(), path=normalized, handler=handler, framework=framework,
        parameters=_route_parameters(path),
        evidence=Evidence(file.path, _line(file.content, offset + index), framework),
    ))
    result["frameworks"].add(framework)


def _extract_routes(file: SourceFile, content: str, result: dict[str, Any], offset: int, imports: set[str]) -> None:
    roots = {_package_root(item) for item in imports}
    framework = ""
    if "express" in roots or re.search(r"\bexpress\s*\(", content):
        framework = "Express"
    elif "fastify" in roots or re.search(r"\bFastify\s*\(", content):
        framework = "Fastify"
    if framework:
        prefixes: dict[str, str] = {}
        for match in re.finditer(r"\b(?:app|server|fastify)\.use\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*([A-Za-z_$][\w$]*)", content):
            prefixes[match.group(2)] = match.group(1)
        route_re = re.compile(
            r"\b(app|router|server|fastify|api|routes)\.(get|post|put|patch|delete|head|options|all)\s*\(\s*['\"`]([^'\"`]+)['\"`]",
            re.I,
        )
        for match in route_re.finditer(content):
            owner, method, path = match.group(1), match.group(2).upper(), match.group(3)
            if not path.startswith("/"):
                continue
            prefix = prefixes.get(owner, "")
            full = "/" + "/".join(part.strip("/") for part in [prefix, path] if part.strip("/"))
            methods = ["GET", "POST", "PUT", "PATCH", "DELETE"] if method == "ALL" else [method]
            for item in methods:
                _add_endpoint(file, content, offset, match.start(), result, method=item, path=full, handler=f"{owner}.{method.lower()}", framework=framework)
        for match in re.finditer(r"\.route\s*\(\s*\{([^{}]*)\}\s*\)", content, re.S):
            method = (re.search(r"method\s*:\s*['\"](\w+)['\"]", match.group(1)) or [None, "GET"])[1]
            url = (re.search(r"(?:url|path)\s*:\s*['\"]([^'\"]+)['\"]", match.group(1)) or [None, ""])[1]
            if url:
                _add_endpoint(file, content, offset, match.start(), result, method=method, path=url, handler="route", framework=framework)

    controller = re.search(r"@Controller\s*\(\s*(?:['\"]([^'\"]*)['\"])?\s*\)", content)
    if controller or "@nestjs" in " ".join(imports):
        prefix = controller.group(1) if controller and controller.group(1) else ""
        for match in re.finditer(r"@(Get|Post|Put|Patch|Delete|Head|Options)\s*\(\s*(?:['\"]([^'\"]*)['\"])?\s*\)\s*(?:async\s+)?([A-Za-z_$][\w$]*)", content):
            path = "/" + "/".join(part.strip("/") for part in [prefix, match.group(2) or ""] if part.strip("/"))
            _add_endpoint(file, content, offset, match.start(), result, method=match.group(1), path=path or "/", handler=match.group(3), framework="NestJS")

    pure = PurePosixPath(file.path)
    if pure.name in {"route.ts", "route.js"} and "app" in pure.parts:
        parts = list(pure.parts)
        route_parts = parts[parts.index("app") + 1:-1]
        path = "/" + "/".join(route_parts)
        for match in re.finditer(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b", content):
            _add_endpoint(file, content, offset, match.start(), result, method=match.group(1), path=path, handler=match.group(1), framework="Next.js")
    if "pages" in pure.parts and "api" in pure.parts and pure.suffix.lower() in JS_EXTENSIONS | TS_EXTENSIONS:
        parts = list(pure.parts)
        api_parts = parts[parts.index("api"):-1] + [pure.stem]
        if api_parts[-1] == "index":
            api_parts.pop()
        path = "/" + "/".join(api_parts)
        _add_endpoint(file, content, offset, 0, result, method="GET", path=path, handler=pure.stem, framework="Next.js")


def _extract_components(file: SourceFile, content: str, result: dict[str, Any], offset: int) -> None:
    suffix = PurePosixPath(file.path).suffix.lower()
    if suffix in {".jsx", ".tsx"} or re.search(r"from\s+['\"]react['\"]", content):
        patterns = [
            r"export\s+(?:default\s+)?function\s+([A-Z][\w$]*)\s*\(",
            r"export\s+(?:default\s+)?const\s+([A-Z][\w$]*)\s*(?::[^=]+)?=\s*(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>",
            r"export\s+class\s+([A-Z][\w$]*)\s+extends\s+(?:React\.)?Component",
        ]
        for pattern in patterns:
            for match in re.finditer(pattern, content):
                result["components"].append({
                    "name": match.group(1), "kind": "React", "path": file.path,
                    "evidence": _evidence(file, file.content, offset + match.start(), "componente React"),
                })
                result["frameworks"].add("React")
    for match in re.finditer(r"@Component\s*\(\s*\{([^{}]*)\}\s*\)\s*(?:export\s+)?class\s+(\w+)", content, re.S):
        selector = (re.search(r"selector\s*:\s*['\"]([^'\"]+)['\"]", match.group(1)) or [None, ""])[1]
        template = (re.search(r"templateUrl\s*:\s*['\"]([^'\"]+)['\"]", match.group(1)) or [None, ""])[1]
        result["components"].append({
            "name": match.group(2), "kind": "Angular/Ionic", "selector": selector,
            "template": template, "path": file.path,
            "evidence": _evidence(file, file.content, offset + match.start(), "@Component"),
        })
        result["frameworks"].add("Angular")
    if suffix == ".vue":
        name = PurePosixPath(file.path).stem
        result["components"].append({
            "name": name, "kind": "Vue", "path": file.path,
            "evidence": {"file": file.path, "line": 1, "detail": "single-file component"},
        })
        result["frameworks"].add("Vue")


def _extract_script_text(
    file: SourceFile, content: str, result: dict[str, Any], *, offset: int = 0, inline: bool = False
) -> None:
    imports = _imports(content)
    result["imports"].update(imports)
    for module in imports:
        root = _package_root(module)
        if not module.startswith((".", "/")):
            result["dependencies"].add(root)
        if root in FRAMEWORK_PACKAGES:
            result["frameworks"].add(FRAMEWORK_PACKAGES[root])
    if re.search(r"from\s+['\"]react['\"]|require\(['\"]react['\"]\)", content):
        result["frameworks"].add("React")

    _extract_routes(file, content, result, offset, imports)
    _extract_schemas(file, content, result, offset)
    _extract_components(file, content, result, offset)

    for match in re.finditer(r"\bprocess\.env\.([A-Z][A-Z0-9_]*)|\bimport\.meta\.env\.([A-Z][A-Z0-9_]*)", content):
        result["environment_variables"].append({
            "name": match.group(1) or match.group(2),
            "evidence": _evidence(file, file.content, offset + match.start(), "variável de ambiente"),
        })

    call_patterns = [
        (r"\bfetch\s*\(\s*['\"`]([^'\"`]+)['\"`]([^)]{0,500})", "fetch"),
        (r"\b(?:axios|http|api|client)\.(get|post|put|patch|delete|request)\s*\(\s*['\"`]([^'\"`]+)['\"`]", "axios/http"),
    ]
    for pattern, client in call_patterns:
        for match in re.finditer(pattern, content, re.I | re.S):
            if client == "fetch":
                url, tail, method = match.group(1), match.group(2) or "", "GET"
                method_match = re.search(r"method\s*:\s*['\"](\w+)['\"]", tail, re.I)
                if method_match:
                    method = method_match.group(1).upper()
            else:
                method, url = match.group(1).upper(), match.group(2)
            if "${" in url:
                url = re.sub(r"\$\{[^}]+\}", "{param}", url)
            result["api_calls"].append({
                "method": method, "url": url, "client": client,
                "evidence": _evidence(file, file.content, offset + match.start(), client),
            })
            host = _host(url)
            if host:
                result["external_services"].append({
                    "service": host, "operation": f"{client} {method}", "url": url,
                    "evidence": _evidence(file, file.content, offset + match.start(), client),
                })

    auth_patterns = [
        (r"\bjwt\.(sign|verify|decode)\s*\(", "JWT"),
        (r"\bpassport\.(use|authenticate)\s*\(", "Passport"),
        (r"\bbcrypt\.(hash|compare)\s*\(", "bcrypt"),
        (r"@UseGuards\s*\(([^)]*)\)", "NestJS Guard"),
        (r"\b(?:authMiddleware|requireAuth|isAuthenticated|verifyToken)\b", "middleware de autenticação"),
        (r"Authorization\s*:\s*['\"`]\s*Bearer", "Bearer token"),
    ]
    for pattern, mechanism in auth_patterns:
        for match in re.finditer(pattern, content, re.I):
            detail = match.group(1) if match.groups() and match.group(1) else mechanism
            result["authentication"].append({
                "mechanism": mechanism, "detail": _clean_text(str(detail), 120),
                "evidence": _evidence(file, file.content, offset + match.start(), mechanism),
            })

    error_patterns = [
        (r"throw\s+new\s+(HttpException|BadRequestException|UnauthorizedException|ForbiddenException|NotFoundException|ConflictException)\s*\(([^)]*)\)", "exceção HTTP"),
        (r"\bres\.status\s*\(\s*(\d{3})\s*\)\s*\.(?:json|send)\s*\(", "resposta de erro"),
        (r"\bcatch\s*\(\s*([A-Za-z_$][\w$]*)?\s*\)", "tratamento de exceção"),
        (r"throw\s+new\s+Error\s*\(\s*['\"]([^'\"]*)['\"]", "Error"),
    ]
    for pattern, detail in error_patterns:
        for match in re.finditer(pattern, content):
            status = None
            kind = detail
            if match.groups():
                first = str(match.group(1) or "")
                if first.isdigit():
                    status = int(first)
                elif first:
                    kind = first
            if status is not None and status < 400:
                continue
            result["errors"].append({
                "kind": kind, "status_code": status, "detail": detail,
                "evidence": _evidence(file, file.content, offset + match.start(), detail),
            })

    for match in re.finditer(r"\b(localStorage|sessionStorage)\.(getItem|setItem|removeItem)\s*\(\s*['\"]([^'\"]+)['\"]", content):
        result["storage"].append({
            "storage": match.group(1), "operation": match.group(2), "key": match.group(3),
            "evidence": _evidence(file, file.content, offset + match.start(), match.group(1)),
        })
    for match in re.finditer(r"\.addEventListener\s*\(\s*['\"]([\w-]+)['\"]", content):
        result["interactions"].append({
            "event": match.group(1), "kind": "addEventListener",
            "evidence": _evidence(file, file.content, offset + match.start(), "evento DOM"),
        })
    for match in re.finditer(r"\b(?:document\.)?(querySelectorAll|querySelector|getElementById)\s*\(\s*['\"]([^'\"]+)['\"]", content):
        result["interactions"].append({
            "event": match.group(1), "selector": match.group(2), "kind": "seleção DOM",
            "evidence": _evidence(file, file.content, offset + match.start(), "DOM"),
        })

    for match in re.finditer(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*(?:API[_-]?KEY|SECRET|PASSWORD|TOKEN)[\w$]*)\s*=\s*['\"]([^'\"]{8,})['\"]",
        content,
        re.I,
    ):
        if match.group(2).lower() not in {"changeme", "example", "placeholder"}:
            result["warnings"].append(
                f"Possível segredo literal em {file.path}:{_line(file.content, offset + match.start())} ({match.group(1)}); valor omitido."
            )

    if re.search(r"\b(prisma|PrismaClient)\b", content):
        result["database_technologies"].add("Prisma")
    if re.search(r"\b(mongoose|MongoClient)\b", content):
        result["database_technologies"].add("MongoDB/Mongoose")
    if re.search(r"\b(sequelize|Sequelize)\b", content):
        result["database_technologies"].add("Sequelize")
    if re.search(r"\b(createConnection|createPool|mysql2|pg\.Pool|new Pool)\b", content):
        result["database_technologies"].add("SQL/driver de banco")


def _extract_package_json(file: SourceFile, result: dict[str, Any]) -> None:
    try:
        data = json.loads(file.content)
    except json.JSONDecodeError:
        result["warnings"].append(f"package.json inválido ou parcial: {file.path}.")
        return
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        values = data.get(section) or {}
        if isinstance(values, dict):
            for package in values:
                result["dependencies"].add(package)
                if package in FRAMEWORK_PACKAGES:
                    result["frameworks"].add(FRAMEWORK_PACKAGES[package])
    scripts = data.get("scripts") or {}
    if isinstance(scripts, dict) and scripts:
        result["interactions"].append({
            "event": "scripts npm", "kind": "package.json",
            "selector": ", ".join(sorted(scripts)[:20]),
            "evidence": {"file": file.path, "line": 1, "detail": "scripts"},
        })


def _extract_prisma(file: SourceFile, result: dict[str, Any]) -> None:
    result["frameworks"].add("Prisma")
    result["database_technologies"].add("Prisma")
    for match in re.finditer(r"\bmodel\s+(\w+)\s*\{([^{}]*)\}", file.content, re.S):
        columns = []
        for line in match.group(2).splitlines():
            field = re.match(r"\s*([A-Za-z_]\w*)\s+([A-Za-z][\w\[\]?]*)", line)
            if field and not line.strip().startswith("@@"):
                columns.append({"name": field.group(1), "type": field.group(2)})
        result["tables"].append({
            "name": match.group(1), "model": "Prisma", "columns": columns,
            "evidence": _evidence(file, file.content, match.start(), "model Prisma"),
        })


def extract_web_file(file: SourceFile) -> dict[str, Any]:
    result = _empty_result()
    suffix = PurePosixPath(file.path).suffix.lower()
    name = PurePosixPath(file.path).name
    if suffix in HTML_EXTENSIONS:
        _extract_html(file, result)
    elif suffix in CSS_EXTENSIONS:
        _extract_css(file, result)
    elif suffix in JS_EXTENSIONS | TS_EXTENSIONS:
        _extract_script_text(file, file.content, result)
    elif suffix == ".vue":
        _extract_html(file, result)
        for match in re.finditer(r"<script\b[^>]*>(.*?)</script>", file.content, re.I | re.S):
            _extract_script_text(file, match.group(1), result, offset=match.start(1), inline=True)
        for match in re.finditer(r"<style\b[^>]*>(.*?)</style>", file.content, re.I | re.S):
            _extract_css(SourceFile(file.path, match.group(1)), result)
        _extract_components(file, file.content, result, 0)
    elif suffix == ".prisma":
        _extract_prisma(file, result)
    elif name == "package.json":
        _extract_package_json(file, result)
    elif name in WEB_CONFIG_NAMES:
        result["imports"].update(_imports(file.content))
        for token, framework in [
            ("vite", "Vite"), ("next", "Next.js"), ("angular", "Angular"),
            ("tailwind", "Tailwind CSS"), ("nuxt", "Nuxt"), ("svelte", "Svelte"),
        ]:
            if token in file.content.lower() or token in name.lower():
                result["frameworks"].add(framework)
    return result
