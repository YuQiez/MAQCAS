<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

/**
 * Role-based access control for MACQAS Dashboard screens:
 * - Developers: Main Dashboard Hub & PR Audit Trail (Branch A)
 * - Project Leads: Full access including Observability (Branch B) & AI/Consensus Configuration
 */
class EnsureMacqasRole
{
    public function handle(Request $request, Closure $next, string ...$allowedRoles): Response
    {
        $user = $request->session()->get('macqas_user');
        if (! is_array($user) || empty($user['role'])) {
            return redirect()->route('login');
        }

        if (! empty($allowedRoles) && ! in_array($user['role'], $allowedRoles, true)) {
            abort(403, 'Insufficient MACQAS role. Project Lead access is required for this screen.');
        }

        return $next($request);
    }
}
