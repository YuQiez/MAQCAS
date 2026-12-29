<?php

namespace App\Http\Controllers;

use App\Services\MacqasClient;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\Request;
use Illuminate\View\View;

class ObservabilityController extends Controller
{
    public function __construct(private readonly MacqasClient $client) {}

    /**
     * Screen 4 (Branch B): System Observability Details (Project Leads only).
     */
    public function index(Request $request): View
    {
        $apiError = null;
        try {
            $metrics = $this->client->getObservability();
        } catch (RequestException|\Throwable $e) {
            $apiError = 'Unable to load observability metrics: '.$e->getMessage();
            $metrics = [
                'total_reviews' => 0,
                'prs_analyzed_today' => 0,
                'median_latency_seconds' => 0.0,
                'latency_sla_seconds' => 120.0,
                'latency_within_sla' => true,
                'p95_latency_seconds' => 0.0,
                'p95_latency_sla_seconds' => 300.0,
                'p95_latency_within_sla' => true,
                'avg_tokens_used' => 0.0,
                'max_tokens_used' => 0,
                'token_budget_limit' => 100000,
                'token_utilization_pct' => 0.0,
                'active_concurrent_reviews' => 0,
                'max_concurrent_reviews' => 50,
                'total_auto_posted' => 0,
                'total_human_review' => 0,
                'total_discarded' => 0,
                'total_meta_arbitrations' => 0,
                'agent_agreement_matrix' => [],
                'cohens_kappa' => 0.0,
                'cohens_kappa_target' => 0.6,
            ];
        }

        return view('observability.index', [
            'user' => $request->session()->get('macqas_user'),
            'metrics' => $metrics,
            'apiError' => $apiError,
        ]);
    }
}
