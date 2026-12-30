@extends('layouts.app')

@section('title', 'PR Audit Trail')

@section('nav_context')
    <span class="nav-sep">/</span>
    <span class="mono" style="font-size:12.5px;color:var(--text-secondary)">
        {{ $audit['repo_full_name'] ?? '' }}#{{ $audit['pr_number'] ?? '' }}
    </span>
@endsection

@section('content')
<div class="row between" style="margin-bottom:0.85rem">
    <div>
        @php
            $repoParts = explode('/', (string) ($audit['repo_full_name'] ?? ''), 2);
        @endphp
        <p style="margin:0 0 0.2rem">
            @if(count($repoParts) === 2)
                <a class="link muted" style="font-size:12.5px" href="{{ route('repositories.show', ['owner' => $repoParts[0], 'repo' => $repoParts[1]]) }}">&larr; Back to {{ $audit['repo_full_name'] }}</a>
            @else
                <a class="link muted" style="font-size:12.5px" href="{{ route('dashboard.hub') }}">&larr; Back to Hub</a>
            @endif
        </p>
        <h1 style="margin:0">PR Audit Trail · {{ $audit['repo_full_name'] ?? '' }}#{{ $audit['pr_number'] ?? '' }}</h1>
        <p class="muted" style="margin:0.2rem 0 0;font-size:13px">
            {{ $audit['pr_title'] ?: '(untitled)' }} ·
            <code>{{ substr((string) ($audit['head_sha'] ?? ''), 0, 7) }}</code> ·
            Audit <code>{{ $audit['audit_id'] ?? '' }}</code> ·
            <span class="pill">{{ $audit['final_routing_outcome'] ?? 'clean_or_discarded' }}</span>
        </p>
    </div>
    <span class="pill">CR_09 Scrubbed · Zero Raw Code</span>
</div>

<div class="metrics-strip">
    <div class="metric-item"><span class="k">Auto-Posted</span><span class="v">{{ $audit['auto_posted_count'] ?? 0 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Human Review</span><span class="v">{{ $audit['human_review_count'] ?? 0 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Discarded</span><span class="v">{{ $audit['discarded_count'] ?? 0 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Tokens</span><span class="v">{{ number_format((int) ($audit['total_tokens_used'] ?? 0)) }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Latency</span><span class="v">{{ number_format((float) ($audit['latency_seconds'] ?? 0), 2) }}s</span></div>
</div>

<section class="surface">
    <h2>Review Overview, Final Agent Comments &amp; Debate Thread</h2>
    @include('partials.debate_thread', ['audit' => $audit])
</section>
@endsection
