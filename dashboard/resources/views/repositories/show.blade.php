@extends('layouts.app')

@section('title', $repoFullName)

@section('nav_context')
    <span class="nav-sep">/</span>
    <a class="nav-link" href="{{ route('repositories.index') }}" style="padding:0.15rem 0.3rem">{{ $owner }}</a>
    <span class="nav-sep">/</span>
    <strong style="font-size:13.5px">{{ $repo }}</strong>
    <form method="GET" action="{{ route('repositories.show', ['owner' => $owner, 'repo' => $repo]) }}" style="display:inline-flex;align-items:center;margin-left:0.35rem">
        <select name="branch" class="branch-select" onchange="this.form.submit()" aria-label="Select branch">
            <option value="all" {{ $selectedBranch === 'all' ? 'selected' : '' }}>All branches</option>
            @foreach($branches as $branchName)
                <option value="{{ $branchName }}" {{ $selectedBranch === $branchName ? 'selected' : '' }}>
                    {{ $branchName }}{{ in_array($branchName, $initializedBranches, true) ? ' ✓' : '' }}
                </option>
            @endforeach
        </select>
    </form>
@endsection

@section('content')
{{-- Repository Context Header --}}
<div class="row between" style="margin-bottom:0.9rem">
    <div>
        <div class="row" style="gap:0.5rem">
            <h1 style="margin:0">{{ $repoFullName }}</h1>
            <code style="font-size:12px">{{ $selectedBranch === 'all' ? 'all branches' : $selectedBranch }}</code>
            @if(!empty($isReadOnlyPublic))
                <span class="pill pill-blue" title="Reviews run in dashboard-only mode without posting to GitHub">
                    Public · Read-Only
                </span>
            @endif
            @if(!empty($repoProfile))
                <span class="pill pill-ok"><span class="dot dot-ok"></span>Initialized ({{ $repoProfile['branch'] ?? $targetInitBranch }})</span>
                <span class="pill mono">{{ $repoProfile['total_python_files'] ?? 0 }} .py</span>
                @if(!empty($repoProfile['python_requires']))
                    <span class="pill mono">Python {{ $repoProfile['python_requires'] }}</span>
                @endif
            @else
                <span class="pill pill-warn"><span class="dot dot-warn"></span>Branch Not Initialized</span>
            @endif
        </div>
        @if(!empty($repoProfile))
            <div class="muted" style="font-size:12px;margin-top:0.3rem">
                Packages: <span class="mono">{{ implode(', ', array_slice($repoProfile['top_level_packages'] ?? [], 0, 8)) ?: 'root' }}</span> ·
                Deps: <span class="mono">{{ implode(', ', array_slice($repoProfile['dependencies'] ?? [], 0, 10)) ?: 'none' }}</span>
                @if(empty($isReadOnlyPublic))
                    · Webhook: <span>{{ !empty($repoProfile['webhook_ready']) ? 'ready' : 'secret unset' }}</span>
                @endif
            </div>
        @endif
    </div>

    <div class="row">
        <form method="POST" action="{{ route('repositories.initialize') }}">
            @csrf
            <input type="hidden" name="repo_full_name" value="{{ $repoFullName }}" />
            <input type="hidden" name="branch" value="{{ $targetInitBranch }}" />
            <input type="hidden" name="access_mode" value="{{ $accessMode ?? 'writable' }}" />
            <input type="hidden" name="is_external" value="{{ !empty($isExternal) ? '1' : '0' }}" />
            <button type="submit" class="btn btn-xs">
                {{ !empty($repoProfile) ? 'Re-initialize ' . $targetInitBranch : 'Initialize ' . $targetInitBranch }}
            </button>
        </form>
        @if(!empty($isReadOnlyPublic) || !empty($isExternal))
            <a class="btn btn-xs" href="{{ route('benchmarks.index', ['repo' => $repoFullName, 'branch' => $targetInitBranch]) }}">Benchmark PRs</a>
        @endif
        <a class="btn btn-xs" href="https://github.com/{{ $repoFullName }}" target="_blank" rel="noopener">GitHub &nearr;</a>
    </div>
</div>

