@extends('layouts.app')

@section('title', 'Sign In')

@section('content')
<section class="surface" style="max-width:520px;margin:3.5rem auto;">
    <h1>Sign in to MACQAS</h1>
    <p class="muted">
        Multi-Agent Code Quality Assurance System for GitHub Pull Requests.
        Select repositories, switch branches, and inspect deterministic multi-agent consensus debates.
    </p>

    <div class="alert alert-warn" style="margin:1rem 0;font-size:12.5px">
        <strong>Augmentative Quality-Gate Disclaimer (CR_05):</strong>
        MACQAS augments human code review using deterministic multi-agent consensus (<code>temperature = 0</code>, <code>CR_03</code>).
        It does not replace formal security audits or human sign-off. Raw PR source code and unified diffs are never persisted (<code>CR_09</code>).
    </div>

    <div class="row" style="margin-top:1rem">
        @if(!empty($hasRealOAuth))
            <a class="btn btn-primary" href="{{ route('auth.github', ['role' => 'project_lead']) }}">
                Sign In with GitHub (Project Lead)
            </a>
            <a class="btn" href="{{ route('auth.github', ['role' => 'developer']) }}">
                Sign In with GitHub (Developer)
            </a>
        @else
            <a class="btn btn-primary" href="{{ route('auth.github', ['role' => 'project_lead', 'stub' => 1]) }}">
                Sign In with GitHub (Project Lead · Local Stub)
            </a>
            <a class="btn" href="{{ route('auth.github', ['role' => 'developer', 'stub' => 1]) }}">
                Sign In with GitHub (Developer · Local Stub)
            </a>
        @endif
    </div>

    <div class="muted" style="font-size:12px;margin-top:1rem;padding-top:0.75rem;border-top:1px solid var(--border)">
        @if(!empty($hasRealOAuth))
            <span class="dot dot-ok"></span> Live GitHub OAuth · <code>{{ $oauthClientId }}</code> (scopes: <code>read:user repo</code>)
        @else
            <span class="dot dot-warn"></span> Local Development Stub · Set <code>GITHUB_CLIENT_ID</code> &amp; <code>GITHUB_CLIENT_SECRET</code> in <code>dashboard/.env</code> for live OAuth.
        @endif
    </div>
</section>
@endsection
