@extends('layouts.app')

@section('title', 'System Observability')

@section('content')
<h1>System Observability</h1>
<p class="muted" style="margin-bottom:0.85rem;font-size:13px">
    Latency SLAs (median &lt;= 2 min, p95 &lt;= 5 min), token budget utilization (CR_07), and multi-agent inter-rater agreement.
</p>

@php
    $medianLat = (float) ($metrics['median_latency_seconds'] ?? 0);
    $medianSla = (float) ($metrics['latency_sla_seconds'] ?? 120);
    $p95Lat = (float) ($metrics['p95_latency_seconds'] ?? 0);
    $p95Sla = (float) ($metrics['p95_latency_sla_seconds'] ?? 300);
    $medianPct = min(100, $medianSla > 0 ? round(($medianLat / $medianSla) * 100, 1) : 0);
    $p95Pct = min(100, $p95Sla > 0 ? round(($p95Lat / $p95Sla) * 100, 1) : 0);
    $tokenPct = min(100, max(0, (float) ($metrics['token_utilization_pct'] ?? 0)));
    $kappa = (float) ($metrics['cohens_kappa'] ?? 0);
    $kappaTarget = (float) ($metrics['cohens_kappa_target'] ?? 0.6);
@endphp

<div class="metrics-strip">
    <div class="metric-item"><span class="k">Total Reviews</span><span class="v">{{ $metrics['total_reviews'] ?? 0 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Median</span><span class="v">{{ number_format($medianLat, 2) }}s</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">p95</span><span class="v">{{ number_format($p95Lat, 2) }}s</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item"><span class="k">Concurrency</span><span class="v">{{ $metrics['active_concurrent_reviews'] ?? 0 }} / {{ $metrics['max_concurrent_reviews'] ?? 50 }}</span></div>
    <span class="metric-divider"></span>
    <div class="metric-item">
        <span class="k">Cohen's Kappa</span>
        <span class="v">{{ number_format($kappa, 3) }}</span>
        <span class="pill {{ $kappa >= $kappaTarget ? 'pill-ok' : 'pill-warn' }}" style="font-size:11px">
            target &gt;= {{ number_format($kappaTarget, 1) }}
        </span>
    </div>
</div>

<div class="grid-2">
    <section class="surface">
        <h2>Latency vs. SLA Caps</h2>
        <div class="row between" style="font-size:12.5px;margin-bottom:0.3rem">
            <span>Median (&lt;= 120s)</span>
            <span class="mono">{{ number_format($medianLat, 2) }}s ({{ $medianPct }}%)</span>
        </div>
        <div class="bar-track" style="margin-bottom:0.9rem"><div class="bar-fill" style="width:{{ $medianPct }}%"></div></div>

        <div class="row between" style="font-size:12.5px;margin-bottom:0.3rem">
            <span>p95 (&lt;= 300s)</span>
            <span class="mono">{{ number_format($p95Lat, 2) }}s ({{ $p95Pct }}%)</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:{{ $p95Pct }}%"></div></div>
    </section>

    <section class="surface">
        <h2>Token Usage vs. 100k Cap (CR_07)</h2>
        <div class="row between" style="font-size:12.5px;margin-bottom:0.3rem">
            <span>Average / PR</span>
            <span class="mono">{{ number_format((float) ($metrics['avg_tokens_used'] ?? 0), 0) }} / {{ number_format((int) ($metrics['token_budget_limit'] ?? 100000)) }}</span>
        </div>
        <div class="bar-track" style="margin-bottom:0.75rem"><div class="bar-fill" style="width:{{ $tokenPct }}%"></div></div>
        <div class="muted" style="font-size:12px">
            Peak / PR: <span class="mono">{{ number_format((int) ($metrics['max_tokens_used'] ?? 0)) }}</span> ·
            Utilization: <span class="mono">{{ number_format($tokenPct, 1) }}%</span>
        </div>
    </section>
</div>

<section class="surface-flush">
    <div style="padding:0.65rem 0.9rem;border-bottom:1px solid var(--border);background:var(--canvas);font-size:12.5px;font-weight:600;color:var(--text-secondary)">
        Agent Agreement Matrix
    </div>
    @php
        $matrix = $metrics['agent_agreement_matrix'] ?? [];
    @endphp
    <table>
        <thead>
            <tr>
                <th>Agent Role</th>
                <th>Security</th>
                <th>Performance</th>
                <th>Clean Code</th>
            </tr>
        </thead>
        <tbody>
        @foreach(['security' => 'Security', 'performance' => 'Performance', 'clean_code' => 'Clean Code'] as $key => $label)
            <tr>
                <td><strong>{{ $label }}</strong></td>
                <td class="mono">{{ number_format((float) ($matrix[$key]['security'] ?? 0) * 100, 1) }}%</td>
                <td class="mono">{{ number_format((float) ($matrix[$key]['performance'] ?? 0) * 100, 1) }}%</td>
                <td class="mono">{{ number_format((float) ($matrix[$key]['clean_code'] ?? 0) * 100, 1) }}%</td>
            </tr>
        @endforeach
        </tbody>
    </table>
</section>
@endsection
