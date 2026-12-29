<?php

use App\Http\Controllers\AuthController;
use App\Http\Controllers\ConsensusConfigController;
use App\Http\Controllers\DashboardController;
use App\Http\Controllers\ObservabilityController;
use App\Http\Controllers\ReviewAuditController;
use Illuminate\Support\Facades\Route;

// Screen 1: GitHub OAuth Login Stub
Route::get('/login', [AuthController::class, 'showLogin'])->name('login');
Route::get('/auth/github', [AuthController::class, 'redirectToGithub'])->name('auth.github');
Route::get('/auth/github/callback', [AuthController::class, 'handleGithubCallback'])->name('auth.github.callback');
Route::post('/logout', [AuthController::class, 'logout'])->name('logout');

// Developer & Project Lead Screens (Hub + Branch A PR Audit Trail)
Route::middleware('macqas.role:developer,project_lead')->group(function () {
    Route::get('/', [DashboardController::class, 'hub'])->name('dashboard.hub');
    Route::get('/dashboard', [DashboardController::class, 'hub']);
    Route::get('/reviews/{reviewId}/audit', [ReviewAuditController::class, 'show'])->name('reviews.audit');
});

// Project Lead Only Screens (Branch B Observability + AI & Consensus Configuration)
Route::middleware('macqas.role:project_lead')->group(function () {
    Route::get('/observability', [ObservabilityController::class, 'index'])->name('observability.index');
    Route::get('/config/consensus', [ConsensusConfigController::class, 'edit'])->name('config.consensus');
    Route::put('/config/consensus', [ConsensusConfigController::class, 'update'])->name('config.consensus.update');
});
