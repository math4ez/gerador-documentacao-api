"""Extração estática de Java/Spring e C#/ASP.NET.

O módulo não compila nem executa o código analisado. Ele usa regras
auditáveis sobre anotações, atributos, assinaturas, tipos e arquivos de
build, sempre registrando evidência de arquivo e linha.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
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


JAVA_EXTENSIONS = {".java"}
CSHARP_EXTENSIONS = {".cs"}
ENTERPRISE_CONFIG_NAMES = {
    "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle",
    "settings.gradle.kts", "gradle.properties", "appsettings.json",
    "appsettings.Development.json", "application.properties",
    "application.yml", "application.yaml",
}
SECRET_NAME = re.compile(r"(api[_-]?key|secret|password|passwd|token|private[_-]?key)", re.I)
URL_LITERAL = re.compile(r"https?://[^\s\"'<>)]+")
HTTP_STATUS = {
    "OK": 200, "CREATED": 201, "ACCEPTED": 202, "NO_CONTENT": 204,
    "BAD_REQUEST": 400, "UNAUTHORIZED": 401, "FORBIDDEN": 403,
    "NOT_FOUND": 404, "CONFLICT": 409, "UNPROCESSABLE_ENTITY": 422,
    "INTERNAL_SERVER_ERROR": 500,
}


def is_enterprise_relevant(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        pure.suffix.lower() in JAVA_EXTENSIONS | CSHARP_EXTENSIONS
        or pure.name in ENTERPRISE_CONFIG_NAMES
        or pure.suffix.lower() == ".csproj"
    )


def _line(content: str, index: int) -> int:
    return content.count("\n", 0, max(0, index)) + 1


def _evidence(file: SourceFile, index: int, detail: str = "") -> dict[str, Any]:
    return asdict(Evidence(file.path, _line(file.content, index), detail))


def _empty_result() -> dict[str, Any]:
    return {
        "endpoints": [], "schemas": [], "tables": [], "authentication": [],
        "external_services": [], "environment_variables": [], "errors": [],
        "frameworks": set(), "database_technologies": set(), "dependencies": set(),
        "imports": set(), "classes": [], "warnings": [],
    }


def _mask_comments(content: str) -> str:
    """Remove comentários preservando tamanho, linhas e strings."""
    chars = list(content)
    i = 0
    state = "code"
    quote = ""
    while i < len(content):
        char = content[i]
        nxt = content[i + 1] if i + 1 < len(content) else ""
        if state == "code":
            if char in {'"', "'"}:
                state, quote = "string", char
            elif char == "/" and nxt == "/":
                state = "line_comment"
                chars[i] = chars[i + 1] = " "
                i += 1
            elif char == "/" and nxt == "*":
                state = "block_comment"
                chars[i] = chars[i + 1] = " "
                i += 1
        elif state == "string":
            if char == "\\":
                i += 1
            elif char == quote:
                state = "code"
        elif state == "line_comment":
            if char == "\n":
                state = "code"
            else:
                chars[i] = " "
        elif state == "block_comment":
            if char == "*" and nxt == "/":
                chars[i] = chars[i + 1] = " "
                i += 1
                state = "code"
            elif char != "\n":
                chars[i] = " "
        i += 1
    return "".join(chars)


def _balanced(content: str, opening: int, left: str = "(", right: str = ")") -> tuple[str, int]:
    if opening < 0 or opening >= len(content) or content[opening] != left:
        return "", opening
    depth = 0
    quote = ""
    escaped = False
    for index in range(opening, len(content)):
        char = content[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
        elif char == left:
            depth += 1
        elif char == right:
            depth -= 1
            if depth == 0:
                return content[opening + 1:index], index
    return content[opening + 1:], len(content) - 1


def _split_top_level(value: str) -> list[str]:
    parts: list[str] = []
    start = 0
    depth = {"(": 0, "[": 0, "{": 0, "<": 0}
    pairs = {")": "(", "]": "[", "}": "{", ">": "<"}
    quote = ""
    escaped = False
    for index, char in enumerate(value):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {'"', "'"}:
            quote = char
        elif char in depth:
            depth[char] += 1
        elif char in pairs:
            depth[pairs[char]] = max(0, depth[pairs[char]] - 1)
        elif char == "," and not any(depth.values()):
            parts.append(value[start:index].strip())
            start = index + 1
    tail = value[start:].strip()
    if tail:
        parts.append(tail)
    return [part for part in parts if part]


def _first_string(value: str) -> str:
    match = re.search(r'"([^"]*)"', value or "")
    return match.group(1) if match else ""


def _annotation_argument(value: str, *names: str) -> str:
    for name in names:
        match = re.search(rf"\b{name}\s*=\s*\"([^\"]*)\"", value or "")
        if match:
            return match.group(1)
    return _first_string(value)


def _join_paths(prefix: str, path: str) -> str:
    prefix = (prefix or "").strip().strip("/")
    path = (path or "").strip().strip("/")
    if not prefix:
        return "/" + path if path else "/"
    if not path:
        return "/" + prefix
    return f"/{prefix}/{path}"


def _clean_type(value: str) -> str:
    value = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", value or "")
    value = re.sub(r"\b(?:public|private|protected|internal|static|final|async|virtual|override|abstract|sealed|readonly|required|volatile|transient)\b", "", value)
    return re.sub(r"\s+", " ", value).strip(" ,;")


def _base_type(value: str) -> str:
    value = _clean_type(value)
    value = re.sub(r"\?$", "", value)
    while "<" in value and value.endswith(">"):
        outer = value.split("<", 1)[0].rsplit(".", 1)[-1]
        if outer not in {
            "ResponseEntity", "ActionResult", "Task", "ValueTask", "Optional",
            "List", "IEnumerable", "ICollection", "IList", "Collection",
        }:
            break
        inner = value[value.index("<") + 1:-1].strip()
        value = _split_top_level(inner)[0] if inner else value
    return value.rsplit(".", 1)[-1].strip()


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc
    except ValueError:
        return ""


def _add_external(result: dict[str, Any], file: SourceFile, index: int, operation: str, url: str = "") -> None:
    result["external_services"].append({
        "service": _host(url) or operation,
        "operation": operation,
        "url": url if url and not SECRET_NAME.search(url) else "",
        "evidence": _evidence(file, index, operation),
    })


def _secret_warnings(file: SourceFile, content: str, result: dict[str, Any]) -> None:
    pattern = re.compile(
        r"\b([A-Za-z_][\w]*(?:api[_-]?key|secret|password|passwd|token|private[_-]?key)[\w]*)\s*=\s*\"([^\"]{8,})\"",
        re.I,
    )
    for match in pattern.finditer(content):
        if match.group(2).lower() not in {"changeme", "example", "placeholder"}:
            result["warnings"].append(
                f"Possível segredo literal em {file.path}:{_line(content, match.start())} ({match.group(1)}); valor omitido."
            )


def _java_fields(body: str) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    pattern = re.compile(
        r"(?P<annotations>(?:@\w+(?:\((?:[^()]|\([^()]*\))*\))?\s*)*)"
        r"(?:public|private|protected)\s+(?:static\s+|final\s+|volatile\s+|transient\s+)*"
        r"(?P<type>[A-Z][\w.]*(?:\s*<[^;{}=]+>)?(?:\[\])?|[\w.]+\[\]|"
        r"int|long|double|float|boolean|char|byte|short)\s+"
        r"(?P<name>[A-Za-z_]\w*)\s*(?:=[^;]*)?;",
        re.S,
    )
    for match in pattern.finditer(body):
        annotations = match.group("annotations") or ""
        column = re.search(r"@Column\s*\(([^)]*)\)", annotations)
        name = _annotation_argument(column.group(1), "name") if column else match.group("name")
        fields.append({
            "name": name or match.group("name"),
            "type": _clean_type(match.group("type")),
            "required": bool(re.search(r"@(NotNull|NotBlank|NotEmpty|NonNull|Id)\b", annotations))
            or "nullable = false" in annotations,
        })
    return fields


def _java_parameters(raw: str) -> list[dict[str, Any]]:
    parameters: list[dict[str, Any]] = []
    locations = {
        "PathVariable": "path", "RequestParam": "query", "RequestBody": "body",
        "RequestHeader": "header", "CookieValue": "cookie", "ModelAttribute": "query",
    }
    for part in _split_top_level(raw):
        annotations = re.findall(r"@(\w+)(?:\(([^)]*)\))?", part)
        cleaned = re.sub(r"@\w+(?:\([^)]*\))?\s*", "", part).strip()
        cleaned = re.sub(r"\bfinal\s+", "", cleaned)
        match = re.match(r"(.+?)\s+([A-Za-z_]\w*)$", cleaned, re.S)
        if not match:
            continue
        type_name, name = _clean_type(match.group(1)), match.group(2)
        location = ""
        required = not type_name.startswith("Optional<")
        for annotation, argument in annotations:
            if annotation in locations:
                location = locations[annotation]
                explicit = _annotation_argument(argument or "", "value", "name")
                if explicit:
                    name = explicit
                if re.search(r"required\s*=\s*false|defaultValue\s*=", argument or ""):
                    required = False
        parameters.append({
            "name": name, "type": type_name, "required": required,
            "default": None, "location": location,
        })
    return parameters


def _extract_java(file: SourceFile, result: dict[str, Any]) -> None:
    content = _mask_comments(file.content)
    imports = re.findall(r"^\s*import\s+(?:static\s+)?([\w.]+);", content, re.M)
    result["imports"].update(imports)
    package_match = re.search(r"^\s*package\s+([\w.]+);", content, re.M)
    package = package_match.group(1) if package_match else ""
    import_text = "\n".join(imports)
    if "org.springframework" in import_text or "@SpringBootApplication" in content:
        result["frameworks"].add("Spring Boot" if "SpringBoot" in content or "springframework.boot" in import_text else "Spring")
    if "org.springframework.web" in import_text or re.search(r"@(RestController|Controller|GetMapping|PostMapping)\b", content):
        result["frameworks"].add("Spring MVC")
    if "org.springframework.data" in import_text or "JpaRepository" in content:
        result["frameworks"].add("Spring Data JPA")
        result["database_technologies"].add("JPA")
    if "org.springframework.security" in import_text or "SecurityFilterChain" in content:
        result["frameworks"].add("Spring Security")
    if "jakarta.ws.rs" in import_text or "javax.ws.rs" in import_text:
        result["frameworks"].add("JAX-RS")
    if "jakarta.persistence" in import_text or "javax.persistence" in import_text or "@Entity" in content:
        result["database_technologies"].add("JPA/Hibernate")
    if "java.sql" in import_text or "JdbcTemplate" in content:
        result["database_technologies"].add("JDBC")
    if "mongodb" in import_text.lower():
        result["database_technologies"].add("MongoDB")

    class_pattern = re.compile(
        r"(?P<annotations>(?:@\w+(?:\((?:[^()]|\([^()]*\))*\))?\s*)*)"
        r"(?:public\s+|private\s+|protected\s+)?(?:abstract\s+|final\s+|sealed\s+)?"
        r"(?P<kind>class|interface|record|enum)\s+(?P<name>[A-Za-z_]\w*)"
        r"(?P<record_args>\s*\((?:[^()]|\([^()]*\))*\))?"
        r"(?P<tail>[^{;]*)\{",
        re.S,
    )
    class_prefix = ""
    class_scopes: list[tuple[int, int, str, str]] = []
    for match in class_pattern.finditer(content):
        annotations = match.group("annotations") or ""
        name, kind = match.group("name"), match.group("kind")
        tail = match.group("tail") or ""
        opening = match.end() - 1
        body, _ = _balanced(content, opening, "{", "}")
        fields = _java_fields(body)
        if kind == "record" and match.group("record_args"):
            record_fields = _java_parameters(match.group("record_args").strip()[1:-1])
            fields = [
                {"name": item["name"], "type": item["type"], "required": True}
                for item in record_fields
            ]
        stereotype = "Controller" if re.search(r"@(RestController|Controller)\b", annotations) else \
            "Service" if "@Service" in annotations else \
            "Repository" if "@Repository" in annotations or "Repository" in tail else \
            "Entity" if "@Entity" in annotations else \
            "DTO" if re.search(r"(DTO|Dto|Request|Response|Payload)$", name) or kind == "record" else \
            kind.capitalize()
        methods = sorted(set(re.findall(
            r"\b(?:public|protected)\s+(?:static\s+|final\s+|synchronized\s+)*"
            r"[\w.<>\[\], ?]+\s+([A-Za-z_]\w*)\s*\(",
            body,
        )))
        result["classes"].append({
            "name": name, "language": "Java", "kind": stereotype,
            "namespace": package, "fields": fields, "methods": methods[:40],
            "evidence": _evidence(file, match.start(), stereotype),
        })
        if stereotype == "DTO" and fields:
            result["schemas"].append({
                "name": name, "kind": "Java record" if kind == "record" else "Java DTO",
                "fields": fields, "evidence": _evidence(file, match.start(), stereotype),
            })
        if "@Entity" in annotations or "@Table" in annotations:
            table_match = re.search(r"@Table\s*\(([^)]*)\)", annotations)
            table_name = _annotation_argument(table_match.group(1), "name") if table_match else name
            result["tables"].append({
                "name": table_name or name, "model": name, "columns": fields,
                "evidence": _evidence(file, match.start(), "@Entity"),
            })
        repository = re.search(r"(?:JpaRepository|CrudRepository|PagingAndSortingRepository)\s*<\s*([\w.]+)", tail)
        if repository:
            entity = repository.group(1).rsplit(".", 1)[-1]
            result["tables"].append({
                "name": entity, "model": entity, "columns": [],
                "evidence": _evidence(file, match.start(), "Spring Data repository"),
            })
        prefix_match = re.search(r"@(RequestMapping|Path)\s*\(([^)]*)\)", annotations)
        if prefix_match:
            class_prefix = _annotation_argument(prefix_match.group(2), "value", "path")
        class_scopes.append((match.start(), opening + len(body), class_prefix, name))

    endpoint_pattern = re.compile(
        r"@(?P<annotation>GetMapping|PostMapping|PutMapping|PatchMapping|DeleteMapping|RequestMapping|GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)"
        r"(?:\s*\((?P<args>(?:[^()]|\([^()]*\))*)\))?"
        r"(?P<between>(?:\s*@\w+(?:\((?:[^()]|\([^()]*\))*\))?)*)"
        r"\s*(?:public|private|protected)\s+(?:static\s+|final\s+|synchronized\s+)*"
        r"(?P<return>[\w.<>\[\], ?]+?)\s+(?P<handler>[A-Za-z_]\w*)\s*\(",
        re.S,
    )
    for match in endpoint_pattern.finditer(content):
        annotation = match.group("annotation")
        args = match.group("args") or ""
        if annotation.endswith("Mapping") and annotation != "RequestMapping":
            methods = [annotation[:-7].upper()]
        elif annotation == "RequestMapping":
            raw_methods = re.findall(r"RequestMethod\.(\w+)", args)
            methods = raw_methods or ["GET"]
        else:
            methods = [annotation]
        path = _annotation_argument(args, "value", "path")
        if annotation in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
            path_match = re.search(r"@Path\s*\(\s*\"([^\"]*)\"\s*\)", match.group("between") or "")
            path = path_match.group(1) if path_match else ""
        params_raw, _ = _balanced(content, match.end() - 1)
        status = None
        status_match = re.search(r"@ResponseStatus\s*\(\s*(?:HttpStatus\.)?(\w+)", match.group("between") or "")
        if status_match:
            status = HTTP_STATUS.get(status_match.group(1))
        scoped_prefix = next((prefix for start, end, prefix, _ in reversed(class_scopes) if start <= match.start() <= end), class_prefix)
        framework = "JAX-RS" if annotation.isupper() else "Spring MVC"
        result["frameworks"].add(framework)
        for method in methods:
            result["endpoints"].append(Endpoint(
                method=method,
                path=_join_paths(scoped_prefix, path),
                handler=match.group("handler"),
                framework=framework,
                status_code=status,
                parameters=_java_parameters(params_raw),
                response_model=_base_type(match.group("return")),
                evidence=Evidence(file.path, _line(content, match.start()), f"@{annotation}"),
            ))

    for pattern, mechanism in [
        (r"@(PreAuthorize|PostAuthorize|Secured|RolesAllowed)\s*\(([^)]*)\)", None),
        (r"\b(SecurityFilterChain|HttpSecurity|oauth2ResourceServer|oauth2Login|httpBasic|formLogin)\b", None),
        (r"\b(JwtDecoder|JwtEncoder|Jwts\.parser|Jwts\.builder)\b", "JWT"),
    ]:
        for match in re.finditer(pattern, content):
            result["authentication"].append({
                "mechanism": mechanism or match.group(1),
                "detail": "Segurança declarada no código Java",
                "evidence": _evidence(file, match.start(), mechanism or match.group(1)),
            })
    for match in re.finditer(r"@FeignClient\s*\(([^)]*)\)", content):
        url = _annotation_argument(match.group(1), "url")
        name = _annotation_argument(match.group(1), "name", "value")
        _add_external(result, file, match.start(), f"FeignClient {name}".strip(), url)
        result["frameworks"].add("Spring Cloud OpenFeign")
    for match in re.finditer(r"\b(RestTemplate|WebClient|HttpClient)\b[^\n;]{0,240}", content):
        url_match = URL_LITERAL.search(match.group(0))
        _add_external(result, file, match.start(), match.group(1), url_match.group(0) if url_match else "")
    for match in re.finditer(r"\b(?:restTemplate|webClient|httpClient)\.\w+\s*\(\s*\"([^\"]+)\"", content):
        _add_external(result, file, match.start(), "chamada HTTP Java", match.group(1))
    for match in re.finditer(r"System\.getenv\s*\(\s*\"([A-Z][A-Z0-9_]*)\"", content):
        result["environment_variables"].append({
            "name": match.group(1), "evidence": _evidence(file, match.start(), "System.getenv"),
        })
    for match in re.finditer(r"@Value\s*\(\s*\"\$\{([^}:]+)", content):
        result["environment_variables"].append({
            "name": match.group(1), "evidence": _evidence(file, match.start(), "@Value"),
        })
    for match in re.finditer(r"throw\s+new\s+([\w.]+)\s*\(", content):
        status = None
        nearby = content[match.start():match.start() + 240]
        status_match = re.search(r"HttpStatus\.(\w+)", nearby)
        if status_match:
            status = HTTP_STATUS.get(status_match.group(1))
        result["errors"].append({
            "kind": match.group(1).rsplit(".", 1)[-1], "status_code": status,
            "detail": "Exceção lançada explicitamente",
            "evidence": _evidence(file, match.start(), "throw new"),
        })
    for match in re.finditer(r"@ExceptionHandler\s*(?:\(([^)]*)\))?", content):
        result["errors"].append({
            "kind": "ExceptionHandler", "status_code": None,
            "detail": match.group(1) or "Tratamento centralizado de exceção",
            "evidence": _evidence(file, match.start(), "@ExceptionHandler"),
        })
    for match in re.finditer(r"\bcatch\s*\(\s*([\w.]+)", content):
        result["errors"].append({
            "kind": match.group(1).rsplit(".", 1)[-1], "status_code": None,
            "detail": "Tratamento de exceção",
            "evidence": _evidence(file, match.start(), "catch"),
        })
    _secret_warnings(file, content, result)


def _csharp_fields(body: str) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    pattern = re.compile(
        r"(?P<attributes>(?:\[(?:[^\[\]\"]|\"[^\"]*\")+\]\s*)*)"
        r"public\s+(?:required\s+|virtual\s+|override\s+|sealed\s+|static\s+|readonly\s+)*"
        r"(?P<type>[A-Z][\w.]*(?:\s*<[^;{}=]+>)?\??|[\w.]+\[\]\??|"
        r"int|long|double|float|decimal|bool|char|byte|short|string|DateTime|Guid)"
        r"\s+(?P<name>[A-Za-z_]\w*)\s*"
        r"(?:\{\s*get;\s*(?:set;|init;)?\s*\}|=>|=[^;]*;|;)",
        re.S,
    )
    for match in pattern.finditer(body):
        attributes = match.group("attributes") or ""
        column = re.search(r"\[Column\s*\(\s*\"([^\"]+)\"", attributes)
        fields.append({
            "name": column.group(1) if column else match.group("name"),
            "type": _clean_type(match.group("type")),
            "required": bool(re.search(r"\[(Required|Key)\b", attributes))
            or not match.group("type").endswith("?"),
        })
    return fields


def _csharp_parameters(raw: str) -> list[dict[str, Any]]:
    parameters: list[dict[str, Any]] = []
    locations = {
        "FromRoute": "path", "FromQuery": "query", "FromBody": "body",
        "FromHeader": "header", "FromForm": "form", "FromServices": "service",
    }
    for part in _split_top_level(raw):
        attributes = re.findall(r"\[(\w+)(?:\(([^)]*)\))?\]", part)
        cleaned = re.sub(r"\[[^\]]+\]\s*", "", part).strip()
        default = None
        if "=" in cleaned:
            cleaned, default = [item.strip() for item in cleaned.split("=", 1)]
        cleaned = re.sub(r"\b(?:params|ref|out|in|this)\s+", "", cleaned)
        match = re.match(r"(.+?)\s+([A-Za-z_]\w*)$", cleaned, re.S)
        if not match:
            continue
        type_name, name = _clean_type(match.group(1)), match.group(2)
        if type_name in {"CancellationToken", "HttpContext"}:
            continue
        location = ""
        required = default is None and not type_name.endswith("?")
        for attribute, argument in attributes:
            if attribute in locations:
                location = locations[attribute]
                explicit = _first_string(argument or "")
                if explicit:
                    name = explicit
            if attribute == "Required":
                required = True
        parameters.append({
            "name": name, "type": type_name, "required": required,
            "default": default, "location": location,
        })
    return parameters


def _extract_csharp(file: SourceFile, result: dict[str, Any]) -> None:
    content = _mask_comments(file.content)
    namespaces = re.findall(r"^\s*using\s+(?:static\s+)?([\w.]+);", content, re.M)
    result["imports"].update(namespaces)
    namespace_match = re.search(r"^\s*namespace\s+([\w.]+)\s*[;{]", content, re.M)
    namespace = namespace_match.group(1) if namespace_match else ""
    using_text = "\n".join(namespaces)
    if "Microsoft.AspNetCore" in using_text or re.search(r"\b(WebApplication|ControllerBase|ApiController|MapGet|MapPost)\b", content):
        result["frameworks"].add("ASP.NET Core")
    if "Microsoft.EntityFrameworkCore" in using_text or "DbContext" in content:
        result["frameworks"].add("Entity Framework Core")
        result["database_technologies"].add("Entity Framework Core")
    if "Microsoft.AspNetCore.Identity" in using_text or "AddIdentity" in content:
        result["frameworks"].add("ASP.NET Core Identity")
    if "Microsoft.AspNetCore.Components" in using_text or "ComponentBase" in content:
        result["frameworks"].add("Blazor")
    if "System.Data.SqlClient" in using_text or "Microsoft.Data.SqlClient" in using_text:
        result["database_technologies"].add("SQL Server")
    if "MongoDB" in using_text:
        result["database_technologies"].add("MongoDB")

    class_pattern = re.compile(
        r"(?P<attributes>(?:\[(?:[^\[\]\"]|\"[^\"]*\")+\]\s*)*)"
        r"(?:public|private|protected|internal)\s+"
        r"(?:abstract\s+|sealed\s+|static\s+|partial\s+)*"
        r"(?P<kind>class|record|interface|struct|enum)\s+(?P<name>[A-Za-z_]\w*)"
        r"(?P<record_args>\s*\((?:[^()]|\([^()]*\))*\))?"
        r"(?P<tail>[^{;]*)(?:\{|;)",
        re.S,
    )
    class_prefix = ""
    controller_name = ""
    class_scopes: list[tuple[int, int, str, str]] = []
    for match in class_pattern.finditer(content):
        attributes = match.group("attributes") or ""
        name, kind, tail = match.group("name"), match.group("kind"), match.group("tail") or ""
        opening = content.find("{", match.start(), match.end() + 1)
        body = _balanced(content, opening, "{", "}")[0] if opening >= 0 else ""
        fields = _csharp_fields(body)
        if kind == "record" and match.group("record_args"):
            fields = [
                {"name": item["name"], "type": item["type"], "required": item["required"]}
                for item in _csharp_parameters(match.group("record_args").strip()[1:-1])
            ]
        stereotype = "Controller" if "[ApiController]" in attributes or "ControllerBase" in tail or name.endswith("Controller") else \
            "DbContext" if "DbContext" in tail else \
            "Service" if name.endswith("Service") else \
            "Repository" if name.endswith("Repository") else \
            "Entity" if "[Table" in attributes else \
            "DTO" if re.search(r"(DTO|Dto|Request|Response|Payload)$", name) or kind == "record" else \
            kind.capitalize()
        methods = sorted(set(re.findall(
            r"\bpublic\s+(?:async\s+|static\s+|virtual\s+|override\s+)*"
            r"[\w.<>\[\], ?]+\s+([A-Za-z_]\w*)\s*\(",
            body,
        )))
        result["classes"].append({
            "name": name, "language": "C#", "kind": stereotype,
            "namespace": namespace, "fields": fields, "methods": methods[:40],
            "evidence": _evidence(file, match.start(), stereotype),
        })
        if stereotype == "DTO" and fields:
            result["schemas"].append({
                "name": name, "kind": "C# record" if kind == "record" else "C# DTO",
                "fields": fields, "evidence": _evidence(file, match.start(), stereotype),
            })
        if "[Table" in attributes:
            table_match = re.search(r"\[Table\s*\(\s*\"([^\"]+)\"", attributes)
            result["tables"].append({
                "name": table_match.group(1) if table_match else name,
                "model": name, "columns": fields,
                "evidence": _evidence(file, match.start(), "[Table]"),
            })
        for dbset in re.finditer(r"DbSet\s*<\s*([\w.]+)\s*>\s+(\w+)", body):
            entity = dbset.group(1).rsplit(".", 1)[-1]
            result["tables"].append({
                "name": dbset.group(2), "model": entity, "columns": [],
                "evidence": _evidence(file, match.start() + dbset.start(), "DbSet"),
            })
        route_match = re.search(r"\[Route\s*\(\s*\"([^\"]*)\"", attributes)
        if route_match:
            class_prefix = route_match.group(1)
            controller_name = re.sub(r"Controller$", "", name)
        class_scopes.append((match.start(), opening + len(body) if opening >= 0 else match.end(), class_prefix, controller_name))

    endpoint_pattern = re.compile(
        r"\[(?P<attribute>HttpGet|HttpPost|HttpPut|HttpPatch|HttpDelete|HttpHead|HttpOptions)"
        r"(?:\s*\(\s*\"(?P<path>[^\"]*)\"[^)]*\))?\s*\]"
        r"(?P<between>(?:\s*\[(?:[^\[\]\"]|\"[^\"]*\")+\])*)"
        r"\s*public\s+(?:async\s+|virtual\s+|override\s+)*"
        r"(?P<return>[\w.<>\[\], ?]+?)\s+(?P<handler>[A-Za-z_]\w*)\s*\(",
        re.S,
    )
    for match in endpoint_pattern.finditer(content):
        method = match.group("attribute")[4:].upper()
        scoped_prefix, scoped_controller = next(((prefix, controller) for start, end, prefix, controller in reversed(class_scopes) if start <= match.start() <= end), (class_prefix, controller_name))
        path = (match.group("path") or "").replace("[controller]", scoped_controller).replace("[action]", match.group("handler"))
        prefix = scoped_prefix.replace("[controller]", scoped_controller).replace("[action]", match.group("handler"))
        params_raw, _ = _balanced(content, match.end() - 1)
        status = None
        status_match = re.search(r"ProducesResponseType\s*\((?:typeof\([^)]*\)\s*,\s*)?(\d{3})", match.group("between") or "")
        if status_match:
            status = int(status_match.group(1))
        result["frameworks"].add("ASP.NET Core")
        result["endpoints"].append(Endpoint(
            method=method,
            path=_join_paths(prefix, path),
            handler=match.group("handler"),
            framework="ASP.NET Core",
            status_code=status,
            parameters=_csharp_parameters(params_raw),
            response_model=_base_type(match.group("return")),
            evidence=Evidence(file.path, _line(content, match.start()), f"[{match.group('attribute')}]"),
        ))

    group_prefixes = {
        match.group(1): match.group(2)
        for match in re.finditer(r"\b(?:var\s+)?(\w+)\s*=\s*\w+\.MapGroup\s*\(\s*\"([^\"]*)\"", content)
    }
    for match in re.finditer(
        r"\b(\w+)(?:\.MapGroup\s*\(\s*\"([^\"]*)\"\s*\))?\.Map(Get|Post|Put|Patch|Delete)\s*\(\s*\"([^\"]*)\"(?:\s*,\s*(?:async\s*)?\(([^)]*)\)\s*=>)?",
        content,
    ):
        prefix = match.group(2) or group_prefixes.get(match.group(1), "")
        result["frameworks"].add("ASP.NET Core Minimal APIs")
        result["endpoints"].append(Endpoint(
            method=match.group(3).upper(),
            path=_join_paths(prefix, match.group(4)),
            handler=f"Map{match.group(3)}",
            framework="ASP.NET Core Minimal APIs",
            parameters=_csharp_parameters(match.group(5) or ""),
            evidence=Evidence(file.path, _line(content, match.start()), f"Map{match.group(3)}"),
        ))

    for pattern, mechanism in [
        (r"\[(Authorize|AllowAnonymous)(?:\(([^)]*)\))?\]", None),
        (r"\b(AddAuthentication|AddAuthorization|AddJwtBearer|AddIdentity|UseAuthentication|UseAuthorization)\b", None),
        (r"\b(JwtSecurityToken|TokenValidationParameters)\b", "JWT"),
    ]:
        for match in re.finditer(pattern, content):
            result["authentication"].append({
                "mechanism": mechanism or match.group(1),
                "detail": "Segurança declarada no código C#",
                "evidence": _evidence(file, match.start(), mechanism or match.group(1)),
            })
    for match in re.finditer(r"\b(HttpClient|IHttpClientFactory)\b[^\n;]{0,240}", content):
        url_match = URL_LITERAL.search(match.group(0))
        _add_external(result, file, match.start(), match.group(1), url_match.group(0) if url_match else "")
    for match in re.finditer(r"\b(?:_httpClient|httpClient|client)\.(?:Get|Post|Put|Patch|Delete)Async\s*\(\s*\"([^\"]+)\"", content):
        _add_external(result, file, match.start(), "HttpClient", match.group(1))
    for match in re.finditer(r"Environment\.GetEnvironmentVariable\s*\(\s*\"([A-Z][A-Z0-9_]*)\"", content):
        result["environment_variables"].append({
            "name": match.group(1),
            "evidence": _evidence(file, match.start(), "Environment.GetEnvironmentVariable"),
        })
    for match in re.finditer(r"(?:Configuration|configuration|config)\s*(?:\[\s*\"([^\"]+)\"\]|\.GetValue<[^>]+>\s*\(\s*\"([^\"]+)\")", content):
        result["environment_variables"].append({
            "name": match.group(1) or match.group(2),
            "evidence": _evidence(file, match.start(), "IConfiguration"),
        })
    for match in re.finditer(r"throw\s+new\s+([\w.]+)\s*\(", content):
        result["errors"].append({
            "kind": match.group(1).rsplit(".", 1)[-1], "status_code": None,
            "detail": "Exceção lançada explicitamente",
            "evidence": _evidence(file, match.start(), "throw new"),
        })
    for match in re.finditer(r"\bcatch\s*\(\s*([\w.]+)", content):
        result["errors"].append({
            "kind": match.group(1).rsplit(".", 1)[-1], "status_code": None,
            "detail": "Tratamento de exceção",
            "evidence": _evidence(file, match.start(), "catch"),
        })
    for match in re.finditer(r"\b(?:Results\.Problem|Problem)\s*\(([^)]*)\)", content):
        status_match = re.search(r"statusCode\s*:\s*(\d{3})", match.group(1))
        result["errors"].append({
            "kind": "ProblemDetails",
            "status_code": int(status_match.group(1)) if status_match else None,
            "detail": "Resposta de erro padronizada",
            "evidence": _evidence(file, match.start(), "ProblemDetails"),
        })
    _secret_warnings(file, content, result)


def _frameworks_from_dependencies(result: dict[str, Any]) -> None:
    deps = " ".join(sorted(result["dependencies"])).lower()
    checks = [
        ("spring-boot", "Spring Boot"), ("spring-web", "Spring MVC"),
        ("spring-data-jpa", "Spring Data JPA"), ("spring-security", "Spring Security"),
        ("hibernate", "Hibernate"), ("jakarta.ws.rs", "JAX-RS"),
        ("microsoft.aspnetcore", "ASP.NET Core"),
        ("microsoft.entityframeworkcore", "Entity Framework Core"),
        ("microsoft.aspnetcore.identity", "ASP.NET Core Identity"),
    ]
    for token, framework in checks:
        if token in deps:
            result["frameworks"].add(framework)
    if "spring-data-jpa" in deps or "hibernate" in deps:
        result["database_technologies"].add("JPA/Hibernate")
    if "microsoft.entityframeworkcore" in deps:
        result["database_technologies"].add("Entity Framework Core")


def _extract_config(file: SourceFile, result: dict[str, Any]) -> None:
    name = PurePosixPath(file.path).name
    content = file.content
    if name == "pom.xml":
        for match in re.finditer(r"<artifactId>\s*([^<]+?)\s*</artifactId>", content):
            result["dependencies"].add(match.group(1).strip())
    elif name.startswith("build.gradle"):
        for match in re.finditer(
            r"\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|annotationProcessor)\s*\(?\s*['\"]([^'\"]+)['\"]",
            content,
        ):
            result["dependencies"].add(match.group(1).split(":")[1] if ":" in match.group(1) else match.group(1))
    elif name.endswith(".csproj"):
        for match in re.finditer(r"<(?:PackageReference|FrameworkReference)\s+Include=\"([^\"]+)\"", content):
            result["dependencies"].add(match.group(1))
    elif name.startswith("appsettings"):
        try:
            data = json.loads(re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", content))
        except json.JSONDecodeError:
            result["warnings"].append(f"Configuração JSON analisada parcialmente: {file.path}.")
            data = {}
        if isinstance(data, dict):
            for key in data:
                result["environment_variables"].append({
                    "name": str(key), "evidence": _evidence(file, 0, "appsettings"),
                })
            connections = data.get("ConnectionStrings")
            if isinstance(connections, dict):
                for key in connections:
                    result["environment_variables"].append({
                        "name": f"ConnectionStrings:{key}",
                        "evidence": _evidence(file, 0, "ConnectionStrings"),
                    })
                result["database_technologies"].add("Banco configurado em appsettings")
    elif name.startswith("application."):
        for match in re.finditer(r"^\s*([A-Za-z][\w.-]*)\s*[:=]", content, re.M):
            result["environment_variables"].append({
                "name": match.group(1), "evidence": _evidence(file, match.start(), "configuração Spring"),
            })
        if "datasource" in content.lower():
            result["database_technologies"].add("Banco configurado no Spring")
    _frameworks_from_dependencies(result)


def extract_enterprise_file(file: SourceFile) -> dict[str, Any]:
    result = _empty_result()
    suffix = PurePosixPath(file.path).suffix.lower()
    if suffix == ".java":
        _extract_java(file, result)
    elif suffix == ".cs":
        _extract_csharp(file, result)
    elif is_enterprise_relevant(file.path):
        _extract_config(file, result)
    return result
