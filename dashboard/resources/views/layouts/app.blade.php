<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <meta name="csrf-token" content="{{ csrf_token() }}" />
    <title>@yield('title', 'MACQAS') — MACQAS</title>
    <style>
        :root {
            --canvas: #FAFAFA;
            --surface: #FFFFFF;
            --surface-subtle: #F4F4F5;
            --border: #E5E7EB;
            --border-strong: #D1D5DB;
            --text: #111827;
            --text-secondary: #374151;
            --muted: #6B7280;
            --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            --sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            --ok: #15803D;
            --ok-bg: #F0FDF4;
            --ok-border: #BBF7D0;
            --warn: #B45309;
            --warn-bg: #FFFBEB;
            --warn-border: #FDE68A;
            --danger: #B91C1C;
            --danger-bg: #FEF2F2;
            --danger-border: #FECACA;
            --purple: #6D28D9;
            --purple-bg: #F5F3FF;
            --purple-border: #DDD6FE;
            --blue: #1D4ED8;
            --blue-bg: #EFF6FF;
            --blue-border: #BFDBFE;
        }
        * { box-sizing: border-box; }
        body {
            margin: 0;
            font-family: var(--sans);
            background: var(--canvas);
            color: var(--text);
            font-size: 14px;
            line-height: 1.55;
            -webkit-font-smoothing: antialiased;
        }
        code, pre, .mono { font-family: var(--mono); }
        code {
            font-size: 0.84em;
            background: var(--surface-subtle);
            border: 1px solid var(--border);
            border-radius: 4px;
            padding: 0.08rem 0.35rem;
            color: var(--text-secondary);
        }
        header.topbar {
            position: sticky;
            top: 0;
            z-index: 20;
            height: 52px;
            background: var(--surface);
            border-bottom: 1px solid var(--border);
            padding: 0 1.25rem;
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 1rem;
        }
        .topbar-left, .topbar-right {
            display: flex;
            align-items: center;
            gap: 0.75rem;
            min-width: 0;
        }
        .brand {
            font-weight: 700;
            font-size: 14px;
            letter-spacing: -0.01em;
            color: var(--text);
            text-decoration: none;
            display: inline-flex;
            align-items: center;
            gap: 0.45rem;
        }
        .brand-mark {
            width: 8px;
            height: 8px;
            border-radius: 999px;
            background: var(--text);
            display: inline-block;
        }
        .nav-sep { color: var(--border-strong); user-select: none; }
        .nav-link {
            color: var(--muted);
            text-decoration: none;
            font-size: 13px;
            font-weight: 500;
            padding: 0.25rem 0.45rem;
            border-radius: 6px;
        }
        .nav-link:hover, .nav-link.active { color: var(--text); background: var(--surface-subtle); }
        .container {
            max-width: 1120px;
            margin: 0 auto;
            padding: 1.5rem 1.25rem 3rem;
        }
        h1 { font-size: 20px; font-weight: 600; letter-spacing: -0.02em; margin: 0 0 0.35rem; }
        h2 { font-size: 15px; font-weight: 600; letter-spacing: -0.01em; margin: 0 0 0.65rem; }
        h3 { font-size: 14px; font-weight: 600; margin: 0; }
        p { margin: 0 0 0.65rem; }
        .muted { color: var(--muted); }
        .surface {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem 1.25rem;
            margin-bottom: 1rem;
        }
        .surface-flush {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            margin-bottom: 1rem;
            overflow: hidden;
        }
        .metrics-strip {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            gap: 0.5rem 1.5rem;
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 0.65rem 1rem;
            margin-bottom: 1rem;
            font-size: 13px;
        }
        .metric-item { display: inline-flex; align-items: baseline; gap: 0.4rem; }
        .metric-item .k { color: var(--muted); font-size: 12px; }
        .metric-item .v { font-family: var(--mono); font-weight: 600; color: var(--text); }
        .metric-divider { width: 1px; height: 14px; background: var(--border); }
        .pill {
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            padding: 0.12rem 0.5rem;
            border-radius: 999px;
            font-size: 12px;
            font-weight: 500;
            border: 1px solid var(--border);
            background: var(--surface-subtle);
            color: var(--text-secondary);
            white-space: nowrap;
        }
        .pill-ok { background: var(--ok-bg); border-color: var(--ok-border); color: var(--ok); }
        .pill-warn { background: var(--warn-bg); border-color: var(--warn-border); color: var(--warn); }
        .pill-danger { background: var(--danger-bg); border-color: var(--danger-border); color: var(--danger); }
        .pill-purple { background: var(--purple-bg); border-color: var(--purple-border); color: var(--purple); }
        .pill-blue { background: var(--blue-bg); border-color: var(--blue-border); color: var(--blue); }
        .dot { width: 7px; height: 7px; border-radius: 999px; display: inline-block; background: var(--muted); }
        .dot-ok { background: #16A34A; }
        .dot-warn { background: #D97706; }
        .dot-danger { background: #DC2626; }
        .dot-purple { background: #7C3AED; }
        .btn {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 0.35rem;
            font-family: var(--sans);
            font-size: 13px;
            font-weight: 500;
            padding: 0.42rem 0.8rem;
            border-radius: 6px;
            border: 1px solid var(--border-strong);
            background: var(--surface);
            color: var(--text);
            text-decoration: none;
            cursor: pointer;
            line-height: 1.25;
        }
        .btn:hover { background: var(--surface-subtle); }
        .btn:disabled { opacity: 0.45; cursor: not-allowed; }
        .btn-primary { background: #111827; border-color: #111827; color: #FFFFFF; }
        .btn-primary:hover { background: #1F2937; }
        .btn-ok { background: var(--ok-bg); border-color: var(--ok-border); color: var(--ok); }
        .btn-ok:hover { background: #DCFCE7; }
        .btn-danger { background: var(--danger-bg); border-color: var(--danger-border); color: var(--danger); }
        .btn-danger:hover { background: #FEE2E2; }
        .btn-xs { font-size: 12px; padding: 0.28rem 0.58rem; }
        .row { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
        .between { justify-content: space-between; }
        .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 0.9rem; }
        .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0.85rem; }
        table { width: 100%; border-collapse: collapse; font-size: 13px; }
        th, td { text-align: left; padding: 0.65rem 0.9rem; border-bottom: 1px solid var(--border); vertical-align: top; }
        th { font-size: 12px; font-weight: 500; color: var(--muted); background: var(--canvas); }
        tr:last-child td { border-bottom: none; }
        a.link { color: var(--text); text-decoration: underline; text-decoration-color: var(--border-strong); text-underline-offset: 2px; }
        a.link:hover { text-decoration-color: var(--text); }
        input[type="text"], input[type="number"], select, textarea {
            width: 100%;
            font-family: var(--sans);
            font-size: 13px;
            color: var(--text);
            background: var(--surface);
            border: 1px solid var(--border-strong);
            border-radius: 6px;
            padding: 0.42rem 0.6rem;
            margin-top: 0.25rem;
        }
        input:focus, select:focus, textarea:focus { outline: 2px solid #111827; outline-offset: -1px; }
        textarea { min-height: 84px; font-family: var(--mono); font-size: 12.5px; }
        label { display: block; font-size: 12.5px; color: var(--text-secondary); font-weight: 500; margin-bottom: 0.65rem; }
        input[type="checkbox"] { width: auto; margin: 0 0.45rem 0 0; }
        .alert {
            padding: 0.65rem 0.9rem;
            border-radius: 6px;
            border: 1px solid var(--border);
            background: var(--surface);
            margin-bottom: 1rem;
            font-size: 13px;
        }
        .alert-ok { background: var(--ok-bg); border-color: var(--ok-border); color: var(--ok); }
        .alert-warn { background: var(--warn-bg); border-color: var(--warn-border); color: var(--warn); }
        .alert-danger { background: var(--danger-bg); border-color: var(--danger-border); color: var(--danger); }
        details {
            border: 1px solid var(--border);
            border-radius: 6px;
            background: var(--canvas);
            padding: 0.6rem 0.85rem;
            margin-top: 0.65rem;
        }
        summary { cursor: pointer; font-weight: 500; font-size: 13px; color: var(--text); }
        .bar-track { background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 999px; height: 8px; overflow: hidden; }
        .bar-fill { background: #111827; height: 100%; transition: width 0.25s ease; }
        .stepper { display: grid; grid-template-columns: repeat(5, 1fr); gap: 0.4rem; margin: 0.65rem 0; }
        .step-pill {
            font-size: 11.5px;
            text-align: center;
            padding: 0.3rem 0.35rem;
            border-radius: 5px;
            border: 1px solid var(--border);
            background: var(--surface);
            color: var(--muted);
            font-weight: 500;
        }
        .step-pill.done { background: var(--ok-bg); border-color: var(--ok-border); color: var(--ok); }
        .step-pill.active { background: #111827; border-color: #111827; color: #FFFFFF; }
        .step-pill.failed { background: var(--danger-bg); border-color: var(--danger-border); color: var(--danger); }
        dialog {
            background: var(--surface);
            color: var(--text);
            border: 1px solid var(--border-strong);
            border-radius: 8px;
            padding: 1.15rem 1.25rem;
            max-width: 460px;
            width: 92%;
        }
        dialog::backdrop { background: rgba(17, 24, 39, 0.35); }
        .branch-select {
            width: auto !important;
            margin-top: 0 !important;
            padding: 0.22rem 0.5rem !important;
            font-family: var(--mono) !important;
            font-size: 12px !important;
            background: var(--canvas) !important;
        }
        .pr-row {
            padding: 1rem 1.15rem;
            border-bottom: 1px solid var(--border);
        }
        .pr-row:last-child { border-bottom: none; }
        .debate-section {
            margin-top: 0.9rem;
            padding-top: 0.8rem;
            border-top: 1px solid var(--border);
        }
        .debate-item {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 0.65rem 0.85rem;
            margin-bottom: 0.5rem;
        }
    </style>
</head>
<body>
<header class="topbar">
    <div class="topbar-left">
        <a class="brand" href="{{ !empty($user) ? route('repositories.index') : route('login') }}">
            <span class="brand-mark"></span>MACQAS
        </a>
        @yield('nav_context')
    </div>
    <div class="topbar-right">
        @if(!empty($user))
            <a class="nav-link {{ request()->routeIs('repositories.*') ? 'active' : '' }}" href="{{ route('repositories.index') }}">Repositories</a>
            <a class="nav-link {{ request()->routeIs('benchmarks.*') ? 'active' : '' }}" href="{{ route('benchmarks.index') }}">Benchmarks</a>
            <a class="nav-link {{ request()->routeIs('dashboard.hub') ? 'active' : '' }}" href="{{ route('dashboard.hub') }}">Hub</a>
            @if(($user['role'] ?? '') === 'project_lead')
                <a class="nav-link {{ request()->routeIs('observability.*') ? 'active' : '' }}" href="{{ route('observability.index') }}">Observability</a>
                <a class="nav-link {{ request()->routeIs('config.*') ? 'active' : '' }}" href="{{ route('config.consensus') }}">Config</a>
            @endif
            <span class="nav-sep">|</span>
            @if(!empty($user['avatar_url']))
                <img src="{{ $user['avatar_url'] }}" alt="avatar" style="width:22px;height:22px;border-radius:999px;border:1px solid var(--border)" />
            @endif
            <span class="mono" style="font-size:12px;color:var(--text-secondary)">{{ $user['username'] ?? 'user' }}</span>
            <form method="POST" action="{{ route('logout') }}" style="display:inline">
                @csrf
                <button type="submit" class="btn btn-xs">Sign out</button>
            </form>
        @else
            <a class="btn btn-primary btn-xs" href="{{ route('login') }}">Sign in</a>
        @endif
    </div>
</header>

<main class="container">
    @if(session('status'))
        <div class="alert alert-ok">{{ session('status') }}</div>
    @endif
    @if(!empty($apiError))
        <div class="alert alert-danger">{{ $apiError }}</div>
    @endif
    @if($errors->any())
        <div class="alert alert-danger">
            @foreach($errors->all() as $error)
                <div>{{ $error }}</div>
            @endforeach
        </div>
    @endif
    @yield('content')
</main>
</body>
</html>
