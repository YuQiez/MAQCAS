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
 * - Never sends or persists raw PR source code, unified diffs, or raw LLM/GitHub secrets.
 */
class MacqasClient
{
    public function __construct(
        private readonly string $baseUrl,
        private readonly string $bearerToken,
        private readonly int $timeoutSeconds = 15,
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
     * GET /api/v1/dashboard/hub
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getDashboardHub(): array
    {
        return $this->http()
            ->get('/api/v1/dashboard/hub')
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
     * GET /api/v1/observability
     *
     * @return array<string, mixed>
     * @throws RequestException
     */
    public function getObservability(): array
    {
        return $this->http()
            ->get('/api/v1/observability')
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
