@extends('layouts.app')

@section('title', 'AI & Consensus Configuration')

@section('content')
<h1>AI &amp; Consensus Configuration (Project Lead)</h1>

@if($errors->any())
    <div class="alert alert-danger">
        <strong>Validation Error:</strong>
        <ul style="margin:0.4rem 0 0;padding-left:1.25rem">
            @foreach($errors->all() as $error)
                <li>{{ $error }}</li>
            @endforeach
        </ul>
    </div>
@endif

<section class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem;margin-bottom:1rem;">
        <div>
            <span class="badge badge-ok">Deterministic Inference Locked: Temperature = 0.0 (CR_03)</span>
            <span class="badge badge-info">Sampling Disabled | Seed = {{ $config['llm_seed'] ?? 42 }}</span>
            <span class="badge badge-info">Token Cap (CR_07): {{ number_format((int) ($config['token_budget'] ?? 100000)) }}</span>
        </div>
        <div style="font-size:0.85rem;color:var(--muted)">
            Secrets Managed via Environment Only (<code>CR_06</code>):
            LLM Key: <code>{{ !empty($config['llm_api_key_configured']) ? 'configured' : 'unset' }}</code> |
            GitHub Token: <code>{{ !empty($config['github_token_configured']) ? 'configured' : 'unset' }}</code>
        </div>
    </div>

    <form method="POST" action="{{ route('config.consensus.update') }}">
        @csrf
        @method('PUT')

        <h2>Model &amp; Provider Selection</h2>
        <div class="grid">
            <label>LLM Provider
                <select name="llm_provider">
                    <option value="openai_compatible" {{ ($config['llm_provider'] ?? '') === 'openai_compatible' ? 'selected' : '' }}>
                        openai_compatible (Commercial Cloud / Ollama /v1)
                    </option>
                    <option value="ollama" {{ ($config['llm_provider'] ?? '') === 'ollama' ? 'selected' : '' }}>
                        ollama (Native Local /api/chat)
                    </option>
                </select>
            </label>
            <label>Model Identifier
                <input type="text" name="llm_model" value="{{ old('llm_model', $config['llm_model'] ?? 'gpt-4o-mini') }}" required />
            </label>
            <label>Temperature (Locked by CR_03)
                <input type="text" value="0.0 (Greedy Decoding Enforced)" disabled />
            </label>
        </div>

        <h2>Consensus &amp; Arbitration Thresholds</h2>
        <div class="grid">
            <label>Weighted Voting Acceptance Threshold (default 0.7)
                <input type="number" step="0.05" min="0" max="1" name="consensus_threshold"
                       value="{{ old('consensus_threshold', $config['consensus_threshold'] ?? 0.7) }}" required />
            </label>
            <label>Claim Clustering Similarity Threshold (default 0.8)
                <input type="number" step="0.05" min="0" max="1" name="similarity_threshold"
                       value="{{ old('similarity_threshold', $config['similarity_threshold'] ?? 0.8) }}" required />
            </label>
            <label>Auto-Post Inline Cutoff (default 0.8)
                <input type="number" step="0.05" min="0" max="1" name="auto_post_threshold"
                       value="{{ old('auto_post_threshold', $config['auto_post_threshold'] ?? 0.8) }}" required />
            </label>
            <label>Human Review Cutoff (default 0.5)
                <input type="number" step="0.05" min="0" max="1" name="human_review_threshold"
                       value="{{ old('human_review_threshold', $config['human_review_threshold'] ?? 0.5) }}" required />
            </label>
            <label>Max Debate Rounds (1–3, CR_07 protected)
                <input type="number" step="1" min="1" max="3" name="max_debate_rounds"
                       value="{{ old('max_debate_rounds', $config['max_debate_rounds'] ?? 3) }}" required />
            </label>
            <label>Security Agent Weight
                <input type="number" step="0.1" min="0.1" max="5" name="weight_security"
                       value="{{ old('weight_security', $config['agent_weights']['security'] ?? 1.2) }}" required />
            </label>
            <label>Performance Agent Weight
                <input type="number" step="0.1" min="0.1" max="5" name="weight_performance"
                       value="{{ old('weight_performance', $config['agent_weights']['performance'] ?? 1.0) }}" required />
            </label>
            <label>Clean Code Agent Weight
                <input type="number" step="0.1" min="0.1" max="5" name="weight_clean_code"
                       value="{{ old('weight_clean_code', $config['agent_weights']['clean_code'] ?? 1.0) }}" required />
            </label>
        </div>

        <h2>Agent Persona Prompt Tuning</h2>
        <label>Security Agent Persona (OWASP Top 10 / CWE)
            <textarea name="persona_security" required>{{ old('persona_security', $config['agent_personas']['security'] ?? '') }}</textarea>
        </label>
        <label>Performance Agent Persona (Complexity / Blocking I/O / Concurrency)
            <textarea name="persona_performance" required>{{ old('persona_performance', $config['agent_personas']['performance'] ?? '') }}</textarea>
        </label>
        <label>Clean Code Agent Persona (PEP 8 / Modularity / Maintainability)
            <textarea name="persona_clean_code" required>{{ old('persona_clean_code', $config['agent_personas']['clean_code'] ?? '') }}</textarea>
        </label>

        <button type="submit" class="btn">Save AI &amp; Consensus Configuration</button>
    </form>
</section>
@endsection
