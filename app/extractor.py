"""Extração determinística de evidências de projetos Python, web, Java e C#.

O extrator não executa o código analisado. Python é lido com AST; HTML, CSS,
JavaScript, TypeScript, Java e C# usam parsers e regras auditáveis. Cada fato importante
carrega arquivo e linha para que a documentação possa ser conferida.
"""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath
from typing import Any, Iterable
from urllib.parse import urlparse

from .enterprise_extractor import extract_enterprise_file, is_enterprise_relevant
from .web_extractor import FRAMEWORK_PACKAGES, extract_web_file, is_web_relevant, language_for_path


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
SKIP_PARTS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build",
    "site-packages", ".tox", ".mypy_cache", ".pytest_cache", ".next", ".nuxt",
    ".angular", "coverage", "out", "target", "bin", "obj", ".gradle",
}
CONFIG_NAMES = {
    "requirements.txt", "pyproject.toml", "Pipfile", "Dockerfile",
    "docker-compose.yml", "docker-compose.yaml", ".env.example", "README.md",
    "package.json", "tsconfig.json", "jsconfig.json", "vite.config.js",
    "vite.config.ts", "next.config.js", "next.config.mjs", "next.config.ts",
    "angular.json", "svelte.config.js", "nuxt.config.ts",
    "tailwind.config.js", "tailwind.config.ts", "pom.xml", "build.gradle",
    "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
    "gradle.properties", "appsettings.json", "appsettings.Development.json",
    "application.properties", "application.yml", "application.yaml",
}
SECRET_NAME = re.compile(
    r"(api[_-]?key|secret|password|passwd|token|private[_-]?key)", re.I
)
CREATE_TABLE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`]?([\w.-]+)", re.I
)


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


@dataclass
class Analysis:
    source: dict[str, Any]
    files_analyzed: int
    python_files: int
    frameworks: list[str]
    dependencies: list[str]
    endpoints: list[Endpoint]
    schemas: list[dict[str, Any]]
    database: dict[str, Any]
    authentication: list[dict[str, Any]]
    external_services: list[dict[str, Any]]
    environment_variables: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    layers: list[dict[str, Any]]
    warnings: list[str]
    confidence: dict[str, Any]
    languages: dict[str, int] = field(default_factory=dict)
    web: dict[str, Any] = field(default_factory=dict)
    code: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _name(node: ast.AST | None) -> str:
    if node is None:
        return ""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Subscript):
        return f"{_name(node.value)}[{_name(node.slice)}]"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return f"{_name(node.left)} | {_name(node.right)}"
    if isinstance(node, ast.Constant):
        return repr(node.value)
    try:
        return ast.unparse(node)
    except Exception:
        return type(node).__name__


def _literal(node: ast.AST | None) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [_literal(item) for item in node.elts]
    if isinstance(node, ast.Dict):
        return {
            _literal(key): _literal(value)
            for key, value in zip(node.keys, node.values)
            if key is not None
        }
    return None


def _call_name(node: ast.Call) -> str:
    return _name(node.func)


def _keyword(node: ast.Call, name: str) -> ast.AST | None:
    return next((item.value for item in node.keywords if item.arg == name), None)


def _join_paths(prefix: str, path: str) -> str:
    prefix = (prefix or "").strip()
    path = (path or "").strip()
    if not prefix:
        return path or "/"
    if not path or path == "/":
        return "/" + prefix.strip("/")
    return "/" + prefix.strip("/") + "/" + path.strip("/")


def _is_relevant(path: str) -> bool:
    parts = set(PurePosixPath(path).parts)
    if parts & SKIP_PARTS:
        return False
    name = PurePosixPath(path).name
    if name.endswith((".min.js", ".min.css", ".map")):
        return False
    return (
        path.endswith(".py")
        or is_web_relevant(path)
        or is_enterprise_relevant(path)
        or name in CONFIG_NAMES
        or name.startswith("requirements")
    )


def _dependencies(files: Iterable[SourceFile]) -> list[str]:
    found: set[str] = set()
    for file in files:
        name = PurePosixPath(file.path).name
        if name.startswith("requirements") and name.endswith(".txt"):
            for line in file.content.splitlines():
                line = line.strip()
                if not line or line.startswith(("#", "-")):
                    continue
                package = re.split(r"[<>=!~;\[]", line, maxsplit=1)[0].strip()
                if package:
                    found.add(package)
        elif name == "pyproject.toml":
            for match in re.finditer(r'"([A-Za-z0-9_.-]+)(?:\[[^]]+\])?(?:[<>=!~ ][^"]*)?"', file.content):
                package = match.group(1)
                if package not in {"dependencies", "requires-python"}:
                    found.add(package)
    return sorted(found, key=str.lower)


def _layer_for(path: str, imports: set[str], text: str) -> list[str]:
    pure = PurePosixPath(path)
    parts = {part.lower() for part in pure.parts}
    stem = pure.stem.lower()
    suffix = pure.suffix.lower()
    names = parts | {stem}
    lower_text = text.lower()
    import_roots = {item.split("/")[0].lower() for item in imports}
    if pure.name == "README.md":
        return ["Configuração"]
    checks = [
        ("API e rotas", bool(names & {"routes", "router", "routers", "api", "controllers", "controller"}) or bool(imports & {"fastapi", "flask"}) or bool(import_roots & {"express", "fastify", "@nestjs"}) or "@controller" in lower_text or "@restcontroller" in lower_text or "[apicontroller]" in lower_text or "controllerbase" in lower_text or "mapget" in lower_text or "mappost" in lower_text or (stem == "main" and suffix == ".py")),
        ("Serviços e regras de negócio", bool(names & {"service", "services", "usecase", "usecases", "domain", "business", "assistant", "retrieval", "knowledge", "embeddings", "uploads"}) or stem.endswith("service") or "@service" in lower_text),
        ("Persistência e banco de dados", bool(names & {"database", "repository", "repositories", "models", "model", "entities", "entity", "storage", "db", "prisma"}) or bool(imports & {"sqlalchemy", "sqlite3", "psycopg", "pymongo", "redis"}) or bool(import_roots & {"typeorm", "mongoose", "sequelize", "@prisma", "prisma"}) or stem.endswith("repository") or stem.endswith("dbcontext") or "@entity" in lower_text or "dbcontext" in lower_text or "jparepository" in lower_text),
        ("Autenticação e autorização", bool(names & {"auth", "security", "permission", "permissions", "guard", "guards"}) or bool(imports & {"jwt", "passlib", "bcrypt"}) or bool(import_roots & {"passport", "jsonwebtoken", "bcrypt"}) or "@useguards" in lower_text or "@preauthorize" in lower_text or "[authorize" in lower_text or "securityfilterchain" in lower_text),
        ("Integrações externas", bool(names & {"client", "clients", "integration", "integrations", "external", "gateway", "microsoft_learn"}) or bool(imports & {"requests", "httpx", "aiohttp"}) or "axios" in import_roots or "feignclient" in lower_text or "resttemplate" in lower_text or "webclient" in lower_text or "httpclient" in lower_text),
        ("Modelos e schemas", bool(names & {"schema", "schemas", "dto", "dtos", "models", "model", "types", "interfaces"}) or "BaseModel" in text or "z.object" in text or suffix == ".prisma" or stem.endswith(("dto", "request", "response"))),
        ("Interface do usuário", suffix in {".html", ".htm", ".css", ".scss", ".sass", ".less", ".jsx", ".tsx", ".vue"} or bool(names & {"streamlit_app", "ui", "frontend", "templates", "components", "component", "pages", "page", "views", "view"}) or "streamlit" in imports or bool(import_roots & {"react", "vue", "@angular", "@ionic", "svelte"}) or bool(re.search(r"\b(document|window|localStorage|sessionStorage)\b", text))),
        ("Testes", "tests" in parts or "test" in parts or stem.startswith("test_") or stem.endswith((".spec", ".test", "test", "tests"))),
        ("Configuração", pure.name in CONFIG_NAMES or suffix == ".csproj" or "config" in names),
    ]
    layers = [label for label, matched in checks if matched]
    return layers or ["Utilitários e suporte"]


class _PythonExtractor(ast.NodeVisitor):
    def __init__(self, file: SourceFile) -> None:
        self.file = file
        self.imports: set[str] = set()
        self.import_aliases: dict[str, str] = {}
        self.router_prefixes: dict[str, str] = {}
        self.include_prefixes: dict[str, str] = {}
        self.endpoints: list[Endpoint] = []
        self.schemas: list[dict[str, Any]] = []
        self.tables: list[dict[str, Any]] = []
        self.authentication: list[dict[str, Any]] = []
        self.external: list[dict[str, Any]] = []
        self.env_vars: list[dict[str, Any]] = []
        self.errors: list[dict[str, Any]] = []
        self.frameworks: set[str] = set()
        self.database_technologies: set[str] = set()
        self.secret_warnings: list[str] = []
        self.url_literals = re.findall(r"https?://[^\s\"'<>)]+", file.content)

    def evidence(self, node: ast.AST, detail: str = "") -> Evidence:
        return Evidence(self.file.path, getattr(node, "lineno", 1), detail)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            self.imports.add(root)
            self.import_aliases[alias.asname or root] = alias.name
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            root = node.module.split(".")[0]
            self.imports.add(root)
            for alias in node.names:
                self.import_aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        if isinstance(node.value, ast.Call):
            call = _call_name(node.value)
            short = call.rsplit(".", 1)[-1]
            if short in {"APIRouter", "Blueprint"}:
                prefix_node = _keyword(node.value, "prefix") or _keyword(node.value, "url_prefix")
                prefix = _literal(prefix_node) or ""
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.router_prefixes[target.id] = str(prefix)
            if short in {"FastAPI", "Flask"}:
                self.frameworks.add(short)
            if short in {"OAuth2PasswordBearer", "OAuth2PasswordRequestForm", "HTTPBearer", "HTTPBasic", "APIKeyHeader", "APIKeyQuery"}:
                self.authentication.append({
                    "mechanism": short,
                    "detail": "Esquema de segurança declarado no código",
                    "evidence": asdict(self.evidence(node, short)),
                })
        for target in node.targets:
            if isinstance(target, ast.Name) and SECRET_NAME.search(target.id):
                value = _literal(node.value)
                if isinstance(value, str) and len(value) >= 8 and value.lower() not in {"changeme", "example", "placeholder"}:
                    self.secret_warnings.append(
                        f"Possível segredo literal em {self.file.path}:{node.lineno} ({target.id}); valor omitido."
                    )
        self.generic_visit(node)

    def _parameters(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[dict[str, Any]]:
        parameters: list[dict[str, Any]] = []
        args = list(node.args.posonlyargs) + list(node.args.args)
        defaults = [None] * (len(args) - len(node.args.defaults)) + list(node.args.defaults)
        for arg, default in zip(args, defaults):
            if arg.arg in {"self", "cls"}:
                continue
            parameters.append({
                "name": arg.arg,
                "type": _name(arg.annotation) or "não identificado",
                "required": default is None,
                "default": _literal(default),
            })
        for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
            parameters.append({
                "name": arg.arg,
                "type": _name(arg.annotation) or "não identificado",
                "required": default is None,
                "default": _literal(default),
            })
        return parameters

    def _route_from_decorator(
        self, decorator: ast.AST, node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> Endpoint | None:
        if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
            return None
        owner = _name(decorator.func.value)
        action = decorator.func.attr.lower()
        methods: list[str] = []
        if action in HTTP_METHODS:
            methods = [action.upper()]
        elif action == "route":
            raw_methods = _literal(_keyword(decorator, "methods")) or ["GET"]
            methods = [str(item).upper() for item in raw_methods]
        else:
            return None
        if not decorator.args:
            return None
        raw_path = _literal(decorator.args[0])
        if not isinstance(raw_path, str):
            return None
        prefix = self.include_prefixes.get(owner, self.router_prefixes.get(owner, ""))
        framework = "Flask" if action == "route" or "flask" in self.imports else "FastAPI"
        self.frameworks.add(framework)
        status = _literal(_keyword(decorator, "status_code"))
        response_model = _name(_keyword(decorator, "response_model"))
        if not response_model and node.returns:
            response_model = _name(node.returns)
        dependencies_node = _keyword(decorator, "dependencies")
        dependencies = []
        if isinstance(dependencies_node, (ast.List, ast.Tuple)):
            dependencies = [_name(item) for item in dependencies_node.elts]
        tags = _literal(_keyword(decorator, "tags")) or []
        summary = _literal(_keyword(decorator, "summary")) or ""
        docstring = ast.get_docstring(node) or ""
        # Uma rota gera um Endpoint por método; o chamador expande a lista.
        return Endpoint(
            method=",".join(methods),
            path=_join_paths(str(prefix), raw_path),
            handler=node.name,
            framework=framework,
            summary=str(summary or (docstring.splitlines()[0] if docstring else "")),
            status_code=int(status) if isinstance(status, int) else None,
            parameters=self._parameters(node),
            response_model=response_model,
            dependencies=dependencies,
            tags=[str(tag) for tag in tags] if isinstance(tags, list) else [],
            evidence=self.evidence(decorator, f"{owner}.{action}"),
        )

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for decorator in node.decorator_list:
            endpoint = self._route_from_decorator(decorator, node)
            if endpoint:
                for method in endpoint.method.split(","):
                    clone = Endpoint(**{**asdict(endpoint), "method": method, "evidence": endpoint.evidence})
                    self.endpoints.append(clone)
            decorator_name = _name(decorator.func if isinstance(decorator, ast.Call) else decorator)
            if any(token in decorator_name.lower() for token in ("login_required", "requires_auth", "permission_required", "jwt_required")):
                self.authentication.append({
                    "mechanism": decorator_name,
                    "detail": f"Proteção aplicada ao handler {node.name}",
                    "evidence": asdict(self.evidence(decorator, decorator_name)),
                })
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        bases = [_name(base) for base in node.bases]
        fields: list[dict[str, Any]] = []
        columns: list[dict[str, Any]] = []
        table_name = ""
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                fields.append({
                    "name": item.target.id,
                    "type": _name(item.annotation) or "não identificado",
                    "required": item.value is None,
                    "default": _literal(item.value),
                })
            elif isinstance(item, ast.Assign):
                for target in item.targets:
                    if not isinstance(target, ast.Name):
                        continue
                    if target.id == "__tablename__":
                        table_name = str(_literal(item.value) or "")
                    if isinstance(item.value, ast.Call) and _call_name(item.value).rsplit(".", 1)[-1] in {"Column", "mapped_column"}:
                        column_type = _name(item.value.args[0]) if item.value.args else "não identificado"
                        columns.append({"name": target.id, "type": column_type})
        if any(base.rsplit(".", 1)[-1] in {"BaseModel", "RootModel"} for base in bases):
            self.schemas.append({
                "name": node.name,
                "kind": "Pydantic",
                "fields": fields,
                "evidence": asdict(self.evidence(node, "BaseModel")),
            })
        elif any(base.rsplit(".", 1)[-1] in {"Base", "Model", "DeclarativeBase"} for base in bases) or table_name or columns:
            self.tables.append({
                "name": table_name or node.name,
                "model": node.name,
                "columns": columns or fields,
                "evidence": asdict(self.evidence(node, "modelo ORM")),
            })
            self.database_technologies.add("SQLAlchemy/ORM")
        elif any("dataclass" in _name(decorator) for decorator in node.decorator_list):
            self.schemas.append({
                "name": node.name,
                "kind": "dataclass",
                "fields": fields,
                "evidence": asdict(self.evidence(node, "dataclass")),
            })
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        call = _call_name(node)
        short = call.rsplit(".", 1)[-1]
        root = call.split(".")[0]

        if short == "include_router" and node.args:
            router = _name(node.args[0])
            prefix = _literal(_keyword(node, "prefix")) or ""
            if router and router not in self.include_prefixes:
                self.include_prefixes[router] = _join_paths(str(prefix), self.router_prefixes.get(router, ""))
        if short in {"getenv", "environ"} or call in {"os.getenv", "os.environ.get"}:
            if node.args:
                variable = _literal(node.args[0])
                if isinstance(variable, str):
                    self.env_vars.append({
                        "name": variable,
                        "evidence": asdict(self.evidence(node, call)),
                    })
        if isinstance(node.func, ast.Subscript) and _name(node.func.value) == "os.environ":
            variable = _literal(node.func.slice)
            if isinstance(variable, str):
                self.env_vars.append({
                    "name": variable,
                    "evidence": asdict(self.evidence(node, "os.environ")),
                })

        external_roots = {"requests", "httpx", "aiohttp", "urllib"}
        if root in external_roots or short == "urlopen":
            url = _literal(node.args[0]) if node.args else None
            host = urlparse(url).netloc if isinstance(url, str) else ""
            if not host:
                for candidate in self.url_literals:
                    candidate_host = urlparse(candidate).netloc
                    if candidate_host and candidate_host not in {"github.com", "www.github.com"}:
                        host = candidate_host
                        url = candidate
                        break
            self.external.append({
                "service": host or root,
                "operation": call,
                "url": url if isinstance(url, str) and not SECRET_NAME.search(url) else "",
                "evidence": asdict(self.evidence(node, call)),
            })
        if short in {"create_engine", "connect", "MongoClient", "Redis", "from_url"}:
            technology = {
                "create_engine": "SQLAlchemy",
                "connect": "SQLite/driver de banco",
                "MongoClient": "MongoDB",
                "Redis": "Redis",
                "from_url": "Redis/cliente externo",
            }[short]
            self.database_technologies.add(technology)
        if short in {"HTTPException", "abort"}:
            status = _literal(_keyword(node, "status_code"))
            if status is None and node.args:
                status = _literal(node.args[0])
            detail = _literal(_keyword(node, "detail"))
            self.errors.append({
                "kind": short,
                "status_code": int(status) if isinstance(status, int) else None,
                "detail": str(detail or ""),
                "evidence": asdict(self.evidence(node, short)),
            })
        if short in {"Depends", "Security"} and node.args:
            dependency = _name(node.args[0])
            if any(token in dependency.lower() for token in ("auth", "user", "token", "permission", "security")):
                self.authentication.append({
                    "mechanism": dependency,
                    "detail": f"Dependência de segurança via {short}",
                    "evidence": asdict(self.evidence(node, dependency)),
                })
        if short in {"decode", "encode"} and root in {"jwt", "jose"}:
            self.authentication.append({
                "mechanism": "JWT",
                "detail": f"Operação {call}",
                "evidence": asdict(self.evidence(node, call)),
            })
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        if isinstance(node.exc, ast.Call):
            name = _call_name(node.exc)
            if name.rsplit(".", 1)[-1] not in {"HTTPException", "abort"}:
                self.errors.append({
                    "kind": name,
                    "status_code": None,
                    "detail": "Exceção levantada explicitamente",
                    "evidence": asdict(self.evidence(node, name)),
                })
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self.errors.append({
            "kind": _name(node.type) or "Exception",
            "status_code": None,
            "detail": "Tratamento de exceção",
            "evidence": asdict(self.evidence(node, "except")),
        })
        self.generic_visit(node)


def _unique(items: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    result: list[dict[str, Any]] = []
    for item in items:
        marker = tuple(item.get(key) for key in keys)
        if marker not in seen:
            seen.add(marker)
            result.append(item)
    return result


def analyze_files(files: Iterable[SourceFile], source: dict[str, Any]) -> Analysis:
    selected = [file for file in files if _is_relevant(file.path)]
    warnings: list[str] = []
    endpoints: list[Endpoint] = []
    schemas: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    authentication: list[dict[str, Any]] = []
    external: list[dict[str, Any]] = []
    env_vars: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    frameworks: set[str] = set()
    database_technologies: set[str] = set()
    layer_files: dict[str, list[str]] = defaultdict(list)
    python_files = 0
    parsed_files = 0
    languages = Counter(language_for_path(file.path) for file in selected)
    web: dict[str, list[dict[str, Any]]] = {
        "pages": [], "styles": [], "components": [], "api_calls": [],
        "interactions": [], "storage": [],
    }
    web_dependencies: set[str] = set()
    enterprise_dependencies: set[str] = set()
    code: dict[str, list[dict[str, Any]]] = {"classes": []}

    for file in selected:
        if not file.path.endswith(".py"):
            if is_enterprise_relevant(file.path):
                enterprise_result = extract_enterprise_file(file)
                endpoints.extend(enterprise_result["endpoints"])
                schemas.extend(enterprise_result["schemas"])
                tables.extend(enterprise_result["tables"])
                authentication.extend(enterprise_result["authentication"])
                external.extend(enterprise_result["external_services"])
                env_vars.extend(enterprise_result["environment_variables"])
                errors.extend(enterprise_result["errors"])
                frameworks.update(enterprise_result["frameworks"])
                database_technologies.update(enterprise_result["database_technologies"])
                enterprise_dependencies.update(enterprise_result["dependencies"])
                warnings.extend(enterprise_result["warnings"])
                code["classes"].extend(enterprise_result["classes"])
                for match in CREATE_TABLE.finditer(file.content):
                    tables.append({
                        "name": match.group(1), "model": "SQL", "columns": [],
                        "evidence": {
                            "file": file.path,
                            "line": file.content[:match.start()].count("\n") + 1,
                            "detail": "CREATE TABLE",
                        },
                    })
                    database_technologies.add("SQL")
                for layer in _layer_for(file.path, enterprise_result["imports"], file.content):
                    layer_files[layer].append(file.path)
                continue
            web_result = extract_web_file(file)
            endpoints.extend(web_result["endpoints"])
            schemas.extend(web_result["schemas"])
            tables.extend(web_result["tables"])
            authentication.extend(web_result["authentication"])
            external.extend(web_result["external_services"])
            env_vars.extend(web_result["environment_variables"])
            errors.extend(web_result["errors"])
            frameworks.update(web_result["frameworks"])
            database_technologies.update(web_result["database_technologies"])
            web_dependencies.update(web_result["dependencies"])
            warnings.extend(web_result["warnings"])
            for key in web:
                web[key].extend(web_result[key])
            for match in CREATE_TABLE.finditer(file.content):
                tables.append({
                    "name": match.group(1), "model": "SQL", "columns": [],
                    "evidence": {
                        "file": file.path,
                        "line": file.content[:match.start()].count("\n") + 1,
                        "detail": "CREATE TABLE",
                    },
                })
                database_technologies.add("SQL")
            for layer in _layer_for(file.path, web_result["imports"], file.content):
                layer_files[layer].append(file.path)
            continue
        python_files += 1
        try:
            tree = ast.parse(file.content)
        except SyntaxError as exc:
            warnings.append(f"Não foi possível analisar {file.path}: sintaxe inválida na linha {exc.lineno}.")
            continue
        parsed_files += 1
        extractor = _PythonExtractor(file)
        # Primeira passagem: prefixos de routers incluídos podem aparecer depois
        # das rotas no arquivo; coletá-los antes evita paths incompletos.
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                short = _call_name(node.value).rsplit(".", 1)[-1]
                if short in {"APIRouter", "Blueprint"}:
                    prefix_node = _keyword(node.value, "prefix") or _keyword(node.value, "url_prefix")
                    prefix = _literal(prefix_node) or ""
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            extractor.router_prefixes[target.id] = str(prefix)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node).rsplit(".", 1)[-1] == "include_router" and node.args:
                router = _name(node.args[0])
                prefix = _literal(_keyword(node, "prefix")) or ""
                if router:
                    extractor.include_prefixes[router] = _join_paths(str(prefix), extractor.router_prefixes.get(router, ""))
        extractor.visit(tree)
        endpoints.extend(extractor.endpoints)
        schemas.extend(extractor.schemas)
        tables.extend(extractor.tables)
        authentication.extend(extractor.authentication)
        external.extend(extractor.external)
        env_vars.extend(extractor.env_vars)
        errors.extend(extractor.errors)
        frameworks.update(extractor.frameworks)
        database_technologies.update(extractor.database_technologies)
        warnings.extend(extractor.secret_warnings)
        for match in CREATE_TABLE.finditer(file.content):
            line = file.content[:match.start()].count("\n") + 1
            columns = []
            opening = file.content.find("(", match.end())
            if opening >= 0:
                depth = 0
                closing = opening
                for index in range(opening, len(file.content)):
                    if file.content[index] == "(":
                        depth += 1
                    elif file.content[index] == ")":
                        depth -= 1
                        if depth == 0:
                            closing = index
                            break
                body = file.content[opening + 1:closing]
                for definition in body.split(","):
                    tokens = definition.strip().split()
                    if len(tokens) >= 2 and tokens[0].upper() not in {"PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT"}:
                        columns.append({"name": tokens[0].strip('"`[]'), "type": tokens[1]})
            tables.append({
                "name": match.group(1),
                "model": "SQL",
                "columns": columns,
                "evidence": {"file": file.path, "line": line, "detail": "CREATE TABLE"},
            })
            database_technologies.add("SQL")
        for layer in _layer_for(file.path, extractor.imports, file.content):
            layer_files[layer].append(file.path)

    dependencies = sorted(set(_dependencies(selected)) | web_dependencies | enterprise_dependencies, key=str.lower)
    dependency_lower = {item.lower() for item in dependencies}
    for package, framework in FRAMEWORK_PACKAGES.items():
        if package.lower() in dependency_lower:
            frameworks.add(framework)
    if "fastapi" in dependency_lower:
        frameworks.add("FastAPI")
    if "flask" in dependency_lower:
        frameworks.add("Flask")
    if "sqlalchemy" in dependency_lower:
        database_technologies.add("SQLAlchemy")
    if "pymongo" in dependency_lower:
        database_technologies.add("MongoDB")
    if "redis" in dependency_lower:
        database_technologies.add("Redis")

    endpoints = sorted(
        {(item.method, item.path, item.handler): item for item in endpoints}.values(),
        key=lambda item: (item.path, item.method),
    )
    schemas = _unique(schemas, ("name", "kind"))
    tables = _unique(tables, ("name", "model"))
    authentication = _unique(authentication, ("mechanism", "detail"))
    external = _unique(external, ("service", "operation", "url"))
    env_vars = _unique(env_vars, ("name",))
    errors = _unique(errors, ("kind", "status_code", "detail"))
    web["pages"] = _unique(web["pages"], ("path",))
    web["styles"] = _unique(web["styles"], ("path",))
    web["components"] = _unique(web["components"], ("name", "kind", "path"))
    web["api_calls"] = _unique(web["api_calls"], ("method", "url", "client"))
    web["interactions"] = _unique(web["interactions"], ("kind", "event", "selector"))
    web["storage"] = _unique(web["storage"], ("storage", "operation", "key"))
    code["classes"] = _unique(code["classes"], ("name", "language", "kind"))
    layers = [
        {"name": name, "files": sorted(set(paths)), "file_count": len(set(paths))}
        for name, paths in sorted(layer_files.items())
    ]
    if not endpoints:
        if web["pages"] or web["components"] or web["api_calls"]:
            warnings.append("Nenhum endpoint de backend foi identificado; a interface e as chamadas do cliente foram documentadas.")
        else:
            warnings.append("Nenhum endpoint de backend foi identificado nos arquivos analisados.")
    if python_files and parsed_files < python_files:
        warnings.append("A análise é parcial porque alguns arquivos Python não puderam ser interpretados.")

    return Analysis(
        source=source,
        files_analyzed=len(selected),
        python_files=python_files,
        frameworks=sorted(frameworks),
        dependencies=dependencies,
        endpoints=endpoints,
        schemas=schemas,
        database={
            "technologies": sorted(database_technologies),
            "tables": tables,
        },
        authentication=authentication,
        external_services=external,
        environment_variables=env_vars,
        errors=errors,
        layers=layers,
        warnings=warnings,
        confidence={
            "endpoints": "alta" if endpoints else "não identificado",
            "schemas_e_modelos": "alta" if schemas or tables else "não identificado",
            "interface_web": "alta" if web["pages"] or web["styles"] or web["components"] else "não identificado",
            "codigo_java_csharp": "alta" if code["classes"] else "não identificado",
            "camadas": "média",
            "arquivos_python_interpretados": f"{parsed_files}/{python_files}",
        },
        languages=dict(sorted(languages.items())),
        web=web,
        code=code,
    )
