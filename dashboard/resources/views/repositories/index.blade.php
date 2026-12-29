@extends('layouts.app')

@section('title', 'Select Repository')

@section('content')
<div class="flex-row" style="justify-content:space-between;margin-bottom:1rem">
    <div>
        <h1 style="margin:0">GitHub Repositories</h1>
        <p style="color:var(--muted);margin:0.25rem 0 0">
            Select a GitHub repository to initialize its sanitized Python context profile into MACQAS (no <code>git clone</code>, zero raw source persisted per <code>CR_09</code>).
        </p>
    </div>
    <a class="btn btn-secondary" href="{{ route('dashboard.hub') }}">Global Dashboard Hub</a>
</div>

<section class="card">
    <form method="GET" action="{{ route('repositories.index') }}" class="flex-row" style="align-items:flex-end">
        <label style="flex:1;margin-bottom:0">Filter Repositories
            <input type="text" name="q" value="{{ $search }}" placeholder="Search by owner/repo, description, or language..." />
        </label>
        <button type="submit" class="btn">Filter</button>
        @if($search !== '')
            <a class="btn btn-secondary" href="{{ route('repositories.index') }}">Clear</a>
        @endif
    </form>
</section>

@if(!$hasLiveGithubToken)
<section class="card">
    <h2 style="margin-top:0">Initialize a Repository Manually (Local Stub Mode)</h2>
    <p style="color:var(--muted);font-size:0.9rem">
        You are signed in via the local OAuth stub. Sign in with live GitHub OAuth to auto-discover all accessible repositories, or initialize a repository directly below:
    </p>
    <form method="POST" action="{{ route('repositories.initialize') }}" class="flex-row" style="align-items:flex-end">
        @csrf
        <label style="flex:2;margin-bottom:0">Repository (owner/repo)
            <input type="text" name="repo_full_name" placeholder="e.g. acme/payments-api" required />
        </label>
        <label style="flex:1;margin-bottom:0">Default Branch
            <input type="text" name="default_branch" value="main" required />
        </label>
        <button type="submit" class="btn">Initialize to MACQAS</button>
    </form>
</section>
@endif

<section class="card">
    <h2 style="margin-top:0">Accessible Repositories ({{ count($repositories) }})</h2>
    <table>
        <thead>
            <tr>
                <th>Repository</th>
                <th>Stack / Branch</th>
                <th>MACQAS Status</th>
                <th>Context Summary</th>
                <th>Action</th>
            </tr>
        </thead>
        <tbody>
        @forelse($repositories as $repo)
            <tr>
                <td>
                    <strong>{{ $repo['full_name'] }}</strong>
                    @if($repo['private'])
                        <span class="badge badge-warn">Private</span>
                    @endif
                    @if(!empty($repo['description']))
                        <div style="color:var(--muted);font-size:0.84rem">{{ $repo['description'] }}</div>
                    @endif
                </td>
                <td>
                    <span class="badge badge-info">{{ $repo['language'] ?: 'Unknown' }}</span>
                    <div style="color:var(--muted);font-size:0.82rem;margin-top:0.2rem">branch: <code>{{ $repo['default_branch'] }}</code></div>
                </td>
                <td>
                    @if($repo['initialized'])
                        <span class="badge badge-ok">Initialized</span>
                    @else
                        <span class="badge badge-warn">Not Initialized</span>
                    @endif
                </td>
                <td>
                    @if(!empty($repo['profile']))
                        <div style="font-size:0.84rem">
                            {{ $repo['profile']['total_python_files'] ?? 0 }} Python file(s) |
                            {{ count($repo['profile']['dependencies'] ?? []) }} dep(s)
                        </div>
                    @else
                        <span style="color:var(--muted);font-size:0.84rem">Not scanned yet</span>
                    @endif
                </td>
                <td>
                    <div class="flex-row">
                        @if($repo['initialized'])
                            <a class="btn btn-ok btn-sm" href="{{ route('repositories.show', ['owner' => $repo['owner'], 'repo' => $repo['name']]) }}">
                                Open Repo Dashboard
                            </a>
                        @else
                            <form method="POST" action="{{ route('repositories.initialize') }}" style="display:inline">
                                @csrf
                                <input type="hidden" name="repo_full_name" value="{{ $repo['full_name'] }}" />
                                <input type="hidden" name="default_branch" value="{{ $repo['default_branch'] }}" />
                                <button type="submit" class="btn btn-sm">Initialize to MACQAS</button>
                            </form>
                        @endif
                    </div>
                </td>
            </tr>
        @empty
            <tr>
                <td colspan="5" style="color:var(--muted)">
                    No repositories found matching your filter.
                </td>
            </tr>
        @endforelse
        </tbody>
    </table>
</section>
@endsection
