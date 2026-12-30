<?php

namespace App\Http\Controllers;

use App\Services\GitHubUserClient;
use Illuminate\Http\Client\RequestException;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Illuminate\View\View;

class AuthController extends Controller
{
    public function __construct(private readonly GitHubUserClient $githubClient) {}

    public function showLogin(Request $request): View
    {
        $hasRealOAuth = $this->hasRealOAuthCredentials();

        return view('auth.login', [
            'oauthClientId' => (string) config('macqas.github_client_id'),
            'hasRealOAuth' => $hasRealOAuth,
            'allowLocalStub' => app()->environment(['local', 'testing']),
            'user' => $request->session()->get('macqas_user'),
        ]);
    }

    /**
     * Initiate real GitHub OAuth (read:user repo), with clean local/testing fallback when credentials are unset.
     */
    public function redirectToGithub(Request $request): RedirectResponse
    {
        $role = $request->query('role') === 'developer' ? 'developer' : 'project_lead';
        $state = Str::random(32);
        $request->session()->put('macqas_oauth_state', $state);
        $request->session()->put('macqas_oauth_role', $role);

        $useStub = $request->boolean('stub') && app()->environment(['local', 'testing']);
        if (! $useStub && $this->hasRealOAuthCredentials()) {
            $query = http_build_query([
                'client_id' => (string) config('macqas.github_client_id'),
                'redirect_uri' => (string) config('macqas.github_redirect_uri'),
                'scope' => 'read:user repo',
                'state' => $state,
            ]);

            return redirect()->away(rtrim((string) config('macqas.github_oauth_base_url', 'https://github.com'), '/')."/login/oauth/authorize?{$query}");
        }

        if (! app()->environment(['local', 'testing'])) {
            return redirect()->route('login')->withErrors([
                'oauth' => 'GitHub OAuth is not configured (set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET).',
            ]);
        }

        return redirect()->route('auth.github.callback', [
            'code' => 'stub-github-oauth-code',
            'state' => $state,
            'role' => $role,
            'stub' => '1',
            'user' => $role === 'developer' ? 'dev-reviewer' : 'project-lead',
        ]);
    }

    /**
     * Handle GitHub OAuth callback: exchange code -> fetch GitHub profile -> store encrypted server-side session token.
     */
    public function handleGithubCallback(Request $request): RedirectResponse
    {
        if ($request->filled('error')) {
            return redirect()->route('login')->withErrors([
                'oauth' => 'GitHub OAuth authorization was denied: '.(string) $request->query('error_description', $request->query('error')),
            ]);
        }

        $expectedState = (string) $request->session()->pull('macqas_oauth_state', '');
        $providedState = (string) $request->query('state', '');
        if ($expectedState === '' || $providedState === '' || ! hash_equals($expectedState, $providedState)) {
            return redirect()->route('login')->withErrors([
                'oauth' => 'Invalid or expired GitHub OAuth CSRF state. Please sign in again.',
            ]);
        }

        $code = (string) $request->query('code', '');
        if ($code === '') {
            return redirect()->route('login')->withErrors([
                'oauth' => 'Missing authorization code from GitHub OAuth callback.',
            ]);
        }

        $sessionRole = (string) $request->session()->pull('macqas_oauth_role', 'project_lead');
        $role = ($request->query('role', $sessionRole) === 'developer') ? 'developer' : 'project_lead';

        $isLocalStub = $request->boolean('stub') && app()->environment(['local', 'testing']);
        if (! $isLocalStub && $this->hasRealOAuthCredentials()) {
            try {
                $oauthBase = rtrim((string) config('macqas.github_oauth_base_url', 'https://github.com'), '/');
                $tokenResp = Http::acceptJson()
                    ->asForm()
                    ->timeout((int) config('macqas.timeout_seconds', 30))
                    ->post("{$oauthBase}/login/oauth/access_token", [
                        'client_id' => (string) config('macqas.github_client_id'),
                        'client_secret' => (string) config('macqas.github_client_secret'),
                        'code' => $code,
                        'redirect_uri' => (string) config('macqas.github_redirect_uri'),
                    ])
                    ->throw()
                    ->json();

                $accessToken = (string) ($tokenResp['access_token'] ?? '');
                if ($accessToken === '') {
                    return redirect()->route('login')->withErrors([
                        'oauth' => 'GitHub OAuth token exchange failed: '.(string) ($tokenResp['error_description'] ?? 'no access_token returned.'),
                    ]);
                }

                $profile = $this->githubClient->getAuthenticatedUser($accessToken);
                $login = (string) ($profile['login'] ?? 'github-user');
                $avatarUrl = (string) ($profile['avatar_url'] ?? '');

                // Store access token strictly in encrypted server-side session (never exposed to views/JS).
                $request->session()->put('github_access_token', $accessToken);
                $request->session()->put('macqas_user', [
                    'username' => $login,
                    'avatar_url' => $avatarUrl,
                    'role' => $role,
                    'provider' => 'github_oauth',
                ]);
            } catch (RequestException|\Throwable $e) {
                return redirect()->route('login')->withErrors([
                    'oauth' => 'GitHub OAuth failed: '.$e->getMessage(),
                ]);
            }

            return redirect()->route('repositories.index');
        }

        if (! app()->environment(['local', 'testing'])) {
            return redirect()->route('login')->withErrors([
                'oauth' => 'Local OAuth stub is disabled outside local/testing environments.',
            ]);
        }

        $rawUser = (string) $request->query('user', $role === 'developer' ? 'dev-reviewer' : 'project-lead');
        $safeUser = preg_replace('/[^A-Za-z0-9._-]/', '', $rawUser) ?: 'macqas-user';

        $request->session()->put('github_access_token', 'stub-local-oauth-token');
        $request->session()->put('macqas_user', [
            'username' => $safeUser,
            'avatar_url' => '',
            'role' => $role,
            'provider' => 'github_oauth_stub',
        ]);

        return redirect()->route('repositories.index');
    }

    public function logout(Request $request): RedirectResponse
    {
        $request->session()->forget(['macqas_user', 'github_access_token', 'macqas_oauth_state', 'macqas_oauth_role']);

        return redirect()->route('login');
    }

    private function hasRealOAuthCredentials(): bool
    {
        $clientId = trim((string) config('macqas.github_client_id', ''));
        $clientSecret = trim((string) config('macqas.github_client_secret', ''));

        return $clientId !== ''
            && $clientSecret !== ''
            && $clientId !== 'macqas-dev-oauth-client'
            && ! str_starts_with($clientSecret, 'replace-with-');
    }
}
