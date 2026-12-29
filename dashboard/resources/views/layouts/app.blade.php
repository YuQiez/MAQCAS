<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>@yield('title', 'MACQAS') — MACQAS System Dashboard</title>
    <style>
        :root {
            --bg: #0f172a;
            --panel: #1e293b;
            --panel-alt: #162033;
            --border: #334155;
            --text: #e2e8f0;
            --muted: #94a3b8;
            --accent: #38bdf8;
            --ok: #22c55e;
            --warn: #f59e0b;
            --danger: #ef4444;
            --purple: #a855f7;
        }
        * { box-sizing: border-box; }
        body {
            margin: 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: var(--bg);
            color: var(--text);
            line-height: 1.5;
        }
        nav {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 0.9rem 1.5rem;
            background: var(--panel);
            border-bottom: 1px solid var(--border);
            flex-wrap: wrap;
            gap: 0.75rem;
        }
        nav a { color: var(--text); text-decoration: none; margin-right: 1rem; font-weight: 500; }
        nav a:hover { color: var(--accent); }
        .brand { font-weight: 700; color: var(--accent); margin-right: 1.5rem; }
        .container { max-width: 1240px; margin: 1.5rem auto; padding: 0 1.25rem; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem; margin-bottom: 1.25rem; }
        .card {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 1rem 1.25rem;
            margin-bottom: 1rem;
        }
        .metric-label { font-size: 0.8rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
        .metric-value { font-size: 1.55rem; font-weight: 700; margin-top: 0.25rem; }
        .badge { display: inline-block; padding: 0.15rem 0.55rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; }
        .badge-ok { background: rgba(34,197,94,0.18); color: var(--ok); }
        .badge-warn { background: rgba(245,158,11,0.18); color: var(--warn); }
        .badge-danger { background: rgba(239,68,68,0.18); color: var(--danger); }
        .badge-info { background: rgba(56,189,248,0.18); color: var(--accent); }
        .badge-purple { background: rgba(168,85,247,0.18); color: var(--purple); }
        table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
        th, td { text-align: left; padding: 0.65rem 0.75rem; border-bottom: 1px solid var(--border); vertical-align: top; }
        th { color: var(--muted); font-weight: 600; }
        a.link { color: var(--accent); text-decoration: none; }
        a.link:hover { text-decoration: underline; }
        details { background: rgba(15,23,42,0.55); border: 1px solid var(--border); border-radius: 8px; padding: 0.7rem 1rem; margin-bottom: 0.75rem; }
        summary { cursor: pointer; font-weight: 600; }
        .btn { display: inline-block; background: var(--accent); color: #0f172a; font-weight: 700; border: none; border-radius: 8px; padding: 0.5rem 0.95rem; cursor: pointer; text-decoration: none; font-size: 0.88rem; }
        .btn-sm { padding: 0.35rem 0.7rem; font-size: 0.82rem; }
        .btn-secondary { background: transparent; color: var(--text); border: 1px solid var(--border); }
        .btn-ok { background: var(--ok); color: #052e16; }
        .btn-warn { background: var(--warn); color: #451a03; }
        .btn-danger { background: var(--danger); color: #ffffff; }
        .btn:disabled { opacity: 0.45; cursor: not-allowed; }
        input, select, textarea { width: 100%; background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 0.45rem 0.65rem; margin-top: 0.25rem; font-family: inherit; }
        input[type="checkbox"] { width: auto; margin-top: 0; margin-right: 0.4rem; }
        textarea { min-height: 84px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.85rem; }
        label { display: block; font-size: 0.86rem; color: var(--muted); margin-bottom: 0.65rem; }
        .bar-track { background: #0f172a; border-radius: 999px; height: 14px; overflow: hidden; border: 1px solid var(--border); }
        .bar-fill { background: var(--accent); height: 100%; }
        .alert { padding: 0.75rem 1rem; border-radius: 8px; margin-bottom: 1rem; border: 1px solid var(--border); }
        .alert-ok { background: rgba(34,197,94,0.12); border-color: rgba(34,197,94,0.4); }
        .alert-warn { background: rgba(245,158,11,0.12); border-color: rgba(245,158,11,0.4); }
        .alert-danger { background: rgba(239,68,68,0.12); border-color: rgba(239,68,68,0.4); }
        .flex-row { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; }
        .action-bar { display: flex; gap: 0.5rem; flex-wrap: wrap; padding-top: 0.75rem; border-top: 1px solid var(--border); margin-top: 0.75rem; }
        dialog { background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 10px; padding: 1.25rem; max-width: 480px; width: 92%; }
        dialog::backdrop { background: rgba(2, 6, 23, 0.75); }
    </style>
</head>
<body>
<nav>
    <div class="flex-row">
        <span class="brand">MACQAS</span>
        @if(!empty($user))
            <a href="{{ route('repositories.index') }}">Repositories</a>
            <a href="{{ route('dashboard.hub') }}">Global Hub</a>
            @if(($user['role'] ?? '') === 'project_lead')
                <a href="{{ route('observability.index') }}">System Observability</a>
                <a href="{{ route('config.consensus') }}">AI &amp; Consensus Config</a>
            @endif
        @endif
    </div>
    <div class="flex-row">
        @if(!empty($user))
            @if(!empty($user['avatar_url']))
                <img src="{{ $user['avatar_url'] }}" alt="avatar" style="width:24px;height:24px;border-radius:50%;border:1px solid var(--border)" />
            @endif
            <span class="badge {{ ($user['role'] ?? '') === 'project_lead' ? 'badge-ok' : 'badge-info' }}">
                {{ ($user['role'] ?? '') === 'project_lead' ? 'Project Lead' : 'Developer' }}: {{ $user['username'] ?? 'user' }}
            </span>
            <form method="POST" action="{{ route('logout') }}" style="display:inline">
                @csrf
                <button type="submit" class="btn btn-secondary btn-sm">Sign Out</button>
            </form>
        @else
            <a class="btn btn-sm" href="{{ route('login') }}">Sign In with GitHub</a>
        @endif
    </div>
</nav>
<main class="container">
    @if(session('status'))
        <div class="alert alert-ok">{{ session('status') }}</div>
    @endif
    @if(!empty($apiError))
        <div class="alert alert-danger">{{ $apiError }}</div>
    @endif
    @if($errors->any())
        <div class="alert alert-danger">
            <strong>Action Error:</strong>
            <ul style="margin:0.35rem 0 0;padding-left:1.25rem">
                @foreach($errors->all() as $error)
                    <li>{{ $error }}</li>
                @endforeach
            </ul>
        </div>
    @endif
    @yield('content')
</main>
</body>
</html>
