"""Interface Streamlit do gerador de documentação."""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from app.database import AnalysisStore
from app.github_client import RepositoryError
from app.service import analyze_repository


st.set_page_config(page_title="Gerador de documentação de APIs", layout="wide")
st.title("Gerador inteligente de documentação de APIs")
st.write(
    "Informe um repositório público do GitHub com Python, Java, C#, HTML, CSS, JavaScript ou TypeScript. O sistema extrai "
    "endpoints, schemas, banco, autenticação, integrações, erros e camadas, "
    "sempre com evidências de arquivo e linha."
)

repository = st.text_input(
    "Repositório do GitHub",
    value="https://github.com/math4ez/assistente-suporte-rag",
)
use_llm = st.checkbox(
    "Gerar síntese com LLM configurado no servidor",
    help="Requer OPENAI_API_KEY no ambiente. Sem ela, a documentação determinística continua completa.",
)

if st.button("Analisar e gerar documentação", type="primary"):
    store = AnalysisStore(Path("data/analyses.db"))
    try:
        with st.spinner("Lendo o repositório e extraindo evidências..."):
            result = analyze_repository(repository, store=store, use_llm=use_llm)
    except RepositoryError as exc:
        st.error(str(exc))
    else:
        summary = result["summary"]
        columns = st.columns(4)
        columns[0].metric("Endpoints", len(summary["endpoints"]))
        columns[1].metric("Schemas/componentes", len(summary["schemas"]) + len(summary.get("web", {}).get("components", [])))
        columns[2].metric("Camadas", len(summary["layers"]))
        columns[3].metric("Arquivos", summary["files_analyzed"])
        if result.get("cached"):
            st.info("Resultado recuperado do cache para o mesmo commit.")
        for warning in result["warnings"]:
            st.warning(warning)
        st.download_button(
            "Baixar API.md",
            result["markdown"],
            file_name="API.md",
            mime="text/markdown",
        )
        st.download_button(
            "Baixar openapi.json",
            json.dumps(result["openapi"], ensure_ascii=False, indent=2),
            file_name="openapi.json",
            mime="application/json",
        )
        st.markdown(result["markdown"])
