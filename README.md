# MACQAS — Multi-Agent Code Quality Assurance System (Iteration 2: Multi-Agent Team)

MACQAS is a Python 3.10+ asynchronous Pull Request code quality assurance service built on FastAPI, Pydantic v2, HTTPX, and Redis.

## Scope & Architecture (Iteration 2)

- **GitHub Pull Requests Only:** Listens for GitHub `pull_request` webhooks (`opened`, `synchronize`, `reopened`) verified via HMAC-SHA256 (`X-Hub-Signature-256`) and interacts exclusively through the GitHub REST API with least-privilege permissions (`contents:read`, `pull_requests:write`). No local repository cloning and no dynamic code execution.
- **Multi-Agent Team (`BaseAgent` + Unified Finding Schema):**
  - `SecurityAgent`: OWASP Top 10 (2021) & CWE-grounded static security reviewer with conservatism rubric.
  - `PerformanceAgent`: Algorithmic complexity, blocking I/O in async paths, inefficient data structures, and memory/concurrency reviewer.
  - `CleanCodeAgent`: PEP 8, modularity, function length/nesting, naming, and maintainability reviewer.
  - All agents share `BaseAgent` and emit line-range validated findings (`claim`, `file_path`, `line_start`, `line_end`, `severity`, `confidence`, `evidence`, `agent_role`).
- **Deterministic Inference (Cloud & Local Ollama):** `CommercialLLMClient` enforces `temperature = 0.0`, `do_sample = false`, and fixed random seeds (`seed = 42`) across both OpenAI-compatible cloud APIs (`LLM_PROVIDER=openai_compatible`) and native local Ollama endpoints (`LLM_PROVIDER=ollama` → `POST /api/chat`).
- **Ephemeral Stateful Memory (`SessionMemory`):** Stores normalized PR diffs and multi-agent findings strictly in memory during a review and wipes all transient data inside a `finally` block on completion or failure (`CR_09`).
- **Inline GitHub PR Review Fulfillment:** Posts a combined categorized summary (Security / Performance / Clean Code) alongside line-level inline PR review comments anchored to parsed right-side diff lines, with an automatic fallback to a general PR summary comment if GitHub rejects an inline line position.
- **Budget & Concurrency Guarantees:**
  - `CR_07`: Strict `100,000`-token aggregate cap per PR review across all active agents.
  - `CR_08`: Bounded concurrency supporting up to `50` concurrent PR reviews per instance (`asyncio.Semaphore(50)`).
  - `CR_09`: Ephemeral in-memory PR diff/content/finding cleanup guaranteed in `finally`.
- **Zero External Runtime Bloat:** Pure Python runtime — no embedded Node.js runner and no SonarQube dependency.

## Project Structure

```text
src/
├── config/          # Pydantic v2 settings, provider selection, deterministic & CR_07/CR_08 caps
├── ingestion/       # FastAPI POST /webhooks/github (HMAC-SHA256) + Redis/in-memory queue
├── parser/          # GitHub REST client (files, contents, PR reviews/comments), AST & diff parser
├── agents/          # BaseAgent, unified schemas, deterministic cloud/Ollama LLM client,
│                    # SecurityAgent, PerformanceAgent, CleanCodeAgent
├── fulfillment/     # Categorized multi-agent Markdown formatter, inline diff mapper & fallback commenter
├── orchestrator/    # Ephemeral SessionMemory, bounded concurrent multi-agent runner & CR_09 cleanup
└── main.py          # FastAPI app factory & lifespan wiring
tests/               # Unit and integration tests with mocked GitHub, Redis queue, and LLMs
```

## Local Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Edit `.env` with your local credentials (never commit `.env`):
- `GITHUB_WEBHOOK_SECRET`
- `GITHUB_TOKEN` (scoped strictly to `contents:read` and `pull_requests:write`)
- `LLM_PROVIDER` (`openai_compatible` or `ollama`), `LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`
- `REDIS_URL`

Run the FastAPI service:

```bash
uvicorn src.main:app --host 0.0.0.0 --port 8000
```

## Running Tests

```bash
pytest -v
```

## Docker Build & Run

```bash
docker build -t macqas:iter2 .
docker run --rm -p 8000:8000 --env-file .env macqas:iter2
```
