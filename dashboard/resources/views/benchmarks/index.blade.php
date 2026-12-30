@extends('layouts.app')

@section('title', 'Benchmarks')

@section('content')
<div class="row between" style="margin-bottom:0.9rem">
    <div>
        <h1 style="margin:0">Automated Benchmark Suite</h1>
        <p class="muted" style="margin:0.2rem 0 0;font-size:13px">
            Compare <strong>SAST (Bandit)</strong> vs. <strong>Single-LLM Baseline</strong> vs. <strong>MACQAS Multi-Agent</strong> under deterministic inference (<code>temperature = 0</code>, <code>CR_03</code> / <code>CR_07</code> / <code>CR_09</code>).
        </p>
    </div>
    <div class="row">
        <a class="btn btn-xs {{ $activeTab === 'public_repo' ? 'btn-primary' : '' }}" href="{{ route('benchmarks.index', ['mode' => 'public_repo', 'repo' => $selectedRepo]) }}">
            Public Repository Mode
        </a>
        <a class="btn btn-xs {{ $activeTab === 'dataset' ? 'btn-primary' : '' }}" href="{{ route('benchmarks.index', ['mode' => 'dataset']) }}">
            Labeled Dataset Mode
        </a>
    </div>
</div>

@if($activeTab === 'public_repo')
    {{-- Panel A: Public Repository Benchmark Mode --}}
    <section class="surface">
        <div class="row between" style="margin-bottom:0.75rem">
            <div>
                <h2 style="margin:0">New Public Repository Benchmark</h2>
                <p class="muted" style="margin:0.15rem 0 0;font-size:12.5px">
                    Always runs in strictly read-only mode (<code>publish_to_github = false</code>) — zero comments posted to GitHub.
                </p>
            </div>
            <a class="link muted" style="font-size:12.5px" href="{{ route('repositories.index') }}">+ Add Public Repo URL</a>
        </div>

        {{-- Repository Picker (GET reload to load recent PRs from GitHub) --}}
        <form method="GET" action="{{ route('benchmarks.index') }}" class="row" style="margin-bottom:0.9rem;align-items:flex-end">
            <input type="hidden" name="mode" value="public_repo" />
            <label style="flex:2;margin-bottom:0">Target Repository
                <select name="repo" onchange="this.form.submit()">
                    @if(empty($repositories))
                        <option value="">No initialized repositories yet</option>
                    @endif
                    @foreach($repositories as $r)
                        <option value="{{ $r['full_name'] }}" {{ strtolower($selectedRepo) === strtolower($r['full_name']) ? 'selected' : '' }}>
                            {{ $r['full_name'] }} ({{ $r['branch'] }}){{ $r['access_mode'] === 'read_only_public' ? ' · Public Read-Only' : '' }}
                        </option>
                    @endforeach
                </select>
            </label>
            <button type="submit" class="btn">Load PRs</button>
        </form>

        <form method="POST" action="{{ route('benchmarks.run') }}">
            @csrf
            <input type="hidden" name="repo_full_name" value="{{ $selectedRepo }}" />
            <input type="hidden" name="branch" value="{{ $selectedBranch }}" />

            <div class="grid-2" style="margin-bottom:0.85rem">
                <div>
                    <div style="font-size:12.5px;font-weight:500;color:var(--text-secondary);margin-bottom:0.4rem">
                        Pull Request Selection
                    </div>
                    <div class="row" style="margin-bottom:0.55rem">
                        <label style="display:inline-flex;align-items:center;margin:0;font-weight:400">
                            <input type="radio" name="pr_selection_mode" value="latest" {{ empty($recentPrs) ? 'checked' : '' }} style="width:auto;margin:0 0.35rem 0 0" />
                            Latest PRs:
                        </label>
                        <select name="latest_count" style="width:auto;margin:0;padding:0.25rem 0.5rem">
                            <option value="5">Latest 5 PRs</option>
                            <option value="10">Latest 10 PRs</option>
                            <option value="20">Latest 20 PRs</option>
                        </select>
                        @if(!empty($recentPrs))
                            <label style="display:inline-flex;align-items:center;margin:0 0 0 0.5rem;font-weight:400">
                                <input type="radio" name="pr_selection_mode" value="custom" checked style="width:auto;margin:0 0.35rem 0 0" />
                                Check specific PRs below
                            </label>
                        @endif
                    </div>

                    @if(!empty($recentPrs))
                        <div style="max-height:190px;overflow-y:auto;border:1px solid var(--border);border-radius:6px;padding:0.45rem 0.65rem;background:var(--canvas)">
                            @foreach($recentPrs as $idx => $pr)
                                <label style="display:flex;align-items:center;gap:0.45rem;margin-bottom:0.3rem;font-weight:400;font-size:12.5px">
                                    <input type="checkbox" name="pr_numbers[]" value="{{ $pr['number'] }}" {{ $idx < 5 ? 'checked' : '' }} />
                                    <span class="mono muted">#{{ $pr['number'] }}</span>
                                    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ $pr['title'] ?? 'PR' }}</span>
                                </label>
                            @endforeach
                        </div>
                    @else
                        <label style="margin-bottom:0">PR Numbers (comma-separated, e.g. 42, 43)
                            <input type="text" name="manual_prs" placeholder="42, 43" />
                        </label>
                    @endif
                </div>

                <div>
                    <div style="font-size:12.5px;font-weight:500;color:var(--text-secondary);margin-bottom:0.4rem">
                        Systems to Benchmark
                    </div>
                    <div style="border:1px solid var(--border);border-radius:6px;padding:0.65rem 0.8rem;background:var(--canvas)">
                        <label style="display:flex;align-items:center;margin-bottom:0.45rem;font-weight:400">
                            <input type="checkbox" name="systems[]" value="sast" checked />
                            <span><strong>SAST (Bandit)</strong> — Static Python security scanner (temp files deleted in <code>finally</code>)</span>
                        </label>
                        <label style="display:flex;align-items:center;margin-bottom:0.45rem;font-weight:400">
                            <input type="checkbox" name="systems[]" value="single_llm" checked />
                            <span><strong>Single-LLM Baseline</strong> — Monolithic prompt, same model &amp; <code>temperature = 0</code></span>
                        </label>
                        <label style="display:flex;align-items:center;margin-bottom:0;font-weight:400">
                            <input type="checkbox" name="systems[]" value="macqas" checked />
                            <span><strong>MACQAS Multi-Agent</strong> — Debate + Weighted Consensus + Meta-Agent (read-only)</span>
                        </label>
                    </div>
                </div>
            </div>

            <div class="row between">
                <span class="pill pill-blue">Public · Read-Only · Zero GitHub Writes</span>
                <button type="submit" class="btn btn-primary" {{ $selectedRepo === '' ? 'disabled' : '' }}>
                    Start Benchmark
                </button>
            </div>
        </form>
    </section>
