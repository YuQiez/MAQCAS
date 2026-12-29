"""Lightweight server-rendered HTML templates for the MACQAS System Dashboard (no Node.js)."""

from __future__ import annotations

import html
from typing import Any

from src.consensus.audit import (
    ConsensusAuditRecord,
    ObservabilityMetrics,
    WebhookActivityEvent,
)

BASE_CSS = """\
:root {
  --bg: #0f172a;
  --panel: #1e293b;
  --border: #334155;
  --text: #e2e8f0;
  --muted: #94a3b8;
  --accent: #38bdf8;
  --ok: #22c55e;
  --warn: #f59e0b;
  --danger: #ef4444;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}
nav {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0.9rem 1.5rem;
  background: var(--panel);
  border-bottom: 1px solid var(--border);
}
nav a {
  color: var(--text);
  text-decoration: none;
  margin-right: 1rem;
  font-weight: 500;
}
nav a:hover { color: var(--accent); }
.brand { font-weight: 700; color: var(--accent); margin-right: 1.5rem; }
.container { max-width: 1180px; margin: 1.5rem auto; padding: 0 1.25rem; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem; margin-bottom: 1.25rem; }
.card {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1rem 1.25rem;
  margin-bottom: 1rem;
}
.metric-label { font-size: 0.8rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
.metric-value { font-size: 1.6rem; font-weight: 700; margin-top: 0.25rem; }
.badge {
  display: inline-block;
  padding: 0.15rem 0.55rem;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
}
.badge-ok { background: rgba(34,197,94,0.18); color: var(--ok); }
.badge-warn { background: rgba(245,158,11,0.18); color: var(--warn); }
.badge-danger { background: rgba(239,68,68,0.18); color: var(--danger); }
.badge-info { background: rgba(56,189,248,0.18); color: var(--accent); }
table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
th, td { text-align: left; padding: 0.65rem 0.75rem; border-bottom: 1px solid var(--border); }
th { color: var(--muted); font-weight: 600; }
a.link { color: var(--accent); text-decoration: none; }
a.link:hover { text-decoration: underline; }
details {
  background: rgba(15, 23, 42, 0.55);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.7rem 1rem;
  margin-bottom: 0.75rem;
}
summary { cursor: pointer; font-weight: 600; }
.btn {
  display: inline-block;
  background: var(--accent);
  color: #0f172a;
  font-weight: 700;
  border: none;
  border-radius: 8px;
  padding: 0.6rem 1.1rem;
  cursor: pointer;
  text-decoration: none;
}
.btn-secondary {
  background: transparent;
  color: var(--text);
  border: 1px solid var(--border);
}
input, select {
  width: 100%;
  background: #0f172a;
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.5rem 0.65rem;
  margin-top: 0.25rem;
}
label { display: block; font-size: 0.88rem; color: var(--muted); margin-bottom: 0.75rem; }
.bar-track { background: #0f172a; border-radius: 999px; height: 12px; overflow: hidden; border: 1px solid var(--border); }
.bar-fill { background: var(--accent); height: 100%; }
"""


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _layout(title: str, body: str, session: dict[str, Any]) -> str:
    if session.get("authenticated"):
        auth_controls = (
            f'<span class="badge badge-ok">Project Lead: {_esc(session.get("user"))}</span> '
            '<form method="post" action="/dashboard/logout" style="display:inline">'
            '<button class="btn btn-secondary" style="padding:0.25rem 0.6rem;margin-left:0.5rem" type="submit">Sign out</button>'
            "</form>"
        )
    else:
        auth_controls = '<a class="btn" style="padding:0.35rem 0.8rem" href="/dashboard/login">GitHub OAuth Login</a>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{_esc(title)} — MACQAS Dashboard</title>
  <style>{BASE_CSS}</style>
</head>
<body>
  <nav>
    <div>
      <span class="brand">MACQAS</span>
      <a href="/dashboard">Hub</a>
      <a href="/dashboard/observability">Observability</a>
      <a href="/dashboard/config">AI &amp; Consensus Config</a>
    </div>
    <div>{auth_controls}</div>
  </nav>
  <main class="container">{body}</main>
