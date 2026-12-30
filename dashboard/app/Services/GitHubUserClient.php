<?php

namespace App\Services;

use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\RequestException;
use Illuminate\Support\Facades\Http;

/**
 * GitHub REST API client authenticated with the signed-in user's encrypted-session
 * GitHub OAuth token for repository discovery and human-initiated PR actions (CR_02 / CR_05).
 */
class GitHubUserClient
{
    public function __construct(
        private readonly string $apiBaseUrl = 'https://api.github.com',
        private readonly int $timeoutSeconds = 30,
    ) {}

    private function http(string $accessToken): PendingRequest
    {
        return Http::baseUrl(rtrim($this->apiBaseUrl, '/'))
            ->withToken($accessToken)
            ->withHeaders([
                'Accept' => 'application/vnd.github+json',
                'X-GitHub-Api-Version' => '2022-11-28',
                'User-Agent' => 'MACQAS-Dashboard/1.0',
            ])
            ->asJson()
            ->timeout($this->timeoutSeconds);
    }

    /**
     * Fetch authenticated user's GitHub profile (`login`, `avatar_url`).
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getAuthenticatedUser(string $accessToken): array
    {
        return $this->http($accessToken)
            ->get('/user')
            ->throw()
            ->json();
    }

    /**
     * List repositories the user has PR access to.
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listUserRepositories(string $accessToken): array
    {
        $repos = $this->http($accessToken)
            ->get('/user/repos', [
                'affiliation' => 'owner,collaborator,organization_member',
                'sort' => 'updated',
                'per_page' => 100,
            ])
            ->throw()
            ->json();

        return is_array($repos) ? $repos : [];
    }

    /**
     * Fetch repository metadata (e.g., default_branch) via GitHub REST API.
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getRepository(string $accessToken, string $owner, string $repo): array
    {
        $data = $this->http($accessToken)
            ->get("/repos/{$owner}/{$repo}")
            ->throw()
            ->json();

        return is_array($data) ? $data : [];
    }

    /**
     * List repository branches via GitHub REST API.
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listBranches(string $accessToken, string $owner, string $repo): array
    {
        $branches = $this->http($accessToken)
            ->get("/repos/{$owner}/{$repo}/branches", [
                'per_page' => 100,
            ])
            ->throw()
            ->json();

        return is_array($branches) ? $branches : [];
    }

    /**
     * Fetch recent Pull Requests (open, closed, merged) optionally filtered by target base branch.
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listPullRequests(
        string $accessToken,
        string $owner,
        string $repo,
        ?string $baseBranch = null,
    ): array {
        $params = [
            'state' => 'all',
            'per_page' => 20,
        ];
        if ($baseBranch !== null && $baseBranch !== '' && $baseBranch !== 'all') {
            $params['base'] = $baseBranch;
        }

        $prs = $this->http($accessToken)
            ->get("/repos/{$owner}/{$repo}/pulls", $params)
            ->throw()
            ->json();

        return is_array($prs) ? $prs : [];
    }

    /**
     * Post a human-initiated comment on a Pull Request.
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function postIssueComment(
        string $accessToken,
        string $owner,
        string $repo,
        int $prNumber,
        string $body,
    ): array {
        return $this->http($accessToken)
            ->post("/repos/{$owner}/{$repo}/issues/{$prNumber}/comments", [
                'body' => $body,
            ])
            ->throw()
            ->json();
    }

    /**
     * Submit a human GitHub Pull Request review (APPROVE or REQUEST_CHANGES).
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function submitPullRequestReview(
        string $accessToken,
        string $owner,
        string $repo,
        int $prNumber,
        string $event,
        string $body = '',
    ): array {
        $payload = ['event' => $event];
        if (trim($body) !== '') {
            $payload['body'] = trim($body);
        }

        return $this->http($accessToken)
            ->post("/repos/{$owner}/{$repo}/pulls/{$prNumber}/reviews", $payload)
            ->throw()
            ->json();
    }

    /**
     * Merge a Pull Request using the selected GitHub merge method (merge|squash|rebase).
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function mergePullRequest(
        string $accessToken,
        string $owner,
        string $repo,
        int $prNumber,
        string $mergeMethod = 'merge',
        ?string $commitTitle = null,
    ): array {
        $payload = ['merge_method' => $mergeMethod];
        if ($commitTitle !== null && trim($commitTitle) !== '') {
            $payload['commit_title'] = trim($commitTitle);
        }

        return $this->http($accessToken)
            ->put("/repos/{$owner}/{$repo}/pulls/{$prNumber}/merge", $payload)
            ->throw()
            ->json();
    }

    /**
     * Close or reopen a Pull Request via GitHub REST API.
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function updatePullRequestState(
        string $accessToken,
        string $owner,
        string $repo,
        int $prNumber,
        string $state,
    ): array {
        return $this->http($accessToken)
            ->patch("/repos/{$owner}/{$repo}/pulls/{$prNumber}", [
                'state' => $state,
            ])
            ->throw()
            ->json();
    }
}
