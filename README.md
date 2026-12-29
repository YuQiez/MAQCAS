# MACQAS — Multi-Agent Code Quality Assurance System (Iteration 1: Basic Reviewer MVP)

MACQAS is a Python 3.10+ asynchronous Pull Request security review service built on FastAPI, Pydantic v2, HTTPX, and Redis.

## Scope & Architecture (Iteration 1)

- **GitHub Pull Requests Only:** Listens for GitHub `pull_request` webhooks (`opened`, `synchronize`, `reopened`) verified via HMAC-SHA256 (`X-Hub-Signature-256`) and interacts exclusively through the GitHub REST API with least-privilege permissions (`contents:read`, `pull_requests:write`). No local repository cloning and no dynamic code execution.
- **Deterministic Inference:** Uses an OpenAI-compatible commercial AI HTTPX adapter locked to `temperature = 0.0`, `do_sample = false`, and fixed random seeds (`seed = 42` by default).
- **OWASP Top 10 / CWE Security Agent:** Evaluates normalized unified diffs and static Python AST enclosing-symbol annotations against OWASP Top 10 (2021) and CWE categories, returning validated structured JSON (`finding`, `file`, `line_range`, `severity`, `confidence`, `cwe_id`, `owasp_category`, `evidence`, `remediation`).
- **Privacy, Budget & Concurrency Guarantees:**
  - `CR_07`: Strict `100,000`-token budget cap per PR review with deterministic line-boundary truncation.
  - `CR_08`: Bounded concurrency supporting up to `50` concurrent PR reviews per instance (`asyncio.Semaphore(50)`).
  - `CR_09`: Strictly ephemeral in-memory PR diff/content handling with guaranteed session cleanup inside a `finally` block on completion or failure.
- **Zero External Runtime Bloat:** Pure Python runtime — no embedded Node.js runner and no SonarQube dependency.

## Project Structure

```text
src/
├── config/          # Pydantic v2 settings, deterministic flags, CR_07/CR_08 caps
├── ingestion/       # FastAPI POST /webhooks/github (HMAC-SHA256) + Redis/in-memory queue
├── parser/          # GitHub REST client, diff parser, static AST normalizer, token budgeting
├── agents/          # OWASP/CWE Security Agent, structured JSON schema, deterministic LLM adapter
├── fulfillment/     # Deterministic Markdown formatter & GitHub PR commenter
├── orchestrator/    # Bounded concurrent runner & guaranteed finally ephemeral cleanup (CR_09)
└── main.py          # FastAPI app factory & lifespan wiring
tests/               # Unit and integration tests with mocked GitHub, Redis queue, and LLM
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
- `LLM_API_KEY`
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
docker build -t macqas:iter1 .
docker run --rm -p 8000:8000 --env-file .env macqas:iter1
```
