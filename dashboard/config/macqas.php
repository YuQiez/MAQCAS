<?php

return [
    /*
    |--------------------------------------------------------------------------
    | MACQAS Core Review Microservice Connection (CR_06 / CR_09)
    |--------------------------------------------------------------------------
    | The Laravel dashboard communicates exclusively with the Python/FastAPI
    | review engine via authenticated internal REST APIs (/api/v1/*).
    | Raw PR diffs, source code, and external AI/GitHub secrets never enter
    | or persist inside this Laravel application.
    */
    'api_base_url' => rtrim((string) env('MACQAS_API_BASE_URL', 'http://localhost:8000'), '/'),
    'internal_api_token' => (string) env('MACQAS_INTERNAL_API_TOKEN', 'macqas-dev-internal-token'),
    'timeout_seconds' => (int) env('MACQAS_API_TIMEOUT', 15),
    'github_oauth_client_id' => (string) env('GITHUB_OAUTH_CLIENT_ID', 'macqas-dev-oauth-client'),
];
