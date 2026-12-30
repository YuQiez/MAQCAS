@extends('layouts.app')

@section('title', 'Benchmark ' . ($run['run_id'] ?? ''))

@section('nav_context')
    <span class="nav-sep">/</span>
    <a class="nav-link" href="{{ route('benchmarks.index') }}" style="padding:0.15rem 0.3rem">Benchmarks</a>
    <span class="nav-sep">/</span>
    <span class="mono" style="font-size:12.5px;color:var(--text-secondary)">{{ $run['run_id'] ?? '' }}</span>
@endsection

@section('content')
@php
    $runId = (string) ($run['run_id'] ?? '');
    $mode = (string) ($run['mode'] ?? 'public_repo');
    $status = (string) ($run['status'] ?? 'queued');
    $isPaused = ($status === 'paused');
    $isActive = in_array($status, ['queued', 'loading_dataset', 'running', 'paused', 'stopping'], true);
    $isRunningLike = in_array($status, ['queued', 'loading_dataset', 'running'], true);
    $statusPillClass = match ($status) {
        'completed' => 'pill-ok',
        'failed' => 'pill-danger',
        'stopped' => 'pill-blue',
        default => 'pill-warn',
    };
    $systems = is_array($run['systems'] ?? null) ? $run['systems'] : [];
    $agg = is_array($run['aggregate_metrics'] ?? null) ? $run['aggregate_metrics'] : [];
    $perPr = is_array($run['per_pr'] ?? null) ? $run['per_pr'] : [];
    $findings = is_array($run['findings'] ?? null) ? $run['findings'] : [];
    $targetTitle = $mode === 'dataset'
        ? (string) ($run['dataset_name'] ?? 'Dataset')
        : (string) ($run['repo_full_name'] ?? '');
    $systemNames = [
        'sast' => 'SAST (Bandit)',
        'single_llm' => 'Single-LLM Baseline',
        'macqas' => 'MACQAS Multi-Agent',
    ];
@endphp

<div class="row between" style="margin-bottom:0.9rem">
    <div>
        <p style="margin:0 0 0.2rem">
            <a class="link muted" style="font-size:12.5px" href="{{ route('benchmarks.index') }}">&larr; Back to Benchmarks</a>
        </p>
        <div class="row" style="gap:0.5rem">
            <h1 style="margin:0">{{ $targetTitle }}</h1>
            <span class="pill">{{ $mode === 'dataset' ? 'Labeled Dataset Mode' : 'Public · Read-Only Mode' }}</span>
            <span class="pill {{ $statusPillClass }}" id="run-status-pill">
                {{ ucfirst(str_replace('_', ' ', $status)) }}
            </span>
        </div>
        <div class="muted mono" style="font-size:12px;margin-top:0.25rem">
            Run {{ $runId }} · {{ $mode === 'dataset' ? count($run['sample_ids'] ?? []) . ' sample(s)' : count($run['pr_numbers'] ?? []) . ' PR(s)' }} · Runtime {{ number_format((float) ($run['total_runtime_seconds'] ?? 0), 2) }}s
        </div>
    </div>

    <div class="row">
        <a class="btn btn-xs" href="{{ route('benchmarks.export', ['runId' => $runId, 'format' => 'csv']) }}">Download CSV</a>
        <a class="btn btn-xs" href="{{ route('benchmarks.export', ['runId' => $runId, 'format' => 'markdown']) }}">Download Markdown</a>
        <button type="button" class="btn btn-primary btn-xs" id="copy-md-btn" onclick="copyBenchmarkMarkdown()">Copy Markdown Table</button>
    </div>
</div>

@if(!empty($run['error']))
    <div class="alert alert-danger">{{ $run['error'] }}</div>
@endif

