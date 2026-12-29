<?php

namespace App\Providers;

use App\Services\MacqasClient;
use Illuminate\Support\ServiceProvider;

class AppServiceProvider extends ServiceProvider
{
    public function register(): void
    {
        $this->app->singleton(MacqasClient::class, function () {
            return new MacqasClient(
                baseUrl: (string) config('macqas.api_base_url'),
                bearerToken: (string) config('macqas.internal_api_token'),
                timeoutSeconds: (int) config('macqas.timeout_seconds', 15),
            );
        });
    }

    public function boot(): void
    {
        //
    }
}
