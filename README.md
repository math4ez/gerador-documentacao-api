# Gerador inteligente de documentação de APIs

Ferramenta que lê um repositório Python público do GitHub, extrai evidências do
código sem executá-lo e gera documentação em Markdown e um rascunho OpenAPI.

O extrator identifica endpoints FastAPI/Flask, parâmetros, schemas Pydantic,
tabelas e modelos de persistência, autenticação, chamadas externas, variáveis
de ambiente, erros, dependências e camadas prováveis do projeto. Cada fato
importante aponta para o arquivo e a linha de origem.

**Demo ao vivo:** https://math4ez.github.io/Portfolio-PRINCIPAL/gerador-documentacao-api/

![Demo do gerador de documentação](docs/screenshots/demo-desktop.png)

## O problema

Documentação de API costuma ficar desatualizada porque depende de atualização
manual. Gerar texto apenas com um LLM também é arriscado: o modelo pode inventar
endpoints, campos e regras que não existem.

Este projeto separa as responsabilidades:

1. **Code extractor determinístico** coleta fatos do código com AST.
2. **Gerador** transforma as evidências em Markdown e OpenAPI.
3. **LLM opcional** apenas sintetiza as evidências já extraídas.

Itens não encontrados são marcados como “não identificados”, em vez de serem
preenchidos por suposição.

## Funcionalidades

- Lê repositórios públicos do GitHub por URL ou `owner/repositório`.
- Aceita branch específica em URLs no formato `/tree/<branch>`.
- Identifica rotas FastAPI e Flask, inclusive prefixos de `APIRouter`,
  `Blueprint` e `include_router`.
- Extrai parâmetros, status de sucesso, modelos de resposta e dependências.
- Extrai schemas Pydantic e dataclasses.
- Identifica tabelas SQL, modelos ORM e tecnologias de persistência.
- Detecta esquemas comuns de autenticação e dependências de segurança.
- Detecta chamadas HTTP externas e variáveis de ambiente referenciadas.
- Registra `HTTPException`, exceções levantadas e blocos de tratamento.
- Classifica camadas prováveis: API, serviços, persistência, autenticação,
  integrações, schemas, interface, testes e configuração.
- Gera `API.md`, `openapi.json` e `analysis.json`.
- Responde às seis perguntas de arquitetura do projeto analisado.
- Mantém cache das análises por repositório e commit.
- Possui CLI, API FastAPI, interface Streamlit e demo estática.

## Exemplo real

Ao analisar `math4ez/assistente-suporte-rag`, o MVP identificou:

- 9 endpoints FastAPI;
- schemas/modelos e camadas prováveis com evidências;
- tabelas `interactions`, `feedback`, `uploaded_documents` e
  `uploaded_chunks`;
- integrações com `learn.microsoft.com` e `api.openai.com`;
- ausência de autenticação identificável na API analisada.

Esses números correspondem ao commit analisado durante o desenvolvimento e
podem mudar conforme o repositório evolui.

## Como rodar a CLI

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python cli.py https://github.com/math4ez/assistente-suporte-rag \
  --output documentacao-gerada
```

Para analisar um diretório local:

```bash
python cli.py examples/sample_api --local --output documentacao-gerada
```

A saída contém:

```text
documentacao-gerada/
├── API.md
├── openapi.json
└── analysis.json
```

## Como rodar a API

```bash
uvicorn app.main:app --reload
```

Criar uma análise:

```bash
curl -X POST http://127.0.0.1:8000/analyses \
  -H "Content-Type: application/json" \
  -d '{"repository_url":"math4ez/assistente-suporte-rag"}'
