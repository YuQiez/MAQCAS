@extends('layouts.app')

@section('title', 'PR Audit Trail')

@section('content')
<p><a class="link" href="{{ route('dashboard.hub') }}">&larr; Back to Main Dashboard Hub</a></p>

<section class="card">
    <h1>PR Audit Trail: {{ $audit['repo_full_name'] ?? '' }}#{{ $audit['pr_number'] ?? '' }}</h1>
    <p style="color:var(--muted)">
        Title: <strong>{{ $audit['pr_title'] ?: '(untitled)' }}</strong> |
        Commit: <code>{{ substr((string) ($audit['head_sha'] ?? ''), 0, 7) }}</code> |
        Review ID: <code>{{ $audit['audit_id'] ?? '' }}</code> |
        Outcome: <span class="badge badge-info">{{ $audit['final_routing_outcome'] ?? 'clean_or_discarded' }}</span>
    </p>
    <p style="font-size:0.85rem;color:var(--muted)">
        Privacy Boundary (<code>CR_09</code>): Raw PR source code and unified diffs were wiped on completion.
        Only scrubbed metadata, claims, votes, and consensus verdicts appear below.
    </p>

    <div class="grid" style="margin-top:1rem">
        <div class="card">
            <div class="metric-label">Auto-Posted (&gt;= 0.80)</div>
            <div class="metric-value">{{ $audit['auto_posted_count'] ?? 0 }}</div>
        </div>
        <div class="card">
            <div class="metric-label">Flagged for Human Review (0.50–0.79)</div>
            <div class="metric-value">{{ $audit['human_review_count'] ?? 0 }}</div>
        </div>
        <div class="card">
            <div class="metric-label">Discarded (&lt; 0.50)</div>
            <div class="metric-value">{{ $audit['discarded_count'] ?? 0 }}</div>
        </div>
        <div class="card">
            <div class="metric-label">Tokens Used / Latency</div>
            <div class="metric-value">
                {{ number_format((int) ($audit['total_tokens_used'] ?? 0)) }} /
                {{ number_format((float) ($audit['latency_seconds'] ?? 0), 2) }}s
            </div>
        </div>
    </div>
</section>

<section class="card">
    <h2>Line-Level Comment Map &amp; Verdict Summary</h2>
    <table>
        <thead>
            <tr>
                <th>File &amp; Line Range</th>
                <th>Severity</th>
                <th>Claim</th>
                <th>Verdict</th>
                <th>Consensus Confidence</th>
                <th>Routing</th>
                <th>Rationale</th>
            </tr>
        </thead>
        <tbody>
        @forelse(($audit['decisions'] ?? []) as $decision)
            <tr>
                <td><code>{{ $decision['file_path'] }}:L{{ $decision['line_start'] }}-L{{ $decision['line_end'] }}</code></td>
                <td><span class="badge badge-info">{{ strtoupper((string) $decision['severity']) }}</span></td>
                <td>{{ $decision['claim'] }}</td>
                <td><code>{{ strtoupper((string) $decision['final_verdict']) }}</code></td>
                <td>{{ round(((float) $decision['consensus_confidence']) * 100) }}%</td>
                <td>
                    <span class="badge {{ $decision['routing'] === 'auto_post_inline' ? 'badge-ok' : ($decision['routing'] === 'human_review' ? 'badge-warn' : 'badge-danger') }}">
                        {{ $decision['routing'] }}
                    </span>
                    @if(($decision['human_action_status'] ?? 'pending') !== 'pending')
                        <div style="margin-top:0.25rem"><span class="badge badge-info">{{ $decision['human_action_status'] }}</span></div>
                    @elseif($decision['routing'] === 'human_review' && !empty($audit['audit_id']))
                        @php($fid = $decision['finding_id'] ?: $decision['cluster_id'])
                        <div class="flex-row" style="margin-top:0.35rem">
                            <form method="POST" action="{{ route('reviews.findings.post', ['reviewId' => $audit['audit_id'], 'findingId' => $fid]) }}">
                                @csrf
                                <button type="submit" class="btn btn-ok btn-sm">Approve &amp; Post</button>
                            </form>
                            <form method="POST" action="{{ route('reviews.findings.dismiss', ['reviewId' => $audit['audit_id'], 'findingId' => $fid]) }}">
                                @csrf
                                <button type="submit" class="btn btn-secondary btn-sm">Dismiss</button>
                            </form>
                        </div>
                    @endif
                </td>
                <td>{{ $decision['rationale'] }}</td>
            </tr>
        @empty
            <tr>
                <td colspan="7" style="color:var(--muted)">No findings recorded for this PR.</td>
            </tr>
        @endforelse
        </tbody>
    </table>
