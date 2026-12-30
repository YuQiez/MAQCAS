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

    public function test_repository_picker_lists_github_repos_and_initializes_branch(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/repos' => Http::response([
                [
                    'repo_full_name' => 'acme/payments-api',
                    'branch' => 'main',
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
                    'default_branch' => 'develop',
                    'private' => false,
                    'language' => 'Python',
                    'description' => 'Fraud scoring service',
                    'html_url' => 'https://github.com/acme/risk-engine',
                ],
            ]),
            'http://macqas-api.test/api/v1/repos/initialize' => Http::response([
                'repo_full_name' => 'acme/risk-engine',
                'branch' => 'develop',
                'default_branch' => 'develop',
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
            'branch' => 'develop',
            'default_branch' => 'develop',
        ]);
        $init->assertRedirect('/repositories/acme/risk-engine?branch=develop');

        Http::assertSent(fn (Request $req) => $req->url() === 'http://macqas-api.test/api/v1/repos/initialize'
            && $req->hasHeader('Authorization', 'Bearer test-internal-bearer-token')
            && $req['repo_full_name'] === 'acme/risk-engine'
            && $req['branch'] === 'develop');
    }

    public function test_per_repo_dashboard_branch_switching_live_progress_full_debate_and_pr_actions(): void
    {
        Http::fake([
            'https://api.github.com/repos/acme/payments-api' => Http::response([
                'full_name' => 'acme/payments-api',
                'default_branch' => 'main',
            ]),
            'https://api.github.com/repos/acme/payments-api/branches*' => Http::response([
                ['name' => 'main'],
                ['name' => 'develop'],
            ]),
            'http://macqas-api.test/api/v1/repos?*' => Http::response([
                [
                    'repo_full_name' => 'acme/payments-api',
                    'branch' => 'main',
                    'default_branch' => 'main',
                    'total_python_files' => 14,
                    'top_level_packages' => ['app', 'tests'],
                    'dependencies' => ['fastapi', 'redis'],
                    'python_requires' => '>=3.11',
                    'status' => 'initialized',
                    'webhook_ready' => true,
                ],
                [
                    'repo_full_name' => 'acme/payments-api',
                    'branch' => 'develop',
                    'default_branch' => 'develop',
                    'total_python_files' => 16,
                    'top_level_packages' => ['app', 'tests'],
                    'dependencies' => ['fastapi', 'redis'],
                    'python_requires' => '>=3.11',
                    'status' => 'initialized',
                    'webhook_ready' => true,
                ],
            ]),
            'http://macqas-api.test/api/v1/repos/acme/payments-api/prs/42/review' => Http::response([
                'review_id' => 'rev-async-42',
                'status' => 'queued',
                'repo_full_name' => 'acme/payments-api',
                'pr_number' => 42,
            ], 202),
            'http://macqas-api.test/api/v1/repos/acme/payments-api?*' => Http::response([
                'repo_full_name' => 'acme/payments-api',
                'branch' => 'develop',
                'default_branch' => 'develop',
                'total_python_files' => 16,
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
                'pr_overview' => [
                    'summary' => 'Multi-agent review identified 2 actionable findings including a critical SQL injection risk.',
                    'overall_verdict' => 'changes_requested',
                    'risk_level' => 'high',
                    'key_highlights' => [
                        'Scope reviewed: 1 file(s) (app/repo.py).',
                        '[CRITICAL] SQL Injection via f-string (app/repo.py:L6-L7, 91% consensus)',
                    ],
                ],
                'agent_final_comments' => [
                    [
                        'agent' => 'security',
                        'stance' => 'request_changes',
                        'final_comment' => 'Detected critical SQL injection in user lookup query.',
                        'issues_raised' => 1,
                        'confidence' => 0.92,
                    ],
                    [
                        'agent' => 'performance',
                        'stance' => 'comment',
                        'final_comment' => 'Flagged unbounded fetchall() for human verification.',
                        'issues_raised' => 1,
                        'confidence' => 0.65,
                    ],
                    [
                        'agent' => 'clean_code',
                        'stance' => 'approve',
                        'final_comment' => 'Code modularity, readability, naming, and PEP 8 structure look clean.',
                        'issues_raised' => 0,
                        'confidence' => 0.95,
                    ],
                    [
                        'agent' => 'meta_agent',
                        'stance' => 'request_changes',
                        'final_comment' => 'Arbitrated 1 split vote(s) (1 accepted, 0 rejected).',
                        'issues_raised' => 1,
                        'confidence' => 0.91,
                    ],
                ],
                'round_1' => [
                    [
                        'claim_id' => 'c1',
                        'agent_role' => 'security',
                        'title' => 'SQL Injection via f-string',
                        'rationale' => 'Direct string interpolation into SQL query.',
                        'severity' => 'critical',
                        'confidence' => 0.92,
                        'file_path' => 'app/repo.py',
                        'line_start' => 6,
                        'line_end' => 7,
                        'remediation' => 'Use parameterized SQL queries.',
                    ],
                ],
                'cross_examination' => [
                    [
                        'round_number' => 2,
                        'speaker_agent' => 'performance',
                        'target_agent' => 'security',
                        'target_claim_id' => 'c1',
                        'stance' => 'rebut',
                        'argument' => 'Query may only run on internal admin path.',
                        'adjusted_confidence' => 0.85,
                        'confidence_delta' => -0.07,
                    ],
                ],
                'meta_arbitration' => [
                    [
                        'cluster_id' => 'cluster-1',
                        'claim' => 'SQL Injection via f-string',
                        'file_path' => 'app/repo.py',
                        'line_start' => 6,
                        'line_end' => 7,
                        'weighted_score' => 0.55,
                        'verdict' => 'accept',
                        'final_confidence' => 0.91,
                        'rationale' => 'Verified unsanitized user parameter.',
                    ],
                ],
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
                    'head' => ['sha' => 'abcdef1234567', 'ref' => 'feat/sql-fix'],
                    'base' => ['ref' => 'develop'],
                ],
            ]),
            'http://macqas-api.test/api/v1/reviews/rev-async-42/progress' => Http::response([
                'review_id' => 'rev-async-42',
                'repo_full_name' => 'acme/payments-api',
                'pr_number' => 42,
                'stage' => 'round_2_cross_exam',
                'step_index' => 3,
                'percentage' => 58,
                'active_agents' => ['security', 'performance', 'clean_code'],
                'elapsed_seconds' => 6.4,
                'events' => [
                    [
                        'timestamp' => '2026-12-30T00:00:01Z',
                        'stage' => 'round_1_analysis',
                        'agent' => 'security',
                        'message' => 'SQL Injection via f-string (app/repo.py:L6-7)',
                    ],
                ],
                'audit_id' => null,
                'error' => null,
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

        // 1. Branch-switched repo dashboard displays branch dropdown, PR overview, final agent comments, and Debate Thread
        $show = $this->withSession($session)->get('/repositories/acme/payments-api?branch=develop');
        $show->assertStatus(200);
        $show->assertSee('develop');
        $show->assertSee('All branches');
        $show->assertSee('Refactor SQL lookup');
        $show->assertSee('PR Overview');
        $show->assertSee('Changes Requested');
        $show->assertSee('High Risk');
        $show->assertSee('Final Agent Comments (4)');
        $show->assertSee('Detected critical SQL injection in user lookup query.');
        $show->assertSee('Code modularity, readability, naming, and PEP 8 structure look clean.');
        $show->assertSee('View Review');
        $show->assertSee('Round 1');
        $show->assertSee('Round 2+');
        $show->assertSee('Meta-Agent Arbitration');
        $show->assertSee('Query may only run on internal admin path.');
        $show->assertSee('Inspect Raw JSON');
        $show->assertSee('Approve &amp; Post', false);
        $show->assertSee('Dismiss');
        $show->assertDontSee('gho_live_token_999');

        Http::assertSent(fn (Request $req) => str_contains($req->url(), '/repos/acme/payments-api/pulls')
            && str_contains($req->url(), 'base=develop'));

        // 2. Async Run/Re-run AI Review (JSON mode returns 202 queued + review_id)
        $asyncReview = $this->withSession($session)
            ->postJson('/repositories/acme/payments-api/prs/42/review', ['branch' => 'develop']);
        $asyncReview->assertStatus(202);
        $asyncReview->assertJson([
            'review_id' => 'rev-async-42',
            'status' => 'queued',
        ]);

        // 3. Live progress proxy returns FastAPI stage & live debate events without leaking bearer token
        $progress = $this->withSession($session)
            ->getJson('/repositories/acme/payments-api/prs/42/progress?review_id=rev-async-42');
        $progress->assertStatus(200);
        $progress->assertJson([
            'review_id' => 'rev-async-42',
            'stage' => 'round_2_cross_exam',
            'step_index' => 3,
            'percentage' => 58,
        ]);

        // 4. Post Custom Comment
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/comments', ['body' => 'Please parameterize query.'])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 5. Submit Review (APPROVE / REQUEST_CHANGES)
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/github-review', [
                'event' => 'REQUEST_CHANGES',
                'body' => 'Address SQL injection before merge.',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 6. Merge PR blocked when Critical finding exists without explicit override
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/merge', [
                'merge_method' => 'squash',
                'confirm_merge' => '1',
                'has_critical_findings' => '1',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHasErrors('pr_action');

        // 7. Merge PR succeeds with explicit Critical override confirmation
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/merge', [
                'merge_method' => 'squash',
                'confirm_merge' => '1',
                'has_critical_findings' => '1',
                'confirm_critical_override' => '1',
            ])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 8. Close / Reopen PR
        $this->withSession($session)
            ->post('/repositories/acme/payments-api/prs/42/state', ['state' => 'closed'])
            ->assertRedirect('/repositories/acme/payments-api')
            ->assertSessionHas('status');

        // 9. Approve & Post / Dismiss human-review findings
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

    public function test_public_github_repo_url_parsing_validation_add_read_only_dashboard_and_remove(): void
    {
        Http::fake([
            'https://api.github.com/repos/pallets/flask' => Http::response([
                'full_name' => 'pallets/flask',
                'default_branch' => 'main',
                'permissions' => ['admin' => false, 'push' => false, 'pull' => true],
            ]),
            'https://api.github.com/repos/pallets/flask/branches*' => Http::response([
                ['name' => 'main'],
            ]),
            'https://api.github.com/repos/pallets/flask/pulls?*' => Http::response([
                [
                    'number' => 5500,
                    'title' => 'Improve blueprint error handling',
                    'state' => 'open',
                    'merged_at' => null,
                    'html_url' => 'https://github.com/pallets/flask/pull/5500',
                    'user' => ['login' => 'external-contributor'],
                    'head' => ['sha' => '1234567abcdef', 'ref' => 'fix/bp'],
                    'base' => ['ref' => 'main'],
                ],
            ]),
            'https://api.github.com/repos/nonexistent/missing-repo' => Http::response(
                ['message' => 'Not Found'],
                404,
            ),
            'http://macqas-api.test/api/v1/repos/initialize' => Http::response([
                'repo_full_name' => 'pallets/flask',
                'branch' => 'main',
                'default_branch' => 'main',
                'total_python_files' => 42,
                'dependencies' => ['werkzeug', 'jinja2'],
                'access_mode' => 'read_only_public',
                'is_external' => true,
                'status' => 'initialized',
                'webhook_ready' => false,
            ]),
            'http://macqas-api.test/api/v1/repos/pallets/flask/prs/5500/review' => Http::response([
                'review_id' => 'rev-pub-5500',
                'status' => 'queued',
                'publish_to_github' => false,
            ], 202),
            'http://macqas-api.test/api/v1/repos/pallets/flask' => Http::response([
                'status' => 'removed',
                'repo_full_name' => 'pallets/flask',
                'deleted_count' => 1,
            ]),
            'http://macqas-api.test/api/v1/repos?*' => Http::response([
                [
                    'repo_full_name' => 'pallets/flask',
                    'branch' => 'main',
                    'default_branch' => 'main',
                    'total_python_files' => 42,
                    'top_level_packages' => ['src', 'tests'],
                    'dependencies' => ['werkzeug', 'jinja2'],
                    'access_mode' => 'read_only_public',
                    'is_external' => true,
                    'status' => 'initialized',
                    'webhook_ready' => false,
                ],
            ]),
            'http://macqas-api.test/api/v1/dashboard/hub*' => Http::response([
                'concurrency' => ['active' => 0, 'max' => 50],
                'latency' => ['median_seconds' => 12.0, 'median_within_sla' => true],
                'prs_analyzed_today' => 1,
                'total_reviews' => 1,
                'recent_prs' => [['review_id' => 'audit-pub-5500', 'pr_number' => 5500]],
            ]),
            'http://macqas-api.test/api/v1/observability*' => Http::response([
                'avg_tokens_used' => 6400.0,
                'token_budget_limit' => 100000,
                'token_utilization_pct' => 6.4,
            ]),
            'http://macqas-api.test/api/v1/reviews/audit-pub-5500/audit' => Http::response([
                'audit_id' => 'audit-pub-5500',
                'repo_full_name' => 'pallets/flask',
                'pr_number' => 5500,
                'pr_title' => 'Improve blueprint error handling',
                'head_sha' => '1234567abcdef',
                'publish_to_github' => false,
                'debate_rounds_executed' => 1,
                'total_tokens_used' => 6400,
                'auto_posted_count' => 1,
                'human_review_count' => 1,
                'meta_arbitrations_triggered' => 0,
                'final_routing_outcome' => 'ready_dashboard_only',
                'pr_overview' => [
                    'summary' => 'Dashboard-only review completed for pallets/flask#5500.',
                    'overall_verdict' => 'needs_minor_fixes',
                    'risk_level' => 'medium',
                    'key_highlights' => ['Reviewed 1 file.'],
                ],
                'agent_final_comments' => [
                    ['agent' => 'security', 'stance' => 'approve', 'final_comment' => 'No OWASP issues.', 'issues_raised' => 0, 'confidence' => 0.95],
                    ['agent' => 'performance', 'stance' => 'approve', 'final_comment' => 'No bottlenecks.', 'issues_raised' => 0, 'confidence' => 0.95],
                    ['agent' => 'clean_code', 'stance' => 'comment', 'final_comment' => 'Minor cleanup suggested.', 'issues_raised' => 1, 'confidence' => 0.72],
                ],
                'round_1' => [],
                'cross_examination' => [],
                'decisions' => [
                    [
                        'finding_id' => 'cluster-pub-1',
                        'cluster_id' => 'cluster-pub-1',
                        'file_path' => 'src/flask/blueprints.py',
                        'line_start' => 10,
                        'line_end' => 14,
                        'severity' => 'low',
                        'claim' => 'Simplify nested condition',
                        'final_verdict' => 'accept',
                        'consensus_confidence' => 0.68,
                        'weighted_score' => 0.75,
                        'routing' => 'human_review',
                        'rationale' => 'Flagged for review.',
                        'human_action_status' => 'pending',
                        'votes' => [],
                    ],
                ],
            ]),
        ]);

        $session = [
            'macqas_user' => ['username' => 'alice-lead', 'role' => 'project_lead'],
            'github_access_token' => 'gho_live_token_999',
        ];

        // 1. Invalid URL format rejected with inline error
        $this->withSession($session)
            ->post('/repositories/public', ['repo_url' => 'https://gitlab.com/foo/bar'])
            ->assertRedirect('/repositories')
            ->assertSessionHasErrors('public_repo');

        // 2. Non-existent / 404 repo rejected with inline error
        $this->withSession($session)
            ->post('/repositories/public', ['repo_url' => 'nonexistent/missing-repo'])
            ->assertRedirect('/repositories')
            ->assertSessionHasErrors('public_repo');

        // 3. Valid full URL with .git suffix initializes as read_only_public
        $this->withSession($session)
            ->post('/repositories/public', ['repo_url' => 'https://github.com/pallets/flask.git/'])
            ->assertRedirect('/repositories/pallets/flask?branch=main');

        Http::assertSent(fn (Request $req) => $req->url() === 'http://macqas-api.test/api/v1/repos/initialize'
            && $req['repo_full_name'] === 'pallets/flask'
            && $req['access_mode'] === 'read_only_public'
            && $req['is_external'] === true);

        // 4. Shorthand owner/repo also succeeds
        $this->withSession($session)
            ->post('/repositories/public', ['repo_url' => 'pallets/flask'])
            ->assertRedirect('/repositories/pallets/flask?branch=main');

        // 5. Read-only repo dashboard shows Public · Read-Only pill and hides write-only buttons
        $show = $this->withSession($session)->get('/repositories/pallets/flask?branch=main');
        $show->assertStatus(200);
        $show->assertSee('Public · Read-Only');
        $show->assertSee('Run Review');
        $show->assertSee('Dashboard-only review completed for pallets/flask#5500.');
        $show->assertDontSee('Confirm Merge');
        $show->assertDontSee('Approve &amp; Post to GitHub', false);
        $show->assertDontSee('Webhook:');

        // 6. Triggering review sends publish_to_github=false
        $this->withSession($session)
            ->postJson('/repositories/pallets/flask/prs/5500/review', [
                'branch' => 'main',
                'publish_to_github' => '0',
            ])
            ->assertStatus(202)
            ->assertJson(['publish_to_github' => false]);

        // 7. Removing external public repo calls DELETE /api/v1/repos/{owner}/{repo}
        $this->withSession($session)
            ->delete('/repositories/pallets/flask')
            ->assertRedirect('/repositories')
            ->assertSessionHas('status');
    }

    public function test_final_agent_comments_render_clean_points_without_raw_json_braces(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/reviews/audit-legacy-json/audit' => Http::response([
                'audit_id' => 'audit-legacy-json',
                'repo_full_name' => 'acme/payments-api',
                'pr_number' => 77,
                'pr_title' => 'Legacy JSON comment sanitization',
                'head_sha' => 'abcdef1234567',
                'debate_rounds_executed' => 1,
                'convergence_reason' => 'Converged cleanly.',
                'total_tokens_used' => 3200,
                'latency_seconds' => 6.1,
                'auto_posted_count' => 0,
                'human_review_count' => 0,
                'discarded_count' => 0,
                'meta_arbitrations_triggered' => 0,
                'final_routing_outcome' => 'clean_or_discarded',
                'pr_overview' => [
                    'summary' => '```json'."\n".'{"summary": "Clean refactor with verified query safety."}'."\n".'```',
                    'overall_verdict' => 'ready_to_merge',
                    'risk_level' => 'low',
                    'key_highlights' => ['{"message": "Checked 2 modified Python modules."}'],
                ],
                'agent_final_comments' => [
                    [
                        'agent' => 'security',
                        'stance' => 'approve',
                        'final_comment' => '{"final_comment": "No SQL injection or auth bypass issues found.", "points": ["Parameterized SQL verified.", "Auth middleware intact."]}',
                        'issues_raised' => 0,
                        'confidence' => 0.96,
                    ],
                    [
                        'agent' => 'performance',
                        'stance' => 'comment',
                        'final_comment' => '```json'."\n".'{"summary": "Nested loop in sync_orders() causes O(n^2) lookup on line 42.", "key_points": ["Convert existing_ids to a set."]}'."\n".'```',
                        'issues_raised' => 1,
                        'confidence' => 0.85,
                    ],
                ],
                'round_1' => [],
                'cross_examination' => [],
                'decisions' => [],
            ]),
        ]);

        $session = ['macqas_user' => ['username' => 'alice-lead', 'role' => 'project_lead']];
        $response = $this->withSession($session)->get('/reviews/audit-legacy-json/audit');
        $response->assertStatus(200);
        $html = $response->getContent();

        $response->assertSee('Clean refactor with verified query safety.');
        $response->assertSee('Checked 2 modified Python modules.');
        $response->assertSee('No SQL injection or auth bypass issues found.');
        $response->assertSee('Parameterized SQL verified.');
        $response->assertSee('Nested loop in sync_orders() causes O(n^2) lookup on line 42.');
        $response->assertSee('Convert existing_ids to a set.');

        // Extract the Final Agent Comments section HTML and confirm zero raw JSON braces or fences appear inside it
        $this->assertMatchesRegularExpression(
            '/<div class="final-agent-comments-section"[^>]*>(.*?)<\/div>\s*<\/div>\s*<\/div>/s',
            $html,
        );
        $startPos = strpos($html, 'class="final-agent-comments-section"');
        $endPos = strpos($html, 'Round 1 · Independent Findings', (int) $startPos);
        $commentsSection = substr($html, (int) $startPos, (int) $endPos - (int) $startPos);
        $this->assertStringNotContainsString('{', $commentsSection);
        $this->assertStringNotContainsString('}', $commentsSection);
        $this->assertStringNotContainsString('```', $commentsSection);
        $this->assertStringNotContainsString('"final_comment":', $commentsSection);
    }

    public function test_benchmarks_public_repo_dataset_progress_human_audit_and_exports(): void
    {
        Http::fake([
            'http://macqas-api.test/api/v1/repos' => Http::response([
                [
                    'repo_full_name' => 'pallets/flask',
                    'branch' => 'main',
                    'access_mode' => 'read_only_public',
                    'is_external' => true,
                ],
            ]),
            'https://api.github.com/repos/pallets/flask/pulls?*' => Http::response([
                ['number' => 5500, 'title' => 'Improve blueprint error handling'],
                ['number' => 5499, 'title' => 'Fix CLI reloader'],
            ]),
            'http://macqas-api.test/api/v1/benchmarks/datasets' => Http::response([
                [
                    'dataset_id' => 'synthetic_python_prs',
                    'name' => 'Synthetic Fault-Injected Python PRs (20 Samples)',
                    'description' => '20 curated Python PRs',
                    'sample_count' => 20,
                    'categories' => ['security' => 6, 'performance' => 5, 'clean_code' => 5],
                    'clean_samples' => 4,
                ],
            ]),
            'http://macqas-api.test/api/v1/benchmarks?*' => Http::response([
                [
                    'run_id' => 'bench-abc123',
                    'mode' => 'public_repo',
                    'repo_full_name' => 'pallets/flask',
                    'branch' => 'main',
                    'systems' => ['sast', 'single_llm', 'macqas'],
                    'item_count' => 2,
                    'status' => 'completed',
                    'macqas_median_latency' => 18.5,
                ],
            ]),
            'http://macqas-api.test/api/v1/benchmarks/run' => Http::response([
                'run_id' => 'bench-abc123',
                'status' => 'queued',
                'mode' => 'public_repo',
            ], 202),
            'http://macqas-api.test/api/v1/benchmarks/run-dataset' => Http::response([
                'run_id' => 'bench-ds999',
                'status' => 'queued',
                'mode' => 'dataset',
                'total_samples' => 20,
            ], 202),
            'http://macqas-api.test/api/v1/benchmarks/bench-abc123/progress' => Http::response([
                'run_id' => 'bench-abc123',
                'mode' => 'public_repo',
                'status' => 'running',
                'completed_prs' => 1,
                'total_prs' => 2,
                'current_pr' => 'PR #5499',
                'current_system' => 'macqas',
                'percentage' => 50,
                'elapsed_seconds' => 12.4,
            ]),
            'http://macqas-api.test/api/v1/benchmarks/bench-abc123/findings/fnd-1/audit' => Http::response([
                'status' => 'audited',
                'finding' => ['finding_id' => 'fnd-1', 'audit_label' => 'supported'],
                'aggregate_metrics' => [
                    'macqas' => [
                        'precision' => 1.0,
                        'hallucination_rate' => 0.0,
                        'hallucination_reduction_pct' => 100.0,
                        'cohens_kappa' => 0.85,
                        'ece' => 0.05,
                        'brier_score' => 0.02,
                    ],
                ],
            ]),
            'http://macqas-api.test/api/v1/benchmarks/bench-abc123/export?format=csv' => Http::response(
                "run_id,mode,target,system,median_latency_s\nbench-abc123,public_repo,pallets/flask@main,macqas,18.5\n",
                200,
                ['Content-Type' => 'text/csv'],
            ),
            'http://macqas-api.test/api/v1/benchmarks/bench-abc123/export?format=markdown' => Http::response(
                "### MACQAS Benchmark Summary\n| System | Median Latency |\n| MACQAS Multi-Agent | 18.50s |\n",
                200,
                ['Content-Type' => 'text/markdown'],
            ),
            'http://macqas-api.test/api/v1/benchmarks/bench-abc123' => Http::response([
                'run_id' => 'bench-abc123',
                'mode' => 'public_repo',
                'repo_full_name' => 'pallets/flask',
                'branch' => 'main',
                'systems' => ['sast', 'single_llm', 'macqas'],
                'pr_numbers' => [5500, 5499],
                'status' => 'completed',
                'total_runtime_seconds' => 36.2,
                'aggregate_metrics' => [
                    'sast' => ['median_latency_seconds' => 0.4, 'p95_latency_seconds' => 0.5, 'avg_tokens' => 0, 'max_tokens' => 0, 'total_findings' => 1, 'grounded_line_rate' => 1.0],
                    'single_llm' => ['median_latency_seconds' => 8.1, 'p95_latency_seconds' => 9.0, 'avg_tokens' => 4200, 'max_tokens' => 4500, 'total_findings' => 2, 'grounded_line_rate' => 0.5, 'hallucination_rate' => 0.5],
                    'macqas' => ['median_latency_seconds' => 18.5, 'p95_latency_seconds' => 21.0, 'avg_tokens' => 11200, 'max_tokens' => 12400, 'total_findings' => 1, 'grounded_line_rate' => 1.0, 'precision' => 1.0, 'hallucination_rate' => 0.0, 'hallucination_reduction_pct' => 100.0, 'cohens_kappa' => 0.85, 'ece' => 0.05, 'brier_score' => 0.02],
                ],
                'per_pr' => [
                    [
                        'item_key' => 'PR #5500',
                        'title' => 'Improve blueprint error handling',
                        'systems' => [
                            'sast' => ['latency_seconds' => 0.4, 'tokens_used' => 0, 'findings_count' => 1],
                            'single_llm' => ['latency_seconds' => 8.1, 'tokens_used' => 4200, 'findings_count' => 2],
                            'macqas' => ['latency_seconds' => 18.5, 'tokens_used' => 11200, 'findings_count' => 1],
                        ],
                    ],
                ],
                'findings' => [
                    [
                        'finding_id' => 'fnd-1',
                        'system' => 'macqas',
                        'item_key' => 'PR #5500',
                        'file_path' => 'src/flask/blueprints.py',
                        'start_line' => 10,
                        'end_line' => 12,
                        'category' => 'security',
                        'severity' => 'high',
                        'confidence' => 0.92,
                        'message' => 'Validated blueprint path check.',
                        'grounded_in_diff' => true,
                        'audit_label' => null,
                    ],
                ],
            ]),
        ]);

        $session = [
            'macqas_user' => ['username' => 'alice-lead', 'role' => 'project_lead'],
            'github_access_token' => 'gho_live_token_999',
        ];

        // 1. /benchmarks index (Public Repo & Dataset tabs)
        $index = $this->withSession($session)->get('/benchmarks');
        $index->assertStatus(200);
        $index->assertSee('Automated Benchmark Suite');
        $index->assertSee('pallets/flask');
        $index->assertSee('bench-abc123');

        $dsTab = $this->withSession($session)->get('/benchmarks?mode=dataset');
        $dsTab->assertStatus(200);
        $dsTab->assertSee('Synthetic Fault-Injected Python PRs (20 Samples)');

        // 2. Start Public Repo benchmark
        $this->withSession($session)
            ->post('/benchmarks/run', [
                'repo_full_name' => 'pallets/flask',
                'branch' => 'main',
                'pr_selection_mode' => 'custom',
                'pr_numbers' => [5500],
                'systems' => ['sast', 'single_llm', 'macqas'],
            ])
            ->assertRedirect('/benchmarks/bench-abc123');

        // 3. Start Dataset benchmark
        $this->withSession($session)
            ->post('/benchmarks/run-dataset', [
                'dataset_id' => 'synthetic_python_prs',
                'max_samples' => 20,
                'systems' => ['sast', 'single_llm', 'macqas'],
            ])
            ->assertRedirect('/benchmarks/bench-ds999');

        // 4. View benchmark report
        $report = $this->withSession($session)->get('/benchmarks/bench-abc123');
        $report->assertStatus(200);
        $report->assertSee('Side-by-Side System Comparison');
        $report->assertSee('SAST (Bandit)');
        $report->assertSee('Single-LLM Baseline');
        $report->assertSee('MACQAS Multi-Agent');
        $report->assertSee('Download CSV');
        $report->assertSee('Copy Markdown Table');

        // 5. Live progress JSON proxy
        $this->withSession($session)
            ->getJson('/benchmarks/bench-abc123/progress')
            ->assertStatus(200)
            ->assertJson(['status' => 'running', 'current_system' => 'macqas']);

        // 6. Audit a finding
        $this->withSession($session)
            ->postJson('/benchmarks/bench-abc123/findings/fnd-1/audit', ['label' => 'supported'])
            ->assertStatus(200)
            ->assertJsonPath('aggregate_metrics.macqas.hallucination_reduction_pct', 100);

        // 7. Export CSV & Markdown
        $csv = $this->withSession($session)->get('/benchmarks/bench-abc123/export?format=csv');
        $csv->assertStatus(200);
        $this->assertStringContainsString('bench-abc123,public_repo', $csv->getContent());

        $md = $this->withSession($session)->get('/benchmarks/bench-abc123/export?format=markdown');
        $md->assertStatus(200);
        $this->assertStringContainsString('MACQAS Multi-Agent', $md->getContent());
    }

    public function test_benchmark_pause_resume_stop_controls_and_button_visibility(): void
    {
        $baseRun = [
            'mode' => 'dataset',
            'dataset_name' => 'synthetic_python_prs',
            'systems' => ['sast', 'single_llm', 'macqas'],
            'sample_ids' => ['sec-001', 'sec-002'],
            'total_runtime_seconds' => 14.0,
            'aggregate_metrics' => [
                'macqas' => [
                    'median_latency_seconds' => 12.0,
                    'p95_latency_seconds' => 12.0,
                    'avg_tokens' => 3000,
                    'max_tokens' => 3000,
                    'total_findings' => 1,
                    'grounded_line_rate' => 1.0,
                    'precision' => 1.0,
                    'recall' => 1.0,
                    'f1_score' => 1.0,
                    'mean_iou' => 1.0,
                    'hallucination_rate' => 0.0,
                    'cohens_kappa' => 1.0,
                ],
            ],
            'per_pr' => [
                ['item_key' => 'sec-001', 'title' => 'SQL injection', 'systems' => []],
            ],
            'findings' => [],
        ];

        Http::fake([
            'http://macqas-api.test/api/v1/benchmarks/bench-running/pause' => Http::response(['run_id' => 'bench-running', 'status' => 'paused']),
            'http://macqas-api.test/api/v1/benchmarks/bench-paused/resume' => Http::response(['run_id' => 'bench-paused', 'status' => 'running']),
            'http://macqas-api.test/api/v1/benchmarks/bench-paused/stop' => Http::response(['run_id' => 'bench-paused', 'status' => 'stopped']),
            'http://macqas-api.test/api/v1/benchmarks/bench-*/export*' => Http::response("### Summary\n", 200),
            'http://macqas-api.test/api/v1/benchmarks/bench-running' => Http::response(array_merge($baseRun, ['run_id' => 'bench-running', 'status' => 'running'])),
            'http://macqas-api.test/api/v1/benchmarks/bench-paused' => Http::response(array_merge($baseRun, ['run_id' => 'bench-paused', 'status' => 'paused'])),
            'http://macqas-api.test/api/v1/benchmarks/bench-stopped' => Http::response(array_merge($baseRun, ['run_id' => 'bench-stopped', 'status' => 'stopped'])),
        ]);

        $session = ['macqas_user' => ['username' => 'alice-lead', 'role' => 'project_lead']];

        // 1. Running view shows Pause + Stop controls (Resume hidden)
        $running = $this->withSession($session)->get('/benchmarks/bench-running');
        $running->assertStatus(200);
        $running->assertSee('id="bench-pause-form"', false);
        $running->assertSee('style="display:inline"', false);
        $running->assertSee('id="bench-stop-form"', false);

        // 2. Paused view shows Resume + Stop controls and Paused state
        $paused = $this->withSession($session)->get('/benchmarks/bench-paused');
        $paused->assertStatus(200);
        $paused->assertSee('Benchmark paused');
        $paused->assertSee('id="bench-resume-form"', false);
        $paused->assertSee('id="bench-stop-form"', false);

        // 3. Stopped view hides Pause/Resume/Stop and displays partial metrics + export buttons
        $stopped = $this->withSession($session)->get('/benchmarks/bench-stopped');
        $stopped->assertStatus(200);
        $stopped->assertSee('Benchmark stopped early');
        $stopped->assertDontSee('id="bench-pause-form"', false);
        $stopped->assertDontSee('id="bench-resume-form"', false);
        $stopped->assertDontSee('id="bench-stop-form"', false);
        $stopped->assertSee('Download CSV');
        $stopped->assertSee('Copy Markdown Table');

        // 4. Control POST endpoints forward cleanly to FastAPI
        $this->withSession($session)
            ->postJson('/benchmarks/bench-running/pause')
            ->assertStatus(200)
            ->assertJson(['run_id' => 'bench-running', 'status' => 'paused']);

        $this->withSession($session)
            ->postJson('/benchmarks/bench-paused/resume')
            ->assertStatus(200)
            ->assertJson(['run_id' => 'bench-paused', 'status' => 'running']);

        $this->withSession($session)
            ->postJson('/benchmarks/bench-paused/stop')
            ->assertStatus(200)
            ->assertJson(['run_id' => 'bench-paused', 'status' => 'stopped']);
    }
}