{{-- Live Progress Bar & Cooperative Pause / Resume / Stop Controls --}}
<section id="benchmark-progress-box"
         class="surface"
         style="display:{{ $isActive ? 'block' : 'none' }};background:var(--canvas)"
         data-progress-url="{{ route('benchmarks.progress', ['runId' => $runId]) }}"
         data-active="{{ $isActive ? '1' : '0' }}"
         data-status="{{ $status }}">
    <div class="row between">
        <div class="row">
            <span class="dot {{ $isPaused ? 'dot-purple' : 'dot-warn' }}" id="bench-dot"></span>
            <strong id="bench-status-text" style="font-size:13px">
                {{ $isPaused ? 'Benchmark paused — partial results saved.' : 'Benchmark in progress...' }}
            </strong>
        </div>
        <div class="row" style="gap:0.5rem">
            <span class="mono muted" id="bench-meta-text" style="font-size:12px">
                {{ $isPaused ? 'Paused' : '0% · 0.0s' }}
            </span>
            @if($isActive)
                <form method="POST"
                      action="{{ route('benchmarks.pause', ['runId' => $runId]) }}"
                      id="bench-pause-form"
                      class="js-bench-control"
                      data-action="pause"
                      style="display:{{ $isRunningLike ? 'inline' : 'none' }}">
                    @csrf
                    <button type="submit" class="btn btn-xs">Pause</button>
                </form>

                <form method="POST"
                      action="{{ route('benchmarks.resume', ['runId' => $runId]) }}"
                      id="bench-resume-form"
                      class="js-bench-control"
                      data-action="resume"
                      style="display:{{ $isPaused ? 'inline' : 'none' }}">
                    @csrf
                    <button type="submit" class="btn btn-primary btn-xs">Resume</button>
                </form>

                <form method="POST"
                      action="{{ route('benchmarks.stop', ['runId' => $runId]) }}"
                      id="bench-stop-form"
                      class="js-bench-control"
                      data-action="stop"
                      style="display:inline">
                    @csrf
                    <button type="submit" class="btn btn-danger btn-xs">Stop</button>
                </form>
            @endif
        </div>
    </div>
    <div class="bar-track" style="margin-top:0.55rem">
        <div class="bar-fill" id="bench-bar" style="width:8%"></div>
    </div>
</section>

@if($status === 'stopped')
    <div class="alert" style="margin-bottom:1rem;font-size:12.5px">
        Benchmark stopped early after <strong>{{ count($perPr) }}</strong> completed item(s). Partial aggregate metrics are preserved below and ready to export.
    </div>
@endif