{{-- Slim Inline Metrics Strip --}}
<div class="metrics-strip">
    <div class="metric-item">
        <span class="k">PRs Reviewed</span>
        <span class="v">{{ $hub['total_reviews'] ?? 0 }}</span>
    </div>
    <span class="metric-divider"></span>
    <div class="metric-item">
        <span class="k">Median Latency</span>
        <span class="v">{{ number_format((float) ($hub['latency']['median_seconds'] ?? 0), 2) }}s</span>
        <span class="pill {{ ($hub['latency']['median_within_sla'] ?? true) ? 'pill-ok' : 'pill-danger' }}" style="font-size:11px">
            &lt;= 2m SLA
        </span>
    </div>
    <span class="metric-divider"></span>
    <div class="metric-item">
        <span class="k">Avg Tokens</span>
        <span class="v">{{ number_format((float) ($observability['avg_tokens_used'] ?? 0), 0) }} / 100k</span>
    </div>
    <span class="metric-divider"></span>
    <div class="metric-item">
        <span class="k">Active Reviews</span>
        <span class="v">{{ $hub['concurrency']['active'] ?? 0 }} / {{ $hub['concurrency']['max'] ?? 50 }}</span>
    </div>
</div>

{{-- Pull Requests List --}}
<section class="surface-flush">
    <div class="row between" style="padding:0.7rem 1.15rem;border-bottom:1px solid var(--border);background:var(--canvas)">
        <span style="font-size:12.5px;font-weight:600;color:var(--text-secondary)">
            Pull Requests ({{ count($pullRequests) }})
            @if($selectedBranch !== 'all')
                <span class="muted" style="font-weight:400">targeting <code>{{ $selectedBranch }}</code></span>
            @endif
        </span>
        <span class="muted" style="font-size:12px">Human-in-the-loop quality gate · CR_05 / CR_09</span>
    </div>

    @forelse($pullRequests as $pr)
        @php
            $audit = $pr['audit'];
            $isOpen = $pr['state'] === 'open';
            $isMerged = $pr['state'] === 'merged';
            $hasCritical = (bool) $pr['has_unaddressed_critical'];
            $reviewId = (string) ($audit['audit_id'] ?? $audit['review_id'] ?? '');
            $isActivePr = ($activePr === (int) $pr['number']);
            $progressUrl = route('repositories.prs.progress', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]);
        @endphp

        <div class="pr-row" id="pr-row-{{ $pr['number'] }}">
            <div class="row between" style="align-items:flex-start">
                <div style="min-width:0;flex:1">
                    <div class="row" style="gap:0.45rem">
                        <span class="dot {{ $isOpen ? 'dot-ok' : ($isMerged ? 'dot-purple' : 'dot-danger') }}"></span>
                        <span class="mono muted" style="font-size:12.5px">#{{ $pr['number'] }}</span>
                        <strong style="font-size:14px">{{ $pr['title'] }}</strong>
                        <span class="pill {{ $isOpen ? 'pill-ok' : ($isMerged ? 'pill-purple' : 'pill-danger') }}">
                            {{ ucfirst($pr['state']) }}
                        </span>
                    </div>

                    <div class="row muted" style="font-size:12px;margin-top:0.3rem;gap:0.55rem">
                        <span>{{ $pr['author'] }}</span>
                        <span>·</span>
                        <span class="mono">{{ $pr['head_branch'] ?: substr($pr['head_sha'], 0, 7) }} &rarr; {{ $pr['base_branch'] }}</span>
                        @if($audit)
                            @php
                                $ov = is_array($audit['pr_overview'] ?? null) ? $audit['pr_overview'] : null;
                                $ovVerdict = (string) ($ov['overall_verdict'] ?? '');
                                $ovBadge = match ($ovVerdict) {
                                    'ready_to_merge' => ['Ready to Merge', 'pill-ok'],
                                    'needs_minor_fixes' => ['Needs Minor Fixes', 'pill-warn'],
                                    'changes_requested' => ['Changes Requested', 'pill-danger'],
                                    default => null,
                                };
                            @endphp
                            <span>·</span>
                            <span class="pill pill-blue" style="font-size:11.5px">Reviewed ({{ $audit['debate_rounds_executed'] ?? 1 }} rd)</span>
                            @if($ovBadge)
                                <span class="pill {{ $ovBadge[1] }}" style="font-size:11.5px">{{ $ovBadge[0] }}</span>
                            @endif
                            @if(($audit['auto_posted_count'] ?? 0) > 0)
                                <span class="pill pill-ok" style="font-size:11.5px">{{ $audit['auto_posted_count'] }} Auto-Posted</span>
                            @endif
                            @if(($audit['human_review_count'] ?? 0) > 0)
                                <span class="pill pill-warn" style="font-size:11.5px">{{ $audit['human_review_count'] }} Human Review</span>
                            @endif
                            @if(($audit['meta_arbitrations_triggered'] ?? 0) > 0)
                                <span class="pill pill-purple" style="font-size:11.5px">Meta-Agent Arbitrated</span>
                            @endif
                        @else
                            <span>·</span>
                            <span>Not reviewed yet</span>
                        @endif
                    </div>
                </div>

                {{-- Crisp Minimalist Action Bar --}}
                <div class="row" style="flex-shrink:0">
                    <form method="POST"
                          action="{{ route('repositories.prs.review', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}"
                          class="js-run-review-form"
                          data-pr="{{ $pr['number'] }}"
                          data-progress-url="{{ $progressUrl }}">
                        @csrf
                        <input type="hidden" name="branch" value="{{ $selectedBranch }}" />
                        <input type="hidden" name="publish_to_github" value="{{ !empty($isReadOnlyPublic) ? '0' : '1' }}" />
                        <button type="submit" class="btn btn-primary btn-xs">
                            {{ $audit ? 'Re-run Review' : 'Run Review' }}
                        </button>
                    </form>

                    @if($reviewId !== '')
                        <a class="btn btn-xs" href="{{ route('reviews.audit', ['reviewId' => $reviewId]) }}">View Review</a>
                    @endif

                    @if(empty($isReadOnlyPublic))
                        <button type="button" class="btn btn-xs"
                                onclick="document.getElementById('comment-dialog-{{ $pr['number'] }}').showModal()">
                            Comment
                        </button>

                        <button type="button" class="btn btn-xs"
                                onclick="document.getElementById('review-dialog-{{ $pr['number'] }}').showModal()">
                            Review
                        </button>

                        <button type="button" class="btn btn-ok btn-xs"
                                {{ !$isOpen ? 'disabled' : '' }}
                                onclick="document.getElementById('merge-dialog-{{ $pr['number'] }}').showModal()">
                            Merge
                        </button>

                        @if(!$isMerged)
                            <form method="POST"
                                  action="{{ route('repositories.prs.state', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}"
                                  onsubmit="return confirm('Confirm {{ $isOpen ? 'closing' : 'reopening' }} PR #{{ $pr['number'] }} on GitHub?')">
                                @csrf
                                <input type="hidden" name="state" value="{{ $isOpen ? 'closed' : 'open' }}" />
                                <button type="submit" class="btn {{ $isOpen ? 'btn-danger' : '' }} btn-xs">
                                    {{ $isOpen ? 'Close' : 'Reopen' }}
                                </button>
                            </form>
                        @endif
                    @endif

                    <a class="btn btn-xs" href="{{ $pr['html_url'] }}" target="_blank" rel="noopener">GitHub &nearr;</a>
                </div>
            </div>

            {{-- Live Debate Progress Panel (shown immediately when Run Review is clicked or active_pr matches) --}}
            <div id="live-progress-{{ $pr['number'] }}"
                 class="surface"
                 style="margin:0.75rem 0 0;padding:0.85rem 1rem;background:var(--canvas);display:{{ $isActivePr ? 'block' : 'none' }}"
                 data-pr="{{ $pr['number'] }}"
                 data-progress-url="{{ $progressUrl }}"
                 data-review-id="{{ $isActivePr ? $activeReviewId : '' }}">
                <div class="row between">
                    <div class="row">
                        <span class="dot dot-warn" id="progress-dot-{{ $pr['number'] }}"></span>
                        <strong id="progress-stage-{{ $pr['number'] }}" style="font-size:13px">Queued for multi-agent debate...</strong>
                    </div>
                    <span class="mono muted" id="progress-meta-{{ $pr['number'] }}" style="font-size:12px">0% · 0.0s</span>
                </div>
                <div class="bar-track" style="margin-top:0.5rem">
                    <div class="bar-fill" id="progress-bar-{{ $pr['number'] }}" style="width:5%"></div>
                </div>
                <div class="stepper" id="progress-steps-{{ $pr['number'] }}">
                    <div class="step-pill" data-step="1">1. Diff &amp; AST</div>
                    <div class="step-pill" data-step="2">2. Round 1</div>
                    <div class="step-pill" data-step="3">3. Cross-Exam</div>
                    <div class="step-pill" data-step="4">4. Consensus</div>
                    <div class="step-pill" data-step="5">5. Done</div>
                </div>
                <div id="progress-error-{{ $pr['number'] }}" class="alert alert-danger" style="display:none;margin:0.5rem 0 0;font-size:12.5px"></div>
                <div id="progress-events-{{ $pr['number'] }}" style="margin-top:0.5rem;max-height:200px;overflow-y:auto;font-size:12.5px"></div>
            </div>

            {{-- Expandable PR Overview, Final Agent Comments & Full Readable Debate Thread --}}
            @if($audit)
                <details>
                    <summary>
                        PR Overview, Final Agent Comments &amp; Debate Thread ·
                        <span class="mono muted" style="font-weight:400">
                            {{ count($audit['agent_final_comments'] ?? []) }} agent(s) ·
                            {{ count($audit['round_1'] ?? []) }} Round 1 claim(s) ·
                            {{ count($audit['cross_examination'] ?? []) }} cross-exam turn(s) ·
                            {{ number_format((int) ($audit['total_tokens_used'] ?? 0)) }} tokens
                        </span>
                    </summary>
                    <div style="margin-top:0.75rem">
                        @include('partials.debate_thread', ['audit' => $audit, 'readOnlyPublic' => !empty($isReadOnlyPublic)])
                    </div>
                </details>
            @endif

            {{-- Maintainer Write Dialogs (omitted in read_only_public mode) --}}
            @if(empty($isReadOnlyPublic))
            <dialog id="comment-dialog-{{ $pr['number'] }}">
                <h2 style="margin-bottom:0.65rem">Comment on PR #{{ $pr['number'] }}</h2>
                <form method="POST" action="{{ route('repositories.prs.comments', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}">
                    @csrf
                    <label>Comment (Markdown)
                        <textarea name="body" required placeholder="Write a comment..."></textarea>
                    </label>
                    <div class="row" style="justify-content:flex-end">
                        <button type="button" class="btn btn-xs" onclick="this.closest('dialog').close()">Cancel</button>
                        <button type="submit" class="btn btn-primary btn-xs">Post Comment</button>
                    </div>
                </form>
            </dialog>

            <dialog id="review-dialog-{{ $pr['number'] }}">
                <h2 style="margin-bottom:0.65rem">Submit Review on PR #{{ $pr['number'] }}</h2>
                <form method="POST" action="{{ route('repositories.prs.github_review', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}">
                    @csrf
                    <label>Decision
                        <select name="event" required>
                            <option value="APPROVE">APPROVE</option>
                            <option value="REQUEST_CHANGES">REQUEST_CHANGES</option>
                        </select>
                    </label>
                    <label>Summary (required for Request Changes)
                        <textarea name="body" placeholder="Optional note or required change details..."></textarea>
                    </label>
                    <div class="row" style="justify-content:flex-end">
                        <button type="button" class="btn btn-xs" onclick="this.closest('dialog').close()">Cancel</button>
                        <button type="submit" class="btn btn-primary btn-xs">Submit Review</button>
                    </div>
                </form>
            </dialog>

            <dialog id="merge-dialog-{{ $pr['number'] }}">
                <h2 style="margin-bottom:0.5rem">Merge PR #{{ $pr['number'] }}</h2>
                <p class="muted" style="font-size:12.5px">
                    Merges into <code>{{ $pr['base_branch'] }}</code> via your GitHub OAuth credentials.
                </p>
                @if($hasCritical)
                    <div class="alert alert-danger" style="font-size:12.5px">
                        Unaddressed <strong>CRITICAL</strong> finding(s) detected. Explicitly confirm override below to merge.
                    </div>
                @endif
                <form method="POST" action="{{ route('repositories.prs.merge', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}">
                    @csrf
                    <input type="hidden" name="has_critical_findings" value="{{ $hasCritical ? '1' : '0' }}" />
                    <label>Merge Method
                        <select name="merge_method" required>
                            <option value="merge">Create a merge commit (merge)</option>
                            <option value="squash">Squash and merge (squash)</option>
                            <option value="rebase">Rebase and merge (rebase)</option>
                        </select>
                    </label>
                    <label>Optional Commit Title
                        <input type="text" name="commit_title" placeholder="GitHub default" />
                    </label>
                    <label style="display:flex;align-items:center">
                        <input type="checkbox" name="confirm_merge" value="1" required />
                        Confirm merge of PR #{{ $pr['number'] }}.
                    </label>
                    @if($hasCritical)
                        <label style="display:flex;align-items:center;color:var(--danger)">
                            <input type="checkbox" name="confirm_critical_override" value="1" required />
                            Acknowledge Critical finding(s) and override merge gate.
                        </label>
                    @endif
                    <div class="row" style="justify-content:flex-end;margin-top:0.75rem">
                        <button type="button" class="btn btn-xs" onclick="this.closest('dialog').close()">Cancel</button>
                        <button type="submit" class="btn btn-ok btn-xs">Confirm Merge</button>
                    </div>
                </form>
            </dialog>
            @endif
        </div>
    @empty
        <div class="pr-row muted">
            No pull requests found
            @if($selectedBranch !== 'all')
                targeting <code>{{ $selectedBranch }}</code>.
                <a class="link" href="{{ route('repositories.show', ['owner' => $owner, 'repo' => $repo, 'branch' => 'all']) }}">View all branches</a>
            @else
                for this repository.
            @endif
        </div>
    @endforelse
