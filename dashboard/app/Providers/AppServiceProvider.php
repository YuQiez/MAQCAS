<?php

namespace App\Providers;

use App\Services\GitHubUserClient;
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
                timeoutSeconds: (int) config('macqas.timeout_seconds', 30),
            );
        });

        $this->app->singleton(GitHubUserClient::class, function () {
            return new GitHubUserClient(
                apiBaseUrl: (string) config('macqas.github_api_base_url', 'https://api.github.com'),
                timeoutSeconds: (int) config('macqas.timeout_seconds', 30),
            );
        });
    }

    public function boot(): void
    {
        //
    }
}