{{-- Side-by-Side Comparison Table (Objectives 1, 2, 3) --}}
<section class="surface-flush" style="margin-bottom:1.15rem">
    <div class="row between" style="padding:0.7rem 1rem;border-bottom:1px solid var(--border);background:var(--canvas)">
        <span style="font-size:12.5px;font-weight:600;color:var(--text-secondary)">
            Side-by-Side System Comparison (Thesis Objectives 1–3)
        </span>
        <span class="muted" style="font-size:12px">
            Targets: Median &lt;= 120s · P95 &lt;= 300s · Tokens &lt;= 100k · κ &gt;= 0.60
        </span>
    </div>
    <div style="overflow-x:auto">
        <table id="comparison-table">
            <thead>
                <tr>
                    <th>System</th>
                    <th>Median Latency</th>
                    <th>P95 Latency</th>
                    <th>Avg / Max Tokens</th>
                    <th>Findings</th>
                    <th>Grounded</th>
                    <th>Precision</th>
                    @if($mode === 'dataset')
                        <th>Recall</th>
                        <th>F1</th>
                        <th>Mean IoU</th>
                    @endif
                    <th>Hallucination</th>
                    <th>Reduction</th>
                    <th>Cohen's κ</th>
                    <th>ECE / Brier</th>
                </tr>
            </thead>
            <tbody>
            @forelse($systems as $sysKey)
                @php
                    $m = is_array($agg[$sysKey] ?? null) ? $agg[$sysKey] : [];
                    $med = (float) ($m['median_latency_seconds'] ?? 0);
                    $p95 = (float) ($m['p95_latency_seconds'] ?? 0);
                    $maxTok = (int) ($m['max_tokens'] ?? 0);
                    $avgTok = (float) ($m['avg_tokens'] ?? 0);
                    $prec = $m['precision'] ?? null;
                    $rec = $m['recall'] ?? null;
                    $f1 = $m['f1_score'] ?? null;
                    $iou = $m['mean_iou'] ?? null;
                    $hr = $m['hallucination_rate'] ?? null;
                    $red = $m['hallucination_reduction_pct'] ?? null;
                    $kappa = $m['cohens_kappa'] ?? null;
                    $ece = $m['ece'] ?? null;
                    $brier = $m['brier_score'] ?? null;
                @endphp
                <tr data-sys="{{ $sysKey }}">
                    <td><strong>{{ $systemNames[$sysKey] ?? $sysKey }}</strong></td>
                    <td class="mono">
                        {{ number_format($med, 2) }}s
                        <span class="pill {{ $med <= 120.0 ? 'pill-ok' : 'pill-danger' }}" style="font-size:10.5px;margin-left:0.25rem">
                            {{ $med <= 120.0 ? 'Pass' : 'Fail' }}
                        </span>
                    </td>
                    <td class="mono">
                        {{ number_format($p95, 2) }}s
                        <span class="pill {{ $p95 <= 300.0 ? 'pill-ok' : 'pill-danger' }}" style="font-size:10.5px;margin-left:0.25rem">
                            {{ $p95 <= 300.0 ? 'Pass' : 'Fail' }}
                        </span>
                    </td>
                    <td class="mono">
                        {{ number_format($avgTok, 0) }} / {{ number_format($maxTok) }}
                        <span class="pill {{ $maxTok <= 100000 ? 'pill-ok' : 'pill-danger' }}" style="font-size:10.5px;margin-left:0.25rem">
                            {{ $maxTok <= 100000 ? '<=100k' : 'Over' }}
                        </span>
                    </td>
                    <td class="mono">{{ $m['total_findings'] ?? 0 }}</td>
                    <td class="mono">{{ number_format(((float) ($m['grounded_line_rate'] ?? 0)) * 100, 1) }}%</td>
                    <td class="mono js-prec-{{ $sysKey }}">{{ $prec !== null ? number_format(((float) $prec) * 100, 1) . '%' : '—' }}</td>
                    @if($mode === 'dataset')
                        <td class="mono">{{ $rec !== null ? number_format(((float) $rec) * 100, 1) . '%' : '—' }}</td>
                        <td class="mono">{{ $f1 !== null ? number_format(((float) $f1) * 100, 1) . '%' : '—' }}</td>
                        <td class="mono">{{ $iou !== null ? number_format((float) $iou, 2) : '—' }}</td>
                    @endif
                    <td class="mono js-hr-{{ $sysKey }}">{{ $hr !== null ? number_format(((float) $hr) * 100, 1) . '%' : '—' }}</td>
                    <td class="mono js-red-{{ $sysKey }}">
                        @if($red !== null)
                            <span class="pill {{ (float) $red > 0 ? 'pill-ok' : '' }}">{{ (float) $red >= 0 ? '+' : '' }}{{ number_format((float) $red, 1) }}%</span>
                        @else
                            —
                        @endif
                    </td>
                    <td class="mono js-kappa-{{ $sysKey }}">
                        @if($kappa !== null)
                            {{ number_format((float) $kappa, 3) }}
                            <span class="pill {{ (float) $kappa >= 0.6 ? 'pill-ok' : 'pill-warn' }}" style="font-size:10.5px;margin-left:0.25rem">
                                {{ (float) $kappa >= 0.6 ? '>=0.6' : '<0.6' }}
                            </span>
                        @else
                            —
                        @endif
                    </td>
                    <td class="mono js-calib-{{ $sysKey }}">
                        {{ $ece !== null ? number_format((float) $ece, 3) : '—' }} / {{ $brier !== null ? number_format((float) $brier, 3) : '—' }}
                    </td>
                </tr>
            @empty
                <tr><td colspan="12" class="muted">Metrics will appear once the first item finishes.</td></tr>
            @endforelse
            </tbody>
        </table>
    </div>
</section>

