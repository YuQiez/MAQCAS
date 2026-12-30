# MACQAS: Multi-Agent Code Quality Assurance System

MACQAS is a GitHub-integrated, event-driven automated code quality assurance system powered by deterministic Multi-Agent Large Language Model (MALLM) debate and hybrid consensus. It pairs a **Python 3.10+ / FastAPI + Redis** core review microservice with a decoupled **Laravel** System Dashboard and PR Action Center.

## System Architecture

```text
GitHub Pull Request Webhooks (HMAC-SHA256)          Human Developers & Project Leads
            │                                                     │
            ▼                                                     ▼
┌─────────────────────────────────────────────┐     ┌───────────────────────────────────────────┐
│ Python / FastAPI Core Microservice (`src/`) │     │ Decoupled Laravel Dashboard (`dashboard/`)│
│ 1. Ingestion (`src/ingestion/`) + Redis     │◄────┤ - Real GitHub OAuth (read:user repo)      │
│ 2. Diff/AST & Repo Context (`src/parser/`)  │     │ - Repository Picker & MACQAS Init         │
│ 3. MALLM Debate (`src/agents/`,             │     │ - Per-Repo PR Dashboard & Action Center   │
│    `src/orchestrator/`)                     │     │   (Run AI Review, Comment, Approve/Req,   │
│ 4. Hybrid Consensus (`src/consensus/`)      │     │    Merge w/ Critical Guard, Close/Reopen) │
│ 5. GitHub Fulfillment (`src/fulfillment/`)  │     │ - PR Audit Trail & Human Finding Actions  │
│ 6. Internal REST API `/api/v1/*`            │     │ - System Observability & Consensus Config │
└─────────────────────────────────────────────┘     └───────────────────────────────────────────┘
      Bearer <MACQAS_INTERNAL_API_TOKEN> (Non-PII, Diff-Scrubbed JSON Only — CR_06 / CR_09)
```

## Key Architectural Guarantees & Constraints

- **GitHub Pull Requests Only (`CR_02`):** Listens for `pull_request` webhooks (`opened`, `synchronize`, `reopened`) verified via HMAC-SHA256 (`X-Hub-Signature-256`) with `X-GitHub-Delivery` idempotency deduplication, and supports on-demand PR reviews and human-initiated GitHub PR actions via the GitHub REST API (`contents:read`, `pull_requests:write`, user OAuth `read:user repo`). No local repository cloning and no dynamic code execution (`CR_04`).
- **Deterministic Inference (`CR_03`):** All LLM calls execute with `temperature = 0.0`, greedy decoding (`do_sample = false`), and fixed random seeds (`seed = 42`), supporting both OpenAI-compatible commercial APIs and local Ollama endpoints (`LLM_PROVIDER=ollama`).
- **Branch-Scoped Repository Initialization & SQLite Persistence (`CR_09`):** Initializes any `(owner/repo, branch)` via GitHub's Git Trees and manifest REST endpoints to capture only `.py` file paths, package layout, and dependency names from `pyproject.toml`/`requirements.txt`—never storing raw `.py` source code, raw diffs, or user OAuth tokens. Sanitized repository profiles and scrubbed audit/debate records persist across FastAPI and Docker restarts in SQLite (`MACQAS_STATE_DB_PATH`, default `data/macqas_state.db`, mounted via `./data:/app/data`).
- **Multi-Agent Debate & Hybrid Consensus:**
  - **Round 1 (Independent Analysis):** `SecurityAgent` (OWASP Top 10 / CWE), `PerformanceAgent`, and `CleanCodeAgent` analyze normalized diff hunks, static Python AST scopes, and the sanitized repository context profile concurrently.
  - **Round 2+ (Cross-Examination):** Broadcasts peer claims for structured JSON corroborations, rebuttals, and counter-evidence, converging when no new claims/rebuttals appear OR max confidence shift `<= 0.1` (hard-capped at **3 rounds**).
  - **Consensus & Human-in-the-Loop Gate (`CR_05`):** Claim clustering (`>= 0.8`) → confidence × specialization weighted voting (`>= 0.7`) → deterministic `MetaAgent` tie-breaking on split votes → confidence routing (`>= 0.8` auto-post inline GitHub PR comment with audit link, `0.5–<0.8` flag for human Approve & Post / Dismiss, `< 0.5` discard).
- **Resource & Privacy Boundaries:**
  - `CR_06`: Backend secrets (`LLM_API_KEY`, `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, `MACQAS_INTERNAL_API_TOKEN`) are environment-managed only and never exposed or editable through the dashboard UI/API. User GitHub OAuth tokens are stored only in encrypted Laravel server-side sessions.
  - `CR_07`: Strict `100,000`-token aggregate budget cap per PR review across all debate rounds.
  - `CR_08`: Bounded concurrency up to `50` simultaneous PR reviews per instance, targeting median latency `<= 2 min` and p95 latency `<= 5 min`.
  - `CR_09`: Ephemeral in-memory PR diff/source handling wiped in `finally` blocks; Laravel and audit trails receive non-PII, diff-scrubbed metadata only.

## Internal FastAPI REST API (`/api/v1/*`)

All internal dashboard endpoints require `Authorization: Bearer <MACQAS_INTERNAL_API_TOKEN>`:

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/v1/repos/initialize` | `POST` | Initialize a GitHub `(repo, branch)` via REST API into a persistent sanitized `RepositoryContextProfile` in SQLite (no raw source or OAuth token persisted). |
| `/api/v1/repos` | `GET` | List initialized repositories/branches and their sanitized Python stack context (supports `?repo=owner/repo`). |
| `/api/v1/repos/{owner}/{repo}` | `GET` | Retrieve a single repository's sanitized context profile (supports `?branch=<name>`). |
| `/api/v1/dashboard/hub` | `GET` | Webhook listener status, active concurrency (`/ 50`), median/p95 latency, PRs analyzed today, webhook feed, and recent PRs (supports `?repo=owner/repo`). |
| `/api/v1/repos/{owner}/{repo}/prs/{pr_number}/review` | `POST` | Launch an asynchronous multi-agent consensus review (`202 Accepted` with `review_id`) for live progress streaming. |
| `/api/v1/reviews/{review_id}/progress` | `GET` | Live review stage (`queued` → `completed`/`failed`), step index, percentage, active agents, elapsed seconds, and live debate events. |
| `/api/v1/repos/{owner}/{repo}/prs/{pr_number}/progress` | `GET` | Latest active or recently completed review progress snapshot for a specific PR. |
| `/api/v1/reviews/{review_id}/audit` | `GET` | Non-PII, diff-scrubbed PR header, full readable debate transcript (`round_1`, `cross_examination`, `consensus`, `meta_arbitration`), and verdict summary. |
| `/api/v1/reviews/{review_id}/findings/{finding_id}/post` | `POST` | Approve a `0.5–0.8` human-review finding and post it to GitHub (inline with safe summary fallback). |
| `/api/v1/reviews/{review_id}/findings/{finding_id}/dismiss` | `POST` | Dismiss a human-review finding in the consensus audit trail. |
| `/api/v1/observability` | `GET` | Median (`<= 2 min`) & p95 (`<= 5 min`) latency SLAs, token usage vs. `100,000` cap, Agent Agreement Matrix, and Cohen's kappa (supports `?repo=owner/repo`). |
| `/api/v1/config/consensus` | `GET` / `PUT` | Read or update non-secret model/provider selection, agent personas, thresholds, max debate rounds (`<= 3`), and agent weights. |

## GitHub OAuth App Setup

To enable real GitHub sign-in, repository discovery, and human-initiated PR actions (comment, review, merge, close/reopen):

1. Go to GitHub → **Settings** → **Developer settings** → **OAuth Apps** → **New OAuth App**.
2. Set:
   - **Application name:** `MACQAS Dashboard`
   - **Homepage URL:** `http://127.0.0.1:8001` (or `http://localhost:8080` when using Docker Compose)
   - **Authorization callback URL:** `http://127.0.0.1:8001/auth/github/callback` (or `http://localhost:8080/auth/github/callback`)
3. Click **Register application**, generate a **Client Secret**, and copy both into `dashboard/.env`:
   ```env
   GITHUB_CLIENT_ID=<your-oauth-client-id>
   GITHUB_CLIENT_SECRET=<your-oauth-client-secret>
   GITHUB_REDIRECT_URI=http://127.0.0.1:8001/auth/github/callback
   ```
4. Never commit `.env` or `dashboard/.env`. In `APP_ENV=local` without OAuth credentials set, the login page provides a local stub fallback.

## Quick Start

### 1. Configure Environment Variables

```bash
cp .env.example .env
cp dashboard/.env.example dashboard/.env
```

Set the same `MACQAS_INTERNAL_API_TOKEN` in both `.env` and `dashboard/.env`, and configure `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, and `LLM_API_KEY` in `.env`.

### 2. Run Locally (Python Core + Laravel Dashboard)

```bash
# Terminal 1: Python/FastAPI Core Review Service
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn src.main:app --host 127.0.0.1 --port 8000

# Terminal 2: Decoupled Laravel Dashboard
cd dashboard
composer install
php artisan serve --host=127.0.0.1 --port=8001
```

Open `http://127.0.0.1:8001/login`, sign in with GitHub, select a repository on `/repositories`, initialize it into MACQAS, and open its Per-Repository PR Dashboard & Action Center.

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
