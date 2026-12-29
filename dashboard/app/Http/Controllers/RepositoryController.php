<?php

namespace App\Http\Controllers;

use App\Services\GitHubUserClient;
use App\Services\MacqasClient;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\View\View;

class RepositoryController extends Controller
{
    public function __construct(
        private readonly MacqasClient $macqasClient,
        private readonly GitHubUserClient $githubClient,
    ) {}

    /**
     * Repository Picker & Initialization Screen (/repositories).
     */
    public function index(Request $request): View
    {
        $search = trim((string) $request->query('q', ''));
        $token = (string) $request->session()->get('github_access_token', '');
        $apiError = null;

        $initializedByName = [];
        try {
            foreach ($this->macqasClient->listRepositories() as $profile) {
                $key = strtolower((string) ($profile['repo_full_name'] ?? ''));
                if ($key !== '') {
                    $initializedByName[$key] = $profile;
                }
            }
        } catch (RequestException|\Throwable $e) {
            $apiError = 'Unable to reach MACQAS Core API: '.$e->getMessage();
        }

        $githubRepos = [];
        if ($token !== '' && $token !== 'stub-local-oauth-token') {
            try {
                $githubRepos = $this->githubClient->listUserRepositories($token);
            } catch (RequestException $e) {
                $apiError = $this->formatGitHubError($e, 'fetching your GitHub repositories');
            } catch (\Throwable $e) {
                $apiError = 'Unable to fetch GitHub repositories: '.$e->getMessage();
            }
        }

        // Merge GitHub repos with any already-initialized MACQAS repos (handles stub mode cleanly).
        $merged = [];
        foreach ($githubRepos as $ghRepo) {
            $fullName = (string) ($ghRepo['full_name'] ?? '');
            if ($fullName === '') {
                continue;
            }
            $key = strtolower($fullName);
            $profile = $initializedByName[$key] ?? null;
            $parts = explode('/', $fullName, 2);

            $merged[$key] = [
                'full_name' => $fullName,
                'owner' => $parts[0] ?? '',
                'name' => $parts[1] ?? '',
                'default_branch' => (string) ($ghRepo['default_branch'] ?? 'main'),
                'private' => (bool) ($ghRepo['private'] ?? false),
                'language' => (string) ($ghRepo['language'] ?? 'Unknown'),
                'description' => (string) ($ghRepo['description'] ?? ''),
                'html_url' => (string) ($ghRepo['html_url'] ?? "https://github.com/{$fullName}"),
                'updated_at' => (string) ($ghRepo['updated_at'] ?? ''),
                'initialized' => $profile !== null,
                'profile' => $profile,
            ];
        }

        foreach ($initializedByName as $key => $profile) {
            if (isset($merged[$key])) {
                continue;
            }
            $fullName = (string) ($profile['repo_full_name'] ?? '');
            $parts = explode('/', $fullName, 2);
            $merged[$key] = [
                'full_name' => $fullName,
                'owner' => $parts[0] ?? '',
                'name' => $parts[1] ?? '',
                'default_branch' => (string) ($profile['default_branch'] ?? 'main'),
                'private' => false,
                'language' => 'Python',
                'description' => 'Initialized in MACQAS',
                'html_url' => "https://github.com/{$fullName}",
                'updated_at' => (string) ($profile['initialized_at'] ?? ''),
                'initialized' => true,
                'profile' => $profile,
            ];
        }

        $repositories = array_values($merged);
        if ($search !== '') {
            $needle = strtolower($search);
            $repositories = array_values(array_filter(
                $repositories,
                static fn (array $r): bool => str_contains(strtolower($r['full_name']), $needle)
                    || str_contains(strtolower($r['description']), $needle)
                    || str_contains(strtolower($r['language']), $needle),
            ));
        }

        return view('repositories.index', [
            'user' => $request->session()->get('macqas_user'),
            'repositories' => $repositories,
            'search' => $search,
            'hasLiveGithubToken' => $token !== '' && $token !== 'stub-local-oauth-token',
            'apiError' => $apiError,
        ]);
    }