@else
    {{-- Panel B: Labeled Dataset Benchmark Mode --}}
    <section class="surface">
        <div class="row between" style="margin-bottom:0.75rem">
            <div>
                <h2 style="margin:0">New Labeled Dataset Benchmark</h2>
                <p class="muted" style="margin:0.15rem 0 0;font-size:12.5px">
                    Automatically computes <strong>Precision, Recall, F1, Line-Level IoU (&gt;= 0.5), Hallucination Rate, Cohen's κ, ECE, and Brier Score</strong> without persisting raw code (<code>CR_09</code>).
                </p>
            </div>
            <span class="pill">Offline Ground-Truth Mode</span>
        </div>

        <form method="POST" action="{{ route('benchmarks.run_dataset') }}" enctype="multipart/form-data">
            @csrf
            <div class="grid-2" style="margin-bottom:0.85rem">
                <div>
                    <label>Built-In Curated Dataset
                        <select name="dataset_id">
                            @forelse($datasets as $ds)
                                <option value="{{ $ds['dataset_id'] }}">
                                    {{ $ds['name'] }} ({{ $ds['sample_count'] }} samples, {{ $ds['clean_samples'] ?? 0 }} clean)
                                </option>
                            @empty
                                <option value="synthetic_python_prs">Synthetic Fault-Injected Python PRs (20 Samples)</option>
                            @endforelse
                        </select>
                    </label>

                    <label>Or Upload Custom JSON / JSONL Dataset (BigCodeBench, SecurityEval, Synthetic PRs)
                        <input type="file" name="dataset_file" accept=".json,.jsonl" style="margin-top:0.25rem;font-size:12.5px" />
                    </label>

                    <div class="grid-2">
                        <label style="margin-bottom:0">Custom Label (optional)
                            <input type="text" name="dataset_name" placeholder="e.g. securityeval-slice" />
                        </label>
                        <label style="margin-bottom:0">Max Samples
                            <input type="number" name="max_samples" min="1" max="200" value="20" />
                        </label>
                    </div>
                </div>

                <div>
                    <div style="font-size:12.5px;font-weight:500;color:var(--text-secondary);margin-bottom:0.4rem">
                        Systems to Benchmark
                    </div>
                    <div style="border:1px solid var(--border);border-radius:6px;padding:0.65rem 0.8rem;background:var(--canvas)">
                        <label style="display:flex;align-items:center;margin-bottom:0.45rem;font-weight:400">
                            <input type="checkbox" name="systems[]" value="sast" checked />
                            <span><strong>SAST (Bandit)</strong> — Deterministic static analysis baseline</span>
                        </label>
                        <label style="display:flex;align-items:center;margin-bottom:0.45rem;font-weight:400">
                            <input type="checkbox" name="systems[]" value="single_llm" checked />
                            <span><strong>Single-LLM Baseline</strong> — Monolithic prompt at <code>temperature = 0</code></span>
                        </label>
                        <label style="display:flex;align-items:center;margin-bottom:0;font-weight:400">
                            <input type="checkbox" name="systems[]" value="macqas" checked />
                            <span><strong>MACQAS Multi-Agent</strong> — Full Debate + Consensus + Meta-Agent</span>
                        </label>
                    </div>
                </div>
            </div>

            <div class="row between">
                <span class="muted" style="font-size:12px">Uploaded diffs/source are processed strictly in memory and never stored in SQLite (<code>CR_09</code>).</span>
                <button type="submit" class="btn btn-primary">Start Dataset Benchmark</button>
            </div>
        </form>
    </section>
