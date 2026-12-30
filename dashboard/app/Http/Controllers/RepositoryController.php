<?php

namespace App\Http\Controllers;

use App\Services\GitHubUserClient;
use App\Services\MacqasClient;
use App\Support\ReviewTextPresenter;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\JsonResponse;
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
        $initializedBranchesByName = [];
        try {
            foreach ($this->macqasClient->listRepositories() as $profile) {
                $key = strtolower((string) ($profile['repo_full_name'] ?? ''));
                if ($key === '') {
                    continue;
                }
                $initializedByName[$key] ??= $profile;
                $branchName = (string) ($profile['branch'] ?? $profile['default_branch'] ?? 'main');
                $initializedBranchesByName[$key][] = $branchName;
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
                'initialized_branches' => array_values(array_unique($initializedBranchesByName[$key] ?? [])),
                'profile' => $profile,
            ];
        }

        $publicByKey = [];
        foreach ($initializedByName as $key => $profile) {
            $isExternal = (bool) ($profile['is_external'] ?? false)
                || (($profile['access_mode'] ?? 'writable') === 'read_only_public');
            if ($isExternal) {
                $fullName = (string) ($profile['repo_full_name'] ?? '');
                $parts = explode('/', $fullName, 2);
                $publicByKey[$key] = [
                    'full_name' => $fullName,
                    'owner' => $parts[0] ?? '',
                    'name' => $parts[1] ?? '',
                    'default_branch' => (string) ($profile['branch'] ?? $profile['default_branch'] ?? 'main'),
                    'access_mode' => (string) ($profile['access_mode'] ?? 'read_only_public'),
                    'is_external' => true,
                    'total_python_files' => (int) ($profile['total_python_files'] ?? 0),
                    'dependencies' => is_array($profile['dependencies'] ?? null) ? $profile['dependencies'] : [],
                    'initialized_branches' => array_values(array_unique($initializedBranchesByName[$key] ?? [])),
                    'html_url' => "https://github.com/{$fullName}",
                    'profile' => $profile,
                ];
            }
            if (isset($merged[$key]) || $isExternal) {
                continue;
            }
            $fullName = (string) ($profile['repo_full_name'] ?? '');
            $parts = explode('/', $fullName, 2);
            $merged[$key] = [
                'full_name' => $fullName,
                'owner' => $parts[0] ?? '',
                'name' => $parts[1] ?? '',
                'default_branch' => (string) ($profile['branch'] ?? $profile['default_branch'] ?? 'main'),
                'private' => false,
                'language' => 'Python',
                'description' => 'Initialized in MACQAS',
                'html_url' => "https://github.com/{$fullName}",
                'updated_at' => (string) ($profile['initialized_at'] ?? ''),
                'initialized' => true,
                'initialized_branches' => array_values(array_unique($initializedBranchesByName[$key] ?? [])),
                'profile' => $profile,
            ];
        }

        $repositories = array_values($merged);
        $publicRepositories = array_values($publicByKey);
        if ($search !== '') {
            $needle = strtolower($search);
            $repositories = array_values(array_filter(
                $repositories,
                static fn (array $r): bool => str_contains(strtolower($r['full_name']), $needle)
                    || str_contains(strtolower($r['description']), $needle)
                    || str_contains(strtolower($r['language']), $needle),
            ));
            $publicRepositories = array_values(array_filter(
                $publicRepositories,
                static fn (array $r): bool => str_contains(strtolower($r['full_name']), $needle),
            ));
        }

        return view('repositories.index', [
            'user' => $request->session()->get('macqas_user'),
            'repositories' => $repositories,
            'publicRepositories' => $publicRepositories,
            'search' => $search,
            'hasLiveGithubToken' => $token !== '' && $token !== 'stub-local-oauth-token',
            'apiError' => $apiError,
        ]);
    }

    /**
     * POST /repositories/public — Validate a public GitHub repo URL/shorthand and initialize it.
     */
    public function addPublic(Request $request): RedirectResponse
    {
        $rawInput = trim((string) $request->input('repo_url', ''));
        $parsed = $this->parseGitHubRepoInput($rawInput);
        if ($parsed === null) {
            return redirect()
                ->route('repositories.index')
                ->withInput()
                ->withErrors([
                    'public_repo' => 'Invalid GitHub repository URL or shorthand. Enter https://github.com/owner/repo or owner/repo.',
                ]);
        }

        $owner = $parsed['owner'];
        $repo = $parsed['repo'];
        $fullName = $parsed['full_name'];
        $token = (string) $request->session()->get('github_access_token', '');
        $hasLiveToken = $token !== '' && $token !== 'stub-local-oauth-token';

        $defaultBranch = 'main';
        $accessMode = 'read_only_public';

        if ($hasLiveToken) {
            try {
                $ghRepo = $this->githubClient->getRepository($token, $owner, $repo);
                $fullName = (string) ($ghRepo['full_name'] ?? $fullName);
                [$owner, $repo] = explode('/', $fullName, 2);
                $defaultBranch = (string) ($ghRepo['default_branch'] ?? 'main');
                $canPush = (bool) (($ghRepo['permissions']['push'] ?? false));
                $accessMode = $canPush ? 'writable' : 'read_only_public';
            } catch (RequestException $e) {
                $status = $e->response?->status() ?? 0;
                $msg = $status === 404
                    ? "Repository '{$fullName}' was not found on GitHub or is private without access (HTTP 404)."
                    : $this->formatGitHubError($e, "validating repository '{$fullName}'");

                return redirect()
                    ->route('repositories.index')
                    ->withInput()
                    ->withErrors(['public_repo' => $msg]);
            } catch (\Throwable $e) {
                return redirect()
                    ->route('repositories.index')
                    ->withInput()
                    ->withErrors(['public_repo' => "Unable to validate '{$fullName}' on GitHub: ".$e->getMessage()]);
            }
        }

        try {
            $this->macqasClient->initializeRepository(
                repoFullName: $fullName,
                branch: $defaultBranch,
                githubAccessToken: $hasLiveToken ? $token : null,
                accessMode: $accessMode,
                isExternal: true,
            );
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.index')
                ->withInput()
                ->withErrors(['public_repo' => 'Failed to initialize public repository: '.$this->extractErrorMessage($e)]);
        } catch (\Throwable $e) {
            return redirect()
                ->route('repositories.index')
                ->withInput()
                ->withErrors(['public_repo' => 'Failed to initialize public repository: '.$e->getMessage()]);
        }

        $modeNote = $accessMode === 'read_only_public'
            ? 'Public · Read-Only mode (dashboard-only reviews without posting to GitHub).'
            : 'Writable mode (push access detected).';

        return redirect()
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo, 'branch' => $defaultBranch])
            ->with('status', "Added {$fullName}@{$defaultBranch} — {$modeNote}");
    }

    /**
     * DELETE /repositories/{owner}/{repo} — Untrack an external public repo from local SQLite state.
     */
    public function remove(string $owner, string $repo, Request $request): RedirectResponse
    {
        try {
            $this->macqasClient->deleteRepository($owner, $repo);
        } catch (RequestException $e) {
            return redirect()
                ->route('repositories.index')
                ->withErrors(['public_repo' => "Unable to remove {$owner}/{$repo}: ".$this->extractErrorMessage($e)]);
        } catch (\Throwable $e) {
            return redirect()
                ->route('repositories.index')
                ->withErrors(['public_repo' => "Unable to remove {$owner}/{$repo}: ".$e->getMessage()]);
        }

        return redirect()
            ->route('repositories.index')
            ->with('status', "Removed {$owner}/{$repo} from MACQAS (your GitHub account is unaffected).");
    }

    /**
     * POST /repositories/initialize — Initialize or re-initialize a (repo, branch) into MACQAS SQLite store.
     */
    public function initialize(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'repo_full_name' => ['required', 'string', 'regex:/^[^\/]+\/[^\/]+$/'],
            'branch' => ['nullable', 'string', 'min:1'],
            'default_branch' => ['nullable', 'string', 'min:1'],
            'access_mode' => ['nullable', 'in:writable,read_only_public'],
            'is_external' => ['nullable', 'boolean'],
        ]);

        $repoFullName = (string) $validated['repo_full_name'];
        $branch = trim((string) ($validated['branch'] ?? $validated['default_branch'] ?? 'main')) ?: 'main';
        if ($branch === 'all') {
            $branch = 'main';
        }
        $accessMode = (string) ($validated['access_mode'] ?? 'writable');
        $isExternal = (bool) ($validated['is_external'] ?? ($accessMode === 'read_only_public'));
        $token = (string) $request->session()->get('github_access_token', '');
        $ephemeralToken = ($token !== '' && $token !== 'stub-local-oauth-token') ? $token : null;

        try {
            $this->macqasClient->initializeRepository(
                repoFullName: $repoFullName,
                branch: $branch,
                githubAccessToken: $ephemeralToken,
                accessMode: $accessMode,
                isExternal: $isExternal,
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
            ->route('repositories.show', ['owner' => $owner, 'repo' => $repo, 'branch' => $branch])
            ->with('status', "Initialized {$repoFullName}@{$branch} (persisted in SQLite; zero raw source stored).");
    }

    /**
     * Per-Repository PR Dashboard & Action Center (/repositories/{owner}/{repo}?branch=...).
     */
    public function show(string $owner, string $repo, Request $request): View
    {
        $repoFullName = "{$owner}/{$repo}";
        $token = (string) $request->session()->get('github_access_token', '');
        $hasLiveToken = $token !== '' && $token !== 'stub-local-oauth-token';
        $apiError = null;

        // Discover branches, default branch, and push permissions via GitHub REST API.
        $branches = [];
        $defaultBranch = 'main';
        $githubCanPush = null;
        if ($hasLiveToken) {
            try {
                $repoDetails = $this->githubClient->getRepository($token, $owner, $repo);
                if (! empty($repoDetails['default_branch'])) {
                    $defaultBranch = (string) $repoDetails['default_branch'];
                }
                if (isset($repoDetails['permissions']) && is_array($repoDetails['permissions'])) {
                    $githubCanPush = (bool) ($repoDetails['permissions']['push'] ?? false);
                }
            } catch (\Throwable) {
                // Non-fatal; fall back to initialized profile or main.
            }

            try {
                foreach ($this->githubClient->listBranches($token, $owner, $repo) as $branchEntry) {
                    $name = (string) ($branchEntry['name'] ?? '');
                    if ($name !== '') {
                        $branches[] = $name;
                    }
                }
            } catch (RequestException $e) {
                $apiError = $this->formatGitHubError($e, "listing branches for {$repoFullName}");
            } catch (\Throwable) {
                // Fall back gracefully.
            }
        }

        // Load all initialized branch profiles for this repo from persistent SQLite via FastAPI.
        $initializedProfiles = [];
        try {
            $initializedProfiles = $this->macqasClient->listRepositories($repoFullName);
        } catch (RequestException|\Throwable $e) {
            $apiError ??= 'Unable to load repository state: '.$e->getMessage();
        }

        $initializedBranches = [];
        foreach ($initializedProfiles as $prof) {
            $bName = (string) ($prof['branch'] ?? $prof['default_branch'] ?? 'main');
            $initializedBranches[$bName] = $prof;
            if (! in_array($bName, $branches, true)) {
                $branches[] = $bName;
            }
        }

        if (! empty($initializedProfiles) && ! $hasLiveToken) {
            $defaultBranch = (string) ($initializedProfiles[0]['branch'] ?? $initializedProfiles[0]['default_branch'] ?? 'main');
        }
        if (! in_array($defaultBranch, $branches, true)) {
            array_unshift($branches, $defaultBranch);
        }

        $requestedBranch = trim((string) $request->query('branch', ''));
        $selectedBranch = $requestedBranch !== '' ? $requestedBranch : $defaultBranch;
        $targetInitBranch = $selectedBranch === 'all' ? $defaultBranch : $selectedBranch;

        // Fetch branch-scoped repository profile (or latest when viewing all branches).
        $repoProfile = $initializedBranches[$targetInitBranch] ?? null;
        if ($repoProfile === null) {
            try {
                $repoProfile = $this->macqasClient->getRepository($owner, $repo, $targetInitBranch);
            } catch (RequestException $e) {
                if (! $e->response || $e->response->status() !== 404) {
                    $apiError ??= 'Unable to load repository profile: '.$this->extractErrorMessage($e);
                }
            } catch (\Throwable) {
                // Not initialized for this branch yet.
            }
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

        // Index latest MACQAS audits by PR number and hydrate full debate transcripts.
        $auditsByPr = [];
        foreach (($hub['recent_prs'] ?? []) as $summary) {
            $prNum = (int) ($summary['pr_number'] ?? 0);
            if ($prNum <= 0 || isset($auditsByPr[$prNum])) {
                continue;
            }
            $reviewId = (string) ($summary['review_id'] ?? '');
            if ($reviewId !== '') {
                try {
                    $auditsByPr[$prNum] = ReviewTextPresenter::normalizeAudit(
                        $this->macqasClient->getReviewAudit($reviewId)
                    );
                } catch (\Throwable) {
                    $auditsByPr[$prNum] = ReviewTextPresenter::normalizeAudit($summary);
                }
            }
        }

        // Fetch live PRs filtered by base branch (unless 'all').
        $githubPrs = [];
        if ($hasLiveToken) {
            try {
                $baseFilter = $selectedBranch === 'all' ? null : $selectedBranch;
                $githubPrs = $this->githubClient->listPullRequests($token, $owner, $repo, $baseFilter);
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
                baseBranch: (string) ($pr['base']['ref'] ?? $defaultBranch),
                headBranch: (string) ($pr['head']['ref'] ?? ''),
                htmlUrl: (string) ($pr['html_url'] ?? "https://github.com/{$repoFullName}/pull/{$num}"),
                headSha: (string) ($pr['head']['sha'] ?? ''),
                audit: $audit,
            );
        }

        if (! $hasLiveToken) {
            foreach ($auditsByPr as $num => $audit) {
                if (isset($seenPrNumbers[$num])) {
                    continue;
                }
                $pullRequests[] = $this->buildMergedPrRow(
                    number: $num,
                    title: (string) ($audit['pr_title'] ?? "PR #{$num}"),
                    author: 'github-pr',
                    state: 'open',
                    baseBranch: $defaultBranch,
                    headBranch: '',
                    htmlUrl: "https://github.com/{$repoFullName}/pull/{$num}",
                    headSha: (string) ($audit['head_sha'] ?? ''),
                    audit: $audit,
                );
            }
        }

        $activePr = (int) $request->query('active_pr', 0);
        $activeReviewId = trim((string) $request->query('active_review', ''));

        $fallbackProfile = $repoProfile ?? ($initializedProfiles[0] ?? null);
        $storedMode = is_array($fallbackProfile) ? (string) ($fallbackProfile['access_mode'] ?? '') : '';
        if ($storedMode === 'read_only_public' || $storedMode === 'writable') {
            $accessMode = $storedMode;
        } elseif ($githubCanPush === false) {
            $accessMode = 'read_only_public';
        } else {
            $accessMode = 'writable';
        }
        $isReadOnlyPublic = $accessMode === 'read_only_public';
        $isExternal = is_array($fallbackProfile) ? (bool) ($fallbackProfile['is_external'] ?? $isReadOnlyPublic) : $isReadOnlyPublic;

        return view('repositories.show', [
            'user' => $request->session()->get('macqas_user'),
            'owner' => $owner,
            'repo' => $repo,
            'repoFullName' => $repoFullName,
            'branches' => $branches,
            'defaultBranch' => $defaultBranch,
            'selectedBranch' => $selectedBranch,
            'targetInitBranch' => $targetInitBranch,
            'initializedBranches' => array_keys($initializedBranches),
            'repoProfile' => $repoProfile,
            'accessMode' => $accessMode,
            'isReadOnlyPublic' => $isReadOnlyPublic,
            'isExternal' => $isExternal,
            'hub' => $hub,
            'observability' => $observability,
            'pullRequests' => $pullRequests,
            'activePr' => $activePr,
            'activeReviewId' => $activeReviewId,
            'hasLiveGithubToken' => $hasLiveToken,
            'apiError' => $apiError,
        ]);
    }

    /**
     * POST /repositories/{owner}/{repo}/prs/{number}/review — Launch async MACQAS AI Review.
     */
    public function triggerReview(string $owner, string $repo, int $number, Request $request): RedirectResponse|JsonResponse
    {
        $token = (string) $request->session()->get('github_access_token', '');
        $ephemeralToken = ($token !== '' && $token !== 'stub-local-oauth-token') ? $token : null;
        $branch = trim((string) $request->input('branch', ''));
        $publishParam = $request->input('publish_to_github');
        $publishToGithub = $publishParam !== null
            ? filter_var($publishParam, FILTER_VALIDATE_BOOLEAN, FILTER_NULL_ON_FAILURE)
            : null;

        try {
            $queued = $this->macqasClient->triggerPullRequestReview(
                owner: $owner,
                repo: $repo,
                prNumber: $number,
                githubAccessToken: $ephemeralToken,
                branch: $branch !== '' ? $branch : null,
                publishToGithub: $publishToGithub,
            );
        } catch (RequestException $e) {
            $msg = "Failed to launch MACQAS review for PR #{$number}: ".$this->extractErrorMessage($e);
            if ($request->expectsJson()) {
                return response()->json(['error' => $msg], 502);
            }

            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo, 'branch' => $branch ?: null])
                ->withErrors(['pr_action' => $msg]);
        } catch (\Throwable $e) {
            $msg = "Failed to launch MACQAS review for PR #{$number}: ".$e->getMessage();
            if ($request->expectsJson()) {
                return response()->json(['error' => $msg], 502);
            }

            return redirect()
                ->route('repositories.show', ['owner' => $owner, 'repo' => $repo, 'branch' => $branch ?: null])
                ->withErrors(['pr_action' => $msg]);
        }

        if ($request->expectsJson()) {
            return response()->json($queued, 202);
        }

        $reviewId = (string) ($queued['review_id'] ?? '');

        return redirect()
            ->route('repositories.show', [
                'owner' => $owner,
                'repo' => $repo,
                'branch' => $branch ?: null,
                'active_pr' => $number,
                'active_review' => $reviewId,
            ])
            ->with('status', "Multi-agent review started for PR #{$number} (ID: {$reviewId}). Live debate progress is streaming below.");
    }

    /**
     * GET /repositories/{owner}/{repo}/prs/{number}/progress — JSON proxy to FastAPI live progress.
     */
    public function prProgress(string $owner, string $repo, int $number, Request $request): JsonResponse
    {
        $reviewId = trim((string) $request->query('review_id', ''));
        try {
            $progress = $reviewId !== ''
                ? $this->macqasClient->getReviewProgress($reviewId)
                : $this->macqasClient->getPullRequestProgress($owner, $repo, $number);

            return response()->json($progress);
        } catch (RequestException $e) {
            $status = $e->response?->status() ?? 502;

            return response()->json([
                'stage' => 'failed',
                'error' => $this->extractErrorMessage($e),
                'events' => [],
            ], $status === 404 ? 404 : 502);
        } catch (\Throwable $e) {
            return response()->json([
                'stage' => 'failed',
                'error' => $e->getMessage(),
                'events' => [],
            ], 502);
        }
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
        string $baseBranch,
        string $headBranch,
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
            'base_branch' => $baseBranch,
            'head_branch' => $headBranch,
            'html_url' => $htmlUrl,
            'head_sha' => $headSha,
            'audit' => $audit,
            'has_unaddressed_critical' => $hasUnaddressedCritical,
        ];
    }

    /**
     * Parse either a GitHub URL (https://github.com/owner/repo[.git][/]) or owner/repo shorthand.
     *
     * @return array{owner: string, repo: string, full_name: string}|null
     */
    public function parseGitHubRepoInput(string $rawInput): ?array
    {
        $trimmed = trim($rawInput);
        if ($trimmed === '') {
            return null;
        }

        if (preg_match('/^(?:https?:\/\/)?(?:www\.)?github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+?)(?:\.git)?\/?$/i', $trimmed, $m)) {
            $owner = $m[1];
            $repo = $m[2];
        } elseif (preg_match('/^([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+?)(?:\.git)?\/?$/', $trimmed, $m)) {
            $owner = $m[1];
            $repo = $m[2];
        } else {
            return null;
        }

        if (in_array($owner, ['.', '..'], true) || in_array($repo, ['.', '..'], true)) {
            return null;
        }

        return [
            'owner' => $owner,
            'repo' => $repo,
            'full_name' => "{$owner}/{$repo}",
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
