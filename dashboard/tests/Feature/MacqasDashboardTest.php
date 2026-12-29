<?php

namespace Tests\Feature;

use Illuminate\Http\Client\Request;
use Illuminate\Support\Facades\Http;
use Tests\TestCase;

class MacqasDashboardTest extends TestCase
{
    public function test_login_screen_renders_github_oauth_and_disclaimer(): void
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
        $this->get('/repositories')->assertRedirect('/login');
        $this->get('/repositories/acme/payments-api')->assertRedirect('/login');
        $this->get('/observability')->assertRedirect('/login');
        $this->get('/config/consensus')->assertRedirect('/login');
    }

    public function test_real_github_oauth_callback_exchanges_token_and_redirects_to_repositories(): void
    {
        config([
            'macqas.github_client_id' => 'Ov23liRealClientId',
            'macqas.github_client_secret' => 'real-oauth-client-secret',
            'macqas.github_redirect_uri' => 'http://127.0.0.1:8001/auth/github/callback',
        ]);

        Http::fake([
            'https://github.com/login/oauth/access_token' => Http::response([
                'access_token' => 'gho_secret_oauth_token_12345',
                'token_type' => 'bearer',
                'scope' => 'read:user,repo',
            ]),
            'https://api.github.com/user' => Http::response([
                'login' => 'alice-lead',
                'avatar_url' => 'https://avatars.githubusercontent.com/u/1?v=4',
            ]),
        ]);

        $redirect = $this->get('/auth/github?role=project_lead');
        $redirect->assertStatus(302);
        $location = (string) $redirect->headers->get('Location');
        $this->assertStringContainsString('https://github.com/login/oauth/authorize', $location);
        $this->assertStringContainsString('scope=read%3Auser+repo', $location);

        parse_str((string) parse_url($location, PHP_URL_QUERY), $params);
        $callback = $this->get('/auth/github/callback?code=gh-auth-code-99&state='.$params['state']);

        $callback->assertRedirect('/repositories');
        $callback->assertSessionHas('github_access_token', 'gho_secret_oauth_token_12345');
        $callback->assertSessionHas('macqas_user.username', 'alice-lead');
        $callback->assertSessionHas('macqas_user.role', 'project_lead');
    }

    public function test_repository_picker_lists_github_repos_and_initializes_repo(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/repos' => Http::response([
                [
                    'repo_full_name' => 'acme/payments-api',
                    'default_branch' => 'main',
                    'total_python_files' => 14,
                    'dependencies' => ['fastapi', 'pydantic'],
                    'status' => 'initialized',
                    'webhook_ready' => true,
                ],
            ]),
            'https://api.github.com/user/repos*' => Http::response([
                [
                    'full_name' => 'acme/payments-api',
                    'default_branch' => 'main',
                    'private' => true,
                    'language' => 'Python',
                    'description' => 'Core payments API',
                    'html_url' => 'https://github.com/acme/payments-api',
                ],
                [
                    'full_name' => 'acme/risk-engine',
                    'default_branch' => 'main',
                    'private' => false,
                    'language' => 'Python',
                    'description' => 'Fraud scoring service',
                    'html_url' => 'https://github.com/acme/risk-engine',
                ],
            ]),
            'http://macqas-api.test/api/v1/repos/initialize' => Http::response([
                'repo_full_name' => 'acme/risk-engine',
                'default_branch' => 'main',
                'total_python_files' => 8,
                'dependencies' => ['httpx'],
                'status' => 'initialized',
                'webhook_ready' => true,
            ]),
        ]);

        $session = [
            'macqas_user' => ['username' => 'alice-lead', 'role' => 'project_lead'],
            'github_access_token' => 'gho_live_token_999',
        ];

        $page = $this->withSession($session)->get('/repositories');
        $page->assertStatus(200);
        $page->assertSee('acme/payments-api');
        $page->assertSee('Initialized');
        $page->assertSee('acme/risk-engine');
        $page->assertSee('Not Initialized');
        // Never leak OAuth token into rendered HTML
        $page->assertDontSee('gho_live_token_999');

        $init = $this->withSession($session)->post('/repositories/initialize', [
            'repo_full_name' => 'acme/risk-engine',
            'default_branch' => 'main',
        ]);
        $init->assertRedirect('/repositories/acme/risk-engine');

        Http::assertSent(fn (Request $req) => $req->url() === 'http://macqas-api.test/api/v1/repos/initialize'
            && $req->hasHeader('Authorization', 'Bearer test-internal-bearer-token')
            && $req['repo_full_name'] === 'acme/risk-engine');
    }

    public function test_per_repo_dashboard_displays_prs_consensus_panel_and_executes_pr_actions(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/repos/acme/payments-api' => Http::response([
                'repo_full_name' => 'acme/payments-api',
                'default_branch' => 'main',
                'total_python_files' => 14,
                'top_level_packages' => ['app', 'tests'],
                'dependencies' => ['fastapi', 'redis'],
                'python_requires' => '>=3.11',
                'status' => 'initialized',
                'webhook_ready' => true,
            ]),
            'http://macqas-api.test/api/v1/dashboard/hub*' => Http::response([
                'concurrency' => ['active' => 2, 'max' => 50],
                'latency' => ['median_seconds' => 14.0, 'median_within_sla' => true],
                'prs_analyzed_today' => 1,
                'total_reviews' => 1,
                'recent_prs' => [
                    ['review_id' => 'audit-42', 'pr_number' => 42],
                ],
            ]),
            'http://macqas-api.test/api/v1/observability*' => Http::response([
                'avg_tokens_used' => 11500.0,
                'token_budget_limit' => 100000,
                'token_utilization_pct' => 11.5,
            ]),
            'http://macqas-api.test/api/v1/reviews/audit-42/audit' => Http::response([
                'audit_id' => 'audit-42',
                'repo_full_name' => 'acme/payments-api',
                'pr_number' => 42,
                'pr_title' => 'Refactor SQL lookup',
                'head_sha' => 'abcdef1234567',
                'debate_rounds_executed' => 2,
                'convergence_reason' => 'Converged at Round 2.',
                'total_tokens_used' => 11500,
                'auto_posted_count' => 1,
                'human_review_count' => 1,
                'meta_arbitrations_triggered' => 1,
                'final_routing_outcome' => 'auto_posted',
                'debate_transcript' => [
                    [
                        'round_number' => 1,
                        'new_claims_count' => 2,
                        'corroborations_count' => 0,
                        'rebuttals_count' => 0,
                        'max_confidence_shift' => 0.0,
                        'responses' => [],
                    ],
                ],
                'decisions' => [
                    [
                        'finding_id' => 'cluster-1',
                        'cluster_id' => 'cluster-1',
                        'file_path' => 'app/repo.py',
                        'line_start' => 6,
                        'line_end' => 7,
                        'severity' => 'critical',
                        'claim' => 'SQL Injection via f-string',
                        'final_verdict' => 'accept',
                        'consensus_confidence' => 0.91,
                        'weighted_score' => 0.55,
                        'routing' => 'auto_post_inline',
                        'rationale' => 'Meta-Agent confirmed injection risk.',
                        'human_action_status' => 'pending',
                        'votes' => [],
                        'arbitration' => [
                            'verdict' => 'accept',
                            'final_confidence' => 0.91,
                            'rationale' => 'Verified unsanitized user parameter.',
                        ],
                    ],
                    [
                        'finding_id' => 'cluster-2',
                        'cluster_id' => 'cluster-2',
                        'file_path' => 'app/repo.py',
                        'line_start' => 7,
                        'line_end' => 7,
                        'severity' => 'medium',
                        'claim' => 'Unbounded fetchall()',
                        'final_verdict' => 'accept',
                        'consensus_confidence' => 0.65,
                        'weighted_score' => 0.80,
                        'routing' => 'human_review',
                        'rationale' => 'Flagged for human verification.',
                        'human_action_status' => 'pending',
                        'votes' => [],
                        'arbitration' => null,
                    ],
                ],
            ]),
            'https://api.github.com/repos/acme/payments-api/pulls?*' => Http::response([
                [
                    'number' => 42,
                    'title' => 'Refactor SQL lookup',
                    'state' => 'open',
                    'merged_at' => null,
                    'html_url' => 'https://github.com/acme/payments-api/pull/42',
                    'user' => ['login' => 'bob-dev'],
                    'head' => ['sha' => 'abcdef1234567'],
                ],
            ]),
            'http://macqas-api.test/api/v1/repos/acme/payments-api/prs/42/review' => Http::response([
                'audit_id' => 'audit-42-rerun',
                'debate_rounds_executed' => 2,
                'auto_posted_count' => 1,
                'human_review_count' => 1,
            ]),
            'https://api.github.com/repos/acme/payments-api/issues/42/comments' => Http::response(['id' => 101], 201),
            'https://api.github.com/repos/acme/payments-api/pulls/42/reviews' => Http::response(['id' => 202], 200),
            'https://api.github.com/repos/acme/payments-api/pulls/42/merge' => Http::response(['merged' => true], 200),
            'https://api.github.com/repos/acme/payments-api/pulls/42' => Http::response(['state' => 'closed'], 200),
            'http://macqas-api.test/api/v1/reviews/audit-42/findings/cluster-2/post' => Http::response(['status' => 'approved_posted']),
            'http://macqas-api.test/api/v1/reviews/audit-42/findings/cluster-2/dismiss' => Http::response(['status' => 'dismissed']),
        ]);

        $session = [
            'macqas_user' => ['username' => 'alice-lead', 'role' => 'project_lead'],
            'github_access_token' => 'gho_live_token_999',
        ];

        // 1. Per-repo dashboard displays PRs + consensus panel + Approve & Post / Dismiss buttons
        $show = $this->withSession($session)->get('/repositories/acme/payments-api');
        $show->assertStatus(200);
        $show->assertSee('Refactor SQL lookup');
        $show->assertSee('Meta-Agent Arbitration:');
        $show->assertSee('Approve &amp; Post to GitHub', false);
        $show->assertSee('Dismiss');
        $show->assertDontSee('gho_live_token_999');

        // 2. Run/Re-run AI Review
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/review')
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 3. Post Custom Comment
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/comments', ['body' => 'Please parameterize query.'])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 4. Submit Review (APPROVE / REQUEST_CHANGES)
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/github-review', [
                'event' => 'REQUEST_CHANGES',
                'body' => 'Address SQL injection before merge.',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 5. Merge PR blocked when Critical finding exists without explicit override
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/merge', [
                'merge_method' => 'squash',
                'confirm_merge' => '1',
                'has_critical_findings' => '1',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHasErrors('pr_action');

        // 6. Merge PR succeeds with explicit Critical override confirmation
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/merge', [
                'merge_method' => 'squash',
                'confirm_merge' => '1',
                'has_critical_findings' => '1',
                'confirm_critical_override' => '1',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 7. Close / Reopen PR
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/state', ['state' => 'closed'])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 8. Approve & Post / Dismiss human-review findings
        $this->withSession($session)
            ->post('/reviews/audit-42/findings/cluster-2/post')
            ->assertSessionHas('status');
        $this->withSession($session)
            ->post('/reviews/audit-42/findings/cluster-2/dismiss')
            ->assertSessionHas('status');
    }

    public function test_github_permission_403_and_merge_conflict_409_errors_render_graceful_flash_alerts(): void
    {
        Http::fake([
            'https://api.github.com/repos/acme/payments-api/issues/42/comments' => Http::response(
                ['message' => 'Resource not accessible by integration'],
                403,
            ),
            'https://api.github.com/repos/acme/payments-api/pulls/42/merge' => Http::response(
                ['message' => 'Pull Request is not mergeable'],
                409,
            ),
        ]);

        $session = [
            'macqas_user' => ['username' => 'bob-dev', 'role' => 'developer'],
            'github_access_token' => 'gho_limited_token',
        ];

        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/comments', ['body' => 'Hello'])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHasErrors('pr_action');

        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/merge', [
                'merge_method' => 'merge',
                'confirm_merge' => '1',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHasErrors('pr_action');
    }

    public function test_developer_role_forbidden_from_project_lead_screens(): void
    {
        $session = ['macqas_user' => ['username' => 'dev-reviewer', 'role' => 'developer']];

        $this->withSession($session)->get('/observability')->assertStatus(403);
        $this->withSession($session)->get('/config/consensus')->assertStatus(403);
    }
}
