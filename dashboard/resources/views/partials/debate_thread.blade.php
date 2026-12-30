{{-- Reusable Review Result: PR Overview -> Final Agent Comments -> Full Debate Thread -> Raw JSON --}}
@php
    $rawAuditForJson = $audit;
    $audit = \App\Support\ReviewTextPresenter::normalizeAudit(is_array($audit ?? null) ? $audit : []);
    $prOverview = is_array($audit['pr_overview'] ?? null) ? $audit['pr_overview'] : null;
    $agentComments = is_array($audit['agent_final_comments'] ?? null) ? $audit['agent_final_comments'] : [];
    $round1 = is_array($audit['round_1'] ?? null) ? $audit['round_1'] : [];
    $crossExam = is_array($audit['cross_examination'] ?? null) ? $audit['cross_examination'] : [];
    $consensusItems = is_array($audit['consensus'] ?? null) && !empty($audit['consensus'])
        ? $audit['consensus']
        : (is_array($audit['decisions'] ?? null) ? $audit['decisions'] : []);
    $metaCases = is_array($audit['meta_arbitration'] ?? null) ? $audit['meta_arbitration'] : [];
    if (empty($metaCases)) {
        foreach ($consensusItems as $c) {
            if (!empty($c['arbitration'])) {
                $metaCases[] = [
                    'cluster_id' => $c['cluster_id'] ?? '',
                    'file_path' => $c['file_path'] ?? '',
                    'line_start' => $c['line_start'] ?? 1,
                    'line_end' => $c['line_end'] ?? 1,
                    'claim' => $c['claim'] ?? '',
                    'verdict' => $c['arbitration']['verdict'] ?? '',
                    'final_confidence' => $c['arbitration']['final_confidence'] ?? 0,
                    'rationale' => $c['arbitration']['rationale'] ?? '',
                ];
            }
        }
    }
    $auditId = (string) ($audit['audit_id'] ?? $audit['review_id'] ?? '');
    $agentPill = static function (string $role): array {
        return match (strtolower($role)) {
            'security' => ['Security', 'pill-danger'],
            'performance' => ['Performance', 'pill-blue'],
            'clean_code' => ['Clean Code', 'pill-ok'],
            'meta_agent' => ['Meta-Agent', 'pill-purple'],
            default => [ucfirst($role), ''],
        };
    };
    $verdictMeta = static function (string $verdict): array {
        return match (strtolower($verdict)) {
            'ready_to_merge' => ['Ready to Merge', 'pill-ok'],
            'needs_minor_fixes' => ['Needs Minor Fixes', 'pill-warn'],
            'changes_requested' => ['Changes Requested', 'pill-danger'],
            default => [ucwords(str_replace('_', ' ', $verdict)), ''],
        };
    };
    $riskMeta = static function (string $risk): array {
        return match (strtolower($risk)) {
            'low' => ['Low Risk', 'pill-ok'],
            'medium' => ['Medium Risk', 'pill-warn'],
            'high' => ['High Risk', 'pill-danger'],
            default => [ucfirst($risk).' Risk', ''],
        };
    };
    $stanceMeta = static function (string $stance): array {
        return match (strtolower($stance)) {
            'approve' => ['Approve', 'pill-ok'],
            'request_changes' => ['Request Changes', 'pill-danger'],
            default => ['Comment', 'pill-warn'],
        };
    };
@endphp

