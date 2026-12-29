<?php

namespace App\Services;

use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\RequestException;
use Illuminate\Support\Facades\Http;

/**
 * Exclusive HTTP client bridging the decoupled Laravel Dashboard to the Python/FastAPI
 * internal REST API (/api/v1/*) via Bearer token authentication.
 *
 * Privacy boundary (CR_06 / CR_09):
 * - Never sends or persists raw PR source code, unified diffs, or raw LLM secrets.
 */
class MacqasClient
{
    public function __construct(
        private readonly string $baseUrl,
        private readonly string $bearerToken,
        private readonly int $timeoutSeconds = 30,
    ) {}

    private function http(): PendingRequest
    {
        return Http::baseUrl(rtrim($this->baseUrl, '/'))
            ->withToken($this->bearerToken)
            ->acceptJson()
            ->asJson()
            ->timeout($this->timeoutSeconds);
    }

    /**
     * GET /api/v1/dashboard/hub (?repo=owner/repo)
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getDashboardHub(?string $repo = null): array
    {
        $query = $repo ? ['repo' => $repo] : [];

        return $this->http()
            ->get('/api/v1/dashboard/hub', $query)
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/repos
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listRepositories(): array
    {
        $repos = $this->http()
            ->get('/api/v1/repos')
            ->throw()
            ->json();

        return is_array($repos) ? $repos : [];
    }

    /**
     * GET /api/v1/repos/{owner}/{repo}
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getRepository(string $owner, string $repo): array
    {
        return $this->http()
            ->get('/api/v1/repos/'.urlencode($owner).'/'.urlencode($repo))
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/repos/initialize
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function initializeRepository(
        string $repoFullName,
        string $defaultBranch = 'main',
        ?string $githubAccessToken = null,
    ): array {
        $payload = [
            'repo_full_name' => $repoFullName,
            'default_branch' => $defaultBranch,
        ];
        if ($githubAccessToken !== null && trim($githubAccessToken) !== '') {
            $payload['github_access_token'] = $githubAccessToken;
        }

        return $this->http()
            ->post('/api/v1/repos/initialize', $payload)
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/repos/{owner}/{repo}/prs/{prNumber}/review
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function triggerPullRequestReview(
        string $owner,
        string $repo,
        int $prNumber,
        ?string $githubAccessToken = null,
    ): array {
        $payload = [];
        if ($githubAccessToken !== null && trim($githubAccessToken) !== '') {
            $payload['github_access_token'] = $githubAccessToken;
        }

        return $this->http()
            ->timeout(max($this->timeoutSeconds, 180))
            ->post(
                '/api/v1/repos/'.urlencode($owner).'/'.urlencode($repo).'/prs/'.$prNumber.'/review',
                $payload,
            )
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/reviews/{reviewId}/audit
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getReviewAudit(string $reviewId): array
    {
        return $this->http()
            ->get('/api/v1/reviews/'.urlencode($reviewId).'/audit')
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/reviews/{reviewId}/findings/{findingId}/post
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function approveAndPostFinding(
        string $reviewId,
        string $findingId,
        ?string $githubAccessToken = null,
        string $note = '',
    ): array {
        $payload = ['note' => $note];
        if ($githubAccessToken !== null && trim($githubAccessToken) !== '') {
            $payload['github_access_token'] = $githubAccessToken;
        }

        return $this->http()
            ->post(
                '/api/v1/reviews/'.urlencode($reviewId).'/findings/'.urlencode($findingId).'/post',
                $payload,
            )
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/reviews/{reviewId}/findings/{findingId}/dismiss
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function dismissFinding(
        string $reviewId,
        string $findingId,
        string $reason = 'Dismissed by human reviewer.',
    ): array {
        return $this->http()
            ->post(
                '/api/v1/reviews/'.urlencode($reviewId).'/findings/'.urlencode($findingId).'/dismiss',
                ['reason' => $reason],
            )
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/observability (?repo=owner/repo)
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getObservability(?string $repo = null): array
    {
        $query = $repo ? ['repo' => $repo] : [];

        return $this->http()
            ->get('/api/v1/observability', $query)
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/config/consensus
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getConsensusConfig(): array
    {
        return $this->http()
            ->get('/api/v1/config/consensus')
            ->throw()
            ->json();
    }

    /**
     * PUT /api/v1/config/consensus
     *
     * Strips any disallowed secret keys defensively before forwarding (CR_06).
     *
     * @param  array<string, mixed>  $payload
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function updateConsensusConfig(array $payload): array
    {
        $allowedKeys = [
            'consensus_threshold',
            'similarity_threshold',
            'auto_post_threshold',
            'human_review_threshold',
            'max_debate_rounds',
            'agent_weights',
            'agent_personas',
            'llm_model',
            'llm_provider',
        ];
        $sanitized = array_intersect_key($payload, array_flip($allowedKeys));

        return $this->http()
            ->put('/api/v1/config/consensus', $sanitized)
            ->throw()
            ->json();
    }
}
