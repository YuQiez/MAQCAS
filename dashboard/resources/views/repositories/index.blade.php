@extends('layouts.app')

@section('title', 'Repositories')

@section('content')
<div class="row between" style="margin-bottom:1rem">
    <div>
        <h1>Repositories</h1>
        <p class="muted" style="margin:0;font-size:13px">
            Initialize any GitHub repository branch into persistent sanitized context (<code>CR_09</code> — zero raw source code stored).
        </p>
    </div>
    <form method="GET" action="{{ route('repositories.index') }}" class="row" style="margin:0">
        <input type="text" name="q" value="{{ $search }}" placeholder="Filter owner/repo..." style="width:230px;margin:0" />
        <button type="submit" class="btn">Search</button>
        @if($search !== '')
            <a class="btn" href="{{ route('repositories.index') }}">Clear</a>
        @endif
    </form>
</div>

{{-- Add Public Repository Bar --}}
<section class="surface" style="margin-bottom:1.1rem;padding:0.9rem 1.1rem">
    <div class="row between" style="margin-bottom:0.45rem">
        <strong style="font-size:13px">Add Public Repository</strong>
        <span class="muted" style="font-size:12px">Inspect &amp; review any public GitHub repo in dashboard-only mode (<code>CR_02</code> / <code>CR_09</code>)</span>
    </div>
    <form method="POST" action="{{ route('repositories.public.store') }}" class="row" style="align-items:center;margin:0">
        @csrf
        <input type="text"
               name="repo_url"
               value="{{ old('repo_url') }}"
               placeholder="https://github.com/pallets/flask or pallets/flask"
               aria-label="Public GitHub repository URL or owner/repo"
               style="flex:1;margin:0"
               required />
        <button type="submit" class="btn btn-primary">Add &amp; Initialize</button>
    </form>
    @error('public_repo')
        <div class="alert alert-danger" style="margin:0.55rem 0 0;padding:0.45rem 0.75rem;font-size:12.5px">
            {{ $message }}
        </div>
    @enderror
</section>

@if(!empty($publicRepositories))
<section class="surface-flush" style="margin-bottom:1.25rem">
    <div class="row between" style="padding:0.65rem 1rem;border-bottom:1px solid var(--border);background:var(--canvas)">
        <span style="font-size:12.5px;font-weight:600;color:var(--text-secondary)">
            Public Repositories ({{ count($publicRepositories) }})
        </span>
        <span class="muted" style="font-size:12px">Persisted locally · Untracking does not touch GitHub</span>
    </div>
    <table>
        <thead>
            <tr>
                <th>Repository</th>
                <th>Branch &amp; Stack</th>
                <th>Access Mode</th>
                <th style="text-align:right">Action</th>
            </tr>
        </thead>
        <tbody>
        @foreach($publicRepositories as $pub)
            @php
                $pubReadOnly = ($pub['access_mode'] ?? 'read_only_public') === 'read_only_public';
            @endphp
            <tr>
                <td>
                    <div class="row" style="gap:0.4rem">
                        <strong>{{ $pub['full_name'] }}</strong>
                        <span class="pill">External</span>
                    </div>
                </td>
                <td>
                    <span class="mono" style="font-size:12px">{{ $pub['default_branch'] }}</span>
                    <span class="muted">·</span>
                    <span class="mono muted" style="font-size:12px">{{ $pub['total_python_files'] ?? 0 }} .py</span>
                    @if(!empty($pub['initialized_branches']))
                        <div class="muted" style="font-size:11.5px;margin-top:0.15rem">
                            Initialized: <span class="mono">{{ implode(', ', $pub['initialized_branches']) }}</span>
                        </div>
                    @endif
                </td>
                <td>
                    @if($pubReadOnly)
                        <span class="pill pill-blue" title="Reviews run in dashboard-only mode without posting to GitHub">
                            Public · Read-Only
                        </span>
                    @else
                        <span class="pill pill-ok"><span class="dot dot-ok"></span>Writable</span>
                    @endif
                </td>
                <td style="text-align:right">
                    <div class="row" style="justify-content:flex-end">
                        <a class="btn btn-primary btn-xs" href="{{ route('repositories.show', ['owner' => $pub['owner'], 'repo' => $pub['name'], 'branch' => $pub['default_branch']]) }}">
                            Open Dashboard
                        </a>
                        <form method="POST"
                              action="{{ route('repositories.destroy', ['owner' => $pub['owner'], 'repo' => $pub['name']]) }}"
                              style="display:inline"
                              onsubmit="return confirm('Remove {{ $pub['full_name'] }} from your MACQAS list?')">
                            @csrf
                            @method('DELETE')
                            <button type="submit" class="btn btn-xs muted">Remove</button>
                        </form>
                    </div>
                </td>
            </tr>
        @endforeach
        </tbody>
    </table>