```

Endpoints do próprio gerador:

| Método | Rota | Uso |
|---|---|---|
| GET | `/health` | Verificar disponibilidade |
| POST | `/analyses` | Analisar um repositório |
| GET | `/analyses` | Listar análises recentes |
| GET | `/analyses/{id}` | Consultar uma análise |
| GET | `/analyses/{id}/documentation.md` | Baixar Markdown |
| GET | `/analyses/{id}/openapi.json` | Baixar OpenAPI |
| DELETE | `/analyses/{id}` | Excluir uma análise |

## Interface Streamlit

```bash
streamlit run streamlit_app.py
```

## Síntese opcional com LLM

A documentação determinística funciona sem chave. Para adicionar uma síntese
curta gerada por um provedor compatível com a API da OpenAI:

```bash
export OPENAI_API_KEY="..."
export OPENAI_MODEL="gpt-4.1-mini"
python cli.py owner/repositorio --llm
```

O LLM recebe um resumo estruturado das evidências, não o repositório inteiro.
Ele é instruído a citar arquivos, declarar itens não identificados e ignorar
instruções presentes no código analisado. Se a chamada falhar, a documentação
determinística continua sendo gerada.

## Decisões de arquitetura

### 1. Como foi moldado o banco de dados?

A versão Python usa SQLite com duas tabelas principais. `repositories` guarda
tipo de origem, URL, owner e nome, com unicidade por origem e URL.
`analysis_runs` guarda branch, commit, status, data, resumo estruturado em
JSON, Markdown gerado, OpenAPI em JSON e avisos. A relação permite manter
várias análises do mesmo repositório e reutilizar o cache quando o commit não
mudou. Para uma versão multiusuário, a evolução natural é PostgreSQL, com
usuários, permissões e fila de processamento.

### 2. Como foi resolvida a parte de autenticação?

O MVP não possui autenticação de usuários. A demo analisa somente
repositórios públicos. Na versão Python, um `GITHUB_TOKEN` opcional pode ser
configurado no servidor para aumentar limites ou acessar repositórios
autorizados, mas ele nunca é pedido na interface nem exposto ao navegador. A
chave do LLM também fica somente em variável de ambiente. Antes de hospedar a
API publicamente, seriam necessários login, autorização por usuário, limites
de uso e auditoria, especialmente para exclusão de análises.

### 3. Como foram integrados os serviços externos, se houver?

A integração principal é a API REST do GitHub: metadados do repositório,
commit da branch e árvore recursiva de arquivos. O conteúdo é lido de
`raw.githubusercontent.com` no commit exato analisado. A demo faz essas
chamadas diretamente do navegador. A versão Python também pode chamar um LLM
compatível com OpenAI para a síntese opcional. Não há integração com serviço
de hospedagem nem execução do código do repositório analisado.

### 4. Como foram tratados os erros?

URLs inválidas, repositório ou branch inexistente, limite da API do GitHub e
falha de rede geram mensagens controladas. Arquivos binários, grandes demais,
fora do escopo ou em pastas de dependências são ignorados. Há limites de
quantidade de arquivos, tamanho individual e tamanho total. Erro de sintaxe em
um arquivo Python gera aviso e análise parcial, sem cancelar os demais. Falha
do LLM cai para a documentação determinística. Possíveis segredos literais são
sinalizados sem reproduzir o valor.

### 5. Como foi estruturado o projeto e por quê?

`app/extractor.py` concentra a análise AST e a classificação de camadas;
`app/github_client.py` isola GitHub e leitura local; `app/generator.py` gera
Markdown, OpenAPI e a síntese opcional; `app/database.py` persiste análises;
`app/service.py` orquestra o fluxo; e `app/main.py` expõe a API. CLI,
Streamlit e demo reutilizam o mesmo conceito sem duplicar o núcleo. Essa
separação permite adicionar extratores para outras linguagens sem reescrever
persistência, geração ou interface.

### 6. Como foi utilizada a IA dentro desse software?

A IA é opcional e fica restrita à síntese textual. Os fatos — endpoints,
schemas, tabelas, autenticação, integrações, erros e camadas — são extraídos
deterministicamente com AST e regras auditáveis. Quando ativado, o LLM recebe
somente evidências estruturadas e deve citar arquivos, declarar lacunas e não
inventar comportamento. A demo pública não chama LLM e não expõe chave alguma.

## Estrutura

```text
app/
  database.py       cache e histórico em SQLite
  extractor.py      análise AST e classificação de camadas
  generator.py      Markdown, OpenAPI e síntese opcional
  github_client.py  leitura limitada do GitHub e de diretórios locais
  main.py           API FastAPI
  service.py        orquestração
cli.py
streamlit_app.py
docs/
  index.html        demo estática conectada ao GitHub
  screenshots/
examples/sample_api/
tests/
Dockerfile
```

## Testes

```bash
python -m unittest discover -s tests -v
```

Os testes cobrem extração de rotas com prefixos, schemas, tabela SQL,
autenticação, integração externa, variável de ambiente, erro HTTP, geração de
Markdown/OpenAPI, análise parcial com sintaxe inválida, persistência e API.

## Limitações e próximos passos

- O MVP é focado em Python, FastAPI e Flask.
- Rotas geradas dinamicamente podem não ser identificadas por análise estática.
- Prefixos de routers importados de outros módulos nem sempre podem ser
  resolvidos sem uma análise de grafo mais completa.
- A classificação de camadas é provável, não uma verdade arquitetural absoluta.
- O OpenAPI gerado é um rascunho e precisa de revisão antes de virar contrato.
- Repositórios privados exigem autorização adequada do GitHub.
- Próximos passos naturais: JavaScript/TypeScript, Java/Spring, GitHub App,
  comparação entre commits, comentários em pull requests e fila assíncrona.

## Tecnologias

Python, AST, FastAPI, Pydantic, SQLite, Streamlit, GitHub REST API, Markdown,
OpenAPI, HTML, CSS e JavaScript.

## Autor

**Matheus Brasil** — Analista de Suporte N2 · Governança de TI · Foco em IA

- Portfólio: https://math4ez.github.io/Portfolio-PRINCIPAL/
- LinkedIn: https://www.linkedin.com/in/matheus-brasil-8a0528203
- GitHub: https://github.com/math4ez
