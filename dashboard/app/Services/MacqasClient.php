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
     * GET /api/v1/repos (?repo=owner/repo)
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listRepositories(?string $repo = null): array
    {
        $query = $repo ? ['repo' => $repo] : [];
        $repos = $this->http()
            ->get('/api/v1/repos', $query)
            ->throw()
            ->json();

        return is_array($repos) ? $repos : [];
    }

    /**
     * GET /api/v1/repos/{owner}/{repo} (?branch=<name>)
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getRepository(string $owner, string $repo, ?string $branch = null): array
    {
        $query = ($branch !== null && $branch !== '' && $branch !== 'all') ? ['branch' => $branch] : [];

        return $this->http()
            ->get('/api/v1/repos/'.urlencode($owner).'/'.urlencode($repo), $query)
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
        string $branch = 'main',
        ?string $githubAccessToken = null,
        string $accessMode = 'writable',
        bool $isExternal = false,
    ): array {
        $payload = [
            'repo_full_name' => $repoFullName,
            'branch' => $branch,
            'default_branch' => $branch,
            'access_mode' => $accessMode,
            'is_external' => $isExternal,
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
     * DELETE /api/v1/repos/{owner}/{repo} (?branch=<name>)
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function deleteRepository(string $owner, string $repo, ?string $branch = null): array
    {
        $query = ($branch !== null && $branch !== '') ? ['branch' => $branch] : [];

        return $this->http()
            ->delete('/api/v1/repos/'.urlencode($owner).'/'.urlencode($repo), $query)
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/repos/{owner}/{repo}/prs/{prNumber}/review (async 202)
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function triggerPullRequestReview(
        string $owner,
        string $repo,
        int $prNumber,
        ?string $githubAccessToken = null,
        ?string $branch = null,
        ?bool $publishToGithub = null,
    ): array {
        $payload = [];
        if ($githubAccessToken !== null && trim($githubAccessToken) !== '') {
            $payload['github_access_token'] = $githubAccessToken;
        }
        if ($branch !== null && $branch !== '' && $branch !== 'all') {
            $payload['branch'] = $branch;
        }
        if ($publishToGithub !== null) {
            $payload['publish_to_github'] = $publishToGithub;
        }

        return $this->http()
            ->post(
                '/api/v1/repos/'.urlencode($owner).'/'.urlencode($repo).'/prs/'.$prNumber.'/review',
                $payload,
            )
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/reviews/{reviewId}/progress
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getReviewProgress(string $reviewId): array
    {
        return $this->http()
            ->get('/api/v1/reviews/'.urlencode($reviewId).'/progress')
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/repos/{owner}/{repo}/prs/{prNumber}/progress
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getPullRequestProgress(string $owner, string $repo, int $prNumber): array
    {
        return $this->http()
            ->get('/api/v1/repos/'.urlencode($owner).'/'.urlencode($repo).'/prs/'.$prNumber.'/progress')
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

    /**
     * GET /api/v1/benchmarks/datasets
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listBenchmarkDatasets(): array
    {
        $res = $this->http()
            ->get('/api/v1/benchmarks/datasets')
            ->throw()
            ->json();

        return is_array($res) ? $res : [];
    }

    /**
     * GET /api/v1/benchmarks
     *
     * @return array<int, array<string, mixed>>
     * @throws RequestException
     */
    public function listBenchmarks(int $limit = 30): array
    {
        $res = $this->http()
            ->get('/api/v1/benchmarks', ['limit' => $limit])
            ->throw()
            ->json();

        return is_array($res) ? $res : [];
    }

    /**
     * POST /api/v1/benchmarks/run (Public Repo Mode — strictly read-only)
     *
     * @param  array<int, int>  $prNumbers
     * @param  array<int, string>  $systems
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function runPublicRepoBenchmark(
        string $repoFullName,
        string $branch,
        array $prNumbers,
        array $systems,
        ?string $githubAccessToken = null,
    ): array {
        $payload = [
            'repo_full_name' => $repoFullName,
            'branch' => $branch,
            'pr_numbers' => array_values(array_map('intval', $prNumbers)),
            'systems' => array_values($systems),
        ];
        if ($githubAccessToken !== null && trim($githubAccessToken) !== '') {
            $payload['github_access_token'] = $githubAccessToken;
        }

        return $this->http()
            ->post('/api/v1/benchmarks/run', $payload)
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/benchmarks/run-dataset (Labeled Dataset Mode)
     *
     * @param  array<int, string>  $systems
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function runDatasetBenchmark(
        ?string $datasetId,
        ?string $datasetName,
        ?string $uploadedJson,
        int $maxSamples,
        array $systems,
    ): array {
        $payload = [
            'max_samples' => $maxSamples,
            'systems' => array_values($systems),
        ];
        if ($datasetId !== null && trim($datasetId) !== '') {
            $payload['dataset_id'] = trim($datasetId);
        }
        if ($datasetName !== null && trim($datasetName) !== '') {
            $payload['dataset_name'] = trim($datasetName);
        }
        if ($uploadedJson !== null && trim($uploadedJson) !== '') {
            $payload['uploaded_json'] = $uploadedJson;
        }

        return $this->http()
            ->post('/api/v1/benchmarks/run-dataset', $payload)
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/benchmarks/{runId}
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getBenchmark(string $runId): array
    {
        return $this->http()
            ->get('/api/v1/benchmarks/'.urlencode($runId))
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/benchmarks/{runId}/progress
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getBenchmarkProgress(string $runId): array
    {
        return $this->http()
            ->get('/api/v1/benchmarks/'.urlencode($runId).'/progress')
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/benchmarks/{runId}/pause
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function pauseBenchmark(string $runId): array
    {
        return $this->http()
            ->post('/api/v1/benchmarks/'.urlencode($runId).'/pause')
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/benchmarks/{runId}/resume
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function resumeBenchmark(string $runId): array
    {
        return $this->http()
            ->post('/api/v1/benchmarks/'.urlencode($runId).'/resume')
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/benchmarks/{runId}/stop
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function stopBenchmark(string $runId): array
    {
        return $this->http()
            ->post('/api/v1/benchmarks/'.urlencode($runId).'/stop')
            ->throw()
            ->json();
    }

    /**
     * POST /api/v1/benchmarks/{runId}/findings/{findingId}/audit
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function auditBenchmarkFinding(string $runId, string $findingId, string $label): array
    {
        return $this->http()
            ->post(
                '/api/v1/benchmarks/'.urlencode($runId).'/findings/'.urlencode($findingId).'/audit',
                ['label' => $label],
            )
            ->throw()
            ->json();
    }

    /**
     * GET /api/v1/benchmarks/{runId}/export?format=csv|markdown
     *
     * @throws RequestException
     */
    public function exportBenchmark(string $runId, string $format = 'csv'): string
    {
        return (string) Http::baseUrl(rtrim($this->baseUrl, '/'))
            ->withToken($this->bearerToken)
            ->timeout($this->timeoutSeconds)
            ->get('/api/v1/benchmarks/'.urlencode($runId).'/export', ['format' => $format])
            ->throw()
            ->body();
    }
}
