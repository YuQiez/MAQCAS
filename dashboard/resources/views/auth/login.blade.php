@extends('layouts.app')

@section('title', 'Sign In')

@section('content')
<section class="card" style="max-width:640px;margin:2.5rem auto;">
    <h1>MACQAS: Multi-Agent Code Quality Assurance System</h1>
    <p style="color:var(--muted)">
        Sign in with your GitHub account to select repositories, initialize sanitized Python stack context,
        inspect multi-agent consensus debates, and manage Pull Requests directly from the MACQAS Action Center.
    </p>

    <div class="alert alert-warn">
        <strong>Augmentative Quality-Gate Disclaimer (CR_05):</strong>
        MACQAS is an augmentative static review assistant powered by deterministic multi-agent consensus
        (<code>temperature = 0</code>, <code>CR_03</code>). It accelerates pull request triage and surfaces semantic defects,
        but it does <strong>not</strong> replace formal security audits, runtime testing, or human reviewer sign-off.
        Raw PR source code and unified diffs are never persisted (<code>CR_09</code>), and backend LLM keys are never exposed in this UI (<code>CR_06</code>).
    </div>

    <div class="flex-row" style="margin-top:1.1rem;">
        @if(!empty($hasRealOAuth))
            <a class="btn" href="{{ route('auth.github', ['role' => 'project_lead']) }}">
                Sign In with GitHub (Project Lead)
            </a>
            <a class="btn btn-secondary" href="{{ route('auth.github', ['role' => 'developer']) }}">
                Sign In with GitHub (Developer)
            </a>
        @else
            <a class="btn" href="{{ route('auth.github', ['role' => 'project_lead', 'stub' => 1]) }}">
                Sign In with GitHub (Project Lead — Local Stub)
            </a>
            <a class="btn btn-secondary" href="{{ route('auth.github', ['role' => 'developer', 'stub' => 1]) }}">
                Sign In with GitHub (Developer — Local Stub)
            </a>
        @endif
    </div>

    <p style="font-size:0.84rem;color:var(--muted);margin-top:1rem">
        OAuth Mode:
        @if(!empty($hasRealOAuth))
            <span class="badge badge-ok">Live GitHub OAuth (scopes: read:user repo)</span>
            <code>{{ $oauthClientId }}</code>
        @else
            <span class="badge badge-warn">Local Development Stub</span>
            Set <code>GITHUB_CLIENT_ID</code> and <code>GITHUB_CLIENT_SECRET</code> in <code>dashboard/.env</code> to enable live GitHub OAuth.
        @endif
    </p>
</section>
@endsection
