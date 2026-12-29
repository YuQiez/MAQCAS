@extends('layouts.app')

@section('title', 'Sign In')

@section('content')
<section class="card" style="max-width:600px;margin:2.5rem auto;">
    <h1>MACQAS: Multi-Agent Code Quality Assurance System</h1>
    <p style="color:var(--muted)">
        Sign in via GitHub OAuth to inspect sanitized PR consensus audit trails, live webhook traffic,
        and (for Project Leads) system observability and consensus configuration.
    </p>

    <div class="alert alert-warn">
        <strong>Augmentative Quality-Gate Disclaimer:</strong>
        MACQAS is an augmentative static review assistant powered by deterministic multi-agent consensus
        (<code>temperature = 0</code>). It accelerates pull request triage and surfaces semantic defects,
        but it does <strong>not</strong> replace formal security audits, runtime testing, or human reviewer sign-off.
        Raw PR source code and unified diffs are never persisted in this dashboard (<code>CR_09</code>).
    </div>

    <p style="font-size:0.85rem;color:var(--muted)">
        OAuth Client ID: <code>{{ $oauthClientId }}</code> (GitHub OAuth Stub)
    </p>

    <div style="display:flex;gap:0.75rem;flex-wrap:wrap;margin-top:1rem;">
        <a class="btn" href="{{ route('auth.github', ['role' => 'project_lead']) }}">
            Sign In with GitHub (Project Lead)
        </a>
        <a class="btn btn-secondary" href="{{ route('auth.github', ['role' => 'developer']) }}">
            Sign In with GitHub (Developer)
        </a>
    </div>
</section>
@endsection
