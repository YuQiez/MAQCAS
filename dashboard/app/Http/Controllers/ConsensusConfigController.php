<?php

namespace App\Http\Controllers;

use App\Services\MacqasClient;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\View\View;

class ConsensusConfigController extends Controller
{
    public function __construct(private readonly MacqasClient $client) {}

    /**
     * Screen 5: AI & Consensus Configuration (Project Leads only; no raw API keys per CR_06).
     */
    public function edit(Request $request): View
    {
        $apiError = null;
        try {
            $config = $this->client->getConsensusConfig();
        } catch (RequestException|\Throwable $e) {
            $apiError = 'Unable to fetch consensus configuration: '.$e->getMessage();
            $config = [
                'consensus_threshold' => 0.7,
                'similarity_threshold' => 0.8,
                'auto_post_threshold' => 0.8,
                'human_review_threshold' => 0.5,
                'max_debate_rounds' => 3,
                'agent_weights' => ['security' => 1.2, 'performance' => 1.0, 'clean_code' => 1.0],
                'agent_personas' => ['security' => '', 'performance' => '', 'clean_code' => ''],
                'llm_provider' => 'openai_compatible',
                'llm_model' => 'gpt-4o-mini',
                'llm_temperature' => 0.0,
                'llm_do_sample' => false,
                'llm_seed' => 42,
                'token_budget' => 100000,
                'max_concurrent_reviews' => 50,
                'llm_api_key_configured' => false,
                'github_token_configured' => false,
                'github_webhook_secret_configured' => false,
            ];
        }

        return view('config.consensus', [
            'user' => $request->session()->get('macqas_user'),
            'config' => $config,
            'apiError' => $apiError,
        ]);
    }

    public function update(Request $request): RedirectResponse
    {
        $validated = $request->validate([
            'consensus_threshold' => ['required', 'numeric', 'min:0', 'max:1'],
            'similarity_threshold' => ['required', 'numeric', 'min:0', 'max:1'],
            'auto_post_threshold' => ['required', 'numeric', 'min:0', 'max:1'],
            'human_review_threshold' => ['required', 'numeric', 'min:0', 'max:1', 'lt:auto_post_threshold'],
            'max_debate_rounds' => ['required', 'integer', 'min:1', 'max:3'],
            'llm_model' => ['required', 'string', 'min:1'],
            'llm_provider' => ['required', 'in:openai_compatible,ollama'],
            'weight_security' => ['required', 'numeric', 'gt:0', 'max:5'],
            'weight_performance' => ['required', 'numeric', 'gt:0', 'max:5'],
            'weight_clean_code' => ['required', 'numeric', 'gt:0', 'max:5'],
            'persona_security' => ['required', 'string', 'min:10'],
            'persona_performance' => ['required', 'string', 'min:10'],
            'persona_clean_code' => ['required', 'string', 'min:10'],
        ]);

        try {
            $this->client->updateConsensusConfig([
                'consensus_threshold' => (float) $validated['consensus_threshold'],
                'similarity_threshold' => (float) $validated['similarity_threshold'],
                'auto_post_threshold' => (float) $validated['auto_post_threshold'],
                'human_review_threshold' => (float) $validated['human_review_threshold'],
                'max_debate_rounds' => (int) $validated['max_debate_rounds'],
                'llm_model' => $validated['llm_model'],
                'llm_provider' => $validated['llm_provider'],
                'agent_weights' => [
                    'security' => (float) $validated['weight_security'],
                    'performance' => (float) $validated['weight_performance'],
                    'clean_code' => (float) $validated['weight_clean_code'],
                ],
                'agent_personas' => [
                    'security' => $validated['persona_security'],
                    'performance' => $validated['persona_performance'],
                    'clean_code' => $validated['persona_clean_code'],
                ],
            ]);
        } catch (RequestException $e) {
            return redirect()
                ->route('config.consensus')
                ->withErrors(['api' => 'Core API rejected configuration update: '.$e->getMessage()]);
        }

        return redirect()
            ->route('config.consensus')
            ->with('status', 'AI & Consensus configuration updated successfully (temperature remains locked at 0.0).');
    }
}
