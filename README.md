# MACQAS: Multi-Agent Code Quality Assurance System

MACQAS is a GitHub-integrated, event-driven automated code quality assurance system powered by deterministic Multi-Agent Large Language Model (MALLM) debate and hybrid consensus. It pairs a **Python 3.10+ / FastAPI + Redis** core review microservice with a decoupled **Laravel** System Dashboard and management interface.

## System Architecture

```text
GitHub Pull Request Webhooks (HMAC-SHA256)
            │
            ▼
┌──────────────────────────────────────────────────────────┐
│  Python / FastAPI Core Review Microservice (`src/`)      │
│  1. Data Ingestion (`src/ingestion/`) + Redis Queue      │
│  2. Diff Parsing & AST Normalization (`src/parser/`)     │
│  3. MALLM Orchestration & Debate (`src/agents/`,         │
│     `src/orchestrator/`) — Security, Performance, Clean  │
│  4. Hybrid Consensus & Arbitration (`src/consensus/`)    │
│  5. GitHub REST Fulfillment (`src/fulfillment/`)         │
│  6. Internal REST API `/api/v1/*` (`src/dashboard/`)     │
└──────────────────────────▲───────────────────────────────┘
                           │ Authorization: Bearer <MACQAS_INTERNAL_API_TOKEN>
                           │ (Non-PII, Diff-Scrubbed JSON Only — CR_06 / CR_09)
┌──────────────────────────▼───────────────────────────────┐
│  Decoupled Laravel System Dashboard (`dashboard/`)       │
│  - GitHub OAuth Login Stub & Role Access (Dev / Lead)    │
│  - Main Dashboard Hub (Stats, Webhook Feed, Recent PRs)  │
│  - PR Audit Trail (Debate Accordion, Meta-Agent Panel)   │
│  - System Observability (Latency SLAs, Tokens, Kappa)    │
│  - AI & Consensus Config (Personas, Thresholds, temp=0)  │
└──────────────────────────────────────────────────────────┘
```

## Key Architectural Guarantees & Constraints

- **GitHub Pull Requests Only:** Listens for `pull_request` webhooks (`opened`, `synchronize`, `reopened`) verified via HMAC-SHA256 (`X-Hub-Signature-256`) with `X-GitHub-Delivery` idempotency deduplication. Interacts solely via the GitHub REST API with least-privilege permissions (`contents:read`, `pull_requests:write`). No local repository cloning and no dynamic code execution (`CR_04`).
- **Deterministic Inference (`CR_03`):** All LLM calls execute with `temperature = 0.0`, greedy decoding (`do_sample = false`), and fixed random seeds (`seed = 42`), supporting both OpenAI-compatible commercial APIs and local Ollama endpoints (`LLM_PROVIDER=ollama`).
- **Multi-Agent Debate & Hybrid Consensus:**
  - **Round 1 (Independent Analysis):** `SecurityAgent` (OWASP Top 10 / CWE), `PerformanceAgent`, and `CleanCodeAgent` analyze normalized diff hunks and static Python AST scopes concurrently.
  - **Round 2+ (Cross-Examination):** Broadcasts peer claims for structured JSON corroborations, rebuttals, and counter-evidence, stopping early upon convergence (no new claims/rebuttals OR max confidence shift `<= 0.1`), hard-capped at **3 rounds**.
  - **Consensus & Arbitration:** Claim clustering (`>= 0.8` similarity) → confidence × specialization weighted voting (`>= 0.7` accept) → deterministic `MetaAgent` tie-breaking on split votes → confidence routing (`>= 0.8` auto-post inline GitHub PR comment with dashboard audit link, `0.5` to `< 0.8` flag for human review, `< 0.5` discard).
- **Resource & Privacy Boundaries:**
  - `CR_06`: Secrets (`LLM_API_KEY`, `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, `MACQAS_INTERNAL_API_TOKEN`) are environment-managed only and never exposed or editable through the dashboard UI/API.
  - `CR_07`: Strict `100,000`-token aggregate budget cap per PR review across all debate rounds.
  - `CR_08`: Bounded concurrency up to `50` simultaneous PR reviews per instance, targeting median latency `<= 2 min` and p95 latency `<= 5 min`.
  - `CR_09`: Ephemeral in-memory PR diff/source handling wiped in `finally` blocks; Laravel and audit trails receive non-PII, diff-scrubbed metadata only.

## Internal FastAPI REST API (`/api/v1/*`)

All internal dashboard endpoints require `Authorization: Bearer <MACQAS_INTERNAL_API_TOKEN>`:

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/v1/dashboard/hub` | `GET` | Webhook listener status, active concurrency (`/ 50`), median/p95 latency, PRs analyzed today, live webhook feed, and recent PRs. |
| `/api/v1/reviews/{review_id}/audit` | `GET` | Non-PII, diff-scrubbed PR header, verdict summary, line-level comment map, debate transcript, and conditional Meta-Agent arbitration rationale. |
| `/api/v1/observability` | `GET` | Median (`<= 2 min`) & p95 (`<= 5 min`) latency SLAs, token usage vs. `100,000` cap, Agent Agreement Matrix, and Cohen's kappa (`>= 0.6` target). |
| `/api/v1/config/consensus` | `GET` / `PUT` | Read or update non-secret model/provider selection, agent personas, clustering/voting/routing thresholds, max debate rounds (`<= 3`), and agent weights. |

## Repository Structure

```text
.
├── src/
│   ├── config/          # Pydantic v2 settings, deterministic & CR_06–CR_09 guardrails
│   ├── ingestion/       # FastAPI webhook receiver (HMAC-SHA256 + idempotency) & Redis queue
│   ├── parser/          # GitHub REST client, unified diff line mapper & static Python AST normalizer
│   ├── agents/          # BaseAgent, deterministic cloud/Ollama client, Security/Performance/CleanCode agents
│   ├── orchestrator/    # DebateEngine (max 3 rounds), ephemeral SessionMemory & bounded runner
│   ├── consensus/       # Claim clustering, weighted voting, MetaAgent arbitration & scrubbed AuditStore
│   ├── fulfillment/     # Inline GitHub PR commenter, consensus formatter & safe summary fallback
│   ├── dashboard/       # Bearer-protected /api/v1 internal JSON REST API for Laravel
│   └── main.py          # FastAPI application factory & lifespan wiring
├── dashboard/           # Decoupled Laravel System Dashboard (MacqasClient, RBAC, 5 Blade screens)
├── tests/               # Python unit & integration tests (pytest)
├── Dockerfile           # Python/FastAPI microservice container
├── docker-compose.yml   # Full stack: Redis + FastAPI Core + Laravel Dashboard
├── pyproject.toml       # Python 3.10+ packaging & pytest config
└── .env.example         # Environment variable template (never commit .env)
```

## Quick Start

### 1. Configure Environment Variables

```bash
cp .env.example .env
cp dashboard/.env.example dashboard/.env
```

Set your credentials in `.env` (never commit `.env`):
- `GITHUB_TOKEN` (least-privilege: `contents:read`, `pull_requests:write`)
- `GITHUB_WEBHOOK_SECRET` (HMAC-SHA256 shared secret)
- `LLM_PROVIDER` (`openai_compatible` or `ollama`), `LLM_API_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`
- `MACQAS_INTERNAL_API_TOKEN` (must match in both `.env` and `dashboard/.env`)

### 2. Run Locally (Python Core + Laravel Dashboard)

```bash
# Core Python/FastAPI Review Service
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn src.main:app --host 0.0.0.0 --port 8000

# Decoupled Laravel Dashboard (in a second terminal)
cd dashboard
composer install
php artisan serve --host=0.0.0.0 --port=8080
```

### 3. Run Full Stack via Docker Compose

```bash
docker compose up --build
```

- FastAPI Core API & Health: `http://localhost:8000/health`
- Laravel System Dashboard: `http://localhost:8080/login`

## Running Tests

```bash
# Python backend unit & integration tests
.venv/bin/pytest -v

# Laravel dashboard feature tests
cd dashboard && php artisan test
```
