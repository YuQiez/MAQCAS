@extends('layouts.app')

@section('title', $repoFullName . ' — PR Dashboard')

@section('content')
<div class="flex-row" style="justify-content:space-between;margin-bottom:1rem">
    <div>
        <p style="margin:0 0 0.25rem"><a class="link" href="{{ route('repositories.index') }}">&larr; Switch Repository</a></p>
        <h1 style="margin:0">{{ $repoFullName }}</h1>
        <div class="flex-row" style="margin-top:0.4rem">
            @if(!empty($repoProfile))
                <span class="badge badge-ok">Initialized</span>
                <span class="badge badge-info">{{ $repoProfile['total_python_files'] ?? 0 }} Python file(s)</span>
                @if(!empty($repoProfile['python_requires']))
                    <span class="badge badge-info">Python {{ $repoProfile['python_requires'] }}</span>
                @endif
                <span class="badge {{ !empty($repoProfile['webhook_ready']) ? 'badge-ok' : 'badge-warn' }}">
                    Webhook {{ !empty($repoProfile['webhook_ready']) ? 'Ready' : 'Secret Unset' }}
                </span>
            @else
                <span class="badge badge-warn">Not Initialized in MACQAS</span>
            @endif
        </div>
    </div>

    <div class="flex-row">
        <form method="POST" action="{{ route('repositories.initialize') }}">
            @csrf
            <input type="hidden" name="repo_full_name" value="{{ $repoFullName }}" />
            <input type="hidden" name="default_branch" value="{{ $repoProfile['default_branch'] ?? 'main' }}" />
            <button type="submit" class="btn btn-secondary">
                {{ !empty($repoProfile) ? 'Re-initialize Context' : 'Initialize to MACQAS' }}
            </button>
        </form>
        <a class="btn btn-secondary" href="https://github.com/{{ $repoFullName }}" target="_blank" rel="noopener">
            Open on GitHub &nearr;
        </a>
    </div>
</div>

@if(!empty($repoProfile))
<section class="card" style="padding:0.75rem 1.1rem">
    <div style="font-size:0.86rem;color:var(--muted)">
        <strong>Detected Stack Context (<code>CR_09</code> sanitized — zero raw code stored):</strong>
        Packages: <code>{{ implode(', ', array_slice($repoProfile['top_level_packages'] ?? [], 0, 10)) ?: 'root' }}</code> |
        Dependencies: <code>{{ implode(', ', array_slice($repoProfile['dependencies'] ?? [], 0, 15)) ?: 'none detected' }}</code>
    </div>
</section>
@endif

<section class="grid">
    <div class="card">
        <div class="metric-label">PRs Reviewed ({{ $repoFullName }})</div>
        <div class="metric-value">{{ $hub['total_reviews'] ?? 0 }}</div>
        <div style="font-size:0.84rem;color:var(--muted)">Today: {{ $hub['prs_analyzed_today'] ?? 0 }}</div>
    </div>
    <div class="card">
        <div class="metric-label">Median Latency (&lt;= 2 min SLA)</div>
        <div class="metric-value">{{ number_format((float) ($hub['latency']['median_seconds'] ?? 0), 2) }}s</div>
        <span class="badge {{ ($hub['latency']['median_within_sla'] ?? true) ? 'badge-ok' : 'badge-danger' }}">
            {{ ($hub['latency']['median_within_sla'] ?? true) ? 'Within 120s SLA' : 'Above SLA' }}
        </span>
    </div>
    <div class="card">
        <div class="metric-label">Avg Token Usage vs. 100k Cap (CR_07)</div>
        <div class="metric-value">{{ number_format((float) ($observability['avg_tokens_used'] ?? 0), 0) }} / 100,000</div>
        <div style="font-size:0.84rem;color:var(--muted)">{{ number_format((float) ($observability['token_utilization_pct'] ?? 0), 1) }}% avg utilization</div>
    </div>
    <div class="card">
        <div class="metric-label">Active Concurrent Reviews (CR_08)</div>
        <div class="metric-value">{{ $hub['concurrency']['active'] ?? 0 }} / {{ $hub['concurrency']['max'] ?? 50 }}</div>
        <span class="badge badge-info">Bounded Instance Pool</span>
    </div>
</section>

<h2 style="margin-bottom:0.75rem">Pull Requests &amp; Consensus Action Center ({{ count($pullRequests) }})</h2>