{{-- Interactive Human Audit Section --}}
<section class="surface-flush" style="margin-bottom:1.15rem">
    <div class="row between" style="padding:0.7rem 1rem;border-bottom:1px solid var(--border);background:var(--canvas)">
        <span style="font-size:12.5px;font-weight:600;color:var(--text-secondary)">
            Interactive Human Audit &amp; Scrubbed Findings ({{ count($findings) }})
        </span>
        <span class="muted" style="font-size:12px">
            Label findings as Supported or Hallucinated to recalculate Precision, Hallucination Reduction %, and Cohen's κ live
        </span>
    </div>
    <table>
        <thead>
            <tr>
                <th>System</th>
                <th>Item &amp; Location</th>
                <th>Finding (CR_09 Scrubbed)</th>
                <th>Conf / Match</th>
                <th style="text-align:right">Human Audit</th>
            </tr>
        </thead>
        <tbody>
        @forelse($findings as $f)
            @php
                $fid = (string) ($f['finding_id'] ?? '');
                $sys = (string) ($f['system'] ?? '');
                $sysPill = $sys === 'macqas' ? 'pill-ok' : ($sys === 'single_llm' ? 'pill-blue' : '');
                $label = $f['audit_label'] ?? null;
                $auditUrl = route('benchmarks.findings.audit', ['runId' => $runId, 'findingId' => $fid]);
            @endphp
            <tr id="finding-row-{{ $fid }}">
                <td>
                    <span class="pill {{ $sysPill }}">{{ $systemNames[$sys] ?? $sys }}</span>
                    <div class="muted" style="font-size:11px;margin-top:0.2rem">{{ strtoupper((string) ($f['severity'] ?? 'medium')) }}</div>
                </td>
                <td class="mono" style="font-size:12px">
                    <div>{{ $f['item_key'] ?? '' }}</div>
                    <div class="muted">{{ $f['file_path'] ?? '' }}:L{{ $f['start_line'] ?? 1 }}-L{{ $f['end_line'] ?? 1 }}</div>
                </td>
                <td style="font-size:12.5px">
                    <div>{{ $f['message'] ?? '' }}</div>
                    <div class="muted" style="font-size:11.5px;margin-top:0.15rem">
                        Category: <code>{{ $f['category'] ?? 'general' }}</code> ·
                        {{ !empty($f['grounded_in_diff']) ? 'In-diff grounded' : 'Out-of-diff line' }}
                    </div>
                </td>
                <td class="mono" style="font-size:12px">
                    <div>{{ round(((float) ($f['confidence'] ?? 0)) * 100) }}%</div>
                    @if(array_key_exists('iou_score', $f) && $f['iou_score'] !== null)
                        <div class="muted">IoU {{ number_format((float) $f['iou_score'], 2) }}</div>
                    @endif
                    @if(($f['matched_gt'] ?? null) === true)
                        <span class="pill pill-ok" style="font-size:10.5px">GT Match</span>
                    @elseif(($f['matched_gt'] ?? null) === false)
                        <span class="pill pill-danger" style="font-size:10.5px">GT Miss</span>
                    @endif
                </td>
                <td style="text-align:right">
                    <div class="row" style="justify-content:flex-end">
                        <form method="POST" action="{{ $auditUrl }}" class="js-audit-form" data-fid="{{ $fid }}" data-label="supported">
                            @csrf
                            <input type="hidden" name="label" value="supported" />
                            <button type="submit" class="btn btn-xs {{ $label === 'supported' ? 'btn-ok' : '' }}">Supported</button>
                        </form>
                        <form method="POST" action="{{ $auditUrl }}" class="js-audit-form" data-fid="{{ $fid }}" data-label="hallucinated">
                            @csrf
                            <input type="hidden" name="label" value="hallucinated" />
                            <button type="submit" class="btn btn-xs {{ $label === 'hallucinated' ? 'btn-danger' : '' }}">Hallucinated</button>
                        </form>
                    </div>
                </td>
            </tr>
        @empty
            <tr><td colspan="5" class="muted">No findings recorded yet.</td></tr>
        @endforelse
        </tbody>
    </table>
</section>

