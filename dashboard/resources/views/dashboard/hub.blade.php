@extends('layouts.app')

@section('title', 'Global Hub')

@section('content')
<div class="row between" style="margin-bottom:0.85rem">
    <div>
        <h1>Global Dashboard Hub</h1>
        <p class="muted" style="margin:0;font-size:13px">Live webhook telemetry and recent consensus reviews across all repositories.</p>
    </div>
    <a class="btn btn-primary btn-xs" href="{{ route('repositories.index') }}">Browse Repositories &rarr;</a>
</div>

<div class="metrics-strip">
    <div class="metric-item"><span class="k">PRs Today</span><span class="v">{{ $hub['prs_analyzed_today'] ?? 0 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Total Reviews</span><span class="v">{{ $hub['total_reviews'] ?? 0 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item">
        <span class="k">Median Latency</span>
        <span class="v">{{ number_format((float) ($hub['latency']['median_seconds'] ?? 0), 2) }}s</span>
        <span class="pill {{ ($hub['latency']['median_within_sla'] ?? true) ? 'pill-ok' : 'pill-danger' }}" style="font-size:11px">
            {{ ($hub['latency']['median_within_sla'] ?? true) ? '<= 2m SLA' : 'Above SLA' }}
        </span>
    </div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Active Reviews</span><span class="v">{{ $hub['concurrency']['active'] ?? 0 }} / {{ $hub['concurrency']['max'] ?? 50 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item">
        <span class="k">Webhook Listener</span>
        <span class="v">{{ strtoupper((string) ($hub['webhook_listener']['status'] ?? 'unknown')) }}</span>
    </div>
</div>

<section class="surface-flush">
    <div style="padding:0.65rem 0.9rem;border-bottom:1px solid var(--border);background:var(--canvas);font-size:12.5px;font-weight:600;color:var(--text-secondary)">
        Recent Pull Request Reviews
    </div>
    <table>
        <thead>
            <tr>
                <th>Pull Request</th>
                <th>Commit</th>
                <th>Rounds</th>
                <th>Routing</th>
                <th>Tokens</th>
                <th>Latency</th>
                <th style="text-align:right">Debate</th>
            </tr>
        </thead>
        <tbody>
        @forelse(($hub['recent_prs'] ?? []) as $pr)
            <tr>
                <td>
                    <a class="link" href="{{ route('reviews.audit', ['reviewId' => $pr['review_id']]) }}">
                        {{ $pr['repo_full_name'] }}#{{ $pr['pr_number'] }}
                    </a>
                </td>
                <td><code>{{ substr((string) ($pr['head_sha'] ?? ''), 0, 7) }}</code></td>
                <td class="mono">{{ $pr['debate_rounds_executed'] ?? 0 }}</td>
                <td>
                    <span class="pill pill-ok">{{ $pr['auto_posted_count'] ?? 0 }} auto</span>
                    <span class="pill pill-warn">{{ $pr['human_review_count'] ?? 0 }} review</span>
                    <span class="pill">{{ $pr['discarded_count'] ?? 0 }} disc</span>
                </td>
                <td class="mono">{{ number_format((int) ($pr['total_tokens_used'] ?? 0)) }}</td>
                <td class="mono">{{ number_format((float) ($pr['latency_seconds'] ?? 0), 2) }}s</td>
                <td style="text-align:right">
                    <a class="btn btn-xs" href="{{ route('reviews.audit', ['reviewId' => $pr['review_id']]) }}">View Debate</a>
                </td>
            </tr>
        @empty
            <tr><td colspan="7" class="muted">No pull request reviews recorded yet.</td></tr>
        @endforelse
        </tbody>
    </table>
</section>

<section class="surface-flush">
    <div style="padding:0.65rem 0.9rem;border-bottom:1px solid var(--border);background:var(--canvas);font-size:12.5px;font-weight:600;color:var(--text-secondary)">
        Live Webhook Activity Feed
    </div>
    <table>
        <thead>
            <tr>
                <th>Timestamp</th>
                <th>Event</th>
                <th>Target</th>
                <th>Status</th>
                <th>Detail</th>
            </tr>
        </thead>
        <tbody>
        @forelse(($hub['webhook_feed'] ?? []) as $event)
            <tr>
                <td><code>{{ $event['timestamp'] ?? '-' }}</code></td>
                <td class="mono">{{ $event['event_type'] ?? 'pull_request' }}/{{ $event['action'] ?: '-' }}</td>
                <td class="mono">{{ $event['repo_full_name'] ?: '-' }}@if(!empty($event['pr_number']))#{{ $event['pr_number'] }}@endif</td>
                <td>
                    <span class="pill {{ ($event['status'] ?? '') === 'enqueued' ? 'pill-ok' : (($event['status'] ?? '') === 'rejected' ? 'pill-danger' : 'pill-warn') }}">
                        {{ $event['status'] ?? 'unknown' }}
                    </span>
                </td>
                <td class="muted">{{ $event['reason'] ?? '' }}</td>
            </tr>
        @empty
            <tr><td colspan="5" class="muted">No webhook events captured yet.</td></tr>
        @endforelse
        </tbody>
    </table>
</section>
@endsection
