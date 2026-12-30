<?php

return [
    /*
    |--------------------------------------------------------------------------
    | MACQAS Core Review Microservice & GitHub OAuth Configuration (CR_06 / CR_09)
    |--------------------------------------------------------------------------
    | Raw PR diffs/source and backend LLM API keys never enter or persist here.
    */
    'api_base_url' => rtrim((string) env('MACQAS_API_BASE_URL', 'http://localhost:8000'), '/'),
    'internal_api_token' => (string) env('MACQAS_INTERNAL_API_TOKEN', 'macqas-dev-internal-token'),
    'timeout_seconds' => (int) env('MACQAS_API_TIMEOUT', 30),

    // Real GitHub OAuth App credentials (scopes: read:user repo)
    'github_client_id' => trim((string) env('GITHUB_CLIENT_ID', '')) ?: trim((string) env('GITHUB_OAUTH_CLIENT_ID', '')),
    'github_client_secret' => trim((string) env('GITHUB_CLIENT_SECRET', '')),
    'github_redirect_uri' => (string) env('GITHUB_REDIRECT_URI', 'http://127.0.0.1:8001/auth/github/callback'),
    'github_oauth_base_url' => rtrim((string) env('GITHUB_OAUTH_BASE_URL', 'https://github.com'), '/'),
    'github_api_base_url' => rtrim((string) env('GITHUB_API_BASE_URL', 'https://api.github.com'), '/'),
];
