"""Leitura segura e limitada de repositórios públicos do GitHub."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from .extractor import SourceFile, _is_relevant
from .web_extractor import language_for_path


class RepositoryError(RuntimeError):
    """Erro controlado ao acessar ou selecionar um repositório."""


MAX_FILES = 160
MAX_FILE_BYTES = 250_000
MAX_TOTAL_BYTES = 3_000_000


def parse_repository_url(url: str) -> tuple[str, str, str | None]:
    value = url.strip()
    if re.fullmatch(r"[\w.-]+/[\w.-]+", value):
        owner, repo = value.split("/", 1)
        return owner, repo.removesuffix(".git"), None
    parsed = urlparse(value)
    if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        raise RepositoryError("Informe uma URL pública do GitHub ou o formato owner/repo.")
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        raise RepositoryError("A URL não contém owner e repositório.")
    owner, repo = parts[0], parts[1].removesuffix(".git")
    branch = parts[3] if len(parts) >= 4 and parts[2] == "tree" else None
    return owner, repo, branch


def _balanced_candidates(candidates: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Intercala linguagens para o limite não esconder stacks menores."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in candidates:
        groups.setdefault(language_for_path(item["path"]), []).append(item)
    def priority(item: dict[str, Any]) -> tuple[int, int, str]:
        path = item["path"].lower()
        score = 0
        if any(token in path for token in ("controller", "endpoint", "/api/", "program.cs", "startup.cs", "main.py", "app.py")):
            score -= 50
        if any(token in path for token in ("service", "repository", "dbcontext", "entity", "dto", "request", "response", "schema", "model")):
            score -= 25
        if any(token in path for token in ("pom.xml", ".csproj", "appsettings", "application.", "package.json", "requirements")):
            score -= 20
        if any(token in path for token in ("/test", "tests/", "migration", "wwwroot", "vendor", "generated")):
            score += 40
        return score, item["path"].count("/"), item["path"]

    for items in groups.values():
        items.sort(key=priority)
    order = ["Configuração", "Python", "Java", "C#", "HTML", "CSS", "JavaScript", "TypeScript", "Vue", "Prisma", "Outro"]
    selected: list[dict[str, Any]] = []
    while len(selected) < limit:
        progressed = False
        for language in order:
            items = groups.get(language) or []
            if items:
                selected.append(items.pop(0))
                progressed = True
                if len(selected) >= limit:
                    break
        if not progressed:
            break
    return selected


class GitHubClient:
    def __init__(self, token: str | None = None, timeout: float = 20.0) -> None:
        self.token = token if token is not None else os.getenv("GITHUB_TOKEN", "")
        self.timeout = timeout

    def _request(self, url: str, accept: str = "application/vnd.github+json") -> bytes:
        headers = {
            "Accept": accept,
            "User-Agent": "gerador-documentacao-api/0.1",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(url, headers=headers)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except HTTPError as exc:
            if exc.code == 404:
                raise RepositoryError("Repositório ou branch não encontrado, ou sem acesso público.") from exc
            if exc.code in {403, 429}:
                raise RepositoryError(
                    "Limite da API do GitHub atingido. Aguarde ou configure GITHUB_TOKEN no servidor."
                ) from exc
            raise RepositoryError(f"GitHub respondeu com erro HTTP {exc.code}.") from exc
        except (URLError, TimeoutError) as exc:
            raise RepositoryError("Não foi possível acessar o GitHub agora.") from exc

    def _json(self, url: str) -> Any:
        try:
            return json.loads(self._request(url).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RepositoryError("O GitHub retornou uma resposta inválida.") from exc

    def fetch(self, repository_url: str) -> tuple[list[SourceFile], dict[str, Any], list[str]]:
        owner, repo, requested_branch = parse_repository_url(repository_url)
        metadata = self._json(f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}")
        branch = requested_branch or metadata.get("default_branch") or "main"
        commit = self._json(
            f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}/commits/{quote(branch, safe='')}"
        )
        commit_sha = commit.get("sha", "")
        tree = self._json(
            f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}/git/trees/{quote(commit_sha)}?recursive=1"
        )
        warnings: list[str] = []
        if tree.get("truncated"):
            warnings.append("A árvore do repositório foi truncada pelo GitHub; a análise pode ser parcial.")
        candidates = [
            item for item in tree.get("tree", [])
            if item.get("type") == "blob"
            and _is_relevant(item.get("path", ""))
            and int(item.get("size") or 0) <= MAX_FILE_BYTES
        ]
        if len(candidates) > MAX_FILES:
            warnings.append(f"Somente {MAX_FILES} arquivos relevantes foram analisados, intercalando as linguagens encontradas.")
        candidates = _balanced_candidates(candidates, MAX_FILES)

        files: list[SourceFile] = []
        total = 0
        for item in candidates:
            size = int(item.get("size") or 0)
            if total + size > MAX_TOTAL_BYTES:
                warnings.append("Limite total de leitura atingido; a análise é parcial.")
                break
            path = item["path"]
            raw_url = (
                f"https://raw.githubusercontent.com/{quote(owner)}/{quote(repo)}/"
                f"{quote(commit_sha)}/{quote(path, safe='/')}"
            )
            try:
                content = self._request(raw_url, accept="text/plain").decode("utf-8")
            except (RepositoryError, UnicodeDecodeError):
                warnings.append(f"Arquivo ignorado por falha de leitura: {path}")
                continue
            files.append(SourceFile(path=path, content=content))
            total += size
        if not files:
            raise RepositoryError("Nenhum arquivo Python, Java, C#, HTML, CSS, JavaScript, TypeScript ou de configuração analisável foi encontrado.")
        source = {
            "type": "github",
            "url": metadata.get("html_url") or f"https://github.com/{owner}/{repo}",
            "owner": owner,
            "repository": repo,
            "branch": branch,
            "commit_sha": commit_sha,
            "description": metadata.get("description") or "",
            "default_branch": metadata.get("default_branch") or branch,
        }
        return files, source, warnings


def read_local_repository(path: str | Path) -> tuple[list[SourceFile], dict[str, Any], list[str]]:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise RepositoryError(f"Diretório não encontrado: {root}")
    files: list[SourceFile] = []
    warnings: list[str] = []
    total = 0
    local_candidates = []
    for candidate in sorted(root.rglob("*")):
        if not candidate.is_file():
            continue
        relative = candidate.relative_to(root).as_posix()
        if _is_relevant(relative) and candidate.stat().st_size <= MAX_FILE_BYTES:
            local_candidates.append({"path": relative, "candidate": candidate})
    if len(local_candidates) > MAX_FILES:
        warnings.append("Limite de leitura atingido; a análise local é parcial e intercala as linguagens encontradas.")
    for item in _balanced_candidates(local_candidates, MAX_FILES):
        candidate = item["candidate"]
        relative = item["path"]
        if total + candidate.stat().st_size > MAX_TOTAL_BYTES:
            warnings.append("Limite total de leitura atingido; a análise local é parcial.")
            break
        try:
            content = candidate.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            warnings.append(f"Arquivo ignorado por codificação inválida: {relative}")
            continue
        files.append(SourceFile(relative, content))
        total += candidate.stat().st_size
    if not files:
        raise RepositoryError("Nenhum arquivo analisável foi encontrado no diretório.")
    return files, {
        "type": "local",
        "url": str(root),
        "owner": "",
        "repository": root.name,
        "branch": "",
        "commit_sha": "",
        "description": "",
    }, warnings
