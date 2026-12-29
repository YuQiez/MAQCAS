<?php

namespace App\Http\Controllers;

use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Str;
use Illuminate\View\View;

class AuthController extends Controller
{
    public function showLogin(Request $request): View
    {
        return view('auth.login', [
            'oauthClientId' => config('macqas.github_oauth_client_id'),
            'user' => $request->session()->get('macqas_user'),
        ]);
    }

    /**
     * GitHub OAuth flow stub supporting Developer and Project Lead roles.
     */
    public function redirectToGithub(Request $request): RedirectResponse
    {
        $role = $request->query('role') === 'developer' ? 'developer' : 'project_lead';
        $state = Str::random(24);
        $request->session()->put('macqas_oauth_state', $state);

        return redirect()->route('auth.github.callback', [
            'code' => 'stub-github-oauth-code',
            'state' => $state,
            'role' => $role,
            'user' => $role === 'developer' ? 'dev-reviewer' : 'project-lead',
        ]);
    }

    public function handleGithubCallback(Request $request): RedirectResponse
    {
        $expectedState = (string) $request->session()->pull('macqas_oauth_state', '');
        $providedState = (string) $request->query('state', '');
        if ($expectedState !== '' && $providedState !== '' && ! hash_equals($expectedState, $providedState)) {
            return redirect()->route('login')->withErrors(['oauth' => 'OAuth state verification failed.']);
        }

        $role = $request->query('role') === 'developer' ? 'developer' : 'project_lead';
        $rawUser = (string) $request->query('user', $role === 'developer' ? 'dev-reviewer' : 'project-lead');
        $safeUser = preg_replace('/[^A-Za-z0-9._-]/', '', $rawUser) ?: 'macqas-user';

        $request->session()->put('macqas_user', [
            'username' => $safeUser,
            'role' => $role,
            'provider' => 'github_oauth_stub',
        ]);

        return redirect()->route('dashboard.hub');
    }

    public function logout(Request $request): RedirectResponse
    {
        $request->session()->forget('macqas_user');

        return redirect()->route('login');
    }
}
