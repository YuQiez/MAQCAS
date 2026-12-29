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
            --border: #334155;
            --text: #e2e8f0;
            --muted: #94a3b8;
            --accent: #38bdf8;
            --ok: #22c55e;
            --warn: #f59e0b;
            --danger: #ef4444;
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
        }
        nav a { color: var(--text); text-decoration: none; margin-right: 1rem; font-weight: 500; }
        nav a:hover { color: var(--accent); }
        .brand { font-weight: 700; color: var(--accent); margin-right: 1.5rem; }
        .container { max-width: 1200px; margin: 1.5rem auto; padding: 0 1.25rem; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 1rem; margin-bottom: 1.25rem; }
        .card {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 1rem 1.25rem;
            margin-bottom: 1rem;
        }
        .metric-label { font-size: 0.8rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
        .metric-value { font-size: 1.6rem; font-weight: 700; margin-top: 0.25rem; }
        .badge { display: inline-block; padding: 0.15rem 0.55rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600; }
        .badge-ok { background: rgba(34,197,94,0.18); color: var(--ok); }
        .badge-warn { background: rgba(245,158,11,0.18); color: var(--warn); }
        .badge-danger { background: rgba(239,68,68,0.18); color: var(--danger); }
        .badge-info { background: rgba(56,189,248,0.18); color: var(--accent); }
        table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
        th, td { text-align: left; padding: 0.65rem 0.75rem; border-bottom: 1px solid var(--border); }
        th { color: var(--muted); font-weight: 600; }
        a.link { color: var(--accent); text-decoration: none; }
        a.link:hover { text-decoration: underline; }
        details { background: rgba(15,23,42,0.55); border: 1px solid var(--border); border-radius: 8px; padding: 0.7rem 1rem; margin-bottom: 0.75rem; }
        summary { cursor: pointer; font-weight: 600; }
        .btn { display: inline-block; background: var(--accent); color: #0f172a; font-weight: 700; border: none; border-radius: 8px; padding: 0.6rem 1.1rem; cursor: pointer; text-decoration: none; }
        .btn-secondary { background: transparent; color: var(--text); border: 1px solid var(--border); }
        input, select, textarea { width: 100%; background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 0.5rem 0.65rem; margin-top: 0.25rem; font-family: inherit; }
        textarea { min-height: 110px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.85rem; }
        label { display: block; font-size: 0.88rem; color: var(--muted); margin-bottom: 0.75rem; }
        .bar-track { background: #0f172a; border-radius: 999px; height: 14px; overflow: hidden; border: 1px solid var(--border); }
        .bar-fill { background: var(--accent); height: 100%; }
        .alert { padding: 0.75rem 1rem; border-radius: 8px; margin-bottom: 1rem; border: 1px solid var(--border); }
        .alert-ok { background: rgba(34,197,94,0.12); border-color: rgba(34,197,94,0.4); }
        .alert-warn { background: rgba(245,158,11,0.12); border-color: rgba(245,158,11,0.4); }
        .alert-danger { background: rgba(239,68,68,0.12); border-color: rgba(239,68,68,0.4); }
    </style>
</head>
<body>
<nav>
    <div>
        <span class="brand">MACQAS</span>
        @if(!empty($user))
            <a href="{{ route('dashboard.hub') }}">Dashboard Hub</a>
            @if(($user['role'] ?? '') === 'project_lead')
                <a href="{{ route('observability.index') }}">System Observability</a>
                <a href="{{ route('config.consensus') }}">AI &amp; Consensus Config</a>
            @endif
        @endif
    </div>
    <div>
        @if(!empty($user))
            <span class="badge {{ ($user['role'] ?? '') === 'project_lead' ? 'badge-ok' : 'badge-info' }}">
                {{ ($user['role'] ?? '') === 'project_lead' ? 'Project Lead' : 'Developer' }}: {{ $user['username'] ?? 'user' }}
            </span>
            <form method="POST" action="{{ route('logout') }}" style="display:inline">
                @csrf
                <button type="submit" class="btn btn-secondary" style="padding:0.25rem 0.65rem;margin-left:0.5rem">Sign Out</button>
            </form>
        @else
            <a class="btn" style="padding:0.35rem 0.85rem" href="{{ route('login') }}">Sign In with GitHub</a>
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
    @yield('content')
</main>
</body>
</html>