</section>

<script>
(function() {
    const STAGE_LABELS = {
        queued: 'Queued for review...',
        parsing_diff: 'Fetching diff & normalizing AST...',
        round_1_analysis: 'Round 1 · Independent agent analysis...',
        round_2_cross_exam: 'Round 2 · Peer cross-examination...',
        round_3_cross_exam: 'Round 3 · Final cross-examination...',
        consensus_voting: 'Clustering claims & weighted voting...',
        meta_arbitration: 'Meta-Agent resolving split votes...',
        posting_comments: 'Posting consensus review to GitHub...',
        completed: 'Consensus review completed.',
        failed: 'Review failed.'
    };

    const SPEAKER_STYLE = {
        security: 'pill-danger',
        performance: 'pill-blue',
        clean_code: 'pill-ok',
        meta_agent: 'pill-purple',
        orchestrator: ''
    };

    function escapeHtml(str) {
        return String(str || '').replace(/[&<>"']/g, (m) => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }[m]));
    }

    const activeTimers = {};

    function renderProgress(prNum, data) {
        const box = document.getElementById('live-progress-' + prNum);
        if (!box) return;
        box.style.display = 'block';

        const stage = data.stage || 'queued';
        const pct = Number(data.percentage || 0);
        const stepIdx = Number(data.step_index || 0);
        const elapsed = Number(data.elapsed_seconds || 0).toFixed(1);

        const stageEl = document.getElementById('progress-stage-' + prNum);
        const metaEl = document.getElementById('progress-meta-' + prNum);
        const barEl = document.getElementById('progress-bar-' + prNum);
        const dotEl = document.getElementById('progress-dot-' + prNum);
        const errEl = document.getElementById('progress-error-' + prNum);
        const eventsEl = document.getElementById('progress-events-' + prNum);
        const stepsEl = document.getElementById('progress-steps-' + prNum);

        if (stageEl) stageEl.textContent = STAGE_LABELS[stage] || stage;
        if (metaEl) metaEl.textContent = pct + '% · ' + elapsed + 's';
        if (barEl) barEl.style.width = Math.max(5, Math.min(100, pct)) + '%';

        if (dotEl) {
            dotEl.className = 'dot ' + (stage === 'completed' ? 'dot-ok' : (stage === 'failed' ? 'dot-danger' : 'dot-warn'));
        }

        if (stepsEl) {
            stepsEl.querySelectorAll('.step-pill').forEach((el) => {
                const s = Number(el.dataset.step);
                el.classList.remove('done', 'active', 'failed');
                if (stage === 'failed' && s === stepIdx) el.classList.add('failed');
                else if (stage === 'completed' || s < stepIdx) el.classList.add('done');
                else if (s === stepIdx) el.classList.add('active');
            });
        }

        if (errEl) {
            if (data.error) {
                errEl.style.display = 'block';
                errEl.textContent = data.error;
            } else {
                errEl.style.display = 'none';
            }
        }

        if (eventsEl && Array.isArray(data.events)) {
            eventsEl.innerHTML = data.events.map((ev) => {
                const sp = ev.speaker || 'orchestrator';
                const cls = SPEAKER_STYLE[sp] || '';
                return '<div style="padding:0.28rem 0;border-top:1px solid var(--border);display:flex;gap:0.5rem;align-items:baseline">'
                    + '<span class="pill ' + cls + '" style="font-size:11px">' + escapeHtml(sp) + '</span>'
                    + '<span style="color:var(--text-secondary)">' + escapeHtml(ev.message) + '</span>'
                    + '</div>';
            }).join('');
            eventsEl.scrollTop = eventsEl.scrollHeight;
        }
    }

    function startPolling(prNum, baseUrl, reviewId) {
        if (activeTimers[prNum]) clearInterval(activeTimers[prNum]);
        const pollOnce = async () => {
            const url = reviewId ? (baseUrl + '?review_id=' + encodeURIComponent(reviewId)) : baseUrl;
            try {
                const res = await fetch(url, { headers: { 'Accept': 'application/json' } });
                if (!res.ok) return;
                const data = await res.json();
                if (!data || data.stage === 'idle') return;
                renderProgress(prNum, data);
                if (data.stage === 'completed') {
                    clearInterval(activeTimers[prNum]);
                    delete activeTimers[prNum];
                    const cleanUrl = new URL(window.location.href);
                    cleanUrl.searchParams.delete('active_pr');
                    cleanUrl.searchParams.delete('active_review');
                    setTimeout(() => { window.location.href = cleanUrl.toString(); }, 800);
                } else if (data.stage === 'failed') {
                    clearInterval(activeTimers[prNum]);
                    delete activeTimers[prNum];
                }
            } catch (_err) {}
        };
        pollOnce();
        activeTimers[prNum] = setInterval(pollOnce, 1500);
    }

    // Intercept Run Review clicks for instant live progress without page flicker
    document.querySelectorAll('.js-run-review-form').forEach((form) => {
        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            const prNum = form.dataset.pr;
            const progressUrl = form.dataset.progressUrl;
            const btn = form.querySelector('button[type="submit"]');
            if (btn) { btn.disabled = true; btn.textContent = 'Running...'; }
            renderProgress(prNum, { stage: 'queued', step_index: 0, percentage: 5, elapsed_seconds: 0, events: [] });
            try {
                const res = await fetch(form.action, {
                    method: 'POST',
                    headers: {
                        'Accept': 'application/json',
                        'X-CSRF-TOKEN': document.querySelector('meta[name="csrf-token"]')?.content || '',
                    },
                    body: new FormData(form),
                });
                const payload = await res.json();
                if (!res.ok) {
                    renderProgress(prNum, { stage: 'failed', step_index: 5, percentage: 100, error: payload.error || 'Failed to queue review.', events: [] });
                    if (btn) { btn.disabled = false; btn.textContent = 'Run Review'; }
                    return;
                }
                startPolling(prNum, progressUrl, payload.review_id || '');
            } catch (err) {
                renderProgress(prNum, { stage: 'failed', step_index: 5, percentage: 100, error: String(err), events: [] });
                if (btn) { btn.disabled = false; btn.textContent = 'Run Review'; }
            }
        });
    });

    // Resume polling if redirected with ?active_pr=...
    document.querySelectorAll('[id^="live-progress-"]').forEach((box) => {
        if (box.style.display === 'block') {
            startPolling(box.dataset.pr, box.dataset.progressUrl, box.dataset.reviewId || '');
        }
    });
})();
</script>
@endsection