</section>
@endif

@if(!$hasLiveGithubToken)
<section class="surface">
    <h2>Initialize Repository (Local Stub Mode)</h2>
    <form method="POST" action="{{ route('repositories.initialize') }}" class="row" style="align-items:flex-end">
        @csrf
        <label style="flex:2;margin-bottom:0">Repository (owner/repo)
            <input type="text" name="repo_full_name" placeholder="acme/payments-api" required />
        </label>
        <label style="flex:1;margin-bottom:0">Branch
            <input type="text" name="branch" value="main" required />
        </label>
        <button type="submit" class="btn btn-primary">Initialize to MACQAS</button>
    </form>
</section>
@endif

<section class="surface-flush">
    <table>
        <thead>
            <tr>
                <th>Repository</th>
                <th>Branch &amp; Stack</th>
                <th>Status</th>
                <th style="text-align:right">Action</th>
            </tr>
        </thead>
        <tbody>
        @forelse($repositories as $repo)
            <tr>
                <td>
                    <div class="row" style="gap:0.4rem">
                        <strong>{{ $repo['full_name'] }}</strong>
                        @if($repo['private'])
                            <span class="pill">Private</span>
                        @endif
                    </div>
                    @if(!empty($repo['description']))
                        <div class="muted" style="font-size:12.5px;margin-top:0.15rem">{{ $repo['description'] }}</div>
                    @endif
                </td>
                <td>
                    <span class="mono" style="font-size:12px">{{ $repo['default_branch'] }}</span>
                    <span class="muted">·</span>
                    <span class="muted" style="font-size:12.5px">{{ $repo['language'] ?: 'Unknown' }}</span>
                    @if(!empty($repo['initialized_branches']))
                        <div class="muted" style="font-size:11.5px;margin-top:0.15rem">
                            Initialized branches: <span class="mono">{{ implode(', ', $repo['initialized_branches']) }}</span>
                        </div>
                    @endif
                </td>
                <td>
                    @if($repo['initialized'])
                        <span class="pill pill-ok"><span class="dot dot-ok"></span>Initialized</span>
                    @else
                        <span class="pill"><span class="dot"></span>Not Initialized</span>
                    @endif
                </td>
                <td style="text-align:right">
                    @if($repo['initialized'])
                        <a class="btn btn-primary btn-xs" href="{{ route('repositories.show', ['owner' => $repo['owner'], 'repo' => $repo['name'], 'branch' => $repo['default_branch']]) }}">
                            Open Repo Dashboard
                        </a>
                    @else
                        <form method="POST" action="{{ route('repositories.initialize') }}" style="display:inline">
                            @csrf
                            <input type="hidden" name="repo_full_name" value="{{ $repo['full_name'] }}" />
                            <input type="hidden" name="branch" value="{{ $repo['default_branch'] }}" />
                            <button type="submit" class="btn btn-xs">Initialize to MACQAS</button>
                        </form>
                    @endif
                </td>
            </tr>
        @empty
            <tr>
                <td colspan="4" class="muted">No repositories found.</td>
            </tr>
        @endforelse
        </tbody>
    </table>
</section>
@endsection
