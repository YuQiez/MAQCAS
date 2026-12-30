<?php

use App\Http\Controllers\AuthController;
use App\Http\Controllers\BenchmarkController;
use App\Http\Controllers\ConsensusConfigController;
use App\Http\Controllers\DashboardController;
use App\Http\Controllers\ObservabilityController;
use App\Http\Controllers\RepositoryController;
use App\Http\Controllers\ReviewAuditController;
use Illuminate\Support\Facades\Route;

// Screen 1: Real GitHub OAuth Login (+ local/testing stub fallback)
Route::get('/login', [AuthController::class, 'showLogin'])->name('login');
Route::get('/auth/github', [AuthController::class, 'redirectToGithub'])->name('auth.github');
Route::get('/auth/github/callback', [AuthController::class, 'handleGithubCallback'])->name('auth.github.callback');
Route::post('/logout', [AuthController::class, 'logout'])->name('logout');

// Developer & Project Lead Screens (Repositories, PR Action Center, Hub, PR Audit Trail)
Route::middleware('macqas.role:developer,project_lead')->group(function () {
    Route::get('/', [DashboardController::class, 'hub'])->name('dashboard.hub');
    Route::get('/dashboard', [DashboardController::class, 'hub']);

    // Repository Picker, Public Repo URL Intake & Initialization
    Route::get('/repositories', [RepositoryController::class, 'index'])->name('repositories.index');
    Route::post('/repositories/public', [RepositoryController::class, 'addPublic'])->name('repositories.public.store');
    Route::post('/repositories/initialize', [RepositoryController::class, 'initialize'])->name('repositories.initialize');
    Route::delete('/repositories/{owner}/{repo}', [RepositoryController::class, 'remove'])->name('repositories.destroy');

    // Per-Repository PR Dashboard & Human-Initiated Action Center
    Route::get('/repositories/{owner}/{repo}', [RepositoryController::class, 'show'])->name('repositories.show');
    Route::post('/repositories/{owner}/{repo}/prs/{number}/review', [RepositoryController::class, 'triggerReview'])->name('repositories.prs.review');
    Route::get('/repositories/{owner}/{repo}/prs/{number}/progress', [RepositoryController::class, 'prProgress'])->name('repositories.prs.progress');
    Route::post('/repositories/{owner}/{repo}/prs/{number}/comments', [RepositoryController::class, 'postComment'])->name('repositories.prs.comments');
    Route::post('/repositories/{owner}/{repo}/prs/{number}/github-review', [RepositoryController::class, 'submitGithubReview'])->name('repositories.prs.github_review');
    Route::post('/repositories/{owner}/{repo}/prs/{number}/merge', [RepositoryController::class, 'mergePullRequest'])->name('repositories.prs.merge');
    Route::post('/repositories/{owner}/{repo}/prs/{number}/state', [RepositoryController::class, 'updatePullRequestState'])->name('repositories.prs.state');

    // Consensus PR Audit Trail & Human-Review Finding Actions (0.5–0.8)
    Route::get('/reviews/{reviewId}/audit', [ReviewAuditController::class, 'show'])->name('reviews.audit');
    Route::post('/reviews/{reviewId}/findings/{findingId}/post', [RepositoryController::class, 'approveAndPostFinding'])->name('reviews.findings.post');
    Route::post('/reviews/{reviewId}/findings/{findingId}/dismiss', [RepositoryController::class, 'dismissFinding'])->name('reviews.findings.dismiss');

    // Automated Benchmark Suite (Public Repository Mode & Labeled Dataset Mode)
    Route::get('/benchmarks', [BenchmarkController::class, 'index'])->name('benchmarks.index');
    Route::post('/benchmarks/run', [BenchmarkController::class, 'runPublicRepo'])->name('benchmarks.run');
    Route::post('/benchmarks/run-dataset', [BenchmarkController::class, 'runDataset'])->name('benchmarks.run_dataset');
    Route::get('/benchmarks/{runId}', [BenchmarkController::class, 'show'])->name('benchmarks.show');
    Route::get('/benchmarks/{runId}/progress', [BenchmarkController::class, 'progress'])->name('benchmarks.progress');
    Route::post('/benchmarks/{runId}/pause', [BenchmarkController::class, 'pause'])->name('benchmarks.pause');
    Route::post('/benchmarks/{runId}/resume', [BenchmarkController::class, 'resume'])->name('benchmarks.resume');
    Route::post('/benchmarks/{runId}/stop', [BenchmarkController::class, 'stop'])->name('benchmarks.stop');
    Route::post('/benchmarks/{runId}/findings/{findingId}/audit', [BenchmarkController::class, 'auditFinding'])->name('benchmarks.findings.audit');
    Route::get('/benchmarks/{runId}/export', [BenchmarkController::class, 'export'])->name('benchmarks.export');
});

// Project Lead Only Screens (Branch B Observability + AI & Consensus Configuration)
Route::middleware('macqas.role:project_lead')->group(function () {
    Route::get('/observability', [ObservabilityController::class, 'index'])->name('observability.index');
    Route::get('/config/consensus', [ConsensusConfigController::class, 'edit'])->name('config.consensus');
    Route::put('/config/consensus', [ConsensusConfigController::class, 'update'])->name('config.consensus.update');
});
