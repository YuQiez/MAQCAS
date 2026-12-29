@extends('layouts.app')

@section('title', 'System Observability')

@section('content')
<h1>System Observability Details (Branch B)</h1>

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

<section class="grid">
    <div class="card">
        <div class="metric-label">Median Latency (&lt;= 2 min SLA)</div>
        <div class="metric-value">{{ number_format($medianLat, 2) }}s</div>
        <span class="badge {{ ($metrics['latency_within_sla'] ?? true) ? 'badge-ok' : 'badge-danger' }}">
            {{ ($metrics['latency_within_sla'] ?? true) ? 'Within 120s SLA' : 'Breached SLA' }}
        </span>
    </div>
    <div class="card">
        <div class="metric-label">p95 Latency (&lt;= 5 min SLA)</div>
        <div class="metric-value">{{ number_format($p95Lat, 2) }}s</div>
        <span class="badge {{ ($metrics['p95_latency_within_sla'] ?? true) ? 'badge-ok' : 'badge-danger' }}">
            {{ ($metrics['p95_latency_within_sla'] ?? true) ? 'Within 300s SLA' : 'Breached p95 SLA' }}
        </span>
    </div>
    <div class="card">
        <div class="metric-label">Active Concurrent Reviews (CR_08)</div>
        <div class="metric-value">{{ $metrics['active_concurrent_reviews'] ?? 0 }} / {{ $metrics['max_concurrent_reviews'] ?? 50 }}</div>
    </div>
    <div class="card">
        <div class="metric-label">Cohen's Kappa (Target &gt;= {{ number_format($kappaTarget, 1) }})</div>
        <div class="metric-value">{{ number_format($kappa, 3) }}</div>
        <span class="badge {{ $kappa >= $kappaTarget ? 'badge-ok' : 'badge-warn' }}">
            {{ $kappa >= $kappaTarget ? 'Substantial Agreement' : 'Monitoring Calibration' }}
        </span>
    </div>
</section>

<section class="card">
    <h2>Latency Graph (vs. SLA Caps)</h2>
    <p style="margin-bottom:0.3rem">Median Latency: <strong>{{ number_format($medianLat, 2) }}s</strong> / {{ (int) $medianSla }}s ({{ $medianPct }}%)</p>
    <div class="bar-track" style="margin-bottom:1rem"><div class="bar-fill" style="width:{{ $medianPct }}%"></div></div>

    <p style="margin-bottom:0.3rem">p95 Latency: <strong>{{ number_format($p95Lat, 2) }}s</strong> / {{ (int) $p95Sla }}s ({{ $p95Pct }}%)</p>
    <div class="bar-track"><div class="bar-fill" style="width:{{ $p95Pct }}%"></div></div>
</section>

<section class="card">
    <h2>Token Usage Bar Chart (vs. {{ number_format((int) ($metrics['token_budget_limit'] ?? 100000)) }} Token Cap — CR_07)</h2>
    <p>
        Average Tokens / PR: <strong>{{ number_format((float) ($metrics['avg_tokens_used'] ?? 0), 1) }}</strong> |
        Peak Tokens / PR: <strong>{{ number_format((int) ($metrics['max_tokens_used'] ?? 0)) }}</strong>
        ({{ number_format($tokenPct, 1) }}% avg utilization)
    </p>
    <div class="bar-track"><div class="bar-fill" style="width:{{ $tokenPct }}%"></div></div>
</section>

<section class="card">
    <h2>Agent Agreement Matrix</h2>
    @php($matrix = $metrics['agent_agreement_matrix'] ?? [])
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
                <td>{{ number_format((float) ($matrix[$key]['security'] ?? 0) * 100, 1) }}%</td>
                <td>{{ number_format((float) ($matrix[$key]['performance'] ?? 0) * 100, 1) }}%</td>
                <td>{{ number_format((float) ($matrix[$key]['clean_code'] ?? 0) * 100, 1) }}%</td>
            </tr>
        @endforeach
        </tbody>
    </table>
</section>
@endsection
