@extends('layouts.app')

@section('title', 'AI & Consensus Config')

@section('content')
<div class="row between" style="margin-bottom:0.85rem">
    <div>
        <h1>AI &amp; Consensus Configuration</h1>
        <p class="muted" style="margin:0;font-size:13px">
            Project Lead settings for model selection, persona prompts, and consensus thresholds. Raw API keys are never exposed (<code>CR_06</code>).
        </p>
    </div>
    <div class="row">
        <span class="pill pill-ok">Temperature = 0.0 (CR_03)</span>
        <span class="pill mono">Seed {{ $config['llm_seed'] ?? 42 }}</span>
        <span class="pill mono">Cap {{ number_format((int) ($config['token_budget'] ?? 100000)) }}</span>
    </div>
</div>

<section class="surface">
    <form method="POST" action="{{ route('config.consensus.update') }}">
        @csrf
        @method('PUT')

        <h2>Model &amp; Provider</h2>
        <div class="grid-3">
            <label>LLM Provider
                <select name="llm_provider">
                    <option value="openai_compatible" {{ ($config['llm_provider'] ?? '') === 'openai_compatible' ? 'selected' : '' }}>openai_compatible</option>
                    <option value="ollama" {{ ($config['llm_provider'] ?? '') === 'ollama' ? 'selected' : '' }}>ollama</option>
                </select>
            </label>
            <label>Model Identifier
                <input type="text" name="llm_model" value="{{ old('llm_model', $config['llm_model'] ?? 'gpt-4o-mini') }}" required />
            </label>
            <label>Temperature (Locked)
                <input type="text" value="0.0 (Greedy Decoding)" disabled />
            </label>
        </div>

        <h2 style="margin-top:0.75rem">Consensus &amp; Arbitration Thresholds</h2>
        <div class="grid-3">
            <label>Weighted Voting Threshold (0.7)
                <input type="number" step="0.05" min="0" max="1" name="consensus_threshold" value="{{ old('consensus_threshold', $config['consensus_threshold'] ?? 0.7) }}" required />
            </label>
            <label>Similarity Clustering Threshold (0.8)
                <input type="number" step="0.05" min="0" max="1" name="similarity_threshold" value="{{ old('similarity_threshold', $config['similarity_threshold'] ?? 0.8) }}" required />
            </label>
            <label>Auto-Post Cutoff (0.8)
                <input type="number" step="0.05" min="0" max="1" name="auto_post_threshold" value="{{ old('auto_post_threshold', $config['auto_post_threshold'] ?? 0.8) }}" required />
            </label>
            <label>Human Review Cutoff (0.5)
                <input type="number" step="0.05" min="0" max="1" name="human_review_threshold" value="{{ old('human_review_threshold', $config['human_review_threshold'] ?? 0.5) }}" required />
            </label>
            <label>Max Debate Rounds (1–3)
                <input type="number" step="1" min="1" max="3" name="max_debate_rounds" value="{{ old('max_debate_rounds', $config['max_debate_rounds'] ?? 3) }}" required />
            </label>
            <label>Security Weight
                <input type="number" step="0.1" min="0.1" max="5" name="weight_security" value="{{ old('weight_security', $config['agent_weights']['security'] ?? 1.2) }}" required />
            </label>
            <label>Performance Weight
                <input type="number" step="0.1" min="0.1" max="5" name="weight_performance" value="{{ old('weight_performance', $config['agent_weights']['performance'] ?? 1.0) }}" required />
            </label>
            <label>Clean Code Weight
                <input type="number" step="0.1" min="0.1" max="5" name="weight_clean_code" value="{{ old('weight_clean_code', $config['agent_weights']['clean_code'] ?? 1.0) }}" required />
            </label>
        </div>

        <h2 style="margin-top:0.75rem">Agent Persona Prompts</h2>
        <label>Security Agent Persona
            <textarea name="persona_security" required>{{ old('persona_security', $config['agent_personas']['security'] ?? '') }}</textarea>
        </label>
        <label>Performance Agent Persona
            <textarea name="persona_performance" required>{{ old('persona_performance', $config['agent_personas']['performance'] ?? '') }}</textarea>
        </label>
        <label>Clean Code Agent Persona
            <textarea name="persona_clean_code" required>{{ old('persona_clean_code', $config['agent_personas']['clean_code'] ?? '') }}</textarea>
        </label>

        <div class="row between" style="margin-top:0.75rem;padding-top:0.75rem;border-top:1px solid var(--border)">
            <span class="muted" style="font-size:12px">
                Env credentials (<code>CR_06</code>):
                LLM Key <code>{{ !empty($config['llm_api_key_configured']) ? 'set' : 'unset' }}</code> ·
                GitHub Token <code>{{ !empty($config['github_token_configured']) ? 'set' : 'unset' }}</code>
            </span>
            <button type="submit" class="btn btn-primary">Save Configuration</button>
        </div>
    </form>
</section>
@endsection