</section>

@if(!empty($arbitratedDecisions))
<section class="card" id="meta-agent-arbitration-panel">
    <h2>Meta-Agent Arbitration Panel ({{ count($arbitratedDecisions) }} Tie-Break Decision(s))</h2>
    @foreach($arbitratedDecisions as $decision)
        @php($arb = $decision['arbitration'])
        <div style="padding:0.75rem;border:1px solid var(--border);border-radius:8px;margin-bottom:0.65rem;">
            <strong>{{ $decision['cluster_id'] }}</strong> &mdash;
            <code>{{ $decision['file_path'] }}:L{{ $decision['line_start'] }}-L{{ $decision['line_end'] }}</code>
            <span class="badge {{ ($arb['verdict'] ?? '') === 'accept' ? 'badge-ok' : 'badge-danger' }}" style="margin-left:0.5rem">
                Meta-Agent: {{ strtoupper((string) ($arb['verdict'] ?? '')) }}
            </span>
            <span style="margin-left:0.5rem">Final Confidence: <strong>{{ round(((float) ($arb['final_confidence'] ?? 0)) * 100) }}%</strong></span>
            <p style="margin:0.4rem 0 0;color:var(--muted)">{{ $arb['rationale'] ?? '' }}</p>
        </div>
    @endforeach
</section>
@endif

<section class="card">
    <h2>Debate Transcript Accordion ({{ $audit['debate_rounds_executed'] ?? 0 }} Round(s))</h2>
    <p style="color:var(--muted)">{{ $audit['convergence_reason'] ?? '' }}</p>

    @forelse(($audit['debate_transcript'] ?? []) as $round)
        <details {{ ($round['round_number'] ?? 0) === 1 ? 'open' : '' }}>
            <summary>
                Round {{ $round['round_number'] }} &mdash;
                New Claims: {{ $round['new_claims_count'] ?? 0 }},
                Corroborations: {{ $round['corroborations_count'] ?? 0 }},
                Rebuttals: {{ $round['rebuttals_count'] ?? 0 }},
                Max Confidence Shift: {{ number_format((float) ($round['max_confidence_shift'] ?? 0), 3) }},
                Tokens: {{ number_format((int) ($round['tokens_estimated'] ?? 0)) }}
            </summary>
            <p style="color:var(--muted);margin:0.5rem 0">{{ $round['convergence_reason'] ?: 'Cross-examination round.' }}</p>
            @forelse(($round['responses'] ?? []) as $resp)
                <div style="padding:0.4rem 0;border-top:1px solid var(--border)">
                    <strong>{{ $resp['reviewer_role'] }}</strong> &rarr;
                    <code>{{ $resp['claim_id'] }}</code>
                    <span class="badge badge-info">{{ $resp['stance'] }}</span>
                    (conf {{ round(((float) $resp['adjusted_confidence']) * 100) }}%):
                    {{ $resp['rationale'] }}
                </div>
            @empty
                <div style="color:var(--muted)">Independent analysis round (no peer rebuttals in this round).</div>
            @endforelse
        </details>
    @empty
        <p style="color:var(--muted)">No debate rounds captured.</p>
    @endforelse
</section>
@endsection
