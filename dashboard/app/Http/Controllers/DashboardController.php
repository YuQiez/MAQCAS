<?php

namespace App\Http\Controllers;

use App\Services\MacqasClient;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\Request;
use Illuminate\View\View;

class DashboardController extends Controller
{
    public function __construct(private readonly MacqasClient $client) {}

    /**
     * Screen 2: Main Dashboard Hub (Developers & Project Leads).
     */
    public function hub(Request $request): View
    {
        $apiError = null;
        try {
            $hub = $this->client->getDashboardHub();
        } catch (RequestException|\Throwable $e) {
            $apiError = 'Unable to reach MACQAS Core Review API: '.$e->getMessage();
            $hub = [
                'webhook_listener' => ['status' => 'unreachable', 'events_received' => 0, 'last_event_at' => null],
                'concurrency' => ['active' => 0, 'max' => 50],
                'latency' => [
                    'median_seconds' => 0.0,
                    'median_sla_seconds' => 120.0,
                    'median_within_sla' => true,
                    'p95_seconds' => 0.0,
                    'p95_sla_seconds' => 300.0,
                    'p95_within_sla' => true,
                ],
                'prs_analyzed_today' => 0,
                'total_reviews' => 0,
                'webhook_feed' => [],
                'recent_prs' => [],
            ];
        }

        return view('dashboard.hub', [
            'user' => $request->session()->get('macqas_user'),
            'hub' => $hub,
            'apiError' => $apiError,
        ]);
    }
}