{{-- Per-PR / Per-Sample Breakdown --}}
<section class="surface-flush" style="margin-bottom:1.15rem">
    <div class="row between" style="padding:0.7rem 1rem;border-bottom:1px solid var(--border);background:var(--canvas)">
        <span style="font-size:12.5px;font-weight:600;color:var(--text-secondary)">
            Per-{{ $mode === 'dataset' ? 'Sample' : 'PR' }} Latency &amp; Token Breakdown ({{ count($perPr) }})
        </span>
    </div>
    <table>
        <thead>
            <tr>
                <th>Item</th>
                <th>Title</th>
                @foreach($systems as $sysKey)
                    <th>{{ $systemNames[$sysKey] ?? $sysKey }}</th>
                @endforeach
            </tr>
        </thead>
        <tbody>
        @forelse($perPr as $row)
            <tr>
                <td class="mono" style="font-size:12px">{{ $row['item_key'] }}</td>
                <td style="font-size:12.5px">{{ $row['title'] }}</td>
                @foreach($systems as $sysKey)
                    @php
                        $sm = is_array($row['systems'][$sysKey] ?? null) ? $row['systems'][$sysKey] : null;
                    @endphp
                    <td class="mono" style="font-size:12px">
                        @if($sm && empty($sm['error']))
                            {{ number_format((float) ($sm['latency_seconds'] ?? 0), 2) }}s ·
                            {{ number_format((int) ($sm['tokens_used'] ?? 0)) }} tok ·
                            {{ (int) ($sm['findings_count'] ?? 0) }} fnd
                        @elseif($sm && !empty($sm['error']))
                            <span class="pill pill-danger">Error</span>
                        @else
                            —
                        @endif
                    </td>
                @endforeach
            </tr>
        @empty
            <tr><td colspan="{{ 2 + count($systems) }}" class="muted">No items completed yet.</td></tr>
        @endforelse
        </tbody>
    </table>
</section>

{{-- Hidden Thesis Markdown Buffer for One-Click Copy --}}
<textarea id="benchmark-markdown-buffer" style="display:none" readonly>{{ $markdownExport }}</textarea>

<script>
function copyBenchmarkMarkdown() {
    const buf = document.getElementById('benchmark-markdown-buffer');
    const btn = document.getElementById('copy-md-btn');
    if (!buf) return;
    navigator.clipboard?.writeText(buf.value).then(() => {
        if (btn) {
            const orig = btn.textContent;
            btn.textContent = 'Copied!';
            setTimeout(() => { btn.textContent = orig; }, 1500);
        }
    });
}