</body>
</html>"""


def render_login_page(oauth_client_id: str, session: dict[str, Any]) -> str:
    body = f"""
    <section class="card" style="max-width:520px;margin:3rem auto;">
      <h1>MACQAS Project Lead Sign-In</h1>
      <p style="color:var(--muted)">
        Authenticate via the GitHub OAuth flow stub to manage consensus thresholds, inspect
        scrubbed PR audit trails, and monitor live multi-agent reviews.
      </p>
      <p style="font-size:0.85rem;color:var(--muted)">
        OAuth Client ID: <code>{_esc(oauth_client_id)}</code> (GitHub OAuth Stub)
      </p>
      <a class="btn" href="/dashboard/auth/github">Sign in with GitHub (Project Lead)</a>
    </section>
    """
    return _layout("Login", body, session)


def render_dashboard_hub(
    metrics: ObservabilityMetrics,
    audits: list[ConsensusAuditRecord],
    events: list[WebhookActivityEvent],
    session: dict[str, Any],
) -> str:
    sla_badge = (
        '<span class="badge badge-ok">Within SLA (&lt;= 2 min)</span>'
        if metrics.latency_within_sla
        else '<span class="badge badge-danger">Above 2 min SLA</span>'
    )

    pr_rows = "".join(
        f"""
        <tr>
          <td><a class="link" href="/dashboard/pr/{_esc(a.audit_id)}">{_esc(a.repo_full_name)}#{a.pr_number}</a></td>
          <td><code>{_esc(a.head_sha[:7])}</code></td>
          <td>{a.debate_rounds_executed}</td>
          <td><span class="badge badge-ok">{a.auto_posted_count} auto</span>
              <span class="badge badge-warn">{a.human_review_count} review</span>
              <span class="badge badge-info">{a.discarded_count} disc</span></td>
          <td>{a.total_tokens_used:,}</td>
          <td>{a.latency_seconds:.2f}s</td>
          <td><a class="link" href="/dashboard/pr/{_esc(a.audit_id)}">Inspect Audit Trail &rarr;</a></td>
        </tr>
        """
        for a in audits
    ) or '<tr><td colspan="7" style="color:var(--muted)">No PR reviews recorded yet.</td></tr>'

    event_rows = "".join(
        f"""
        <tr>
          <td><code>{_esc(e.timestamp.strftime("%H:%M:%S UTC"))}</code></td>
          <td>{_esc(e.event_type)}/{_esc(e.action or "-")}</td>
          <td>{_esc(e.repo_full_name or "-")}{f"#{e.pr_number}" if e.pr_number else ""}</td>
          <td><span class="badge {'badge-ok' if e.status == 'enqueued' else ('badge-danger' if e.status == 'rejected' else 'badge-warn')}">{_esc(e.status)}</span></td>
          <td>{_esc(e.reason)}</td>
        </tr>
        """
        for e in events
    ) or '<tr><td colspan="5" style="color:var(--muted)">No webhook activity yet.</td></tr>'

    body = f"""
    <h1>MACQAS Main Dashboard Hub</h1>
    <section class="grid">
      <div class="card">
        <div class="metric-label">Median Review Latency</div>
        <div class="metric-value">{metrics.median_latency_seconds:.2f}s</div>
        <div style="margin-top:0.35rem">{sla_badge}</div>
      </div>
      <div class="card">
        <div class="metric-label">Active Concurrent Reviews (CR_08)</div>
        <div class="metric-value">{metrics.active_concurrent_reviews} / {metrics.max_concurrent_reviews}</div>
        <div style="margin-top:0.35rem"><span class="badge badge-info">Bounded Instance Pool</span></div>
      </div>
      <div class="card">
        <div class="metric-label">Total Reviews Completed</div>
        <div class="metric-value">{metrics.total_reviews}</div>
        <div style="margin-top:0.35rem;color:var(--muted);font-size:0.85rem">Meta-Arbitrations: {metrics.total_meta_arbitrations}</div>
      </div>
      <div class="card">
        <div class="metric-label">Avg Token Budget Usage (CR_07)</div>
        <div class="metric-value">{metrics.avg_tokens_used:,.0f} / {metrics.token_budget_limit:,}</div>
        <div style="margin-top:0.35rem;color:var(--muted);font-size:0.85rem">{metrics.token_utilization_pct:.1f}% utilization</div>
      </div>
    </section>

    <section class="card">
      <h2>Recent PR Summaries</h2>
      <table>
        <thead>
          <tr><th>Pull Request</th><th>Commit</th><th>Rounds</th><th>Routing</th><th>Tokens</th><th>Latency</th><th>Audit Trail</th></tr>
        </thead>
        <tbody id="recent-prs-body">{pr_rows}</tbody>
      </table>
    </section>

    <section class="card">
      <h2>Live Webhook Activity Feed</h2>
      <table>
        <thead>
          <tr><th>Time</th><th>Event</th><th>Target</th><th>Status</th><th>Detail</th></tr>
        </thead>
        <tbody id="webhook-feed-body">{event_rows}</tbody>
      </table>
    </section>
    <script>
      async function refreshHub() {{
        try {{
          const res = await fetch('/api/dashboard/overview');
          if (!res.ok) return;
          window.__macqasLatestOverview = await res.json();
        }} catch (_err) {{}}
      }}
      setInterval(refreshHub, 15000);
    </script>
    """
    return _layout("Dashboard Hub", body, session)


def render_pr_audit_trail(
    audit: ConsensusAuditRecord,
    session: dict[str, Any],
) -> str:
    comment_map_rows = "".join(
        f"""
        <tr>
          <td><code>{_esc(d.file_path)}:L{d.line_start}-L{d.line_end}</code></td>
          <td><span class="badge badge-info">{_esc(d.severity.value.upper())}</span></td>
          <td>{_esc(d.claim)}</td>
          <td><code>{_esc(d.final_verdict.upper())}</code></td>
          <td>{d.consensus_confidence * 100:.0f}%</td>
          <td><span class="badge {'badge-ok' if d.routing.value == 'auto_post_inline' else ('badge-warn' if d.routing.value == 'human_review' else 'badge-danger')}">{_esc(d.routing.value)}</span></td>
          <td>{_esc(d.rationale)}</td>
        </tr>
        """
        for d in audit.decisions
    ) or '<tr><td colspan="7" style="color:var(--muted)">No findings recorded for this pull request.</td></tr>'

    debate_accordions = "".join(
        f"""
        <details {'open' if rd.round_number == 1 else ''}>
          <summary>
            Round {rd.round_number} &mdash; New Claims: {rd.new_claims_count},
            Corroborations: {rd.corroborations_count}, Rebuttals: {rd.rebuttals_count},
            Max Confidence Shift: {rd.max_confidence_shift:.3f}, Tokens: {rd.tokens_estimated:,}
          </summary>
          <p style="color:var(--muted);margin:0.5rem 0">{_esc(rd.convergence_reason or 'Cross-examination in progress.')}</p>
          {''.join(
              f'<div style="padding:0.4rem 0;border-top:1px solid var(--border)">'
              f'<strong>{_esc(r.reviewer_role.value)}</strong> &rarr; <code>{_esc(r.claim_id)}</code> '
              f'<span class="badge badge-info">{_esc(r.stance.value)}</span> '
              f'(conf {r.adjusted_confidence * 100:.0f}%): {_esc(r.rationale)}</div>'
              for r in rd.responses
          ) or '<div style="color:var(--muted)">Independent analysis round (no peer rebuttals yet).</div>'}
        </details>
        """
        for rd in audit.debate_transcript
    ) or '<p style="color:var(--muted)">No debate rounds captured.</p>'

    arbitrated_decisions = [d for d in audit.decisions if d.arbitration is not None]
    if arbitrated_decisions:
        arb_cards = "".join(
            f"""
            <div style="padding:0.75rem;border:1px solid var(--border);border-radius:8px;margin-bottom:0.65rem;">
              <div><strong>{_esc(d.cluster_id)}</strong> &mdash; <code>{_esc(d.file_path)}:L{d.line_start}-L{d.line_end}</code>
              &nbsp;<span class="badge {'badge-ok' if d.arbitration.verdict == 'accept' else 'badge-danger'}">Meta-Agent: {_esc(d.arbitration.verdict.upper())}</span>
              &nbsp;Final Confidence: <strong>{d.arbitration.final_confidence * 100:.0f}%</strong></div>
              <p style="margin:0.4rem 0 0;color:var(--muted)">{_esc(d.arbitration.rationale)}</p>
            </div>
            """
            for d in arbitrated_decisions
            if d.arbitration is not None
        )
        meta_panel = f"""
        <section class="card" id="meta-agent-arbitration-panel">
          <h2>Meta-Agent Arbitration Panel ({len(arbitrated_decisions)} Tie-Break(s))</h2>
          {arb_cards}
        </section>
        """
    else:
        meta_panel = ""

    body = f"""
    <p><a class="link" href="/dashboard">&larr; Back to Dashboard Hub</a></p>
    <section class="card">
      <h1>PR Audit Trail: {_esc(audit.repo_full_name)}#{audit.pr_number}</h1>
      <p style="color:var(--muted)">
        Title: <strong>{_esc(audit.pr_title or '(untitled)')}</strong> |
        Commit: <code>{_esc(audit.head_sha[:7])}</code> |
        Audit ID: <code>{_esc(audit.audit_id)}</code> |
        Final Outcome: <span class="badge badge-info">{_esc(audit.final_routing_outcome)}</span>
      </p>
      <div class="grid" style="margin-top:1rem">
        <div class="card"><div class="metric-label">Auto-Posted (&gt;= 0.8)</div><div class="metric-value">{audit.auto_posted_count}</div></div>
        <div class="card"><div class="metric-label">Human Review (0.5–0.8)</div><div class="metric-value">{audit.human_review_count}</div></div>
        <div class="card"><div class="metric-label">Discarded (&lt; 0.5)</div><div class="metric-value">{audit.discarded_count}</div></div>
        <div class="card"><div class="metric-label">Tokens / Latency</div><div class="metric-value">{audit.total_tokens_used:,} / {audit.latency_seconds:.2f}s</div></div>
      </div>
      <p style="font-size:0.85rem;color:var(--muted)">
        Privacy Guarantee (<code>CR_09</code>): Raw PR source code and unified diffs were wiped in memory; this audit record stores non-PII, diff-scrubbed metadata only.
      </p>
    </section>

    <section class="card">
      <h2>Line-Level Comment Map &amp; Consensus Verdicts</h2>
      <table>
        <thead>
          <tr><th>Location</th><th>Severity</th><th>Claim</th><th>Verdict</th><th>Confidence</th><th>Routing</th><th>Rationale</th></tr>
        </thead>
        <tbody>{comment_map_rows}</tbody>
      </table>
    </section>

    {meta_panel}

    <section class="card">
      <h2>Debate Transcript Accordion ({audit.debate_rounds_executed} Round(s))</h2>
      <p style="color:var(--muted)">{_esc(audit.convergence_reason)}</p>
      {debate_accordions}
    </section>
    """
    return _layout(f"PR #{audit.pr_number} Audit Trail", body, session)


def render_observability_view(
    metrics: ObservabilityMetrics,
    session: dict[str, Any],
) -> str:
    pct = min(100.0, max(0.0, metrics.token_utilization_pct))
    body = f"""
    <h1>System Observability (Branch B)</h1>
    <section class="grid">
      <div class="card">
        <div class="metric-label">Median Latency vs 2-Min SLA</div>
        <div class="metric-value">{metrics.median_latency_seconds:.2f}s / {metrics.latency_sla_seconds:.0f}s</div>
        <div style="margin-top:0.4rem">
          <span class="badge {'badge-ok' if metrics.latency_within_sla else 'badge-danger'}">
            {'SLA Healthy' if metrics.latency_within_sla else 'SLA Breached'}
          </span>
        </div>
      </div>
      <div class="card">
        <div class="metric-label">Concurrency Pool (CR_08)</div>
        <div class="metric-value">{metrics.active_concurrent_reviews} / {metrics.max_concurrent_reviews}</div>
      </div>
      <div class="card">
        <div class="metric-label">Total Completed Reviews</div>
        <div class="metric-value">{metrics.total_reviews}</div>
      </div>
      <div class="card">
        <div class="metric-label">Meta-Agent Arbitrations</div>
        <div class="metric-value">{metrics.total_meta_arbitrations}</div>
      </div>
    </section>

    <section class="card">
      <h2>Token Budget Usage (CR_07 Cap: {metrics.token_budget_limit:,} Tokens)</h2>
      <p>Average Tokens / PR: <strong>{metrics.avg_tokens_used:,.1f}</strong> | Peak Tokens / PR: <strong>{metrics.max_tokens_used:,}</strong> ({pct:.1f}% avg utilization)</p>
      <div class="bar-track"><div class="bar-fill" style="width:{pct:.1f}%"></div></div>
    </section>

    <section class="card">
      <h2>Consensus Routing Breakdown</h2>
      <table>
        <thead><tr><th>Tier</th><th>Threshold</th><th>Total Findings</th></tr></thead>
        <tbody>
          <tr><td>Auto-Posted Inline</td><td>&gt;= 0.80</td><td>{metrics.total_auto_posted}</td></tr>
          <tr><td>Flagged for Human Review</td><td>0.50 to &lt; 0.80</td><td>{metrics.total_human_review}</td></tr>
          <tr><td>Discarded / Rejected</td><td>&lt; 0.50</td><td>{metrics.total_discarded}</td></tr>
        </tbody>
      </table>
    </section>
    """
    return _layout("System Observability", body, session)


def render_config_view(
    config_payload: dict[str, Any],
    session: dict[str, Any],
) -> str:
    weights = config_payload.get("agent_weights", {})
    body = f"""
    <h1>AI &amp; Consensus Configuration</h1>
    <section class="card">
      <p style="color:var(--muted)">
        Tune consensus thresholds, routing cutoffs, debate round caps, agent weights, and model selection.
        Secrets (API keys, GitHub tokens, webhook secrets) are never exposed by this view.
      </p>
      <form id="macqas-config-form">
        <div class="grid">
          <label>Consensus Voting Threshold (default 0.7)
            <input name="consensus_threshold" type="number" step="0.05" min="0" max="1" value="{_esc(config_payload['consensus_threshold'])}" />
          </label>
          <label>Claim Similarity Threshold (default 0.8)
            <input name="similarity_threshold" type="number" step="0.05" min="0" max="1" value="{_esc(config_payload['similarity_threshold'])}" />
          </label>
          <label>Auto-Post Cutoff (default 0.8)
            <input name="auto_post_threshold" type="number" step="0.05" min="0" max="1" value="{_esc(config_payload['auto_post_threshold'])}" />
          </label>
          <label>Human Review Cutoff (default 0.5)
            <input name="human_review_threshold" type="number" step="0.05" min="0" max="1" value="{_esc(config_payload['human_review_threshold'])}" />
          </label>
          <label>Max Debate Rounds (1–3, CR_07 protected)
            <input name="max_debate_rounds" type="number" step="1" min="1" max="3" value="{_esc(config_payload['max_debate_rounds'])}" />
          </label>
          <label>LLM Model
            <input name="llm_model" type="text" value="{_esc(config_payload['llm_model'])}" />
          </label>
          <label>LLM Provider
            <select name="llm_provider">
              <option value="openai_compatible" {'selected' if config_payload['llm_provider'] == 'openai_compatible' else ''}>openai_compatible</option>
              <option value="ollama" {'selected' if config_payload['llm_provider'] == 'ollama' else ''}>ollama</option>
            </select>
          </label>
          <label>Security Agent Weight
            <input name="weight_security" type="number" step="0.1" min="0.1" max="5" value="{_esc(weights.get('security', 1.2))}" />
          </label>
          <label>Performance Agent Weight
            <input name="weight_performance" type="number" step="0.1" min="0.1" max="5" value="{_esc(weights.get('performance', 1.0))}" />
          </label>
          <label>Clean Code Agent Weight
            <input name="weight_clean_code" type="number" step="0.1" min="0.1" max="5" value="{_esc(weights.get('clean_code', 1.0))}" />
          </label>
        </div>
        <button class="btn" type="submit">Save Configuration</button>
        <span id="config-status" style="margin-left:1rem;color:var(--muted)"></span>
      </form>
    </section>

    <section class="card">
      <h2>Locked Guardrails &amp; Credential Status</h2>
      <p>
        Deterministic Temperature: <code>0.0</code> | Sampling: <code>disabled</code> |
        Token Cap (CR_07): <code>{config_payload['token_budget']:,}</code> |
        Concurrency Cap (CR_08): <code>{config_payload['max_concurrent_reviews']}</code>
      </p>
      <p style="color:var(--muted)">
        LLM API Key Configured: <code>{_esc(config_payload['llm_api_key_configured'])}</code> |
        GitHub Token Configured: <code>{_esc(config_payload['github_token_configured'])}</code> |
        Webhook Secret Configured: <code>{_esc(config_payload['github_webhook_secret_configured'])}</code>
      </p>
    </section>
    <script>
      document.getElementById('macqas-config-form').addEventListener('submit', async (e) => {{
        e.preventDefault();
        const fd = new FormData(e.target);
        const payload = {{
          consensus_threshold: parseFloat(fd.get('consensus_threshold')),
          similarity_threshold: parseFloat(fd.get('similarity_threshold')),
          auto_post_threshold: parseFloat(fd.get('auto_post_threshold')),
          human_review_threshold: parseFloat(fd.get('human_review_threshold')),
          max_debate_rounds: parseInt(fd.get('max_debate_rounds'), 10),
          llm_model: fd.get('llm_model'),
          llm_provider: fd.get('llm_provider'),
          agent_weights: {{
            security: parseFloat(fd.get('weight_security')),
            performance: parseFloat(fd.get('weight_performance')),
            clean_code: parseFloat(fd.get('weight_clean_code')),
          }}
        }};
        const statusEl = document.getElementById('config-status');
        const res = await fetch('/api/dashboard/config', {{
          method: 'PUT',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify(payload),
        }});
        statusEl.textContent = res.ok ? 'Saved successfully.' : 'Validation error saving config.';
      }});
    </script>
    """
    return _layout("AI & Consensus Configuration", body, session)