@endif

{{-- Past Benchmark Runs Table --}}
<section class="surface-flush">
    <div class="row between" style="padding:0.7rem 1rem;border-bottom:1px solid var(--border);background:var(--canvas)">
        <span style="font-size:12.5px;font-weight:600;color:var(--text-secondary)">Past &amp; Active Benchmark Runs ({{ count($runs) }})</span>
        <span class="muted" style="font-size:12px">Persisted in SQLite (<code>data/macqas_state.db</code>)</span>
    </div>
    <table>
        <thead>
            <tr>
                <th>Run ID</th>
                <th>Mode &amp; Target</th>
                <th>Items</th>
                <th>Systems</th>
                <th>MACQAS Median</th>
                <th>Status</th>
                <th style="text-align:right">Report</th>
            </tr>
        </thead>
        <tbody>
        @forelse($runs as $r)
            @php
                $st = (string) ($r['status'] ?? 'queued');
                $stClass = match ($st) {
                    'completed' => 'pill-ok',
                    'failed' => 'pill-danger',
                    'stopped' => 'pill-blue',
                    'paused' => 'pill-purple',
                    default => 'pill-warn',
                };
                $targetLabel = ($r['mode'] ?? '') === 'dataset'
                    ? (string) ($r['dataset_name'] ?? 'dataset')
                    : (string) ($r['repo_full_name'] ?? '');
            @endphp
            <tr>
                <td class="mono" style="font-size:12px">{{ $r['run_id'] }}</td>
                <td>
                    <span class="pill" style="font-size:11px;margin-right:0.35rem">{{ ($r['mode'] ?? '') === 'dataset' ? 'Dataset' : 'Public Repo' }}</span>
                    <strong>{{ $targetLabel }}</strong>
                </td>
                <td class="mono">{{ $r['item_count'] ?? 0 }}</td>
                <td class="mono muted" style="font-size:12px">{{ implode(', ', $r['systems'] ?? []) }}</td>
                <td class="mono">
                    @if($r['macqas_median_latency'] !== null)
                        {{ number_format((float) $r['macqas_median_latency'], 2) }}s
                    @else
                        —
                    @endif
                </td>
                <td><span class="pill {{ $stClass }}">{{ ucfirst($st) }}</span></td>
                <td style="text-align:right">
                    <a class="btn btn-xs" href="{{ route('benchmarks.show', ['runId' => $r['run_id']]) }}">View Report</a>
                </td>
            </tr>
        @empty
            <tr>
                <td colspan="7" class="muted">No benchmark runs recorded yet. Start one above.</td>
            </tr>
        @endforelse
        </tbody>
    </table>
</section>
@endsection
