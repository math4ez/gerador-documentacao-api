"""API HTTP do gerador de documentação."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .database import AnalysisStore
from .github_client import RepositoryError
from .service import analyze_repository


BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("DOCGEN_DB_PATH", BASE_DIR / "data" / "analyses.db"))
store = AnalysisStore(DB_PATH)

app = FastAPI(
    title="Gerador inteligente de documentação de APIs",
    description=(
        "Analisa repositórios públicos do GitHub com Python, HTML, CSS, JavaScript e TypeScript e gera documentação "
        "com evidências de código."
    ),
    version="0.1.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


class AnalysisRequest(BaseModel):
    repository_url: str = Field(min_length=3, max_length=500)
    use_llm: bool = False
    use_cache: bool = True


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/analyses", status_code=201)
def create_analysis(payload: AnalysisRequest) -> dict:
    try:
        return analyze_repository(
            payload.repository_url,
            store=store,
            use_llm=payload.use_llm,
            use_cache=payload.use_cache,
        )
    except RepositoryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/analyses")
def list_analyses(limit: int = 20) -> list[dict]:
    return store.list(limit)


@app.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: int) -> dict:
    result = store.get(analysis_id)
    if not result:
        raise HTTPException(status_code=404, detail="Análise não encontrada")
    return result


@app.get("/analyses/{analysis_id}/documentation.md", response_class=PlainTextResponse)
def get_markdown(analysis_id: int) -> str:
    result = store.get(analysis_id)
    if not result:
        raise HTTPException(status_code=404, detail="Análise não encontrada")
    return result["markdown"]


@app.get("/analyses/{analysis_id}/openapi.json")
def get_openapi(analysis_id: int) -> dict:
    result = store.get(analysis_id)
    if not result:
        raise HTTPException(status_code=404, detail="Análise não encontrada")
    return result["openapi"]


@app.delete("/analyses/{analysis_id}")
def delete_analysis(analysis_id: int) -> dict[str, str]:
    if not store.delete(analysis_id):
        raise HTTPException(status_code=404, detail="Análise não encontrada")
    return {"status": "deleted"}
