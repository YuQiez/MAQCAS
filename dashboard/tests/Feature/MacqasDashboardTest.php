<?php

namespace Tests\Feature;

use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class MacqasDashboardTest extends TestCase
{
    public function test_login_screen_renders_github_oauth_stub_and_disclaimer(): void
    {
        $response = $this->get('/login');

        $response->assertStatus(200);
        $response->assertSee('Sign In with GitHub');
        $response->assertSee('Augmentative Quality-Gate Disclaimer');
        $response->assertSee('CR_09');
    }

    public function test_unauthenticated_users_redirect_to_login(): void
    {
        $this->get('/')->assertRedirect('/login');
        $this->get('/observability')->assertRedirect('/login');
        $this->get('/config/consensus')->assertRedirect('/login');
    }

    public function test_developer_role_can_view_hub_and_audit_but_is_forbidden_from_lead_screens(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/dashboard/hub' => Http::response([
                'webhook_listener' => ['status' => 'online', 'events_received' => 4, 'last_event_at' => '2026-12-29T10:00:00Z'],
                'concurrency' => ['active' => 3, 'max' => 50],
                'latency' => [
                    'median_seconds' => 19.5,
                    'median_sla_seconds' => 120.0,
                    'median_within_sla' => true,
                    'p95_seconds' => 44.0,
                    'p95_sla_seconds' => 300.0,
                    'p95_within_sla' => true,
                ],
                'prs_analyzed_today' => 7,
                'total_reviews' => 12,
                'webhook_feed' => [],
                'recent_prs' => [
                    [
                        'review_id' => 'audit-1',
                        'repo_full_name' => 'acme/payments-api',
                        'pr_number' => 42,
                        'pr_title' => 'Refactor query',
                        'head_sha' => 'abcdef1234567',
                        'debate_rounds_executed' => 2,
                        'auto_posted_count' => 1,
                        'human_review_count' => 0,
                        'discarded_count' => 0,
                        'total_tokens_used' => 11200,
                        'latency_seconds' => 19.5,
                    ],
                ],
            ]),
            'http://macqas-api.test/api/v1/reviews/audit-1/audit' => Http::response([
                'audit_id' => 'audit-1',
                'repo_full_name' => 'acme/payments-api',
                'pr_number' => 42,
                'pr_title' => 'Refactor query',
                'head_sha' => 'abcdef1234567',
                'latency_seconds' => 19.5,
                'total_tokens_used' => 11200,
                'debate_rounds_executed' => 2,
                'convergence_reason' => 'Converged at Round 2.',
                'auto_posted_count' => 1,
                'human_review_count' => 0,
                'discarded_count' => 0,
                'final_routing_outcome' => 'auto_posted',
                'debate_transcript' => [],
                'decisions' => [
                    [
                        'cluster_id' => 'cluster-1',
                        'file_path' => 'app/repo.py',
                        'line_start' => 6,
                        'line_end' => 7,
                        'severity' => 'high',
                        'claim' => 'SQL Injection via f-string',
                        'final_verdict' => 'accept',
                        'consensus_confidence' => 0.91,
                        'routing' => 'auto_post_inline',
                        'rationale' => 'Accepted via weighted vote.',
                        'arbitration' => [
                            'verdict' => 'accept',
                            'final_confidence' => 0.91,
                            'rationale' => 'Meta-Agent confirmed injection risk.',
                        ],
                    ],
                ],
            ]),
        ]);

        $session = ['macqas_user' => ['username' => 'dev-reviewer', 'role' => 'developer']];

        $hub = $this->withSession($session)->get('/');
        $hub->assertStatus(200);
        $hub->assertSee('acme/payments-api#42');
        $hub->assertSee('3 / 50');

        $audit = $this->withSession($session)->get('/reviews/audit-1/audit');
        $audit->assertStatus(200);
        $audit->assertSee('Meta-Agent Arbitration Panel');
        $audit->assertSee('Meta-Agent: ACCEPT');

        // Developers cannot access Project Lead screens
        $this->withSession($session)->get('/observability')->assertStatus(403);
        $this->withSession($session)->get('/config/consensus')->assertStatus(403);

        Http::assertSent(fn (Request $req) => $req->hasHeader('Authorization', 'Bearer test-internal-bearer-token'));
    }

    public function test_project_lead_can_access_observability_and_update_consensus_config(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/observability' => Http::response([
                'total_reviews' => 5,
                'prs_analyzed_today' => 5,
                'median_latency_seconds' => 22.0,
                'latency_sla_seconds' => 120.0,
                'latency_within_sla' => true,
                'p95_latency_seconds' => 60.0,
                'p95_latency_sla_seconds' => 300.0,
                'p95_latency_within_sla' => true,
                'avg_tokens_used' => 14500.0,
                'max_tokens_used' => 28000,
                'token_budget_limit' => 100000,
                'token_utilization_pct' => 14.5,
                'active_concurrent_reviews' => 2,
                'max_concurrent_reviews' => 50,
                'agent_agreement_matrix' => [
                    'security' => ['security' => 1.0, 'performance' => 0.8, 'clean_code' => 0.75],
                    'performance' => ['security' => 0.8, 'performance' => 1.0, 'clean_code' => 0.85],
                    'clean_code' => ['security' => 0.75, 'performance' => 0.85, 'clean_code' => 1.0],
                ],
                'cohens_kappa' => 0.72,
                'cohens_kappa_target' => 0.6,
            ]),
            'http://macqas-api.test/api/v1/config/consensus' => Http::response([
                'consensus_threshold' => 0.7,
                'similarity_threshold' => 0.8,
                'auto_post_threshold' => 0.8,
                'human_review_threshold' => 0.5,
                'max_debate_rounds' => 3,
                'agent_weights' => ['security' => 1.2, 'performance' => 1.0, 'clean_code' => 1.0],
                'agent_personas' => [
                    'security' => 'Security persona prompt grounded in OWASP Top 10.',
                    'performance' => 'Performance persona prompt grounded in complexity.',
                    'clean_code' => 'Clean Code persona prompt grounded in PEP 8.',
                ],
                'llm_provider' => 'openai_compatible',
                'llm_model' => 'gpt-4o-mini',
                'llm_temperature' => 0.0,
                'llm_do_sample' => false,
                'llm_seed' => 42,
                'token_budget' => 100000,
                'max_concurrent_reviews' => 50,
                'llm_api_key_configured' => true,
                'github_token_configured' => true,
                'github_webhook_secret_configured' => true,
            ]),
        ]);

        $leadSession = ['macqas_user' => ['username' => 'project-lead', 'role' => 'project_lead']];

        $obs = $this->withSession($leadSession)->get('/observability');
        $obs->assertStatus(200);
        $obs->assertSee('Agent Agreement Matrix');
        $obs->assertSee('0.720');

        $cfg = $this->withSession($leadSession)->get('/config/consensus');
        $cfg->assertStatus(200);
        $cfg->assertSee('Temperature = 0.0');
        $cfg->assertDontSee('name="llm_api_key"', false);
        $cfg->assertDontSee('name="github_token"', false);

        $update = $this->withSession($leadSession)->put('/config/consensus', [
            'consensus_threshold' => 0.75,
            'similarity_threshold' => 0.85,
            'auto_post_threshold' => 0.85,
            'human_review_threshold' => 0.55,
            'max_debate_rounds' => 2,
            'llm_model' => 'qwen2.5-coder:14b',
            'llm_provider' => 'ollama',
            'weight_security' => 1.5,
            'weight_performance' => 1.1,
            'weight_clean_code' => 1.0,
            'persona_security' => 'Updated Security Agent persona grounded in OWASP and CWE.',
            'persona_performance' => 'Updated Performance Agent persona grounded in async I/O.',
            'persona_clean_code' => 'Updated Clean Code Agent persona grounded in PEP 8.',
        ]);
        $update->assertRedirect('/config/consensus');
    }
}