    /**
     * POST /repositories/initialize — Initialize or re-initialize a repository into MACQAS.
     */
    public function initialize(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'repo_full_name' => ['required', 'string', 'regex:/^[^\/]+\/[^\/]+$/'],
            'default_branch' => ['nullable', 'string', 'min:1'],
        ]);

        $repoFullName = (string) $validated['repo_full_name'];
        $defaultBranch = (string) ($validated['default_branch'] ?: 'main');
        $token = (string) $request->session()->get('github_access_token', '');
        $ephemeralToken = ($token !== '' && $token !== 'stub-local-oauth-token') ? $token : null;

        try {
            $this->macqasClient->initializeRepository(
                repoFullName: $repoFullName,
                defaultBranch: $defaultBranch,
                githubAccessToken: $ephemeralToken,
            );
        } catch (RequestException $e) {
            return redirect()
                ->back()
                ->withErrors(['repo' => 'Failed to initialize repository: '.$this->extractErrorMessage($e)]);
        } catch (\Throwable $e) {
            return redirect()
                ->back()
                ->withErrors(['repo' => 'Failed to initialize repository: '.$e->getMessage()]);
        }

        [$owner, $repo] = explode('/', $repoFullName, 2);

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
            ->with('status', "Repository {$repoFullName} initialized in MACQAS (sanitized context only; zero raw source persisted).");
    }

    /**
     * Per-Repository PR Dashboard & Action Center (/repositories/{owner}/{repo}).
     */
    public function show(string $owner, string $repo, Request $request): View
    {
        $repoFullName = "{$owner}/{$repo}";
        $token = (string) $request->session()->get('github_access_token', '');
        $apiError = null;

        $repoProfile = null;
        try {
            $repoProfile = $this->macqasClient->getRepository($owner, $repo);
        } catch (RequestException $e) {
            if (! $e->response || $e->response->status() !== 404) {
                $apiError = 'Unable to load repository profile: '.$this->extractErrorMessage($e);
            }
        } catch (\Throwable $e) {
            $apiError = 'Unable to reach MACQAS Core API: '.$e->getMessage();
        }

        $hub = [
            'concurrency' => ['active' => 0, 'max' => 50],
            'latency' => ['median_seconds' => 0.0, 'median_within_sla' => true, 'p95_seconds' => 0.0, 'p95_within_sla' => true],
            'prs_analyzed_today' => 0,
            'total_reviews' => 0,
            'recent_prs' => [],
        ];
        $observability = [
            'avg_tokens_used' => 0.0,
            'max_tokens_used' => 0,
            'token_budget_limit' => 100000,
            'token_utilization_pct' => 0.0,
        ];

        try {
            $hub = $this->macqasClient->getDashboardHub($repoFullName);
            $observability = $this->macqasClient->getObservability($repoFullName);
        } catch (RequestException|\Throwable $e) {
            $apiError ??= 'Unable to load repository metrics: '.$e->getMessage();
        }

        // Index latest MACQAS audits by PR number and hydrate full consensus transcripts.
        $auditsByPr = [];
        foreach (($hub['recent_prs'] ?? []) as $summary) {
            $prNum = (int) ($summary['pr_number'] ?? 0);
            if ($prNum <= 0 || isset($auditsByPr[$prNum])) {
                continue;
            }
            $reviewId = (string) ($summary['review_id'] ?? '');
            if ($reviewId !== '') {
                try {
                    $auditsByPr[$prNum] = $this->macqasClient->getReviewAudit($reviewId);
                } catch (\Throwable) {
                    $auditsByPr[$prNum] = $summary;
                }
            }
        }

        // Fetch live PRs from GitHub using the user's OAuth token.
        $githubPrs = [];
        if ($token !== '' && $token !== 'stub-local-oauth-token') {
            try {
                $githubPrs = $this->githubClient->listPullRequests($token, $owner, $repo);
            } catch (RequestException $e) {
                $apiError = $this->formatGitHubError($e, "loading pull requests for {$repoFullName}");
            } catch (\Throwable $e) {
                $apiError = 'Unable to load GitHub pull requests: '.$e->getMessage();
            }
        }

        $pullRequests = [];
        $seenPrNumbers = [];
        foreach ($githubPrs as $pr) {
            $num = (int) ($pr['number'] ?? 0);
            if ($num <= 0) {
                continue;
            }
            $seenPrNumbers[$num] = true;
            $isMerged = ! empty($pr['merged_at']);
            $displayState = $isMerged ? 'merged' : (string) ($pr['state'] ?? 'open');
            $audit = $auditsByPr[$num] ?? null;

            $pullRequests[] = $this->buildMergedPrRow(
                number: $num,
                title: (string) ($pr['title'] ?? "PR #{$num}"),
                author: (string) ($pr['user']['login'] ?? 'unknown'),
                state: $displayState,
                htmlUrl: (string) ($pr['html_url'] ?? "https://github.com/{$repoFullName}/pull/{$num}"),
                headSha: (string) ($pr['head']['sha'] ?? ''),
                audit: $audit,
            );
        }

        // Include any MACQAS-audited PRs not returned in the GitHub list (e.g. local stub mode).
        foreach ($auditsByPr as $num => $audit) {
            if (isset($seenPrNumbers[$num])) {
                continue;
            }
            $pullRequests[] = $this->buildMergedPrRow(
                number: $num,
                title: (string) ($audit['pr_title'] ?? "PR #{$num}"),
                author: 'github-pr',
                state: 'open',
                htmlUrl: "https://github.com/{$repoFullName}/pull/{$num}",
                headSha: (string) ($audit['head_sha'] ?? ''),
                audit: $audit,
            );
        }

        return view('repositories.show', [
            'user' => $request->session()->get('macqas_user'),
            'owner' => $owner,
            'repo' => $repo,
            'repoFullName' => $repoFullName,
            'repoProfile' => $repoProfile,
            'hub' => $hub,
            'observability' => $observability,
            'pullRequests' => $pullRequests,
            'hasLiveGithubToken' => $token !== '' && $token !== 'stub-local-oauth-token',
            'apiError' => $apiError,
        ]);
    }

    /**
     * POST /repositories/{owner}/{repo}/prs/{number}/review — Run / Re-run MACQAS AI Review.
     */
    public function triggerReview(string $owner, string $repo, int $number, Request $request): RedirectResponse
    {
        $token = (string) $request->session()->get('github_access_token', '');
        $ephemeralToken = ($token !== '' && $token !== 'stub-local-oauth-token') ? $token : null;

        try {
            $audit = $this->macqasClient->triggerPullRequestReview($owner, $repo, $number, $ephemeralToken);
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => "Failed to run MACQAS review for PR #{$number}: ".$this->extractErrorMessage($e)]);
        } catch (\Throwable $e) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => "Failed to run MACQAS review for PR #{$number}: ".$e->getMessage()]);
        }

        $rounds = (int) ($audit['debate_rounds_executed'] ?? 1);
        $autoPosted = (int) ($audit['auto_posted_count'] ?? 0);
        $humanReview = (int) ($audit['human_review_count'] ?? 0);

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
            ->with('status', "MACQAS consensus review completed for PR #{$number} ({$rounds} round(s), {$autoPosted} auto-posted, {$humanReview} flagged for human review).");
    }

    /**
     * POST /repositories/{owner}/{repo}/prs/{number}/comments — Post a human custom comment on GitHub.
     */
    public function postComment(string $owner, string $repo, int $number, Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'body' => ['required', 'string', 'min:1', 'max:65535'],
        ]);

        $token = $this->requireLiveGithubToken($request);
        if ($token === null) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => 'A real GitHub OAuth session token is required to post comments to GitHub.']);
        }

        try {
            $this->githubClient->postIssueComment($token, $owner, $repo, $number, (string) $validated['body']);
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => $this->formatGitHubError($e, "posting comment on PR #{$number}")]);
        }

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
            ->with('status', "Posted custom comment to GitHub PR #{$number}.");
    }

    /**
     * POST /repositories/{owner}/{repo}/prs/{number}/github-review — Submit APPROVE or REQUEST_CHANGES.
     */
    public function submitGithubReview(string $owner, string $repo, int $number, Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'event' => ['required', 'in:APPROVE,REQUEST_CHANGES'],
            'body' => ['nullable', 'string', 'max:65535'],
        ]);

        if ($validated['event'] === 'REQUEST_CHANGES' && trim((string) ($validated['body'] ?? '')) === '') {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => 'A review comment body is required when submitting REQUEST_CHANGES.']);
        }

        $token = $this->requireLiveGithubToken($request);
        if ($token === null) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => 'A real GitHub OAuth session token is required to submit a GitHub PR review.']);
        }

        try {
            $this->githubClient->submitPullRequestReview(
                accessToken: $token,
                owner: $owner,
                repo: $repo,
                prNumber: $number,
                event: (string) $validated['event'],
                body: (string) ($validated['body'] ?? ''),
            );
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => $this->formatGitHubError($e, "submitting {$validated['event']} review on PR #{$number}")]);
        }

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
            ->with('status', "Submitted GitHub review ({$validated['event']}) on PR #{$number}.");
    }

    /**
     * POST /repositories/{owner}/{repo}/prs/{number}/merge — Merge PR with confirmation & Critical guard.
     */
    public function mergePullRequest(string $owner, string $repo, int $number, Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'merge_method' => ['required', 'in:merge,squash,rebase'],
            'commit_title' => ['nullable', 'string', 'max:255'],
            'confirm_merge' => ['accepted'],
            'has_critical_findings' => ['nullable', 'boolean'],
            'confirm_critical_override' => ['nullable', 'boolean'],
        ]);

        if ($request->boolean('has_critical_findings') && ! $request->boolean('confirm_critical_override')) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors([
                    'pr_action' => "PR #{$number} has unaddressed Critical findings. Explicitly confirm the Critical override checkbox before merging.",
                ]);
        }

        $token = $this->requireLiveGithubToken($request);
        if ($token === null) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => 'A real GitHub OAuth session token is required to merge pull requests.']);
        }

        try {
            $this->githubClient->mergePullRequest(
                accessToken: $token,
                owner: $owner,
                repo: $repo,
                prNumber: $number,
                mergeMethod: (string) $validated['merge_method'],
                commitTitle: $validated['commit_title'] ?? null,
            );
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => $this->formatGitHubError($e, "merging PR #{$number}")]);
        }

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
            ->with('status', "Successfully merged PR #{$number} via {$validated['merge_method']}.");
    }

    /**
     * POST /repositories/{owner}/{repo}/prs/{number}/state — Close or Reopen PR.
     */
    public function updatePullRequestState(string $owner, string $repo, int $number, Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'state' => ['required', 'in:open,closed'],
        ]);

        $token = $this->requireLiveGithubToken($request);
        if ($token === null) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => 'A real GitHub OAuth session token is required to close or reopen pull requests.']);
        }

        try {
            $this->githubClient->updatePullRequestState($token, $owner, $repo, $number, (string) $validated['state']);
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
                ->withErrors(['pr_action' => $this->formatGitHubError($e, "updating state of PR #{$number}")]);
        }

        $verb = $validated['state'] === 'closed' ? 'Closed' : 'Reopened';

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo])
            ->with('status', "{$verb} GitHub PR #{$number}.");
    }

    /**
     * POST /reviews/{reviewId}/findings/{findingId}/post — Approve & post a 0.5–0.8 human-review finding.
     */
    public function approveAndPostFinding(string $reviewId, string $findingId, Request $request): RedirectResponse
    {
        $note = trim((string) $request->input('note', ''));
        $token = (string) $request->session()->get('github_access_token', '');
        $ephemeralToken = ($token !== '' && $token !== 'stub-local-oauth-token') ? $token : null;

        try {
            $this->macqasClient->approveAndPostFinding($reviewId, $findingId, $ephemeralToken, $note);
        } catch (RequestException $e) {
            return redirect()
                ->back()
                ->withErrors(['pr_action' => 'Failed to post approved finding: '.$this->extractErrorMessage($e)]);
        }

        return redirect()
            ->back()
            ->with('status', "Approved and posted finding {$findingId} to GitHub.");
    }

    /**
     * POST /reviews/{reviewId}/findings/{findingId}/dismiss — Dismiss a human-review finding in the audit trail.
     */
    public function dismissFinding(string $reviewId, string $findingId, Request $request): RedirectResponse
    {
        $reason = trim((string) $request->input('reason', 'Dismissed by human reviewer.'));

        try {
            $this->macqasClient->dismissFinding($reviewId, $findingId, $reason);
        } catch (RequestException $e) {
            return redirect()
                ->back()
                ->withErrors(['pr_action' => 'Failed to dismiss finding: '.$this->extractErrorMessage($e)]);
        }

        return redirect()
            ->back()
            ->with('status', "Dismissed finding {$findingId} in consensus audit trail.");
    }

    /**
     * @param  array<string, mixed>|null  $audit
     * @return array<string, mixed>
     */
    private function buildMergedPrRow(
        int $number,
        string $title,
        string $author,
        string $state,
        string $htmlUrl,
        string $headSha,
        ?array $audit,
    ): array {
        $decisions = is_array($audit['decisions'] ?? null) ? $audit['decisions'] : [];
        $hasUnaddressedCritical = false;
        foreach ($decisions as $decision) {
            $isCritical = strtolower((string) ($decision['severity'] ?? '')) === 'critical';
            $isActionable = in_array((string) ($decision['routing'] ?? ''), ['auto_post_inline', 'human_review'], true);
            $isDismissed = (string) ($decision['human_action_status'] ?? 'pending') === 'dismissed';
            if ($isCritical && $isActionable && ! $isDismissed) {
                $hasUnaddressedCritical = true;
                break;
            }
        }

        return [
            'number' => $number,
            'title' => $title,
            'author' => $author,
            'state' => $state,
            'html_url' => $htmlUrl,
            'head_sha' => $headSha,
            'audit' => $audit,
            'has_unaddressed_critical' => $hasUnaddressedCritical,
        ];
    }

    private function requireLiveGithubToken(Request $request): ?string
    {
        $token = (string) $request->session()->get('github_access_token', '');

        return ($token !== '' && $token !== 'stub-local-oauth-token') ? $token : null;
    }

    private function formatGitHubError(RequestException $e, string $action): string
    {
        $status = $e->response?->status() ?? 0;
        $ghMessage = (string) ($e->response?->json('message') ?? $e->getMessage());

        return match ($status) {
            403 => "GitHub denied permission (403 Forbidden) while {$action}. Ensure your GitHub account has write/maintain access: {$ghMessage}",
            405, 409 => "GitHub cannot complete merge (HTTP {$status} — merge conflict or branch protection check failed) while {$action}: {$ghMessage}",
            422 => "GitHub validation failed (422) while {$action}: {$ghMessage}",
            default => "GitHub API error (HTTP {$status}) while {$action}: {$ghMessage}",
        };
    }

    private function extractErrorMessage(RequestException $e): string
    {
        $detail = $e->response?->json('detail');
        if (is_string($detail) && $detail !== '') {
            return $detail;
        }

        return $e->getMessage();
    }
}