(function() {
    const box = document.getElementById('benchmark-progress-box');
    const pauseForm = document.getElementById('bench-pause-form');
    const resumeForm = document.getElementById('bench-resume-form');
    const stopForm = document.getElementById('bench-stop-form');
    const dotEl = document.getElementById('bench-dot');
    const pillEl = document.getElementById('run-status-pill');

    function syncControlVisibility(st) {
        const isPaused = st === 'paused';
        const isTerminal = st === 'completed' || st === 'stopped' || st === 'failed';
        if (pauseForm) pauseForm.style.display = (!isPaused && !isTerminal && st !== 'stopping') ? 'inline' : 'none';
        if (resumeForm) resumeForm.style.display = isPaused ? 'inline' : 'none';
        if (stopForm) stopForm.style.display = isTerminal ? 'none' : 'inline';
        if (dotEl) {
            dotEl.className = 'dot ' + (isPaused ? 'dot-purple' : (st === 'completed' ? 'dot-ok' : (st === 'failed' ? 'dot-danger' : 'dot-warn')));
        }
        if (pillEl) {
            pillEl.textContent = st.replace('_', ' ').replace(/^./, (c) => c.toUpperCase());
        }
    }

    let timer = null;
    if (box && box.dataset.active === '1') {
        const url = box.dataset.progressUrl;
        const poll = async () => {
            try {
                const res = await fetch(url, { headers: { 'Accept': 'application/json' } });
                if (!res.ok) return;
                const d = await res.json();
                const st = d.status || 'running';
                const pct = Number(d.percentage || 0);
                const elap = Number(d.elapsed_seconds || 0).toFixed(1);
                document.getElementById('bench-bar').style.width = Math.max(5, Math.min(100, pct)) + '%';
                document.getElementById('bench-meta-text').textContent = (st === 'paused' ? 'Paused · ' : '') + pct + '% · ' + elap + 's';
                document.getElementById('bench-status-text').textContent =
                    st === 'paused'
                        ? ('Paused at item ' + (d.completed_prs || 0) + ' of ' + (d.total_prs || 0) + ' · Partial results saved')
                        : ('Item ' + (d.completed_prs || 0) + ' of ' + (d.total_prs || 0)
                            + (d.current_pr ? ' · ' + d.current_pr : '')
                            + (d.current_system ? ' · Running ' + d.current_system : ''));
                syncControlVisibility(st);
                if (st === 'completed' || st === 'stopped' || st === 'failed') {
                    if (timer) { clearInterval(timer); timer = null; }
                    setTimeout(() => window.location.reload(), 600);
                }
            } catch (_err) {}
        };
        poll();
        timer = setInterval(poll, 1500);
    }

    document.querySelectorAll('.js-bench-control').forEach((form) => {
        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            const action = form.dataset.action;
            if (action === 'stop') {
                if (!confirm('Stop benchmark now? Results from completed items will be kept.')) {
                    return;
                }
            }
            try {
                const res = await fetch(form.action, {
                    method: 'POST',
                    headers: {
                        'Accept': 'application/json',
                        'X-CSRF-TOKEN': document.querySelector('meta[name="csrf-token"]')?.content || '',
                    },
                    body: new FormData(form),
                });
                if (!res.ok) { form.submit(); return; }
                const data = await res.json();
                if (data && data.status) {
                    syncControlVisibility(data.status);
                    if (data.status === 'stopped') {
                        if (timer) { clearInterval(timer); timer = null; }
                        setTimeout(() => window.location.reload(), 600);
                    }
                }
            } catch (_err) {
                form.submit();
            }
        });
    });

    // Live Human Audit AJAX update so Precision, Hallucination Reduction %, and Cohen's Kappa refresh instantly
    document.querySelectorAll('.js-audit-form').forEach((form) => {
        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            try {
                const res = await fetch(form.action, {
                    method: 'POST',
                    headers: {
                        'Accept': 'application/json',
                        'X-CSRF-TOKEN': document.querySelector('meta[name="csrf-token"]')?.content || '',
                    },
                    body: new FormData(form),
                });
                if (!res.ok) { form.submit(); return; }
                const data = await res.json();
                const fid = form.dataset.fid;
                const label = form.dataset.label;
                const row = document.getElementById('finding-row-' + fid);
                if (row) {
                    row.querySelectorAll('button').forEach((b) => b.classList.remove('btn-ok', 'btn-danger'));
                    const btn = form.querySelector('button');
                    if (btn) btn.classList.add(label === 'supported' ? 'btn-ok' : 'btn-danger');
                }
                const agg = data.aggregate_metrics || {};
                Object.keys(agg).forEach((sys) => {
                    const m = agg[sys];
                    const pEl = document.querySelector('.js-prec-' + sys);
                    const hEl = document.querySelector('.js-hr-' + sys);
                    const rEl = document.querySelector('.js-red-' + sys);
                    const kEl = document.querySelector('.js-kappa-' + sys);
                    const cEl = document.querySelector('.js-calib-' + sys);
                    if (pEl && m.precision !== null && m.precision !== undefined) pEl.textContent = (m.precision * 100).toFixed(1) + '%';
                    if (hEl && m.hallucination_rate !== null && m.hallucination_rate !== undefined) hEl.textContent = (m.hallucination_rate * 100).toFixed(1) + '%';
                    if (rEl && m.hallucination_reduction_pct !== null && m.hallucination_reduction_pct !== undefined) {
                        const sign = m.hallucination_reduction_pct >= 0 ? '+' : '';
                        rEl.innerHTML = '<span class="pill ' + (m.hallucination_reduction_pct > 0 ? 'pill-ok' : '') + '">' + sign + m.hallucination_reduction_pct.toFixed(1) + '%</span>';
                    }
                    if (kEl && m.cohens_kappa !== null && m.cohens_kappa !== undefined) {
                        const cls = m.cohens_kappa >= 0.6 ? 'pill-ok' : 'pill-warn';
                        kEl.innerHTML = Number(m.cohens_kappa).toFixed(3) + ' <span class="pill ' + cls + '" style="font-size:10.5px;margin-left:0.25rem">' + (m.cohens_kappa >= 0.6 ? '>=0.6' : '<0.6') + '</span>';
                    }
                    if (cEl && m.ece !== null && m.ece !== undefined && m.brier_score !== null && m.brier_score !== undefined) {
                        cEl.textContent = Number(m.ece).toFixed(3) + ' / ' + Number(m.brier_score).toFixed(3);
                    }
                });
            } catch (_err) {
                form.submit();
            }
        });
    });
})();
</script>
@endsection
