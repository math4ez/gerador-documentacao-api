"""CLI para analisar um repositório do GitHub ou um diretório local."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.github_client import RepositoryError
from app.service import analyze_local, analyze_repository


def main() -> int:
    parser = argparse.ArgumentParser(description="Gera documentação de projetos Python, HTML, CSS, JavaScript e TypeScript")
    parser.add_argument("source", help="URL/owner-repo do GitHub ou caminho local com --local")
    parser.add_argument("--local", action="store_true", help="Trata a origem como diretório local")
    parser.add_argument("--output", default="documentacao-gerada", help="Diretório de saída")
    parser.add_argument("--llm", action="store_true", help="Usa LLM opcional para a síntese")
    args = parser.parse_args()

    try:
        result = (
            analyze_local(args.source, use_llm=args.llm)
            if args.local
            else analyze_repository(args.source, use_llm=args.llm)
        )
    except RepositoryError as exc:
        parser.exit(2, f"Erro: {exc}\n")

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "API.md").write_text(result["markdown"], encoding="utf-8")
    (output / "openapi.json").write_text(
        json.dumps(result["openapi"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output / "analysis.json").write_text(
        json.dumps(result["summary"], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary = result["summary"]
    print(
        f"Documentação gerada em {output}: "
        f"{len(summary['endpoints'])} endpoints, "
        f"{len(summary['schemas'])} schemas, "
        f"{len(summary.get('web', {}).get('pages', []))} página(s), "
        f"{len(summary.get('web', {}).get('components', []))} componente(s), "
        f"{len(summary['layers'])} camadas."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
