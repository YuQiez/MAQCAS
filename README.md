# MACQAS — Multi-Agent Code Quality Assurance System (Iteration 3: Dashboard & Consensus)

MACQAS is a Python 3.10+ asynchronous Pull Request code quality assurance service built on FastAPI, Pydantic v2, HTTPX, and Redis.

## Scope & Architecture (Iteration 3)

- **GitHub Pull Requests Only:** Listens for GitHub `pull_request` webhooks (`opened`, `synchronize`, `reopened`) verified via HMAC-SHA256 (`X-Hub-Signature-256`) and interacts exclusively through the GitHub REST API with least-privilege permissions (`contents:read`, `pull_requests:write`). No local repository cloning and no dynamic code execution.
- **Multi-Agent Debate & Cross-Examination (`DebateEngine`):**
  - **Round 1 (Independent Analysis):** `SecurityAgent` (OWASP Top 10 / CWE), `PerformanceAgent`, and `CleanCodeAgent` analyze the normalized PR diff concurrently.
  - **Round 2+ (Cross-Examination):** Peers review each other's claims and issue structured JSON corroborations, rebuttals, and counter-evidence referencing `claim_id`.
  - **Convergence Check:** Terminates early when no new claims/rebuttals appear OR no agent's confidence shifts by `> 0.1`, capped at **max 3 rounds** to protect the `100,000`-token budget (`CR_07`).
- **Consensus & Arbitration Engine (`src/consensus/`):**
  - **Claim Clustering:** Groups claims sharing file/line location and normalized description similarity `>= 0.8` via an injectable offline similarity scorer.
  - **Weighted Voting:** Weights votes by `confidence × specialization_weight` (accept `>= 0.7`, reject clearly below threshold).
  - **Meta-Agent Arbitration:** Deterministic `MetaAgent` tie-breaker resolves split/borderline votes with a binding `accept`/`reject` verdict and rationale.
  - **Confidence Routing:** `>= 0.8` auto-posts inline GitHub PR review comments (with fallback to summary on API rejection); `0.5` to `< 0.8` flags for human review; `< 0.5` discards.
- **Non-PII, Diff-Scrubbed Audit Trail (`CR_09`):** Ephemeral PR diffs and source code are always wiped in `finally`; audit records persist only scrubbed metadata, debate rounds, votes, arbitration rationale, and routing outcomes.
- **System Dashboard UI & Config API (`src/dashboard/`):**
  - `/dashboard/login` — GitHub OAuth flow stub for Project Lead access.
  - `/dashboard` — Main Dashboard Hub (live webhook feed, recent PR summaries, median latency `<= 2 min` SLA badge, active concurrent reviews `/ 50`).
  - `/dashboard/pr/{audit_id}` — PR Audit Trail View (Branch A): header, verdict summary, line-level comment map, expandable debate accordion, conditional Meta-Agent arbitration panel.
  - `/dashboard/observability` — System Observability View (Branch B): latency SLA, throughput, concurrency, token budget utilization.
  - `/dashboard/config` & `GET/PUT /api/dashboard/config` — Live AI & Consensus tuning (thresholds, cutoffs, max debate rounds, agent weights, model/provider) without exposing raw secrets.
- **Deterministic Inference & Zero Runtime Bloat:** `temperature = 0.0`, `do_sample = false`, fixed `seed = 42` for both OpenAI-compatible cloud APIs and local Ollama endpoints (`LLM_PROVIDER=ollama`). Pure Python — no embedded Node.js runner and no SonarQube dependency.

## Local Setup & Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
pytest -v
uvicorn src.main:app --host 0.0.0.0 --port 8000
```
