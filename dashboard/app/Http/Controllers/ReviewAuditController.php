<?php

namespace App\Http\Controllers;

use App\Services\MacqasClient;
use App\Support\ReviewTextPresenter;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\Request;
use Illuminate\View\View;

class ReviewAuditController extends Controller
{
    public function __construct(private readonly MacqasClient $client) {}

    /**
     * Screen 3 (Branch A): Sanitized PR Audit Trail (Developers & Project Leads).
     * Never receives or displays raw PR source code or diffs (CR_09).
     */
    public function show(string $reviewId, Request $request): View
    {
        try {
            $audit = $this->client->getReviewAudit($reviewId);
        } catch (RequestException $e) {
            if ($e->response && $e->response->status() === 404) {
                abort(404, 'Review audit record not found.');
            }
            abort(502, 'Failed to fetch PR audit trail from MACQAS Core API.');
        }

        $audit = ReviewTextPresenter::normalizeAudit($audit);

        $arbitratedDecisions = array_values(array_filter(
            $audit['decisions'] ?? [],
            static fn (array $decision): bool => ! empty($decision['arbitration'])
        ));

        return view('reviews.audit', [
            'user' => $request->session()->get('macqas_user'),
            'audit' => $audit,
            'arbitratedDecisions' => $arbitratedDecisions,
        ]);
    }
}
