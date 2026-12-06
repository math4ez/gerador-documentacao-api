"""Orquestração da análise de repositórios."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .database import AnalysisStore
from .extractor import analyze_files
from .generator import generate_markdown, generate_openapi
from .github_client import GitHubClient, read_local_repository


def analyze_repository(
    repository_url: str,
    *,
    store: AnalysisStore | None = None,
    use_llm: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    files, source, fetch_warnings = GitHubClient().fetch(repository_url)
    if store is not None and use_cache and not use_llm:
        cached = store.find_cached(source)
        if cached:
            cached["cached"] = True
            return cached
    analysis = analyze_files(files, source)
    analysis.warnings = fetch_warnings + analysis.warnings
    markdown = generate_markdown(analysis, use_llm=use_llm)
    openapi = generate_openapi(analysis)
    summary = analysis.to_dict()
    if store is None:
        return {
            "id": None,
            "status": "completed",
            "source": source,
            "summary": summary,
            "markdown": markdown,
            "openapi": openapi,
            "warnings": analysis.warnings,
            "cached": False,
        }
    result = store.save(source, summary, markdown, openapi, analysis.warnings)
    result["cached"] = False
    return result


def analyze_local(
    path: str | Path,
    *,
    store: AnalysisStore | None = None,
    use_llm: bool = False,
) -> dict[str, Any]:
    files, source, fetch_warnings = read_local_repository(path)
    analysis = analyze_files(files, source)
    analysis.warnings = fetch_warnings + analysis.warnings
    markdown = generate_markdown(analysis, use_llm=use_llm)
    openapi = generate_openapi(analysis)
    summary = analysis.to_dict()
    if store is None:
        return {
            "id": None,
            "status": "completed",
            "source": source,
            "summary": summary,
            "markdown": markdown,
            "openapi": openapi,
            "warnings": analysis.warnings,
            "cached": False,
        }
    result = store.save(source, summary, markdown, openapi, analysis.warnings)
    result["cached"] = False
    return result