@forelse($pullRequests as $pr)
    @php
        $audit = $pr['audit'];
        $decisions = is_array($audit['decisions'] ?? null) ? $audit['decisions'] : [];
        $rounds = is_array($audit['debate_transcript'] ?? null) ? $audit['debate_transcript'] : [];
        $isOpen = $pr['state'] === 'open';
        $isMerged = $pr['state'] === 'merged';
        $hasCritical = (bool) $pr['has_unaddressed_critical'];
        $reviewId = (string) ($audit['audit_id'] ?? $audit['review_id'] ?? '');
    @endphp

    <section class="card" id="pr-card-{{ $pr['number'] }}">
        <div class="flex-row" style="justify-content:space-between;align-items:flex-start">
            <div>
                <h3 style="margin:0">
                    #{{ $pr['number'] }} &mdash; {{ $pr['title'] }}
                </h3>
                <div class="flex-row" style="margin-top:0.35rem;font-size:0.85rem;color:var(--muted)">
                    <span>Author: <strong>{{ $pr['author'] }}</strong></span>
                    @if(!empty($pr['head_sha']))
                        <span>Commit: <code>{{ substr($pr['head_sha'], 0, 7) }}</code></span>
                    @endif
                    <span class="badge {{ $isOpen ? 'badge-ok' : ($isMerged ? 'badge-purple' : 'badge-danger') }}">
                        {{ strtoupper($pr['state']) }}
                    </span>
                    @if($audit)
                        <span class="badge badge-info">MACQAS Reviewed ({{ $audit['debate_rounds_executed'] ?? 1 }} rd)</span>
                        @if(($audit['auto_posted_count'] ?? 0) > 0)
                            <span class="badge badge-ok">Auto-Posted: {{ $audit['auto_posted_count'] }}</span>
                        @endif
                        @if(($audit['human_review_count'] ?? 0) > 0)
                            <span class="badge badge-warn">Needs Human Review: {{ $audit['human_review_count'] }}</span>
                        @endif
                        @if(($audit['meta_arbitrations_triggered'] ?? 0) > 0)
                            <span class="badge badge-purple">Meta-Agent Arbitrated: {{ $audit['meta_arbitrations_triggered'] }}</span>
                        @endif
                    @else
                        <span class="badge badge-warn">Not Yet Reviewed by MACQAS</span>
                    @endif
                </div>
            </div>

            <div class="flex-row">
                @if($reviewId !== '')
                    <a class="btn btn-secondary btn-sm" href="{{ route('reviews.audit', ['reviewId' => $reviewId]) }}">
                        Full Audit Trail &rarr;
                    </a>
                @endif
                <a class="btn btn-secondary btn-sm" href="{{ $pr['html_url'] }}" target="_blank" rel="noopener">
                    Open on GitHub &nearr;
                </a>
            </div>
        </div>

        {{-- Expandable Consensus & Agent Discussion Panel --}}
        @if($audit)
            <details style="margin-top:0.85rem">
                <summary>
                    Consensus &amp; Agent Discussion Panel &mdash;
                    Outcome: {{ $audit['final_routing_outcome'] ?? 'reviewed' }} |
                    Tokens: {{ number_format((int) ($audit['total_tokens_used'] ?? 0)) }} |
                    {{ count($decisions) }} Clustered Finding(s)
                </summary>

                @if(!empty($audit['convergence_reason']))
                    <p style="color:var(--muted);font-size:0.88rem;margin:0.5rem 0">{{ $audit['convergence_reason'] }}</p>
                @endif

                {{-- Debate Rounds (Round 1 Independent + Round 2+ Cross-Examination) --}}
                @if(!empty($rounds))
                    <h4 style="margin:0.75rem 0 0.4rem">Multi-Agent Debate Transcript (Security, Performance, Clean Code)</h4>
                    @foreach($rounds as $round)
                        <div style="padding:0.55rem 0.75rem;border:1px solid var(--border);border-radius:6px;margin-bottom:0.5rem;background:var(--panel-alt)">
                            <strong>Round {{ $round['round_number'] }}</strong>
                            ({{ ($round['round_number'] ?? 1) === 1 ? 'Independent Analysis' : 'Cross-Examination' }}):
                            New Claims: {{ $round['new_claims_count'] ?? 0 }} |
                            Corroborations: {{ $round['corroborations_count'] ?? 0 }} |
                            Rebuttals: {{ $round['rebuttals_count'] ?? 0 }} |
                            Max Shift: {{ number_format((float) ($round['max_confidence_shift'] ?? 0), 3) }}
                            @foreach(($round['responses'] ?? []) as $resp)
                                <div style="font-size:0.84rem;margin-top:0.3rem;padding-top:0.3rem;border-top:1px solid var(--border)">
                                    <strong>{{ $resp['reviewer_role'] }}</strong> &rarr; <code>{{ $resp['claim_id'] }}</code>
                                    <span class="badge badge-info">{{ $resp['stance'] }}</span>
                                    ({{ round(((float) $resp['adjusted_confidence']) * 100) }}%): {{ $resp['rationale'] }}
                                </div>
                            @endforeach
                        </div>
                    @endforeach
                @endif

                {{-- Clustered Findings + Weighted Voting + Meta-Agent Arbitration + Human-Review Actions --}}
                <h4 style="margin:0.75rem 0 0.4rem">Clustered Consensus Decisions &amp; Weighted Votes</h4>
                @forelse($decisions as $decision)
                    @php
                        $findingId = (string) ($decision['finding_id'] ?: $decision['cluster_id']);
                        $routing = (string) ($decision['routing'] ?? '');
                        $actionStatus = (string) ($decision['human_action_status'] ?? 'pending');
                    @endphp
                    <div style="padding:0.7rem;border:1px solid var(--border);border-radius:8px;margin-bottom:0.6rem;background:var(--panel-alt)">
                        <div class="flex-row" style="justify-content:space-between">
                            <div>
                                <span class="badge {{ strtolower($decision['severity']) === 'critical' ? 'badge-danger' : 'badge-info' }}">
                                    {{ strtoupper((string) $decision['severity']) }}
                                </span>
                                <strong>{{ $decision['claim'] }}</strong>
                                <code>{{ $decision['file_path'] }}:L{{ $decision['line_start'] }}-L{{ $decision['line_end'] }}</code>
                            </div>
                            <div class="flex-row">
                                <span class="badge {{ $routing === 'auto_post_inline' ? 'badge-ok' : ($routing === 'human_review' ? 'badge-warn' : 'badge-danger') }}">
                                    {{ $routing }} ({{ round(((float) $decision['consensus_confidence']) * 100) }}%)
                                </span>
                                @if($actionStatus !== 'pending')
                                    <span class="badge badge-info">{{ $actionStatus }}</span>
                                @endif
                            </div>
                        </div>

                        <p style="margin:0.35rem 0;font-size:0.86rem;color:var(--muted)">
                            Weighted Vote Score: <strong>{{ number_format((float) ($decision['weighted_score'] ?? 0), 2) }}</strong> |
                            Verdict: <code>{{ strtoupper((string) $decision['final_verdict']) }}</code> &mdash;
                            {{ $decision['rationale'] }}
                        </p>

                        @if(!empty($decision['votes']))
                            <div style="font-size:0.82rem;color:var(--muted);margin-bottom:0.35rem">
                                <strong>Votes:</strong>
                                @foreach($decision['votes'] as $vote)
                                    <span class="badge badge-info" style="margin-right:0.3rem">
                                        {{ $vote['voter_role'] }}: {{ $vote['stance'] }} ({{ round(((float) $vote['confidence']) * 100) }}% &times; {{ $vote['specialization_weight'] }}w)
                                    </span>
                                @endforeach
                            </div>
                        @endif

                        @if(!empty($decision['arbitration']))
                            <div class="alert alert-warn" style="margin:0.4rem 0;padding:0.5rem 0.75rem;font-size:0.85rem">
                                <strong>Meta-Agent Arbitration:</strong>
                                <code>{{ strtoupper((string) $decision['arbitration']['verdict']) }}</code>
                                ({{ round(((float) $decision['arbitration']['final_confidence']) * 100) }}%) &mdash;
                                {{ $decision['arbitration']['rationale'] }}
                            </div>
                        @endif

                        @if($routing === 'human_review' && $actionStatus === 'pending' && $reviewId !== '')
                            <div class="flex-row" style="margin-top:0.5rem">
                                <form method="POST" action="{{ route('reviews.findings.post', ['reviewId' => $reviewId, 'findingId' => $findingId]) }}">
                                    @csrf
                                    <button type="submit" class="btn btn-ok btn-sm">Approve &amp; Post to GitHub</button>
                                </form>
                                <form method="POST" action="{{ route('reviews.findings.dismiss', ['reviewId' => $reviewId, 'findingId' => $findingId]) }}">
                                    @csrf
                                    <button type="submit" class="btn btn-secondary btn-sm">Dismiss</button>
                                </form>
                            </div>
                        @endif
                    </div>
                @empty
                    <p style="color:var(--muted);font-size:0.88rem">No clustered findings in this review.</p>
                @endforelse
            </details>
        @endif

        {{-- Per-PR Human-Initiated Action Bar --}}
        <div class="action-bar">
            <form method="POST" action="{{ route('repositories.prs.review', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}">
                @csrf
                <button type="submit" class="btn btn-sm">
                    {{ $audit ? 'Re-run AI Review' : 'Run AI Review' }}
                </button>
            </form>

            <button type="button" class="btn btn-secondary btn-sm"
                    onclick="document.getElementById('comment-dialog-{{ $pr['number'] }}').showModal()">
                Post Custom Comment
            </button>

            <button type="button" class="btn btn-secondary btn-sm"
                    onclick="document.getElementById('review-dialog-{{ $pr['number'] }}').showModal()">
                Submit Review (Approve / Request Changes)
            </button>

            <button type="button" class="btn btn-ok btn-sm"
                    {{ !$isOpen ? 'disabled' : '' }}
                    onclick="document.getElementById('merge-dialog-{{ $pr['number'] }}').showModal()">
                Merge PR
            </button>

            @if(!$isMerged)
                <form method="POST"
                      action="{{ route('repositories.prs.state', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}"
                      onsubmit="return confirm('Confirm {{ $isOpen ? 'closing' : 'reopening' }} PR #{{ $pr['number'] }} on GitHub?')">
                    @csrf
                    <input type="hidden" name="state" value="{{ $isOpen ? 'closed' : 'open' }}" />
                    <button type="submit" class="btn {{ $isOpen ? 'btn-danger' : 'btn-warn' }} btn-sm">
                        {{ $isOpen ? 'Close PR' : 'Reopen PR' }}
                    </button>
                </form>
            @endif
        </div>

        {{-- Dialog: Post Custom Comment --}}
        <dialog id="comment-dialog-{{ $pr['number'] }}">
            <h3 style="margin-top:0">Post Custom Comment on PR #{{ $pr['number'] }}</h3>
            <form method="POST" action="{{ route('repositories.prs.comments', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}">
                @csrf
                <label>Comment Body (Markdown supported)
                    <textarea name="body" required placeholder="Enter your review comment..."></textarea>
                </label>
                <div class="flex-row" style="justify-content:flex-end">
                    <button type="button" class="btn btn-secondary btn-sm" onclick="this.closest('dialog').close()">Cancel</button>
                    <button type="submit" class="btn btn-sm">Post Comment to GitHub</button>
                </div>
            </form>
        </dialog>

        {{-- Dialog: Submit Human Review (Approve / Request Changes) --}}
        <dialog id="review-dialog-{{ $pr['number'] }}">
            <h3 style="margin-top:0">Submit GitHub Review on PR #{{ $pr['number'] }}</h3>
            <form method="POST" action="{{ route('repositories.prs.github_review', ['owner' => $owner, 'repo' => $repo, 'number' => $pr['number']]) }}">
                @csrf
                <label>Review Decision
                    <select name="event" required>
                        <option value="APPROVE">APPROVE</option>
                        <option value="REQUEST_CHANGES">REQUEST_CHANGES</option>
                    </select>
                </label>
                <label>Review Summary (required for Request Changes)
                    <textarea name="body" placeholder="Optional approval note or required change request details..."></textarea>
                </label>
                <div class="flex-row" style="justify-content:flex-end">
                    <button type="button" class="btn btn-secondary btn-sm" onclick="this.closest('dialog').close()">Cancel</button>
                    <button type="submit" class="btn btn-sm">Submit Review</button>
                </div>
            </form>
        </dialog>

        {{-- Dialog: Merge PR with Confirmation & Critical Guard --}}
        <dialog id="merge-dialog-{{ $pr['number'] }}">
            <h3 style="margin-top:0">Confirm Merge &mdash; PR #{{ $pr['number'] }}</h3>
            <p style="color:var(--muted);font-size:0.88rem">
                This action executes <code>PUT /repos/{{ $repoFullName }}/pulls/{{ $pr['number'] }}/merge</code> using your GitHub OAuth credentials.
            </p>
            @if($hasCritical)
                <div class="alert alert-danger" style="font-size:0.85rem">
                    <strong>Warning:</strong> MACQAS detected unaddressed <strong>CRITICAL</strong> finding(s) on this PR.
                    Review and resolve them or explicitly acknowledge the override below.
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
                    <input type="text" name="commit_title" placeholder="Leave blank for GitHub default" />
                </label>
                <label style="display:flex;align-items:center;color:var(--text)">
                    <input type="checkbox" name="confirm_merge" value="1" required />
                    I confirm merging PR #{{ $pr['number'] }} into {{ $repoProfile['default_branch'] ?? 'main' }}.
                </label>
                @if($hasCritical)
                    <label style="display:flex;align-items:center;color:var(--warn)">
                        <input type="checkbox" name="confirm_critical_override" value="1" required />
                        I explicitly acknowledge unaddressed Critical findings and approve this merge override.
                    </label>
                @endif
                <div class="flex-row" style="justify-content:flex-end;margin-top:0.75rem">
                    <button type="button" class="btn btn-secondary btn-sm" onclick="this.closest('dialog').close()">Cancel</button>
                    <button type="submit" class="btn btn-ok btn-sm">Confirm &amp; Merge PR</button>
                </div>
            </form>
        </dialog>
    </section>
@empty
    <section class="card">
        <p style="color:var(--muted);margin:0">
            No pull requests found for <code>{{ $repoFullName }}</code> yet.
            @if(!$hasLiveGithubToken)
                Sign in with live GitHub OAuth to load open/merged/closed PRs directly from GitHub.
            @endif
        </p>
    </section>
@endforelse
@endsection