<div class="debate-thread">
    {{-- Executive Block 1: PR Overview --}}
    @if($prOverview)
        @php
            [$vLabel, $vClass] = $verdictMeta((string) ($prOverview['overall_verdict'] ?? 'ready_to_merge'));
            [$rLabel, $rClass] = $riskMeta((string) ($prOverview['risk_level'] ?? 'low'));
            $highlights = is_array($prOverview['key_highlights'] ?? null) ? $prOverview['key_highlights'] : [];
        @endphp
        <div class="debate-item" style="background:var(--surface);padding:0.9rem 1rem;margin-bottom:0.85rem">
            <div class="row between" style="margin-bottom:0.45rem">
                <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted)">
                    PR Overview
                </div>
                <div class="row">
                    <span class="pill {{ $vClass }}">{{ $vLabel }}</span>
                    <span class="pill {{ $rClass }}">{{ $rLabel }}</span>
                </div>
            </div>
            <p style="margin:0;font-size:13.5px;color:var(--text);line-height:1.55">
                {{ $prOverview['summary'] ?? '' }}
            </p>
            @if(!empty($highlights))
                <ul style="margin:0.55rem 0 0;padding-left:1.15rem;font-size:12.5px;color:var(--text-secondary)">
                    @foreach($highlights as $hl)
                        <li style="margin-bottom:0.2rem">{{ $hl }}</li>
                    @endforeach
                </ul>
            @endif
        </div>
    @endif

    {{-- Executive Block 2: All-Agent Final Comments Grid --}}
    @if(!empty($agentComments))
        <div class="final-agent-comments-section" style="margin-bottom:1rem">
            <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted);margin-bottom:0.5rem">
                Final Agent Comments ({{ count($agentComments) }})
            </div>
            <div class="grid-3">
                @foreach($agentComments as $ac)
                    @php
                        [$agLabel, $agClass] = $agentPill((string) ($ac['agent'] ?? ''));
                        [$stLabel, $stClass] = $stanceMeta((string) ($ac['stance'] ?? 'comment'));
                        $issuesCount = (int) ($ac['issues_raised'] ?? 0);
                        $confPct = round(((float) ($ac['confidence'] ?? 0)) * 100);
                        $cleanTakeaway = (string) ($ac['final_comment'] ?? '');
                        $keyPoints = is_array($ac['key_points'] ?? null) ? $ac['key_points'] : [];
                        $visiblePoints = array_values(array_filter(
                            $keyPoints,
                            static fn ($pt): bool => is_string($pt)
                                && trim($pt) !== ''
                                && strtolower(trim($pt)) !== strtolower(trim($cleanTakeaway))
                        ));
                    @endphp
                    <div class="debate-item" style="margin-bottom:0;display:flex;flex-direction:column;justify-content:space-between;gap:0.45rem">
                        <div>
                            <div class="row between" style="margin-bottom:0.4rem">
                                <span class="pill {{ $agClass }}">{{ $agLabel }}</span>
                                <span class="pill {{ $stClass }}">{{ $stLabel }}</span>
                            </div>
                            @if($cleanTakeaway !== '')
                                <p style="margin:0;font-size:12.5px;color:var(--text-secondary);line-height:1.5">
                                    {{ $cleanTakeaway }}
                                </p>
                            @endif
                            @if(!empty($visiblePoints))
                                <ul style="margin:0.4rem 0 0;padding-left:1.05rem;font-size:12px;color:var(--muted);line-height:1.45">
                                    @foreach($visiblePoints as $pt)
                                        <li style="margin-bottom:0.18rem">{{ $pt }}</li>
                                    @endforeach
                                </ul>
                            @endif
                        </div>
                        <div class="row between mono muted" style="font-size:11.5px;padding-top:0.4rem;border-top:1px solid var(--border)">
                            <span>{{ $issuesCount }} issue{{ $issuesCount === 1 ? '' : 's' }} raised</span>
                            <span>{{ $confPct }}% conf</span>
                        </div>
                    </div>
                @endforeach
            </div>
        </div>
    @endif

    @if(!empty($audit['convergence_reason']))
        <div class="muted" style="font-size:12.5px;margin-bottom:0.65rem">
            {{ $audit['convergence_reason'] }}
            <span class="mono" style="margin-left:0.5rem">({{ $audit['debate_rounds_executed'] ?? 1 }} round(s) · {{ number_format((int) ($audit['total_tokens_used'] ?? 0)) }} tokens)</span>
        </div>
    @endif

    {{-- Section 1: Round 1 Independent Findings --}}
    <div class="debate-section" style="margin-top:0;padding-top:0.8rem">
        <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted);margin-bottom:0.5rem">
            Round 1 · Independent Findings ({{ count($round1) }})
        </div>
        @forelse($round1 as $claim)
            @php
                [$aLabel, $aClass] = $agentPill((string) ($claim['agent_role'] ?? ''));
            @endphp
            <div class="debate-item">
                <div class="row between">
                    <div class="row">
                        <span class="pill {{ $aClass }}">{{ $aLabel }}</span>
                        <span class="pill">{{ strtoupper((string) ($claim['severity'] ?? 'info')) }}</span>
                        <strong>{{ $claim['title'] ?? '' }}</strong>
                    </div>
                    <div class="row mono" style="font-size:12px;color:var(--muted)">
                        <span>{{ $claim['file_path'] ?? '' }}:L{{ $claim['line_start'] ?? 1 }}-L{{ $claim['line_end'] ?? 1 }}</span>
                        <span>·</span>
                        <span>{{ round(((float) ($claim['confidence'] ?? 0)) * 100) }}%</span>
                    </div>
                </div>
                @if(!empty($claim['rationale']))
                    <p class="muted" style="margin:0.35rem 0 0;font-size:12.5px">{{ $claim['rationale'] }}</p>
                @endif
            </div>
        @empty
            <div class="debate-item muted" style="font-size:12.5px">
                All three specialized agents (Security, Performance, Clean Code) completed Round 1 with no defects raised.
            </div>
        @endforelse
    </div>

    {{-- Section 2: Round 2+ Cross-Examination --}}
    <div class="debate-section">
        <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted);margin-bottom:0.5rem">
            Round 2+ · Cross-Examination ({{ count($crossExam) }})
        </div>
        @forelse($crossExam as $msg)
            @php
                [$sLabel, $sClass] = $agentPill((string) ($msg['speaker_agent'] ?? ''));
                [$tLabel, $tClass] = $agentPill((string) ($msg['target_agent'] ?? 'peer'));
                $stance = strtolower((string) ($msg['stance'] ?? 'corroborate'));
                $stanceClass = $stance === 'rebut' ? 'pill-danger' : ($stance === 'refine' ? 'pill-warn' : 'pill-ok');
                $delta = (float) ($msg['confidence_delta'] ?? 0);
                $deltaStr = ($delta >= 0 ? '+' : '').number_format($delta, 2);
            @endphp
            <div class="debate-item">
                <div class="row between">
                    <div class="row">
                        <span class="mono muted" style="font-size:11.5px">R{{ $msg['round_number'] ?? 2 }}</span>
                        <span class="pill {{ $sClass }}">{{ $sLabel }}</span>
                        <span class="muted">&rarr;</span>
                        <span class="pill {{ $tClass }}">{{ $tLabel }}</span>
                        <code style="font-size:11.5px">{{ $msg['target_claim_id'] ?? '' }}</code>
                        <span class="pill {{ $stanceClass }}">{{ strtoupper($stance) }}</span>
                    </div>
                    <span class="mono muted" style="font-size:12px">
                        conf {{ round(((float) ($msg['adjusted_confidence'] ?? 0)) * 100) }}% ({{ $deltaStr }})
                    </span>
                </div>
                <p style="margin:0.35rem 0 0;font-size:13px;color:var(--text-secondary)">{{ $msg['argument'] ?? '' }}</p>
            </div>
        @empty
            <div class="muted" style="font-size:12.5px">No cross-examination exchanges required (converged early).</div>
        @endforelse
    </div>

    {{-- Section 3: Weighted Vote & Verdict --}}
    <div class="debate-section">
        <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted);margin-bottom:0.5rem">
            Weighted Vote &amp; Consensus Verdict ({{ count($consensusItems) }})
        </div>
        @forelse($consensusItems as $decision)
            @php
                $findingId = (string) ($decision['finding_id'] ?: $decision['cluster_id']);
                $routing = (string) ($decision['routing'] ?? 'discard');
                $routingClass = $routing === 'auto_post_inline' ? 'pill-ok' : ($routing === 'human_review' ? 'pill-warn' : 'pill-danger');
                $actionStatus = (string) ($decision['human_action_status'] ?? 'pending');
            @endphp
            <div class="debate-item">
                <div class="row between">
                    <div class="row">
                        <span class="pill {{ strtolower((string) $decision['severity']) === 'critical' ? 'pill-danger' : '' }}">
                            {{ strtoupper((string) $decision['severity']) }}
                        </span>
                        <strong>{{ $decision['claim'] }}</strong>
                        <code>{{ $decision['file_path'] }}:L{{ $decision['line_start'] }}-L{{ $decision['line_end'] }}</code>
                    </div>
                    <div class="row">
                        <span class="pill {{ $routingClass }}">
                            {{ $routing }} · {{ round(((float) ($decision['consensus_confidence'] ?? 0)) * 100) }}%
                        </span>
                        @if($actionStatus !== 'pending')
                            <span class="pill pill-blue">{{ $actionStatus }}</span>
                        @endif
                    </div>
                </div>

                <p class="muted" style="margin:0.35rem 0;font-size:12.5px">
                    Verdict: <code>{{ strtoupper((string) ($decision['final_verdict'] ?? '')) }}</code> ·
                    Weighted Score: <span class="mono">{{ number_format((float) ($decision['weighted_score'] ?? 0), 2) }}</span> ·
                    {{ $decision['rationale'] ?? '' }}
                </p>

                @if(!empty($decision['votes']))
                    <div class="row" style="margin-top:0.35rem">
                        @foreach($decision['votes'] as $vote)
                            @php
                                [$vLabel, $vClass] = $agentPill((string) ($vote['voter_role'] ?? ''));
                            @endphp
                            <span class="pill {{ $vClass }}" style="font-size:11.5px">
                                {{ $vLabel }}: {{ $vote['stance'] }} ({{ round(((float) $vote['confidence']) * 100) }}% &times; {{ $vote['specialization_weight'] }}w)
                            </span>
                        @endforeach
                    </div>
                @endif

                @php
                    $isDashboardOnly = !empty($readOnlyPublic) || (($audit['publish_to_github'] ?? true) === false);
                @endphp
                @if($routing === 'human_review' && $actionStatus === 'pending' && $auditId !== '')
                    <div class="row" style="margin-top:0.55rem">
                        @if(!$isDashboardOnly)
                            <form method="POST" action="{{ route('reviews.findings.post', ['reviewId' => $auditId, 'findingId' => $findingId]) }}">
                                @csrf
                                <button type="submit" class="btn btn-ok btn-xs">Approve &amp; Post to GitHub</button>
                            </form>
                        @endif
                        <form method="POST" action="{{ route('reviews.findings.dismiss', ['reviewId' => $auditId, 'findingId' => $findingId]) }}">
                            @csrf
                            <button type="submit" class="btn btn-xs">Dismiss</button>
                        </form>
                    </div>
                @endif
            </div>
        @empty
            <div class="muted" style="font-size:12.5px">No consensus findings recorded.</div>
        @endforelse
    </div>

    {{-- Section 4: Conditional Meta-Agent Arbitration --}}
    @if(!empty($metaCases))
        <div class="debate-section" id="meta-agent-arbitration-panel">
            <div style="font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:0.04em;color:var(--purple);margin-bottom:0.5rem">
                Meta-Agent Arbitration ({{ count($metaCases) }} Split-Vote Resolution(s))
            </div>
            @foreach($metaCases as $arb)
                <div class="debate-item" style="border-color:var(--purple-border);background:var(--purple-bg)">
                    <div class="row between">
                        <div class="row">
                            <span class="pill pill-purple">Meta-Agent</span>
                            <strong>{{ $arb['claim'] ?? $arb['cluster_id'] }}</strong>
                            <code>{{ $arb['file_path'] ?? '' }}:L{{ $arb['line_start'] ?? 1 }}-L{{ $arb['line_end'] ?? 1 }}</code>
                        </div>
                        <span class="pill {{ ($arb['verdict'] ?? '') === 'accept' ? 'pill-ok' : 'pill-danger' }}">
                            Meta-Agent: {{ strtoupper((string) ($arb['verdict'] ?? '')) }} · {{ round(((float) ($arb['final_confidence'] ?? 0)) * 100) }}%
                        </span>
                    </div>
                    <p style="margin:0.35rem 0 0;font-size:13px;color:var(--text-secondary)">{{ $arb['rationale'] ?? '' }}</p>
                </div>
            @endforeach
        </div>
    @endif

    {{-- Collapsed Raw JSON Audit Toggle --}}
    <details style="margin-top:0.85rem">
        <summary class="muted" style="font-size:12px">Inspect Raw JSON</summary>
        <pre style="margin:0.55rem 0 0;font-size:11.5px;overflow:auto;max-height:320px;color:var(--text-secondary)">{{ json_encode($rawAuditForJson, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES) }}</pre>
    </details>
</div>
