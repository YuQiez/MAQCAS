@extends('layouts.app')

@section('title', 'Main Dashboard Hub')

@section('content')
<h1>Main Dashboard Hub</h1>

<section class="grid">
    <div class="card">
        <div class="metric-label">PRs Analyzed Today</div>
        <div class="metric-value">{{ $hub['prs_analyzed_today'] ?? 0 }}</div>
        <div style="margin-top:0.35rem;color:var(--muted);font-size:0.85rem">
            Total Recorded: {{ $hub['total_reviews'] ?? 0 }}
        </div>
    </div>

    <div class="card">
        <div class="metric-label">Median Latency (&lt;= 2 min SLA)</div>
        <div class="metric-value">{{ number_format((float) ($hub['latency']['median_seconds'] ?? 0), 2) }}s</div>
        <div style="margin-top:0.35rem">
            @if($hub['latency']['median_within_sla'] ?? true)
                <span class="badge badge-ok">Within SLA (&lt;= 120s)</span>
            @else
                <span class="badge badge-danger">Above 2-Min SLA</span>
            @endif
        </div>
    </div>

    <div class="card">
        <div class="metric-label">Active Concurrent Reviews (CR_08)</div>
        <div class="metric-value">{{ $hub['concurrency']['active'] ?? 0 }} / {{ $hub['concurrency']['max'] ?? 50 }}</div>
        <div style="margin-top:0.35rem">
            <span class="badge badge-info">Bounded Async Pool</span>
        </div>
    </div>

    <div class="card">
        <div class="metric-label">Webhook Listener Status</div>
        <div class="metric-value" style="text-transform:uppercase;font-size:1.3rem">
            {{ $hub['webhook_listener']['status'] ?? 'unknown' }}
        </div>
        <div style="margin-top:0.35rem;color:var(--muted);font-size:0.85rem">
            Events Captured: {{ $hub['webhook_listener']['events_received'] ?? 0 }}
        </div>
    </div>
</section>

<section class="card">
    <h2>Recent Pull Requests</h2>
    <table>
        <thead>
            <tr>
                <th>Pull Request</th>
                <th>Commit</th>
                <th>Debate Rounds</th>
                <th>Routing Summary</th>
                <th>Tokens</th>
                <th>Latency</th>
                <th>Audit Trail</th>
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
                <td>{{ $pr['debate_rounds_executed'] ?? 0 }}</td>
                <td>
                    <span class="badge badge-ok">{{ $pr['auto_posted_count'] ?? 0 }} auto</span>
                    <span class="badge badge-warn">{{ $pr['human_review_count'] ?? 0 }} review</span>
                    <span class="badge badge-info">{{ $pr['discarded_count'] ?? 0 }} disc</span>
                </td>
                <td>{{ number_format((int) ($pr['total_tokens_used'] ?? 0)) }}</td>
                <td>{{ number_format((float) ($pr['latency_seconds'] ?? 0), 2) }}s</td>
                <td>
                    <a class="link" href="{{ route('reviews.audit', ['reviewId' => $pr['review_id']]) }}">
                        View Audit Trail &rarr;
                    </a>
                </td>
            </tr>
        @empty
            <tr>
                <td colspan="7" style="color:var(--muted)">No pull request reviews recorded yet.</td>
            </tr>
        @endforelse
        </tbody>
    </table>
</section>

<section class="card">
    <h2>Live Webhook Activity Feed</h2>
    <table>
        <thead>
            <tr>
                <th>Timestamp</th>
                <th>Event / Action</th>
                <th>Target</th>
                <th>Status</th>
                <th>Detail</th>
            </tr>
        </thead>
        <tbody>
        @forelse(($hub['webhook_feed'] ?? []) as $event)
            <tr>
                <td><code>{{ $event['timestamp'] ?? '-' }}</code></td>
                <td>{{ $event['event_type'] ?? 'pull_request' }}/{{ $event['action'] ?: '-' }}</td>
                <td>
                    {{ $event['repo_full_name'] ?: '-' }}@if(!empty($event['pr_number']))#{{ $event['pr_number'] }}@endif
                </td>
                <td>
                    <span class="badge {{ ($event['status'] ?? '') === 'enqueued' ? 'badge-ok' : (($event['status'] ?? '') === 'rejected' ? 'badge-danger' : 'badge-warn') }}">
                        {{ $event['status'] ?? 'unknown' }}
                    </span>
                </td>
                <td>{{ $event['reason'] ?? '' }}</td>
            </tr>
        @empty
            <tr>
                <td colspan="5" style="color:var(--muted)">No webhook events captured yet.</td>
            </tr>
        @endforelse
        </tbody>
    </table>
</section>
@endsection
